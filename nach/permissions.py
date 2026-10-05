"""Permissions: the single choke point between "a model asked for a tool" and "the tool ran".

Levels
  0 observe    read-only views of state                         → automatic
  1 suggest    produces a suggestion/draft, changes nothing     → automatic
  2 safe       low-risk, reversible or contained side effects   → automatic (auto_max, default 2)
  3 confirm    consequential: ask the user (once / this session / deny)
  4 workflow   allowed only inside a workflow (plan) the user explicitly approved; otherwise asked every time
  5 restricted refused unless allowlisted in config, and even then confirmed every time

Non-interactive channels (event, schedule) never prompt: above their auto level they need a pre-approved workflow.
Every decision is written to the append-only `audit` table. Secrets live in the macOS Keychain; a tool can read
only the secrets it declares.
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import subprocess
import sys
import time
from dataclasses import dataclass, field
from typing import Protocol

from .bus import Bus
from .obs import redact
from .types import new_id

log = logging.getLogger("nach.permissions")

LEVELS = {0: "observe", 1: "suggest", 2: "safe", 3: "confirm", 4: "workflow", 5: "restricted"}
NON_INTERACTIVE = {"event", "schedule"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS audit (
    id TEXT PRIMARY KEY, ts REAL, request_id TEXT, session TEXT, channel TEXT, tool TEXT, args TEXT,
    level INTEGER, decision TEXT, by TEXT, reason TEXT, outcome TEXT
);
CREATE INDEX IF NOT EXISTS audit_ts ON audit(ts);
CREATE TABLE IF NOT EXISTS secret_names (name TEXT PRIMARY KEY, created REAL, note TEXT);
"""
# The audit table is append-only: rows can gain an outcome, never change their decision or disappear.
TRIGGERS = """
CREATE TRIGGER IF NOT EXISTS audit_no_delete BEFORE DELETE ON audit BEGIN SELECT RAISE(ABORT, 'audit is append-only'); END;
CREATE TRIGGER IF NOT EXISTS audit_no_rewrite BEFORE UPDATE OF ts, request_id, tool, args, level, decision, by, reason ON audit
BEGIN SELECT RAISE(ABORT, 'audit is append-only'); END;
"""


@dataclass
class PermissionRequest:
    request_id: str
    session_id: str
    tool: str
    args: dict
    level: int
    reason: str
    summary: str = ""
    kind: str = "tool"        # tool | plan


@dataclass
class Decision:
    allow: bool
    level: int
    by: str                   # policy | user | session | plan | denied
    reason: str
    audit_id: str = ""


class Confirmer(Protocol):
    async def confirm(self, req: PermissionRequest) -> str: ...      # "once" | "session" | "deny"


class DenyConfirmer:
    """Secure default when nobody is there to ask."""

    async def confirm(self, req: PermissionRequest) -> str:
        return "deny"


class CLIConfirmer:
    """Asks on the terminal. y = once, s = for this session, anything else = deny."""

    def __init__(self, out=sys.stderr):
        self.out = out
        self.lock = asyncio.Lock()          # one prompt at a time

    async def confirm(self, req: PermissionRequest) -> str:
        async with self.lock:
            lvl = f"L{req.level} {LEVELS[req.level]}"
            what = req.summary or f"{req.tool}({json.dumps(redact(req.args))[:300]})"
            print(f"\n\033[33m⚠ NACH wants to: {what}\n  [{lvl}] {req.reason}\033[0m", file=self.out)
            choices = "[y]es once / [n]o" + (" / [s]ession" if req.level == 3 and req.kind == "tool" else "")
            ans = (await asyncio.to_thread(input, f"  allow? {choices} › ")).strip().lower()
            if ans in ("y", "yes"):
                return "once"
            if ans in ("s", "session") and req.level == 3 and req.kind == "tool":
                return "session"
            return "deny"


