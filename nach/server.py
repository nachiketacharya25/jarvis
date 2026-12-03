"""HTTP + WebSocket server: the HUD, chat, voice and observability are clients of Core through here.
It also hosts the daemon (scheduler, events, proactivity) in-process.

Security model (it listens on the LAN, by the user's choice):
- every API call and the socket need the per-install token: an HttpOnly SameSite=Strict cookie set by /pair, or an
  `X-NACH-Token` header (CLI, scripts, webhooks);
- WebSocket Origin must be this server's own origin (no cross-site WebSocket hijacking); no CORS at all;
- repeated failed auth from one address is rate-limited;
- everything sent out passes through obs.redact.
"""
from __future__ import annotations

import asyncio
import hmac
import json
import logging
import os
import re
import secrets
import socket
import statistics
import time
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlparse

from fastapi import FastAPI, File, HTTPException, Request as HTTPRequest, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles

from .core import build
from .obs import redact
from .types import Attachment, Request
from .webio import Clients, WebConfirmer, WebPlayer

log = logging.getLogger("nach.server")
HUD = Path(__file__).resolve().parent.parent / "hud"
COOKIE = "nach"
MAX_UPLOAD = 25 * 1024 * 1024
QUIET_EVENTS = ("model.thinking",)      # high-frequency; summarised client-side


def load_token(home: Path) -> str:
    path = home / "token"
    if not path.exists():
        path.write_text(secrets.token_urlsafe(24))
    os.chmod(path, 0o600)
    return path.read_text().strip()


def lan_ip() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"


class Auth:
    def __init__(self, token: str):
        self.token = token
        self.failures: dict[str, list[float]] = {}

    def ok(self, value: str | None) -> bool:
        return bool(value) and hmac.compare_digest(value, self.token)

    def check(self, client: str, *values: str | None) -> None:
        recent = [t for t in self.failures.get(client, []) if t > time.time() - 60]
        if len(recent) >= 10:
            raise HTTPException(429, "too many failed attempts; wait a minute")
        if not any(self.ok(v) for v in values):
            self.failures[client] = recent + [time.time()]
            raise HTTPException(401, "not paired: open the pairing link from `nach pair`")


