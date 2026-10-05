import asyncio
import time
from datetime import datetime

import pytest
from conftest import StubAdapter, run

from nach.scheduler import describe, local_tz, next_calendar, parse_when
from nach.types import ModelResult, ToolCall


class Clock:
    def __init__(self, t=None):
        self.t = t or datetime(2026, 10, 5, 10, 0, tzinfo=local_tz()).timestamp()      # a Monday, 10:00

    def __call__(self):
        return self.t


def sched(nach, reply="Done: summary of new notes.", **kw):
    core, parts, stub = nach(adapter=StubAdapter(replies={"m-fast": reply, "m-big": reply}), **kw)
    s, clock = parts["scheduler"], Clock()
    s.now = parts["notifier"].now = clock
    return s, clock, parts, stub


# ------------------------------------------------------------------ time specs
def test_when_parsing():
    now = Clock()()
    assert parse_when({"in_minutes": 5}, now) == ("once", {"at": now + 300}, now + 300)
    kind, spec, first = parse_when({"every": "weekdays 09:00"}, now)
    assert kind == "calendar" and datetime.fromtimestamp(first, local_tz()).strftime("%a %H:%M") == "Tue 09:00"
    kind, spec, first = parse_when({"every": "daily 11:30"}, now)
    assert datetime.fromtimestamp(first, local_tz()).strftime("%a %H:%M") == "Mon 11:30"
    assert parse_when({"every": "30m"}, now)[2] == now + 1800
    assert describe(*parse_when({"every": "friday 18:00"}, now)[:2]) == "fri at 18:00"
    for bad in ({"at": "2020-01-01T00:00"}, {"every": "10s"}, {"every": "whenever"}, {}, {"in_minutes": -1}):
        with pytest.raises(ValueError):
            parse_when(bad, now)


def test_calendar_skips_weekends():
    fri = datetime(2026, 10, 9, 10, 0, tzinfo=local_tz()).timestamp()
    nxt = next_calendar({"time": "09:00", "days": [0, 1, 2, 3, 4]}, fri)
    assert datetime.fromtimestamp(nxt, local_tz()).strftime("%a %d %H:%M") == "Mon 12 09:00"


# ------------------------------------------------------------------ runs
def test_reminder_fires_once_then_done(nach):
    s, clock, parts, _ = sched(nach)
    job = s.create("stretch", {"in_minutes": 1}, {"type": "notify", "title": "stretch"})
    assert run(s.tick()) == []                                    # not due yet
    clock.t += 61

    async def go():
        await s.tick()
        await asyncio.gather(*s.running.values())
    run(go())
    assert s.get(job["id"])["status"] == "done" and s.runs(job["id"])[0]["status"] == "ok"
    assert parts["notifier"].recent(1)[0]["title"] == "stretch"
    assert parts["notifier"].recent(1)[0]["status"] == "delivered"   # user-requested: bypasses the attention gate


def test_recurring_ask_job_uses_its_grant_only(nach):
    s, clock, parts, stub = sched(nach)
    seen = {}

    def reply(messages, tools, schema):
        if messages[-1].role == "tool":
            seen["result"] = messages[-1].content
            return "done"
        return ModelResult("", "stub", tool_calls=[ToolCall("memory_search", {"query": "notes"}),
                                                   ToolCall("fs_trash", {"path": "/tmp/x"})])
    stub.replies.update({"m-fast": reply, "m-big": reply})
    job = s.create("digest", {"every": "daily 09:00"}, {"type": "ask", "request": "summarise new notes"},
                   approved_tools=["memory_search"])
    r = run(s.run_now(job["id"]))
    assert r["status"] == "ok"
    audit = {row["tool"]: row for row in parts["permissions"].audit_log(10)}
    assert audit["memory_search"]["decision"] == "allow"
    assert audit["fs_trash"]["decision"] == "deny" and "schedule" in audit["fs_trash"]["reason"]
    assert parts["trace"].recent(50, "request.received")[-1]["payload"]["channel"] == "schedule"
    assert parts["permissions"].plan_grants == {}                 # grant doesn't outlive the run


