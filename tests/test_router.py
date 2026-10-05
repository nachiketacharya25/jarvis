import pytest

from nach.models import ModelError
from nach.types import Cap, Intent, TaskKind


def intent(kind=TaskKind.CONVERSATION, c=0.1):
    return Intent(kind=kind, complexity=c)


def test_simple_chat_goes_fast(nach):
    core, *_ = nach()
    r = core.router.route(intent(c=0.05))
    assert r.candidates[0] == "fast"
    assert "embed" not in r.candidates                 # embedding-only model can't chat


def test_complex_task_prefers_quality(nach):
    core, *_ = nach()
    r = core.router.route(intent(TaskKind.TOOL_USE, c=0.9))
    assert r.candidates[0] == "big"
    assert set(r.candidates) == {"big", "fast"}       # think lacks tools


def test_vision_requires_vision_cap(nach):
    core, *_ = nach()
    r = core.router.route(intent(TaskKind.VISION, c=0.5))
    assert "think" not in r.candidates and r.candidates


def test_reasoning_policy_and_relaxation(nach):
    core, *_ = nach()
    r = core.router.route(intent(TaskKind.REASONING, c=0.7))
    assert r.candidates[0] == "think" and set(r.candidates[1:]) == {"big", "fast"}   # require ranks, others fall back
    core.models.mark_failed("think")
    r = core.router.route(intent(TaskKind.REASONING, c=0.7))
    assert "think" not in r.candidates and r.candidates[0] == "big"
    assert "relaxed" in r.reason and "think:unavailable" in r.reason


def test_context_limit_excludes_small_window(nach):
    core, *_ = nach()
    r = core.router.route(intent(c=0.1), est_tokens=20000)
    assert "fast" not in r.candidates


def test_low_ram_excludes_big_then_degrades(nach, monkeypatch):
    core, *_ = nach()
    monkeypatch.setattr("nach.models.free_ram_gb", lambda: 6.0)
    r = core.router.route(intent(TaskKind.TOOL_USE, c=0.9))
    assert r.candidates == ["fast"] and "RAM excluded" in r.reason
    monkeypatch.setattr("nach.models.free_ram_gb", lambda: 1.0)
    r = core.router.route(intent(TaskKind.TOOL_USE, c=0.9))
    assert r.candidates == ["fast"] and "low RAM" in r.reason


def test_resident_model_counts_as_reclaimable(nach, monkeypatch):
    core, *_ = nach()
    monkeypatch.setattr("nach.models.free_ram_gb", lambda: 4.0)
    core.models.loaded["stub"] = {"m-fast": 5.0}       # runtime will evict it to load big
    assert core.models.fits("big", 1.0)


def test_nothing_available_raises(nach):
    core, *_ = nach()
    for k in list(core.models.specs):
        core.models.mark_failed(k)
    with pytest.raises(ModelError):
        core.router.route(intent())


def test_extra_needs(nach):
    core, *_ = nach()
    r = core.router.route(intent(c=0.2), needs={Cap.CODING})
    assert set(r.candidates) == {"big", "think"}


def test_resident_model_wins_near_ties(nach):
    core, *_ = nach()
    i = intent(TaskKind.TOOL_USE, c=0.5)             # fast 0.52 vs big 0.55: a near-tie
    cold = core.router.route(i)
    other = [k for k in ("fast", "big") if k != cold.candidates[0]][0]
    core.models.loaded["stub"] = {core.models.specs[other].id: 5.0}
    assert core.router.route(i).candidates[0] == other
