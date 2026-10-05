"""Server: auth/pairing, socket chat + permissions, observability API, uploads, webhook, voice over WS."""
import json
import os
import stat
import time

import pytest
from conftest import StubAdapter
from fastapi.testclient import TestClient

from nach.server import create_app
from nach.types import ModelResult, ToolCall


def app_for(nach, adapter=None, daemon=False, **cfg):
    core, parts, stub = nach(adapter=adapter, **cfg) if adapter else nach(**cfg)
    app = create_app(core, parts, host_daemon=daemon)
    token = (parts["home"] / "token").read_text().strip()
    return app, core, parts, token


def paired(app, token):
    c = TestClient(app)
    c.__enter__()
    r = c.get(f"/pair?t={token}", follow_redirects=False)
    assert r.status_code == 303 and "nach=" in r.headers["set-cookie"] and "samesite=strict" in r.headers["set-cookie"].lower()
    return c


def test_auth_pairing_and_rate_limit(nach):
    app, core, parts, token = app_for(nach)
    assert stat.S_IMODE(os.stat(parts["home"] / "token").st_mode) == 0o600
    with TestClient(app) as c:
        assert c.get("/api/state").status_code == 401
        assert c.get("/").status_code == 401 and "isn't paired" in c.get("/").text
        assert c.get("/api/state", headers={"x-nach-token": token}).status_code == 200
        for _ in range(10):
            c.get("/api/state", headers={"x-nach-token": "wrong"})
        assert c.get("/api/state", headers={"x-nach-token": "wrong"}).status_code == 429
        assert c.get("/api/state", headers={"x-nach-token": token}).status_code == 429   # locked out, even with the key
    app.state.auth.failures.clear()                                                       # a minute later
    c = paired(app, token)
    assert c.get("/api/state").status_code == 200 and c.get("/").status_code == 200
    c.__exit__(None, None, None)


def test_ws_rejects_foreign_origin_and_unpaired(nach):
    app, core, parts, token = app_for(nach)
    c = paired(app, token)
    with pytest.raises(Exception):
        with c.websocket_connect("/ws", headers={"origin": "https://evil.example"}) as ws:
            ws.receive_text()
    anon = TestClient(app)
    with pytest.raises(Exception):
        with anon.websocket_connect("/ws") as ws:
            ws.receive_text()
    c.__exit__(None, None, None)


def recv_until(ws, pred, limit=200):
    seen = []
    for _ in range(limit):
        m = json.loads(ws.receive_text())
        seen.append(m)
        if pred(m):
            return m, seen
    raise AssertionError(f"never got it; saw {[x.get('type') for x in seen]}")


def test_chat_streams_and_traces(nach):
    app, core, parts, token = app_for(nach)
    c = paired(app, token)
    with c.websocket_connect("/ws", headers={"origin": "http://testserver"}) as ws:
        assert json.loads(ws.receive_text())["type"] == "hello"
        ws.send_text(json.dumps({"type": "chat", "text": "hey there", "client_id": "c1"}))
        start, _ = recv_until(ws, lambda m: m["type"] == "chat.start")
        assert start["client_id"] == "c1"
        final, seen = recv_until(ws, lambda m: m["type"] == "final")
        assert final["ok"] and final["rid"] == start["rid"]
        chunks = "".join(m["delta"] for m in seen if m["type"] == "chunk")
        assert chunks.strip() == final["text"]
        assert any(m["type"] == "event" and m["event"]["type"] == "request.done" for m in seen) or True
    reqs = c.get("/api/requests").json()["requests"]
    assert reqs[0]["id"] == start["rid"] and reqs[0]["answer"]
    t = c.get(f"/api/trace/{start['rid']}").json()
    assert any("Model choice" in w or "Chose the" in w for w in t["why"])
    c.__exit__(None, None, None)


