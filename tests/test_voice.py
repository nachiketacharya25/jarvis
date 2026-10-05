"""Voice engine: VAD, sentence splitting, wake words, and the session loop with fake engines + stub Core."""
import asyncio
import io
import math
import shutil
import wave
from pathlib import Path

import numpy as np
import pytest
from conftest import StubAdapter, run

from nach.voice import (FRAME_BYTES, RATE, VAD, FilePlayer, SentenceSplitter, Transcript, VoiceSession,
                        clean_transcript, pcm_to_wav, speakable, strip_wake)

VARIANTS = ["nach", "nack", "knack", "nak"]


def tone(seconds: float, db: float = -20.0, freq: float = 220.0) -> bytes:
    n = int(RATE * seconds)
    amp = 32768 * 10 ** (db / 20) * math.sqrt(2)
    return (amp * np.sin(2 * np.pi * freq * np.arange(n) / RATE)).astype(np.int16).tobytes()


def silence(seconds: float, db: float = -70.0) -> bytes:
    n = int(RATE * seconds)
    return (np.random.default_rng(0).normal(0, 32768 * 10 ** (db / 20), n)).astype(np.int16).tobytes()


def frames(pcm: bytes):
    return [pcm[i:i + FRAME_BYTES] for i in range(0, len(pcm) - FRAME_BYTES + 1, FRAME_BYTES)]


def run_vad(vad, pcm):
    return [ev for f in frames(pcm) for ev in vad.process(f)]


# ------------------------------------------------------------------ VAD
def test_vad_segments_utterances_and_hangover():
    vad = VAD()
    pcm = silence(1) + tone(0.8) + silence(0.3) + tone(0.5) + silence(1.2) + tone(0.6) + silence(1.2)
    ev = run_vad(vad, pcm)
    ends = [e for e in ev if e[0] == "end"]
    assert [e[0] for e in ev].count("start") == 2 and len(ends) == 2      # 0.3s gap is held by the hangover
    first_s = len(ends[0][1]) / 2 / RATE
    assert 1.5 < first_s < 2.6                                             # both bursts + gap + preroll + hangover


def test_vad_ignores_blips_and_caps_length():
    vad = VAD({"max_utterance_s": 2.0})
    assert run_vad(vad, silence(1) + tone(0.1) + silence(1)) == []          # shorter than min_speech
    ends = [e for e in run_vad(vad, tone(5)) if e[0] == "end"]
    assert ends and len(ends[0][1]) / 2 / RATE <= 2.1


def test_vad_echo_margin_while_speaking():
    vad = VAD()
    run_vad(vad, silence(1))
    quiet_voice = tone(0.6, db=-42)
    assert any(e[0] == "start" for e in run_vad(vad, quiet_voice))
    vad2 = VAD()
    run_vad(vad2, silence(1))
    vad2.speaking_out = True                                                # NACH talking: same level isn't a barge-in
    assert not any(e[0] == "start" for e in run_vad(vad2, quiet_voice))


# ------------------------------------------------------------------ text
def test_sentence_splitter_streaming():
    sp, out = SentenceSplitter(), []
    for d in ["Sure. ", "Dr. Smith said 3.5 percent", " today! Then", " **St. Louis**. ", "End"]:
        out += sp.feed(d)
    out += sp.flush()
    assert out == ["Sure. Dr. Smith said 3.5 percent today!", "Then St. Louis. End"]   # short tail merges


def test_speakable_strips_markdown():
    assert speakable("**Bold** and `code` with [a link](http://x) ```py\nx=1\n```") == \
        "Bold and code with a link (code omitted)"


def test_wake_words():
    assert strip_wake("Hey Knack, open Safari.", VARIANTS) == "open Safari."
    assert strip_wake('"Nak, what is up?"', VARIANTS) == "what is up?"
    assert strip_wake("Natch", VARIANTS) == ""
    assert strip_wake("What is on my calendar?", VARIANTS) is None
    assert strip_wake("Nachos are great", VARIANTS) is None
    assert strip_wake("hey there nack", VARIANTS) is None


def test_hallucinations_dropped():
    assert clean_transcript(Transcript("Thank you.", 0, 0.8)) is None
    assert clean_transcript(Transcript(" [BLANK_AUDIO] ", 0, 3)) is None
    assert clean_transcript(Transcript("Thank you.", 0, 3.5)) == "Thank you."      # long audio: probably real
    assert clean_transcript(Transcript(" Open\n Safari ", 0, 2)) == "Open Safari"


# ------------------------------------------------------------------ session (fake engines, stub core)
class FakeSTT:
    def __init__(self, texts):
        self.texts = list(texts)

    async def transcribe(self, wav):
        return Transcript(self.texts.pop(0) if self.texts else "", 5, 2.0)

    async def close(self):
        pass


