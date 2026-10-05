"""Notifications and the attention gate. Everything NACH wants to tell the user unprompted goes through here, so
spam control lives in exactly one place.

Gate, in order:
  user-requested (reminders)     → always delivered
  duplicate key within window    → suppressed
  urgent                         → delivered (even in quiet hours / focus / over budget)
  quiet hours                    → held for the digest
  focus (meeting app in front)   → held for the digest
  low priority                   → batched into the digest
  hourly budget spent            → batched into the digest
  otherwise                      → delivered
Every decision is stored with its reason (`nach notifications`), so "why didn't NACH tell me?" has an answer.
"""
from __future__ import annotations

import asyncio
import json
import logging
import subprocess
import time
from datetime import datetime
from typing import Awaitable, Callable

from .bus import Bus
from .types import new_id

log = logging.getLogger("nach.notify")

SCHEMA = """
CREATE TABLE IF NOT EXISTS notifications (
    id TEXT PRIMARY KEY, ts REAL, title TEXT, body TEXT, priority TEXT, source TEXT, key TEXT,
    status TEXT, reason TEXT, action TEXT, delivered_ts REAL
);
CREATE INDEX IF NOT EXISTS notifications_ts ON notifications(ts);
"""
PRIORITIES = ("low", "normal", "high", "urgent", "user")


def macos_banner(title: str, body: str) -> None:
    esc = lambda s: s.replace("\\", "\\\\").replace('"', '\\"')
    script = f'display notification "{esc(body[:240])}" with title "NACH" subtitle "{esc(title[:80])}"'
    subprocess.run(["osascript", "-e", script], capture_output=True, timeout=10)


class Notifier:
    def __init__(self, cfg: dict, db, bus: Bus, deliver: Callable[[str, str], None] | None = None,
                 focus: Callable[[], Awaitable[bool]] | None = None, now: Callable[[], float] = time.time):
        p = cfg.get("proactivity", {})
        prof = cfg.get("personality", {}).get("proactivity", 85)
        self.cfg = {"budget_per_hour": p.get("budget_per_hour", max(1, round(prof / 100 * 7))),
                    "quiet_hours": p.get("quiet_hours", [23, 8]), "dedupe_s": p.get("dedupe_s", 3600),
                    "banners": p.get("banners", True)}
        self.db, self.bus, self.now = db, bus, now
        self.deliver_fn = deliver or (macos_banner if self.cfg["banners"] else (lambda t, b: None))
        self.focus = focus
        self.speak: Callable[[str], Awaitable[None]] | None = None      # set by an active voice session
        db.executescript(SCHEMA)

    def in_quiet_hours(self) -> bool:
        start, end = self.cfg["quiet_hours"]
        h = datetime.fromtimestamp(self.now()).hour
        return (h >= start or h < end) if start > end else (start <= h < end)

    def delivered_last_hour(self) -> int:
        return self.db.execute("SELECT count(*) FROM notifications WHERE status='delivered' AND priority!='user' "
                               "AND delivered_ts > ?", (self.now() - 3600,)).fetchone()[0]

    async def notify(self, title: str, body: str = "", priority: str = "normal", source: str = "",
                     key: str | None = None, action: dict | None = None) -> tuple[str, str]:
        """Returns (status, reason). status: delivered | held | batched | suppressed."""
        if priority not in PRIORITIES:
            priority = "normal"
        status, reason = await self._gate(priority, key)
        nid = new_id()
        self.db.execute("INSERT INTO notifications VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                        (nid, self.now(), title, body, priority, source, key, status, reason,
                         json.dumps(action) if action else None, self.now() if status == "delivered" else None))
        if status == "delivered":
            await self._deliver(title, body)
        await self.bus.emit("notify." + status, source="notify", id=nid, title=title, priority=priority, reason=reason)
        return status, reason

    async def _gate(self, priority: str, key: str | None) -> tuple[str, str]:
        if priority == "user":
            return "delivered", "you asked for this"
        if key and self.db.execute("SELECT 1 FROM notifications WHERE key=? AND ts > ? AND status!='suppressed' LIMIT 1",
                                   (key, self.now() - self.cfg["dedupe_s"])).fetchone():
            return "suppressed", "duplicate of a recent notification"
        if priority == "urgent":
            return "delivered", "urgent"
        if self.in_quiet_hours():
            return "held", "quiet hours"
        if self.focus and await self.focus():
            return "held", "you're in a meeting/focus app"
        if priority == "low":
            return "batched", "low priority → digest"
        if self.delivered_last_hour() >= self.cfg["budget_per_hour"]:
            return "batched", f"hourly attention budget ({self.cfg['budget_per_hour']}) used"
        return "delivered", "relevant and within budget"

    async def _deliver(self, title: str, body: str) -> None:
        try:
            await asyncio.to_thread(self.deliver_fn, title, body)
        except Exception as e:
            log.warning("banner delivery failed: %s", e)
        if self.speak:
            try:
                await self.speak(f"{title}. {body}" if body else title)
            except Exception as e:
                log.warning("spoken delivery failed: %s", e)

    async def flush_digest(self, force: bool = False) -> int:
        """Deliver held/batched items as one notification when the moment is right. Returns items included."""
        if not force and (self.in_quiet_hours() or (self.focus and await self.focus())):
            return 0
        rows = self.db.execute("SELECT id, title FROM notifications WHERE status IN ('held','batched') ORDER BY ts").fetchall()
        if not rows:
            return 0
        titles = [r["title"] for r in rows]
        body = "; ".join(titles[:5]) + (f" (+{len(titles) - 5} more)" if len(titles) > 5 else "")
        self.db.executemany("UPDATE notifications SET status='digested', delivered_ts=? WHERE id=?",
                            [(self.now(), r["id"]) for r in rows])
        nid = new_id()
        self.db.execute("INSERT INTO notifications VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                        (nid, self.now(), f"{len(rows)} things while you were busy", body, "normal", "digest", None,
                         "delivered", "digest", None, self.now()))
        await self._deliver(f"{len(rows)} things while you were busy", body)
        await self.bus.emit("notify.digest", source="notify", items=len(rows))
        return len(rows)

    def recent(self, limit: int = 30) -> list[dict]:
        rows = self.db.execute("SELECT * FROM notifications ORDER BY ts DESC LIMIT ?", (limit,)).fetchall()
        return [{**dict(r), "action": json.loads(r["action"]) if r["action"] else None} for r in reversed(rows)]

    def get(self, nid: str) -> dict | None:
        r = self.db.execute("SELECT * FROM notifications WHERE id=?", (nid,)).fetchone()
        return {**dict(r), "action": json.loads(r["action"]) if r["action"] else None} if r else None
