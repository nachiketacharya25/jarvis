"""Model layer: registry of ModelSpecs (from config), runtime adapters, health, resources.

Nothing outside this module knows a runtime's wire format. Callers use model *keys*.
"""
from __future__ import annotations

import json
import logging
import subprocess
import time
from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Protocol

import httpx

from .types import Cap, Message, ModelResult, Thinking, ToolCall

log = logging.getLogger("nach.models")


class ModelError(Exception):
    """kind: unavailable | timeout | bad_request | bad_response | runtime | budget
    (budget = the model is healthy but this call overran its thinking budget; no cooldown)"""

    def __init__(self, kind: str, msg: str, model: str = ""):
        super().__init__(f"{model}: {kind}: {msg}" if model else f"{kind}: {msg}")
        self.kind, self.model = kind, model


@dataclass
class ModelSpec:
    key: str
    runtime: str
    id: str
    caps: set[Cap]
    context: int = 8192
    quality: float = 0.5
    speed: float = 0.5
    ram_gb: float = 0.0
    options: dict[str, Any] = field(default_factory=dict)
    max_seconds: float = 120.0     # wall-clock deadline for one call
    think_budget: int = 0          # max chars of reasoning trace per call; 0 = unlimited

    @classmethod
    def from_cfg(cls, key: str, d: dict) -> "ModelSpec":
        return cls(key=key, runtime=d["runtime"], id=d["id"], caps={Cap(c) for c in d.get("caps", [])},
                   context=d.get("context", 8192), quality=d.get("quality", 0.5), speed=d.get("speed", 0.5),
                   ram_gb=d.get("ram_gb", 0.0), options=dict(d.get("options", {})),
                   max_seconds=d.get("max_seconds", 120.0), think_budget=d.get("think_budget", 0))


class Adapter(Protocol):
    async def list_models(self) -> set[str]: ...
    def stream(self, spec: ModelSpec, messages: list[Message], tools: list[dict] | None = None,
               schema: dict | None = None, max_tokens: int | None = None) -> AsyncIterator[str | ModelResult]: ...
    async def embed(self, spec: ModelSpec, texts: list[str]) -> list[list[float]]: ...


# ------------------------------------------------------------------ OpenAI-compatible
def _to_wire(m: Message) -> dict:
    d: dict[str, Any] = {"role": m.role}
    if m.images:
        d["content"] = [{"type": "text", "text": m.content}] + [
            {"type": "image_url", "image_url": {"url": u}} for u in m.images]
    else:
        d["content"] = m.content
    if m.tool_calls:
        d["tool_calls"] = [{"id": t.id, "type": "function",
                            "function": {"name": t.name, "arguments": json.dumps(t.arguments)}}
                           for t in m.tool_calls]
    if m.tool_call_id:
        d["tool_call_id"] = m.tool_call_id
    if m.name:
        d["name"] = m.name
    return d


def _parse_args(raw: str | dict) -> dict:
    if isinstance(raw, dict):
        return raw
    try:
        v = json.loads(raw or "{}")
        return v if isinstance(v, dict) else {"value": v}
    except json.JSONDecodeError:
        return {"_raw": raw}


