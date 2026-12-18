"""Shared contract every built-in adapter must honour (docs/design.md §8, §9)."""

import importlib
from pathlib import Path

import pytest

from wavedev.core.chats import Chat, Launch

HARNESSES = ["claude", "codex", "omp"]
FRONTENDS = ["tmux", "tern", "none"]


def harness(name):
    return importlib.import_module(f"wavedev.adapters.harness.{name}")


def frontend(name):
    return importlib.import_module(f"wavedev.adapters.frontend.{name}")


@pytest.fixture
def chat(tmp_path):
    return Chat(id="01-a", role="impl", guide="01", phase="impl", profile="default", settings={},
                model="m", session=None, cwd=tmp_path, add_dirs=[], tools=["report", "done"],
                mcp_argv=["wavedev", "mcp"], hook_argv=["wavedev", "hook", "x"], wave=tmp_path)


@pytest.mark.parametrize("name", HARNESSES)
def test_harness_contract(name, chat):
    adapter = harness(name)
    assert adapter.NAME == name
    assert adapter.CAPS <= {
        "preset_session", "ask", "plan_mode", "question_forms", "plan_capture", "mcp", "busy_prompt", "revise_plan",
    }
    if "preset_session" in adapter.CAPS:
        chat.session = "00000000-0000-0000-0000-000000000000"
    launched = adapter.launch(chat, "start", "hello")
    assert isinstance(launched, Launch) and all(isinstance(arg, str) for arg in launched.argv)
    chat.session = None
    with pytest.raises(ValueError):
        adapter.launch(chat, "resume", None)
    chat.session = "00000000-0000-0000-0000-000000000000"
    chat.transcript_path = str(chat.wave / "session.jsonl")
    Path(chat.transcript_path).write_text("{}\n", encoding="utf-8")
    if "ask" in adapter.CAPS:
        asked = adapter.launch(chat, "ask", "q")
        assert isinstance(asked, Launch) and all(isinstance(arg, str) for arg in asked.argv)
    else:
        with pytest.raises(ValueError):
            adapter.launch(chat, "ask", "q")
    assert adapter.translate("NoSuchNative", {}, chat) == []
    assert adapter.own_session({}) is None
    keys = adapter.dismiss_keys()
    assert keys and all(isinstance(key, str) for key in keys)
    found = adapter.transcript(chat, None)
    assert found is None or isinstance(found, Path)


@pytest.mark.parametrize("name", FRONTENDS)
def test_frontend_contract(name):
    adapter = frontend(name)
    assert adapter.NAME == name
    assert adapter.CAPS <= {"type", "respawn", "status", "layout", "focus"}
    required = {"open", "alive", "capture", "close", "own_handle", "same_pane", "current_session"}
    for cap, functions in {
        "type": {"type_text", "keys"},
        "respawn": {"respawn"},
        "status": {"status"},
        "layout": {"layout"},
        "focus": {"focus"},
    }.items():
        if cap in adapter.CAPS:
            required |= functions
    assert all(callable(getattr(adapter, fn, None)) for fn in required)
    # Outside any pane of this frontend, a process owns no handle.
    assert adapter.own_handle({}, 0) is None or name == "none"
    assert not adapter.same_pane("unknown", {})
    assert adapter.current_session({}) is None
