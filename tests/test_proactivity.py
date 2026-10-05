import asyncio
import json
import plistlib
from datetime import datetime

import pytest
from conftest import StubAdapter, run

from nach.events import EventHub, FileWatcher, Proactivity, post_to_inbox
from nach.notify import Notifier
from nach.scheduler import local_tz
from nach.types import Event


def at(hour):
    t = datetime(2026, 10, 5, hour, 0, tzinfo=local_tz()).timestamp()
    return lambda: t


def notifier(parts, hour=14, budget=3, focus=False):
    async def f():
        return focus
    cfg = {"proactivity": {"budget_per_hour": budget, "banners": False}}
    return Notifier(cfg, parts["db"], parts["bus"], deliver=lambda t, b: None, focus=f, now=at(hour))


# ------------------------------------------------------------------ attention gate
def test_gate_rules(nach):
    _, parts, _ = nach()
    n = notifier(parts)
    assert run(n.notify("a", priority="normal", key="k1"))[0] == "delivered"
    assert run(n.notify("a again", priority="normal", key="k1")) == ("suppressed", "duplicate of a recent notification")
    assert run(n.notify("low", priority="low"))[0] == "batched"
    for i in range(2):
        run(n.notify(f"n{i}"))
    assert run(n.notify("over budget"))[1].startswith("hourly attention budget")
    assert run(n.notify("prod down", priority="urgent"))[0] == "delivered"          # urgent cuts through
    assert run(n.notify("your reminder", priority="user"))[0] == "delivered"


def test_quiet_hours_and_focus_hold_but_urgent_passes(nach):
    _, parts, _ = nach()
    night = notifier(parts, hour=2)
    assert run(night.notify("fyi"))[0] == "held"
    assert run(night.notify("deploy failed", priority="urgent"))[0] == "delivered"
    meeting = notifier(parts, hour=14, focus=True)
    assert run(meeting.notify("fyi 2")) == ("held", "you're in a meeting/focus app")


def test_digest_collects_held_items(nach):
    _, parts, _ = nach()
    n = notifier(parts, budget=0)
    for i in range(4):
        run(n.notify(f"thing {i}"))
    assert run(n.flush_digest()) == 4
    assert n.recent(1)[0]["title"] == "4 things while you were busy"
    assert run(n.flush_digest()) == 0


# ------------------------------------------------------------------ proactivity
def pro(nach, **cfg):
    core, parts, stub = nach(proactivity=cfg) if cfg else nach()
    n = notifier(parts, budget=cfg.get("budget_per_hour", 3))
    p = Proactivity(parts["cfg"], parts["bus"], n, core.memory, core, parts["permissions"], core.models, now=at(14))
    return p, n, core, parts


def ev(type, **payload):
    return Event(type=f"event.{type}", payload=payload)


def test_threshold_follows_proactivity_slider(nach):
    hi = Proactivity({"personality": {"proactivity": 85}}, None, None)
    lo = Proactivity({"personality": {"proactivity": 30}}, None, None)
    assert hi.cfg["threshold"] == 0.45 and lo.cfg["threshold"] > 0.75


def test_relevance_memory_boost_and_repeat_decay(nach):
    p, n, core, parts = pro(nach)
    run(core.memory.remember("The user is building Tidepool, a habit tracker", "project", key="project:tidepool"))
    plain, _ = run(p.relevance(ev("file.added", path="/x/holiday.jpg", name="holiday.jpg", dir="/x")))
    related, why = run(p.relevance(ev("file.added", path="/x/spec.md", name="tidepool habit tracker spec.md", dir="/x")))
    assert related > plain and any("relates to" in w for w in why)
    first, _ = run(p.relevance(ev("build.failed", project="api")))
    again, why = run(p.relevance(ev("build.failed", project="api")))
    assert again < first and any("seen 1" in w for w in why)


def test_decisions_notify_ignore_urgent(nach):
    p, n, *_ = pro(nach)
    d = run(p.handle(ev("app.switched", app="Safari")))
    assert d["action"] == "ignore"
    d = run(p.handle(ev("build.failed", project="tidepool")))
    assert d["action"] == "notify" and n.recent(1)[0]["priority"] == "urgent"


def test_handler_offers_instead_of_acting(nach):
    p, n, core, parts = pro(nach)
    d = run(p.handle(ev("file.added", path="/Users/x/Downloads/invoice.pdf", name="invoice.pdf", ext="pdf", dir="/Users/x/Downloads")))
    assert d["action"] == "offered"
    note = n.recent(1)[0]
    assert note["action"]["request"].startswith("Summarise the document at /Users/x/Downloads/invoice.pdf")
    assert "Want me to" in note["body"]


