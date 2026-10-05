"""macOS apps, screen and GUI. Preference order: API > CLI > structured automation (AppleScript) > raw GUI events.

- App state comes from `lsappinfo` (no permissions needed).
- Quitting/scripting apps uses AppleScript (macOS asks once per app for Automation consent).
- Screenshots need Screen Recording; synthetic clicks/keys need Accessibility — granted to the app NACH runs in
  (Terminal, VS Code…). Missing permissions are reported precisely, never silently produce garbage.
"""
from __future__ import annotations

import asyncio
import ctypes
import re
import time
from pathlib import Path

from nach.tools import tool
from nach.verify import Failure, ToolFailure, Verification

_ENTRY = re.compile(r'^\s*\d+\) "(?P<name>.+?)" ASN:(?P<asn>\S+?):.*?$', re.M)
_TYPE = re.compile(r'type="(?P<type>\w+)"')
_PID = re.compile(r"pid = (\d+)")


async def _run(*argv: str, timeout: float = 20, input: str | None = None) -> tuple[int, str, str]:
    proc = await asyncio.create_subprocess_exec(*argv, stdin=asyncio.subprocess.PIPE if input else asyncio.subprocess.DEVNULL,
                                                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        out, err = await asyncio.wait_for(proc.communicate(input.encode() if input else None), timeout)
    except TimeoutError:
        proc.kill()
        await proc.wait()
        raise ToolFailure(Failure.TOOL_ERROR, f"{argv[0]} timed out after {timeout}s") from None
    return proc.returncode, out.decode(errors="replace"), err.decode(errors="replace")


def parse_lsappinfo(text: str) -> list[dict]:
    """`lsappinfo list` → [{name, type, pid}] (one entry per app, type Foreground = regular user app)."""
    apps, matches = [], list(_ENTRY.finditer(text))
    for i, m in enumerate(matches):
        block = text[m.end(): matches[i + 1].start() if i + 1 < len(matches) else len(text)]
        t, pid = _TYPE.search(block), _PID.search(block)
        apps.append({"name": m.group("name"), "type": t.group("type") if t else "",
                     "pid": int(pid.group(1)) if pid else None})
    return apps


async def running_apps() -> list[dict]:
    rc, out, err = await _run("lsappinfo", "list")
    if rc:
        raise ToolFailure(Failure.TOOL_ERROR, f"lsappinfo failed: {err.strip()}")
    return [a for a in parse_lsappinfo(out) if a["type"] == "Foreground"]


async def frontmost() -> str:
    _, asn, _ = await _run("lsappinfo", "front")
    if not asn.strip():
        return ""
    _, out, _ = await _run("lsappinfo", "info", "-only", "name", asn.strip())
    m = re.search(r'^\s*"(.+?)" ASN:', out, re.M)
    return m.group(1) if m else ""


async def is_running(name: str) -> bool:
    return any(a["name"].lower() == name.lower() for a in await running_apps())


# AppleScript error numbers → what the user has to do
_AS_ERRORS = {
    "-1743": (Failure.PRECONDITION, "macOS blocked the automation: allow it in System Settings → Privacy & Security → "
                                    "Automation (for the app NACH runs in)."),
    "-1719": (Failure.PRECONDITION, "Accessibility permission missing: System Settings → Privacy & Security → "
                                    "Accessibility → enable the app NACH runs in (Terminal / VS Code)."),
    "-25211": (Failure.PRECONDITION, "Accessibility permission missing: System Settings → Privacy & Security → "
                                     "Accessibility → enable the app NACH runs in (Terminal / VS Code)."),
    "-600": (Failure.NOT_FOUND, "That application isn't running."),
    "-1728": (Failure.NOT_FOUND, "AppleScript couldn't find that object."),
    "-2741": (Failure.INVALID_ARGS, "AppleScript syntax error."),
}


def applescript_failure(stderr: str) -> ToolFailure:
    m = re.search(r"\((-?\d+)\)\s*$", stderr.strip())
    code = m.group(1) if m else ""
    failure, hint = _AS_ERRORS.get(code, (Failure.TOOL_ERROR, "AppleScript failed."))
    return ToolFailure(failure, f"{hint} [{stderr.strip()[:300]}]")


async def osascript(script: str, timeout: float = 20) -> str:
    rc, out, err = await _run("osascript", "-", input=script, timeout=timeout)
    if rc:
        raise applescript_failure(err)
    return out.strip()


def _as_str(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


# ------------------------------------------------------------------ permissions (ctypes, no extra deps)
def screen_recording_granted() -> bool | None:
    try:
        cg = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
        cg.CGPreflightScreenCaptureAccess.restype = ctypes.c_bool
        return bool(cg.CGPreflightScreenCaptureAccess())
    except (OSError, AttributeError):
        return None


def accessibility_granted() -> bool | None:
    try:
        ax = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices")
        ax.AXIsProcessTrusted.restype = ctypes.c_bool
        return bool(ax.AXIsProcessTrusted())
    except (OSError, AttributeError):
        return None


# ------------------------------------------------------------------ apps
@tool("app_list", "List running apps and which one is in front.", {"type": "object", "properties": {}},
      risk=0, side_effects=False, category="computer")
async def app_list(args, ctx):
    return {"frontmost": await frontmost(), "running": [a["name"] for a in await running_apps()]}


def _looks_like_target(s: str) -> bool:
    return "://" in s or s.startswith(("/", "~")) or s.endswith((".app",)) and "/" in s


async def _verify_open(args, result, ctx):
    if not result.get("app"):
        return Verification(True, f"opened {result['target']}")
    for _ in range(20):
        if await is_running(result["app"]):
            return Verification(True, f"{result['app']} is running")
        await asyncio.sleep(0.25)
    return Verification(False, f"{result['app']} is not running after open", Failure.VERIFICATION_FAILED)


@tool("app_open", "Open (launch or focus) an application by name, or open a file/folder/URL with its default app.",
      {"type": "object", "properties": {"target": {"type": "string", "description": "App name (e.g. Safari), path or URL"}},
       "required": ["target"]},
      risk=2, verify=_verify_open, timeout=30, category="computer")
async def app_open(args, ctx):
    target = args["target"].strip()
    if _looks_like_target(target):
        argv, app = ["open", str(Path(target).expanduser()) if not "://" in target else target], None
    else:
        argv, app = ["open", "-a", target], target
    rc, out, err = await _run(*argv)
    if rc:
        raise ToolFailure(Failure.NOT_FOUND if "Unable to find" in err or "does not exist" in err else Failure.TOOL_ERROR,
                          err.strip()[:300] or f"open exited {rc}")
    return {"target": target, "app": app}


async def _verify_quit(args, result, ctx):
    for _ in range(40):
        if not await is_running(args["app"]):
            return Verification(True, f"{args['app']} is no longer running")
        await asyncio.sleep(0.25)
    return Verification(False, f"{args['app']} is still running (it may be asking to save changes)",
                        Failure.VERIFICATION_FAILED)


@tool("app_quit", "Quit an application gracefully (it may ask to save unsaved work).",
      {"type": "object", "properties": {"app": {"type": "string"}}, "required": ["app"]},
      risk=3, verify=_verify_quit, timeout=30, category="computer")
async def app_quit(args, ctx):
    if not await is_running(args["app"]):
        raise ToolFailure(Failure.NOT_FOUND, f"{args['app']} isn't running")
    await osascript(f"tell application {_as_str(args['app'])} to quit")
    return {"app": args["app"], "requested": "quit"}


@tool("app_script", "Run AppleScript commands inside one application's `tell` block (structured automation: prefer "
      "this over clicking). Example: app='Music', script='play'.",
      {"type": "object", "properties": {"app": {"type": "string"}, "script": {"type": "string"}},
       "required": ["app", "script"]},
      risk=3, timeout=60, category="computer")
async def app_script(args, ctx):
    out = await osascript(f"tell application {_as_str(args['app'])}\n{args['script']}\nend tell", timeout=55)
    return {"app": args["app"], "result": out[:8000]}


# ------------------------------------------------------------------ screen
async def _verify_capture(args, result, ctx):
    p = Path(result["path"])
    ok = p.exists() and p.stat().st_size > 1000
    return Verification(ok, f"{p.name}, {p.stat().st_size if p.exists() else 0} bytes",
                        None if ok else Failure.VERIFICATION_FAILED)


@tool("screen_capture", "Take a screenshot (whole screen or a region) and save it as PNG in the workspace.",
      {"type": "object", "properties": {
          "region": {"type": "array", "items": {"type": "integer"}, "description": "[x, y, width, height] (optional)"}}},
      risk=2, verify=_verify_capture, side_effects=False, timeout=20, category="computer")
async def screen_capture(args, ctx):
    if screen_recording_granted() is False:
        raise ToolFailure(Failure.PRECONDITION, "Screen Recording permission missing: System Settings → Privacy & "
                                                "Security → Screen & System Audio Recording → enable the app NACH runs "
                                                "in (Terminal / VS Code), then restart it.")
    shots = ctx.workspace / "screenshots"
    shots.mkdir(parents=True, exist_ok=True)
    path = shots / f"screen-{time.strftime('%Y%m%d-%H%M%S')}.png"
    argv = ["screencapture", "-x"]
    if args.get("region"):
        r = args["region"]
        if len(r) != 4:
            raise ToolFailure(Failure.INVALID_ARGS, "region must be [x, y, width, height]")
        argv += ["-R", ",".join(str(int(v)) for v in r)]
    rc, _, err = await _run(*argv, str(path))
    if rc:
        raise ToolFailure(Failure.TOOL_ERROR, f"screencapture failed: {err.strip()[:200]}")
    return {"path": str(path), "frontmost": await frontmost()}


# ------------------------------------------------------------------ raw GUI (last resort)
def _need_accessibility():
    if accessibility_granted() is False:
        raise ToolFailure(Failure.PRECONDITION, _AS_ERRORS["-1719"][1])


@tool("gui_click", "Click at screen coordinates (last resort — prefer app_script or browser tools).",
      {"type": "object", "properties": {"x": {"type": "integer"}, "y": {"type": "integer"}}, "required": ["x", "y"]},
      risk=3, timeout=15, category="computer")
async def gui_click(args, ctx):
    _need_accessibility()
    front = await frontmost()
    await osascript(f'tell application "System Events" to click at {{{int(args["x"])}, {int(args["y"])}}}')
    return {"clicked": [args["x"], args["y"]], "frontmost": front}


@tool("gui_type", "Type text into whatever has keyboard focus in the frontmost app.",
      {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]},
      risk=3, timeout=60, category="computer")
async def gui_type(args, ctx):
    _need_accessibility()
    front = await frontmost()
    await osascript(f'tell application "System Events" to keystroke {_as_str(args["text"])}', timeout=55)
    return {"typed_chars": len(args["text"]), "into": front}


KEYCODES = {"return": 36, "enter": 36, "tab": 48, "space": 49, "delete": 51, "backspace": 51, "escape": 53, "esc": 53,
            "left": 123, "right": 124, "down": 125, "up": 126, "home": 115, "end": 119, "pageup": 116, "pagedown": 121,
            "f1": 122, "f2": 120, "f3": 99, "f4": 118, "f5": 96}
MODS = {"cmd": "command down", "command": "command down", "shift": "shift down", "alt": "option down",
        "option": "option down", "opt": "option down", "ctrl": "control down", "control": "control down"}


def key_script(combo: str) -> str:
    parts = [p.strip().lower() for p in combo.split("+") if p.strip()]
    if not parts:
        raise ToolFailure(Failure.INVALID_ARGS, "empty key combo")
    *mods, key = parts
    bad = [m for m in mods if m not in MODS]
    if bad:
        raise ToolFailure(Failure.INVALID_ARGS, f"unknown modifier(s) {bad}; use cmd, shift, alt/option, ctrl")
    using = f" using {{{', '.join(MODS[m] for m in mods)}}}" if mods else ""
    if key in KEYCODES:
        return f'tell application "System Events" to key code {KEYCODES[key]}{using}'
    if len(key) == 1:
        return f'tell application "System Events" to keystroke {_as_str(key)}{using}'
    raise ToolFailure(Failure.INVALID_ARGS, f"unknown key {key!r}")


@tool("gui_key", "Press a key or shortcut in the frontmost app, e.g. 'cmd+s', 'return', 'cmd+shift+t'.",
      {"type": "object", "properties": {"combo": {"type": "string"}}, "required": ["combo"]},
      risk=3, timeout=15, category="computer")
async def gui_key(args, ctx):
    script = key_script(args["combo"])
    _need_accessibility()
    front = await frontmost()
    await osascript(script)
    return {"pressed": args["combo"], "in": front}
