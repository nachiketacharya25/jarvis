"""The act loop end to end through Core, with a scripted tool-calling model."""
from pathlib import Path

import httpx
from conftest import StubAdapter, run

from nach.permissions import ScriptedConfirmer
from nach.tools import tool
from nach.types import Intent, ModelResult, Request, TaskKind, ToolCall


def scripted(*turns):
    """Model that plays `turns` in order, one per model call made with tools offered.
    A turn is either text (final answer) or a list of (tool, args) calls."""
    turns = list(turns)
    seen = []

    def reply(messages, tools, schema):
        seen.append(list(messages))          # snapshot: the loop keeps appending to the same list
        t = turns.pop(0) if turns else "done."
        if isinstance(t, str):
            return ModelResult(t, "stub")
        return ModelResult("", "stub", tool_calls=[ToolCall(n, a) for n, a in t])
    reply.seen = seen
    return reply


def tooled(nach, reply, confirmer=None, **kw):
    core, parts, stub = nach(adapter=StubAdapter(replies={"m-fast": reply, "m-big": reply}), **kw)

    async def classify(ctx):
        return Intent(kind=TaskKind.TOOL_USE, complexity=0.4, needs_tools=True)
    core.intent.classify = classify
    parts["permissions"].confirmer = confirmer or ScriptedConfirmer()
    return core, parts


def tool_events(parts, rid):
    return [e["payload"] for e in parts["trace"].for_request(rid) if e["type"] == "tool.result"]


def test_write_verified_by_read_back(nach, tmp_path):
    target = tmp_path / "workspace" / "hello.txt"
    reply = scripted([("fs_write", {"path": str(target), "content": "hi there"})], "Wrote hello.txt.")
    core, parts = tooled(nach, reply)
    r = run(core.run(Request(text="write hi there to hello.txt in my workspace")))
    assert r.ok and target.read_text() == "hi there"
    ev = tool_events(parts, r.request_id)
    assert ev[0]["ok"] and ev[0]["level"] == 2 and "read back" in ev[0]["evidence"]
    assert parts["permissions"].audit_log(1)[0]["outcome"] == "ok"
    tool_msg = reply.seen[-1][-1]
    assert tool_msg.role == "tool" and "verified" in tool_msg.content


def test_invalid_args_are_corrected(nach, tmp_path):
    target = tmp_path / "workspace" / "a.txt"
    reply = scripted([("fs_write", {"path": str(target)})],                         # missing content
                     [("fs_write", {"path": str(target), "content": "ok"})], "fixed")
    core, parts = tooled(nach, reply)
    r = run(core.run(Request(text="write ok to a.txt")))
    ev = tool_events(parts, r.request_id)
    assert ev[0]["failure"] == "invalid_args" and ev[1]["ok"] and target.read_text() == "ok"
    assert "content: required" in reply.seen[1][-1].content


def test_identical_failure_is_blocked(nach, tmp_path):
    missing = str(tmp_path / "nope.txt")
    reply = scripted([("fs_read", {"path": missing})], [("fs_read", {"path": missing})], "It doesn't exist.")
    core, parts = tooled(nach, reply)
    r = run(core.run(Request(text="read nope.txt")))
    ev = tool_events(parts, r.request_id)
    assert [e["failure"] for e in ev] == ["not_found", "blocked"]
    assert "Do not repeat it" in reply.seen[2][-1].content


def test_transient_failure_retried_once(nach, tmp_path):
    calls = []

    @tool("flaky", "Fails once with a network error.", {"type": "object", "properties": {}}, risk=0, side_effects=False)
    async def flaky(args, ctx):
        calls.append(1)
        if len(calls) == 1:
            raise httpx.ConnectError("blip")
        return {"ok": True}
    reply = scripted([("flaky", {})], "worked")
    core, parts = tooled(nach, reply)
    parts["tools"].register(flaky.tool)
    r = run(core.run(Request(text="do the flaky thing")))
    ev = tool_events(parts, r.request_id)
    assert ev[0]["ok"] and ev[0]["attempts"] == 2 and len(calls) == 2


def test_confirmation_denied_means_nothing_happens(nach, tmp_path):
    outside = tmp_path / "outside" / "x.txt"                 # not the workspace → level 3
    reply = scripted([("fs_write", {"path": str(outside), "content": "x"})], "I couldn't — permission was denied.")
    conf = ScriptedConfirmer(["deny"])
    core, parts = tooled(nach, reply, conf)
    r = run(core.run(Request(text="write x to that file")))
    assert not outside.exists() and conf.asked[0].level == 3
    ev = tool_events(parts, r.request_id)
    assert ev[0]["failure"] == "permission_denied" and "Do NOT retry" in reply.seen[1][-1].content


def test_denied_tool_never_runs(nach, tmp_path):
    ran = []

    @tool("launch_missiles", "Very restricted.", {"type": "object", "properties": {}}, risk=5)
    async def launch(args, ctx):
        ran.append(1)
    reply = scripted([("launch_missiles", {})], "Not allowed.")
    core, parts = tooled(nach, reply, ScriptedConfirmer(default="once"))
    parts["tools"].register(launch.tool)
    run(core.run(Request(text="go")))
    assert ran == []


