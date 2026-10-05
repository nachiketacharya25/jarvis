"""Perception: images, screens, documents, camera and system state → structured observations.

Never a raw dump: every image goes through the vision model once and becomes an Observation (summary, visible text,
entities, confidence, privacy, timestamp). Only summaries are published; pixels stay in the workspace (or are deleted
when sensitive). Privacy comes first: if a deny-listed app is in front, the screen is not captured at all.
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import re
import subprocess
import tempfile
import time
from collections import deque
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path

from .bus import Bus
from .models import ModelError, Models
from .types import Cap, Message

log = logging.getLogger("nach.perception")

VISION_PROMPT = """You turn an image into structured context for a personal assistant. Be factual and specific.
- summary: 1-3 sentences on what the image shows (for a screen: which app, what the user is doing, any errors).
- text_seen: the important visible text, transcribed exactly (error messages, titles, numbers). Empty if none.
- entities: key things present (apps, files, errors, URLs, products, objects). Never identify real people by name.
- sensitive: true if it shows passwords, credentials, financial account details, private messages, ID documents,
  medical information or nudity; sensitive_kind says which.
- confidence: 0..1, how clearly you could read/see it."""

SCHEMA = {"type": "object", "required": ["summary", "text_seen", "entities", "sensitive", "sensitive_kind", "confidence"],
          "properties": {"summary": {"type": "string"}, "text_seen": {"type": "string"},
                         "entities": {"type": "array", "items": {"type": "string"}}, "sensitive": {"type": "boolean"},
                         "sensitive_kind": {"type": "string"}, "confidence": {"type": "number"}}}

_SCREEN_REF = re.compile(r"\b(on (my|the) screen|my screen|this (error|window|page|tab|app|screen|message|dialog)|"
                         r"what am i (looking at|seeing)|what'?s (this|that)|see this|look at (this|my))\b", re.I)


@dataclass
class Observation:
    source: str                 # screen | image | camera | document | system
    summary: str
    text_seen: str = ""
    entities: list[str] = field(default_factory=list)
    confidence: float = 0.0
    privacy: str = "normal"     # normal | sensitive | blocked
    app: str = ""
    path: str = ""
    ts: float = field(default_factory=time.time)

    def brief(self) -> str:
        age = int(time.time() - self.ts)
        txt = f" Visible text: {self.text_seen[:300]}" if self.text_seen and self.privacy == "normal" else ""
        return f"[{self.source}{' · ' + self.app if self.app else ''} · {age}s ago · conf {self.confidence:.2f}] {self.summary}{txt}"


def downscale(path: Path, max_px: int = 1280) -> Path:
    """Retina screenshots are ~3000px wide: far more tokens than the model needs. sips is built into macOS."""
    out = Path(tempfile.mkstemp(suffix=".png")[1])
    r = subprocess.run(["sips", "-Z", str(max_px), "-s", "format", "png", str(path), "--out", str(out)],
                       capture_output=True, timeout=30)
    if r.returncode or not out.exists() or out.stat().st_size == 0:
        out.unlink(missing_ok=True)
        return path
    return out


class Perception:
    def __init__(self, cfg: dict, models: Models, bus: Bus, workspace: Path):
        c = {"models": ["general", "fast"], "ttl_s": 120, "max_px": 1280,
             "deny_apps": ["1Password", "Bitwarden", "Dashlane", "LastPass", "Keychain Access", "Passwords",
                           "Messages", "WhatsApp", "Signal", "Telegram", "Zerodha Kite", "Groww", "HDFC Bank",
                           "ICICI iMobile", "PayPal", "Wallet"],
             **cfg.get("perception", {})}
        self.cfg, self.models, self.bus, self.workspace = c, models, bus, workspace
        self.recent_obs: deque[Observation] = deque(maxlen=20)

    # ---------------------------------------------------------------- vision
    def vision_route(self) -> list[str]:
        return [k for k in self.cfg["models"] if k in self.models.specs and Cap.VISION in self.models.specs[k].caps
                and self.models.is_available(k)]

    async def analyze(self, image: Path, question: str = "", source: str = "image", app: str = "",
                      owned: bool = False) -> Observation:
        """owned=True only for images NACH captured itself (screen, camera, rendered pages). Files the user points
        at are never modified or deleted. The caller gets the full observation; what is *recorded* (buffer, events,
        trace) is redacted when the content is sensitive."""
        keys = self.vision_route()
        if not keys:
            raise ModelError("unavailable", "no vision-capable model available")
        small = await asyncio.to_thread(downscale, image, self.cfg["max_px"])
        try:
            uri = "data:image/png;base64," + base64.b64encode(small.read_bytes()).decode()
        finally:
            if small != image:
                small.unlink(missing_ok=True)
        ask = f"\nThe user asks: {question}" if question else ""
        msgs = [Message("system", VISION_PROMPT), Message("user", f"Describe this {source}.{ask}", images=[uri])]
        last_err: Exception | None = None
        for key in keys:
            try:
                r = await self.models.complete(key, msgs, schema=SCHEMA)
                d = json.loads(r.content)
                break
            except (ModelError, json.JSONDecodeError) as e:
                last_err = e
        else:
            raise ModelError("bad_response", f"vision analysis failed: {last_err}")
        conf = max(0.0, min(1.0, float(d.get("confidence", 0.5))))
        if len(d.get("summary", "")) < 20:
            conf *= 0.5                                  # a near-empty description is not a confident one
        obs = Observation(source=source, summary=d["summary"].strip(), text_seen=d.get("text_seen", "").strip(),
                          entities=[str(e) for e in d.get("entities", [])][:20], confidence=round(conf, 2), app=app,
                          path=str(image))
        if d.get("sensitive"):
            obs.privacy = "sensitive"
            if owned:                                    # NACH's own capture of something sensitive: don't keep pixels
                image.unlink(missing_ok=True)
                obs.path = ""
            await self.record(replace(obs, text_seen="", entities=[], path="",
                                      summary=f"Sensitive content ({d.get('sensitive_kind') or 'private information'}); "
                                              "details not recorded."))
        else:
            await self.record(obs)
        return obs

    async def record(self, obs: Observation) -> None:
        self.recent_obs.append(obs)
        data = {k: v for k, v in asdict(obs).items() if k not in ("text_seen", "source")}
        await self.bus.emit("perception.observation", source="perception", kind=obs.source, **data)

    def recent(self, max_age: float | None = None) -> list[Observation]:
        cutoff = time.time() - (max_age or self.cfg["ttl_s"])
        return [o for o in self.recent_obs if o.ts >= cutoff]

    @staticmethod
    def refers_to_screen(text: str) -> bool:
        return bool(_SCREEN_REF.search(text))

    def blocked_app(self, app: str) -> bool:
        return any(app.lower() == d.lower() for d in self.cfg["deny_apps"])

    # ---------------------------------------------------------------- system state (no permissions needed)
    @staticmethod
    async def frontmost() -> str:
        from .tools.builtin.macos import frontmost
        try:
            return await frontmost()
        except Exception:
            return ""

    async def system_state(self) -> dict:
        from .tools.builtin.macos import running_apps

        async def out(*argv):
            p = await asyncio.create_subprocess_exec(*argv, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
            o, _ = await p.communicate()
            return o.decode(errors="replace")
        batt, df, mem, apps, front = await asyncio.gather(out("pmset", "-g", "batt"), out("df", "-h", "/"),
                                                          out("memory_pressure", "-Q"), running_apps(), self.frontmost())
        b = re.search(r"(\d+)%;\s*([\w ]+);", batt)
        d = df.splitlines()[-1].split() if df.strip() else []
        m = re.search(r"free percentage:\s*(\d+)%", mem)
        state = {"frontmost_app": front, "running_apps": [a["name"] for a in apps],
                 "battery": {"percent": int(b.group(1)), "state": b.group(2).strip()} if b else None,
                 "power_source": "AC" if "AC Power" in batt else "battery" if "Battery Power" in batt else None,
                 "disk_free": d[3] if len(d) > 3 else None, "memory_free_percent": int(m.group(1)) if m else None,
                 "time": time.strftime("%Y-%m-%d %H:%M %Z")}
        await self.record(Observation(source="system", summary=f"Front app {front}; battery "
                                      f"{state['battery']['percent'] if state['battery'] else '?'}%; disk free {state['disk_free']}",
                                      confidence=1.0, app=front))
        return state
