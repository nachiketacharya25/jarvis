"""Planner: validation, approval, dependency-ordered execution, step verification, replanning."""
import json

from conftest import StubAdapter, run

from nach.permissions import ScriptedConfirmer
from nach.planner import Plan, Step
from nach.types import Intent, ModelResult, Request, TaskKind, ToolCall


def plan_json(*steps, goal="do the thing"):
    return json.dumps({"goal": goal, "steps": [
        {"description": d, "agent": a, "depends_on": [int(x) for x in deps], "success": f"{d} is done"}
        for i, d, a, deps in steps]})


class World:
    """Scripted model: answers by what's being asked (plan / check / agent work / synthesis)."""

    def __init__(self, plans, agent_turns, checks=None):
        self.plans, self.agent_turns, self.checks = list(plans), dict(agent_turns), list(checks or [])
        self.synthesis = []

    def __call__(self, messages, tools, schema):
        system = messages[0].content
        if "planning engine" in system:
            return self.plans.pop(0)
        if "Decide whether a step" in system:
            ok = self.checks.pop(0) if self.checks else True
            return json.dumps({"ok": ok, "reason": "looks done" if ok else "criterion not met"})
        if system.startswith("You are NACH's "):
            agent = system.split("You are NACH's ")[1].split(" agent")[0]
            turns = self.agent_turns.get(agent, [])
            last = messages[-1]
            if last.role == "tool" or not turns:        # after a tool round, report
                return ModelResult(f"{agent} finished", "stub")
            t = turns.pop(0)
            return ModelResult("", "stub", tool_calls=[ToolCall(n, a) for n, a in t])
        self.synthesis.append(messages[-1].content)
        return "Here's what I did."


def planned(nach, world, confirmer=None):
    core, parts, _ = nach(adapter=StubAdapter(replies={"m-fast": world, "m-big": world}))

    async def classify(ctx):
        return Intent(kind=TaskKind.TOOL_USE, complexity=0.8, needs_tools=True, needs_planning=True)
    core.intent.classify = classify
    parts["permissions"].confirmer = confirmer or ScriptedConfirmer(default="once")
    return core, parts


def events(parts, rid, prefix="plan."):
    return [e for e in parts["trace"].for_request(rid) if e["type"].startswith(prefix)]


def test_validation_and_order(nach):
    _, parts = planned(nach, World([], {}))
    parts["agents"].specs["browser"].tools = ["ghost_*"]          # an agent whose tools don't exist
    p = parts["planner"]
    good = Plan("g", [Step("1", "a", "research"), Step("2", "b", "document", ["1"])])
    assert p.validate(good) == [] and [s.id for s in p.order(good)] == ["1", "2"]
    cyc = Plan("g", [Step("1", "a", "research", ["2"]), Step("2", "b", "document", ["1"])])
    assert "cycle" in " ".join(p.validate(cyc))
    bad = Plan("g", [Step("1", "a", "browser"), Step("2", "b", "nobody", ["9"])])
    errs = " ".join(p.validate(bad))
    assert "unavailable agent 'browser'" in errs and "'nobody'" in errs and "unknown step '9'" in errs


def test_plan_runs_with_approval_and_dependencies(nach, tmp_path):
    world = World([plan_json(("1", "find facts", "research", []), ("2", "write the note", "document", ["1"]))],
                  {"research": [[("time_now", {})]],
                   "document": [[("vault_write_note", {"title": "Facts", "content": "facts here"})]]})
    conf = ScriptedConfirmer(["once"])
    core, parts = planned(nach, world, conf)
    r = run(core.run(Request(text="research facts then write them up as a note")))
    assert r.ok and r.text == "Here's what I did."
    assert conf.asked[0].kind == "plan"                         # document agent can reach level 3 → one approval
    types = [e["type"] for e in events(parts, r.request_id)]
    assert types[:3] == ["plan.decision", "plan.created", "plan.approved"]
    assert types.count("plan.step.done") == 2 and types[-1] == "plan.done"
    assert (parts["vault"].root / "Notes/Facts.md").exists()
    saved = parts["planner"].recent(1)[0]
    assert saved["status"] == "done" and [s["status"] for s in saved["steps"]] == ["done", "done"]
    assert "[DONE] find facts" in world.synthesis[0]


def test_rejected_plan_runs_nothing(nach):
    world = World([plan_json(("1", "write it", "document", []))],
                  {"document": [[("vault_write_note", {"title": "X", "content": "y"})]]})
    core, parts = planned(nach, world, ScriptedConfirmer(["deny"]))
    r = run(core.run(Request(text="write it")))
    assert "not approved" in r.text
    assert not (parts["vault"].root / "Notes/X.md").exists()
    assert parts["planner"].recent(1)[0]["status"] == "rejected"


