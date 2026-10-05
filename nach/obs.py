"""Observability: structured logs + a persisted trace of every bus event, secrets redacted."""
from __future__ import annotations

import json
import logging
import re
import sqlite3
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

from .types import Event

SCHEMA = """
CREATE TABLE IF NOT EXISTS trace (
    id TEXT PRIMARY KEY, ts REAL, type TEXT, request_id TEXT, source TEXT, payload TEXT
);
CREATE INDEX IF NOT EXISTS trace_req ON trace(request_id);
CREATE INDEX IF NOT EXISTS trace_ts ON trace(ts);
"""

# Key names that hold secrets (access_token, api-key, password…) — but not counters like prompt_tokens.
_SECRET_KEY = re.compile(r"(^|[_-])(pass(word|wd)?|secret|token|api[_-]?key|apikey|authorization|cookie|"
                         r"credentials?|private[_-]?key|session[_-]?id)$", re.I)
_SECRET_VAL = re.compile(r"\b(sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|xox[abprs]-[A-Za-z0-9-]{10,}|AKIA[0-9A-Z]{16})\b")


def redact(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {k: "[redacted]" if _SECRET_KEY.search(str(k)) else redact(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [redact(v) for v in obj]
    if isinstance(obj, str):
        return _SECRET_VAL.sub("[redacted]", obj)
    return obj


class _JsonFormatter(logging.Formatter):
    def format(self, r: logging.LogRecord) -> str:
        d = {"ts": round(r.created, 3), "level": r.levelname, "logger": r.name, "msg": r.getMessage()}
        if r.exc_info:
            d["exc"] = self.formatException(r.exc_info)
        return json.dumps(redact(d))


def setup_logging(home: Path, level: str = "INFO") -> None:
    logs = home / "logs"
    logs.mkdir(exist_ok=True)
    root = logging.getLogger("nach")
    if root.handlers:
        return
    h = RotatingFileHandler(logs / "nach.log", maxBytes=5_000_000, backupCount=3)
    h.setFormatter(_JsonFormatter())
    root.addHandler(h)
    root.setLevel(level)
    root.propagate = False


class Trace:
    """Bus sink. Every event lands here, so `nach trace` can explain any request after the fact."""

    def __init__(self, con: sqlite3.Connection):
        self.con = con
        con.executescript(SCHEMA)

    def __call__(self, e: Event) -> None:
        self.con.execute(
            "INSERT OR IGNORE INTO trace VALUES (?,?,?,?,?,?)",
            (e.id, e.ts, e.type, e.request_id, e.source, json.dumps(redact(e.payload), default=str)),
        )

    def for_request(self, request_id: str) -> list[dict]:
        rows = self.con.execute(
            "SELECT * FROM trace WHERE request_id=? ORDER BY ts", (request_id,)).fetchall()
        return [self._row(r) for r in rows]

    def recent(self, limit: int = 50, type_prefix: str = "") -> list[dict]:
        rows = self.con.execute(
            "SELECT * FROM trace WHERE type LIKE ? ORDER BY ts DESC LIMIT ?",
            (type_prefix + "%", limit)).fetchall()
        return [self._row(r) for r in reversed(rows)]

    def last_request_id(self) -> str | None:
        r = self.con.execute(
            "SELECT request_id FROM trace WHERE type='request.received' ORDER BY ts DESC LIMIT 1").fetchone()
        return r["request_id"] if r else None

    @staticmethod
    def _row(r: sqlite3.Row) -> dict:
        return {**dict(r), "payload": json.loads(r["payload"])}
