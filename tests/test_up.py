import json
import os
import subprocess
import sys
import tomllib
from pathlib import Path
from threading import Thread

import pytest

from wavedev import cli
from wavedev.core import WavedevError, chats, store


@pytest.mark.parametrize("manual", [False, True])
def test_adopt_detects_session_and_resumes(wave, monkeypatch, capsys, fake_frontend, manual):
    fresh = wave.parent / "adopted"
    repo = wave.parent / "repo"
    (wave.parent / "wavedev.toml").write_text((wave / ".wavedev/config.toml").read_text())
    monkeypatch.setenv("WAVEDEV_CHATS__DEFAULT__INCLUDE", '["adoption instructions"]')
    monkeypatch.setenv("FAKE_SESSION", "existing")
    if manual:
        monkeypatch.setenv("WAVEDEV_FRONTEND", "none")
    assert cli.main(["up", str(fresh), "--repo", str(repo), "--no-handoff"]) == 0
    assert ("wavedev open planner" if manual else "wavedev enter") in capsys.readouterr().out
    record = chats.read(fresh, "planner")
    assert (record["role"], record["session"], record["status"], record["harness"], record["cwd"]) == (
        "planner", "existing", "idle", "fake", str(repo))
    assert (repo / ".git/wavedev").read_text().strip() == str(fresh)
    assert not any(e["name"] == "chat.started" for e in store.read_jsonl(fresh / ".wavedev/events.jsonl"))
    if manual:
        script = Path(chats.open_argv(fresh, "planner")[1]).read_text()
    else:
        assert cli.main(["enter", "--wave", str(fresh)]) == 0
        assert capsys.readouterr().out.splitlines() == ["planner", "manager"]
        frontend = fake_frontend()
        assert [(p["chat"], p["session"]) for p in frontend["panes"].values()] == [
            ("planner", "wave-adopted"), ("manager", "wave-adopted")]
        planner = frontend["panes"][frontend["focused"][-1]]
        assert planner["chat"] == "planner"
        script = Path(planner["argv"][1]).read_text()
    assert "resume planner --prompt" in script and "adoption instructions" in script
    assert cli.main(["up", str(fresh), "--session", "different", "--no-handoff"]) == 1
    assert chats.read(fresh, "planner")["session"] == "existing"


@pytest.mark.parametrize("entered", [False, True])
def test_handoff_waits_for_exit_and_enters_once(wave, fake_frontend, entered):
    chats.adopt(wave, ("fake", "existing"))
    if entered:
        chats.enter(wave)
    with subprocess.Popen([sys.executable, "-c", "import time; time.sleep(0.1)"]) as child:
        assert not chats.run_handoff(wave, child.pid, timeout=0.001)
        assert bool(chats.handle(wave, "planner")) == entered
        # Reap the child as its real parent would; a zombie still answers kill(pid, 0).
        reaper = Thread(target=child.wait)
        reaper.start()
        assert chats.run_handoff(wave, child.pid, timeout=3, poll=0.01)
        reaper.join()
    frontend = fake_frontend()
    assert [(p["chat"], p["session"]) for p in frontend["panes"].values()] == [
        ("planner", "wave-wave"), ("manager", "wave-wave")]
    assert frontend["focused"][-1] == chats.handle(wave, "planner")


def test_find_harness_pid_and_detect_pid_reuse(wave):
    chats.adopt(wave, ("fake", "existing"))
    with subprocess.Popen(["cat"], stdin=subprocess.PIPE) as child:
        assert chats.find_harness_pid("cat", child.pid) == child.pid
        stamp = chats._pid_start(child.pid)
        assert stamp
        assert not chats.run_handoff(wave, child.pid, start=stamp, timeout=0.01)
        assert chats.run_handoff(wave, child.pid, start="previous occupant", timeout=0.01)
        assert child.poll() is None
    assert chats.handle(wave, "planner")


@pytest.mark.parametrize("options", [
    {"pid": -1}, {"pid": 0}, {"pid": 1}, {"timeout": float("inf")}, {"timeout": 3601},
    {"timeout": 0}, {"poll": 0}, {"poll": float("nan")},
])
def test_handoff_rejects_invalid_process_and_deadlines(wave, options):
    with pytest.raises(WavedevError, match="handoff"):
        chats.run_handoff(wave, **({"pid": os.getpid()} | options))


def test_up_preserves_existing_current_session_config_and_manager_hint(wave, monkeypatch, capsys, fake_frontend):
    fresh = wave.parent / "fresh"
    config = fresh / ".wavedev/config.toml"
    config.parent.mkdir(parents=True)
    original = 'session = "current"\n' + (wave / ".wavedev/config.toml").read_text()
    config.write_text(original)
    monkeypatch.setenv("FAKE_SESSION", "existing")
    monkeypatch.setenv("FAKE_SESSION_NAME", "before")
    assert cli.main(["up", str(fresh), "--repo", str(wave.parent / "repo"), "--no-manager", "--no-handoff"]) == 0
    assert capsys.readouterr().out.strip() == "wavedev enter --no-manager"
    assert config.read_text() == original
    monkeypatch.setenv("FAKE_SESSION_NAME", "after")
    assert cli.main(["enter", "--wave", str(fresh), "--no-manager"]) == 0
    pane, = fake_frontend()["panes"].values()
    assert pane["session"] == "after"


