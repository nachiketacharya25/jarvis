"""Obsidian: the human-readable knowledge layer. The internal memory DB stays the machine source of truth.

Ownership rules (also written into the vault's README):
- NACH writes ONLY inside managed blocks:  <!-- nach:begin NAME --> … <!-- nach:end NAME -->
  Each line carries an Obsidian block id (^m-<memory id>) linking it to its memory.
- Human edits inside a managed block win. Changed lines update the memory, new lines become memories
  (confidence 1.0) and deleted lines archive the memory.
- Everything outside managed blocks, and everything under the ingest folders (Knowledge/), belongs to the human.
  NACH reads it and never edits it.
- Memories more private than `max_privacy` never leave the database.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import time
from dataclasses import dataclass
from pathlib import Path

from .bus import Bus
from .memory import PRIVACY, Item, Memory
from .types import Event

log = logging.getLogger("nach.obsidian")

SCHEMA = """
CREATE TABLE IF NOT EXISTS vault_blocks (
    path TEXT, block TEXT, ids TEXT, hash TEXT, mtime REAL, PRIMARY KEY (path, block));
CREATE TABLE IF NOT EXISTS vault_files (path TEXT PRIMARY KEY, hash TEXT, mtime REAL, keys TEXT);
"""

README = """---
type: system
nach: readme
---
# NACH vault

This vault is the human-readable side of NACH's memory. It is plain Markdown and works fine without NACH.

| Folder / file | Who writes it | What it holds |
|---|---|---|
| `Profile.md` | NACH (managed blocks) + you | Preferences, goals, how you do things, facts |
| `Projects/` | NACH (managed blocks) + you | One page per project NACH knows about |
| `Entities/` | NACH (managed blocks) + you | People, organisations and tools in your life |
| `Journal/` | NACH (managed blocks) + you | Notable events, one page per day |
| `Knowledge/` | **you only** | Notes you want NACH to know. NACH reads them and never edits them |

## Rules
- NACH only edits text between `<!-- nach:begin … -->` and `<!-- nach:end … -->`. Write anything you like outside those markers.
- Inside a managed block you can **edit** a line to correct it, **delete** a line so NACH stops believing it, or
  **add** a `- line` to teach NACH something. Your version always wins. The `^m-…` tags link lines to NACH's memory. Leave them in place.
