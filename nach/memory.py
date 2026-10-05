"""Memory engine: local, machine-readable long-term memory.

Kinds: working (the session history kept by Core, never stored here), episodic, semantic, procedural,
preference, project, goal, entity.
Lifecycle: capture → classify → worth storing? → store (dedupe/update/supersede) → retrieve → update →
expire/archive.
Every row records provenance (source), confidence, a privacy class and timestamps. Secrets are refused and
belong in the Keychain.
"""
from __future__ import annotations

import json
import logging
import math
import re
import time
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .bus import Bus
from .models import ModelError, Models
from .types import Intent, Message, Request, Response, new_id

log = logging.getLogger("nach.memory")

KINDS = ("episodic", "semantic", "procedural", "preference", "project", "goal", "entity")
PRIVACY = ("public", "personal", "sensitive", "secret")      # ordered: higher = more restricted

SCHEMA = """
CREATE TABLE IF NOT EXISTS memory (
    id TEXT PRIMARY KEY, kind TEXT NOT NULL, key TEXT, content TEXT NOT NULL,
    importance REAL DEFAULT 0.5, confidence REAL DEFAULT 0.8, privacy TEXT DEFAULT 'personal',
    source TEXT, created REAL, updated REAL, last_accessed REAL, access_count INTEGER DEFAULT 0,
    expires_at REAL, archived INTEGER DEFAULT 0, embedding BLOB, meta TEXT DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS memory_kind ON memory(kind, archived);
CREATE INDEX IF NOT EXISTS memory_key ON memory(key);
CREATE VIRTUAL TABLE IF NOT EXISTS memory_fts USING fts5(content, key, content='memory', content_rowid='rowid');
CREATE TRIGGER IF NOT EXISTS memory_ai AFTER INSERT ON memory BEGIN
    INSERT INTO memory_fts(rowid, content, key) VALUES (new.rowid, new.content, new.key); END;
CREATE TRIGGER IF NOT EXISTS memory_ad AFTER DELETE ON memory BEGIN
    INSERT INTO memory_fts(memory_fts, rowid, content, key) VALUES ('delete', old.rowid, old.content, old.key); END;
CREATE TRIGGER IF NOT EXISTS memory_au AFTER UPDATE OF content, key ON memory BEGIN
    INSERT INTO memory_fts(memory_fts, rowid, content, key) VALUES ('delete', old.rowid, old.content, old.key);
    INSERT INTO memory_fts(rowid, content, key) VALUES (new.rowid, new.content, new.key); END;
"""

# Things that must never be written to memory (they belong in the Keychain, or nowhere).
_SECRET = re.compile(
    r"\b(password|passwd|passcode|pin|otp|cvv|api[_ -]?key|secret key|private key|seed phrase|recovery phrase)\b\s*"
    r"(is|:|=|was)\s*\S+|"
    r"\b(sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}|xox[abprs]-[A-Za-z0-9-]{10,})\b|"
    r"\b(?:\d[ -]?){13,19}\b|"                         # card-like digit runs
    r"\b\d{4}\s?\d{4}\s?\d{4}\b|"                      # Aadhaar-like
    r"\b[A-Z]{5}\d{4}[A-Z]\b",                        # PAN
    re.I)


def looks_secret(text: str) -> bool:
    return bool(_SECRET.search(text))


# Privacy floor for model-extracted memories: small models under-label these (observed: physio/knee → "personal").
_SENSITIVE = re.compile(
    r"\b(doctor|physio\w*|therap(y|ist)|diagnos\w*|medica(tion|l)|prescription|surgery|hospital|illness|injur\w*|"
    r"pain|symptoms?|anxiety|depress\w*|adhd|diabet\w*|blood (pressure|sugar)|pregnan\w*|mental health|"
    r"salary|income|debt|loan|emi|credit score|bank balance|net worth|portfolio|investments?|tax(es)?|"
    r"divorce|break-?up|dating|girlfriend|boyfriend|affair|religio\w*|home address|lives at)\b", re.I)

