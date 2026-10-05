import asyncio

import pytest

from nach.core import build
from nach.models import ModelError
from nach.types import ModelResult


def bow(text, dims=256):
    """Deterministic bag-of-words embedding: cosine ≈ word overlap. Good enough to test retrieval logic."""
    import re, zlib
    v = [0.0] * dims
    for w in re.findall(r"[a-z0-9]+", text.lower()):
        if w not in {"the", "a", "an", "is", "in", "of", "to", "and", "user", "s"}:
            v[zlib.crc32(w.encode()) % dims] += 1.0
    return v if any(v) else [1.0] + [0.0] * (dims - 1)


class StubAdapter:
    """Scripted runtime. replies: model id -> str | Exception | callable(messages, tools, schema) -> str|ModelResult."""

    def __init__(self, installed=("m-fast", "m-big", "m-think", "m-embed"), replies=None, loaded=None):
        self.installed = set(installed)
        self.replies = replies or {}
        self.calls: list[tuple[str, list]] = []
        self._loaded = loaded or {}
        self.embed_error = None

    async def list_models(self):
        return set(self.installed)

    async def loaded(self):
        return dict(self._loaded)

    async def stream(self, spec, messages, tools=None, schema=None, max_tokens=None):
        self.calls.append((spec.id, messages))
        r = self.replies.get(spec.id, f"reply from {spec.key}")
        if callable(r):
            r = r(messages, tools, schema)
        if isinstance(r, Exception):
            raise r
        if isinstance(r, ModelResult):
            if r.content:
                yield r.content
            yield r
            return
        for word in r.split(" "):
            yield word + " "
        yield ModelResult(content=" ".join(r.split(" ")) + " ", model=spec.key)

    async def embed(self, spec, texts):
        if self.embed_error:
            raise self.embed_error
        return [bow(t) for t in texts]


MODELS = {
    "fast": {"runtime": "stub", "id": "m-fast", "caps": ["chat", "tools", "vision"], "context": 8192,
             "quality": 0.5, "speed": 0.9, "ram_gb": 3},
    "big": {"runtime": "stub", "id": "m-big", "caps": ["chat", "tools", "coding", "vision"], "context": 32768,
            "quality": 0.8, "speed": 0.5, "ram_gb": 8},
    "think": {"runtime": "stub", "id": "m-think", "caps": ["chat", "coding", "reasoning"], "context": 32768,
              "quality": 0.9, "speed": 0.2, "ram_gb": 8},
    "embed": {"runtime": "stub", "id": "m-embed", "caps": ["embedding"], "context": 2048},
}


def make(tmp_path, monkeypatch, adapter=None, **overrides):
    """A fully assembled NACH on a stub runtime, isolated under tmp_path."""
    monkeypatch.setenv("NACH_HOME", str(tmp_path))
    monkeypatch.setattr("nach.models.free_ram_gb", lambda: 64.0)
    cfg = {"runtimes": {}, "models": MODELS, "intent": {"classifier": "heuristic"},
           "memory": {"capture": False, "query_instruction": "", "min_similarity": 0.3},
           "obsidian": {"vault": str(tmp_path / "vault")},
           "permissions": {"fs": {"roots": ["~", str(tmp_path)]}},
           "proactivity": {"banners": False},
           "router": {"policy": {"reasoning": {"prefer": ["think"], "require": ["reasoning"]},
                                 "conversation": {"prefer": ["fast"]}}}}
    from nach.config import merge
    core, parts = build(merge(cfg, overrides))
    # config deep-merges, so wipe default models/runtimes that the stub doesn't know about
    core.models.specs = {k: v for k, v in core.models.specs.items() if k in MODELS or k in overrides.get("models", {})}
    adapter = adapter or StubAdapter()
    core.models.adapters = {"stub": adapter}
    asyncio.run(core.models.refresh())
    return core, parts, adapter


@pytest.fixture
def nach(tmp_path, monkeypatch):
    return lambda **kw: make(tmp_path, monkeypatch, **kw)


def run(coro):
    return asyncio.run(coro)


__all__ = ["StubAdapter", "ModelError", "run"]