class ScriptedConfirmer:
    """Tests and automation: answers from a list, records what it was asked."""

    def __init__(self, answers: list[str] | None = None, default: str = "deny"):
        self.answers, self.default, self.asked = list(answers or []), default, []

    async def confirm(self, req: PermissionRequest) -> str:
        self.asked.append(req)
        return self.answers.pop(0) if self.answers else self.default


class Permissions:
    def __init__(self, cfg: dict, db, bus: Bus, confirmer: Confirmer | None = None):
        self.cfg = {"auto_max": 2, "noninteractive_auto_max": 1, "overrides": {}, "allow_level5": [],
                    **cfg.get("permissions", {})}
        self.db, self.bus = db, bus
        self.confirmer: Confirmer = confirmer or DenyConfirmer()
        self.session_grants: set[tuple[str, str]] = set()     # (session, tool) for level 3
        self.plan_grants: dict[str, set[str]] = {}            # request_id -> tools approved as a workflow (≤4)
        db.executescript(SCHEMA)
        db.executescript(TRIGGERS)

    def level_for(self, tool, args: dict, ctx) -> tuple[int, str]:
        level, why = tool.level(args, ctx)
        override = self.cfg["overrides"].get(tool.name)
        if override is not None and level < 5:          # config may raise or lower, but never unlock level 5
            level, why = int(override), f"{why}; config override → {override}"
        return level, why

    async def authorize(self, tool, args: dict, ctx) -> Decision:
        level, why = self.level_for(tool, args, ctx)
        interactive = ctx.channel not in NON_INTERACTIVE
        auto = self.cfg["auto_max"] if interactive else self.cfg["noninteractive_auto_max"]
        planned = tool.name in self.plan_grants.get(ctx.request_id, set())
        d: Decision
        if level <= auto:
            d = Decision(True, level, "policy", why)
        elif level == 5 and tool.name not in self.cfg["allow_level5"]:
            d = Decision(False, level, "denied", f"{why} — restricted (level 5) and not allowlisted")
        elif planned and level <= 4:
            d = Decision(True, level, "plan", f"{why}; covered by the approved plan")
        elif not interactive:
            d = Decision(False, level, "denied", f"{why} — needs confirmation, but channel '{ctx.channel}' can't ask")
        elif level == 3 and (ctx.session_id, tool.name) in self.session_grants:
            d = Decision(True, level, "session", f"{why}; allowed for this session")
        else:
            req = PermissionRequest(ctx.request_id, ctx.session_id, tool.name, redact(args), level, why)
            await self.bus.emit("permission.request", ctx.request_id, source="permissions", tool=tool.name,
                                level=level, reason=why, args=redact(args))
            ans = await self.confirmer.confirm(req)
            if ans == "session" and level == 3:
                self.session_grants.add((ctx.session_id, tool.name))
            allowed = ans in ("once", "session")
            d = Decision(allowed, level, "user" if allowed else "denied",
                         f"{why}; the user approved ({ans})" if allowed else
                         f"the user declined permission for this ({why}). It is their choice, not a technical limit")
        d.audit_id = self._audit(ctx, tool.name, args, d)
        await self.bus.emit("permission.decision", ctx.request_id, source="permissions", tool=tool.name, level=level,
                            allow=d.allow, by=d.by, reason=d.reason)
        return d

    async def approve_plan(self, ctx, goal: str, steps: list[str], tools: set[str], level: int) -> bool:
        """One confirmation for a whole workflow. Grants its tools up to level 4 for this request."""
        if ctx.channel in NON_INTERACTIVE:
            ok = False
        else:
            summary = f"run a {len(steps)}-step plan: {goal}\n    " + "\n    ".join(f"{i + 1}. {s}" for i, s in enumerate(steps))
            req = PermissionRequest(ctx.request_id, ctx.session_id, "plan", {"goal": goal}, level,
                                    f"the plan may use: {', '.join(sorted(tools))}", summary=summary, kind="plan")
            await self.bus.emit("permission.request", ctx.request_id, source="permissions", tool="plan", level=level,
                                reason=req.reason, goal=goal, steps=steps)
            ok = (await self.confirmer.confirm(req)) in ("once", "session")
        if ok:
            self.plan_grants.setdefault(ctx.request_id, set()).update(tools)
        self._audit(ctx, "plan", {"goal": goal, "steps": steps}, Decision(ok, level, "user" if ok else "denied",
                                                                          "workflow approval"))
        await self.bus.emit("permission.decision", ctx.request_id, source="permissions", tool="plan", level=level,
                            allow=ok, by="user" if ok else "denied", reason="workflow approval")
        return ok

    def finish(self, audit_id: str, outcome: str) -> None:
        if audit_id:
            self.db.execute("UPDATE audit SET outcome=? WHERE id=?", (outcome[:500], audit_id))

    def _audit(self, ctx, tool: str, args: dict, d: Decision) -> str:
        aid = new_id()
        self.db.execute("INSERT INTO audit VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                        (aid, time.time(), ctx.request_id, ctx.session_id, ctx.channel, tool,
                         json.dumps(redact(args), default=str)[:4000], d.level,
                         "allow" if d.allow else "deny", d.by, d.reason[:500], None))
        return aid

    def audit_log(self, limit: int = 50) -> list[dict]:
        rows = self.db.execute("SELECT * FROM audit ORDER BY ts DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in reversed(rows)]


# ------------------------------------------------------------------ secrets
class Secrets:
    """macOS Keychain (service 'nach'). Values never touch argv, logs, the DB or the trace.
    Stored as 'b64:<base64>' because `security -w` prints non-ASCII values as ambiguous hex."""

    def __init__(self, db, service: str = "nach"):
        self.db, self.service = db, service
        db.executescript(SCHEMA)

    def set(self, name: str, value: str, note: str = "") -> None:
        enc = "b64:" + base64.b64encode(value.encode()).decode()
        # Fed through `security -i` on stdin so the value never appears in the process list.
        cmd = f'add-generic-password -U -s "{self.service}" -a "{_q(name)}" -w "{enc}"\n'
        r = subprocess.run(["security", "-i"], input=cmd, capture_output=True, text=True, timeout=15)
        if r.returncode != 0 or "error" in r.stderr.lower():
            raise RuntimeError(f"keychain write failed: {r.stderr.strip()[:200]}")
        self.db.execute("INSERT OR REPLACE INTO secret_names VALUES (?,?,?)", (name, time.time(), note))

    def get(self, name: str) -> str | None:
        r = subprocess.run(["security", "find-generic-password", "-s", self.service, "-a", name, "-w"],
                           capture_output=True, text=True, timeout=15)
        if r.returncode != 0:
            return None
        raw = r.stdout.rstrip("\n")
        return base64.b64decode(raw[4:]).decode() if raw.startswith("b64:") else raw

    def delete(self, name: str) -> bool:
        r = subprocess.run(["security", "delete-generic-password", "-s", self.service, "-a", name],
                           capture_output=True, text=True, timeout=15)
        self.db.execute("DELETE FROM secret_names WHERE name=?", (name,))
        return r.returncode == 0

    def names(self) -> list[str]:
        return [r["name"] for r in self.db.execute("SELECT name FROM secret_names ORDER BY name")]


def _q(s: str) -> str:
    return s.replace("\\", "\\\\").replace('"', '\\"')


@dataclass
class SecretAccess:
    """What a single tool sees: only the secrets it declared."""
    secrets: Secrets | None
    allowed: tuple[str, ...] = field(default_factory=tuple)
    tool: str = ""

    def get(self, name: str) -> str:
        if name not in self.allowed:
            raise PermissionError(f"tool {self.tool!r} did not declare secret {name!r}")
        value = self.secrets.get(name) if self.secrets else None
        if value is None:
            raise LookupError(f"secret {name!r} is not set (nach secret set {name})")
        return value
