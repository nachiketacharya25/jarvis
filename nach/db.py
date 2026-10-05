"""One SQLite file for all machine state. Each subsystem owns its tables (CREATE IF NOT EXISTS)."""
from __future__ import annotations

import sqlite3
from pathlib import Path


def connect(path: Path | str) -> sqlite3.Connection:
    # ponytail: one shared connection used from the event loop thread; writes are tiny.
    # Move to a writer thread/queue if profiling shows loop stalls.
    con = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA synchronous=NORMAL")
    con.execute("PRAGMA foreign_keys=ON")
    return con
