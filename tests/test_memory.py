import json
import time

from conftest import StubAdapter, run

from nach.models import ModelError
from nach.types import Request


def mem(nach, **kw):
    core, parts, stub = nach(**kw)
    return parts["memory"], core, parts, stub


def test_insert_dedupe_and_provenance(nach):
    m, *_ = mem(nach)
    a, act = run(m.remember("The user prefers dark mode in editors", "preference", source="conversation:r1"))
    assert act == "inserted"
    b, act = run(m.remember("The user prefers dark mode in all editors", "preference", source="conversation:r2",
                            confidence=0.7))
    assert act == "updated" and a == b                     # paraphrase merged, not duplicated
    it = m.get(a)
    assert it.meta["sources"] == ["conversation:r1", "conversation:r2"] and it.confidence >= 0.8


def test_key_conflict_supersedes(nach):
    m, *_ = mem(nach)
    old, _ = run(m.remember("The user's editor theme is dark", "preference", key="pref:theme"))
    new, act = run(m.remember("The user's editor theme is solarized light", "preference", key="pref:theme"))
    assert act == "superseded" and new != old
    assert m.get(old).archived and m.get(new).meta["supersedes"] == old


def test_secrets_are_refused(nach):
    m, _, parts, _ = mem(nach)
    for s in ("my password is hunter2", "use ghp_abcdefghijklmnopqrstuvwxyz0123 for github",
              "card 4111 1111 1111 1111", "PAN is ABCDE1234F"):
        assert run(m.remember(s))[1] == "rejected:secret", s
    assert m.list() == []
    assert parts["trace"].recent(10, "memory.rejected")


def test_recall_relevance_privacy_expiry_kinds(nach):
    m, *_ = mem(nach)
    run(m.remember("The user is building Meridian, a finance app", "project", key="project:meridian"))
    run(m.remember("The user's sister Priya lives in Pune", "entity", key="person:priya", privacy="sensitive"))
    run(m.remember("The user is travelling to Goa this week", "episodic", ttl_days=7))
    hits = run(m.recall("how is meridian going"))
    assert hits and hits[0].kind == "project"
    assert run(m.recall("where does priya live", max_privacy="personal")) == []
    assert run(m.recall("where does priya live", max_privacy="sensitive"))[0].key == "person:priya"
    assert run(m.recall("goa trip"))                                  # alive now
    assert m.maintain(now=time.time() + 8 * 86400)["expired"] == 1
    assert run(m.recall("goa trip")) == []                            # expired
    assert run(m.recall("meridian", kinds=["entity"])) == []


def test_keyword_fallback_without_embeddings(nach):
    stub = StubAdapter()
    m, *_ = mem(nach, adapter=stub)
    run(m.remember("The user deploys Meridian with make ship", "procedural"))
    stub.embed_error = ModelError("unavailable", "embedder down")
    run(m.remember("The user's dog is called Bruno", "entity"))       # stored without a vector
    hits = run(m.recall("what is my dog called bruno"))
    assert [h.content for h in hits] == ["The user's dog is called Bruno"]


def test_forget_is_hard_delete(nach):
    m, *_ = mem(nach)
    mid, _ = run(m.remember("The user likes cold brew", "preference"))
    assert run(m.forget(mid)) and m.get(mid) is None
    assert run(m.recall("cold brew coffee")) == []


def test_stale_episodic_archived(nach):
    m, *_ = mem(nach)
    mid, _ = run(m.remember("The user had a routine standup", "episodic", importance=0.2))
    m.db.execute("UPDATE memory SET last_accessed=? WHERE id=?", (time.time() - 400 * 86400, mid))
    assert m.maintain()["archived_stale"] == 1 and m.get(mid).archived


EXTRACT = json.dumps({"memories": [
    {"kind": "preference", "key": "pref:answers", "content": "The user wants short answers", "importance": 0.8,
     "confidence": 0.9, "privacy": "personal", "ttl_days": 0},
    {"kind": "project", "key": "project:meridian", "content": "Meridian is the user's finance app for India",
     "importance": 0.9, "confidence": 0.9, "privacy": "personal", "ttl_days": 0}]})


