"""Perception tools: look at the screen, an image, a document, the camera, or the machine's state."""
from __future__ import annotations

import asyncio
import subprocess
import time
from pathlib import Path

from nach.tools import tool
from nach.tools.builtin.fs import read_risk, resolve
from nach.tools.builtin.macos import _run, screen_recording_granted
from nach.verify import Failure, ToolFailure, Verification

TEXTUTIL = {".docx", ".doc", ".rtf", ".rtfd", ".html", ".htm", ".odt", ".webarchive", ".wordml"}
PLAIN = {".txt", ".md", ".csv", ".json", ".log", ".py", ".js", ".ts", ".yaml", ".yml", ".toml", ".xml"}
IMAGES = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".heic", ".tiff", ".bmp"}


def _p(ctx):
    if not getattr(ctx, "perception", None):
        raise ToolFailure(Failure.PRECONDITION, "perception is not available")
    return ctx.perception


def _obs(o) -> dict:
    return {"summary": o.summary, "text_seen": o.text_seen, "entities": o.entities, "confidence": o.confidence,
            "privacy": o.privacy, "app": o.app, "image": o.path}


async def _verify_obs(args, result, ctx):
    ok = bool(result.get("summary"))
    return Verification(ok, f"observation (confidence {result.get('confidence')})" if ok else "empty observation",
                        None if ok else Failure.VERIFICATION_FAILED)


@tool("screen_describe", "Look at the user's screen and describe it (app, content, visible text, errors). "
      "Use when the user refers to what's on their screen.",
      {"type": "object", "properties": {"question": {"type": "string", "description": "What to look for (optional)"}}},
      risk=2, verify=_verify_obs, side_effects=False, timeout=180, category="perception")
async def screen_describe(args, ctx):
    p = _p(ctx)
    app = await p.frontmost()
    if p.blocked_app(app):
        o = await _blocked(p, app)
        return _obs(o)
    if screen_recording_granted() is False:
        raise ToolFailure(Failure.PRECONDITION, "Screen Recording permission missing: System Settings → Privacy & Security "
                                                "→ Screen & System Audio Recording → enable the app NACH runs in, then restart it.")
    shots = ctx.workspace / "screenshots"
    shots.mkdir(parents=True, exist_ok=True)
    path = shots / f"screen-{time.strftime('%Y%m%d-%H%M%S')}.png"
    rc, _, err = await _run("screencapture", "-x", str(path))
    if rc or not path.exists():
        raise ToolFailure(Failure.TOOL_ERROR, f"screencapture failed: {err.strip()[:200]}")
    return _obs(await p.analyze(path, args.get("question", ""), source="screen", app=app, owned=True))


async def _blocked(p, app):
    from nach.perception import Observation
    o = Observation(source="screen", summary=f"{app} is in front and is on the privacy deny-list, so the screen was not "
                                             "captured.", confidence=1.0, privacy="blocked", app=app)
    await p.record(o)
    return o


@tool("image_describe", "Describe an image file (photo, screenshot, diagram) and read any text in it.",
      {"type": "object", "properties": {"path": {"type": "string"}, "question": {"type": "string"}}, "required": ["path"]},
      risk=0, risk_for=read_risk, verify=_verify_obs, side_effects=False, timeout=180, category="perception")
async def image_describe(args, ctx):
    path = resolve(args["path"])
    if not path.is_file():
        raise ToolFailure(Failure.NOT_FOUND, f"no image at {path}")
    if path.suffix.lower() not in IMAGES:
        raise ToolFailure(Failure.INVALID_ARGS, f"{path.suffix} is not an image type; use document_read for documents")
    return _obs(await _p(ctx).analyze(path, args.get("question", ""), source="image", owned=False))


