"""`nach` command line. A thin client of Core — no intelligence here."""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
import time
from datetime import datetime

from .core import build
from .intent import heuristic
from .models import ModelError, free_ram_gb
from .permissions import LEVELS, CLIConfirmer, DenyConfirmer
from .types import Attachment, Context, Event, Message, Request

DIM, BOLD, RED, GREEN, YELLOW, RESET = "\033[2m", "\033[1m", "\033[31m", "\033[32m", "\033[33m", "\033[0m"


def _interactive(parts) -> None:
    """Ask on the terminal when there is one; otherwise anything needing confirmation is denied (secure default)."""
    parts["permissions"].confirmer = CLIConfirmer() if sys.stdin.isatty() else DenyConfirmer()


def render_event(e: Event) -> str | None:
    """One dim status line per progress event — visibility without noise."""
    p = e.payload
    if e.type == "tool.result":
        mark = f"{GREEN}✓{RESET}{DIM}" if p["ok"] else f"{RED}✗{RESET}{DIM}"
        args = json.dumps(p["args"], ensure_ascii=False)
        detail = p["evidence"] if p["ok"] else f"{p['failure']}: {p['error']}"
        return f"{DIM}  {mark} {p['tool']}({args[:90]}) [L{p['level']}] {p['ms']}ms — {detail[:140]}{RESET}"
    if e.type == "plan.created":
        steps = "\n".join(f"    {s['id']}. [{s['agent']}] {s['description']}" for s in p["steps"])
        return f"{DIM}  plan: {p['goal']}\n{steps}{RESET}"
    if e.type == "plan.step.started":
        return f"{DIM}  → step {p['step']} ({p['agent']}): {p['description'][:100]}{RESET}"
    if e.type == "plan.step.done":
        return f"{DIM}  {GREEN}✓{RESET}{DIM} step {p['step']} done — {p['reason'][:120]}{RESET}"
    if e.type == "plan.step.failed":
        return f"{DIM}  {RED}✗{RESET}{DIM} step {p['step']} failed — {p['reason'][:160]}{RESET}"
    if e.type == "plan.replanned":
        return f"{DIM}  ↻ replanned ({p['replans']}): " + "; ".join(s["description"][:60] for s in p["steps"]) + RESET
    if e.type in ("plan.done", "plan.rejected", "plan.failed"):
        return f"{DIM}  plan {e.type.split('.')[1]} {p.get('status', '')} {p.get('error', '')}{RESET}"
    return None


def _attachments(paths: list[str] | None) -> list[Attachment]:
    out = []
    for p in paths or []:
        kind = "image" if p.lower().rsplit(".", 1)[-1] in {"png", "jpg", "jpeg", "gif", "webp", "heic"} else "text"
        out.append(Attachment(kind=kind, data=p if kind == "image" else open(p).read(), name=p))
    return out


async def _say(core, text: str, session: str, verbose: bool, attach=None) -> None:
    req = Request(text=text, channel="cli", session_id=session, attachments=_attachments(attach))
    async for ch in core.stream(req):
        if ch.delta:
            print(ch.delta, end="", flush=True)
        elif ch.event:
            line = render_event(ch.event)
            if line:
                print(line, flush=True)
        elif ch.final:
            r = ch.final
            if not r.ok:
                print(f"{RED}{r.text}{RESET}", end="")
            print()
            if verbose:
                i = r.intent
                print(f"{DIM}[{r.model or '-'} · {r.latency_ms:.0f}ms · {i.kind.value if i else '?'} c={i.complexity if i else '?'} "
                      f"mode={i.mode if i else '?'} · {r.route.reason if r.route else ''} · id={r.request_id}]{RESET}")


async def cmd_chat(a) -> None:
    core, parts = build()
    _interactive(parts)
    await parts["models"].refresh()
    print(f"{BOLD}NACH{RESET} {DIM}— local. /quit to leave, /v toggles details.{RESET}")
    verbose = a.verbose
    while True:
        try:
            text = await asyncio.to_thread(input, f"{BOLD}›{RESET} ")
        except (EOFError, KeyboardInterrupt):
            print()
            break
        text = text.strip()
        if not text:
            continue
        if text in ("/quit", "/exit", "/q"):
            break
        if text == "/v":
            verbose = not verbose
            continue
        await _say(core, text, a.session, verbose)
    await core.aclose()


