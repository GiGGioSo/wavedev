import json
import os
import shlex
import subprocess
import sys
import tomllib

import pytest

from wavedev.adapters.harness import codex
from wavedev.core import WavedevError
from wavedev.core.chats import Chat


@pytest.fixture
def chat(tmp_path):
    return Chat(id="01-a", role="plan", guide="01", phase="plan", profile="default", settings={},
                model="gpt-5.6-luna:low", session=None, cwd=tmp_path, add_dirs=["/a b", "/c"],
                tools=["report"], mcp_argv=['/env "☀"/python', "-P", "-m", "wavedev", "mcp", "--wave", "/a b"],
                hook_argv=[], wave=tmp_path)


@pytest.mark.parametrize("mode", ["start", "resume"])
def test_launch(chat, mode):
    if mode == "resume":
        chat.session = "01a2553b-b248-7910-8dfc-4137407b0235"
        chat.settings["question_forms"] = False
    chat.settings["config"] = {"mcp_servers": {"wavedev": {"command": "other", "args": ["bad"],
                                                         "env": {"FOO": "bar"}}},
                               "model_reasoning_effort": "high", "features": {"nested-key": True}}
    if mode == "resume":
        chat.settings["config"]["tools"] = {"experimental_request_user_input": {"enabled": True}}
    argv = codex.launch(chat, mode, "--not-a-flag").argv
    assert argv[:3] == (["codex", "resume", chat.session] if mode == "resume" else ["codex", "--no-daemon", "-m"])
    assert argv[argv.index("-m") + 1] == "gpt-5.6-luna"
    assert [argv[i + 1] for i, flag in enumerate(argv) if flag == "--add-dir"] == chat.add_dirs
    assert argv[-2:] == ["--", "--not-a-flag"]
    opts = tomllib.loads("\n".join(argv[i + 1] for i, flag in enumerate(argv) if flag == "-c"))
    assert opts["model_reasoning_effort"] == "low"
    assert opts["mcp_servers"]["wavedev"] == {"command": chat.mcp_argv[0], "args": chat.mcp_argv[1:], "tool_timeout_sec": 3600}
    assert opts["features"] == {"nested-key": True}
    if mode == "resume":
        assert opts["tools"]["experimental_request_user_input"] == {"enabled": False}
    else:
        assert "tools" not in opts


def test_ask(chat):
    chat.session = "original-session"
    chat.settings["config"] = {"sandbox_mode": "danger-full-access", "approval_policy": "on-request",
                               "mcp_servers": {"other": {"command": "external"}}, "features": {"nested-key": True}}
    argv = codex.launch(chat, "ask", "--question").argv
    assert argv[:7] == ["codex", "exec", "fork", "--ephemeral", "--ignore-user-config", "--disable", "apps"]
    assert "--add-dir" not in argv and argv[-3:] == ["--", chat.session, "--question"]
    opts = tomllib.loads("\n".join(argv[i + 1] for i, flag in enumerate(argv) if flag == "-c"))
    assert opts["sandbox_mode"] == "read-only" and opts["approval_policy"] == "never"
    assert "mcp_servers" not in opts and opts["features"] == {"nested-key": True}
    assert opts["model_reasoning_effort"] == "low"


def test_missing_session(chat):
    with pytest.raises(ValueError):
        codex.launch(chat, "resume", None)
    with pytest.raises(WavedevError):
        codex.launch(chat, "ask", "question")


@pytest.mark.parametrize("config", [False, {"mcp_servers.wavedev": {}}, {"features": {"bad=key": 1}}])
def test_invalid_config(chat, config):
    chat.settings["config"] = config
    with pytest.raises(WavedevError):
        codex.launch(chat, "start", None)


def test_setup_preserves_user_hooks_and_skips_unmanaged_processes(tmp_path, monkeypatch):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    path = tmp_path / "hooks.json"
    foreign = {"hooks": [{"type": "command", "command": "user-notify"}]}
    path.write_text(json.dumps({"description": "mine", "hooks": {"Stop": [foreign], "PreCompact": [foreign]}}))
    # Run setup from two interpreter paths, like reinstalling wavedev in another venv.
    for dirname in ("old venv", "new venv"):
        interpreter = tmp_path / dirname / "python"
        interpreter.parent.mkdir()
        interpreter.symlink_to(sys.executable)
        subprocess.run([interpreter, "-c", "from wavedev.adapters.harness.codex import setup; setup()"],
                       env={"PYTHONPATH": os.pathsep.join(sys.path),
                            "CODEX_HOME": str(tmp_path)}, check=True)
    first = path.read_bytes()
    interpreter.unlink()
    document = json.loads(first)
    assert document["description"] == "mine"
    hooks = document["hooks"]
    assert hooks.pop("PreCompact") == [foreign] and hooks["Stop"].pop(0) == foreign
    assert set(hooks) == {"SessionStart", "UserPromptSubmit", "Stop", "Interrupt", "PreToolUse", "PostToolUse", "PermissionRequest"}
    for native, (entry,) in hooks.items():
        hook, = entry["hooks"]
        command = hook["command"]
        assert shlex.split(command)[-7:] == [str(interpreter), "-I", "-m", "wavedev", "hook", "codex", native]
        # With the fake interpreter removed, this can succeed only by skipping exec.
        subprocess.run(["sh", "-c", command], env={}, check=True)
    assert "/hooks" in codex.setup()
    stable = path.read_bytes()
    codex.setup()
    assert path.read_bytes() == stable