def test_tool_budget_is_enforced(nach, tmp_path):
    reply = scripted(*[[("time_now", {})]] * 20)
    core, parts = tooled(nach, reply, agents={"nach": {"max_steps": 3}})
    r = run(core.run(Request(text="loop forever")))
    assert len(tool_events(parts, r.request_id)) == 3
    assert "used all 3 tool rounds" in reply.seen[-1][-1].content


def test_unbacked_action_claim_is_corrected(nach, tmp_path):
    core, parts = tooled(nach, scripted("Done, I've created the file on your Desktop."))
    r = run(core.run(Request(text="create a file on my desktop")))
    assert "Correction: no tool actually performed that" in r.text
    warn = [e for e in parts["trace"].for_request(r.request_id) if e["type"] == "verify.warn"]
    assert warn and "claims an action" in warn[0]["payload"]["problems"][0]


def test_agent_scope_and_risk_ceiling(nach, tmp_path):
    from nach.agents import AgentResult
    from nach.tools import ToolContext
    reply = scripted([("fs_write", {"path": str(tmp_path / "workspace/x.txt"), "content": "x"})], "done")
    core, parts = tooled(nach, reply)
    ctx = ToolContext(request_id="r", session_id="s", channel="cli", cfg=core.cfg, home=tmp_path,
                      workspace=tmp_path / "workspace", bus=core.bus, memory=core.memory, vault=core.vault)

    async def go():
        return [x async for x in parts["agents"].run("research", "write a file", ctx)]
    items = run(go())
    res = items[-1]
    assert isinstance(res, AgentResult) and not res.ok
    assert "outside this agent's scope" in res.failures[0] and not (tmp_path / "workspace/x.txt").exists()


def test_imperatives_get_tools_and_fabricated_actions_are_corrected(nach):
    core, parts, stub = nach(adapter=StubAdapter(replies={"m-fast": "Quit command executed.", "m-big": "Quit command executed."}))
    r = run(core.run(Request(text="now quit Calculator")))
    assert parts["trace"].recent(30, "plan.decision")[-1]["payload"]["path"] == "tools"
    assert "Correction: no tool actually performed that" in r.text


def test_unbacked_claim_phrasings():
    from nach.verify import unbacked_claim
    for t in ("Quit command executed.", "The app has been closed.", "I've quit Calculator.", "Screenshot saved to desktop.",
              "Done, I typed hello."):
        assert unbacked_claim(t, 0), t
    for t in ("Python executes bytecode.", "You can quit apps with cmd+Q.", "I can open it if you like."):
        assert not unbacked_claim(t, 0), t
    assert not unbacked_claim("I've quit Calculator.", 1)


def test_plain_chat_offers_no_tools(nach):
    core, parts, stub = nach()
    run(core.run(Request(text="hey")))
    assert parts["trace"].recent(20, "plan.decision")[-1]["payload"]["path"] == "direct"
    assert Path  # noqa (keeps import used)


def test_rerun_allowed_after_world_changes(nach, tmp_path):
    ws = tmp_path / "workspace"
    ws.mkdir(exist_ok=True)
    test = f"test -f {ws}/fixed.txt"
    reply = scripted([("shell_run", {"command": test})],                                   # fails (exit 1)
                     [("shell_run", {"command": test})],                                   # identical → blocked
                     [("fs_write", {"path": str(ws / "fixed.txt"), "content": "ok"})],      # change the world
                     [("shell_run", {"command": test})],                                   # same call: allowed now
                     "fixed")
    core, parts = tooled(nach, reply)
    r = run(core.run(Request(text="make the check pass")))
    ev = tool_events(parts, r.request_id)
    assert [(e["tool"], e["failure"]) for e in ev] == [
        ("shell_run", "nonzero_exit"), ("shell_run", "blocked"), ("fs_write", None), ("shell_run", None)]


def test_path_routing_table(nach):
    from nach.types import Intent, TaskKind
    core, *_ = nach()
    cases = {"my build passed on the first try": "direct", "I need you to open Safari": "tools",
             "now quit Calculator": "tools", "what is the capital of Japan?": "direct",
             "I put the invoice in Downloads, file it into my vault": "tools", "take a screenshot": "tools"}
    for text, want in cases.items():
        assert core._path(Intent(kind=TaskKind.CONVERSATION, complexity=0.3), text) == want, text
    assert core._path(Intent(kind=TaskKind.CONVERSATION, complexity=0.1, mode="serious"), "my dog died") == "direct"


def test_history_records_completed_actions(nach, tmp_path):
    target = tmp_path / "workspace" / "h.txt"
    reply = scripted([("fs_write", {"path": str(target), "content": "x"})], "done")
    core, parts = tooled(nach, reply)
    run(core.run(Request(text="write x to h.txt", session_id="hist")))
    last = core.sessions["hist"][-1].content
    assert "[actions completed for that request: fs_write(" in last
