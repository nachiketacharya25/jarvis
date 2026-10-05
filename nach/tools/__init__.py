"""Universal tool layer. A tool is anything NACH can do: a self-describing async function with a JSON-schema
input, a risk level, an optional verifier, and the secrets it may read. Tools are discovered, never hard-coded:
built-ins from `nach.tools.builtin`, user plugins from `~/.nach/tools/*.py`. Core only ever sees the registry.

Writing a tool (built-in or plugin):

    from nach.tools import tool

    @tool("weather_now", "Current weather for a city.",
          {"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]},
          risk=2, side_effects=False, secrets=("openweather_key",))
    async def weather_now(args, ctx):
        key = ctx.secrets.get("openweather_key")
        ...
        return {"temp_c": 21}
"""
from __future__ import annotations

import fnmatch
import importlib
import importlib.util
import logging
import pkgutil
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable

import numpy as np

log = logging.getLogger("nach.tools")

NAME = re.compile(r"^[a-z][a-z0-9_]{1,63}$")      # OpenAI function-name rules (no dots)
RISK_NAMES = {0: "observe", 1: "suggest", 2: "safe", 3: "confirm", 4: "workflow", 5: "restricted"}


@dataclass
class ToolContext:
    """What a running tool may touch. Built per request by Core; `secrets` is scoped per tool by the runner."""
    request_id: str
    session_id: str
    channel: str
    cfg: dict
    home: Path
    workspace: Path
    bus: Any = None
    memory: Any = None
    vault: Any = None
    secrets: Any = None
    browser: Any = None       # BrowserSession (started lazily on first browser tool)
    perception: Any = None    # Perception (vision analysis, observations, system state)
    scheduler: Any = None     # Scheduler (reminders, background jobs)


@dataclass
class Tool:
    name: str
    description: str
    params: dict
    run: Callable[[dict, ToolContext], Awaitable[Any]]
    risk: int = 2
    risk_for: Callable[[dict, ToolContext], tuple[int, str]] | None = None    # dynamic escalation (paths, overwrite…)
    verify: Callable[[dict, Any, ToolContext], Awaitable[Any]] | None = None
    side_effects: bool = True
    secrets: tuple[str, ...] = ()
    timeout: float = 30.0
    category: str = ""
    source: str = "builtin"

    def level(self, args: dict, ctx: ToolContext) -> tuple[int, str]:
        if self.risk_for:
            lvl, why = self.risk_for(args, ctx)
            if lvl > self.risk:
                return lvl, why
        return self.risk, f"{self.name} is level {self.risk} ({RISK_NAMES[self.risk]})"

    def schema(self) -> dict:
        return {"type": "function", "function": {"name": self.name, "description": self.description,
                                                 "parameters": self.params}}


def tool(name: str, description: str, params: dict, *, risk: int = 2, risk_for=None, verify=None,
         side_effects: bool = True, secrets: tuple[str, ...] = (), timeout: float = 30.0, category: str = ""):
    """Decorator: marks an async function as a tool. Discovery finds it via the `.tool` attribute."""
    def deco(fn):
        fn.tool = Tool(name=name, description=description, params=params, run=fn, risk=risk, risk_for=risk_for,
                       verify=verify, side_effects=side_effects, secrets=tuple(secrets), timeout=timeout,
                       category=category)
        return fn
    return deco


# ------------------------------------------------------------------ argument validation (JSON-schema subset)
_TYPES = {"string": str, "integer": int, "number": (int, float), "boolean": bool, "array": list, "object": dict}


def validate(schema: dict, value: Any, path: str = "args") -> list[str]:
    errs: list[str] = []
    t = schema.get("type")
    if t:
        py = _TYPES.get(t)
        ok = isinstance(value, py) and not (t in ("integer", "number") and isinstance(value, bool))
        if not ok:
            return [f"{path}: expected {t}, got {type(value).__name__}"]
    if "enum" in schema and value not in schema["enum"]:
        errs.append(f"{path}: must be one of {schema['enum']}")
    if t == "object":
        props = schema.get("properties", {})
        for req in schema.get("required", []):
            if req not in value:
                errs.append(f"{path}.{req}: required")
        for k, v in value.items():
            if k in props:
                errs += validate(props[k], v, f"{path}.{k}")
            elif schema.get("additionalProperties") is False:
                errs.append(f"{path}.{k}: unexpected property")
    if t == "array" and "items" in schema:
        for i, v in enumerate(value):
            errs += validate(schema["items"], v, f"{path}[{i}]")
    return errs