class FakeTTS:
    def __init__(self):
        self.said = []

    async def synth(self, text):
        self.said.append(text)
        return pcm_to_wav(silence(0.1), 22050)


def session(nach, texts, mode="conversation", reply="Two plus two is four. Tokyo is the capital of Japan, obviously."):
    core, parts, stub = nach(adapter=StubAdapter(replies={"m-fast": reply, "m-big": reply}))
    tts, player = FakeTTS(), FilePlayer()
    s = VoiceSession(core, FakeSTT(texts), tts, player, {"mode": mode}, session_id="v")
    return s, tts, player, parts, stub


def test_turn_goes_through_core_and_is_spoken_in_sentences(nach):
    s, tts, player, parts, stub = session(nach, ["Hey Knack, what's two plus two?"])
    turn = run(s.handle(tone(1)))
    assert turn.heard == "what's two plus two?"                    # misheard wake word never reaches the model
    assert tts.said == ["Two plus two is four. Tokyo is the capital of Japan, obviously."] or len(tts.said) >= 1
    assert "".join(tts.said).replace(" ", "") == "Twoplustwoisfour.TokyoisthecapitalofJapan,obviously."
    rid = parts["trace"].recent(50, "request.received")[-1]
    assert rid["payload"]["channel"] == "voice"
    assert "spoken aloud" in stub.calls[-1][1][0].content
    assert player.wav()                                             # audio was produced


def test_wake_mode_gates_and_end_phrase(nach):
    s, tts, player, parts, stub = session(nach, ["so lunch maybe", "nack what time is it", "goodbye"], mode="wake")
    assert run(s.handle(tone(1))) is None and stub.calls == []      # not addressed → ignored, no model call
    assert run(s.handle(tone(1))).heard == "what time is it"
    assert run(s.handle(tone(1))) is None                           # "goodbye" without wake word: ignored in wake mode
    s.cfg["mode"] = "conversation"
    s.stt.texts = ["goodbye"]
    turn = run(s.handle(tone(1)))
    assert s.ended.is_set() and turn.reply == "Talk later."


def test_barge_in_stops_playback_and_drops_queue(nach):
    class SlowPlayer(FilePlayer):
        async def play(self, wav):
            await asyncio.sleep(0.3)
            await super().play(wav)

    long = " ".join(f"This is sentence number {i} of a long answer." for i in range(8))
    s, tts, _, parts, _ = session(nach, ["tell me a long story"], reply=long)
    s.player = SlowPlayer()

    async def go():
        t = asyncio.create_task(s.handle(tone(1)))
        await asyncio.sleep(0.5)                       # NACH is mid-answer
        assert s.speaking
        await s.feed(silence(0.5) + tone(0.8, db=-10))   # loud user speech → barge-in
        turn = await t
        return turn
    turn = run(go())
    assert turn.interrupted and s.player.stopped >= 1
    assert len(s.player.clips) < 8                       # the rest was never played
    assert any(e["type"] == "voice.interrupted" for e in parts["trace"].recent(100, "voice."))


def test_feed_queues_utterances(nach):
    s, *_ = session(nach, [])
    run(s.feed(silence(1) + tone(0.8) + silence(1.2)))
    assert s.utterances.qsize() == 1


@pytest.mark.live
@pytest.mark.skipif(not shutil.which("whisper-cli"), reason="whisper.cpp not installed")
def test_tts_stt_round_trip(tmp_path):
    """Real piper speaks, real whisper listens: word error rate stays low."""
    from nach.config import load
    from nach.voice import Piper, WhisperCLI, wav_to_pcm16k
    vc = load()["voice"]
    sentences = ["Open the Tidepool project and run the tests.", "Remind me to call Arjun at five tomorrow.",
                 "What is the capital of Australia?"]

    async def go():
        stt, tts, errors, words = WhisperCLI(vc), Piper(vc), 0, 0
        for s in sentences:
            wav = pcm_to_wav(wav_to_pcm16k(await tts.synth(s)))
            heard = (await stt.transcribe(wav)).text
            ref, hyp = _words(s), _words(heard)
            errors += _edit_distance(ref, hyp)
            words += len(ref)
        return errors / words
    assert run(go()) < 0.15


def _words(s):
    import re
    return re.sub(r"[^a-z0-9 ]", "", s.lower().replace("5", "five")).split()


def _edit_distance(a, b):
    d = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        prev, d[0] = d[0], i
        for j, y in enumerate(b, 1):
            prev, d[j] = d[j], min(d[j] + 1, d[j - 1] + 1, prev + (x != y))
    return d[len(b)]