def test_capture_lifecycle_through_core(nach):
    def reply(messages, tools, schema):
        return EXTRACT if schema else "Noted."
    m, core, parts, stub = mem(nach, adapter=StubAdapter(replies={"m-fast": reply}), memory={"capture": True})
    r = run(core.run(Request(text="I'm building Meridian, a finance app for India. Keep answers short.")))
    stored = m.list()
    assert {i.kind for i in stored} == {"preference", "project"}
    assert all(i.source == f"conversation:{r.request_id}" for i in stored)
    ev = [e["type"] for e in parts["trace"].for_request(r.request_id)]
    assert ev.count("memory.store") == 2 and ev[-1] == "request.remembered"
    # next request: memories reach the prompt
    run(core.run(Request(text="what's the status of meridian?")))
    msgs = next(msgs for mid, msgs in reversed(stub.calls) if msgs[0].content.startswith("You are NACH"))
    assert "Meridian is the user's finance app" in msgs[-1].content       # per-request context lives in the user turn


def test_capture_skips_small_talk_and_survives_garbage(nach):
    m, core, parts, stub = mem(nach, adapter=StubAdapter(replies={"m-fast": "not json"}), memory={"capture": True})
    run(core.run(Request(text="thanks!")))
    assert len(stub.calls) == 1                        # no extraction call for small talk
    r = run(core.run(Request(text="I prefer tabs over spaces, remember that")))
    assert r.ok and m.list() == []
    assert parts["trace"].recent(5, "memory.capture_failed")


def test_capture_gate(nach):
    m, *_ = mem(nach, memory={"capture": True})
    yes = ["my colleague Arjun is reviewing the auth code this week", "I always want metric units",
           "Tidepool now uses Postgres instead of SQLite", "remember the wifi is on the 5GHz band"]
    no = ["what's 5 miles in km?", "write a haiku about rain", "how does TCP slow start work",
          "thanks!", "ok cool"]
    assert all(m.worth_extracting(Request(text=t)) for t in yes), [t for t in yes if not m.worth_extracting(Request(text=t))]
    assert not any(m.worth_extracting(Request(text=t)) for t in no), [t for t in no if m.worth_extracting(Request(text=t))]


def test_standing_preferences_always_in_prompt(nach):
    m, core, _, stub = mem(nach)
    run(m.remember("The user wants all answers in metric units", "preference", importance=0.8))
    run(m.remember("The user mildly likes the colour teal", "preference", importance=0.2))
    run(core.run(Request(text="how far is 5 miles?")))          # nothing semantically close to "metric"
    system, user = stub.calls[-1][1][0].content, stub.calls[-1][1][-1].content
    assert "Standing preferences" in system and "metric units" in system and "teal" not in system
    # the clock changes every request, so it lives in the user turn: the system prompt stays a cacheable prefix
    assert "time:" not in system and "time:" in user


def test_capture_runs_after_final_answer(nach):
    order = []

    def reply(messages, tools, schema):
        order.append("extract" if schema else "answer")
        return EXTRACT if schema else "Noted."
    m, core, parts, _ = mem(nach, adapter=StubAdapter(replies={"m-fast": reply}), memory={"capture": True})

    async def go():
        async for ch in core.stream(Request(text="I'm building Meridian, keep answers short")):
            if ch.final:
                order.append("final")
        await core.drain()
    run(go())
    assert order == ["answer", "final", "extract"] and len(m.list()) == 2


def test_capture_privacy_floor_and_relations(nach):
    extract = json.dumps({"memories": [
        {"kind": "episodic", "key": "health:knee", "content": "The user has physio for their knee on Thursday",
         "importance": 0.5, "confidence": 0.9, "privacy": "personal", "ttl_days": 7}]})
    m, core, *_ = mem(nach, adapter=StubAdapter(replies={"m-fast": lambda ms, t, s: extract if s else "ok"}),
                      memory={"capture": True})
    run(core.run(Request(text="my sister Priya says my knee physio is on Thursday")))
    by_kind = {i.kind: i for i in m.list()}
    assert by_kind["episodic"].privacy == "sensitive"                  # model said personal; floor raised it
    assert by_kind["entity"].content == "Priya is the user's sister." and by_kind["entity"].key == "person:priya"
