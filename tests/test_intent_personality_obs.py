import json

from conftest import StubAdapter, run

from nach.bus import Bus
from nach.intent import heuristic
from nach.obs import redact
from nach.personality import Personality
from nach.types import Attachment, Context, Event, Request, TaskKind


def h(text, **kw):
    return heuristic(Context(request=Request(text=text, **kw), history=[]))


def test_heuristic_signals():
    assert h("hey").kind is TaskKind.CONVERSATION and h("hey").complexity < 0.1
    assert h("fix this TypeError in parser.py").kind is TaskKind.CODING
    assert h("open Safari and go to github").kind is TaskKind.TOOL_USE
    assert h("compare the trade-offs of SQLite vs Postgres").kind is TaskKind.REASONING
    assert h("look", attachments=[Attachment("image", "x.png")]).kind is TaskKind.VISION
    assert h("prod is down, urgent").mode == "urgent"


def test_hybrid_asks_model_when_unsure(nach):
    reply = json.dumps({"kind": "reasoning", "complexity": 0.8, "needs_tools": False,
                        "needs_planning": True, "mode": "focused"})
    core, _, stub = nach(adapter=StubAdapter(replies={"m-fast": reply}),
                         intent={"classifier": "hybrid", "model": "fast", "confidence_threshold": 0.7})
    ctx = Context(request=Request(text="what do you make of the way my week went, honestly"), history=[])
    i = run(core.intent.classify(ctx))
    assert i.kind is TaskKind.REASONING and i.reason.startswith("model:")
    stub.calls.clear()
    run(core.intent.classify(Context(request=Request(text="hi"), history=[])))   # confident → no model call
    assert stub.calls == []


def test_classifier_garbage_falls_back(nach):
    core, *_ = nach(adapter=StubAdapter(replies={"m-fast": "not json"}),
                    intent={"classifier": "model", "model": "fast"})
    i = run(core.intent.classify(Context(request=Request(text="hmm"), history=[])))
    assert "classifier failed" in i.reason


def test_personality_modes():
    p = Personality({"personality": {"humor": 80, "sarcasm": 50, "verbosity": 15}})
    assert p.effective("urgent")["humor"] == 0
    assert "No jokes" in p.directives("urgent")
    assert "Witty" in p.directives("casual")
    assert "Never claim to have done something" in p.system_prompt()


def test_redaction():
    out = redact({"api_key": "abc", "access_token": "t", "Password": "p", "prompt_tokens": 7,
                  "nested": {"text": "use sk-abcdefghijklmnopqrstu please"}, "ok": 1})
    assert out["api_key"] == out["access_token"] == out["Password"] == "[redacted]"
    assert out["prompt_tokens"] == 7 and "sk-" not in out["nested"]["text"] and out["ok"] == 1


def test_bus_isolates_handler_failures():
    seen = []
    bus = Bus(sinks=[seen.append])

    def bad(e):
        raise RuntimeError("boom")
    bus.on("x", bad)
    bus.on("x.y", lambda e: seen.append("handler"))

    async def go():
        async with bus.subscribe("x") as q:
            await bus.emit("x.y", a=1)
            await bus.emit("z")
            return q.qsize()
    assert run(go()) == 1
    assert isinstance(seen[0], Event) and "handler" in seen
