"""Filesystem tools. Path policy (all paths resolved through symlinks first):
- deny-list (keys, keychains, .env, NACH's own DB…) → level 5, refused unless allowlisted
- outside the readable roots (default: home) → level 3
- writes: new file inside the workspace or the vault's Notes/Decisions → level 2; anything else or any overwrite → 3
"""
from __future__ import annotations

import fnmatch
import os
import shutil
import time
from pathlib import Path

from nach.tools import ToolContext, tool
from nach.verify import Failure, ToolFailure, Verification

DEFAULT_DENY = ["~/.ssh/*", "~/.ssh", "~/.gnupg/*", "~/.aws/*", "~/.config/gh/*", "~/.netrc", "~/.docker/config.json",
                "~/Library/Keychains/*", "~/Library/Cookies/*", "~/Library/Application Support/Google/Chrome/*",
                "*/.env", "*/.env.*", "~/.nach/nach.db*", "*.pem", "*.p12", "*/id_rsa*", "*/id_ed25519*"]
SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", ".cache", "Library", ".Trash"}


def _policy(ctx: ToolContext) -> dict:
    fs = ctx.cfg.get("permissions", {}).get("fs", {})
    return {"roots": [Path(r).expanduser().resolve() for r in fs.get("roots", ["~"])],
            "deny": [str(Path(p).expanduser()) if p.startswith("~") else p for p in fs.get("deny", DEFAULT_DENY)],
            "auto_write": [ctx.workspace.resolve()] + (
                [(ctx.vault.root / d).resolve() for d in ("Notes", "Decisions")] if ctx.vault else [])}


def resolve(path: str) -> Path:
    if not path or not isinstance(path, str):
        raise ToolFailure(Failure.INVALID_ARGS, "path is required")
    return Path(path).expanduser().resolve()


def _denied(p: Path, deny: list[str]) -> bool:
    s = str(p)
    return any(fnmatch.fnmatch(s, pat) or fnmatch.fnmatch(s + "/", pat) for pat in deny)


def _inside(p: Path, bases: list[Path]) -> bool:
    return any(p == b or b in p.parents for b in bases)


def read_risk(args, ctx):
    p, pol = resolve(args.get("path", "")), _policy(ctx)
    if _denied(p, pol["deny"]):
        return 5, f"{p} is on the sensitive-path deny-list"
    if not _inside(p, pol["roots"]):
        return 3, f"{p} is outside the readable roots"
    return 0, "read inside roots"


def write_risk(args, ctx):
    p, pol = resolve(args.get("path", "")), _policy(ctx)
    if _denied(p, pol["deny"]):
        return 5, f"{p} is on the sensitive-path deny-list"
    if p.exists():
        return 3, f"overwrites/changes existing {p}"
    if _inside(p, pol["auto_write"]):
        return 2, "new file in an auto-write area"
    return 3, f"writes outside the workspace: {p}"


@tool("fs_list", "List a directory's entries (name, type, size, modified). Use for 'what's in folder X'.",
      {"type": "object", "properties": {
          "path": {"type": "string", "description": "Directory path, ~ allowed"},
          "pattern": {"type": "string", "description": "Optional glob filter, e.g. *.pdf"}},
       "required": ["path"]},
      risk=0, risk_for=read_risk, side_effects=False, category="filesystem")
async def fs_list(args, ctx):
    p = resolve(args["path"])
    if not p.is_dir():
        raise ToolFailure(Failure.NOT_FOUND if not p.exists() else Failure.PRECONDITION, f"not a directory: {p}")
    deny = _policy(ctx)["deny"]
    out = []
    for e in sorted(p.iterdir(), key=lambda e: e.name.lower()):
        if args.get("pattern") and not fnmatch.fnmatch(e.name, args["pattern"]):
            continue
        if _denied(e.resolve(), deny):
            continue
        st = e.stat()
        out.append({"name": e.name, "type": "dir" if e.is_dir() else "file", "size": st.st_size,
                    "modified": time.strftime("%Y-%m-%d %H:%M", time.localtime(st.st_mtime))})
        if len(out) >= 300:
            break
    return {"path": str(p), "entries": out, "truncated": len(out) >= 300}


@tool("fs_read", "Read a text file's contents.",
      {"type": "object", "properties": {
          "path": {"type": "string"}, "max_chars": {"type": "integer", "description": "Default 20000"}},
       "required": ["path"]},
      risk=0, risk_for=read_risk, side_effects=False, category="filesystem")
