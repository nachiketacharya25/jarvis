"""Events and proactivity.

Sources publish what changed; Proactivity answers the playbook's four questions for each event:
  1. Is it relevant?            score = type weight + memory match (known project/person) − repetition
  2. Does the user need to know? score ≥ threshold (from the proactivity slider) → Notifier (attention gate)
  3. Should NACH act?           a configured handler matches the event
  4. Is permission required?    handlers act only within their pre-approved tools on the `event` channel;
                                otherwise NACH *offers* instead of acting.
Every decision is published (`proactive.*`), so "why did/didn't NACH tell me" is traceable.
"""
from __future__ import annotations

import asyncio
import fnmatch
import json
import logging
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .bus import Bus
from .types import Event, Message, Request

log = logging.getLogger("nach.events")

TYPE_RE = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z0-9_]+)*$")
PARTIAL = ("*.crdownload", "*.download", "*.part", "*.partial", "*.tmp", "*.temp", ".*", "~$*", "*.icloud",
           "*-wal", "*-shm", "*-journal", "*.lock")


INBOX = "CREATE TABLE IF NOT EXISTS event_inbox (id INTEGER PRIMARY KEY, ts REAL, type TEXT, payload TEXT, source TEXT)"


def post_to_inbox(db, type: str, payload: dict | None = None, source: str = "cli") -> None:
    """For other processes (CLI, scripts, git hooks): the daemon drains this table within a second."""
    if not TYPE_RE.match(type or ""):
        raise ValueError(f"bad event type {type!r}: use dotted lowercase like 'build.failed'")
    db.execute(INBOX)
    db.execute("INSERT INTO event_inbox (ts, type, payload, source) VALUES (?,?,?,?)",
               (time.time(), type, json.dumps(payload or {}), source))


class EventHub:
    """Fan-in for every source. `ingest()` is also the entry point for external events (CLI now, webhook in M7)."""

    def __init__(self, bus: Bus, db=None):
        self.bus, self.db = bus, db
        self.queue: asyncio.Queue[Event] = asyncio.Queue(maxsize=1000)
        if db is not None:
            db.execute(INBOX)

    async def drain_inbox(self) -> int:
        if self.db is None:
            return 0
        rows = self.db.execute("SELECT * FROM event_inbox ORDER BY id").fetchall()
        for r in rows:
            self.db.execute("DELETE FROM event_inbox WHERE id=?", (r["id"],))
            try:
                await self.ingest(r["type"], json.loads(r["payload"] or "{}"), r["source"])
            except ValueError as e:
                log.warning("dropped bad inbox event: %s", e)
        return len(rows)

    async def ingest(self, type: str, payload: dict | None = None, source: str = "external") -> Event:
        if not TYPE_RE.match(type or ""):
            raise ValueError(f"bad event type {type!r}: use dotted lowercase like 'build.failed'")
        if payload is not None and not isinstance(payload, dict):
            raise ValueError("payload must be a JSON object")
        e = Event(type=f"event.{type}", payload=dict(payload or {}), source=source)
        await self.bus.publish(e)
        try:
            self.queue.put_nowait(e)
        except asyncio.QueueFull:
            log.warning("event queue full; dropping %s", type)
        return e