class OpenAICompat:
    """Speaks /v1/models, /v1/chat/completions (SSE), /v1/embeddings."""

    def __init__(self, name: str, cfg: dict):
        self.name = name
        headers = {}
        if key := cfg.get("api_key"):
            headers["Authorization"] = f"Bearer {key}"
        self.http = httpx.AsyncClient(base_url=cfg["base_url"], headers=headers,
                                      timeout=httpx.Timeout(cfg.get("timeout", 300), connect=5))

    async def list_models(self) -> set[str]:
        try:
            r = await self.http.get("/models")
            r.raise_for_status()
        except httpx.HTTPError as e:
            raise ModelError("unavailable", f"runtime {self.name} unreachable: {e}") from e
        return {m["id"] for m in r.json().get("data", [])}

    async def stream(self, spec, messages, tools=None, schema=None, max_tokens=None):
        body: dict[str, Any] = {"model": spec.id, "stream": True,
                                "messages": [_to_wire(m) for m in messages], **spec.options}
        if max_tokens:
            body["max_tokens"] = max_tokens
        if tools:
            body["tools"] = tools
        if schema:
            body["response_format"] = {"type": "json_schema",
                                       "json_schema": {"name": "output", "schema": schema, "strict": True}}
        t0 = time.perf_counter()
        text, reasoning, finish, usage = [], [], "stop", {}
        calls: dict[int, dict] = {}
        try:
            async with self.http.stream("POST", "/chat/completions", json=body) as r:
                if r.status_code >= 400:
                    msg = (await r.aread()).decode(errors="replace")[:500]
                    kind = "unavailable" if r.status_code == 404 else "bad_request" if r.status_code < 500 else "runtime"
                    raise ModelError(kind, f"HTTP {r.status_code}: {msg}", spec.key)
                async for line in r.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    chunk = json.loads(data)
                    if chunk.get("usage"):
                        usage = chunk["usage"]
                    for ch in chunk.get("choices", []):
                        delta = ch.get("delta") or {}
                        if r_ := delta.get("reasoning") or delta.get("reasoning_content"):
                            reasoning.append(r_)
                            yield Thinking(r_)
                        if c := delta.get("content"):
                            text.append(c)
                            yield c
                        for tc in delta.get("tool_calls") or []:
                            slot = calls.setdefault(tc.get("index", len(calls)), {"id": "", "name": "", "args": ""})
                            slot["id"] = tc.get("id") or slot["id"]
                            fn = tc.get("function") or {}
                            slot["name"] += fn.get("name") or ""
                            a = fn.get("arguments")
                            slot["args"] += json.dumps(a) if isinstance(a, dict) else (a or "")
                        finish = ch.get("finish_reason") or finish
        except httpx.TimeoutException as e:
            raise ModelError("timeout", str(e), spec.key) from e
        except httpx.HTTPError as e:
            raise ModelError("unavailable", str(e), spec.key) from e
        except json.JSONDecodeError as e:
            raise ModelError("bad_response", f"malformed stream chunk: {e}", spec.key) from e
        tool_calls = [ToolCall(name=c["name"], arguments=_parse_args(c["args"]), **({"id": c["id"]} if c["id"] else {}))
                      for _, c in sorted(calls.items()) if c["name"]]
        yield ModelResult(content="".join(text), model=spec.key, tool_calls=tool_calls, finish_reason=finish,
                          reasoning="".join(reasoning), usage=usage,
                          latency_ms=(time.perf_counter() - t0) * 1000)

    async def embed(self, spec, texts):
        try:
            r = await self.http.post("/embeddings", json={"model": spec.id, "input": texts})
        except httpx.HTTPError as e:
            raise ModelError("unavailable", str(e), spec.key) from e
        if r.status_code >= 400:
            raise ModelError("bad_request" if r.status_code < 500 else "runtime", r.text[:300], spec.key)
        return [d["embedding"] for d in sorted(r.json()["data"], key=lambda d: d["index"])]


