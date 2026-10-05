"""The daemon: NACH's background life. Scheduler + event sources + proactivity + digest, in one process that the
launchd login agent keeps alive. The M7 server will host this same object."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import plistlib
import signal
import subprocess
import sys
import time
from pathlib import Path

from .events import AppWatcher, EventHub, FileWatcher, Proactivity, SystemWatcher

log = logging.getLogger("nach.daemon")
LABEL = "com.nach.daemon"


class Daemon:
    def __init__(self, core, parts: dict):
        self.core, self.parts, self.cfg = core, parts, parts["cfg"]
        ev = self.cfg.get("events", {})
        self.hub = EventHub(core.bus, parts["db"])
        self.apps = AppWatcher(self.hub, self.cfg.get("proactivity", {}).get("focus_apps", []),
                               ev.get("app_poll_s", 5))
        self.notifier = parts["notifier"]
        self.notifier.focus = self.apps.in_focus
        self.scheduler = parts["scheduler"]
        self.proactivity = Proactivity(self.cfg, core.bus, self.notifier, core.memory, core,
                                       parts["permissions"], core.models)
        self.sources = [FileWatcher(self.hub, ev.get("watch", ["~/Downloads"]), ev.get("recursive", False)), self.apps]
        if ev.get("system", True):
            self.sources.append(SystemWatcher(self.hub, core.perception, ev.get("thresholds", {}), ev.get("system_poll_s", 300)))
        self.stop = asyncio.Event()
        self.heartbeat = parts["home"] / "daemon.heartbeat"
        # Scheduler failures become events too, so proactivity treats them like anything else.
        core.bus.on("job.failed", lambda e: self.hub.ingest("job.failed", {"title": f"Job failed: {e.payload.get('name')}",
                                                                           "message": e.payload.get("error", "")},
                                                            source="scheduler"))

    async def _consume(self) -> None:
        while not self.stop.is_set():
            try:
                e = await asyncio.wait_for(self.hub.queue.get(), 1.0)
            except TimeoutError:
                await self.hub.drain_inbox()
                continue
            if e.type == "event.job.failed":
                continue            # the scheduler already notified about its own failure
            try:
                await self.proactivity.handle(e)
            except Exception:
                log.exception("proactivity failed for %s", e.type)

    async def _housekeeping(self) -> None:
        while not self.stop.is_set():
            self.heartbeat.write_text(json.dumps({"pid": os.getpid(), "ts": time.time()}))
            try:
                await self.notifier.flush_digest()
                self.core.memory.maintain()
                if self.parts.get("vault"):
                    await self.parts["vault"].flush()    # pick up Obsidian edits (cheap: mtime checks)
            except Exception:
                log.exception("housekeeping failed")
            try:
                await asyncio.wait_for(self.stop.wait(), 60)
            except TimeoutError:
                pass

    async def start(self) -> None:
        """Start background tasks (embeddable: the server calls this; no signal handlers here)."""
        await self.core.models.refresh()
        log.info("daemon starting (pid %s)", os.getpid())
        await self.core.bus.emit("daemon.started", source="daemon", pid=os.getpid())
        self.tasks = [asyncio.create_task(self.scheduler.run_forever(self.stop)), asyncio.create_task(self._consume()),
                      asyncio.create_task(self._housekeeping())]
        self.tasks += [asyncio.create_task(s.run(self.stop)) for s in self.sources]

    async def shutdown(self) -> None:
        self.stop.set()
        for t in getattr(self, "tasks", []):
            t.cancel()
        await asyncio.gather(*getattr(self, "tasks", []), return_exceptions=True)
        self.heartbeat.unlink(missing_ok=True)
        log.info("daemon stopped")

    async def run(self) -> None:
        """Standalone (no server): run until SIGTERM/SIGINT."""
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(sig, self.stop.set)
        await self.start()
        await self.stop.wait()
        await self.shutdown()
        await self.core.aclose()


def alive(home: Path, max_age: float = 150) -> dict | None:
    hb = home / "daemon.heartbeat"
    try:
        d = json.loads(hb.read_text())
        return d if time.time() - d["ts"] < max_age else None
    except (OSError, ValueError, KeyError):
        return None


# ------------------------------------------------------------------ launchd
def plist(home: Path, executable: str | None = None, env_home: str | None = None) -> dict:
    exe = executable or str(Path(sys.executable).parent / "nach")
    env = {"PATH": "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin", "PYTHONUNBUFFERED": "1"}
    if env_home:
        env["NACH_HOME"] = env_home
    logs = home / "logs"
    return {"Label": LABEL, "ProgramArguments": [exe, "serve", "--no-open"], "RunAtLoad": True,
            "KeepAlive": {"SuccessfulExit": False, "Crashed": True}, "ThrottleInterval": 10, "ProcessType": "Background",
            "StandardOutPath": str(logs / "daemon.out.log"), "StandardErrorPath": str(logs / "daemon.err.log"),
            "EnvironmentVariables": env, "WorkingDirectory": str(home)}


def install(home: Path, agents_dir: Path | None = None, load: bool = True) -> Path:
    agents_dir = agents_dir or Path.home() / "Library/LaunchAgents"
    agents_dir.mkdir(parents=True, exist_ok=True)
    (home / "logs").mkdir(parents=True, exist_ok=True)
    path = agents_dir / f"{LABEL}.plist"
    with open(path, "wb") as f:
        plistlib.dump(plist(home, env_home=os.environ.get("NACH_HOME")), f)
    if load:
        uid = os.getuid()
        subprocess.run(["launchctl", "bootout", f"gui/{uid}/{LABEL}"], capture_output=True)
        for _ in range(50):     # bootout returns before the old service is gone; bootstrapping then fails with EIO
            if subprocess.run(["launchctl", "print", f"gui/{uid}/{LABEL}"], capture_output=True).returncode:
                break
            time.sleep(0.2)
        r = subprocess.run(["launchctl", "bootstrap", f"gui/{uid}", str(path)], capture_output=True, text=True)
        if r.returncode:
            raise RuntimeError(f"launchctl bootstrap failed: {r.stderr.strip()}")
    return path


def uninstall(agents_dir: Path | None = None, unload: bool = True) -> bool:
    path = (agents_dir or Path.home() / "Library/LaunchAgents") / f"{LABEL}.plist"
    if unload:
        subprocess.run(["launchctl", "bootout", f"gui/{os.getuid()}/{LABEL}"], capture_output=True)
    existed = path.exists()
    path.unlink(missing_ok=True)
    return existed


def status() -> dict:
    r = subprocess.run(["launchctl", "print", f"gui/{os.getuid()}/{LABEL}"], capture_output=True, text=True)
    if r.returncode:
        return {"installed": False}
    info = {"installed": True}
    for key in ("state", "pid", "last exit code", "runs"):
        for line in r.stdout.splitlines():
            if line.strip().startswith(f"{key} ="):
                info[key] = line.split("=", 1)[1].strip()
                break
    return info