async def cmd_ask(a) -> None:
    core, parts = build()
    _interactive(parts)
    await parts["models"].refresh()
    await _say(core, " ".join(a.text), a.session, a.verbose, a.attach)
    await core.aclose()


async def cmd_doctor(a) -> int:
    core, p = build()
    models = p["models"]
    await models.refresh()
    ok = True
    print(f"{BOLD}NACH doctor{RESET}  home={p['home']}")
    ram = free_ram_gb()
    print(f"  reclaimable RAM: {ram:.1f} GB" if ram is not None else "  reclaimable RAM: unknown")
    for name in models.adapters:
        err = models.runtime_errors.get(name)
        print(f"  runtime {name}: " + (f"{RED}DOWN{RESET} {err}" if err else f"{GREEN}up{RESET} ({len(models.installed[name])} models)"))
        ok &= not err
    for k, s in models.specs.items():
        inst = models.is_installed(k)
        line = f"  model {k:<10} {s.id:<24} {'installed' if inst else RED + 'MISSING' + RESET}"
        if inst and a.probe:
            t = time.perf_counter()
            try:
                if "embedding" in s.caps:
                    v = await models.embed(["ping"], k)
                    line += f"  embed dim={len(v[0])}"
                else:
                    r = await models.complete(k, [Message("user", "Reply with the single word: ready")])
                    line += f"  {r.content.strip()[:20]!r}"
                line += f"  {GREEN}{(time.perf_counter() - t) * 1000:.0f}ms{RESET}"
            except ModelError as e:
                line += f"  {RED}{e}{RESET}"
                ok = False
        ok &= inst
        print(line)
    n = p["db"].execute("PRAGMA integrity_check").fetchone()[0]
    print(f"  database: {n}")
    from .tools.builtin.macos import accessibility_granted, screen_recording_granted
    host = "the app running NACH (Terminal / VS Code)"
    for label, granted, where in (
            ("Screen Recording", screen_recording_granted(), "Privacy & Security → Screen & System Audio Recording"),
            ("Accessibility", accessibility_granted(), "Privacy & Security → Accessibility")):
        state = f"{GREEN}granted{RESET}" if granted else f"{YELLOW}not granted{RESET} → System Settings → {where} → enable {host}"
        print(f"  macOS {label}: {state}")
    import glob
    chromium = glob.glob(str(Path.home() / "Library/Caches/ms-playwright/chromium-*"))
    print(f"  browser: {'Chromium installed' if chromium else RED + 'missing → uv run playwright install chromium' + RESET}")
    import shutil
    vc = p["cfg"].get("voice", {})
    checks = {"whisper-server": shutil.which("whisper-server"), "whisper model": Path(vc.get("whisper_model", "")).expanduser().exists(),
              "piper": Path(vc.get("piper", "")).expanduser().exists(),
              "piper voice": Path(vc.get("piper_voice", "")).expanduser().exists(), "ffmpeg": shutil.which("ffmpeg")}
    missing = [k for k, v in checks.items() if not v]
    print(f"  voice engines: " + (f"{GREEN}ok{RESET} ({Path(vc.get('piper_voice', '')).stem})" if not missing else f"{RED}missing {missing}{RESET}"))
    try:
        from .voice import list_devices, pick_device
        print(f"  microphone: {pick_device(vc.get('device'))} {DIM}(permission is requested on first use){RESET}")
        cams = [c for c in list_devices('video') if 'screen' not in c.lower()]
        print(f"  cameras: {', '.join(cams) or 'none'}")
    except Exception as e:
        print(f"  audio devices: {RED}{e}{RESET}")
    return 0 if ok else 1