# ------------------------------------------------------------------ sources
class FileWatcher:
    """New files in the watched folders. Partial downloads are ignored; a file is reported once its size is stable."""

    def __init__(self, hub: EventHub, paths: list[str], recursive: bool = False, settle_s: float = 1.0):
        self.hub, self.recursive, self.settle_s = hub, recursive, settle_s
        self.paths = [Path(p).expanduser() for p in paths if Path(p).expanduser().is_dir()]
        self.seen: set[str] = set()

    async def run(self, stop: asyncio.Event) -> None:
        if not self.paths:
            return
        from watchfiles import Change, awatch
        async for changes in awatch(*self.paths, recursive=self.recursive, stop_event=stop, debounce=400):
            for change, path in changes:
                p = Path(path)
                if change == Change.deleted or p.is_dir() or any(fnmatch.fnmatch(p.name, pat) for pat in PARTIAL):
                    continue
                if not self.recursive and p.parent not in self.paths:
                    continue
                if str(p) in self.seen:
                    continue
                if await self._stable(p):
                    self.seen.add(str(p))
                    await self.hub.ingest("file.added", {"path": str(p), "name": p.name, "ext": p.suffix.lower().lstrip("."),
                                                         "size": p.stat().st_size, "dir": str(p.parent)}, source="files")

    async def _stable(self, p: Path) -> bool:
        last = -1
        for _ in range(30):
            if not p.exists():
                return False
            size = p.stat().st_size
            if size == last and size > 0:
                return True
            last = size
            await asyncio.sleep(self.settle_s)
        return False


class AppWatcher:
    """Frontmost app (no permissions needed). Also answers 'is the user in a meeting/focus app?'."""

    def __init__(self, hub: EventHub, focus_apps: list[str], interval: float = 5.0):
        self.hub, self.interval = hub, interval
        self.focus_apps = [a.lower() for a in focus_apps]
        self.current = ""

    async def in_focus(self) -> bool:
        return any(f in self.current.lower() for f in self.focus_apps)

    async def run(self, stop: asyncio.Event) -> None:
        from .tools.builtin.macos import frontmost
        while not stop.is_set():
            try:
                app = await frontmost()
                if app and app != self.current:
                    prev, self.current = self.current, app
                    await self.hub.ingest("app.switched", {"app": app, "previous": prev}, source="apps")
            except Exception as e:
                log.debug("app poll failed: %s", e)
            try:
                await asyncio.wait_for(stop.wait(), self.interval)
            except TimeoutError:
                pass


class SystemWatcher:
    """Battery, disk and memory thresholds — edge-triggered so a low battery is reported once, not every poll."""

    def __init__(self, hub: EventHub, perception, cfg: dict, interval: float = 300.0):
        self.hub, self.perception, self.interval = hub, perception, interval
        self.cfg = {"battery_low": 15, "disk_low_gb": 5, "memory_low_pct": 10, **cfg}
        self.active: set[str] = set()

    async def check(self) -> None:
        s = await self.perception.system_state()
        conds = {}
        b = s.get("battery")
        conds["system.battery_low"] = bool(b and b["percent"] <= self.cfg["battery_low"] and s.get("power_source") == "battery")
        disk = s.get("disk_free") or ""
        m = re.match(r"([\d.]+)(Gi|G|Ti|T|Mi|M)", disk)
        gb = float(m.group(1)) * (1024 if m and m.group(2).startswith("T") else 1 / 1024 if m and m.group(2).startswith("M") else 1) if m else None
        conds["system.disk_low"] = gb is not None and gb < self.cfg["disk_low_gb"]
        mem = s.get("memory_free_percent")
        conds["system.memory_low"] = mem is not None and mem < self.cfg["memory_low_pct"]
        for kind, on in conds.items():
            if on and kind not in self.active:
                self.active.add(kind)
                await self.hub.ingest(kind, {"battery": b, "disk_free": disk, "memory_free_percent": mem}, source="system")
            elif not on:
                self.active.discard(kind)

    async def run(self, stop: asyncio.Event) -> None:
        while not stop.is_set():
            try:
                await self.check()
            except Exception as e:
                log.debug("system check failed: %s", e)
            try:
                await asyncio.wait_for(stop.wait(), self.interval)
            except TimeoutError:
                pass


# ------------------------------------------------------------------ proactivity
DEFAULT_WEIGHTS = {"file.added": 0.35, "app.switched": 0.0, "system.battery_low": 0.8, "system.disk_low": 0.7,
                   "system.memory_low": 0.5, "build.failed": 0.9, "deploy.failed": 0.95, "test.failed": 0.8,
                   "job.failed": 0.7, "*": 0.3}
