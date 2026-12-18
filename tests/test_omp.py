import json
from importlib.resources import files

import pytest

from wavedev.adapters.harness import omp
from wavedev.core import WavedevError
from wavedev.core.chats import Chat


@pytest.fixture
def chat(tmp_path):
    return Chat(id="01-a", role="plan", guide="01", phase="plan", profile="default", settings={},
                model="gpt-5.4:low", session=None, cwd=tmp_path, add_dirs=["/other project"],
                tools=["report", "done"], mcp_argv=[], hook_argv=["/my env/python", "-P", "-m", "wavedev", "hook", "omp"],
                wave=tmp_path, harness_settings={"providers": {"gpt": ["openai", "openai-codex"]}})


def test_start(chat):
    launch = omp.launch(chat, "start", "--literal prompt")
    argv = launch.argv
    extension = files("wavedev") / "data" / "omp" / "wavedev.ts"
    assert extension.is_file() and argv[:3] == ["omp", "-e", str(extension)]
    for flag, value in {"--model": "gpt-5.4", "--thinking": "low", "--plan": "gpt-5.4:low",
                        "--add-dir": "/other project"}.items():
        assert argv[argv.index(flag) + 1] == value
    config = json.loads(launch.files[argv[argv.index("--config") + 1].removeprefix("{files}/")])
    assert config["plan"]["defaultOnStartup"] and not config["autoResume"]
    assert config["modelProviderOrder"] == ["openai", "openai-codex"]
    assert "ask" not in config and "--resume" not in argv
    assert argv[-2:] == ["--", "--literal prompt"]
    assert json.loads(launch.env["WAVEDEV_ARGV"]) == chat.hook_argv[:-2]


@pytest.mark.parametrize("local", [False, True])
def test_resume(chat, local):
    chat.phase = "impl"
    chat.session = "original-session"
    chat.transcript_path = str(chat.cwd / "a session.jsonl") if local else None
    chat.settings["question_forms"] = False
    chat.settings["config"] = {"prewalk": True, "autoResume": True, "modelProviderOrder": ["other"],
                               "plan": {"enabled": True, "defaultOnStartup": True, "custom": 1},
                               "ask": {"enabled": True}}
    launch = omp.launch(chat, "resume", None)
    argv = launch.argv
    assert argv[argv.index("--resume") + 1] == (chat.transcript_path or chat.session)
    config = json.loads(launch.files["omp.yml"])
    assert not config["ask"]["enabled"] and "--tools" not in argv
    assert "--plan" not in argv and not config["plan"]["enabled"]
    assert config["prewalk"] and not config["autoResume"]
    assert config["modelProviderOrder"] == ["openai", "openai-codex"]
    assert config["plan"]["custom"] == 1 and not config["plan"]["defaultOnStartup"]


def test_ask(chat):
    source = chat.cwd / "original session.jsonl"
    source.write_text('{"type":"session","id":"original"}\n')
    chat.transcript_path = str(source)
    chat.settings["config"] = {"autoResume": True, "prewalk": True}
    launch = omp.launch(chat, "ask", "--question")
    argv = launch.argv
    assert argv[:6] == ["omp", "-p", "--resume", "{files}/session.jsonl", "--session-dir", "{files}"]
    assert launch.files["session.jsonl"] == source.read_text()
    assert "--no-tools" in argv and argv[argv.index("--tools") + 1] == "read,grep,glob"
    assert "-e" not in argv and "WAVEDEV_ARGV" not in launch.env
    assert argv[-2:] == ["--", "--question"]
    config = json.loads(launch.files["omp.yml"])
    assert config["prewalk"] and not config["autoResume"]
    assert config["modelProviderOrder"] == ["openai", "openai-codex"]


def test_missing_session(chat):
    with pytest.raises(ValueError):
        omp.launch(chat, "resume", None)
    chat.session = "original-session"
    chat.transcript_path = str(chat.cwd / "missing.jsonl")
    with pytest.raises(WavedevError):
        omp.launch(chat, "ask", "question")


@pytest.mark.parametrize(("native", "payload", "name", "data"), [
    ("session_start", {"session": "sid", "transcript_path": "/tmp/s.jsonl"}, "chat.started",
     {"session": "sid", "transcript_path": "/tmp/s.jsonl"}),
    ("session_switch", {"previous_session": "plan", "session": "impl", "transcript_path": "/tmp/i.jsonl"},
     "chat.session_switched", {"previous_session": "plan", "session": "impl", "transcript_path": "/tmp/i.jsonl"}),
    ("agent_end", {"last_message": "OK"}, "chat.idle", {"last_message": "OK"}),
    ("tool_execution_start", {"toolName": "ask", "html": "<form>Color?</form>"}, "chat.waiting",
     {"kind": "form", "question": "<form>Color?</form>"}),
    ("tool_execution_end", {"toolName": "ask", "text": "Which?"}, "chat.prompt", {}),
    ("tool_approval_requested", {"question": "Allow?"}, "chat.waiting", {"kind": "permission", "question": "Allow?"}),
    ("tool_approval_resolved", {"text": "Allow?"}, "chat.prompt", {}),
    ("plan_review_requested", {"planContent": "the plan"}, "plan.proposed", {"plan": "the plan"}),
    *(("plan_review_resolved", {"choice": c, "planContent": "the plan"}, "plan.approved", {"plan": "the plan"})
      for c in ("execute", "compact", "keep")),
    ("plan_review_resolved", {"choice": "save"}, "chat.idle", {}),
    ("plan_review_resolved", {}, "chat.idle", {}), ("plan_review_resolved", {"choice": "refine"}, "chat.prompt", {}),
    *(("tool_execution_end", {"toolName": t, "paths": ["a", "b"]}, "file.edited", {"paths": ["a", "b"]})
      for t in ("edit", "write")),
    ("tool_execution_end", {"toolName": "read"}, None, {}), ("unknown", {}, None, {}),
])
def test_translate(chat, native, payload, name, data):
    assert omp.translate(native, payload, chat) == ([{"name": name, "data": data}] if name else [])


def test_input_submit_and_agent_start_produce_one_prompt(chat):
    text = "Please continue.\nThen report."
    events = omp.translate("input", {"text": text}, chat) + omp.translate("agent_start", {}, chat)
    assert events == [{"name": "chat.prompt", "data": {"prompt": text}}]


def test_own_session_transcript(chat, monkeypatch):
    source = chat.cwd / "custom-session-dir" / "current.jsonl"
    monkeypatch.setenv("PI_SESSION_ID", "current")
    monkeypatch.setenv("PI_SESSION_FILE", str(source))
    assert omp.own_session({}) is None and omp.own_session({"PI_SESSION_ID": "current"}) == "current"
    chat.session = "another"
    assert omp.transcript(chat, None) is None
    assert omp.transcript(chat, str(source)) == source
    chat.session = "current"
    assert omp.transcript(chat, None) == source
