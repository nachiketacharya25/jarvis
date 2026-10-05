"""Voice: speech in, speech out, through the same Core as chat. No intelligence lives here.

    mic/browser frames ─► VAD ─► utterance ─► STT ─► (wake-word gate) ─► Core.stream(channel="voice")
                                                                              │ text deltas
    speaker ◄─ Player ◄─ TTS (pipelined) ◄─ sentence splitter ◄──────────────┘

Transport-agnostic: anything that can push 16 kHz mono int16 PCM into `VoiceSession.feed()` and play WAV bytes can
host a voice session (terminal mic now, the HUD's browser mic later). Engines are swappable behind the STT/TTS/Player
protocols. Barge-in: speech that starts while NACH is talking stops playback and drops the queued sentences.
"""
from __future__ import annotations

import asyncio
import io
import logging
import math
import os
import re
import shutil
import subprocess
import tempfile
import time
import wave
from collections import deque
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from pathlib import Path
from typing import Callable, Protocol

import httpx
import numpy as np

from .types import Request

log = logging.getLogger("nach.voice")

RATE = 16000
FRAME_MS = 30
FRAME_BYTES = RATE * FRAME_MS // 1000 * 2           # int16 mono


# ------------------------------------------------------------------ audio helpers
def pcm_to_wav(pcm: bytes, rate: int = RATE) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)
    return buf.getvalue()


def wav_to_pcm16k(data: bytes) -> bytes:
    """Any WAV → 16 kHz mono int16 PCM (ffmpeg does the resampling)."""
    r = subprocess.run(["ffmpeg", "-loglevel", "error", "-i", "pipe:0", "-ac", "1", "-ar", str(RATE), "-f", "s16le", "pipe:1"],
                       input=data, capture_output=True, timeout=60)
    if r.returncode:
        raise RuntimeError(f"ffmpeg failed: {r.stderr.decode()[:200]}")
    return r.stdout


def level_db(frame: bytes) -> float:
    a = np.frombuffer(frame, dtype=np.int16).astype(np.float32)
    if a.size == 0:
        return -100.0
    rms = math.sqrt(float(np.mean(a * a))) / 32768.0
    return 20 * math.log10(rms) if rms > 0 else -100.0