def create_app(core=None, parts: dict | None = None, host_daemon: bool = True) -> FastAPI:
    if core is None:
        core, parts = build()
    cfg, home = parts["cfg"], parts["home"]
    scfg = {"port": 7777, "permission_timeout_s": 120, **cfg.get("server", {})}
    auth = Auth(load_token(home))
    clients = Clients()
    confirmer = WebConfirmer(clients, scfg["permission_timeout_s"])
    parts["permissions"].confirmer = confirmer
    active: dict[str, dict] = {}                    # request id -> {text, started, channel}
    chats: set[asyncio.Task] = set()                # running chat requests (outlive their socket)
    state = {"daemon": None, "voice": {}}

    @asynccontextmanager
    async def lifespan(app):
        await core.models.refresh()
        if host_daemon:
            from .daemon import Daemon
            d = Daemon(core, parts)
            await d.start()
            state["daemon"] = d
        yield
        for t in list(chats):
            t.cancel()
        await asyncio.gather(*chats, return_exceptions=True)
        if state["daemon"]:
            await state["daemon"].shutdown()
        await core.aclose()

    app = FastAPI(title="NACH", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.core, app.state.parts, app.state.auth, app.state.clients, app.state.confirmer = core, parts, auth, clients, confirmer

    def require(req: HTTPRequest) -> None:
        auth.check(req.client.host if req.client else "?", req.cookies.get(COOKIE), req.headers.get("x-nach-token"))

    # ---------------------------------------------------------------- pairing + HUD
    @app.get("/pair")
    async def pair(req: HTTPRequest, t: str = ""):
        auth.check(req.client.host if req.client else "?", t)
        resp = RedirectResponse("/", status_code=303)
        resp.set_cookie(COOKIE, t, httponly=True, samesite="strict", max_age=365 * 86400)
        return resp

    @app.get("/")
    async def index(req: HTTPRequest):
        if not (auth.ok(req.cookies.get(COOKIE))):
            return HTMLResponse(UNPAIRED, status_code=401)
        if not (HUD / "index.html").exists():
            return HTMLResponse("NACH's HUD isn't built. Run: pnpm --dir web install && pnpm --dir web build", status_code=503)
        return FileResponse(HUD / "index.html", headers={"Cache-Control": "no-store"})

    app.mount("/hud", StaticFiles(directory=HUD, check_dir=False), name="hud")

    @app.get("/api/pair-qr")
    async def pair_qr(req: HTTPRequest):
        require(req)
        import segno
        url = f"http://{lan_ip()}:{scfg['port']}/pair?t={auth.token}"
        svg = segno.make(url, error="m").svg_inline(scale=5, dark="#eaf2f6", light=None, border=2)
        return {"url": url.replace(auth.token, auth.token[:4] + "…"), "svg": svg}

    # ---------------------------------------------------------------- state + observability
    @app.get("/api/state")
    async def api_state(req: HTTPRequest):
        require(req)
        from .daemon import alive
        from .models import free_ram_gb
        from .tools.builtin.macos import accessibility_granted, screen_recording_granted
        m = core.models
        await m.ensure_fresh(15)
        return redact({
            "models": {k: {"id": s.id, "installed": m.is_installed(k), "available": m.is_available(k),
                           "resident": s.id in m.loaded.get(s.runtime, {}), "caps": sorted(c.value for c in s.caps)}
                       for k, s in m.specs.items()},
            "runtime_errors": m.runtime_errors, "free_ram_gb": round(free_ram_gb() or 0, 1),
            "total_ram_gb": round(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 1e9),
            "daemon": alive(home) or ({"hosted": True} if state["daemon"] else None),
            "active": list(active.values()), "permissions": confirmer.open_prompts(),
            "jobs": [_job(j) for j in parts["scheduler"].list()][:20],
            "notifications": parts["notifier"].recent(15),
            "personality": core.personality.traits, "voice": state["voice"],
            "mac": {"screen_recording": screen_recording_granted(), "accessibility": accessibility_granted()},
            "clients": len(clients.sockets), "time": time.time()})

    @app.get("/api/requests")
    async def api_requests(req: HTTPRequest, limit: int = 50):
        require(req)
        return {"requests": requests_summary(parts["db"], limit)}

    @app.get("/api/trace/{rid}")
    async def api_trace(req: HTTPRequest, rid: str):
        require(req)
        events = parts["trace"].for_request(rid)
        if not events:
            raise HTTPException(404, "no such request")
        return {"request_id": rid, "events": events, "why": explain(events)}

    @app.get("/api/metrics")
    async def api_metrics(req: HTTPRequest):
        require(req)
        return metrics(parts["db"], core)

    @app.get("/api/audit")
    async def api_audit(req: HTTPRequest, limit: int = 100):
        require(req)
        return {"audit": parts["permissions"].audit_log(limit)}

    @app.get("/api/plans")
    async def api_plans(req: HTTPRequest):
        require(req)
        return {"plans": parts["planner"].recent(20)}

    @app.get("/api/jobs")
    async def api_jobs(req: HTTPRequest):
        require(req)
        s = parts["scheduler"]
        return {"jobs": [_job(j) for j in s.list(include_done=True)], "runs": s.runs(None, 50)}

    @app.post("/api/jobs/{jid}/{action}")
    async def api_job_action(req: HTTPRequest, jid: str, action: str):
        require(req)
        status = {"cancel": "cancelled", "pause": "paused", "resume": "active"}.get(action)
        if not status or not parts["scheduler"].set_status(jid, status):
            raise HTTPException(404, "no such job/action")
        return {"ok": True}

    @app.get("/api/notifications")
    async def api_notifications(req: HTTPRequest):
        require(req)
        return {"notifications": parts["notifier"].recent(60)}

    @app.post("/api/notifications/{nid}/accept")
    async def api_accept(req: HTTPRequest, nid: str):
        """Marks an offer accepted and returns its request; the client sends it as a normal chat turn, so any
        permission it needs is asked in the open."""
        require(req)
        item = parts["notifier"].get(nid)
        if not item or not item.get("action"):
            raise HTTPException(404, "no offer with that id")
        parts["db"].execute("UPDATE notifications SET status='accepted' WHERE id=?", (nid,))
        return {"request": item["action"]["request"]}

    @app.get("/api/memory")
    async def api_memory(req: HTTPRequest, q: str = "", kind: str | None = None):
        require(req)
        mem = core.memory
        items = await mem.recall(q, k=20, max_privacy="sensitive") if q else mem.list(kind, limit=100)
        return {"memories": [{"id": i.id, "kind": i.kind, "key": i.key, "content": i.content, "privacy": i.privacy,
                              "confidence": i.confidence, "source": i.source, "updated": i.updated,
                              "score": i.score} for i in items]}

    @app.delete("/api/memory/{mid}")
    async def api_forget(req: HTTPRequest, mid: str):
        require(req)
        return {"ok": await core.memory.forget(mid)}

    @app.get("/api/tools")
    async def api_tools(req: HTTPRequest):
        require(req)
        tools = parts["tools"]
        return {"tools": [{"name": t.name, "description": t.description, "risk": t.risk, "dynamic": bool(t.risk_for),
                           "verified": bool(t.verify), "category": t.category, "source": t.source}
                          for t in tools.tools.values()],
                "agents": {n: {"available": n in parts["agents"].available(), "tools": [t.name for t in parts["agents"].scope(n)]}
                           for n in parts["agents"].specs}, "invalid": tools.invalid}

    @app.post("/api/personality")
    async def api_personality(req: HTTPRequest):
        require(req)
        from .config import save_personality
        from .personality import TRAITS
        body = await req.json()
        traits = {**core.personality.traits, **{k: max(0.0, min(100.0, float(v))) for k, v in body.items() if k in TRAITS}}
        save_personality(traits)
        core.personality.traits = traits
        return {"personality": traits}

    # ---------------------------------------------------------------- uploads + webhook
    @app.post("/api/upload")
    async def api_upload(req: HTTPRequest, file: UploadFile = File(...)):
        require(req)
        data = await file.read(MAX_UPLOAD + 1)
        if len(data) > MAX_UPLOAD:
            raise HTTPException(413, "file too large (25 MB max)")
        name = re.sub(r"[^\w.\- ]", "_", Path(file.filename or "upload").name)[:120] or "upload"
        up = core.workspace / "uploads"
        up.mkdir(parents=True, exist_ok=True)
        path = up / f"{int(time.time())}-{name}"
        path.write_bytes(data)
        ext = path.suffix.lower()
        if ext in (".png", ".jpg", ".jpeg", ".gif", ".webp", ".heic"):
            kind, value = "image", str(path)
        elif ext in (".txt", ".md", ".csv", ".json", ".py", ".js", ".ts", ".log", ".yaml", ".toml") and len(data) < 200_000:
            kind, value = "text", data.decode(errors="replace")
        else:
            kind, value = "file", str(path)
        return {"kind": kind, "data": value, "name": name, "path": str(path), "size": len(data)}

    @app.post("/api/webhook/{etype}")
    async def webhook(req: HTTPRequest, etype: str):
        require(req)
        try:
            payload = await req.json() if (await req.body()) else {}
        except json.JSONDecodeError:
            raise HTTPException(400, "body must be JSON")
        d = state["daemon"]
        if d is None:
            raise HTTPException(503, "daemon not running in this server")
        try:
            e = await d.hub.ingest(etype, payload, source="webhook")
        except ValueError as ex:
            raise HTTPException(400, str(ex))
        return {"ok": True, "event": e.type, "id": e.id}

    # ---------------------------------------------------------------- socket
    @app.websocket("/ws")
    async def ws_endpoint(ws: WebSocket):
        origin = ws.headers.get("origin")
        host = ws.headers.get("host", "")
        if origin and urlparse(origin).netloc != host:
            await ws.close(code=4403)
            return
        if not (auth.ok(ws.cookies.get(COOKIE)) or auth.ok(ws.headers.get("x-nach-token"))):
            await ws.close(code=4401)
            return
        await ws.accept()
        clients.sockets.add(ws)
        voice: dict = {}
        tasks: set[asyncio.Task] = set()

        async def forward():
            async with core.bus.subscribe("") as q:
                while True:
                    e = await q.get()
                    if e.type in QUIET_EVENTS:
                        continue
                    await ws.send_text(json.dumps({"type": "event", "event": {
                        "type": e.type, "payload": redact(e.payload), "request_id": e.request_id, "source": e.source,
                        "ts": e.ts}}, default=str))

        async def chat(msg: dict):
            atts = [Attachment(kind=a.get("kind", "text"), data=a.get("data", ""), name=a.get("name", ""))
                    for a in msg.get("attachments", [])]
            r = Request(text=str(msg.get("text", ""))[:20000], channel="chat", session_id=str(msg.get("session") or "hud"),
                        attachments=atts)
            active[r.id] = {"id": r.id, "text": r.text[:200], "started": time.time()}
            # Sends go through _send (errors swallowed): if the tab closes or the phone sleeps, the request
            # still runs to the end and its answer is in /api/requests when the HUD reconnects.
            try:
                await _send(ws, {"type": "chat.start", "rid": r.id, "client_id": msg.get("client_id")})
                async for ch in core.stream(r):
                    if ch.delta:
                        await _send(ws, {"type": "chunk", "rid": r.id, "delta": ch.delta})
                    elif ch.final:
                        f = ch.final
                        await _send(ws, {"type": "final", "rid": r.id, "ok": f.ok, "text": f.text, "error": f.error,
                                         "model": f.model, "latency_ms": round(f.latency_ms),
                                         "intent": f.intent.kind.value if f.intent else None})
            except Exception as e:      # never let one request kill the socket
                log.exception("chat failed")
                await _send(ws, {"type": "final", "rid": r.id, "ok": False, "text": "",
                                 "error": f"{type(e).__name__}: {e}"})
            finally:
                active.pop(r.id, None)

        def spawn(coro):
            t = asyncio.create_task(coro)
            tasks.add(t)
            t.add_done_callback(tasks.discard)

        spawn(forward())
        await ws.send_text(json.dumps({"type": "hello", "pending": confirmer.open_prompts()}))
        try:
            while True:
                m = await ws.receive()
                if m.get("type") == "websocket.disconnect":
                    break
                if m.get("bytes") is not None:
                    if voice.get("session"):
                        await voice["session"].feed(m["bytes"])
                    continue
                try:
                    msg = json.loads(m.get("text") or "{}")
                except json.JSONDecodeError:
                    continue
                kind = msg.get("type")
                if kind == "chat" and msg.get("text", "").strip():
                    chats.add(t := asyncio.create_task(chat(msg)))     # not in `tasks`: outlives the socket
                    t.add_done_callback(chats.discard)
                elif kind == "permission":
                    confirmer.answer(str(msg.get("id")), str(msg.get("answer")))
                elif kind == "voice.start" and not voice.get("session"):
                    voice.update(await start_voice(ws, msg.get("mode", "conversation")))
                elif kind == "voice.stop" and voice.get("session"):
                    await stop_voice(voice)
        except WebSocketDisconnect:
            pass
        finally:
            clients.sockets.discard(ws)
            if voice.get("session"):
                await stop_voice(voice)
            for t in list(tasks):
                t.cancel()

    async def start_voice(ws: WebSocket, mode: str) -> dict:
        from .voice import Piper, VoiceSession, WhisperCLI, WhisperServer
        vc = {**cfg.get("voice", {}), "mode": "wake" if mode == "wake" else "conversation"}
        if "stt" not in state:
            state["stt"] = WhisperServer(vc) if vc.get("stt", "whisper-server") == "whisper-server" else WhisperCLI(vc)

        def on_event(kind, data):
            asyncio.get_running_loop().create_task(_send(ws, {"type": f"voice.{kind}", **data}))
        session = VoiceSession(core, state["stt"], Piper(vc), WebPlayer(ws), vc, session_id="hud-voice", on_event=on_event)
        await session.warm()
        task = asyncio.create_task(session.run())
        state["voice"] = {"active": True, "mode": vc["mode"]}
        parts["notifier"].speak = lambda text: session.speak_turn(text, heard="(notification)")
        await _send(ws, {"type": "voice.ready", "mode": vc["mode"]})
        return {"session": session, "task": task}

    async def stop_voice(voice: dict) -> None:
        voice["task"].cancel()
        await voice["session"].close(close_stt=False)
        parts["notifier"].speak = None
        state["voice"] = {"active": False}
        voice.clear()

    return app


async def _send(ws, msg: dict) -> None:
    try:
        await ws.send_text(json.dumps(msg, default=str))
    except Exception:
        pass


def _job(j: dict) -> dict:
    return {k: j.get(k) for k in ("id", "name", "schedule", "status", "next_run", "last_run", "last_status",
                                  "approved_tools", "fail_count")}


# ------------------------------------------------------------------ observability read-models
def requests_summary(db, limit: int = 50) -> list[dict]:
    rows = db.execute("SELECT request_id, ts, payload FROM trace WHERE type='request.received' ORDER BY ts DESC LIMIT ?",
                      (limit,)).fetchall()
    out = []
    for r in rows:
        rid, p = r["request_id"], json.loads(r["payload"])
        end = db.execute("SELECT type, payload FROM trace WHERE request_id=? AND type IN ('request.done','request.failed') "
                         "ORDER BY ts DESC LIMIT 1", (rid,)).fetchone()
        intent = db.execute("SELECT payload FROM trace WHERE request_id=? AND type='intent' LIMIT 1", (rid,)).fetchone()
        ep = json.loads(end["payload"]) if end else {}
        out.append({"id": rid, "ts": r["ts"], "text": p.get("text", "")[:2000], "channel": p.get("channel"),
                    "session": p.get("session"), "answer": ep.get("answer", ""),
                    "status": "failed" if end and end["type"] == "request.failed" else "done" if end else "running",
                    "model": ep.get("model"), "path": ep.get("path"), "latency_ms": ep.get("latency_ms"),
                    "tools_ok": ep.get("tools_ok", 0), "tools_failed": ep.get("tools_failed", 0),
                    "intent": json.loads(intent["payload"]).get("kind") if intent else None,
                    "error": ep.get("error")})
    return out


_BY = {"user": "by you", "session": "by your session grant", "plan": "by the approved plan",
       "policy": "by policy", "denied": "declined by you"}


def _clip(text: str, n: int) -> str:
    """Cut at a word boundary with an ellipsis, so a 'why' line never ends mid-word."""
    return text if len(text) <= n else text[:n].rsplit(" ", 1)[0].rstrip(" ,.:;") + "…"


def explain(events: list[dict]) -> list[str]:
    """Plain-language 'why' lines from a request's trace."""
    why = []
    for e in events:
        t, p = e["type"], e["payload"]
        if t == "intent":
            why.append(f"Understood it as {p['kind']} (complexity {p['complexity']}, tone {p['mode']}) — {p['reason']}")
        elif t == "plan.decision":
            why.append(f"Chose the {p.get('path', 'direct')} path: {p['reason']}")
        elif t == "memory.recall" and p.get("hits"):
            why.append(f"Recalled {len(p['hits'])} memories, best: “{p['hits'][0]['content'][:80]}”")
        elif t == "route":
            why.append(f"Model choice: {p['reason']}")
        elif t == "agent.started":
            why.append(f"{p['agent']} agent on {p['model']} with {len(p['tools'])} tools offered")
        elif t == "permission.decision":
            who = _BY.get(p["by"], p["by"])
            why.append(f"{'Allowed' if p['allow'] else 'Blocked'} {p['tool']} (level {p['level']}, {who}): {_clip(p['reason'], 160)}")
        elif t == "tool.result":
            why.append(f"{p['tool']} → {'ok' if p['ok'] else p['failure']}" + (f" ({p['evidence']})" if p.get("evidence") else ""))
        elif t == "model.failed":
            why.append(f"Model {p['model']} failed ({p['kind']}), fell back")
        elif t == "verify.warn":
            why.append("Verification flagged: " + "; ".join(p["problems"]))
        elif t.startswith("plan.step."):
            why.append(f"Plan step {p.get('step')} {t.rsplit('.', 1)[1]}" + (f": {p['reason'][:100]}" if p.get("reason") else ""))
        elif t == "request.failed":
            why.append(f"Failed: {p['error']}")
    return why


def _pct(xs: list[float], q: float) -> float | None:
    if not xs:
        return None
    xs = sorted(xs)
    return round(xs[min(len(xs) - 1, int(q * len(xs)))])


def metrics(db, core) -> dict:
    def payloads(t: str, n: int = 500):
        return [json.loads(r["payload"]) for r in db.execute("SELECT payload FROM trace WHERE type=? ORDER BY ts DESC LIMIT ?", (t, n))]
    done, failed = payloads("request.done"), db.execute("SELECT count(*) FROM trace WHERE type='request.failed'").fetchone()[0]
    lat = [p["latency_ms"] for p in done if p.get("latency_ms") is not None]
    per_model: dict[str, list[float]] = {}
    for p in payloads("model.result"):
        per_model.setdefault(p["model"], []).append(p["latency_ms"])
    per_tool: dict[str, dict] = {}
    for p in payloads("tool.result", 1000):
        d = per_tool.setdefault(p["tool"], {"calls": 0, "failed": 0, "ms": []})
        d["calls"] += 1
        d["failed"] += 0 if p["ok"] else 1
        d["ms"].append(p.get("ms") or 0)
    try:
        import resource
        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1e6      # bytes on macOS → MB
    except Exception:
        rss = None
    count = lambda t: db.execute("SELECT count(*) FROM trace WHERE type=?", (t,)).fetchone()[0]
    return {"requests": {"done": len(done), "failed": failed, "p50_ms": _pct(lat, .5), "p95_ms": _pct(lat, .95)},
            "models": {k: {"calls": len(v), "p50_ms": _pct(v, .5), "p95_ms": _pct(v, .95)} for k, v in per_model.items()},
            "tools": {k: {"calls": v["calls"], "failed": v["failed"], "p50_ms": _pct(v["ms"], .5)} for k, v in per_tool.items()},
            "model_failures": count("model.failed"), "tool_retries": count("tool.retry"),
            "permission_denials": db.execute("SELECT count(*) FROM audit WHERE decision='deny'").fetchone()[0],
            "process_rss_mb": round(rss, 1) if rss else None,
            "resident_models": core.models.loaded}


UNPAIRED = """<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<meta name=color-scheme content=dark><title>NACH: pair this device</title><style>
body{margin:0;min-height:100vh;display:grid;place-items:center;padding:24px;box-sizing:border-box;
background:radial-gradient(60% 55% at 50% 42%,#0b1c27,#070e14 70%);color:#eaf2f6;font:16px/1.55 ui-sans-serif,system-ui,sans-serif}
main{max-width:440px;text-align:center}.mark{width:84px;height:84px;margin:0 auto 22px;border-radius:50%;
border:1px solid rgb(95 205 242/.55);box-shadow:0 0 40px rgb(95 205 242/.25),inset 0 0 24px rgb(95 205 242/.2)}
h1{font-weight:400;font-size:26px;line-height:1.3;margin:0 0 10px}p{margin:0;color:#a3b3bf}code{color:#c4f0ff}</style>
<main><div class=mark></div><h1>This device isn't paired with NACH.</h1>
<p>On your Mac, run <code>nach pair</code> and scan the code, or open the link it prints.</p></main>"""