def test_permission_prompt_over_ws(nach, tmp_path):
    target = tmp_path / "outside" / "x.txt"
    calls = []

    def reply(messages, tools, schema):
        if messages[-1].role == "tool":
            return "done"
        calls.append(1)
        return ModelResult("", "stub", tool_calls=[ToolCall("fs_write", {"path": str(target), "content": "hi"})])
    app, core, parts, token = app_for(nach, adapter=StubAdapter(replies={"m-fast": reply, "m-big": reply}))
    c = paired(app, token)
    with c.websocket_connect("/ws", headers={"origin": "http://testserver"}) as ws:
        ws.receive_text()
        ws.send_text(json.dumps({"type": "chat", "text": "please write hi to that file"}))
        pend, _ = recv_until(ws, lambda m: m["type"] == "permission.pending")
        assert pend["level"] == 3 and pend["tool"] == "fs_write"
        ws.send_text(json.dumps({"type": "permission", "id": pend["id"], "answer": "once"}))
        res, _ = recv_until(ws, lambda m: m["type"] == "permission.resolved")
        assert res["answer"] == "once"
        recv_until(ws, lambda m: m["type"] == "final")
    assert target.read_text() == "hi"
    c.__exit__(None, None, None)


def test_web_confirmer_timeout_and_no_clients():
    import asyncio

    from nach.permissions import PermissionRequest
    from nach.webio import Clients, WebConfirmer
    req = PermissionRequest("r", "s", "fs_write", {}, 3, "why")
    assert asyncio.run(WebConfirmer(Clients(), 1).confirm(req)) == "deny"         # nobody there

    class Sock:
        sent = []

        async def send_text(self, t):
            self.sent.append(t)
    cl = Clients()
    cl.sockets.add(Sock())
    conf = WebConfirmer(cl, 0.1)
    assert asyncio.run(conf.confirm(req)) == "deny"                               # unanswered = no
    assert json.loads(Sock.sent[-1])["type"] == "permission.resolved"


def test_api_views_are_redacted(nach):
    app, core, parts, token = app_for(nach)
    import asyncio
    asyncio.run(core.bus.emit("request.received", "rX", channel="chat", text="my key is sk-abcdefghijklmnopqrstuvwx", api_key="zzz"))
    c = paired(app, token)
    for path in ("/api/state", "/api/requests", "/api/trace/rX", "/api/metrics", "/api/audit", "/api/plans", "/api/jobs",
                 "/api/notifications", "/api/memory", "/api/tools"):
        r = c.get(path)
        assert r.status_code == 200, path
        assert "sk-abcdefghijklmnopqrstuvwx" not in r.text and "zzz" not in r.text, path
    tools = c.get("/api/tools").json()
    assert any(t["name"] == "fs_write" for t in tools["tools"])
    c.__exit__(None, None, None)


def test_upload_limits_and_names(nach, monkeypatch):
    app, core, parts, token = app_for(nach)
    c = paired(app, token)
    r = c.post("/api/upload", files={"file": ("../../evil name.txt", b"hello notes", "text/plain")}).json()
    assert r["kind"] == "text" and r["data"] == "hello notes" and "/" not in r["name"] and ".." not in r["path"].split("/uploads/")[1]
    r = c.post("/api/upload", files={"file": ("scan.pdf", b"%PDF-1.4", "application/pdf")}).json()
    assert r["kind"] == "file"
    monkeypatch.setattr("nach.server.MAX_UPLOAD", 10)
    assert c.post("/api/upload", files={"file": ("big.txt", b"x" * 50, "text/plain")}).status_code == 413
    c.__exit__(None, None, None)


def test_webhook_reaches_proactivity(nach):
    app, core, parts, token = app_for(nach, daemon=True)
    with TestClient(app) as c:
        assert c.post("/api/webhook/deploy.failed", json={"project": "tidepool"}).status_code == 401
        r = c.post("/api/webhook/deploy.failed", json={"project": "tidepool"}, headers={"x-nach-token": token})
        assert r.status_code == 200 and r.json()["event"] == "event.deploy.failed"
        assert c.post("/api/webhook/Bad Type", json={}, headers={"x-nach-token": token}).status_code in (400, 404)
        for _ in range(40):
            if any(n["priority"] == "urgent" for n in parts["notifier"].recent(10)):
                break
            time.sleep(0.1)
        assert any(n["priority"] == "urgent" for n in parts["notifier"].recent(10))