# ------------------------------------------------------------------ VAD
class VAD:
    """Energy VAD with an adaptive noise floor. Emits ("start",) and ("end", pcm). While NACH is talking the start
    threshold rises by `echo_margin_db`, so its own voice from the speakers doesn't read as the user interrupting."""

    def __init__(self, cfg: dict | None = None):
        c = {"start_db": 12.0, "min_db": -48.0, "min_speech_ms": 240, "hangover_ms": 700, "preroll_ms": 300,
             "max_utterance_s": 30.0, "echo_margin_db": 10.0, **(cfg or {})}
        self.c = c
        self.floor = -60.0
        self.speaking_out = False            # set while TTS is playing
        self.in_speech = False
        self.voiced = 0
        self.silent = 0
        self.buf = bytearray()
        self.pre: deque[bytes] = deque(maxlen=max(1, c["preroll_ms"] // FRAME_MS))

    def threshold(self) -> float:
        t = max(self.floor + self.c["start_db"], self.c["min_db"])
        return t + (self.c["echo_margin_db"] if self.speaking_out else 0)

    def process(self, frame: bytes) -> list[tuple]:
        db = level_db(frame)
        loud = db > self.threshold()
        events = []
        if not self.in_speech:
            if loud:
                self.voiced += 1
                self.pre.append(frame)
                if self.voiced * FRAME_MS >= self.c["min_speech_ms"]:
                    self.in_speech, self.silent = True, 0
                    self.buf = bytearray(b"".join(self.pre))
                    events.append(("start",))
            else:
                self.voiced = 0
                self.pre.append(frame)
                self.floor = 0.95 * self.floor + 0.05 * max(db, -80.0)   # learn the room only from non-speech
        else:
            self.buf += frame
            self.silent = 0 if loud else self.silent + 1
            too_long = len(self.buf) / 2 / RATE >= self.c["max_utterance_s"]
            if self.silent * FRAME_MS >= self.c["hangover_ms"] or too_long:
                events.append(("end", bytes(self.buf)))
                self.in_speech, self.voiced, self.buf = False, 0, bytearray()
                self.pre.clear()
        return events


# ------------------------------------------------------------------ STT
@dataclass
class Transcript:
    text: str
    ms: float
    audio_s: float


class STT(Protocol):
    async def transcribe(self, wav: bytes) -> Transcript: ...
    async def close(self) -> None: ...


class WhisperServer:
    """whisper.cpp server: the model stays loaded (~0.6 s per utterance warm vs ~1.1 s for the CLI)."""

    def __init__(self, cfg: dict):
        self.bin, self.model = cfg.get("whisper_server", "whisper-server"), str(Path(cfg["whisper_model"]).expanduser())
        self.port, self.lang = cfg.get("whisper_port", 8178), cfg.get("language", "en")
        self.proc: subprocess.Popen | None = None
        self.http = httpx.AsyncClient(base_url=f"http://127.0.0.1:{self.port}", timeout=60)

    async def _ready(self) -> bool:
        try:
            r = await self.http.get("/")
            return r.status_code < 500
        except httpx.HTTPError:
            return False

    async def start(self) -> None:
        if await self._ready():
            return
        self.proc = subprocess.Popen([self.bin, "-m", self.model, "--host", "127.0.0.1", "--port", str(self.port),
                                      "-l", self.lang], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(100):
            if await self._ready():
                return
            if self.proc.poll() is not None:
                break
            await asyncio.sleep(0.2)
        raise RuntimeError("whisper-server did not start")

    async def transcribe(self, wav: bytes) -> Transcript:
        await self.start()
        t0 = time.perf_counter()
        r = await self.http.post("/inference", files={"file": ("a.wav", wav, "audio/wav")},
                                 data={"response_format": "json", "temperature": "0"})
        r.raise_for_status()
        return Transcript(r.json().get("text", "").strip(), (time.perf_counter() - t0) * 1000, _wav_seconds(wav))

    async def close(self) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
        await self.http.aclose()


class WhisperCLI:
    def __init__(self, cfg: dict):
        self.bin, self.model = cfg.get("whisper_cli", "whisper-cli"), str(Path(cfg["whisper_model"]).expanduser())
        self.lang = cfg.get("language", "en")

    async def transcribe(self, wav: bytes) -> Transcript:
        t0 = time.perf_counter()
        with tempfile.NamedTemporaryFile(suffix=".wav") as f:
            f.write(wav)
            f.flush()
            proc = await asyncio.create_subprocess_exec(self.bin, "-m", self.model, "-f", f.name, "-nt", "-np", "-l",
                                                        self.lang, stdout=asyncio.subprocess.PIPE,
                                                        stderr=asyncio.subprocess.DEVNULL)
            out, _ = await proc.communicate()
        return Transcript(out.decode().strip(), (time.perf_counter() - t0) * 1000, _wav_seconds(wav))

    async def close(self) -> None:
        pass


def _wav_seconds(wav: bytes) -> float:
    try:
        with wave.open(io.BytesIO(wav)) as w:
            return w.getnframes() / w.getframerate()
    except wave.Error:
        return 0.0


# Whisper invents these on silence/noise. Dropped when the audio was short (they're also common real phrases).
_HALLUCINATIONS = {"thank you.", "thank you", "thanks for watching!", "thanks for watching.", "you", "you.", "bye.",
                   "bye", ".", "okay.", "so", "uh", "um", "hmm", "thank you very much.", "subtitles by the amara.org community"}


def clean_transcript(t: Transcript) -> str | None:
    text = re.sub(r"\[[^\]]*\]|\([^)]*(music|silence|blank|noise|inaudible)[^)]*\)", "", t.text, flags=re.I)
    text = " ".join(text.replace("\n", " ").split()).strip(" \"'")
    if not text or not re.search(r"[A-Za-z0-9]", text):
        return None
    if text.lower() in _HALLUCINATIONS and t.audio_s < 2.0:
        return None
    return text


# ------------------------------------------------------------------ wake word
_LEAD = {"hey", "hi", "ok", "okay", "yo", "hello", "oi", "so"}


def strip_wake(text: str, variants: list[str], target: str = "nach") -> str | None:
    """Return the request without the wake word, or None if the utterance isn't addressed to NACH.
    Fuzzy on purpose: whisper hears "NACH" as Nack/Knack/Nak (measured). Only the first word (or the second, after
    "hey/okay/…") can be the wake word, and fuzzy matches are limited to short words so "nachos" doesn't count."""
    words = list(re.finditer(r"[A-Za-z']+", text))
    for pos, m in enumerate(words[:2]):
        w = m.group().lower().strip("'")
        if pos == 0 and w in _LEAD:
            continue
        if w in variants or (3 <= len(w) <= 5 and w[0] in "nk" and SequenceMatcher(None, w, target).ratio() >= 0.75):
            return re.sub(r"^[\s,.!?:;\"'-]+|[\s\"']+$", "", text[m.end():])
        return None
    return None


# ------------------------------------------------------------------ sentences
_ABBREV = re.compile(r"\b(mr|mrs|ms|dr|st|vs|etc|e\.g|i\.e|approx|no|fig|inc|ltd|jr|sr)\.$", re.I)


_BOUNDARY = re.compile(r"[.!?…][\"')\]]*\s+|\n+")


class SentenceSplitter:
    """Streamed text → speakable sentences. A boundary needs whitespace after the punctuation, so "3.5" never
    splits; abbreviations ("Dr. Smith") are skipped; short fragments are merged so prosody stays natural."""

    def __init__(self, min_chars: int = 25):
        self.buf, self.min_chars = "", min_chars

    def feed(self, delta: str) -> list[str]:
        self.buf += delta
        out, start = [], 0
        for m in _BOUNDARY.finditer(self.buf):
            if _ABBREV.search(self.buf[start:m.start() + 1]):
                continue
            chunk = self.buf[start:m.end()]
            if len(chunk.strip()) < self.min_chars and "\n" not in m.group():
                continue                                   # too short: keep it for the next sentence
            out.append(speakable(chunk))
            start = m.end()
        self.buf = self.buf[start:]
        return [s for s in out if s]

    def flush(self) -> list[str]:
        rest, self.buf = speakable(self.buf), ""
        return [rest] if rest else []


def speakable(text: str) -> str:
    """Strip markdown the model might still emit; TTS shouldn't read asterisks."""
    text = re.sub(r"```.*?```", " (code omitted) ", text, flags=re.S)
    text = re.sub(r"`([^`]*)`", r"\1", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"(^|\s)[#>*-]+\s+", r"\1", text)
    text = text.replace("**", "").replace("__", "").replace("*", "")
    return " ".join(text.split())


# ------------------------------------------------------------------ TTS + playback
class TTS(Protocol):
    async def synth(self, text: str) -> bytes: ...


class Piper:
    def __init__(self, cfg: dict):
        self.bin = str(Path(cfg.get("piper", "~/.jarvis/venv/bin/piper")).expanduser())
        self.voice = str(Path(cfg.get("piper_voice", "~/.jarvis/voices/en_GB-alan-medium.onnx")).expanduser())
        self.speed = float(cfg.get("speed", 1.0))

    async def synth(self, text: str) -> bytes:
        # A real file, not stdout: piper seeks back to patch the WAV header on multi-sentence input (fails on a pipe).
        fd, path = tempfile.mkstemp(suffix=".wav")
        os.close(fd)
        try:
            proc = await asyncio.create_subprocess_exec(
                self.bin, "-m", self.voice, "--length-scale", f"{1 / self.speed:.2f}", "-f", path,
                stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE)
            _, err = await proc.communicate(text.encode() + b"\n")
            data = Path(path).read_bytes()
        finally:
            Path(path).unlink(missing_ok=True)
        if proc.returncode or len(data) < 100:
            raise RuntimeError(f"piper failed (exit {proc.returncode}): {err.decode()[-200:]}")
        return data


class Player(Protocol):
    async def play(self, wav: bytes) -> None: ...
    def stop(self) -> None: ...


class AfPlayer:
    """macOS `afplay`, one clip at a time; stop() kills the current clip immediately (barge-in)."""

    def __init__(self):
        self.proc: asyncio.subprocess.Process | None = None

    async def play(self, wav: bytes) -> None:
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as f:
            f.write(wav)
        try:
            self.proc = await asyncio.create_subprocess_exec("afplay", f.name)
            await self.proc.wait()
        finally:
            self.proc = None
            Path(f.name).unlink(missing_ok=True)

    def stop(self) -> None:
        if self.proc and self.proc.returncode is None:
            self.proc.terminate()


class FilePlayer:
    """Collects everything spoken into one WAV (tests, `nach voice --file`)."""

    def __init__(self):
        self.clips: list[bytes] = []
        self.stopped = 0

    async def play(self, wav: bytes) -> None:
        self.clips.append(wav)

    def stop(self) -> None:
        self.stopped += 1

    def wav(self) -> bytes:
        frames, params = [], None
        for c in self.clips:
            with wave.open(io.BytesIO(c)) as w:
                params = params or w.getparams()
                frames.append(w.readframes(w.getnframes()))
        buf = io.BytesIO()
        if params:
            with wave.open(buf, "wb") as w:
                w.setparams(params)
                w.writeframes(b"".join(frames))
        return buf.getvalue()


# ------------------------------------------------------------------ session
@dataclass
class Turn:
    heard: str
    reply: str = ""
    spoken: list[str] = field(default_factory=list)
    interrupted: bool = False


class VoiceSession:
    def __init__(self, core, stt: STT, tts: TTS, player: Player, cfg: dict | None = None, session_id: str = "voice",
                 on_event: Callable[[str, dict], None] | None = None):
        c = {"mode": "conversation", "wake_variants": ["nach", "nack", "knack", "nak", "nac", "natch", "nash", "notch",
                                                       "naach", "knach", "nuck", "nahk", "nok"],
             "end_phrases": ["goodbye", "good bye", "stop listening", "that's all", "that is all", "bye nach"],
             **(cfg or {})}
        self.cfg, self.core, self.stt, self.tts, self.player = c, core, stt, tts, player
        self.session_id = session_id
        self.vad = VAD(c.get("vad"))
        self.on_event = on_event or (lambda kind, data: None)
        self.utterances: asyncio.Queue[bytes] = asyncio.Queue()
        self.speaking = False
        self.turns: list[Turn] = []
        self.ended = asyncio.Event()
        self._speech_tasks: list[asyncio.Task] = []
        self._turn: Turn | None = None
        self._pending = b""

    async def _emit(self, kind: str, **data) -> None:
        self.on_event(kind, data)
        await self.core.bus.emit(f"voice.{kind}", source="voice", **data)

    # ---------------------------------------------------------------- input
    async def feed(self, pcm: bytes) -> None:
        data = self._pending + pcm
        n = len(data) // FRAME_BYTES * FRAME_BYTES
        self._pending = data[n:]
        for i in range(0, n, FRAME_BYTES):
            for ev in self.vad.process(data[i:i + FRAME_BYTES]):
                if ev[0] == "start":
                    if self.speaking:
                        await self.barge_in()
                    await self._emit("listening")
                else:
                    await self.utterances.put(ev[1])

    async def barge_in(self) -> None:
        for t in self._speech_tasks:
            t.cancel()
        self.player.stop()
        self.speaking = self.vad.speaking_out = False
        if self._turn:
            self._turn.interrupted = True
        await self._emit("interrupted")

    # ---------------------------------------------------------------- turns
    async def warm(self) -> None:
        """Load the chat + embedding models and the STT engine before the first utterance."""
        keys = [k for k in ("fast", "embed") if k in self.core.models.specs]
        await asyncio.gather(self.core.models.warm(keys), getattr(self.stt, "start", _noop)(), return_exceptions=True)
        if self.core.agents and self.core.models.embedder():        # precompute tool-description embeddings
            tools = self.core.agents.tools
            await tools.select("warm up", list(tools.tools.values()), embed=self.core.models.embed)

    async def run(self) -> None:
        """Handle utterances until an end phrase (or cancellation)."""
        while not self.ended.is_set():
            pcm = await self.utterances.get()
            await self.handle(pcm)

    async def handle(self, pcm: bytes) -> Turn | None:
        try:
            tr = await self.stt.transcribe(pcm_to_wav(pcm))
        except Exception as e:
            await self._emit("error", stage="stt", error=str(e)[:200])
            return None
        text = clean_transcript(tr)
        await self._emit("heard", text=text or "", raw=tr.text[:200], stt_ms=round(tr.ms), audio_s=round(tr.audio_s, 2))
        if not text:
            return None
        addressed = strip_wake(text, self.cfg["wake_variants"])
        if self.cfg["mode"] == "wake" and addressed is None:
            await self._emit("ignored", reason="no wake word")
            return None
        if addressed is not None:
            # Whisper hears "NACH" as Knack/Nack/Nak: drop the address so the model never sees a misheard name.
            if not addressed:
                return await self.speak_turn("Yes?", heard="(wake word)")
            text = addressed
        if any(re.sub(r"[^a-z' ]", "", text.lower()).strip() == p or text.lower().startswith(p) for p in self.cfg["end_phrases"]):
            self.ended.set()
            return await self.speak_turn("Talk later.", heard=text)
        return await self.respond(text)

    async def speak_turn(self, reply: str, heard: str) -> Turn:
        turn = Turn(heard=heard, reply=reply)
        self.turns.append(turn)
        await self._speak_all([reply], turn)
        return turn

    async def respond(self, text: str) -> Turn:
        turn = self._turn = Turn(heard=text)
        self.turns.append(turn)
        sentences: asyncio.Queue[str | None] = asyncio.Queue()
        audio: asyncio.Queue[bytes | None] = asyncio.Queue()
        splitter = SentenceSplitter()
        t0 = time.perf_counter()

        async def synthesize():
            while (s := await sentences.get()) is not None:
                try:
                    audio.put_nowait(await self.tts.synth(s))
                    turn.spoken.append(s)
                except Exception as e:
                    await self._emit("error", stage="tts", error=str(e)[:200])
            audio.put_nowait(None)

        async def play():
            first = True
            while (clip := await audio.get()) is not None:
                if first:
                    await self._emit("speaking", first_audio_ms=round((time.perf_counter() - t0) * 1000))
                    first = False
                self.speaking = self.vad.speaking_out = True
                await self.player.play(clip)
            self.speaking = self.vad.speaking_out = False

        self._speech_tasks = [asyncio.create_task(synthesize()), asyncio.create_task(play())]
        async for ch in self.core.stream(Request(text=text, channel="voice", session_id=self.session_id)):
            if ch.delta:
                turn.reply += ch.delta
                if not turn.interrupted:
                    for s in splitter.feed(ch.delta):
                        sentences.put_nowait(s)
            elif ch.final and not ch.final.ok:
                turn.reply = ch.final.text
        if not turn.interrupted:
            for s in splitter.flush():
                sentences.put_nowait(s)
            sentences.put_nowait(None)
            await asyncio.gather(*self._speech_tasks, return_exceptions=True)
        self._turn = None
        return turn

    async def _speak_all(self, texts: list[str], turn: Turn) -> None:
        for t in texts:
            clip = await self.tts.synth(t)
            turn.spoken.append(t)
            self.speaking = self.vad.speaking_out = True
            await self.player.play(clip)
        self.speaking = self.vad.speaking_out = False

    async def close(self, close_stt: bool = True) -> None:
        for t in self._speech_tasks:
            t.cancel()
        self.player.stop()
        if close_stt:                      # a shared STT engine (server) outlives one session
            await self.stt.close()


async def _noop():
    return None


# ------------------------------------------------------------------ microphone (terminal sessions)
def list_devices(kind: str = "audio") -> list[str]:
    """AVFoundation device names ("audio" or "video") as ffmpeg sees them."""
    r = subprocess.run(["ffmpeg", "-hide_banner", "-f", "avfoundation", "-list_devices", "true", "-i", ""],
                       capture_output=True, text=True, timeout=15)
    section, names = None, []
    for line in r.stderr.splitlines():
        if "audio devices" in line:
            section = "audio"
        elif "video devices" in line:
            section = "video"
        elif section == kind and (m := re.search(r"\] \[\d+\] (.+)$", line)):
            names.append(m.group(1).strip())
    return names


def pick_device(preferred: str | None) -> str:
    names = list_devices("audio")
    if preferred and preferred in names:
        return preferred
    for n in names:                       # built-in mic beats Continuity/iPhone mics
        if "macbook" in n.lower() or "built-in" in n.lower():
            return n
    if not names:
        raise RuntimeError("no audio input devices found")
    return names[0]


async def mic_frames(device: str):
    """Yield raw 16 kHz mono int16 PCM chunks from the mic via ffmpeg (needs Microphone permission)."""
    if not shutil.which("ffmpeg"):
        raise RuntimeError("ffmpeg not installed")
    proc = await asyncio.create_subprocess_exec(
        "ffmpeg", "-loglevel", "error", "-f", "avfoundation", "-i", f":{device}", "-ac", "1", "-ar", str(RATE),
        "-f", "s16le", "pipe:1", stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        while chunk := await proc.stdout.read(FRAME_BYTES * 4):
            yield chunk
        err = (await proc.stderr.read()).decode()[:300]
        raise RuntimeError(f"microphone stream ended: {err or 'no data'} — is Microphone permission granted?")
    finally:
        if proc.returncode is None:
            proc.terminate()


def build_voice(core, cfg: dict, player: Player | None = None, **kw) -> VoiceSession:
    vc = cfg.get("voice", {})
    stt = WhisperServer(vc) if vc.get("stt", "whisper-server") == "whisper-server" else WhisperCLI(vc)
    return VoiceSession(core, stt, Piper(vc), player or AfPlayer(), vc, **kw)