# "my colleague Arjun …" → a durable entity. Small extractors keep missing these (D10).
_RELATION = re.compile(
    r"\bmy (colleague|co-?worker|teammate|manager|boss|report|co-?founder|friend|best friend|roommate|flatmate|mentor|"
    r"client|landlord|doctor|accountant|lawyer|sister|brother|mother|mom|mum|father|dad|wife|husband|partner|"
    r"girlfriend|boyfriend|son|daughter|cousin|uncle|aunt|grand(?:mother|father|ma|pa))\s+([A-Z][a-z]+)\b")
_INTIMATE = {"girlfriend", "boyfriend", "partner", "wife", "husband"}


@dataclass
class Item:
    id: str
    kind: str
    content: str
    key: str | None = None
    importance: float = 0.5
    confidence: float = 0.8
    privacy: str = "personal"
    source: str = ""
    created: float = 0.0
    updated: float = 0.0
    access_count: int = 0
    expires_at: float | None = None
    archived: bool = False
    meta: dict[str, Any] = field(default_factory=dict)
    score: float = 0.0

    @classmethod
    def from_row(cls, r) -> "Item":
        return cls(id=r["id"], kind=r["kind"], content=r["content"], key=r["key"], importance=r["importance"],
                   confidence=r["confidence"], privacy=r["privacy"], source=r["source"] or "",
                   created=r["created"], updated=r["updated"], access_count=r["access_count"],
                   expires_at=r["expires_at"], archived=bool(r["archived"]), meta=json.loads(r["meta"] or "{}"))


EXTRACT_SCHEMA = {
    "type": "object",
    "properties": {"memories": {"type": "array", "items": {
        "type": "object",
        "properties": {
            "kind": {"type": "string", "enum": list(KINDS)},
            "key": {"type": "string"},
            "content": {"type": "string"},
            "importance": {"type": "number"},
            "confidence": {"type": "number"},
            "privacy": {"type": "string", "enum": ["public", "personal", "sensitive"]},
            "ttl_days": {"type": "number"},
        },
        "required": ["kind", "key", "content", "importance", "confidence", "privacy", "ttl_days"]}}},
    "required": ["memories"],
}

EXTRACT_PROMPT = """You decide what a personal assistant should remember long-term about its user from one exchange.
Store ONLY durable information that will be useful in future conversations, stated or clearly implied BY THE USER:
- preference: how the user likes things done ("prefers dark mode", "wants short answers")
- project: facts about the user's projects (name them in key, e.g. "project:meridian")
- goal: what the user is trying to achieve
- entity: people, organisations, tools in the user's life (key e.g. "person:priya")
- procedural: how the user does a recurring task ("deploys with `make ship` on Fridays")
- semantic: other stable facts about the user or their world
- episodic: a notable event worth recalling later ("shipped Meridian v2 on 2026-10-05"), not routine chat
Rules:
- Most exchanges contain NOTHING worth storing. Return {"memories": []} for chit-chat, questions, general knowledge.
- Never store the assistant's own claims or general world knowledge.
- Never store passwords, keys, card numbers, ID numbers, or other credentials.
- content: one standalone sentence in third person ("The user ..."), with concrete names and dates.
- key: a short stable subject id like "pref:editor-theme", "project:meridian", "person:priya", or "" if none.
- importance 0..1 (how much this matters later); confidence 0..1 (how sure it is true).
- privacy: public | personal | sensitive (health, finances, relationships, location → sensitive).
- ttl_days: 0 if durable, else how many days it stays true ("travelling this week" → 7).
- If the user says "remember ...", store it with confidence 1.0.
- Split durable facts from temporary ones. Example — "my colleague Arjun is reviewing the auth code this week" →
  {"kind":"entity","key":"person:arjun","content":"Arjun is the user's colleague.","ttl_days":0, ...} and
  {"kind":"episodic","key":"person:arjun","content":"Arjun is reviewing the user's auth code (week of <date>).","ttl_days":7, ...}
- Example — "what's the capital of France?" → {"memories": []}"""

