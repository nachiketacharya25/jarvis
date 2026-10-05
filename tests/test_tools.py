import shutil
import subprocess
from pathlib import Path

import pytest
from conftest import bow, run

from nach.permissions import (DenyConfirmer, Permissions, ScriptedConfirmer, SecretAccess, Secrets)
from nach.tools import ToolContext, Tools, validate


def ctx(tmp_path, channel="cli", vault=None, session="s1", rid="r1"):
    return ToolContext(request_id=rid, session_id=session, channel=channel, cfg={}, home=tmp_path,
                       workspace=tmp_path / "workspace", vault=vault)


# ------------------------------------------------------------------ registry
def test_builtin_discovery_is_valid():
    t = Tools({"tools": {"plugin_dir": "/nonexistent"}}).discover()
    assert {"fs_read", "fs_write", "web_fetch", "memory_search", "vault_write_note", "time_now"} <= set(t.tools)
    assert t.invalid == []
    for tool in t.tools.values():
        assert tool.schema()["function"]["parameters"]["type"] == "object"


def test_plugins_valid_invalid_and_broken(tmp_path):
    d = tmp_path / "plugins"
    d.mkdir()
    (d / "good.py").write_text(
        "from nach.tools import tool\n"
        "@tool('greet', 'Say hi.', {'type':'object','properties':{'who':{'type':'string'}},'required':['who']}, risk=0)\n"
        "async def greet(args, ctx):\n    return 'hi ' + args['who']\n"
        "@tool('Bad.Name', 'x', {'type':'object'})\n"
        "async def bad(args, ctx):\n    return 1\n")
    (d / "broken.py").write_text("this is not python(")
    t = Tools({"tools": {"plugin_dir": str(d)}}).discover()
    assert t.get("greet").source == "plugin:good.py"
    assert {src for src, _ in t.invalid} == {"plugin:good.py:Bad.Name", "plugin:broken.py"}


def test_argument_validation():
    schema = {"type": "object", "required": ["path"], "properties": {
        "path": {"type": "string"}, "n": {"type": "integer"}, "mode": {"type": "string", "enum": ["a", "b"]},
        "tags": {"type": "array", "items": {"type": "string"}}}}
    assert validate(schema, {"path": "x", "n": 3, "mode": "a", "tags": ["t"]}) == []
    errs = validate(schema, {"n": True, "mode": "z", "tags": [1]})
    assert any("path: required" in e for e in errs) and any("expected integer" in e for e in errs)
    assert any("one of" in e for e in errs) and any("tags[0]" in e for e in errs)


def test_relevance_selection_keeps_always_on():
    t = Tools({"tools": {"plugin_dir": "/nonexistent", "top_k": 4}}).discover()

    async def embed(texts):
        return [bow(x) for x in texts]
    chosen = run(t.select("fetch this web page url", list(t.tools.values()), embed=embed))
    names = [c.name for c in chosen]
    assert len(names) == 4 and {"memory_search", "time_now"} <= set(names) and "web_fetch" in names


# ------------------------------------------------------------------ filesystem path policy
def test_fs_risk_levels(tmp_path):
    t = Tools({"tools": {"plugin_dir": "/nonexistent"}}).discover()
    c = ctx(tmp_path)
    (tmp_path / "workspace").mkdir()
    existing = tmp_path / "workspace" / "old.txt"
    existing.write_text("x")
    rd, wr = t.get("fs_read"), t.get("fs_write")
    assert rd.level({"path": "~/.ssh/config"}, c)[0] == 5
    assert rd.level({"path": "~/project/.env"}, c)[0] == 5
    assert rd.level({"path": "/etc/hosts"}, c)[0] == 3                 # outside home
    assert rd.level({"path": "~/Documents/x.txt"}, c)[0] == 0
    assert wr.level({"path": str(tmp_path / "workspace/new.txt"), "content": ""}, c)[0] == 2
    assert wr.level({"path": str(existing), "content": ""}, c)[0] == 3          # overwrite
    assert wr.level({"path": "~/Desktop/new-file.txt", "content": ""}, c)[0] == 3  # outside workspace


# ------------------------------------------------------------------ permissions
def perms(nach, confirmer=None, **cfg):
    core, parts, _ = nach(permissions=cfg) if cfg else nach()
    p = parts["permissions"]
    p.confirmer = confirmer or DenyConfirmer()
    return p, parts