def test_failed_step_triggers_replan(nach, tmp_path):
    world = World([plan_json(("1", "read the config", "research", [])),
                   plan_json(("1", "search memory instead", "research", []))],
                  {"research": [[("fs_read", {"path": str(tmp_path / "missing.cfg")})],   # step fails (all tools fail)
                                [("memory_search", {"query": "config"})]]})
    core, parts = planned(nach, world)
    r = run(core.run(Request(text="find my config")))
    types = [e["type"] for e in events(parts, r.request_id)]
    assert "plan.step.failed" in types and "plan.replanned" in types and types[-1] == "plan.done"
    saved = parts["planner"].recent(1)[0]
    assert saved["replans"] == 1 and saved["status"] == "done"
    assert [s["status"] for s in saved["steps"]] == ["failed", "done"]
    assert saved["steps"][1]["id"].startswith("r1_")


def test_criterion_check_can_fail_a_step(nach):
    world = World([plan_json(("1", "look it up", "research", [])), plan_json(("1", "try again", "research", [])),
                   plan_json(("1", "and again", "research", []))],
                  {"research": [[("time_now", {})], [("time_now", {})], [("time_now", {})]]},
                  checks=[False, False, False])
    core, parts = planned(nach, world)
    r = run(core.run(Request(text="look it up")))
    saved = parts["planner"].recent(1)[0]
    assert saved["replans"] == 2 and saved["status"] == "failed"          # max_replans respected, then honest failure
    assert "FAILED" in world.synthesis[0]


def test_unplannable_request_falls_back_to_direct(nach):
    class W(World):
        def __call__(self, messages, tools, schema):
            if "planning engine" in messages[0].content:
                return "not json at all"
            if tools:
                return ModelResult("Did it directly.", "stub")
            return super().__call__(messages, tools, schema)
    core, parts = planned(nach, W([], {}))
    r = run(core.run(Request(text="do a complicated thing")))
    assert r.ok and r.text == "Did it directly."
    decisions = [e["payload"]["path"] for e in parts["trace"].for_request(r.request_id) if e["type"] == "plan.decision"]
    assert decisions == ["planned", "tools"]


def test_replan_drops_repeats_of_finished_work(nach, tmp_path):
    world = World([plan_json(("1", "look up the facts", "research", []), ("2", "read the config", "research", ["1"])),
                   plan_json(("1", "look up the facts", "research", []), ("2", "search memory for config", "research", []))],
                  {"research": [[("time_now", {})], [("fs_read", {"path": str(tmp_path / "nope")})],
                                [("memory_search", {"query": "config"})]]})
    core, parts = planned(nach, world)
    r = run(core.run(Request(text="find facts then my config")))
    saved = parts["planner"].recent(1)[0]
    descs = [s["description"] for s in saved["steps"]]
    assert descs.count("look up the facts") == 1 and saved["status"] == "done"


def test_plan_time_budget(nach):
    world = World([plan_json(("1", "a", "research", []), ("2", "b", "research", []))], {"research": []})
    core, parts = planned(nach, world)
    parts["planner"].cfg["max_seconds"] = 0
    r = run(core.run(Request(text="do a then b")))
    assert parts["planner"].recent(1)[0]["status"] in ("failed", "partial")
    assert any(e["type"] == "plan.timeout" for e in parts["trace"].for_request(r.request_id))


def test_all_tools_agent_is_not_plannable(nach):
    _, parts = planned(nach, World([], {}))
    assert "nach" in parts["agents"].available() and "nach" not in parts["agents"].available(plannable=True)


def test_prune_answer_steps_and_remap_duplicates(nach):
    _, parts = planned(nach, World([], {}))
    done = [Step("1", "look up the facts", "research", status="done")]
    new = [Step("r1_1", "Look up the facts", "research"), Step("r1_2", "write the note", "document", ["r1_1"]),
           Step("r1_3", "Tell the user the default value", "planning", ["r1_2"])]
    kept = parts["planner"]._prune(new, done)
    assert [s.id for s in kept] == ["r1_2"] and kept[0].depends_on == ["1"]


def test_agent_nudged_when_it_describes_instead_of_acting(nach):
    class W(World):
        def __call__(self, messages, tools, schema):
            system = messages[0].content
            if system.startswith("You are NACH's document agent"):
                if messages[-1].role == "tool":
                    return ModelResult("Saved.", "stub")
                if "didn't perform it" in messages[-1].content:
                    return ModelResult("", "stub", tool_calls=[ToolCall("vault_write_note", {"title": "N", "content": "c"})])
                return ModelResult("# N\nHere is the note text.", "stub")       # prose instead of the tool call
            return super().__call__(messages, tools, schema)
    core, parts = planned(nach, W([plan_json(("1", "write a note about c", "document", []))], {}))
    r = run(core.run(Request(text="write a note about c")))
    assert (parts["vault"].root / "Notes/N.md").exists()
    assert any(e["type"] == "tool.nudge" for e in parts["trace"].for_request(r.request_id))
    assert parts["planner"].recent(1)[0]["replans"] == 0