async def cmd_route(a) -> None:
    core, p = build()
    await p["models"].refresh()
    req = Request(text=" ".join(a.text), attachments=_attachments(a.attach))
    ctx = Context(request=req, history=[])
    intent = await core.intent.classify(ctx) if a.model else heuristic(ctx)
    print(json.dumps({"intent": {**intent.__dict__, "kind": intent.kind.value}}, indent=2))
    try:
        r = core.router.route(intent)
        print(json.dumps({"candidates": r.candidates, "scores": r.scores, "reason": r.reason}, indent=2))
    except ModelError as e:
        print(f"{RED}{e}{RESET}")


async def cmd_memory(a) -> int:
    _, p = build()
    m = p["memory"]
    await p["models"].refresh()
    if a.action == "list":
        for i in m.list(a.kind, include_archived=a.all, limit=a.limit):
            flag = " [archived]" if i.archived else ""
            print(f"{i.id}  {i.kind:<10} {i.privacy:<9} c={i.confidence:.2f} {(i.key or '-'):<22} {i.content[:90]}{flag}")
    elif a.action == "search":
        for i in await m.recall(" ".join(a.text), k=a.limit, max_privacy="sensitive"):
            print(f"{i.score:.3f}  {i.id}  {i.kind:<10} {i.content[:100]}  {DIM}{i.source}{RESET}")
    elif a.action == "add":
        mid, action = await m.remember(" ".join(a.text), a.kind or "semantic", key=a.key, confidence=1.0,
                                       privacy=a.privacy, source="user:cli")
        print(f"{action} {mid or ''}")
    elif a.action == "show":
        i = m.get(a.text[0])
        print(json.dumps(i.__dict__, indent=2, default=str) if i else "not found")
    elif a.action == "forget":
        print("forgotten" if await m.forget(a.text[0]) else "not found")
    elif a.action == "maintain":
        print(m.maintain())
    await p["vault"].flush()
    return 0


async def cmd_say(a) -> int:
    from .voice import AfPlayer, Piper
    _, p = build()
    t0 = time.perf_counter()
    wav = await Piper(p["cfg"].get("voice", {})).synth(" ".join(a.text))
    synth_ms = (time.perf_counter() - t0) * 1000
    if a.out:
        Path(a.out).write_bytes(wav)
        print(f"wrote {a.out} ({len(wav)} bytes, synth {synth_ms:.0f}ms)")
    else:
        print(f"{DIM}synth {synth_ms:.0f}ms{RESET}")
        await AfPlayer().play(wav)
    return 0


async def cmd_listen(a) -> int:
    from .voice import WhisperCLI, WhisperServer, clean_transcript, pcm_to_wav, wav_to_pcm16k
    _, p = build()
    vc = p["cfg"].get("voice", {})
    stt = WhisperServer(vc) if vc.get("stt", "whisper-server") == "whisper-server" else WhisperCLI(vc)
    try:
        wav = pcm_to_wav(wav_to_pcm16k(Path(a.file).read_bytes()))
        tr = await stt.transcribe(wav)
        print(clean_transcript(tr) or f"{DIM}(nothing intelligible){RESET}")
        print(f"{DIM}[{tr.audio_s:.1f}s audio · {tr.ms:.0f}ms]{RESET}")
    finally:
        await stt.close()
    return 0


def _voice_printer(kind: str, data: dict) -> None:
    if kind == "heard" and data.get("text"):
        print(f"{BOLD}you ›{RESET} {data['text']} {DIM}({data['stt_ms']}ms){RESET}", flush=True)
    elif kind == "speaking":
        print(f"{DIM}  (first audio after {data['first_audio_ms']}ms){RESET}", flush=True)
    elif kind == "interrupted":
        print(f"{YELLOW}  ⏹ interrupted{RESET}", flush=True)
    elif kind == "ignored":
        print(f"{DIM}  (ignored: {data['reason']}){RESET}", flush=True)
    elif kind == "error":
        print(f"{RED}  voice error ({data['stage']}): {data['error']}{RESET}", flush=True)


