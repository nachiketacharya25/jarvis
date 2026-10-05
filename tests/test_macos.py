import asyncio
import shutil

import pytest
from conftest import run

from nach.tools import ToolContext
from nach.tools.builtin.macos import (applescript_failure, app_open, app_quit, is_running, key_script,
                                      parse_lsappinfo)
from nach.verify import Failure, ToolFailure

LSAPPINFO = ''' 1) "loginwindow" ASN:0x0-0x2002:
    bundleID="com.apple.loginwindow"
    pid = 418 token=[sess=100021] type="UIElement" flavor=3
 2) "Finder" ASN:0x0-0x1001:
    bundleID="com.apple.finder"
    pid = 812 token=[sess=100021] type="Foreground" flavor=3
 3) "Visual Studio Code" ASN:0x0-0x32032:
    pid = 9001 type="Foreground"
'''


def test_parse_lsappinfo():
    apps = parse_lsappinfo(LSAPPINFO)
    assert [(a["name"], a["type"], a["pid"]) for a in apps] == [
        ("loginwindow", "UIElement", 418), ("Finder", "Foreground", 812), ("Visual Studio Code", "Foreground", 9001)]


def test_applescript_errors_become_actionable_failures():
    f = applescript_failure("execution error: System Events got an error: osascript is not allowed assistive access. (-1719)")
    assert f.failure is Failure.PRECONDITION and "Accessibility" in str(f)
    f = applescript_failure("execution error: Not authorized to send Apple events to Music. (-1743)")
    assert f.failure is Failure.PRECONDITION and "Automation" in str(f)
    assert applescript_failure("syntax error: Expected end of line (-2741)").failure is Failure.INVALID_ARGS
    assert applescript_failure("weird").failure is Failure.TOOL_ERROR


def test_key_combos():
    assert key_script("cmd+s") == 'tell application "System Events" to keystroke "s" using {command down}'
    assert key_script("return") == 'tell application "System Events" to key code 36'
    assert "key code 126 using {shift down, option down}" in key_script("shift+alt+up")
    with pytest.raises(ToolFailure):
        key_script("hyper+x")


@pytest.mark.live
@pytest.mark.skipif(not shutil.which("lsappinfo"), reason="macOS only")
def test_calculator_round_trip(tmp_path):
    ctx = ToolContext(request_id="r", session_id="s", channel="cli", cfg={}, home=tmp_path, workspace=tmp_path)

    async def go():
        was_running = await is_running("Calculator")
        r = await app_open.tool.run({"target": "Calculator"}, ctx)
        v = await app_open.tool.verify({"target": "Calculator"}, r, ctx)
        assert v.ok, v.evidence
        if not was_running:
            await app_quit.tool.run({"app": "Calculator"}, ctx)
            q = await app_quit.tool.verify({"app": "Calculator"}, {}, ctx)
            assert q.ok, q.evidence
    run(go())