def extract_text(path: Path, max_pages: int = 30) -> tuple[str, int]:
    """Text from a document. Returns (text, pages)."""
    ext = path.suffix.lower()
    if ext in PLAIN:
        return path.read_text(errors="replace"), 1
    if ext in TEXTUTIL:
        r = subprocess.run(["textutil", "-convert", "txt", "-stdout", str(path)], capture_output=True, text=True, timeout=60)
        if r.returncode:
            raise ToolFailure(Failure.TOOL_ERROR, f"textutil failed: {r.stderr.strip()[:200]}")
        return r.stdout, 1
    if ext == ".pdf":
        from pypdf import PdfReader
        reader = PdfReader(str(path))
        pages = [(pg.extract_text() or "") for pg in reader.pages[:max_pages]]
        return "\n\n".join(f"[page {i + 1}]\n{t}" for i, t in enumerate(pages) if t.strip()), len(reader.pages)
    raise ToolFailure(Failure.INVALID_ARGS, f"unsupported document type {ext}")


@tool("document_read", "Read the text of a document: PDF, Word (.docx/.doc), RTF, HTML, ODT, or plain text files. "
      "Scanned PDFs without a text layer are read visually.",
      {"type": "object", "properties": {"path": {"type": "string"}, "max_chars": {"type": "integer"}}, "required": ["path"]},
      risk=0, risk_for=read_risk, side_effects=False, timeout=180, category="perception")
async def document_read(args, ctx):
    path = resolve(args["path"])
    if not path.is_file():
        raise ToolFailure(Failure.NOT_FOUND, f"no document at {path}")
    text, pages = await asyncio.to_thread(extract_text, path)
    n = args.get("max_chars") or 20000
    if not text.strip() and path.suffix.lower() == ".pdf":
        # No text layer (a scan): render the first page and read it visually.
        png = ctx.workspace / f"pdfpage-{int(time.time())}.png"
        r = subprocess.run(["sips", "-s", "format", "png", str(path), "--out", str(png)], capture_output=True, timeout=60)
        if r.returncode or not png.exists():
            raise ToolFailure(Failure.PRECONDITION, "the PDF has no text layer and couldn't be rendered for OCR")
        o = await _p(ctx).analyze(png, "Transcribe all text on this page.", source="document", owned=True)
        png.unlink(missing_ok=True)
        return {"path": str(path), "pages": pages, "method": "vision (first page only)", "text": o.text_seen or o.summary}
    return {"path": str(path), "pages": pages, "method": "text", "chars": len(text), "text": text[:n],
            "truncated": len(text) > n}


async def _camera_name() -> str:
    from nach.voice import list_devices
    names = await asyncio.to_thread(list_devices, "video")
    cams = [n for n in names if "capture screen" not in n.lower() and "desk view" not in n.lower()]
    built_in = [n for n in cams if "macbook" in n.lower() or "facetime" in n.lower()]
    if not (built_in or cams):
        raise ToolFailure(Failure.NOT_FOUND, "no camera found")
    return (built_in or cams)[0]


@tool("camera_capture", "Take one photo with the Mac's camera and describe it (e.g. 'what am I holding?'). "
      "Always asks the user first.",
      {"type": "object", "properties": {"question": {"type": "string"}}},
      risk=3, verify=_verify_obs, side_effects=False, timeout=90, category="perception")
async def camera_capture(args, ctx):
    cam = await _camera_name()
    shots = ctx.workspace / "camera"
    shots.mkdir(parents=True, exist_ok=True)
    path = shots / f"camera-{time.strftime('%Y%m%d-%H%M%S')}.jpg"
    # Skip the first ~1s of frames: cameras need a moment to settle exposure.
    rc, _, err = await _run("ffmpeg", "-loglevel", "error", "-f", "avfoundation", "-framerate", "30", "-i", cam,
                            "-vf", "select=gte(n\\,30)", "-frames:v", "1", "-y", str(path), timeout=20)
    if rc or not path.exists():
        hint = " — grant Camera permission to the app NACH runs in (System Settings → Privacy & Security → Camera)" \
            if "not authorized" in err.lower() or "permission" in err.lower() or not err.strip() else ""
        raise ToolFailure(Failure.PRECONDITION, f"camera capture failed: {err.strip()[:200]}{hint}")
    return _obs(await _p(ctx).analyze(path, args.get("question", ""), source="camera", owned=True))


@tool("system_state", "The Mac's current state: frontmost app, running apps, battery, power, free disk and memory.",
      {"type": "object", "properties": {}}, risk=0, side_effects=False, timeout=20, category="perception")
async def system_state(args, ctx):
    return await _p(ctx).system_state()