async def fs_read(args, ctx):
    p = resolve(args["path"])
    if not p.is_file():
        raise ToolFailure(Failure.NOT_FOUND if not p.exists() else Failure.PRECONDITION, f"not a file: {p}")
    raw = p.read_bytes()[: 2_000_000]
    if b"\x00" in raw[:4096]:
        raise ToolFailure(Failure.PRECONDITION, f"{p} looks binary; not reading it as text")
    text = raw.decode(errors="replace")
    n = args.get("max_chars") or 20000
    return {"path": str(p), "content": text[:n], "truncated": len(text) > n, "chars": len(text)}


@tool("fs_search", "Find files under a directory by name glob and/or text they contain.",
      {"type": "object", "properties": {
          "root": {"type": "string"}, "name": {"type": "string", "description": "Glob, e.g. *.md"},
          "contains": {"type": "string", "description": "Case-insensitive text to look for"},
          "limit": {"type": "integer"}},
       "required": ["root"]},
      risk=0, risk_for=lambda a, c: read_risk({"path": a.get("root", "")}, c), side_effects=False,
      timeout=60, category="filesystem")
async def fs_search(args, ctx):
    root = resolve(args["root"])
    if not root.is_dir():
        raise ToolFailure(Failure.NOT_FOUND, f"not a directory: {root}")
    deny, limit = _policy(ctx)["deny"], args.get("limit") or 50
    needle = (args.get("contains") or "").lower()
    hits, scanned = [], 0
    for dirpath, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not d.startswith(".")]
        for f in files:
            p = Path(dirpath) / f
            scanned += 1
            if scanned > 50_000 or len(hits) >= limit:
                return {"root": str(root), "hits": hits, "truncated": True}
            if args.get("name") and not fnmatch.fnmatch(f, args["name"]):
                continue
            if _denied(p, deny):
                continue
            if needle:
                try:
                    if p.stat().st_size > 2_000_000 or needle not in p.read_text(errors="ignore").lower():
                        continue
                except OSError:
                    continue
            hits.append(str(p))
    return {"root": str(root), "hits": hits, "truncated": False}


async def _verify_write(args, result, ctx):
    p = Path(result["path"])
    if not p.exists():
        return Verification(False, f"{p} does not exist after writing", Failure.VERIFICATION_FAILED)
    data = p.read_text(errors="replace")
    ok = data.endswith(args["content"]) if args.get("mode") == "append" else data == args["content"]
    return Verification(ok, f"read back {len(data)} chars from {p}" if ok else f"{p} content differs from what was written",
                        None if ok else Failure.VERIFICATION_FAILED)


@tool("fs_write", "Write text to a file. mode: create (fail if it exists), overwrite, or append.",
      {"type": "object", "properties": {
          "path": {"type": "string"}, "content": {"type": "string"},
          "mode": {"type": "string", "enum": ["create", "overwrite", "append"]}},
       "required": ["path", "content"]},
      risk=2, risk_for=write_risk, verify=_verify_write, category="filesystem")
async def fs_write(args, ctx):
    p = resolve(args["path"])
    mode = args.get("mode", "create")
    if mode == "create" and p.exists():
        raise ToolFailure(Failure.PRECONDITION, f"{p} already exists; use mode=overwrite or append")
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "a" if mode == "append" else "w") as f:
        f.write(args["content"])
    return {"path": str(p), "bytes": len(args["content"].encode()), "mode": mode}


async def _verify_trash(args, result, ctx):
    gone, there = not Path(result["from"]).exists(), Path(result["to"]).exists()
    return Verification(gone and there, f"moved to {result['to']}" if gone and there else "move to Trash not confirmed",
                        None if gone and there else Failure.VERIFICATION_FAILED)


@tool("fs_trash", "Move a file or folder to the macOS Trash (recoverable). Never deletes permanently.",
      {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]},
      risk=3, risk_for=write_risk, verify=_verify_trash, category="filesystem")
async def fs_trash(args, ctx):
    p = resolve(args["path"])
    if not p.exists():
        raise ToolFailure(Failure.NOT_FOUND, f"{p} does not exist")
    trash = Path.home() / ".Trash"
    dest = trash / p.name
    if dest.exists():
        dest = trash / f"{p.stem} {time.strftime('%H.%M.%S')}{p.suffix}"
    shutil.move(str(p), dest)
    return {"from": str(p), "to": str(dest)}