async def cmd_voice(a) -> int:
    from .voice import FilePlayer, build_voice, mic_frames, pick_device, wav_to_pcm16k
    core, parts = build({"voice": {"mode": "wake"}} if a.wake else None)
    _interactive(parts)
    await parts["models"].refresh()
    if a.file:
        player = FilePlayer()
        session = build_voice(core, parts["cfg"], player=player, on_event=_voice_printer)
        await session.warm()
        try:
            pcm = wav_to_pcm16k(Path(a.file).read_bytes())
            await session.feed(pcm + b"\0" * 32000 * 2)            # + 2s of silence to close the utterance
            while not session.utterances.empty():
                turn = await session.handle(session.utterances.get_nowait())
                if turn:
                    print(f"{BOLD}NACH ›{RESET} {turn.reply.strip()}")
            if a.out and player.clips:
                Path(a.out).write_bytes(player.wav())
                print(f"{DIM}spoken reply → {a.out}{RESET}")
        finally:
            await session.close()
            await core.aclose()
        return 0
    device = pick_device(a.device or parts["cfg"].get("voice", {}).get("device"))
    session = build_voice(core, parts["cfg"], on_event=_voice_printer)
    await session.warm()
    mode = session.cfg["mode"]
    print(f"{BOLD}NACH voice{RESET} {DIM}— {mode} mode, mic: {device}. "
          + ("Start with \"NACH…\". " if mode == "wake" else "") + f"Say \"goodbye\" or press Ctrl-C to stop.{RESET}")

    async def pump():
        async for chunk in mic_frames(device):
            await session.feed(chunk)
    mic = asyncio.create_task(pump())
    turns = asyncio.create_task(session.run())
    try:
        done, _ = await asyncio.wait({mic, turns, asyncio.create_task(session.ended.wait())},
                                     return_when=asyncio.FIRST_COMPLETED)
        for t in done:
            if t.exception():
                print(f"{RED}{t.exception()}{RESET}")
        await asyncio.sleep(1.5)                                      # let "Talk later." finish
    finally:
        mic.cancel()
        turns.cancel()
        await session.close()
        await core.aclose()
    return 0


async def cmd_look(a) -> int:
    from .tools.builtin import perception as P
    core, parts = build()
    await parts["models"].refresh()
    ctx = core._tool_ctx(Request(text="look", channel="cli"))
    try:
        if a.path:
            r = await P.image_describe.tool.run({"path": a.path, "question": a.question or ""}, ctx)
        else:
            r = await P.screen_describe.tool.run({"question": a.question or ""}, ctx)
        print(json.dumps(r, indent=2, ensure_ascii=False))
    except Exception as e:
        print(f"{RED}{e}{RESET}")
        return 1
    finally:
        await core.aclose()
    return 0


async def cmd_daemon(a) -> int:
    from . import daemon as D
    if a.action == "run":
        core, parts = build()
        await D.Daemon(core, parts).run()
        return 0
    _, parts = build()
    home = parts["home"]
    if a.action == "install":
        path = D.install(home)
        await asyncio.sleep(2)
        print(f"installed {path}\n{D.status()}")
    elif a.action == "uninstall":
        print("removed" if D.uninstall() else "was not installed")
    else:
        st, hb = D.status(), D.alive(home)
        print(json.dumps({**st, "heartbeat": hb}, indent=2))
    return 0


def _ago(ts) -> str:
    if not ts:
        return "-"
    return datetime.fromtimestamp(ts).strftime("%a %d %b %H:%M")


async def cmd_jobs(a) -> int:
    core, parts = build()
    s = parts["scheduler"]
    if a.action == "list":
        for j in s.list(include_done=a.all):
            print(f"{j['id']}  {j['status']:<9} {j['schedule']:<28} next {_ago(j['next_run']):<16} "
                  f"last {j['last_status'] or '-':<8} {j['name'][:50]}  {DIM}{','.join(j['approved_tools'])}{RESET}")
    elif a.action == "runs":
        for r in s.runs(a.id, 30):
            print(f"{_ago(r['started'])}  {r['job_id']}  {r['status']:<11} try {r['attempt']}  "
                  f"{(r['error'] or r['output'] or '')[:100]!r}")
    elif a.action in ("cancel", "pause", "resume"):
        ok = s.set_status(a.id, {"cancel": "cancelled", "pause": "paused", "resume": "active"}[a.action])
        print("ok" if ok else "no such job")
    elif a.action == "run":
        _interactive(parts)
        await parts["models"].refresh()
        r = await s.run_now(a.id)
        print(json.dumps(r, indent=2, default=str))
        await core.aclose()
    elif a.action == "show":
        print(json.dumps(s.get(a.id), indent=2, default=str))
    return 0


