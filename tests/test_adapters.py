"""Wire-format tests for runtime adapters against canned HTTP responses."""
import json

import httpx
import pytest
from conftest import run

from nach.models import ModelError, ModelSpec, Ollama, OpenAICompat
from nach.types import Cap, Message, ModelResult, Thinking, ToolCall

SPEC = ModelSpec(key="k", runtime="r", id="model:1", caps={Cap.CHAT}, context=4096, options={"think": False})


def collect(gen):
    async def go():
        return [x async for x in gen]
    return run(go())


def ollama(handler):
    ad = Ollama("ollama", {"base_url": "http://x/v1"})
    ad.http = httpx.AsyncClient(base_url="http://x", transport=httpx.MockTransport(handler))
    return ad


def test_ollama_stream_text_tools_and_body():
    sent = {}

    def handler(req):
        sent.update(json.loads(req.content))
        lines = [{"message": {"thinking": "hmm"}}, {"message": {"content": "Hel"}}, {"message": {"content": "lo"}},
                 {"message": {"tool_calls": [{"function": {"name": "get", "arguments": {"a": 1}}}]}},
                 {"done": True, "done_reason": "stop", "prompt_eval_count": 7, "eval_count": 3}]
        return httpx.Response(200, text="\n".join(json.dumps(l) for l in lines))

    msgs = [Message("user", "hi", images=["data:image/png;base64,QUJD"]),
            Message("assistant", "", tool_calls=[ToolCall("get", {"a": 1}, id="c1")]),
            Message("tool", "result", name="get", tool_call_id="c1")]
    out = collect(ollama(handler).stream(SPEC, msgs, tools=[{"type": "function"}], schema={"type": "object"}))
    assert out[0] == Thinking("hmm") and out[1:3] == ["Hel", "lo"]
    res = out[-1]
    assert isinstance(res, ModelResult) and res.content == "Hello" and res.reasoning == "hmm"
    assert res.tool_calls[0].name == "get" and res.tool_calls[0].arguments == {"a": 1}
    assert res.finish_reason == "tool_calls" and res.usage == {"prompt_tokens": 7, "completion_tokens": 3}
    assert sent["think"] is False and sent["options"]["num_ctx"] == 4096 and sent["format"] == {"type": "object"}
    assert sent["messages"][0]["images"] == ["QUJD"] and sent["messages"][2]["tool_name"] == "get"


def test_ollama_errors_classified():
    with pytest.raises(ModelError) as e:
        collect(ollama(lambda r: httpx.Response(404, text="not found")).stream(SPEC, [Message("user", "x")]))
    assert e.value.kind == "unavailable"
    with pytest.raises(ModelError) as e:
        collect(ollama(lambda r: httpx.Response(200, text='{"error":"oom"}')).stream(SPEC, [Message("user", "x")]))
    assert e.value.kind == "runtime"

    def down(r):
        raise httpx.ConnectError("refused")
    with pytest.raises(ModelError) as e:
        run(ollama(down).list_models())
    assert e.value.kind == "unavailable"


def test_openai_compat_sse_with_split_tool_args():
    sent = {}

    def handler(req):
        sent.update(json.loads(req.content))
        chunks = [
            {"choices": [{"delta": {"content": "Hi"}}]},
            {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "c9", "function": {"name": "f", "arguments": '{"x":'}}]}}]},
            {"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"arguments": " 2}"}}]}, "finish_reason": "tool_calls"}]},
        ]
        body = "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n"
        return httpx.Response(200, text=body)

    ad = OpenAICompat("lm", {"base_url": "http://x/v1"})
    ad.http = httpx.AsyncClient(base_url="http://x/v1", transport=httpx.MockTransport(handler))
    out = collect(ad.stream(SPEC, [Message("user", "hi", images=["data:image/png;base64,AA"])]))
    res = out[-1]
    assert out[0] == "Hi" and res.tool_calls[0].arguments == {"x": 2} and res.tool_calls[0].id == "c9"
    assert sent["messages"][0]["content"][1]["type"] == "image_url"


def test_max_tokens_reaches_the_wire():
    sent = {}

    def handler(req):
        sent.update(json.loads(req.content))
        return httpx.Response(200, text=json.dumps({"message": {"content": "x"}, "done": True}))
    collect(ollama(handler).stream(SPEC, [Message("user", "x")], max_tokens=123))
    assert sent["options"]["num_predict"] == 123