_SMALLTALK = re.compile(r"^(hi|hey|hello|yo|thanks|thank you|ok|okay|cool|nice|lol|good (morning|night))\b[\s!.?]*$", re.I)
_REMEMBER = re.compile(r"\b(remember|don'?t forget|note that|keep in mind|fyi|from now on|always|never)\b", re.I)
_SELF = re.compile(r"\b(i|i'm|im|i've|i'd|i'll|my|me|mine|we|we're|our|us)\b", re.I)
_QUESTION = re.compile(r"\?\s*$|^(what|who|whom|where|when|why|how|which|is|are|do|does|did|can|could|should|would|will)\b", re.I)
_COMMAND = re.compile(r"^(please\s+)?(write|explain|tell|show|give|list|summari[sz]e|translate|calculate|convert|compare|"
                      r"find|search|open|run|make|create|fix|draft|generate|help|describe|define)\b", re.I)


class Memory:
    def __init__(self, cfg: dict, db, models: Models, bus: Bus):
        self.cfg = {"dedupe_similarity": 0.85, "min_similarity": 0.5, "recall_k": 6, "capture": True,
                    "extract_model": "fast", "max_prompt_privacy": "sensitive", "recency_days": 90,
                    "archive_after_days": 180, "query_instruction":
                        "Instruct: Given a user's message, retrieve relevant memories about the user\nQuery: ",
                    **cfg.get("memory", {})}
        self.db, self.models, self.bus = db, models, bus
        db.executescript(SCHEMA)

    # ------------------------------------------------------------------ embeddings
    async def _embed(self, texts: list[str]) -> list[np.ndarray] | None:
        try:
            vs = np.asarray(await self.models.embed(texts), dtype=np.float32)
        except ModelError as e:
            log.warning("embedding unavailable, falling back to keyword search: %s", e)
            return None
        vs /= np.linalg.norm(vs, axis=1, keepdims=True) + 1e-9
        return list(vs)

    def _vectors(self, where: str = "archived=0", args: tuple = ()) -> tuple[list[str], np.ndarray | None]:
        rows = self.db.execute(f"SELECT id, embedding FROM memory WHERE embedding IS NOT NULL AND {where}", args).fetchall()
        if not rows:
            return [], None
        # ponytail: brute-force cosine over all rows; fine to ~100k memories. Add an ANN index past that.
        return [r["id"] for r in rows], np.frombuffer(b"".join(r["embedding"] for r in rows), dtype=np.float32).reshape(len(rows), -1)

    # ------------------------------------------------------------------ store
    async def remember(self, content: str, kind: str = "semantic", *, key: str | None = None,
                       importance: float = 0.5, confidence: float = 0.8, privacy: str = "personal",
                       source: str = "user", ttl_days: float = 0, meta: dict | None = None,
                       request_id: str = "") -> tuple[str | None, str]:
        """Store with dedupe. Returns (id, action): inserted | updated | superseded | rejected:<why>."""
        content = content.strip()
        if kind not in KINDS:
            raise ValueError(f"unknown memory kind {kind!r}")
        if privacy not in PRIVACY:
            raise ValueError(f"unknown privacy class {privacy!r}")
        if not content:
            return None, "rejected:empty"
        if privacy == "secret" or looks_secret(content):
            await self.bus.emit("memory.rejected", request_id, source="memory", reason="looks like a secret", kind=kind)
            return None, "rejected:secret"
        now = time.time()
        expires = now + ttl_days * 86400 if ttl_days else None
        meta = dict(meta or {})
        vec = (await self._embed([content]) or [None])[0]

        # Same key → same subject. Same content → refresh; different → supersede the old belief.
        existing = None
        if key:
            r = self.db.execute("SELECT * FROM memory WHERE key=? AND kind=? AND archived=0 ORDER BY updated DESC LIMIT 1",
                                (key, kind)).fetchone()
            existing = Item.from_row(r) if r else None
        if existing is None and vec is not None:
            ids, mat = self._vectors("archived=0 AND kind=?", (kind,))
            if mat is not None:
                sims = mat @ vec
                i = int(sims.argmax())
                if sims[i] >= self.cfg["dedupe_similarity"]:
                    existing = self.get(ids[i])
        if existing:
            same = existing.content.lower() == content.lower() or (
                vec is not None and self._sim(existing.id, vec) >= self.cfg["dedupe_similarity"])
            if same or not key:
                sources = list(dict.fromkeys(existing.meta.get("sources", [existing.source]) + [source]))
                self.db.execute(
                    "UPDATE memory SET content=?, importance=max(importance,?), confidence=min(1.0, max(confidence,?) + 0.05),"
                    " privacy=?, updated=?, expires_at=?, embedding=coalesce(?, embedding), meta=? WHERE id=?",
                    (content, importance, confidence, _stricter(existing.privacy, privacy), now, expires,
                     vec.tobytes() if vec is not None else None, json.dumps({**existing.meta, **meta, "sources": sources}),
                     existing.id))
                await self.bus.emit("memory.store", request_id, source="memory", action="updated", id=existing.id,
                                    kind=kind, key=key, content=content[:200])
                return existing.id, "updated"
            meta["supersedes"] = existing.id
            self.archive(existing.id, reason=f"superseded by newer {source}")
            action = "superseded"
        else:
            action = "inserted"
        mid = new_id()
        self.db.execute(
            "INSERT INTO memory (id, kind, key, content, importance, confidence, privacy, source, created, updated,"
            " last_accessed, expires_at, embedding, meta) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (mid, kind, key, content, importance, confidence, privacy, source, now, now, now, expires,
             vec.tobytes() if vec is not None else None, json.dumps(meta)))
        await self.bus.emit("memory.store", request_id, source="memory", action=action, id=mid, kind=kind, key=key,
                            content=content[:200], privacy=privacy)
        return mid, action

    def _sim(self, mid: str, vec: np.ndarray) -> float:
        r = self.db.execute("SELECT embedding FROM memory WHERE id=?", (mid,)).fetchone()
        return float(np.frombuffer(r["embedding"], dtype=np.float32) @ vec) if r and r["embedding"] else 0.0

    # ------------------------------------------------------------------ retrieve
    async def recall(self, query: str, k: int | None = None, kinds: list[str] | None = None,
                     max_privacy: str | None = None, request_id: str = "") -> list[Item]:
        """Hybrid retrieval: vector similarity + FTS keyword hits, weighted by importance, recency, confidence."""
        k = k or self.cfg["recall_k"]
        allowed = PRIVACY[: PRIVACY.index(max_privacy or self.cfg["max_prompt_privacy"]) + 1]
        now = time.time()
        filt = f"archived=0 AND (expires_at IS NULL OR expires_at>?) AND privacy IN ({','.join('?' * len(allowed))})"
        args: tuple = (now, *allowed)
        if kinds:
            filt += f" AND kind IN ({','.join('?' * len(kinds))})"
            args += tuple(kinds)

        sims: dict[str, float] = {}
        qv = await self._embed([self.cfg["query_instruction"] + query])
        if qv:
            ids, mat = self._vectors(filt, args)
            if mat is not None:
                for i, s in zip(ids, mat @ qv[0]):
                    if s >= self.cfg["min_similarity"]:
                        sims[i] = float(s)
        words = [w for w in re.findall(r"\w{3,}", query.lower())][:12]
        if words:
            fts = " OR ".join(f'"{w}"' for w in words)
            for r in self.db.execute(
                    f"SELECT m.id FROM memory_fts f JOIN memory m ON m.rowid=f.rowid WHERE memory_fts MATCH ? AND {filt} "
                    "ORDER BY bm25(memory_fts) LIMIT 20", (fts, *args)).fetchall():
                # keyword hit: a floor score, or a small boost if the vector also found it
                sims[r["id"]] = sims[r["id"]] + 0.05 if r["id"] in sims else max(sims.get(r["id"], 0), self.cfg["min_similarity"])

        items = []
        for mid, s in sims.items():
            it = self.get(mid)
            if not it:
                continue
            recency = math.exp(-(now - it.updated) / 86400 / self.cfg["recency_days"])
            it.score = round(0.65 * s + 0.15 * it.importance + 0.1 * recency + 0.1 * it.confidence, 4)
            items.append(it)
        items.sort(key=lambda i: -i.score)
        items = items[:k]
        if items:
            self.db.executemany("UPDATE memory SET last_accessed=?, access_count=access_count+1 WHERE id=?",
                                [(now, i.id) for i in items])
        await self.bus.emit("memory.recall", request_id, source="memory", query=query[:200],
                            hits=[{"id": i.id, "kind": i.kind, "score": i.score, "content": i.content[:120]} for i in items])
        return items

    # ------------------------------------------------------------------ CRUD
    def get(self, mid: str) -> Item | None:
        r = self.db.execute("SELECT * FROM memory WHERE id=?", (mid,)).fetchone()
        return Item.from_row(r) if r else None

    def list(self, kind: str | None = None, include_archived: bool = False, source_prefix: str | None = None,
             limit: int = 100) -> list[Item]:
        q, a = "SELECT * FROM memory WHERE 1=1", []
        if kind:
            q += " AND kind=?"
            a.append(kind)
        if not include_archived:
            q += " AND archived=0"
        if source_prefix:
            q += " AND source LIKE ?"
            a.append(source_prefix + "%")
        return [Item.from_row(r) for r in self.db.execute(q + " ORDER BY updated DESC LIMIT ?", (*a, limit))]

    async def update(self, mid: str, content: str | None = None, source: str = "user", **fields) -> bool:
        it = self.get(mid)
        if not it:
            return False
        if content is not None and looks_secret(content):
            raise ValueError("refusing to store something that looks like a secret")
        sets = {k: v for k, v in fields.items() if k in ("importance", "confidence", "privacy", "key", "expires_at")}
        sets["updated"] = time.time()
        if content is not None and content != it.content:
            sets["content"] = content
            vec = await self._embed([content])
            if vec:
                sets["embedding"] = vec[0].tobytes()
            sources = list(dict.fromkeys(it.meta.get("sources", [it.source]) + [source]))
            sets["meta"] = json.dumps({**it.meta, "sources": sources})
        self.db.execute(f"UPDATE memory SET {', '.join(f'{k}=?' for k in sets)} WHERE id=?", (*sets.values(), mid))
        await self.bus.emit("memory.store", source="memory", action="edited", id=mid, kind=it.kind, key=it.key)
        return True

    def archive(self, mid: str, reason: str = "") -> None:
        it = self.get(mid)
        if it:
            self.db.execute("UPDATE memory SET archived=1, updated=?, meta=? WHERE id=?",
                            (time.time(), json.dumps({**it.meta, "archived_reason": reason}), mid))

    async def forget(self, mid: str, request_id: str = "") -> bool:
        """Hard delete — gone from the DB and the search index."""
        n = self.db.execute("DELETE FROM memory WHERE id=?", (mid,)).rowcount
        if n:
            await self.bus.emit("memory.forget", request_id, source="memory", id=mid)
        return bool(n)

    def maintain(self, now: float | None = None) -> dict[str, int]:
        """Expire past-TTL rows; archive stale, low-value episodic memories nobody recalls."""
        now = now or time.time()
        expired = self.db.execute("UPDATE memory SET archived=1 WHERE archived=0 AND expires_at IS NOT NULL AND expires_at<=?",
                                  (now,)).rowcount
        cutoff = now - self.cfg["archive_after_days"] * 86400
        stale = self.db.execute(
            "UPDATE memory SET archived=1 WHERE archived=0 AND kind='episodic' AND importance<0.6 AND "
            "last_accessed<? AND access_count<3", (cutoff,)).rowcount
        return {"expired": expired, "archived_stale": stale}

    # ------------------------------------------------------------------ capture (lifecycle entry)
    def worth_extracting(self, req: Request, intent: Intent | None = None) -> bool:
        """Gate before spending a model call. Self-disclosure and statements are what memory is for;
        questions and commands about the world usually aren't. Complexity is irrelevant here."""
        if not self.cfg["capture"] or req.channel in ("event", "schedule"):
            return False
        t = req.text.strip()
        if _SMALLTALK.match(t) or len(t) < 12:
            return False
        if _REMEMBER.search(t) or _SELF.search(t):
            return True
        return not (_QUESTION.search(t) or _COMMAND.search(t))

    async def capture(self, req: Request, resp: Response) -> list[tuple[str | None, str]]:
        """Classify one exchange and store what's worth keeping."""
        if not self.worth_extracting(req, resp.intent):
            return []
        key = self.cfg["extract_model"]
        if key not in self.models.specs or not self.models.is_available(key):
            return []
        msgs = [Message("system", EXTRACT_PROMPT),
                Message("user", f"Date: {time.strftime('%Y-%m-%d')}\nUSER: {req.text[:4000]}\nASSISTANT: {resp.text[:1500]}")]
        try:
            r = await self.models.complete(key, msgs, schema=EXTRACT_SCHEMA)
            found = json.loads(r.content).get("memories", [])
        except (ModelError, json.JSONDecodeError, AttributeError) as e:
            log.warning("memory extraction failed: %s", e)
            await self.bus.emit("memory.capture_failed", req.id, source="memory", error=str(e)[:200])
            return []
        out, src = [], f"conversation:{req.id}"
        for rel, name in _RELATION.findall(req.text):          # deterministic first; richer model output may update it
            out.append(await self.remember(
                f"{name} is the user's {rel.lower()}.", "entity", key=f"person:{name.lower()}", importance=0.6,
                confidence=0.9, privacy="sensitive" if rel.lower() in _INTIMATE else "personal",
                source=src, request_id=req.id))
        for m in found[:8]:
            try:
                privacy = m.get("privacy", "personal")
                if privacy in ("public", "personal") and _SENSITIVE.search(m["content"] + " " + req.text[:500]):
                    privacy = "sensitive"
                out.append(await self.remember(
                    m["content"], m["kind"], key=(m.get("key") or None), importance=_clip(m.get("importance", 0.5)),
                    confidence=_clip(m.get("confidence", 0.7)), privacy=privacy,
                    ttl_days=max(0.0, float(m.get("ttl_days") or 0)), source=src, request_id=req.id))
            except (ValueError, KeyError, TypeError) as e:
                log.warning("bad extracted memory %r: %s", m, e)
        return out

    def standing(self, limit: int = 6) -> list[Item]:
        """Preferences that apply to every reply, whatever the query (units, tone, formats…)."""
        allowed = PRIVACY[: PRIVACY.index("personal") + 1]
        rows = self.db.execute(
            f"SELECT * FROM memory WHERE kind='preference' AND archived=0 AND importance>=? AND "
            f"(expires_at IS NULL OR expires_at>?) AND privacy IN ({','.join('?' * len(allowed))}) "
            "ORDER BY importance DESC, confidence DESC, updated DESC LIMIT ?",
            (self.cfg.get("standing_min_importance", 0.6), time.time(), *allowed, limit)).fetchall()
        return [Item.from_row(r) for r in rows]

    @staticmethod
    def render(items: list[Item], standing: bool = False) -> str:
        if not items:
            return ""
        if standing:
            return ("Standing preferences of the person you're talking to ('the user' = them; address them as 'you'). "
                    "Apply these unless told otherwise:\n") + "\n".join(
                f"- {i.content}" for i in items)
        lines = [f"- [{i.kind}] {i.content[:400]} (as of {time.strftime('%Y-%m-%d', time.localtime(i.updated))}"
                 f"{', unsure' if i.confidence < 0.6 else ''})" for i in items]
        return ("What you remember that may be relevant ('the user' = the person you're talking to; address them as "
                "'you'). From memory, so it may be outdated: use only if relevant, and say so if it might be stale:\n"
                + "\n".join(lines))


def _clip(x: Any) -> float:
    try:
        return max(0.0, min(1.0, float(x)))
    except (TypeError, ValueError):
        return 0.5


def _stricter(a: str, b: str) -> str:
    return a if PRIVACY.index(a) >= PRIVACY.index(b) else b