async def cmd_remind(a) -> int:
    from .daemon import alive
    _, parts = build()
    when = {"in_minutes": a.in_minutes} if a.in_minutes else {"at": a.at} if a.at else {"every": a.every}
    if not any(when.values()):
        print("say when: --in MINUTES, --at 2026-10-06T17:00, or --every 'daily 09:00'")
        return 1
    try:
        job = parts["scheduler"].create(" ".join(a.text)[:80], when, {"type": "notify", "title": " ".join(a.text)})
    except ValueError as e:
        print(f"{RED}{e}{RESET}")
        return 1
    print(f"⏰ {job['name']} — {job['schedule']} (job {job['id']})")
    if not alive(parts["home"]):
        print(f"{YELLOW}the daemon isn't running, so nothing will fire: `nach daemon install` (or `nach daemon run`){RESET}")
    return 0


async def cmd_event(a) -> int:
    from .daemon import alive
    from .events import EventHub, Proactivity, post_to_inbox
    core, parts = build()
    payload = json.loads(a.payload) if a.payload else {}
    if alive(parts["home"]):
        post_to_inbox(parts["db"], a.type, payload)
        print(f"queued for the daemon: {a.type}")
        return 0
    hub = EventHub(core.bus)                        # no daemon: judge it right here
    e = await hub.ingest(a.type, payload, source="cli")
    await parts["models"].refresh()
    pro = Proactivity(parts["cfg"], core.bus, parts["notifier"], core.memory, core, parts["permissions"], core.models)
    print(json.dumps(await pro.handle(e), indent=2))
    await core.aclose()
    return 0


async def cmd_notifications(a) -> int:
    core, parts = build()
    n = parts["notifier"]
    if a.action == "accept":
        item = n.get(a.id)
        if not item or not item.get("action"):
            print("no offer with that id")
            return 1
        _interactive(parts)
        await parts["models"].refresh()
        parts["db"].execute("UPDATE notifications SET status='accepted' WHERE id=?", (a.id,))
        await _say(core, item["action"]["request"], "notifications", False)
        await core.aclose()
        return 0
    color = {"delivered": GREEN, "suppressed": DIM, "held": YELLOW, "batched": YELLOW}
    for r in n.recent(a.limit):
        c = color.get(r["status"], "")
        offer = f" {BOLD}[offer: nach notifications accept {r['id']}]{RESET}" if r["action"] and r["status"] != "accepted" else ""
        print(f"{_ago(r['ts'])} {c}{r['status']:<10}{RESET} {r['priority']:<7} {r['title'][:60]} "
              f"{DIM}— {r['reason']}{RESET}{offer}")
    return 0


def cmd_personality(a) -> int:
    from .config import home, load, save_personality
    from .personality import MODES, TRAITS, Personality
    cfg = load()
    p = Personality(cfg)
    if a.action == "set":
        if a.trait not in TRAITS or a.value is None or not 0 <= a.value <= 100:
            print(f"usage: nach personality set <{'|'.join(TRAITS)}> <0-100>")
            return 1
        traits = {**p.traits, a.trait: a.value}
        print(f"saved {save_personality(traits)}")
    elif a.action == "reset":
        (home() / "personality.toml").unlink(missing_ok=True)
        print("back to defaults")
    elif a.action == "preview":
        mode = a.trait or "casual"
        print(Personality(load()).directives(mode if mode in MODES else "casual"))
    else:
        print("  ".join(f"{t}={v:.0f}" for t, v in Personality(load()).traits.items()))
        print(f"{DIM}modes: {', '.join(MODES)}  ·  nach personality set humor 60  ·  nach personality preview serious{RESET}")
    return 0