def test_act_handler_runs_on_event_channel_with_grant(nach):
    p, n, core, parts = pro(nach, handlers=[{"name": "auto", "on": "note.created", "mode": "act",
                                             "request": "file the note {title}", "tools": ["memory_search"]}])
    d = run(p.handle(ev("note.created", title="Q4 plan")))
    assert d["action"] == "acted"
    assert parts["trace"].recent(50, "request.received")[-1]["payload"]["channel"] == "event"
    assert parts["permissions"].plan_grants == {}


def test_no_spam(nach):
    p, n, *_ = pro(nach, budget_per_hour=3, weights={"file.added": 0.6})
    for i in range(50):
        run(p.handle(ev("file.added", path=f"/d/junk{i}.zip", name=f"junk{i}.zip", ext="zip", dir="/d")))
    statuses = [r["status"] for r in n.recent(100)]
    assert statuses.count("delivered") <= 3 and len(statuses) == 50


# ------------------------------------------------------------------ sources
def test_file_watcher_ignores_partials_and_waits_for_stable(nach, tmp_path):
    core, parts, _ = nach()
    hub = EventHub(core.bus)
    dl = tmp_path / "dl"
    dl.mkdir()
    tmp_path = dl
    w = FileWatcher(hub, [str(dl)], settle_s=0.1)

    async def go():
        stop = asyncio.Event()
        task = asyncio.create_task(w.run(stop))
        await asyncio.sleep(0.5)
        (tmp_path / "big.pdf.crdownload").write_bytes(b"x" * 10)
        await asyncio.sleep(0.8)
        (tmp_path / "big.pdf.crdownload").rename(tmp_path / "big.pdf")
        (tmp_path / ".DS_Store").write_bytes(b"x")
        events = []
        try:
            while True:
                events.append(await asyncio.wait_for(hub.queue.get(), 3))
        except TimeoutError:
            pass
        stop.set()
        await task
        return events
    events = run(go())
    assert [e.payload["name"] for e in events] == ["big.pdf"] and events[0].type == "event.file.added"


def test_ingest_validation_and_inbox(nach):
    core, parts, _ = nach()
    hub = EventHub(core.bus, parts["db"])
    with pytest.raises(ValueError):
        run(hub.ingest("Bad Type!"))
    post_to_inbox(parts["db"], "build.failed", {"project": "x"})
    assert run(hub.drain_inbox()) == 1 and hub.queue.get_nowait().payload == {"project": "x"}


# ------------------------------------------------------------------ personality
def test_serious_mode_and_persistence(nach, tmp_path, monkeypatch):
    from nach.config import load, save_personality
    from nach.intent import heuristic
    from nach.personality import IDENTITY, Personality
    from nach.types import Context, Request
    i = heuristic(Context(request=Request(text="my dog died this morning"), history=[]))
    assert i.mode == "serious"
    p = Personality({"personality": {"humor": 80, "sarcasm": 50}})
    assert p.effective("serious")["humor"] == 0 and "No jokes" in p.directives("serious")
    prompt = p.system_prompt("serious")
    assert prompt.index(IDENTITY[:40]) < prompt.index("Style")             # ground rules come before style
    monkeypatch.setenv("NACH_HOME", str(tmp_path))
    save_personality({**p.traits, "humor": 20})
    assert load()["personality"]["humor"] == 20


def test_voice_and_text_share_the_prompt(nach):
    core, parts, stub = nach()
    run(core.run(__import__("nach.types", fromlist=["Request"]).Request(text="hi there friend", channel="chat")))
    text_sys = stub.calls[-1][1][0].content
    run(core.run(__import__("nach.types", fromlist=["Request"]).Request(text="hi there friend", channel="voice")))
    voice_sys = stub.calls[-1][1][0].content
    assert voice_sys.startswith(text_sys.split("\n\nThis reply will be spoken")[0][:500])


# ------------------------------------------------------------------ daemon
def test_launchd_plist(tmp_path):
    from nach import daemon as D
    path = D.install(tmp_path, agents_dir=tmp_path / "LaunchAgents", load=False)
    data = plistlib.loads(path.read_bytes())
    assert data["Label"] == "com.nach.daemon" and data["ProgramArguments"][1:] == ["serve", "--no-open"]
    assert data["RunAtLoad"] and data["KeepAlive"]["Crashed"] and "/opt/homebrew/bin" in data["EnvironmentVariables"]["PATH"]
    assert D.uninstall(agents_dir=tmp_path / "LaunchAgents", unload=False) and not path.exists()