- Add `nach: ignore` to a note's frontmatter to keep NACH out of it, and `privacy: sensitive` to mark it private.
- Sensitive memories (health, money, relationships) stay in NACH's local database and are never written here.
"""

BEGIN = re.compile(r"<!-- nach:begin (?P<name>[\w-]+) -->\n?(?P<body>.*?)<!-- nach:end (?P=name) -->", re.S)
LINE = re.compile(r"^\s*[-*]\s+(?P<text>.*?)(?:\s+\^m-(?P<id>[0-9a-f]{6,32}))?\s*$")
LINK_SUFFIX = re.compile(r"\s+—\s+\[\[[^\]]+\]\]$")

PROFILE_SECTIONS = {"preference": ("preferences", "Preferences"), "goal": ("goals", "Goals"),
                    "procedural": ("procedures", "How I do things"), "semantic": ("facts", "Facts")}


@dataclass
class Target:
    path: str          # vault-relative
    block: str
    kind: str          # memory kind feeding this block
    key: str | None    # exact key filter (project/entity pages), None = key-less items of that kind
    title: str
    ftype: str


def slug_title(key: str) -> str:
    name = key.split(":", 1)[-1]
    return re.sub(r"[\\/:*?\"<>|#^\[\]]", "", name.replace("-", " ").replace("_", " ")).strip().title() or "Untitled"


def frontmatter(text: str) -> dict[str, str]:
    """Minimal YAML frontmatter reader: top-level `key: value` scalars only."""
    m = re.match(r"^---\n(.*?)\n---\n", text, re.S)
    if not m:
        return {}
    out = {}
    for line in m.group(1).splitlines():
        if ":" in line and not line.startswith((" ", "\t", "-")):
            k, v = line.split(":", 1)
            out[k.strip()] = v.strip().strip("'\"")
    return out


def _hash(s: str) -> str:
    return hashlib.sha1(s.encode()).hexdigest()[:16]


class Vault:
    def __init__(self, cfg: dict, db, memory: Memory, bus: Bus):
        c = {"enabled": True, "vault": "~/vault-nach", "max_privacy": "personal", "ingest_dirs": ["Knowledge"],
             "chunk_chars": 1500, **cfg.get("obsidian", {})}
        self.cfg, self.db, self.memory, self.bus = c, db, memory, bus
        self.root = Path(c["vault"]).expanduser()
        self.allowed = set(PRIVACY[: PRIVACY.index(c["max_privacy"]) + 1])
        self.dirty: set[tuple[str, str | None]] = set()     # (kind, key) touched since last flush
        self.full = False
        db.executescript(SCHEMA)
        bus.on("memory.store", self._on_store)
        bus.on("memory.forget", lambda e: setattr(self, "full", True))
        bus.on("request.remembered", lambda e: self.flush())

    # ------------------------------------------------------------------ setup
    def init(self) -> None:
        for d in ("Projects", "Entities", "Journal", *self.cfg["ingest_dirs"]):
            (self.root / d).mkdir(parents=True, exist_ok=True)
        readme = self.root / "README.md"
        if not readme.exists():
            readme.write_text(README)
        (self.root / ".obsidian").mkdir(exist_ok=True)       # makes the folder open as a vault directly

    def _on_store(self, e: Event) -> None:
        self.dirty.add((e.payload.get("kind"), e.payload.get("key")))

    # ------------------------------------------------------------------ targets
    def _target_for(self, kind: str, key: str | None, created: float | None = None) -> Target | None:
        if kind == "project" and key:
            t = slug_title(key)
            return Target(f"Projects/{t}.md", "nach", kind, key, t, "project")
        if kind == "entity" and key:
            t = slug_title(key)
            return Target(f"Entities/{t}.md", "nach", kind, key, t, "entity")
        if kind == "episodic":
            day = time.strftime("%Y-%m-%d", time.localtime(created or time.time()))
            return Target(f"Journal/{day}.md", "nach", kind, f"day:{day}", day, "journal")
        if kind in PROFILE_SECTIONS:
            block, heading = PROFILE_SECTIONS[kind]
            return Target("Profile.md", block, kind, None, heading, "profile")
        return None

    def _items(self, t: Target) -> list[Item]:
        if t.ftype == "journal":
            day = t.title
            items = [i for i in self.memory.list("episodic", limit=10_000)
                     if time.strftime("%Y-%m-%d", time.localtime(i.created)) == day]
        elif t.key:
            items = [i for i in self.memory.list(t.kind, limit=10_000) if i.key == t.key]
        else:
            # Profile sections: everything of the kind that doesn't have its own page
            items = [i for i in self.memory.list(t.kind, limit=10_000) if not (i.key or "").startswith("note:")]
        return sorted((i for i in items if i.privacy in self.allowed), key=lambda i: i.created)

    def _all_targets(self) -> list[Target]:
        seen, out = set(), []
        for i in self.memory.list(limit=100_000):
            t = self._target_for(i.kind, i.key, i.created)
            if t and (t.path, t.block) not in seen:
                seen.add((t.path, t.block))
                out.append(t)
        for r in self.db.execute("SELECT path, block FROM vault_blocks").fetchall():   # blocks whose items all vanished
            if (r["path"], r["block"]) not in seen:
                seen.add((r["path"], r["block"]))
                out.append(self._target_from_state(r["path"], r["block"]))
        return [t for t in out if t]

    def _target_from_state(self, path: str, block: str) -> Target | None:
        if path == "Profile.md":
            kind = next(k for k, (b, _) in PROFILE_SECTIONS.items() if b == block)
            return self._target_for(kind, None)
        folder, name = path.split("/", 1)
        title = name[:-3]
        if folder == "Journal":
            return Target(path, block, "episodic", f"day:{title}", title, "journal")
        kind = {"Projects": "project", "Entities": "entity"}.get(folder)
        if not kind:
            return None
        key = next((i.key for i in self.memory.list(kind, include_archived=True, limit=10_000)
                    if i.key and slug_title(i.key) == title), None)
        return Target(path, block, kind, key, title, kind) if key else None

    # ------------------------------------------------------------------ sync
    async def flush(self) -> dict[str, int]:
        """Write dirty targets, reconcile human edits in managed files, ingest changed notes."""
        if not self.cfg["enabled"]:
            return {}
        self.init()
        if self.full:
            targets = self._all_targets()
        else:
            targets = [t for k in self.dirty if (t := self._target_for(k[0], k[1]))]
            # files a human touched since we last wrote them
            for r in self.db.execute("SELECT path, block, mtime FROM vault_blocks").fetchall():
                p = self.root / r["path"]
                if p.exists() and p.stat().st_mtime > (r["mtime"] or 0) + 0.001:
                    if t := self._target_from_state(r["path"], r["block"]):
                        targets.append(t)
        self.dirty.clear()
        self.full = False
        stats = {"blocks_written": 0, "human_edits": 0}
        done = set()
        for t in targets:
            if (t.path, t.block) in done:
                continue
            done.add((t.path, t.block))
            w, h = await self._sync_block(t)
            stats["blocks_written"] += w
            stats["human_edits"] += h
        stats.update(await self.ingest())
        if any(stats.values()):
            await self.bus.emit("vault.sync", source="obsidian", **stats)
        return stats

    async def sync(self) -> dict[str, int]:
        self.full = True
        return await self.flush()

    async def _sync_block(self, t: Target) -> tuple[int, int]:
        path = self.root / t.path
        path.parent.mkdir(parents=True, exist_ok=True)
        text = path.read_text() if path.exists() else self._new_file(t)
        state = self.db.execute("SELECT * FROM vault_blocks WHERE path=? AND block=?", (t.path, t.block)).fetchone()
        m = next((m for m in BEGIN.finditer(text) if m.group("name") == t.block), None)
        edits = 0
        if m and state and _hash(m.group("body")) != state["hash"]:
            edits = await self._reconcile(t, m.group("body"), json.loads(state["ids"]))
        items = self._items(t)
        body = "".join(self._line(i, t) for i in items)
        block = f"<!-- nach:begin {t.block} -->\n{body}<!-- nach:end {t.block} -->"
        if m:
            new = text[:m.start()] + block + text[m.end():]
        else:
            heading = f"\n## {t.title}\n" if t.ftype == "profile" else "\n"
            new = text.rstrip("\n") + "\n" + heading + block + "\n"
        fm = re.match(r"^---\n.*?\n---\n", new, re.S)
        if fm:   # bump `updated:` inside the frontmatter only — never touch the human's text
            head = re.sub(r"^updated: .*$", f"updated: {time.strftime('%Y-%m-%d')}", fm.group(0), count=1, flags=re.M)
            new = head + new[fm.end():]
        written = 0
        if new != text or not path.exists():
            path.write_text(new)
            written = 1
        self.db.execute("INSERT OR REPLACE INTO vault_blocks VALUES (?,?,?,?,?)",
                        (t.path, t.block, json.dumps([i.id for i in items]), _hash(body), path.stat().st_mtime))
        return written, edits

    def _new_file(self, t: Target) -> str:
        today = time.strftime("%Y-%m-%d")
        head = {"profile": "# Profile\n\nWhat NACH knows about you. Edit freely (see README).\n",
                "journal": f"# {t.title}\n",
                "project": f"# {t.title}\n\n## What NACH knows\n",
                "entity": f"# {t.title}\n\n## What NACH knows\n"}[t.ftype]
        return f"---\ntype: {t.ftype}\ncreated: {today}\nupdated: {today}\ntags: [nach/{t.ftype}]\n---\n{head}"

    def _line(self, i: Item, t: Target) -> str:
        link = ""
        if t.ftype == "journal" and i.key and i.key.startswith(("project:", "person:", "org:", "tool:")):
            folder = "Projects" if i.key.startswith("project:") else "Entities"
            link = f" — [[{folder}/{slug_title(i.key)}|{slug_title(i.key)}]]"
        text = " ".join(i.content.split())     # one memory = one line
        return f"- {text}{link} ^m-{i.id}\n"

    async def _reconcile(self, t: Target, body: str, written_ids: list[str]) -> int:
        """A human edited a managed block. Their version wins."""
        seen, edits = set(), 0
        for raw in body.splitlines():
            m = LINE.match(raw)
            if not m or not m.group("text").strip():
                continue
            text = LINK_SUFFIX.sub("", m.group("text")).strip()
            mid = m.group("id")
            if mid and (it := self.memory.get(mid)):
                seen.add(mid)
                if it.content.strip() != text:
                    await self.memory.update(mid, content=text, source=f"obsidian:{t.path}", confidence=1.0)
                    edits += 1
                if it.archived:     # human restored an archived line
                    self.db.execute("UPDATE memory SET archived=0 WHERE id=?", (mid,))
            else:
                key = t.key if t.ftype in ("project", "entity") else None
                await self.memory.remember(text, t.kind, key=None if t.ftype == "profile" else key,
                                           confidence=1.0, importance=0.7, source=f"obsidian:{t.path}")
                edits += 1
        for mid in set(written_ids) - seen:
            self.memory.archive(mid, reason=f"removed by user in {t.path}")
            edits += 1
        if edits:
            await self.bus.emit("vault.human_edit", source="obsidian", path=t.path, block=t.block, changes=edits)
        return edits

    # ------------------------------------------------------------------ ingestion (human notes → memory)
    async def ingest(self) -> dict[str, int]:
        stats = {"notes_ingested": 0, "notes_removed": 0}
        present = set()
        for d in self.cfg["ingest_dirs"]:
            base = self.root / d
            for p in sorted(base.rglob("*.md")) if base.exists() else []:
                rel = str(p.relative_to(self.root))
                present.add(rel)
                st = p.stat()
                row = self.db.execute("SELECT * FROM vault_files WHERE path=?", (rel,)).fetchone()
                if row and row["mtime"] == st.st_mtime:
                    continue
                text = p.read_text(errors="replace")
                h = _hash(text)
                if row and row["hash"] == h:
                    self.db.execute("UPDATE vault_files SET mtime=? WHERE path=?", (st.st_mtime, rel))
                    continue
                fm = frontmatter(text)
                old_keys = set(json.loads(row["keys"])) if row else set()
                keys = set()
                if fm.get("nach") != "ignore":
                    privacy = fm.get("privacy", "personal")
                    privacy = privacy if privacy in PRIVACY else "personal"
                    for heading, chunk in self._chunks(p.stem, text):
                        key = f"note:{rel}#{heading}"
                        keys.add(key)
                        mid, action = await self.memory.remember(
                            f"{p.stem} › {heading}: {chunk}" if heading else f"{p.stem}: {chunk}", "semantic",
                            key=key, confidence=1.0, importance=0.6, privacy=privacy, source=f"obsidian:{rel}")
                        if action != "updated":
                            stats["notes_ingested"] += 1
                stats["notes_removed"] += self._archive_keys(old_keys - keys, rel)
                self.db.execute("INSERT OR REPLACE INTO vault_files VALUES (?,?,?,?)", (rel, h, st.st_mtime, json.dumps(sorted(keys))))
        for r in self.db.execute("SELECT path, keys FROM vault_files").fetchall():
            if r["path"] not in present:
                stats["notes_removed"] += self._archive_keys(set(json.loads(r["keys"])), r["path"])
                self.db.execute("DELETE FROM vault_files WHERE path=?", (r["path"],))
        return stats

    def _archive_keys(self, keys: set[str], rel: str) -> int:
        n = 0
        for i in self.memory.list("semantic", source_prefix=f"obsidian:{rel}", limit=10_000):
            if i.key in keys:
                self.memory.archive(i.id, reason=f"removed from {rel}")
                n += 1
        return n

    def _chunks(self, title: str, text: str):
        """Split by headings; long sections split by paragraphs. Yields (heading path, text)."""
        text = re.sub(r"^---\n.*?\n---\n", "", text, count=1, flags=re.S)
        heading, buf = "", []
        size = self.cfg["chunk_chars"]

        def emit(h, lines):
            body = "\n".join(lines).strip()
            if not body:
                return
            parts, cur = [], ""
            for para in re.split(r"\n\s*\n", body):
                if cur and len(cur) + len(para) > size:
                    parts.append(cur)
                    cur = ""
                cur = f"{cur}\n\n{para}" if cur else para
            parts.append(cur)
            for n, part in enumerate(parts):
                yield (h if len(parts) == 1 else f"{h} ({n + 1})"), part.strip()

        for line in text.splitlines():
            m = re.match(r"^(#{1,6})\s+(.*)", line)
            if m:
                yield from emit(heading, buf)
                heading, buf = m.group(2).strip(), []
            else:
                buf.append(line)
        yield from emit(heading, buf)