def cmd_serve(a) -> int:
    import uvicorn

    from .server import create_app, load_token
    core, parts = build()
    scfg = parts["cfg"].get("server", {})
    port = a.port or scfg.get("port", 7777)
    host = a.host or scfg.get("host", "0.0.0.0")
    app = create_app(core, parts)
    token = load_token(parts["home"])
    url = f"http://127.0.0.1:{port}/pair?t={token}"
    print(f"{BOLD}NACH{RESET} serving on {host}:{port}  ·  HUD: http://127.0.0.1:{port}  ·  pair a phone: nach pair")
    if not a.no_open:
        import webbrowser
        webbrowser.open(url)
    uvicorn.run(app, host=host, port=port, log_level="warning", ws_ping_interval=20)
    return 0


def cmd_pair(a) -> int:
    import segno

    from .config import home, load
    from .server import lan_ip, load_token
    cfg = load()
    port = cfg.get("server", {}).get("port", 7777)
    token = load_token(home(cfg))
    print(f"On this Mac: http://127.0.0.1:{port}/pair?t={token}")
    url = f"http://{lan_ip()}:{port}/pair?t={token}"
    print(f"Phone (same Wi-Fi): {url}\n")
    segno.make(url, error="m").terminal(compact=True)
    print(f"{DIM}Anyone with this link can control NACH. Rotate it with: rm ~/.nach/token && launchctl kickstart -k gui/$(id -u)/com.nach.daemon{RESET}")
    return 0


async def cmd_vault(a) -> int:
    _, p = build()
    v = p["vault"]
    await p["models"].refresh()
    if a.action == "path":
        print(v.root)
    else:
        v.init()
        print(await v.sync())
    return 0


def cmd_tools(a) -> None:
    _, p = build()
    tools = p["tools"]
    if a.name:
        t = tools.get(a.name)
        if not t:
            print(f"no tool {a.name!r}")
            return
        print(json.dumps({"name": t.name, "description": t.description, "risk": f"{t.risk} ({LEVELS[t.risk]})",
                          "dynamic_risk": bool(t.risk_for), "verifies": bool(t.verify), "side_effects": t.side_effects,
                          "secrets": list(t.secrets), "timeout": t.timeout, "source": t.source,
                          "params": t.params}, indent=2))
        return
    for name, t in sorted(tools.tools.items()):
        flags = ("v" if t.verify else "-") + ("d" if t.risk_for else "-") + ("s" if t.side_effects else "-")
        print(f"{name:<18} L{t.risk} {LEVELS[t.risk]:<10} {flags}  {t.source:<20} {t.description[:70]}")
    print(f"{DIM}flags: v=verified d=dynamic risk s=side effects{RESET}")
    for n, s in sorted(p["agents"].specs.items()):
        scope = [t.name for t in p["agents"].scope(n)]
        state = "" if n in p["agents"].available() else f" {YELLOW}(unavailable: no tools match {s.tools}){RESET}"
        print(f"agent {n:<14} max_risk={s.max_risk} tools={len(scope)}{state}")
    for src, why in tools.invalid:
        print(f"{RED}invalid {src}: {why}{RESET}")


def cmd_audit(a) -> None:
    _, p = build()
    for r in p["permissions"].audit_log(a.limit):
        color = GREEN if r["decision"] == "allow" else RED
        print(f"{datetime.fromtimestamp(r['ts']):%m-%d %H:%M:%S} {color}{r['decision']:<5}{RESET} L{r['level']} "
              f"{r['by']:<8} {r['tool']:<16} {r['args'][:60]:<60} {DIM}{(r['outcome'] or '')[:40]} · {r['reason'][:60]}{RESET}")