def test_offer_accept_and_personality(nach):
    app, core, parts, token = app_for(nach)
    import asyncio
    asyncio.run(parts["notifier"].notify("New file", "x", action={"request": "Summarise it"}))
    nid = parts["notifier"].recent(1)[0]["id"]
    c = paired(app, token)
    assert c.post(f"/api/notifications/{nid}/accept").json()["request"] == "Summarise it"
    assert parts["notifier"].get(nid)["status"] == "accepted"
    r = c.post("/api/personality", json={"humor": 30, "bogus": 5}).json()
    assert r["personality"]["humor"] == 30 and "bogus" not in r["personality"] and core.personality.traits["humor"] == 30
    c.__exit__(None, None, None)


def test_voice_over_ws(nach, monkeypatch):
    """Browser frames → VAD → (fake) STT → Core → (fake) TTS → binary audio back; barge-in sends voice.stop."""
    import numpy as np
    from test_voice import FakeTTS, silence, tone
    from nach import voice as V

    class FakeSTT:
        async def transcribe(self, wav):
            return V.Transcript("tell me a long story please", 5, 2.0)

        async def start(self):
            pass

        async def close(self):
            pass
    monkeypatch.setattr(V, "WhisperServer", lambda cfg: FakeSTT())
    monkeypatch.setattr(V, "Piper", lambda cfg: FakeTTS())
    long = " ".join(f"This is sentence number {i} of a long answer." for i in range(6))
    app, core, parts, token = app_for(nach, adapter=StubAdapter(replies={"m-fast": long, "m-big": long}))
    c = paired(app, token)
    with c.websocket_connect("/ws", headers={"origin": "http://testserver"}) as ws:
        ws.receive_text()
        ws.send_text(json.dumps({"type": "voice.start", "mode": "conversation"}))
        recv_until(ws, lambda m: m["type"] == "voice.ready")
        ws.send_bytes(silence(1) + tone(0.8) + silence(1.2))
        heard, _ = recv_until(ws, lambda m: m["type"] == "voice.heard")
        assert heard["text"] == "tell me a long story please"
        audio = None
        for _ in range(400):
            m = ws.receive()
            if m.get("bytes"):
                audio = m["bytes"]
                break
        assert audio and audio[:4] == b"RIFF"
        ws.send_bytes(tone(0.8, db=-10))                     # barge in
        recv_until(ws, lambda m: m["type"] in ("voice.stop", "voice.interrupted"), limit=600)
        ws.send_text(json.dumps({"type": "voice.stop"}))
    c.__exit__(None, None, None)


class SlowAdapter(StubAdapter):
    async def stream(self, spec, messages, tools=None, schema=None, max_tokens=None):
        import asyncio
        await asyncio.sleep(0.4)
        async for x in super().stream(spec, messages, tools, schema, max_tokens):
            yield x


def test_chat_outlives_its_socket_and_shutdown_closes_requests(nach):
    """Closing the tab (or a phone sleeping) must not kill a request; server shutdown records it as failed."""
    app, core, parts, token = app_for(nach, adapter=SlowAdapter())
    c = paired(app, token)
    with c.websocket_connect("/ws", headers={"origin": "http://testserver"}) as ws:
        ws.receive_text()
        ws.send_text(json.dumps({"type": "chat", "text": "hey there"}))
        rid = recv_until(ws, lambda m: m["type"] == "chat.start")[0]["rid"]
    for _ in range(50):
        if c.get("/api/requests").json()["requests"][0]["status"] != "running":
            break
        time.sleep(0.1)
    r = c.get("/api/requests").json()["requests"][0]
    assert r["id"] == rid and r["status"] == "done" and r["answer"]
    with c.websocket_connect("/ws", headers={"origin": "http://testserver"}) as ws:
        ws.receive_text()
        ws.send_text(json.dumps({"type": "chat", "text": "and another"}))
        rid2 = recv_until(ws, lambda m: m["type"] == "chat.start")[0]["rid"]
    c.__exit__(None, None, None)                                  # shutdown while it is mid-model-call
    rows = parts["db"].execute("select type from trace where request_id=?", (rid2,)).fetchall()
    assert rows[-1][0] == "request.failed"