URGENT = {"deploy.failed", "build.failed", "system.battery_low"}


@dataclass
class Handler:
    name: str
    on: str                                  # event type glob, e.g. "file.added"
    match: dict = field(default_factory=dict)  # payload field → allowed values / glob
    mode: str = "offer"                      # offer | act
    request: str = ""                        # NACH request template, {field} from the payload
    tools: list[str] = field(default_factory=list)

    def matches(self, etype: str, payload: dict) -> bool:
        if not fnmatch.fnmatch(etype, self.on):
            return False
        for k, allowed in self.match.items():
            v = str(payload.get(k, "")).lower()
            opts = allowed if isinstance(allowed, list) else [allowed]
            if not any(fnmatch.fnmatch(v, str(o).lower()) for o in opts):
                return False
        return True

    def render(self, payload: dict) -> str:
        return self.request.format_map({k: v for k, v in payload.items()})


class Proactivity:
    def __init__(self, cfg: dict, bus: Bus, notifier, memory=None, core=None, permissions=None, models=None,
                 now=time.time):
        p = cfg.get("proactivity", {})
        level = cfg.get("personality", {}).get("proactivity", 85)
        self.cfg = {"weights": {**DEFAULT_WEIGHTS, **p.get("weights", {})}, "memory_boost": 0.3,
                    "threshold": p.get("threshold", round(1 - level / 100 * 0.65, 2)), "repeat_decay": 0.6,
                    "llm_gray_zone": p.get("llm_gray_zone", 0.08), "llm_per_hour": p.get("llm_per_hour", 10),
                    "judge_model": p.get("judge_model", "fast")}
        self.handlers = [Handler(**h) for h in p.get("handlers", [])]
        self.bus, self.notifier, self.memory, self.core = bus, notifier, memory, core
        self.permissions, self.models, self.now = permissions, models, now
        self.history: dict[str, list[float]] = {}
        self.llm_calls: list[float] = []

    def describe(self, e: Event) -> tuple[str, str]:
        """Human title/body for an event."""
        t, p = e.type.removeprefix("event."), e.payload
        if t == "file.added":
            return f"New file: {p.get('name')}", f"in {Path(p.get('dir', '')).name or p.get('dir')}"
        if t.startswith("system."):
            return t.split(".", 1)[1].replace("_", " ").capitalize(), json.dumps({k: v for k, v in p.items() if v})[:200]
        title = p.get("title") or t.replace(".", " ").replace("_", " ").capitalize()
        detail = p.get("message") or ", ".join(f"{k}: {v}" for k, v in p.items() if k not in ("title", "message"))
        return str(title), str(detail)[:240]

    async def relevance(self, e: Event) -> tuple[float, list[str]]:
        t = e.type.removeprefix("event.")
        w = self.cfg["weights"]
        score = w.get(t, next((v for k, v in w.items() if k != "*" and fnmatch.fnmatch(t, k)), w["*"]))
        why = [f"{t} base {score:.2f}"]
        if e.payload.get("urgent"):
            score, why = max(score, 0.95), why + ["marked urgent"]
        if self.memory and score > 0:
            title, body = self.describe(e)
            try:
                hits = await self.memory.recall(f"{title} {body}", k=2, kinds=["project", "entity", "goal", "preference"])
            except Exception:
                hits = []
            if hits:
                boost = self.cfg["memory_boost"] * min(1.0, hits[0].score)
                score += boost
                why.append(f"+{boost:.2f} relates to {hits[0].key or hits[0].content[:40]!r}")
        key = self.key(e)
        recent = [ts for ts in self.history.get(key, []) if ts > self.now() - 86400]
        if recent:
            score *= self.cfg["repeat_decay"] ** len(recent)
            why.append(f"×{self.cfg['repeat_decay'] ** len(recent):.2f} seen {len(recent)}× today")
        self.history.setdefault(key, []).append(self.now())
        return round(min(score, 1.0), 3), why

    @staticmethod
    def key(e: Event) -> str:
        p = e.payload
        return f"{e.type}:{p.get('path') or p.get('project') or p.get('app') or p.get('title') or ''}"

    async def judge(self, e: Event, score: float) -> tuple[bool, str] | None:
        """Gray zone only, rate-limited: ask the fast model whether the user would want to know."""
        if not self.models or self.cfg["judge_model"] not in self.models.specs:
            return None
        self.llm_calls = [t for t in self.llm_calls if t > self.now() - 3600]
        if len(self.llm_calls) >= self.cfg["llm_per_hour"] or abs(score - self.cfg["threshold"]) > self.cfg["llm_gray_zone"]:
            return None
        self.llm_calls.append(self.now())
        title, body = self.describe(e)
        try:
            r = await self.models.complete(self.cfg["judge_model"], [
                Message("system", "Decide if a busy person would want an unprompted notification about this event. "
                                  "Return JSON {\"notify\": bool, \"reason\": str}."),
                Message("user", f"{title} — {body}")],
                schema={"type": "object", "required": ["notify", "reason"],
                        "properties": {"notify": {"type": "boolean"}, "reason": {"type": "string"}}})
            d = json.loads(r.content)
            return bool(d["notify"]), str(d["reason"])[:200]
        except Exception as ex:
            log.debug("judge failed: %s", ex)
            return None

    async def handle(self, e: Event) -> dict[str, Any]:
        t = e.type.removeprefix("event.")
        score, why = await self.relevance(e)
        title, body = self.describe(e)
        decision: dict[str, Any] = {"event": t, "score": score, "why": why, "threshold": self.cfg["threshold"]}
        handler = next((h for h in self.handlers if h.matches(t, e.payload)), None)
        if handler:
            decision.update(await self._handle(handler, e, title, body))
        elif score >= self.cfg["threshold"] or (j := await self.judge(e, score)) and j[0]:
            prio = "urgent" if t in URGENT or e.payload.get("urgent") else "high" if score >= 0.75 else "normal"
            status, reason = await self.notifier.notify(title, body, priority=prio, source=e.type, key=self.key(e))
            decision.update(action="notify", status=status, reason=reason)
        else:
            decision.update(action="ignore", reason=f"score {score:.2f} < threshold {self.cfg['threshold']:.2f}")
        await self.bus.emit("proactive.decision", e.request_id, source="proactivity", **decision)
        return decision

    async def _handle(self, h: Handler, e: Event, title: str, body: str) -> dict:
        try:
            request = h.render(e.payload)
        except (KeyError, ValueError) as ex:
            return {"action": "handler_error", "handler": h.name, "reason": f"bad template: {ex}"}
        if h.mode == "act" and self.core:
            rid = e.id
            if self.permissions is not None:
                self.permissions.plan_grants[rid] = set(h.tools)
            try:
                resp = await self.core.run(Request(text=request, channel="event", session_id=f"handler:{h.name}", id=rid))
            finally:
                if self.permissions is not None:
                    self.permissions.plan_grants.pop(rid, None)
            status, reason = await self.notifier.notify(title, resp.text[:300], priority="normal", source=f"handler:{h.name}",
                                                        key=self.key(e))
            return {"action": "acted", "handler": h.name, "ok": resp.ok, "status": status, "reason": reason}
        # offer: NACH proposes, the user decides (accept with `nach notifications accept <id>`)
        status, reason = await self.notifier.notify(title, f"Want me to: {request[:160]}?", priority="normal",
                                                    source=f"handler:{h.name}", key=self.key(e),
                                                    action={"request": request, "tools": h.tools, "handler": h.name})
        return {"action": "offered", "handler": h.name, "status": status, "reason": reason}