# ------------------------------------------------------------------ Ollama native
class Ollama:
    """Native /api: unlike its OpenAI shim, it honours num_ctx, `think`, `format` schemas and reports
    resident models (/api/ps), which the router uses for RAM decisions."""

    def __init__(self, name: str, cfg: dict):
        self.name = name
        self.keep_alive = cfg.get("keep_alive", "10m")
        self.http = httpx.AsyncClient(base_url=cfg["base_url"].removesuffix("/v1"),
                                      timeout=httpx.Timeout(cfg.get("timeout", 300), connect=5))

    async def _get(self, path: str) -> dict:
        try:
            r = await self.http.get(path)
            r.raise_for_status()
            return r.json()
        except httpx.HTTPError as e:
            raise ModelError("unavailable", f"runtime {self.name} unreachable: {e}") from e

    async def list_models(self) -> set[str]:
        return {m["name"] for m in (await self._get("/api/tags")).get("models", [])}

    async def loaded(self) -> dict[str, float]:
        """Model id -> resident GB."""
        return {m["name"]: m.get("size", 0) / 1e9 for m in (await self._get("/api/ps")).get("models", [])}

    @staticmethod
    def _wire(m: Message) -> dict:
        d: dict[str, Any] = {"role": m.role, "content": m.content}
        if m.images:
            d["images"] = [u.split(",", 1)[1] if u.startswith("data:") else u for u in m.images]
        if m.tool_calls:
            d["tool_calls"] = [{"function": {"name": t.name, "arguments": t.arguments}} for t in m.tool_calls]
        if m.role == "tool" and m.name:
            d["tool_name"] = m.name
        return d

    async def stream(self, spec, messages, tools=None, schema=None, max_tokens=None):
        opts = dict(spec.options)
        body: dict[str, Any] = {"model": spec.id, "stream": True, "keep_alive": self.keep_alive,
                                "messages": [self._wire(m) for m in messages],
                                "options": {"num_ctx": spec.context, **opts.pop("options", {})}, **opts}
        if max_tokens:
            body["options"]["num_predict"] = max_tokens
        if tools:
            body["tools"] = tools
        if schema:
            body["format"] = schema
        t0 = time.perf_counter()
        text, thinking, calls, final = [], [], [], {}
        try:
            async with self.http.stream("POST", "/api/chat", json=body) as r:
                if r.status_code >= 400:
                    msg = (await r.aread()).decode(errors="replace")[:500]
                    kind = "unavailable" if r.status_code == 404 else "bad_request" if r.status_code < 500 else "runtime"
                    raise ModelError(kind, f"HTTP {r.status_code}: {msg}", spec.key)
                async for line in r.aiter_lines():
                    if not line.strip():
                        continue
                    chunk = json.loads(line)
                    if err := chunk.get("error"):
                        raise ModelError("runtime", err, spec.key)
                    msg = chunk.get("message") or {}
                    if t := msg.get("thinking"):
                        thinking.append(t)
                        yield Thinking(t)
                    if c := msg.get("content"):
                        text.append(c)
                        yield c
                    for tc in msg.get("tool_calls") or []:
                        fn = tc.get("function") or {}
                        calls.append(ToolCall(name=fn.get("name", ""), arguments=_parse_args(fn.get("arguments") or {}),
                                              **({"id": tc["id"]} if tc.get("id") else {})))
                    if chunk.get("done"):
                        final = chunk
        except httpx.TimeoutException as e:
            raise ModelError("timeout", str(e), spec.key) from e
        except httpx.HTTPError as e:
            raise ModelError("unavailable", str(e), spec.key) from e
        except json.JSONDecodeError as e:
            raise ModelError("bad_response", f"malformed stream chunk: {e}", spec.key) from e
        finish = final.get("done_reason", "stop")
        yield ModelResult(content="".join(text), model=spec.key, tool_calls=[c for c in calls if c.name],
                          finish_reason="tool_calls" if calls else finish, reasoning="".join(thinking),
                          usage={"prompt_tokens": final.get("prompt_eval_count", 0),
                                 "completion_tokens": final.get("eval_count", 0)},
                          latency_ms=(time.perf_counter() - t0) * 1000)

    async def embed(self, spec, texts):
        try:
            r = await self.http.post("/api/embed", json={"model": spec.id, "input": texts, "keep_alive": self.keep_alive,
                                                         "options": {"num_ctx": spec.context}})
        except httpx.HTTPError as e:
            raise ModelError("unavailable", str(e), spec.key) from e
        if r.status_code >= 400:
            raise ModelError("bad_request" if r.status_code < 500 else "runtime", r.text[:300], spec.key)
        return r.json()["embeddings"]


ADAPTERS: dict[str, type] = {"openai": OpenAICompat, "ollama": Ollama}


# ------------------------------------------------------------------ resources
def free_ram_gb() -> float | None:
    """Memory the kernel considers available (macOS memorystatus_level % of physical). None if unknown."""
    try:
        out = subprocess.run(["sysctl", "-n", "kern.memorystatus_level", "hw.memsize"],
                             capture_output=True, text=True, timeout=2).stdout.split()
        return int(out[0]) / 100 * int(out[1]) / 1e9
    except (OSError, subprocess.TimeoutExpired, ValueError, IndexError):
        return None