def cmd_secret(a) -> int:
    import getpass
    _, p = build()
    s = p["secrets"]
    if a.action == "list":
        print("\n".join(s.names()) or "no secrets stored")
    elif a.action == "set":
        value = getpass.getpass(f"value for {a.name} (hidden): ")
        if not value:
            print("empty value, nothing stored")
            return 1
        s.set(a.name, value)
        print(f"stored {a.name} in the macOS Keychain (service 'nach')")
    elif a.action == "delete":
        print("deleted" if s.delete(a.name) else "not found")
    return 0


def cmd_plans(a) -> None:
    _, p = build()
    plans = [p["planner"].get(a.plan_id)] if a.plan_id else p["planner"].recent(10)
    for pl in plans:
        if not pl:
            print("not found")
            continue
        print(f"{BOLD}{pl['id']}{RESET} {pl['status']} replans={pl['replans']} — {pl['goal']}")
        for st in pl["steps"]:
            print(f"   {st['status']:<8} {st['id']:<6} [{st['agent']}] {st['description'][:80]}"
                  + (f" {RED}{st['error'][:80]}{RESET}" if st.get("error") else ""))


def cmd_trace(a) -> None:
    _, p = build()
    trace = p["trace"]
    if a.recent:
        for e in trace.recent(a.recent):
            print(f"{datetime.fromtimestamp(e['ts']):%H:%M:%S} {e['request_id'] or '-':<12} {e['type']:<18} {json.dumps(e['payload'])[:140]}")
        return
    rid = a.request_id or trace.last_request_id()
    if not rid:
        print("no requests traced yet")
        return
    events = trace.for_request(rid)
    t0 = events[0]["ts"] if events else 0
    print(f"{BOLD}trace {rid}{RESET}")
    for e in events:
        print(f"  +{(e['ts'] - t0) * 1000:7.0f}ms  {e['type']:<18} {json.dumps(e['payload'], ensure_ascii=False)[:300]}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="nach", description="NACH — local personal AI system")
    sub = ap.add_subparsers(dest="cmd")
    c = sub.add_parser("chat", help="interactive chat")
    c.add_argument("-v", "--verbose", action="store_true")
    c.add_argument("-s", "--session", default="cli")
    c = sub.add_parser("ask", help="one-shot question")
    c.add_argument("text", nargs="+")
    c.add_argument("-a", "--attach", action="append")
    c.add_argument("-v", "--verbose", action="store_true")
    c.add_argument("-s", "--session", default="cli")
    c = sub.add_parser("doctor", help="check runtimes, models, database")
    c.add_argument("--probe", action="store_true", help="run a tiny inference on each model")
    c = sub.add_parser("route", help="explain how a request would be routed")
    c.add_argument("text", nargs="+")
    c.add_argument("-a", "--attach", action="append")
    c.add_argument("--model", action="store_true", help="use the configured intent classifier, not just heuristics")
    c = sub.add_parser("memory", help="inspect and manage long-term memory")
    c.add_argument("action", choices=["list", "search", "add", "show", "forget", "maintain"])
    c.add_argument("text", nargs="*")
    c.add_argument("--kind")
    c.add_argument("--key")
    c.add_argument("--privacy", default="personal", choices=["public", "personal", "sensitive"])
    c.add_argument("--all", action="store_true", help="include archived")
    c.add_argument("-n", "--limit", type=int, default=50)
    c = sub.add_parser("vault", help="Obsidian vault: sync | path")
    c.add_argument("action", choices=["sync", "path"])
    c = sub.add_parser("serve", help="HUD + API server (also hosts the daemon)")
    c.add_argument("--port", type=int)
    c.add_argument("--host")
    c.add_argument("--no-open", action="store_true")
    sub.add_parser("pair", help="show the pairing link + QR code for the HUD (this Mac or your phone)")
    c = sub.add_parser("daemon", help="background NACH: run | install | uninstall | status")
    c.add_argument("action", choices=["run", "install", "uninstall", "status"], nargs="?", default="status")
    c = sub.add_parser("jobs", help="scheduled jobs: list | runs | show | run | cancel | pause | resume")
    c.add_argument("action", choices=["list", "runs", "show", "run", "cancel", "pause", "resume"], nargs="?", default="list")
    c.add_argument("id", nargs="?")
    c.add_argument("--all", action="store_true")
    c = sub.add_parser("remind", help="set a reminder: nach remind stretch --in 30")
    c.add_argument("text", nargs="+")
    c.add_argument("--in", dest="in_minutes", type=float, metavar="MINUTES")
    c.add_argument("--at", help="ISO time, e.g. 2026-10-06T17:00")
    c.add_argument("--every", help="'30m', 'hourly', 'daily 09:00', 'weekdays 09:00'")
    c = sub.add_parser("event", help="emit an external event: nach event emit build.failed '{\"project\":\"x\"}'")
    c.add_argument("verb", choices=["emit"])
    c.add_argument("type")
    c.add_argument("payload", nargs="?")
    c = sub.add_parser("notifications", help="what NACH told you (and what it held back, and why)")
    c.add_argument("action", choices=["list", "accept"], nargs="?", default="list")
    c.add_argument("id", nargs="?")
    c.add_argument("-n", "--limit", type=int, default=30)
    c = sub.add_parser("personality", help="show | set TRAIT 0-100 | reset | preview MODE")
    c.add_argument("action", choices=["show", "set", "reset", "preview"], nargs="?", default="show")
    c.add_argument("trait", nargs="?")
    c.add_argument("value", nargs="?", type=float)
    c = sub.add_parser("voice", help="talk to NACH (mic), or run a recorded utterance with --file")
    c.add_argument("--wake", action="store_true", help="only respond to utterances starting with 'NACH'")
    c.add_argument("--device", help="microphone name (default: built-in)")
    c.add_argument("--file", help="process a recorded WAV instead of the mic")
    c.add_argument("--out", help="with --file: write NACH's spoken reply to this WAV")
    c = sub.add_parser("say", help="speak text with NACH's voice")
    c.add_argument("text", nargs="+")
    c.add_argument("--out")
    c = sub.add_parser("listen", help="transcribe an audio file")
    c.add_argument("file")
    c = sub.add_parser("look", help="describe the screen, or an image file")
    c.add_argument("path", nargs="?")
    c.add_argument("-q", "--question")
    c = sub.add_parser("tools", help="list tools and agents, or show one tool")
    c.add_argument("name", nargs="?")
    c = sub.add_parser("audit", help="permission decisions (append-only log)")
    c.add_argument("-n", "--limit", type=int, default=30)
    c = sub.add_parser("secret", help="Keychain-backed secrets: set NAME | list | delete NAME")
    c.add_argument("action", choices=["set", "list", "delete"])
    c.add_argument("name", nargs="?")
    c = sub.add_parser("plans", help="recent plans, or one plan by id")
    c.add_argument("plan_id", nargs="?")
    c = sub.add_parser("trace", help="show what NACH did for a request (default: last)")
    c.add_argument("request_id", nargs="?")
    c.add_argument("--recent", type=int, metavar="N", help="last N events of any request")
    a = ap.parse_args(argv)
    if not a.cmd:
        a = ap.parse_args(["chat"])
    if a.cmd in ("serve", "pair"):
        return {"serve": cmd_serve, "pair": cmd_pair}[a.cmd](a)
    if a.cmd in ("trace", "tools", "audit", "plans", "personality"):
        return {"trace": cmd_trace, "tools": cmd_tools, "audit": cmd_audit, "plans": cmd_plans,
                "personality": cmd_personality}[a.cmd](a) or 0
    if a.cmd == "secret":
        if a.action != "list" and not a.name:
            ap.error("secret set/delete need a NAME")
        return cmd_secret(a)
    fn = {"chat": cmd_chat, "ask": cmd_ask, "doctor": cmd_doctor, "route": cmd_route,
          "memory": cmd_memory, "vault": cmd_vault, "voice": cmd_voice, "say": cmd_say, "listen": cmd_listen,
          "look": cmd_look, "daemon": cmd_daemon, "jobs": cmd_jobs, "remind": cmd_remind, "event": cmd_event,
          "notifications": cmd_notifications}[a.cmd]
    try:
        return asyncio.run(fn(a)) or 0
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
