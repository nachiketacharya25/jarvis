import json
import shutil
import subprocess
import time

import pytest
from conftest import StubAdapter, run

from nach.perception import Observation
from nach.tools.builtin import perception as P
from nach.types import Request
from nach.verify import ToolFailure

PNG = bytes.fromhex("89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000d49444154789c636060"
                    "60f80f0001040100c7a0a8d30000000049454e44ae426082")


def vision(reply: dict):
    def r(messages, tools, schema):
        return json.dumps(reply) if schema else "ok"
    return r


def setup(nach, reply, tmp_path):
    core, parts, _ = nach(adapter=StubAdapter(replies={"m-fast": vision(reply), "m-big": vision(reply)}))
    img = tmp_path / "pic.png"
    img.write_bytes(PNG)
    return core, parts, img


OK = {"summary": "A terminal showing a failing pytest run in the Tidepool repo.", "text_seen": "FAILED test_auth.py",
      "entities": ["pytest", "Tidepool"], "sensitive": False, "sensitive_kind": "", "confidence": 0.9}
SECRET = {**OK, "summary": "A bank statement with account numbers.", "sensitive": True, "sensitive_kind": "financial"}


def test_analyze_structured_and_recorded(nach, tmp_path):
    core, parts, img = setup(nach, OK, tmp_path)
    o = run(core.perception.analyze(img, source="image"))
    assert o.text_seen == "FAILED test_auth.py" and o.confidence == 0.9 and o.privacy == "normal"
    ev = parts["trace"].recent(5, "perception.observation")[-1]["payload"]
    assert ev["kind"] == "image" and "text_seen" not in ev                  # summaries, never raw text dumps


def test_sensitive_user_file_kept_but_record_redacted(nach, tmp_path):
    core, parts, img = setup(nach, SECRET, tmp_path)
    o = run(core.perception.analyze(img, source="image", owned=False))
    assert img.exists()                                                     # never delete a file the user pointed at
    assert o.privacy == "sensitive" and "account numbers" in o.summary      # the asker gets the answer
    rec = core.perception.recent()[-1]
    assert rec.summary.startswith("Sensitive content") and rec.text_seen == "" and rec.path == ""


def test_sensitive_own_capture_deleted(nach, tmp_path):
    core, _, img = setup(nach, SECRET, tmp_path)
    o = run(core.perception.analyze(img, source="screen", owned=True))
    assert not img.exists() and o.path == ""


def test_denylisted_app_blocks_capture(nach, tmp_path, monkeypatch):
    core, parts, _ = setup(nach, OK, tmp_path)

    async def front():
        return "1Password"

    async def never(*a, **k):
        raise AssertionError("screen must not be captured")
    monkeypatch.setattr(core.perception, "frontmost", front)
    monkeypatch.setattr(P, "_run", never)
    r = run(P.screen_describe.tool.run({}, core._tool_ctx(Request(text="x"))))
    assert r["privacy"] == "blocked" and "not captured" in r["summary"]


def test_screen_context_only_when_referenced(nach, tmp_path):
    core, parts, _ = setup(nach, OK, tmp_path)
    stub = core.models.adapters["stub"]
    core.perception.recent_obs.append(Observation(source="screen", summary="pytest failing in Tidepool",
                                                  text_seen="FAILED test_auth.py", confidence=0.9, app="Terminal"))
    run(core.run(Request(text="what's this error on my screen?")))
    assert "FAILED test_auth.py" in stub.calls[-1][1][-1].content
    run(core.run(Request(text="what's two plus two?")))
    assert "pytest failing" not in stub.calls[-1][1][-1].content
    core.perception.recent_obs[-1].ts = time.time() - 600                   # stale observations don't count
    run(core.run(Request(text="what's this error on my screen?")))
    assert "pytest failing" not in stub.calls[-1][1][-1].content


@pytest.mark.skipif(not shutil.which("textutil"), reason="macOS textutil")
def test_document_extraction(tmp_path):
    txt = tmp_path / "n.txt"
    txt.write_text("Decision: move to Postgres 17.\n")
    subprocess.run(["textutil", "-convert", "docx", str(txt), "-output", str(tmp_path / "n.docx")], check=True)
    text, _ = P.extract_text(tmp_path / "n.docx")
    assert "Postgres 17" in text
    assert "Postgres 17" in P.extract_text(txt)[0]
    with pytest.raises(ToolFailure):
        P.extract_text(tmp_path / "x.xyz")


def test_pdf_text_layer(tmp_path):
    pytest.importorskip("playwright")
    import asyncio

    from playwright.async_api import async_playwright

    async def make():
        async with async_playwright() as p:
            b = await p.chromium.launch()
            pg = await b.new_page()
            await pg.set_content("<h1>Invoice 4471</h1><p>Total due: 2,349</p>")
            await pg.pdf(path=str(tmp_path / "i.pdf"))
            await b.close()
    try:
        asyncio.run(make())
    except Exception as e:
        pytest.skip(f"chromium unavailable: {e}")
    text, pages = P.extract_text(tmp_path / "i.pdf")
    assert pages == 1 and "Invoice 4471" in text and "2,349" in text


def test_camera_is_level_3_and_system_state(nach, tmp_path):
    core, parts, _ = setup(nach, OK, tmp_path)
    assert parts["tools"].get("camera_capture").risk == 3
    if shutil.which("lsappinfo"):
        s = run(core.perception.system_state())
        assert {"frontmost_app", "running_apps", "battery", "disk_free"} <= set(s)


def test_core_looks_before_answering_about_the_screen(nach, tmp_path):
    core, parts, _ = setup(nach, OK, tmp_path)
    stub = core.models.adapters["stub"]
    looked = []

    async def fake_look(args, ctx):
        looked.append(args)
        return {"summary": "Terminal with a failing pytest run", "text_seen": "FAILED test_auth.py", "entities": [],
                "confidence": 0.9, "privacy": "normal", "app": "Terminal", "image": ""}
    parts["tools"].tools["screen_describe"].run = fake_look
    parts["tools"].tools["screen_describe"].verify = None
    r = run(core.run(Request(text="what's on my screen right now?")))
    assert looked and "FAILED test_auth.py" in stub.calls[-1][1][-1].content
    assert any(e["type"] == "tool.result" and e["payload"]["tool"] == "screen_describe"
               for e in parts["trace"].for_request(r.request_id))
    assert parts["permissions"].audit_log(1)[0]["tool"] == "screen_describe"        # went through the permission layer
