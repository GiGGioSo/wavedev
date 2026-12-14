import json
import os
import subprocess
import sys
import tomllib
from pathlib import Path

from wavedev import cli
from wavedev.core import chats, store


def test_adopt_detects_session_and_resumes(wave, monkeypatch, capsys):
    fresh = wave.parent / "adopted"
    repo = wave.parent / "repo"
    (wave.parent / "wavedev.toml").write_text((wave / ".wavedev/config.toml").read_text())
    monkeypatch.setenv("WAVEDEV_CHATS__DEFAULT__INCLUDE", '["adoption instructions"]')
    monkeypatch.setenv("FAKE_SESSION", "existing")
    assert cli.main(["up", str(fresh), "--repo", str(repo)]) == 0
    assert "wavedev open planner" in capsys.readouterr().out
    record = chats.read(fresh, "planner")
    assert (record["role"], record["session"], record["status"], record["harness"], record["cwd"]) == (
        "planner", "existing", "idle", "fake", str(repo))
    assert (repo / ".git/wavedev").read_text().strip() == str(fresh)
    assert not any(e["name"] == "chat.started" for e in store.read_jsonl(fresh / ".wavedev/events.jsonl"))
    script = Path(chats.open_argv(fresh, "planner")[1]).read_text()
    assert "resume planner --prompt" in script and "adoption instructions" in script
    assert cli.main(["up", str(fresh), "--session", "different"]) == 1
    assert chats.read(fresh, "planner")["session"] == "existing"


def test_up_uses_waves_dir_and_selected_planner_profile(wave, monkeypatch, capsys):
    repo = wave.parent / "repo"
    monkeypatch.chdir(repo)
    monkeypatch.setenv("WAVEDEV_WAVES_DIR", "waves")
    (repo / "wavedev.toml").write_text(
        (wave / ".wavedev/config.toml").read_text()
        + '[profiles.default.roles]\nplanner = "missing"\n[profiles.light.roles]\nplanner = "cheap"\n'
    )
    args = ["up", "auth", "--profile", "light", "--harness", "fake", "--session", "existing"]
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
    assert cli.main(["up", str(wave)]) == 1
    assert store.read_json(wave / ".wavedev/wave.json")["planner"] is None
    args = ["up", str(wave), "--harness", "claude", "--session", "from-user"]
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
    assert cli.main(["up", str(wave)]) == 0
    record = chats.read(wave, "planner")
    assert (record["session"], record["harness"]) == ("discovered", "fake")
