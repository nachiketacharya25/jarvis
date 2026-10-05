"""Scheduler: one-shot, recurring, daily/weekday and conditional jobs, persisted in SQLite (the DB is the queue, so
`nach remind` in a terminal and the daemon cooperate without IPC).

Every run has state, a log row, a timeout, a retry policy (transient failures only — a deterministic failure is
not blindly repeated), cancellation and restart recovery. Jobs act through Core on the non-interactive `schedule`
channel with exactly the tools the user approved when creating the job (≤ level 4; never level 5).
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable
from zoneinfo import ZoneInfo

from .bus import Bus
from .models import ModelError
from .types import Request, ToolCall, new_id

log = logging.getLogger("nach.scheduler")

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY, name TEXT, kind TEXT, spec TEXT, action TEXT, approved_tools TEXT,
    timeout_s REAL, max_retries INTEGER, backoff_s REAL, status TEXT, next_run REAL, last_run REAL,
    last_status TEXT, fail_count INTEGER DEFAULT 0, state TEXT DEFAULT '{}', created REAL
);
CREATE INDEX IF NOT EXISTS jobs_due ON jobs(status, next_run);
CREATE TABLE IF NOT EXISTS job_runs (
    id TEXT PRIMARY KEY, job_id TEXT, started REAL, finished REAL, status TEXT, attempt INTEGER, output TEXT, error TEXT
);
CREATE INDEX IF NOT EXISTS job_runs_job ON job_runs(job_id, started);
"""
DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]


def local_tz():
    try:
        name = os.readlink("/etc/localtime").split("zoneinfo/")[-1]
        return ZoneInfo(name)
    except (OSError, KeyError, ValueError):
        return datetime.now().astimezone().tzinfo


class Transient(Exception):
    """A failure worth retrying (model busy/unavailable, timeout, network)."""


# ------------------------------------------------------------------ time specs
def parse_when(when: dict, now: float) -> tuple[str, dict, float]:
    """Structured `when` → (kind, spec, first run epoch). Raises ValueError with a message the model can act on."""
    tz = local_tz()
    if "at" in when:
        dt = datetime.fromisoformat(str(when["at"]))
        dt = dt if dt.tzinfo else dt.replace(tzinfo=tz)
        at = dt.timestamp()
        if at <= now:
            raise ValueError(f"{dt.isoformat()} is in the past (now is {datetime.fromtimestamp(now, tz).isoformat()})")
        return "once", {"at": at}, at
    if "in_minutes" in when:
        mins = float(when["in_minutes"])
        if mins <= 0:
            raise ValueError("in_minutes must be positive")
        return "once", {"at": now + mins * 60}, now + mins * 60
    if "every" in when:
        e = str(when["every"]).strip().lower()
        if m := re.fullmatch(r"(\d+)\s*(m|min|mins|minutes|h|hr|hours)", e):
            secs = int(m.group(1)) * (60 if m.group(2).startswith("m") else 3600)
            if secs < 60:
                raise ValueError("intervals under a minute aren't allowed")
            return "interval", {"seconds": secs}, now + secs
        if e == "hourly":
            return "interval", {"seconds": 3600}, now + 3600
        if m := re.fullmatch(r"(daily|weekdays|weekends|" + "|".join(DAYS) + r")\s+(\d{1,2}):(\d{2})", e):
            which, hh, mm = m.group(1), int(m.group(2)), int(m.group(3))
            if hh > 23 or mm > 59:
                raise ValueError("time must be HH:MM, 24-hour")
            days = {"daily": list(range(7)), "weekdays": [0, 1, 2, 3, 4], "weekends": [5, 6]}.get(which, [DAYS.index(which)] if which in DAYS else None)
            spec = {"time": f"{hh:02d}:{mm:02d}", "days": days}
            return "calendar", spec, next_calendar(spec, now)
        raise ValueError(f"can't understand every={e!r}; use '30m', '2h', 'hourly', 'daily 09:00', 'weekdays 09:00' or "
                         f"'<weekday> 09:00'")
    raise ValueError("when needs one of: at (ISO time), in_minutes, every")


def next_calendar(spec: dict, after: float) -> float:
    """Next local wall-clock HH:MM on an allowed weekday strictly after `after` (DST-safe via zoneinfo)."""
    tz = local_tz()
    hh, mm = map(int, spec["time"].split(":"))
    d = datetime.fromtimestamp(after, tz).date()
    for i in range(8):
        day = d + timedelta(days=i)
        cand = datetime(day.year, day.month, day.day, hh, mm, tzinfo=tz).timestamp()
        if day.weekday() in spec["days"] and cand > after:
            return cand
    raise ValueError("no valid day in schedule")