def test_setup_does_not_replace_malformed_user_config(tmp_path, monkeypatch):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    path = tmp_path / "hooks.json"
    original = '{"hooks":{"Stop":null}}'
    path.write_text(original)
    with pytest.raises(WavedevError):
        codex.setup()
    assert path.read_text() == original


def test_stale_hook_update_leaves_concurrent_user_edits_intact(tmp_path):
    path = tmp_path / "hooks.json"
    original = b'{"hooks":{}}'
    edited = b'{"hooks":{}, "description":"added in editor"}'
    path.write_bytes(edited)
    with pytest.raises(WavedevError):
        codex._replace_hooks(path, original, {"hooks": {}})
    assert path.read_bytes() == edited


# Trimmed Codex 0.166 exec and TUI hook payloads.
@pytest.mark.parametrize(("native", "payload", "name", "data"), [
    ("SessionStart", {"session_id": "s", "source": "startup", "transcript_path": "/rollout.jsonl"},
     "chat.started", {"session": "s", "transcript_path": "/rollout.jsonl"}),
    ("UserPromptSubmit", {"prompt": "Implement the plan.", "permission_mode": "default"},
     "chat.prompt", {"prompt": "Implement the plan."}),
    ("UserPromptSubmit", {}, "chat.prompt", {}),
    ("Stop", {"last_assistant_message": "done", "permission_mode": "bypassPermissions"},
     "chat.idle", {"last_message": "done"}),
    ("Interrupt", {"turn_id": "t", "permission_mode": "default"}, "chat.idle", {}),
    ("PostToolUse", {"tool_name": "apply_patch", "tool_input": {"command":
     "*** Begin Patch\n*** Add File: a b\n+hi\n*** Update File: c\n*** Move to: d\n@@\n-x\n+y\n*** Delete File: e\n*** End Patch"},
     "tool_response": "Exit code: 0\nWall time: 0 seconds\nOutput:\nSuccess."}, "file.edited", {"paths": ["a b", "c", "d", "e"]}),
    ("PostToolUse", {"tool_name": "Bash", "tool_input": {"command": "printenv CODEX_THREAD_ID"}}, None, {}),
    ("PermissionRequest", {"tool_name": "Bash", "tool_input": {"command": "ls", "description": None}},
     "chat.waiting", {"kind": "permission", "question": "ls"}),
    ("PermissionRequest", {"tool_name": "Bash", "tool_input": {"command": "pwd", "description": "May I run pwd?"}},
     "chat.waiting", {"kind": "permission", "question": "May I run pwd?"}),
    ("PreToolUse", {"tool_name": "request_user_input", "tool_input": {"questions": [
        {"id": "style", "question": "Which?", "options": [{"label": "A"}, {"label": "B"}]}]}},
     "chat.waiting", {"kind": "form", "question": {"items": [{"q": "Which?", "options": ["A", "B"]}]}}),
    ("PostToolUse", {"tool_name": "request_user_input", "prompt": "Which?"}, "chat.prompt", {}),
    ("Unknown", {}, None, {}),
])
def test_translate(chat, native, payload, name, data):
    assert codex.translate(native, payload, chat) == ([{"name": name, "data": data}] if name else [])


def test_nested_sessions_cannot_change_parent_chat(chat):
    chat.session = "parent"
    assert codex.translate("Stop", {"session_id": "child"}, chat) == []
    assert codex.translate("Stop", {"session_id": "parent"}, chat) == [{"name": "chat.idle", "data": {}}]


def test_own_session_and_rollout_lookup(chat, tmp_path, monkeypatch):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    assert codex.own_session({}) is None
    session = "01a2553b-b248-7910-8dfc-4137407b0235"
    chat.session = codex.own_session({"CODEX_THREAD_ID": session})
    assert chat.session == session and codex.transcript(chat, None) is None
    folder = tmp_path / "sessions/2026/12/08"
    folder.mkdir(parents=True)
    (folder / "rollout-2026-12-08T11-38-25-other.jsonl").touch()
    rollout = folder / f"rollout-2026-12-08T11-38-25-{session}.jsonl"
    rollout.touch()
    assert codex.transcript(chat, None) == rollout
    other = tmp_path / "recorded-other.jsonl"
    other.touch()
    assert codex.transcript(chat, str(other)) is None
    recorded = tmp_path / f"recorded-{session}.jsonl"
    recorded.touch()
    assert codex.transcript(chat, str(recorded)) == recorded
