import base64

from conftest import StubAdapter, run

from nach.models import ModelError
from nach.types import Attachment, Request


def events(parts, rid):
    return [e["type"] for e in parts["trace"].for_request(rid)]


def test_lifecycle_streams_and_traces(nach):
    core, parts, _ = nach()
    req = Request(text="hey")
    chunks = []

    async def go():
        async for ch in core.stream(req):
            chunks.append(ch)
        await core.drain()
    run(go())
    final = chunks[-1].final
    assert final.ok and final.model == "fast"
    assert "".join(c.delta for c in chunks[:-1]).strip() == final.text
    assert events(parts, req.id) == ["request.received", "intent", "plan.decision", "route",
                                     "model.call", "model.result", "request.done", "request.remembered"]


def test_fallback_on_model_failure(nach):
    stub = StubAdapter(replies={"m-fast": ModelError("timeout", "slow", "fast")})
    core, parts, _ = nach(adapter=stub)
    r = run(core.run(Request(text="hello")))
    assert r.ok and r.model != "fast"
    ev = events(parts, r.request_id)
    assert "model.failed" in ev and ev[-2:] == ["request.done", "request.remembered"]
    # failed model is in cooldown: the next request doesn't try it again
    stub.calls.clear()
    run(core.run(Request(text="hello again")))
    assert all(mid != "m-fast" for mid, _ in stub.calls)


def test_empty_output_triggers_fallback(nach):
    core, _, _ = nach(adapter=StubAdapter(replies={"m-fast": "   "}))
    r = run(core.run(Request(text="hi")))
    assert r.ok and r.model != "fast"


def test_all_models_fail_gracefully(nach):
    boom = ModelError("unavailable", "down")
    core, parts, _ = nach(adapter=StubAdapter(replies={m: boom for m in ("m-fast", "m-big", "m-think")}))
    r = run(core.run(Request(text="hi")))
    assert not r.ok and r.error
    assert events(parts, r.request_id)[-1] == "request.failed"


def test_no_fallback_after_partial_stream(nach):
    def partial(messages, tools, schema):
        raise ModelError("runtime", "died mid-stream")

    class Half(StubAdapter):
        async def stream(self, spec, messages, tools=None, schema=None, max_tokens=None):
            self.calls.append((spec.id, messages))
            yield "half an answ"
            raise ModelError("runtime", "died", spec.key)

    core, _, stub = nach(adapter=Half())
    r = run(core.run(Request(text="hi")))
    assert not r.ok and len(stub.calls) == 1     # never splice a second model onto partial output


def test_working_memory_carries_and_trims(nach):
    core, _, stub = nach(nach={"history_turns": 2})
    for i in range(4):
        run(core.run(Request(text=f"msg {i}", session_id="s")))
    last_msgs = stub.calls[-1][1]
    contents = [m.content.split("[/context]")[-1].strip() for m in last_msgs if m.role == "user"]
    assert contents == ["msg 1", "msg 2", "msg 3"]      # 2 turns of history + the new one
    run(core.run(Request(text="other", session_id="t")))
    assert [m.content.split("[/context]")[-1].strip() for m in stub.calls[-1][1] if m.role == "user"] == ["other"]


def test_voice_channel_and_image_attachment(nach, tmp_path):
    img = tmp_path / "x.png"
    img.write_bytes(b"\x89PNG fake")
    core, _, stub = nach()
    r = run(core.run(Request(text="what is this", channel="voice", attachments=[Attachment("image", str(img))])))
    assert r.intent.kind.value == "vision"
    msgs = stub.calls[-1][1]
    assert "spoken aloud" in msgs[0].content
    assert msgs[-1].images[0] == "data:image/png;base64," + base64.b64encode(b"\x89PNG fake").decode()


def test_truncation_is_flagged(nach):
    from nach.types import ModelResult
    core, parts, _ = nach(adapter=StubAdapter(replies={"m-fast": ModelResult("cut", "fast", finish_reason="length")}))
    r = run(core.run(Request(text="hi")))
    assert "verify.warn" in events(parts, r.request_id)


def test_unexpected_crash_still_terminates(nach):
    core, parts, _ = nach()
    r = run(core.run(Request(text="look", attachments=[Attachment("image", "/nonexistent.png")])))
    assert not r.ok and "internal error" in r.error
    assert events(parts, r.request_id)[-1] == "request.failed"


class Thinker(StubAdapter):
    """m-think thinks forever; everything else answers."""
    async def stream(self, spec, messages, tools=None, schema=None, max_tokens=None):
        if spec.id == "m-think":
            self.calls.append((spec.id, messages))
            from nach.types import Thinking
            for _ in range(10_000):
                yield Thinking("hmm " * 50)
            return
        async for x in super().stream(spec, messages, tools, schema):
            yield x


def test_thinking_budget_falls_through_without_cooldown(nach):
    from nach.types import Intent, TaskKind
    core, parts, stub = nach(adapter=Thinker(), models={"think": {"think_budget": 1000,
                                                                   "caps": ["chat", "coding", "reasoning", "tools"]}})
    core.intent.classify = lambda ctx: _async(Intent(kind=TaskKind.REASONING, complexity=0.9))
    r = run(core.run(Request(text="prove it")))
    assert r.ok and r.model != "think"
    failed = [e for e in parts["trace"].for_request(r.request_id) if e["type"] == "model.failed"]
    assert failed[0]["payload"]["kind"] == "budget"
    assert core.models.is_available("think")              # healthy model, no cooldown


def test_deadline_on_stalled_model(nach):
    import asyncio

    class Stall(StubAdapter):
        async def stream(self, spec, messages, tools=None, schema=None, max_tokens=None):
            if spec.id == "m-fast":
                await asyncio.sleep(30)
            async for x in super().stream(spec, messages, tools, schema):
                yield x
    core, parts, _ = nach(adapter=Stall(), models={"fast": {"max_seconds": 0.2}})
    r = run(core.run(Request(text="hi")))
    assert r.ok and r.model != "fast"
    assert any(e["payload"].get("kind") == "timeout" for e in parts["trace"].for_request(r.request_id)
               if e["type"] == "model.failed")


def test_low_complexity_reasoning_skips_thinking_model(nach):
    from nach.types import Intent, TaskKind
    core, *_ = nach(router={"policy": {"reasoning": {"prefer": ["think"], "require": ["reasoning"], "min_complexity": 0.5}}})
    assert core.router.route(Intent(kind=TaskKind.REASONING, complexity=0.1)).candidates[0] != "think"
    assert core.router.route(Intent(kind=TaskKind.REASONING, complexity=0.8)).candidates[0] == "think"


async def _async(v):
    return v