def next_run(kind: str, spec: dict, after: float) -> float | None:
    if kind == "once":
        return None
    if kind in ("interval", "condition"):
        return after + spec["seconds"]
    if kind == "calendar":
        return next_calendar(spec, after)
    raise ValueError(f"unknown kind {kind}")


def describe(kind: str, spec: dict) -> str:
    if kind == "once":
        return "once at " + datetime.fromtimestamp(spec["at"], local_tz()).strftime("%a %d %b %H:%M")
    if kind in ("interval", "condition"):
        s = spec["seconds"]
        return f"every {s // 3600}h" if s % 3600 == 0 else f"every {s // 60}m"
    days = spec["days"]
    label = "daily" if len(days) == 7 else "weekdays" if days == [0, 1, 2, 3, 4] else "weekends" if days == [5, 6] \
        else ", ".join(DAYS[d][:3] for d in days)
    return f"{label} at {spec['time']}"


# ------------------------------------------------------------------ scheduler
class Scheduler:
    def __init__(self, cfg: dict, db, bus: Bus, core=None, runner=None, permissions=None, notifier=None,
                 now: Callable[[], float] = time.time):
        self.cfg = {"tick_s": 1.0, "catchup_s": 3600, "timeout_s": 300, "max_retries": 2, "backoff_s": 30,
                    **cfg.get("scheduler", {})}
        self.db, self.bus, self.core, self.runner = db, bus, core, runner
        self.permissions, self.notifier, self.now = permissions, notifier, now
        self.running: dict[str, asyncio.Task] = {}
        db.executescript(SCHEMA)

    # ---------------------------------------------------------------- CRUD
    def create(self, name: str, when: dict, action: dict, approved_tools: list[str] | None = None,
               timeout_s: float | None = None, max_retries: int | None = None) -> dict:
        kind, spec, first = parse_when(when, self.now())
        if action.get("type") not in ("notify", "ask", "tool"):
            raise ValueError("action.type must be notify, ask or tool")
        # Idempotent: the same active job (name + action + schedule, one-shots within 2 min) isn't created twice.
        for r in self.db.execute("SELECT id FROM jobs WHERE status='active' AND name=? AND action=?",
                                 (name, json.dumps(action))).fetchall():
            j = self.get(r["id"])
            same = (j["kind"] == kind and (abs(j["spec"].get("at", 0) - spec.get("at", 0)) < 120 if kind == "once"
                                           else j["spec"] == spec))
            if same:
                j["deduplicated"] = True
                return j
        if action.get("check"):            # conditional job: poll the check on the interval, act on false → true
            kind = "condition"
            spec = {"seconds": spec.get("seconds", 300), "check": action["check"]}
            first = self.now()
        jid = new_id()
        self.db.execute("INSERT INTO jobs VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (jid, name, kind, json.dumps(spec), json.dumps(action), json.dumps(sorted(approved_tools or [])),
                         timeout_s or self.cfg["timeout_s"], self.cfg["max_retries"] if max_retries is None else max_retries,
                         self.cfg["backoff_s"], "active", first, None, None, 0, "{}", self.now()))
        return self.get(jid)

    def get(self, jid: str) -> dict | None:
        r = self.db.execute("SELECT * FROM jobs WHERE id=?", (jid,)).fetchone()
        if not r:
            return None
        d = dict(r)
        for k in ("spec", "action", "approved_tools", "state"):
            d[k] = json.loads(d[k] or "null")
        d["schedule"] = describe(d["kind"], d["spec"])
        return d

    def list(self, include_done: bool = False) -> list[dict]:
        q = "SELECT id FROM jobs" + ("" if include_done else " WHERE status IN ('active','paused')") + " ORDER BY next_run"
        return [self.get(r["id"]) for r in self.db.execute(q)]

    def runs(self, jid: str | None = None, limit: int = 20) -> list[dict]:
        if jid:
            rows = self.db.execute("SELECT * FROM job_runs WHERE job_id=? ORDER BY started DESC LIMIT ?", (jid, limit))
        else:
            rows = self.db.execute("SELECT * FROM job_runs ORDER BY started DESC LIMIT ?", (limit,))
        return [dict(r) for r in rows]

    def set_status(self, jid: str, status: str) -> bool:
        n = self.db.execute("UPDATE jobs SET status=? WHERE id=?", (status, jid)).rowcount
        if status == "cancelled" and jid in self.running:
            self.running[jid].cancel()
        return bool(n)

    # ---------------------------------------------------------------- loop
    def recover(self) -> dict:
        """After a restart: runs left 'running' are marked interrupted (and retried if allowed); missed jobs run once
        if within catch-up, otherwise move to their next slot."""
        now = self.now()
        interrupted = self.db.execute("UPDATE job_runs SET status='interrupted', finished=? WHERE status='running'",
                                      (now,)).rowcount
        # a one-shot that was mid-run when NACH died gets another chance
        self.db.execute("UPDATE jobs SET status='active', next_run=? WHERE status='running-once'", (now,))
        skipped = 0
        for r in self.db.execute("SELECT id, kind, spec, next_run FROM jobs WHERE status='active' AND next_run < ?",
                                 (now - self.cfg["catchup_s"],)).fetchall():
            nxt = next_run(r["kind"], json.loads(r["spec"]), now)
            if nxt is None:
                self.db.execute("UPDATE jobs SET status='done', last_status='skipped (missed while NACH was off)' WHERE id=?", (r["id"],))
            else:
                self.db.execute("UPDATE jobs SET next_run=? WHERE id=?", (nxt, r["id"]))
            skipped += 1
        return {"interrupted": interrupted, "skipped_missed": skipped}

    async def tick(self) -> list[str]:
        """Start every due job that isn't already running. Returns started job ids."""
        now = self.now()
        due = self.db.execute("SELECT id FROM jobs WHERE status='active' AND next_run <= ?", (now,)).fetchall()
        started = []
        for r in due:
            if r["id"] in self.running:
                continue
            t = asyncio.create_task(self._run(r["id"]))
            self.running[r["id"]] = t
            t.add_done_callback(lambda _t, jid=r["id"]: self.running.pop(jid, None))
            started.append(r["id"])
        return started

    async def run_forever(self, stop: asyncio.Event | None = None) -> None:
        log.info("scheduler recovered: %s", self.recover())
        stop = stop or asyncio.Event()
        while not stop.is_set():
            try:
                await self.tick()
            except Exception:
                log.exception("scheduler tick failed")
            try:
                await asyncio.wait_for(stop.wait(), self.cfg["tick_s"])
            except TimeoutError:
                pass
        for t in list(self.running.values()):
            t.cancel()

    async def run_now(self, jid: str) -> dict:
        """Force a run regardless of schedule (testing / `nach jobs run`)."""
        await self._run(jid, forced=True)
        return self.runs(jid, 1)[0]

    async def _run(self, jid: str, forced: bool = False) -> None:
        job = self.get(jid)
        if not job or (job["status"] != "active" and not forced):
            return
        # Advance the schedule first, so a crash mid-run can't make the job fire in a loop.
        nxt = next_run(job["kind"], job["spec"], self.now())
        if not forced:
            self.db.execute("UPDATE jobs SET next_run=?, status=? WHERE id=?",
                            (nxt, "active" if nxt is not None else "running-once", jid))
        attempt, status, output, error = 0, "failed", "", ""
        while True:
            attempt += 1
            rid = new_id()
            self.db.execute("INSERT INTO job_runs VALUES (?,?,?,?,?,?,?,?)", (rid, jid, self.now(), None, "running", attempt, "", ""))
            await self.bus.emit("job.started", rid, source="scheduler", job=jid, name=job["name"], attempt=attempt)
            try:
                output = await asyncio.wait_for(self._act(job, rid), job["timeout_s"])
                status, error = "ok", ""
            except asyncio.CancelledError:
                status, error = "cancelled", "cancelled"
                self._finish_run(rid, status, output, error)
                self._finish_job(jid, job, status, nxt, forced)
                raise
            except TimeoutError:
                status, error = "timeout", f"timed out after {job['timeout_s']:.0f}s"
            except Transient as e:
                status, error = "failed", f"transient: {e}"
            except Exception as e:
                status, error = "failed", f"{type(e).__name__}: {e}"
            self._finish_run(rid, status, output, error)
            await self.bus.emit(f"job.{status}", rid, source="scheduler", job=jid, name=job["name"], error=error[:300])
            retryable = status in ("timeout",) or error.startswith("transient")
            if status == "ok" or not retryable or attempt > job["max_retries"]:
                break
            await asyncio.sleep(job["backoff_s"] * attempt)
        self._finish_job(jid, job, status, nxt, forced)
        if status != "ok" and self.notifier:
            await self.notifier.notify(f"Scheduled job failed: {job['name']}", error[:200], priority="high",
                                       source="scheduler", key=f"jobfail:{jid}")

    def _finish_run(self, rid: str, status: str, output: str, error: str) -> None:
        self.db.execute("UPDATE job_runs SET finished=?, status=?, output=?, error=? WHERE id=?",
                        (self.now(), status, (output or "")[:4000], error[:2000], rid))

    def _finish_job(self, jid: str, job: dict, status: str, nxt: float | None, forced: bool) -> None:
        cur = self.get(jid)
        new_status = cur["status"]
        if cur["status"] == "running-once":
            new_status = "done"
        self.db.execute("UPDATE jobs SET last_run=?, last_status=?, fail_count=?, status=? WHERE id=?",
                        (self.now(), status, 0 if status == "ok" else job["fail_count"] + 1,
                         "cancelled" if status == "cancelled" else new_status, jid))

    # ---------------------------------------------------------------- actions
    async def _act(self, job: dict, rid: str) -> str:
        action = job["action"]
        grant = [t for t in job["approved_tools"] if self._grantable(t)]
        if self.permissions is not None:
            self.permissions.plan_grants[rid] = set(grant)
        try:
            if job["kind"] == "condition":
                return await self._condition(job, rid)
            return await self._perform(action, job, rid)
        finally:
            if self.permissions is not None:
                self.permissions.plan_grants.pop(rid, None)

    def _grantable(self, tool: str) -> bool:
        t = self.runner.tools.get(tool) if self.runner else None
        return bool(t) and t.risk <= 4

    async def _perform(self, action: dict, job: dict, rid: str) -> str:
        kind = action["type"]
        if kind == "notify":
            if not self.notifier:
                raise RuntimeError("no notifier")
            status, why = await self.notifier.notify(action.get("title") or job["name"], action.get("body", ""),
                                                     priority="user", source=f"job:{job['id']}")
            return f"notification {status} ({why})"
        if kind == "ask":
            try:
                resp = await self.core.run(Request(text=action["request"], channel="schedule", session_id=f"job:{job['id']}",
                                                   id=rid))
            except ModelError as e:
                raise Transient(str(e)) from e
            if not resp.ok:
                if "model" in resp.error or "unavailable" in resp.error:
                    raise Transient(resp.error)
                raise RuntimeError(resp.error)
            if self.notifier and action.get("notify", True):
                await self.notifier.notify(job["name"], resp.text[:400], priority="user", source=f"job:{job['id']}")
            return resp.text
        if kind == "tool":
            out = await self._tool(action["tool"], action.get("args", {}), rid)
            if not out.ok:
                if out.failure and out.failure.value == "transient":
                    raise Transient(out.error)
                raise RuntimeError(f"{out.failure}: {out.error}")
            return json.dumps(out.result, default=str)[:4000]
        raise ValueError(f"unknown action {kind}")

    async def _tool(self, name: str, args: dict, rid: str):
        from .tools import ToolContext
        from .verify import Recovery
        home = self.core.home if self.core else Path.home() / ".nach"
        ctx = self.core._tool_ctx(Request(text="", channel="schedule", id=rid)) if self.core else ToolContext(
            request_id=rid, session_id="schedule", channel="schedule", cfg={}, home=home, workspace=home / "workspace")
        return await self.runner.execute(ToolCall(name, args), ctx, Recovery())

    async def _condition(self, job: dict, rid: str) -> str:
        """Edge-triggered: the action fires only when the check goes false → true."""
        check = job["spec"]["check"]
        out = await self._tool(check["tool"], check.get("args", {}), rid)
        now_true = bool(out.ok)
        was_true = bool(job["state"].get("last"))
        self.db.execute("UPDATE jobs SET state=? WHERE id=?", (json.dumps({"last": now_true}), job["id"]))
        if now_true and not was_true:
            act = {k: v for k, v in job["action"].items() if k != "check"}
            return "condition met → " + await self._perform(act, job, rid)
        return f"condition {'still true' if now_true else 'false'}; nothing to do"