def test_levels_and_confirmation(nach, tmp_path):
    conf = ScriptedConfirmer(["once", "deny", "session"])
    p, parts = perms(nach, conf)
    t = parts["tools"]
    c = ctx(tmp_path)
    assert run(p.authorize(t.get("time_now"), {}, c)).by == "policy"
    trash = t.get("fs_trash")                                            # level 3
    assert run(p.authorize(trash, {"path": str(tmp_path / "a")}, c)).allow          # once
    assert not run(p.authorize(trash, {"path": str(tmp_path / "a")}, c)).allow      # deny
    assert run(p.authorize(trash, {"path": str(tmp_path / "a")}, c)).by == "user"   # session
    d = run(p.authorize(trash, {"path": str(tmp_path / "b")}, c))
    assert d.allow and d.by == "session" and len(conf.asked) == 3                    # no 4th prompt
    d = run(p.authorize(trash, {"path": str(tmp_path / "b")}, ctx(tmp_path, session="other")))
    assert not d.allow and len(conf.asked) == 4                          # session grant doesn't leak


def test_level5_and_overrides(nach, tmp_path):
    conf = ScriptedConfirmer(default="once")
    p, parts = perms(nach, conf, overrides={"web_fetch": 3, "fs_read": 0})
    t = parts["tools"]
    c = ctx(tmp_path)
    d = run(p.authorize(t.get("fs_read"), {"path": "~/.ssh/id_ed25519"}, c))
    assert not d.allow and d.level == 5 and conf.asked == []           # override can't unlock 5; never even asks
    assert run(p.authorize(t.get("web_fetch"), {"url": "https://example.com"}, c)).by == "user"
    p.cfg["allow_level5"] = ["fs_read"]
    d = run(p.authorize(t.get("fs_read"), {"path": "~/.ssh/id_ed25519"}, c))
    assert d.allow and d.by == "user" and conf.asked[-1].level == 5    # allowlisted: still asked


def test_noninteractive_and_plan_grants(nach, tmp_path):
    conf = ScriptedConfirmer(default="once")
    p, parts = perms(nach, conf)
    trash = parts["tools"].get("fs_trash")
    sched = ctx(tmp_path, channel="schedule", rid="job1")
    assert not run(p.authorize(trash, {"path": str(tmp_path / "x")}, sched)).allow and conf.asked == []
    assert not run(p.authorize(parts["tools"].get("fs_write"), {"path": str(tmp_path / "workspace/n.txt"),
                                                               "content": ""}, sched)).allow   # L2 > noninteractive auto 1
    p.plan_grants["job1"] = {"fs_trash"}
    assert run(p.authorize(trash, {"path": str(tmp_path / "x")}, sched)).by == "plan"


def test_audit_is_redacted_and_append_only(nach, tmp_path):
    p, parts = perms(nach)
    run(p.authorize(parts["tools"].get("fs_trash"), {"path": "/tmp/x", "api_key": "sk-abcdefghijklmnopqrstuvwx"},
                    ctx(tmp_path)))
    row = p.audit_log(1)[0]
    assert row["decision"] == "deny" and "sk-abc" not in row["args"] and "[redacted]" in row["args"]
    import sqlite3
    with pytest.raises(sqlite3.DatabaseError):
        p.db.execute("DELETE FROM audit")
    with pytest.raises(sqlite3.DatabaseError):
        p.db.execute("UPDATE audit SET decision='allow'")


def test_secret_scoping():
    access = SecretAccess(None, ("allowed_key",), "weather")
    with pytest.raises(PermissionError):
        access.get("someone_elses_token")
    with pytest.raises(LookupError):
        access.get("allowed_key")


@pytest.mark.skipif(not shutil.which("security"), reason="macOS Keychain not available")
def test_keychain_roundtrip(nach):
    _, parts, _ = nach()
    s = Secrets(parts["db"], service="nach-test")
    value = 'tök "en" \\ with spaces'
    try:
        s.set("probe", value)
        assert s.get("probe") == value and "probe" in s.names()
        ps = subprocess.run(["ps", "-axo", "args"], capture_output=True, text=True).stdout
        assert "tök" not in ps
    finally:
        s.delete("probe")
    assert s.get("probe") is None
