"""Knowledge tools: NACH's own memory and the Obsidian vault, exposed to models and agents."""
from __future__ import annotations

import re
import time
from datetime import datetime
from pathlib import Path

from nach.memory import KINDS
from nach.tools import tool
from nach.verify import Failure, ToolFailure, Verification


@tool("time_now", "Current local date, time, weekday and timezone.",
      {"type": "object", "properties": {}}, risk=0, side_effects=False, category="system")
async def time_now(args, ctx):
    now = datetime.now().astimezone()
    return {"iso": now.isoformat(timespec="seconds"), "weekday": now.strftime("%A"), "timezone": now.strftime("%Z")}


@tool("memory_search", "Search NACH's long-term memory about the user (preferences, projects, people, notes).",
      {"type": "object", "properties": {"query": {"type": "string"}, "k": {"type": "integer"}}, "required": ["query"]},
      risk=0, side_effects=False, category="knowledge")
async def memory_search(args, ctx):
    hits = await ctx.memory.recall(args["query"], k=args.get("k") or 5, request_id=ctx.request_id)
    return {"results": [{"id": h.id, "kind": h.kind, "content": h.content, "source": h.source,
                         "updated": time.strftime("%Y-%m-%d", time.localtime(h.updated)), "score": h.score}
                        for h in hits]}


async def _verify_remember(args, result, ctx):
    ok = bool(result.get("id")) and ctx.memory.get(result["id"]) is not None
    return Verification(ok, f"memory {result.get('id')} {result.get('action')}" if ok else f"not stored: {result.get('action')}",
                        None if ok else Failure.VERIFICATION_FAILED)


@tool("memory_remember", "Store a durable fact about the user in long-term memory (use when they ask you to remember).",
      {"type": "object", "properties": {
          "content": {"type": "string", "description": "One standalone sentence, third person ('The user ...')"},
          "kind": {"type": "string", "enum": list(KINDS)},
          "key": {"type": "string", "description": "Optional stable subject id, e.g. project:tidepool"}},
       "required": ["content", "kind"]},
      risk=2, verify=_verify_remember, category="knowledge")
async def memory_remember(args, ctx):
    mid, action = await ctx.memory.remember(args["content"], args["kind"], key=args.get("key") or None, confidence=0.95,
                                            importance=0.7, source=f"tool:{ctx.request_id}", request_id=ctx.request_id)
    if not mid:
        raise ToolFailure(Failure.PRECONDITION, f"memory refused this ({action})")
    return {"id": mid, "action": action}


async def _verify_forget(args, result, ctx):
    ok = ctx.memory.get(args["id"]) is None
    return Verification(ok, "memory deleted" if ok else "memory still present", None if ok else Failure.VERIFICATION_FAILED)


@tool("memory_forget", "Permanently delete one memory by id (find it with memory_search first).",
      {"type": "object", "properties": {"id": {"type": "string"}}, "required": ["id"]},
      risk=3, verify=_verify_forget, category="knowledge")
async def memory_forget(args, ctx):
    if not ctx.memory.get(args["id"]):
        raise ToolFailure(Failure.NOT_FOUND, f"no memory with id {args['id']}")
    await ctx.memory.forget(args["id"], request_id=ctx.request_id)
    return {"id": args["id"], "deleted": True}


def _vault_path(ctx, rel: str) -> Path:
    if not ctx.vault:
        raise ToolFailure(Failure.PRECONDITION, "no Obsidian vault configured")
    root = ctx.vault.root.resolve()
    p = (root / rel).resolve()
    if root not in p.parents:
        raise ToolFailure(Failure.INVALID_ARGS, f"{rel} is outside the vault")
    return p


@tool("vault_read_note", "Read a note from the user's Obsidian vault by vault-relative path (e.g. Projects/Tidepool.md).",
      {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]},
      risk=0, side_effects=False, category="knowledge")
async def vault_read_note(args, ctx):
    p = _vault_path(ctx, args["path"])
    if not p.is_file():
        raise ToolFailure(Failure.NOT_FOUND, f"no note at {args['path']}")
    return {"path": args["path"], "content": p.read_text(errors="replace")[:20000]}


def _slug(title: str) -> str:
    return re.sub(r"[\\/:*?\"<>|#^\[\]]", "", title).strip()[:120] or "Untitled"


def _note_risk(args, ctx):
    try:
        p = _vault_path(ctx, f"{args.get('folder') or 'Notes'}/{_slug(args.get('title', ''))}.md")
    except ToolFailure:
        return 3, "bad vault path"
    return (3, f"overwrites existing note {p.name}") if p.exists() else (2, "new note in the vault")


async def _verify_note(args, result, ctx):
    p = ctx.vault.root / result["path"]
    ok = p.is_file() and args["content"].strip() in p.read_text()
    return Verification(ok, f"note present at {result['path']}" if ok else "note missing or content differs",
                        None if ok else Failure.VERIFICATION_FAILED)


@tool("vault_write_note", "Write a Markdown note into the user's Obsidian vault (Notes/ or Decisions/).",
      {"type": "object", "properties": {
          "title": {"type": "string"}, "content": {"type": "string", "description": "Markdown body"},
          "folder": {"type": "string", "enum": ["Notes", "Decisions"]},
          "tags": {"type": "array", "items": {"type": "string"}}},
       "required": ["title", "content"]},
      risk=2, risk_for=_note_risk, verify=_verify_note, category="knowledge")
async def vault_write_note(args, ctx):
    folder = args.get("folder") or "Notes"
    title = _slug(args["title"])
    p = _vault_path(ctx, f"{folder}/{title}.md")
    p.parent.mkdir(parents=True, exist_ok=True)
    today = time.strftime("%Y-%m-%d")
    tags = ", ".join(["nach/" + folder.lower().rstrip("s")] + [t.strip("# ") for t in args.get("tags") or []])
    p.write_text(f"---\ntype: {folder.lower().rstrip('s')}\ncreated: {today}\nupdated: {today}\ntags: [{tags}]\n"
                 f"source: nach\n---\n# {args['title']}\n\n{args['content'].strip()}\n")
    return {"path": f"{folder}/{title}.md"}


@tool("vault_recent_notes", "List notes in the user's Obsidian vault created or changed in the last N days, newest "
      "first, with a short excerpt. Use for 'what's new in my notes'.",
      {"type": "object", "properties": {"days": {"type": "number", "description": "Default 1"}}},
      risk=0, side_effects=False, category="knowledge")
async def vault_recent_notes(args, ctx):
    if not ctx.vault:
        raise ToolFailure(Failure.PRECONDITION, "no Obsidian vault configured")
    root = ctx.vault.root
    cutoff = time.time() - float(args.get("days") or 1) * 86400
    notes = []
    for p in root.rglob("*.md"):
        rel = p.relative_to(root)
        if rel.parts[0].startswith(".") or p.name == "README.md":
            continue
        st = p.stat()
        if st.st_mtime >= cutoff:
            body = re.sub(r"^---\n.*?\n---\n", "", p.read_text(errors="replace"), flags=re.S)
            body = re.sub(r"<!-- nach:(begin|end) [\w-]+ -->|\^m-[0-9a-f]+", "", body)
            notes.append({"path": str(rel), "modified": time.strftime("%Y-%m-%d %H:%M", time.localtime(st.st_mtime)),
                          "excerpt": " ".join(body.split())[:400]})
    notes.sort(key=lambda n: n["modified"], reverse=True)
    return {"since_days": args.get("days") or 1, "count": len(notes), "notes": notes[:30]}
