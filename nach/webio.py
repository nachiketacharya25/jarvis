"""Browser adapters for existing subsystems: permission prompts and voice audio over WebSockets.
No intelligence: WebConfirmer is a Confirmer, WebPlayer is a Player."""
from __future__ import annotations

import asyncio
import io
import json
import logging
import wave
from typing import Any

from .obs import redact
from .permissions import PermissionRequest
from .types import new_id

log = logging.getLogger("nach.webio")


class Clients:
    """Connected HUD sockets."""

    def __init__(self):
        self.sockets: set[Any] = set()

    async def broadcast(self, msg: dict) -> int:
        dead, sent = [], 0
        for ws in list(self.sockets):
            try:
                await ws.send_text(json.dumps(msg, default=str))
                sent += 1
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.sockets.discard(ws)
        return sent


class WebConfirmer:
    """Asks every connected HUD; the first answer wins. Timeout or nobody there = deny (secure default)."""

    def __init__(self, clients: Clients, timeout_s: float = 120.0):
        self.clients, self.timeout_s = clients, timeout_s
        self.pending: dict[str, tuple[asyncio.Future, dict]] = {}

    async def confirm(self, req: PermissionRequest) -> str:
        if not self.clients.sockets:
            return "deny"
        pid = new_id()
        fut = asyncio.get_running_loop().create_future()
        msg = {"type": "permission.pending", "id": pid, "tool": req.tool, "level": req.level, "reason": req.reason,
               "args": redact(req.args), "summary": req.summary, "kind": req.kind, "request_id": req.request_id,
               "timeout_s": self.timeout_s}
        self.pending[pid] = (fut, msg)
        try:
            if not await self.clients.broadcast(msg):
                return "deny"
            answer = await asyncio.wait_for(fut, self.timeout_s)
        except TimeoutError:
            answer = "deny"
        finally:
            self.pending.pop(pid, None)
        await self.clients.broadcast({"type": "permission.resolved", "id": pid, "answer": answer})
        return answer

    def answer(self, pid: str, answer: str) -> bool:
        item = self.pending.get(pid)
        if not item or item[0].done():
            return False
        item[0].set_result(answer if answer in ("once", "session", "deny") else "deny")
        return True

    def open_prompts(self) -> list[dict]:
        return [m for _, m in self.pending.values()]


def wav_seconds(wav: bytes) -> float:
    try:
        with wave.open(io.BytesIO(wav)) as w:
            return w.getnframes() / w.getframerate()
    except wave.Error:
        return 0.0


class WebPlayer:
    """Sends each spoken clip to the browser as a binary frame. play() lasts as long as the clip, so the session's
    'speaking' state (and barge-in) tracks what the user is actually hearing; stop() tells the browser to cut it."""

    def __init__(self, ws):
        self.ws = ws
        self._sleep: asyncio.Task | None = None

    async def play(self, wav: bytes) -> None:
        await self.ws.send_bytes(wav)
        self._sleep = asyncio.create_task(asyncio.sleep(wav_seconds(wav)))
        try:
            await self._sleep
        except asyncio.CancelledError:
            pass
        finally:
            self._sleep = None

    def stop(self) -> None:
        if self._sleep:
            self._sleep.cancel()
        asyncio.get_running_loop().create_task(self._send_stop())

    async def _send_stop(self) -> None:
        try:
            await self.ws.send_text(json.dumps({"type": "voice.stop"}))
        except Exception:
            pass
