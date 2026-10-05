"""Against the real local runtime. Run: uv run pytest -m live"""
import asyncio

import pytest

from nach.core import build
from nach.types import Request, TaskKind

pytestmark = pytest.mark.live


@pytest.fixture(scope="module")
def live(tmp_path_factory):
    # isolated state: live tests use the real models but never the user's real memory or vault
    home = tmp_path_factory.mktemp("nach-live")
    mp = pytest.MonkeyPatch()
    mp.setenv("NACH_HOME", str(home))
    # one loop for the module: httpx connection pools are bound to the loop that opened them
    loop = asyncio.new_event_loop()
    core, parts = build({"obsidian": {"vault": str(home / "vault")}})
    parts["run"] = loop.run_until_complete
    parts["run"](core.models.refresh())
    if core.models.runtime_errors:
        pytest.skip(f"runtime down: {core.models.runtime_errors}")
    missing = [k for k in core.models.specs if not core.models.is_installed(k)]
    if missing:
        pytest.skip(f"models not installed: {missing}")
    yield core, parts
    loop.close()
    mp.undo()


def test_chat_round_trip(live):
    core, parts = live
    r = parts["run"](core.run(Request(text="Reply with exactly the word: pong", session_id="live")))
    assert r.ok and "pong" in r.text.lower()
    assert "request.done" in [e["type"] for e in parts["trace"].for_request(r.request_id)]


def test_model_classifier_structured_output(live):
    core, parts = live
    from nach.types import Context
    core.intent.cfg = {**core.intent.cfg, "classifier": "model"}
    i = parts["run"](core.intent.classify(Context(request=Request(
        text="Write a Python function that parses ISO dates and add unit tests"), history=[])))
    assert i.reason.startswith("model:") and i.kind is TaskKind.CODING


def test_embeddings(live):
    core, parts = live
    v = parts["run"](core.models.embed(["hello", "world"]))
    assert len(v) == 2 and len(v[0]) > 100