def test_timeout_and_transient_retry(nach):
    s, clock, parts, _ = sched(nach)
    calls = []

    async def slow(job, rid):
        calls.append(1)
        await asyncio.sleep(5)
    s._act = slow
    job = s.create("slow", {"every": "hourly"}, {"type": "notify"}, timeout_s=0.05, max_retries=1)
    s.db.execute("UPDATE jobs SET backoff_s=0 WHERE id=?", (job["id"],))
    run(s.run_now(job["id"]))
    runs = s.runs(job["id"])
    assert [r["status"] for r in runs] == ["timeout", "timeout"] and len(calls) == 2   # retried once, then gave up
    assert parts["notifier"].recent(1)[0]["title"].startswith("Scheduled job failed")


def test_deterministic_failure_not_retried(nach):
    s, *_ = sched(nach)
    job = s.create("bad", {"every": "hourly"}, {"type": "tool", "tool": "fs_read", "args": {"path": "/nope/x"}},
                   approved_tools=["fs_read"])
    run(s.run_now(job["id"]))
    assert len(s.runs(job["id"])) == 1 and s.runs(job["id"])[0]["status"] == "failed"


def test_cancel_running_job(nach):
    s, *_ = sched(nach)

    async def forever(job, rid):
        await asyncio.sleep(60)
    s._act = forever
    job = s.create("long", {"in_minutes": 1}, {"type": "notify"})
    s.now = lambda: time.time() + 120

    async def go():
        await s.tick()
        await asyncio.sleep(0.05)
        s.set_status(job["id"], "cancelled")
        await asyncio.gather(*s.running.values(), return_exceptions=True)
    run(go())
    assert s.get(job["id"])["status"] == "cancelled" and s.runs(job["id"])[0]["status"] == "cancelled"


def test_restart_recovery(nach):
    s, clock, *_ = sched(nach)
    recent = s.create("recent", {"in_minutes": 1}, {"type": "notify"})
    old = s.create("old", {"every": "hourly"}, {"type": "notify"})
    s.db.execute("INSERT INTO job_runs VALUES ('r1', ?, ?, NULL, 'running', 1, '', '')", (recent["id"], clock.t))
    clock.t += 2 * 3600 + 120                                     # NACH was off for two hours
    s.db.execute("UPDATE jobs SET next_run=? WHERE id=?", (clock.t - 600, recent["id"]))          # missed 10 min ago
    res = s.recover()
    assert res["interrupted"] == 1 and res["skipped_missed"] == 1
    assert s.get(old["id"])["next_run"] > clock.t                 # moved to its next slot, not run 2x
    assert s.get(recent["id"])["next_run"] <= clock.t             # within catch-up: will run now


def test_condition_job_fires_on_edge(nach, tmp_path):
    s, *_ = sched(nach)
    flag = tmp_path / "ready.txt"
    job = s.create("wait for file", {"every": "5m"},
                   {"type": "notify", "title": "file is ready", "check": {"tool": "fs_read", "args": {"path": str(flag)}}},
                   approved_tools=["fs_read"])
    assert run(s.run_now(job["id"]))["output"].startswith("condition false")
    flag.write_text("ok")
    assert run(s.run_now(job["id"]))["output"].startswith("condition met")
    assert run(s.run_now(job["id"]))["output"].startswith("condition still true")       # no repeat notification


def test_schedule_task_tool_levels(nach):
    s, clock, parts, _ = sched(nach)
    t = parts["tools"].get("schedule_task")
    assert t.risk == 3 and parts["tools"].get("reminder_set").risk == 2
    from nach.tools.builtin.schedule import schedule_task
    from nach.verify import ToolFailure

    @__import__("nach.tools", fromlist=["tool"]).tool("nuke", "x", {"type": "object", "properties": {}}, risk=5)
    async def nuke(args, ctx):
        pass
    parts["tools"].register(nuke.tool)
    ctx = parts["scheduler"].core._tool_ctx(__import__("nach.types", fromlist=["Request"]).Request(text=""))
    with pytest.raises(ToolFailure) as e:
        run(schedule_task.tool.run({"name": "x", "when": {"every": "hourly"}, "request": "y", "tools": ["nuke"]}, ctx))
    assert "can't be pre-approved" in str(e.value)


def test_create_is_idempotent(nach):
    s, *_ = sched(nach)
    a = s.create("oven", {"in_minutes": 2}, {"type": "notify", "title": "oven"})
    b = s.create("oven", {"in_minutes": 2}, {"type": "notify", "title": "oven"})
    c = s.create("oven", {"in_minutes": 30}, {"type": "notify", "title": "oven"})
    assert b["id"] == a["id"] and b.get("deduplicated") and c["id"] != a["id"]