# ------------------------------------------------------------------ registry
class Tools:
    def __init__(self, cfg: dict, home: Path | None = None):
        self.cfg = {"plugin_dir": str((home or Path("~/.nach").expanduser()) / "tools"), "top_k": 12,
                    "always": ["memory_search", "time_now"], **cfg.get("tools", {})}
        self.tools: dict[str, Tool] = {}
        self.invalid: list[tuple[str, str]] = []           # (source, why) — shown by `nach tools`
        self._vecs: dict[str, np.ndarray] = {}

    def register(self, t: Tool) -> None:
        problems = []
        if not NAME.match(t.name):
            problems.append(f"bad name {t.name!r} (lowercase letters, digits, underscores)")
        if t.name in self.tools:
            problems.append(f"duplicate name {t.name!r} (already from {self.tools[t.name].source})")
        if t.risk not in RISK_NAMES:
            problems.append(f"risk must be 0-5, got {t.risk}")
        if not isinstance(t.params, dict) or t.params.get("type") != "object":
            problems.append("params must be a JSON schema with type 'object'")
        if not t.description.strip():
            problems.append("description is required")
        if problems:
            raise ValueError("; ".join(problems))
        self.tools[t.name] = t

    def _load_module(self, mod, source: str) -> int:
        n = 0
        for obj in vars(mod).values():
            t = getattr(obj, "tool", None)
            if isinstance(t, Tool):
                t.source = source
                try:
                    self.register(t)
                    n += 1
                except ValueError as e:
                    self.invalid.append((f"{source}:{t.name}", str(e)))
                    log.warning("invalid tool %s from %s: %s", t.name, source, e)
        return n

    def discover(self) -> "Tools":
        from . import builtin
        for info in pkgutil.iter_modules(builtin.__path__):
            mod = importlib.import_module(f"{builtin.__name__}.{info.name}")
            self._load_module(mod, f"builtin:{info.name}")
        plugin_dir = Path(self.cfg["plugin_dir"]).expanduser()
        for path in sorted(plugin_dir.glob("*.py")) if plugin_dir.exists() else []:
            name = f"nach_plugin_{path.stem}"
            try:
                spec = importlib.util.spec_from_file_location(name, path)
                mod = importlib.util.module_from_spec(spec)
                sys.modules[name] = mod
                spec.loader.exec_module(mod)
                self._load_module(mod, f"plugin:{path.name}")
            except Exception as e:      # a broken plugin must never take NACH down
                self.invalid.append((f"plugin:{path.name}", f"{type(e).__name__}: {e}"))
                log.warning("plugin %s failed to load: %s", path, e)
        return self

    def get(self, name: str) -> Tool | None:
        return self.tools.get(name)

    def match(self, patterns: list[str]) -> list[Tool]:
        return [t for n, t in sorted(self.tools.items()) if any(fnmatch.fnmatch(n, p) for p in patterns)]

    async def select(self, task: str, candidates: list[Tool], embed=None, k: int | None = None) -> list[Tool]:
        """Keep prompts small as the registry grows. Under top_k → everything, in stable order (prompt-cache
        friendly). Over it → always-on tools + the most relevant by embedding similarity."""
        k = k or self.cfg["top_k"]
        if len(candidates) <= k:
            return candidates
        if embed is None:
            return candidates[:k]
        try:
            missing = [t for t in candidates if t.name not in self._vecs]
            if missing:
                vs = np.asarray(await embed([f"{t.name}: {t.description}" for t in missing]), dtype=np.float32)
                for t, v in zip(missing, vs):
                    self._vecs[t.name] = v / (np.linalg.norm(v) + 1e-9)
            q = np.asarray((await embed([task]))[0], dtype=np.float32)
            q /= np.linalg.norm(q) + 1e-9
        except Exception as e:
            log.warning("tool selection fell back to first-k: %s", e)
            return candidates[:k]
        always = [t for t in candidates if t.name in self.cfg["always"]]
        rest = sorted((t for t in candidates if t not in always), key=lambda t: -float(self._vecs[t.name] @ q))
        chosen = {t.name for t in always + rest[:max(0, k - len(always))]}
        return [t for t in candidates if t.name in chosen]          # keep registry order
