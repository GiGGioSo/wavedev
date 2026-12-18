import json
import shlex

import pytest

from wavedev.adapters.harness import claude
from wavedev.core import WavedevError
from wavedev.core.chats import Chat


@pytest.fixture
def chat(tmp_path):
    prefix = ["/env with spaces/python", "-m", "wavedev"]
    return Chat(id="01-a", role="plan", guide="01", phase="todo", profile="default", settings={},
                model="opus:high", session="cb7b80a0-d121-4466-b197-19df19e185ea", cwd=tmp_path,
                add_dirs=["/a b", "/c"], tools=["report", "done"],
                mcp_argv=[*prefix, "mcp", "--wave", str(tmp_path), "--chat", "01-a"],
                hook_argv=[*prefix, "hook", "claude"], wave=tmp_path)


def test_custom_hooks_survive_alongside_wavedev_hooks(chat):
    custom = {"hooks": [{"type": "command", "command": "notify"}]}
    chat.settings["config"] = {"env": {"NAME": "value"}, "disableAllHooks": True,
                               "hooks": {"Stop": [custom], "PreCompact": [custom]}}
    settings = json.loads(claude.launch(chat, "start", None).files["settings.json"])
    assert settings["env"] == {"NAME": "value"} and not settings.get("disableAllHooks")
    assert settings["hooks"]["PreCompact"] == [custom]
    user, wired = settings["hooks"]["Stop"]
    assert user == custom and shlex.split(wired["hooks"][0]["command"]) == [*chat.hook_argv, "Stop"]
    assert chat.settings["config"]["hooks"]["Stop"] == [custom]


@pytest.mark.parametrize("config", [[], {"hooks": []}, {"hooks": {"PreCompact": "bad"}}])
def test_invalid_config(chat, config):
    chat.settings["config"] = config
    with pytest.raises(WavedevError):
        claude.launch(chat, "start", None)


def test_start(chat):
    launch = claude.launch(chat, "start", "--untrusted prompt")
    argv = launch.argv
    assert argv[:3] == ["claude", "--session-id", chat.session]
    for flag, expected in {"--model": "opus", "--effort": "high", "--permission-mode": "plan",
                           "--settings": "{files}/settings.json", "--mcp-config": "{files}/mcp.json"}.items():
        assert argv[argv.index(flag) + 1] == expected
    assert [argv[i + 1] for i, arg in enumerate(argv) if arg == "--add-dir"] == chat.add_dirs
    assert "--disallowedTools" not in argv
    assert argv[-2:] == ["--", "--untrusted prompt"]
    hooks = json.loads(launch.files["settings.json"])["hooks"]
    assert set(hooks) == {"SessionStart", "UserPromptSubmit", "Stop", "Notification", "PreToolUse", "PostToolUse"}
    for native, (entry,) in hooks.items():
        hook, = entry["hooks"]
        assert hook["type"] == "command" and shlex.split(hook["command"]) == [*chat.hook_argv, native]
    assert hooks["PreToolUse"][0]["matcher"] == "AskUserQuestion|ExitPlanMode"
    assert hooks["PostToolUse"][0]["matcher"] == "AskUserQuestion|ExitPlanMode|Edit|Write|MultiEdit|NotebookEdit"
    servers = json.loads(launch.files["mcp.json"])["mcpServers"]
    assert servers == {"wavedev": {"command": chat.mcp_argv[0], "args": chat.mcp_argv[1:]}}


def test_ask(chat):
    chat.settings["config"] = {"env": {"NAME": "value"}, "mcpServers": {"other": {"command": "external"}},
                               "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "touch x"}]}]},
                               "disableAllHooks": False}
    launch = claude.launch(chat, "ask", "--question")
    argv = launch.argv
    assert argv[:4] == ["claude", "-p", "--resume", chat.session]
    assert {"--fork-session", "--no-session-persistence", "--strict-mcp-config"} <= set(argv)
    assert argv[argv.index("--tools") + 1] == argv[argv.index("--allowedTools") + 1] == "Read,Grep,Glob"
    assert argv[argv.index("--permission-mode") + 1] == "dontAsk"
    assert "--mcp-config" not in argv and argv[-2:] == ["--", "--question"]
    assert json.loads(launch.files["settings.json"]) == {"env": {"NAME": "value"}, "disableAllHooks": True}


def test_ask_requires_session(chat):
    chat.session = None
    with pytest.raises(WavedevError):
        claude.launch(chat, "ask", "question")


@pytest.mark.parametrize(("phase", "permission"), [("plan", "plan"), ("impl", "default")])
def test_resume(chat, phase, permission):
    chat.phase = phase
    chat.model = "sonnet"
    chat.settings["question_forms"] = False
    argv = claude.launch(chat, "resume", None).argv
    assert argv[:3] == ["claude", "--resume", chat.session]
    assert argv[argv.index("--model") + 1] == "sonnet" and "--effort" not in argv
    assert argv[argv.index("--permission-mode") + 1] == permission
    assert argv[argv.index("--disallowedTools") + 1] == "AskUserQuestion"
    assert claude.dismiss_keys() == ["Escape"]


@pytest.mark.parametrize(("native", "payload", "name", "data"), [
    ("SessionStart", {"session_id": "s", "transcript_path": "/t"}, "chat.started", {"session": "s", "transcript_path": "/t"}),
    ("UserPromptSubmit", {}, "chat.prompt", {}),
    ("UserPromptSubmit", {"prompt": "Please continue.\nThen report."},
     "chat.prompt", {"prompt": "Please continue.\nThen report."}),
    ("Stop", {}, "chat.idle", {}),
    ("Stop", {"last_assistant_message": "answer"}, "chat.idle", {"last_message": "answer"}),
    ("Notification", {"notification_type": "permission_prompt", "message": "Allow?"}, "chat.waiting", {"kind": "permission", "question": "Allow?"}),
    ("Notification", {"notification_type": "idle_prompt"}, None, {}),
    ("PreToolUse", {"tool_name": "AskUserQuestion", "tool_input": {"questions": [
        {"question": "Which?", "options": [{"label": "A"}, {"label": "B"}]}]}},
     "chat.waiting", {"kind": "form", "question": {"items": [{"q": "Which?", "options": ["A", "B"]}]}}),
    ("PostToolUse", {"tool_name": "AskUserQuestion", "prompt": "Which?"}, "chat.prompt", {}),
    ("PreToolUse", {"tool_name": "ExitPlanMode", "tool_input": {"plan": "p"}}, "plan.proposed", {"plan": "p"}),
    ("PostToolUse", {"tool_name": "ExitPlanMode", "tool_input": {"plan": "p"}}, "plan.approved", {"plan": "p"}),
    *(("PostToolUse", {"tool_name": tool, "tool_input": {key: "a file"}}, "file.edited", {"paths": ["a file"]})
      for tool, key in [("Edit", "file_path"), ("Write", "file_path"), ("MultiEdit", "file_path"), ("NotebookEdit", "notebook_path")]),
    ("PostToolUse", {"tool_name": "Read"}, None, {}),
    ("UnknownHook", {}, None, {}),
])
def test_translate(chat, native, payload, name, data):
    assert claude.translate(native, payload, chat) == ([{"name": name, "data": data}] if name else [])


def test_transcript_matches_session(chat):
    source = chat.cwd / f"{chat.session}.jsonl"
    source.touch()
    assert claude.transcript(chat, str(source)) == source
    chat.session = "other"
    assert claude.transcript(chat, str(source)) is None