def test_up_pins_current_session_until_enter(wave, monkeypatch, fake_frontend):
    fresh = wave.parent / "fresh"
    (wave.parent / "wavedev.toml").write_text('session = "current"\n' + (wave / ".wavedev/config.toml").read_text())
    monkeypatch.setenv("FAKE_SESSION_NAME", "original")
    monkeypatch.setenv("FAKE_SESSION", "existing")
    assert cli.main(["up", str(fresh), "--repo", str(wave.parent / "repo"), "--no-handoff"]) == 0
    assert tomllib.loads((fresh / ".wavedev/config.toml").read_text())["session"] == "original"
    monkeypatch.setenv("FAKE_SESSION_NAME", "different")
    assert cli.main(["enter", "--wave", str(fresh), "--no-manager"]) == 0
    pane, = fake_frontend()["panes"].values()
    assert (pane["session"], pane["chat"]) == ("original", "planner")


def test_up_uses_waves_dir_and_selected_planner_profile(wave, monkeypatch, capsys):
    repo = wave.parent / "repo"
    monkeypatch.chdir(repo)
    monkeypatch.setenv("WAVEDEV_WAVES_DIR", "waves")
    (repo / "wavedev.toml").write_text(
        (wave / ".wavedev/config.toml").read_text()
        + '[profiles.default.roles]\nplanner = "missing"\n[profiles.light.roles]\nplanner = "cheap"\n'
    )
    args = ["up", "auth", "--profile", "light", "--harness", "fake", "--session", "existing", "--no-handoff"]
    assert cli.main(args) == 0
    fresh = repo / "waves/auth"
    assert tomllib.loads((fresh / ".wavedev/config.toml").read_text()) == {"profile": "light"}
    record = chats.read(fresh, "planner")
    assert (record["session"], record["profile"]) == ("existing", "cheap")
    assert cli.main(args) == 1
    assert "--profile" in capsys.readouterr().err


def test_adopt_requires_session_or_explicit_flags(wave, monkeypatch):
    for var in ("FAKE_SESSION", "CLAUDE_CODE_SESSION_ID", "PI_SESSION_ID", "CODEX_THREAD_ID"):
        monkeypatch.delenv(var, raising=False)
    assert cli.main(["up", str(wave), "--no-handoff"]) == 1
    assert store.read_json(wave / ".wavedev/wave.json")["planner"] is None
    args = ["up", str(wave), "--harness", "claude", "--session", "from-user", "--no-handoff"]
    assert cli.main(args) == 1
    with (wave / ".wavedev/config.toml").open("a") as f:
        f.write('[chats.anthropic]\nharness = "claude"\nmodel = "sonnet"\n')
    assert cli.main(args) == 0
    record = chats.read(wave, "planner")
    assert (record["session"], record["harness"], record["profile"], record["model"]) == (
        "from-user", "claude", "anthropic", "sonnet")


def test_chat_tool_bridge_enforces_caller(wave, monkeypatch, capsys):
    (wave / "01_task.md").touch()
    worker, = chats.start_guides(wave, ["1"], by=None)
    monkeypatch.setenv("WAVEDEV_WAVE", str(wave))
    monkeypatch.setenv("WAVEDEV_CHAT", worker)
    assert cli.main(["tool", "--list"]) == 0
    assert {schema["name"] for schema in json.loads(capsys.readouterr().out)} == {"report", "done"}
    for name, args, expected in [("report", {"text": "## Summary\nWorked\n## Checks\nTested"}, True),
                                 ("status", {}, False), ("report", [], False)]:
        proc = subprocess.run([sys.executable, "-m", "wavedev", "tool", name, "--json"],
                              input=json.dumps(args), capture_output=True, text=True, env=os.environ)
        result = json.loads(proc.stdout)
        assert (proc.returncode, result["ok"]) == (int(not expected), expected)
        assert result["text" if expected else "error"]


def test_setup_does_not_import_local_adapter(wave, monkeypatch):
    plugin = wave / "plugins/harness/claude.py"
    plugin.parent.mkdir(parents=True)
    plugin.write_text("raise AssertionError('local code ran')\n")
    monkeypatch.setenv("WAVEDEV_ADAPTERS_PATH", '["plugins"]')
    monkeypatch.chdir(wave)
    assert cli.main(["setup", "claude"]) == 1


def test_up_discovers_non_planner_harness(wave, monkeypatch):
    monkeypatch.setenv("WAVEDEV_CHATS__DEFAULT__HARNESS", "claude")
    monkeypatch.delenv("CLAUDE_CODE_SESSION_ID", raising=False)
    monkeypatch.setenv("FAKE_SESSION", "discovered")
    assert cli.main(["up", str(wave), "--no-handoff"]) == 0
    record = chats.read(wave, "planner")
    assert (record["session"], record["harness"]) == ("discovered", "fake")