# ------------------------------------------------------------------ registry
class Models:
    def __init__(self, cfg: dict, adapters: dict[str, Adapter] | None = None):
        self.specs = {k: ModelSpec.from_cfg(k, v) for k, v in cfg.get("models", {}).items()}
        self.adapters: dict[str, Adapter] = adapters or {
            name: ADAPTERS[rc.get("adapter", "openai")](name, rc) for name, rc in cfg.get("runtimes", {}).items()}
        self.cooldown = cfg.get("router", {}).get("unhealthy_cooldown_s", 60)
        self.installed: dict[str, set[str]] = {}   # runtime -> ids the runtime reports
        self.runtime_errors: dict[str, str] = {}
        self.failed_at: dict[str, float] = {}      # model key -> last failure time
        self.loaded: dict[str, dict[str, float]] = {}   # runtime -> {model id: resident GB}, if it reports it
        self.checked_at = 0.0

    async def refresh(self) -> None:
        for name, ad in self.adapters.items():
            try:
                self.installed[name] = await ad.list_models()
                self.loaded[name] = await ad.loaded() if hasattr(ad, "loaded") else {}
                self.runtime_errors.pop(name, None)
            except ModelError as e:
                self.installed[name] = set()
                self.loaded[name] = {}
                self.runtime_errors[name] = str(e)
        self.checked_at = time.time()

    async def ensure_fresh(self, max_age: float = 30) -> None:
        if time.time() - self.checked_at > max_age:
            await self.refresh()

    def is_installed(self, key: str) -> bool:
        s = self.specs[key]
        ids = self.installed.get(s.runtime, set())
        return s.id in ids or f"{s.id}:latest" in ids or (s.id.endswith(":latest") and s.id[:-7] in ids)

    def is_available(self, key: str) -> bool:
        return self.is_installed(key) and time.time() - self.failed_at.get(key, 0) > self.cooldown

    def mark_failed(self, key: str) -> None:
        self.failed_at[key] = time.time()

    def fits(self, key: str, min_free_gb: float = 1.5, free_gb: float | None = None) -> bool:
        """Will loading this model leave min_free_gb? Models the runtime already holds count as
        reclaimable, since runtimes evict idle models to load another."""
        spec = self.specs[key]
        loaded = self.loaded.get(spec.runtime, {})
        if not spec.ram_gb or spec.id in loaded:
            return True
        free = free_ram_gb() if free_gb is None else free_gb
        if free is None:
            return True
        return spec.ram_gb + min_free_gb <= free + sum(loaded.values())

    def stream(self, key: str, messages: list[Message], tools: list[dict] | None = None,
               schema: dict | None = None, max_tokens: int | None = None) -> AsyncIterator[str | Thinking | ModelResult]:
        spec = self.specs[key]
        ad = self.adapters[spec.runtime]
        return ad.stream(spec, messages, tools, schema, max_tokens) if max_tokens else ad.stream(spec, messages, tools, schema)

    async def complete(self, key: str, messages: list[Message], tools: list[dict] | None = None,
                       schema: dict | None = None, max_tokens: int | None = None) -> ModelResult:
        result = None
        async for item in self.stream(key, messages, tools, schema, max_tokens):
            if isinstance(item, ModelResult):
                result = item
        if result is None:
            raise ModelError("bad_response", "stream ended without a result", key)
        return result

    async def warm(self, keys: list[str]) -> dict[str, float]:
        """Load models into memory ahead of time (a cold 4B load is several seconds). Returns ms per model."""
        out = {}
        for key in keys:
            if key not in self.specs or not self.is_available(key):
                continue
            t0 = time.perf_counter()
            try:
                if Cap.EMBEDDING in self.specs[key].caps:
                    await self.embed(["warm"], key)
                else:
                    await self.complete(key, [Message("user", "ok")], max_tokens=1)
                out[key] = round((time.perf_counter() - t0) * 1000)
            except ModelError as e:
                log.warning("warm-up of %s failed: %s", key, e)
        return out

    def embedder(self) -> str | None:
        return next((k for k, s in self.specs.items() if Cap.EMBEDDING in s.caps and self.is_available(k)), None)

    async def embed(self, texts: list[str], key: str | None = None) -> list[list[float]]:
        key = key or self.embedder()
        if not key:
            raise ModelError("unavailable", "no embedding model available")
        spec = self.specs[key]
        return await self.adapters[spec.runtime].embed(spec, texts)
