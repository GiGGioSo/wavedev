import json
import os
import shutil
import subprocess
import sys
import time
import tomllib
from concurrent.futures import ThreadPoolExecutor
from io import StringIO
from pathlib import Path

import pytest

from wavedev import cli
from wavedev.core import WavedevError, chats, guides, store, tools
from wavedev.core import wave as wave_mod


@pytest.mark.parametrize("flag", ["--version", "-V"])
def test_version(flag, capsys):
    expected = tomllib.loads((Path(__file__).resolve().parents[1] / "pyproject.toml").read_text())["project"]["version"]
    with pytest.raises(SystemExit) as exc:
        cli.main([flag])
    assert exc.value.code == 0
    assert capsys.readouterr().out.strip() == f"wavedev {expected}"


def test_status_and_active_wave(tmp_path, monkeypatch, capsys):
    wave = tmp_path / "design"
    directory = wave / ".wavedev"
    store.write_json(directory / "wave.json", {"id": "my-wave", "planner": "p", "manager": "m"})
    (wave / "01_feature.md").write_text("---\ndepends_on: [2, 3]\n---\n")
    (wave / "02_obsolete.md").write_text("---\nstatus: dropped\nmerged_into: 1\ndropped_reason: duplicate\n---\n")
    (wave / "03_next.md").touch()
    state = guides.load_state(wave, "01")
    state.update(phase="impl", chats=["01-a", "01-b"])
    guides.save_state(wave, state)
    store.write_json(directory / "chats/01-b.json", {"id": "01-b", "status": "waiting"})
    repo = tmp_path / "repo"
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    monkeypatch.chdir(repo)
    monkeypatch.delenv("WAVEDEV_WAVE", raising=False)
    assert cli.main(["use", str(wave)]) == 0
    assert str(wave) in capsys.readouterr().out
    assert cli.main(["status"]) == 0
    out = capsys.readouterr().out
    assert "my-wave" in out and str(wave) in out.splitlines()[0]
    for role, chat in (("planner", "p"), ("manager", "m")):
        assert any(role in line and chat in line.split() for line in out.splitlines())
    row = next(line for line in out.splitlines() if line.startswith("01"))
    assert all(token in row for token in ("feature", "impl", "02", "03", "01-b", "waiting"))
    assert "obsolete" not in out and "01-a" not in out
    assert any(line.startswith("03") and "todo" in line and "next" in line for line in out.splitlines())
    monkeypatch.chdir(tmp_path)
    for args in (["--wave", str(wave), "status", "--all"], ["status", "--all", "--wave", str(wave)]):
        assert cli.main(args) == 0
        dropped = next(line for line in capsys.readouterr().out.splitlines() if line.startswith("02"))
        assert all(token in dropped for token in ("obsolete", "dropped", "01", "duplicate"))


def test_no_wave_reports_actionable_error(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("WAVEDEV_WAVE", raising=False)
    assert cli.main(["status"]) == 1
    err = capsys.readouterr().err
    assert "wavedev:" in err and "--wave" in err and "use" in err


def test_plan_creates_wave_pointer_and_planner(wave, fake_frontend, monkeypatch):
    parent = wave.parent
    repo = parent / "repo"
    fresh = parent / "nested" / "fresh"
    (parent / "wavedev.toml").write_text((wave / ".wavedev/config.toml").read_text())
    monkeypatch.chdir(repo)
    assert cli.main(["plan", str(fresh), "--session", "custom-{wave}", "--profile", "default"]) == 0
    record = store.read_json(fresh / ".wavedev/wave.json")
    assert (record["repo"], record["planner"]) == (str(repo), "planner")
    assert (repo / ".git/wavedev").read_text().strip() == str(fresh)
    assert tomllib.loads((fresh / ".wavedev/config.toml").read_text()) == {
        "session": "custom-{wave}", "profile": "default"}
    frontend = fake_frontend()
    assert [(p["session"], p["chat"]) for p in frontend["panes"].values()] == [
        ("custom-fresh", "planner"), ("custom-fresh", "manager")]
    assert frontend["panes"][frontend["focused"][-1]]["chat"] == "planner"
    assert record["manager"] == "manager"
    assert cli.main(["manager"]) == 0
    assert store.read_json(fresh / ".wavedev/wave.json")["manager"] == "manager"


@pytest.mark.parametrize("flag", [True, False])
def test_plan_can_skip_manager(wave, fake_frontend, flag):
    if not flag:
        (wave / "wavedev.toml").write_text("auto_manager = false\n")
    assert cli.main(["plan", str(wave), *(["--no-manager"] if flag else [])]) == 0
    assert [p["chat"] for p in fake_frontend()["panes"].values()] == ["planner"]
    assert store.read_json(wave / ".wavedev/wave.json")["manager"] is None


def test_enter_restores_only_closed_manager(wave, fake_frontend):
    assert cli.main(["plan", str(wave)]) == 0
    planner = chats.handle(wave, "planner")
    manager = chats.handle(wave, "manager")
    chats.prune(wave, ["manager"], by=None)
    for _ in range(2):
        assert cli.main(["enter", "--wave", str(wave)]) == 0
    assert chats.handle(wave, "planner") == planner
    assert chats.handle(wave, "manager") != manager
    panes = fake_frontend()["panes"]
    assert [p["chat"] for p in panes.values() if p["alive"]] == ["planner", "manager"]


def test_handoff_hidden_and_restricted(wave, monkeypatch, capsys):
    with pytest.raises(SystemExit) as exc:
        cli.main(["--help"])
    assert exc.value.code == 0 and "_handoff" not in capsys.readouterr().out
    args = ["_handoff", "--wave", str(wave), "--pid", "0"]
    assert cli.main(args) == 1
    assert "handoff pid" in capsys.readouterr().err
    monkeypatch.setenv("WAVEDEV_CHAT", "planner")
    assert cli.main(args) == 1
    assert "handoff cannot run from a managed chat" in capsys.readouterr().err


def test_worker_cannot_start_wave_or_impersonate_mcp_caller(wave, monkeypatch, capsys):
    (wave / "01_task.md").touch()
    worker, = chats.start_guides(wave, ["1"], by=None)
    monkeypatch.setenv("WAVEDEV_CHAT", worker)
    monkeypatch.setenv("WAVEDEV_WAVE", str(wave))
    for command in ("plan", "up"):
        assert cli.main([command, str(wave)]) == 1
        assert "managed chat" in capsys.readouterr().err
    assert not store.read_json(wave / ".wavedev/wave.json")["planner"]
    assert cli.main(["mcp", "--wave", str(wave), "--chat", "planner"]) == 1
    assert "mcp caller identity mismatch" in capsys.readouterr().err
    monkeypatch.setenv("WAVEDEV_WAVE", str(wave.parent))
    assert cli.main(["mcp", "--wave", str(wave), "--chat", worker]) == 1
    assert "mcp caller identity mismatch" in capsys.readouterr().err


def test_plan_and_use_waves_dir(wave, monkeypatch, capsys):
    repo = wave.parent / "repo"
    monkeypatch.chdir(repo)
    user = Path.home() / ".config/wavedev/config.toml"
    user.parent.mkdir(parents=True)
    user.write_text('waves_dir = "~/waves"\n' + (wave / ".wavedev/config.toml").read_text())
    shared = Path.home() / "waves/auth"
    for raw, expected in (("auth", shared), ("sub/auth", repo / "sub/auth")):
        assert cli.main(["plan", raw]) == 0
        assert (expected / ".wavedev/wave.json").is_file()
    capsys.readouterr()
    assert cli.main(["use", "auth"]) == 0
    assert capsys.readouterr().out.strip() == str(shared)
    assert (repo / ".git/wavedev").read_text().strip() == str(shared)
    assert cli.main(["plan", "./auth"]) == 0
    assert cli.main(["use", "auth"]) == 0
    assert (repo / ".git/wavedev").read_text().strip() == str(repo / "auth")
    monkeypatch.setenv("WAVEDEV_WAVES_DIR", "2024")
    assert cli.main(["plan", "bad"]) == 1
    assert "waves_dir" in capsys.readouterr().err and not (repo / "bad").exists()


def test_plan_without_waves_dir_uses_cwd(wave, monkeypatch):
    repo = wave.parent / "repo"
    monkeypatch.chdir(repo)
    (repo / "wavedev.toml").write_text((wave / ".wavedev/config.toml").read_text())
    assert cli.main(["plan", "auth"]) == 0
    assert (repo / "auth/.wavedev/wave.json").is_file()


def test_plan_existing_wave_cannot_override_config(wave):
    config = wave / ".wavedev/config.toml"
    original = config.read_text()
    assert cli.main(["plan", str(wave), "--session", "changed"]) == 1
    assert cli.main(["plan", str(wave), "--profile", "default"]) == 1
    assert config.read_text() == original
    assert cli.main(["plan", str(wave)]) == 0
    assert store.read_json(wave / ".wavedev/wave.json")["planner"] == "planner"


def test_ask_joins_question_and_enforces_worker_role(wave, monkeypatch, capsys):
    (wave / "01_task.md").touch()
    prefix = ["--wave", str(wave)]
    assert cli.main([*prefix, "start", "1"]) == 0
    capsys.readouterr()
    args = [*prefix, "ask", "1", "What", "changed?"]
    assert cli.main(args) == 0
    assert "What changed?" in json.loads(capsys.readouterr().out)["prompt"]
    monkeypatch.setenv("WAVEDEV_CHAT", guides.load_state(wave, "01")["chats"][0])
    assert cli.main(args) == 1
    error = capsys.readouterr()
    assert not error.out and error.err.startswith("wavedev:") and "cannot call ask" in error.err


def test_worker_cannot_approve_or_prune_via_cli(wave, fake_frontend, monkeypatch):
    (wave / "01_task.md").touch()
    (wave / "02_task.md").write_text("---\nplan: false\n---\n")
    prefix = ["--wave", str(wave)]
    assert cli.main([*prefix, "start", "01", "02"]) == 0
    worker, = guides.load_state(wave, "02")["chats"]
    monkeypatch.setenv("WAVEDEV_CHAT", worker)
    panes = fake_frontend()["panes"]
    assert cli.main([*prefix, "impl", "01"]) == 1
    assert guides.load_state(wave, "01")["phase"] == "plan"
    assert cli.main([*prefix, "prune", worker]) == 1
    assert fake_frontend()["panes"] == panes
    assert cli.main([*prefix, "manager"]) == 1
    assert json.loads((wave / ".wavedev/wave.json").read_text())["manager"] is None
    assert cli.main([*prefix, "status"]) == 0


def test_cli_worker_lifecycle(wave, fake_frontend, capsys, ready_chat):
    def run(*args):
        return cli.main(["--wave", str(wave), *args])

    (wave / "01_task.md").touch()
    assert run("start", "1") == 0
    state = guides.load_state(wave, "01")
    assert state["phase"] == "plan"
    worker, = state["chats"]
    assert run("start", "01") == 1
    assert run("impl", "01") == 0
    assert guides.load_state(wave, "01")["phase"] == "impl"
    env = ready_chat(worker)

    question = {"items": [{"q": "Pick one", "options": ["a", "b"]}]}
    hook = subprocess.run([sys.executable, "-m", "wavedev", "hook", "fake", "chat.waiting"],
                          input=json.dumps({"kind": "form", "question": question}), text=True,
                          env=os.environ | env)
    assert hook.returncode == 0
    capsys.readouterr()
    assert run("question", worker) == 0
    assert json.loads(capsys.readouterr().out) == {
        "chat": worker, "status": "waiting", "question": {"kind": "form", **question}}
    assert run("send", "01", "choose", "a") == 0
    frontend = fake_frontend()
    pane, = frontend["panes"].values()
    assert pane["submitted"] == ["choose a"] and pane["keys"] == ["Escape", "Enter"]
    assert run("peek", worker) == 1
    assert "empty" in capsys.readouterr().err
    (wave / "01_task.md").write_text("New scope\n")
    assert run("record_change", "amend", "01", "--why", "Clarify the scope") == 0
    assert run("send", "01", "--guide-update", "one note") == 0
    frontend = fake_frontend()
    pane, = frontend["panes"].values()
    assert len(pane["submitted"]) == 2
    assert pane["submitted"][-1].index("+New scope") < pane["submitted"][-1].index("one note")
    pane["screen"] = "first line\nlast line\n"
    Path(os.environ["FAKE_FRONTEND"]).write_text(json.dumps(frontend))
    capsys.readouterr()
    assert run("peek", worker, "--lines", "1") == 0
    assert capsys.readouterr().out.strip() == "last line"

    assert run("prune", worker) == 0
    record = wave / ".wavedev/chats" / f"{worker}.json"
    assert store.read_json(record)["status"] == "exited"
    assert not any(p["alive"] for p in fake_frontend()["panes"].values())
    assert run("reopen", worker) == 0
    reopened, = [p for p in fake_frontend()["panes"].values() if p["alive"]]
    assert reopened["chat"] == worker and store.read_json(record)["status"] == "idle"
    assert run("reopen", worker) == 1


@pytest.mark.parametrize("by_tool", [False, True], ids=["send", "tool"])
def test_explicit_revision_delivers_feedback_without_approving(wave, fake_frontend, ready_chat, monkeypatch, capsys,
                                                              by_tool):
    def run(*args):
        return cli.main(["--wave", str(wave), *args])

    (wave / "01_task.md").touch()
    cid, = chats.start_guides(wave, ["01"], None)
    env = ready_chat(cid)
    session = chats.read(wave, cid)["session"]
    chats.hook("fake", "plan.proposed", '{"plan":"Draft A"}', env)
    seen = guides.load_state(wave, "01")["seen"]
    assert run("send", "01", "try again") == 1
    with monkeypatch.context() as worker:
        worker.setenv("WAVEDEV_CHAT", cid)
        assert run("send", "01", "--revise-plan", "unauthorized feedback") == 1
        assert "plan cannot call send" in capsys.readouterr().err
    capsys.readouterr()

    caller = None
    if by_tool:
        caller = chats.start_chat(wave, "planner")["id"]
        monkeypatch.setenv("WAVEDEV_CHAT", caller)
        monkeypatch.setenv("WAVEDEV_WAVE", str(wave))
    feedback = " \t/refine the rollback step\n\nAdd a verification command. "
    mailbox = wave / ".wavedev/local/run" / cid / "plan-revision.json"

    def consume_revision():
        deadline = time.monotonic() + 2
        while (request := store.read_json(mailbox, None)) is None:
            if time.monotonic() >= deadline:
                pytest.fail("the harness did not receive a revision request")
            time.sleep(.01)
        assert request["launch"] == env["WAVEDEV_LAUNCH"] and request["session"] == session
        assert request["feedback"] == f"Plan revision feedback:\n\n{feedback.strip()}"
        chats.hook("fake", "chat.prompt", json.dumps({"prompt": request["feedback"]}), env)
        chats.hook("fake", "plan.proposed", '{"plan":"Draft B"}', env)
        request_id = request["request_id"]
        store.replace_file(mailbox.with_name(f"plan-revision-{request_id}.receipt"), request_id.encode())

    monkeypatch.setattr(chats, "_SUBMIT_WAITS", (2,))
    with ThreadPoolExecutor(max_workers=1) as pool:
        harness = pool.submit(consume_revision)
        if by_tool:
            monkeypatch.setattr(sys, "stdin", StringIO(json.dumps({
                "target": "01", "text": feedback, "revise_plan": True,
            })))
            code = cli.main(["tool", "send", "--json"])
        else:
            code = run("send", "01", "--revise-plan", feedback)
        harness.result(timeout=3)
    output = capsys.readouterr()
    assert code == 0, output
    assert (json.loads(output.out) if by_tool else output.out.strip()) == (
        {"ok": True, "text": cid} if by_tool else cid)
    record = chats.read(wave, cid)
    assert (record["session"], record["role"], record["status"]) == (session, "plan", "waiting")
    assert record["question"] == {"kind": "plan", "text": "Draft B"}
    state = guides.load_state(wave, "01")
    assert state["phase"] == "plan" and state["seen"] == seen
    assert state["seen"]["plan_approved"] is state["seen"]["impl_start"] is None
    assert not (wave / ".wavedev/plans/01.md").exists()
    events = store.read_jsonl(wave / ".wavedev/events.jsonl")
    assert not any(event["name"] == "plan.approved" for event in events)
    assert [(event["chat"], event["data"]) for event in events if event["name"] == "message.sent"] == [
        (cid, {"by": caller, "confirmed": True, "revise_plan": True})]
    pane = fake_frontend()["panes"][chats.handle(wave, cid)]
    assert pane["typed"] == pane["keys"] == []


@pytest.mark.parametrize(("tail", "error"), [
    (["note", "--revise-plan", "feedback"], "--revise-plan takes its own feedback"),
    (["--revise-plan", "feedback", "note"], "--revise-plan takes its own feedback"),
    (["--revise-plan", " \t"], "plan revision requires non-empty text without a guide update"),
])
def test_cli_rejects_invalid_revision_feedback(wave, capsys, tail, error):
    assert cli.main(["--wave", str(wave), "send", "missing", *tail]) == 1
    assert error in capsys.readouterr().err


@pytest.mark.parametrize(("options", "error"), [
    ({}, "plan revision requires non-empty text without a guide update"),
    ({"text": " \n\t"}, "plan revision requires non-empty text without a guide update"),
    ({"text": "change this", "findings": "R1"}, "findings cannot be combined with revise_plan=true"),
    ({"text": "change this", "guide_update": True}, "plan revision requires non-empty text without a guide update"),
])
def test_revision_tool_validates_feedback_before_target_lookup(wave, options, error):
    with pytest.raises(WavedevError, match=error):
        tools.call(wave, "send", {"target": "missing", "revise_plan": True} | options, None)


def test_start_overrides_and_resolved_config(wave, capsys):
    (wave / "01_task.md").touch()
    prefix = ["--wave", str(wave)]
    model = "openai-codex/gpt-6.2-sol:medium"
    args = [*prefix, "start", "01", "--impl-model", model, "--impl-harness", "fake", "--set", "commit.instruct=false"]
    for bad in ("missing-equals", "unknown=value"):
        assert cli.main([*args, "--set", bad]) == 1
        state = guides.load_state(wave, "01")
        assert state["overrides"] == {} and state["chats"] == []
    assert cli.main(args) == 0
    state = guides.load_state(wave, "01")
    assert state["phase"] == "plan" and state["chats"] == ["01-a"]
    assert state["overrides"] == {"role_overrides": {"impl": {"model": model, "harness": "fake"}},
                                  "commit": {"instruct": False}}
    capsys.readouterr()
    assert cli.main([*prefix, "config"]) == 0
    summary = capsys.readouterr().out
    assert "Profiles:" in summary and "Roles:" in summary and model not in summary
    assert cli.main([*prefix, "config", "01", "--json"]) == 0
    info = json.loads(capsys.readouterr().out)
    assert info["guide"] == "01" and not info["commit"]["instruct"]
    assert info["roles"]["impl"] == {"chat": "default", "model": model, "harness": "fake",
                                     "overridden": True, "include": [], "prompt": ""}


def test_docs_and_settings_help_without_wave(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert cli.main(["docs"]) == 0
    assert "profiles — " in capsys.readouterr().out
    assert cli.main(["docs", "profiles"]) == 0
    assert "roles.impl.model" in capsys.readouterr().out
    assert cli.main(["docs", "search", "roles.impl.model", "--json"]) == 0
    assert any(hit["page"] == "profiles" for hit in json.loads(capsys.readouterr().out))
    with pytest.raises(SystemExit) as exc:
        cli.main(["set", "--help"])
    assert exc.value.code == 0 and "roles.<role>.model" in capsys.readouterr().out


def test_record_change_cli_rejects_unknown_kind_with_valid_list(capsys):
    with pytest.raises(SystemExit) as exc:
        cli.main(["record_change", "edit", "01", "--why", "Correct the guide"])
    assert exc.value.code == 2
    error = capsys.readouterr().err
    assert all(kind in error for kind in ("amend", "add", "split", "merge", "drop", "index"))


def test_status_catches_drift_and_why_resolves_it(wave, capsys):
    def run(*args):
        assert cli.main(["--wave", str(wave), *args]) == 0
        return capsys.readouterr().out

    guide = wave / "01_feature.md"
    guide.write_text("# Feature\n")
    run("status")
    guide.write_text("# Feature\nLimit concurrent writes.\n")
    status = run("status")
    drift = json.loads(run("changes", "01"))[-1]
    assert drift["kind"] == "drift" and drift["why"] is None and drift["by"] == {"user": True}
    assert f"reason missing: {drift['id']}" in status
    run("why", drift["id"], "Prevent", "races")
    assert json.loads(run("changes"))[-1] == drift | {"why": "Prevent races"}
    assert f"reason missing: {drift['id']}" not in run("status")


def test_status_surfaces_open_reviews_and_questions(wave, capsys):
    directory = wave / ".wavedev"
    (wave / "01_task.md").touch()
    store.write_json(directory / "reviews/R1.json", {"id": "R1", "guides": ["01"], "chat": "R1", "status": "open"})
    store.write_json(directory / "reviews/R2.json", {"id": "R2", "guides": ["01"], "chat": "R2", "status": "done"})
    store.write_json(directory / "chats/01-a.json", {"id": "01-a", "status": "waiting",
                                                     "question": {"kind": "plan", "text": "Plan"}})
    store.write_json(directory / "chats/01-b.json", {"id": "01-b", "status": "idle", "question": None})
    assert cli.main(["--wave", str(wave), "status"]) == 0
    lines = capsys.readouterr().out.splitlines()
    review = [line for line in lines if "R1" in line or "R2" in line]
    assert len(review) == 1 and "open" in review[0] and "01" in review[0]
    question, = [line for line in lines if line.startswith("question")]
    assert "01-a" in question and "plan" in question


def test_doctor_never_imports_project_adapters(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    project = tmp_path / "wavedev.toml"
    project.write_text('root = true\nadapters_path = ["plugins"]\nfrontend = "tmux"\n'
                       '[chats.default]\nharness = "custom"\n[chats.cheap]\nharness = "custom"\n')
    for name in ("frontend/tmux.py", "harness/custom.py"):
        plugin = tmp_path / "plugins" / name
        plugin.parent.mkdir(parents=True)
        plugin.write_text('raise RuntimeError("untrusted import")\n')
    (tmp_path / "tmux").symlink_to(sys.executable)
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ["PATH"])
    assert cli.main(["doctor"]) == 0
    assert any(line.startswith("SKIP") and "custom" in line for line in capsys.readouterr().out.splitlines())
    (tmp_path / "plugins/harness/custom.py").unlink()
    assert cli.main(["doctor"]) == 1
    assert any(line.startswith("FAIL") and "custom" in line for line in capsys.readouterr().out.splitlines())


def test_doctor_reports_missing_binaries_and_codex_hook_trust(tmp_path, monkeypatch, capsys):
    project = tmp_path / "project"
    project.mkdir()
    (project / "wavedev.toml").write_text(
        'root = true\nfrontend = "tmux"\n[chats.default]\nharness = "codex"\n[chats.cheap]\nharness = "codex"\n')
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name in ("git", "codex"):
        (bin_dir / name).write_text("#!/bin/sh\n")
        (bin_dir / name).chmod(0o755)
    codex_home = tmp_path / "codex"
    monkeypatch.setenv("PATH", str(bin_dir))
    monkeypatch.setenv("CODEX_HOME", str(codex_home))
    monkeypatch.chdir(project)

    def doctor():
        code = cli.main(["doctor"])
        return code, [line for line in capsys.readouterr().out.splitlines() if line.startswith("FAIL")]

    code, failures = doctor()
    assert code == 1 and len(failures) == 2
    assert any("tmux" in line for line in failures) and any("setup codex" in line for line in failures)
    (bin_dir / "tmux").symlink_to(bin_dir / "git")
    assert cli.main(["setup", "codex"]) == 0
    code, (failure,) = doctor()
    assert code == 1 and "/hooks" in failure
    hooks = json.loads((codex_home / "hooks.json").read_text())["hooks"]
    labels = {"SessionStart": "session_start", "UserPromptSubmit": "user_prompt_submit", "Stop": "stop",
              "Interrupt": "interrupt", "PermissionRequest": "permission_request",
              "PreToolUse": "pre_tool_use", "PostToolUse": "post_tool_use"}
    assert set(hooks) == set(labels)
    trusted = "".join(f'[hooks.state."{codex_home / "hooks.json"}:{label}:0:0"]\ntrusted_hash = "sha256:x"\n'
                      for label in labels.values())
    (codex_home / "config.toml").write_text(trusted)
    assert doctor() == (0, [])


def test_trigger_cli_preserves_child_arguments_and_refuses_chat_shell(wave, monkeypatch, capsys):
    (wave / "01_task.md").touch()
    prefix = ["--wave", str(wave)]
    assert cli.main([*prefix, "when", "01", "done", "--", "review 04 05"]) == 1
    assert '["review", "04", "05"]' in capsys.readouterr().err
    assert cli.main([*prefix, "when", "01", "done", "--", "typo"]) == 1
    assert "unknown public wavedev command: typo" in capsys.readouterr().err
    assert cli.main([*prefix, "when", "01", "done", "--", "_handoff", "--pid", "42"]) == 1
    assert "internal commands" in capsys.readouterr().err
    assert cli.main([*prefix, "when", "01", "done", "--", "review", "04", "05", "--route", "each"]) == 0
    trigger = json.loads(capsys.readouterr().out)
    assert trigger["id"] == 1 and trigger["run"] == ["review", "04", "05", "--route", "each"]
    assert cli.main([*prefix, "triggers"]) == 0
    assert json.loads(capsys.readouterr().out) == [trigger]
    shell = [*prefix, "when", "01", "done", "--sh", "echo hello"]
    assert cli.main([*prefix, "manager"]) == 0
    for chat in ("manager", ""):
        monkeypatch.setenv("WAVEDEV_CHAT", chat)
        assert cli.main(shell) == 1
    monkeypatch.delenv("WAVEDEV_CHAT")
    assert cli.main([*prefix, "cancel_trigger", str(trigger["id"])]) == 0
    capsys.readouterr()
    assert cli.main([*prefix, "triggers"]) == 0
    assert json.loads(capsys.readouterr().out) == []
    assert cli.main(shell) == 0
    assert json.loads(capsys.readouterr().out)["sh"] == "echo hello"


def test_set_changes_next_start_but_worker_cannot_override(wave, monkeypatch, capsys):
    (wave / "01_task.md").touch()
    prefix = ["--wave", str(wave)]
    assert cli.main([*prefix, "set", "1", "plan", "false"]) == 0
    assert json.loads(capsys.readouterr().out)["by"] == "user"
    assert cli.main([*prefix, "start", "1"]) == 0
    state = guides.load_state(wave, "01")
    assert state["phase"] == "impl"
    monkeypatch.setenv("WAVEDEV_CHAT", state["chats"][0])
    assert cli.main([*prefix, "set", "1", "code_changes", "false"]) == 1
    assert "cannot call set" in capsys.readouterr().err
    assert guides.load_state(wave, "01")["overrides"] == {"plan": False}


def test_events_pages_forward_from_sequence(wave, capsys, ready_chat):
    (wave / "01_task.md").touch()
    prefix = ["--wave", str(wave)]
    assert cli.main([*prefix, "start", "1"]) == 0
    ready_chat("01-a")
    assert cli.main([*prefix, "send", "1", "continue"]) == 0
    capsys.readouterr()
    rows = store.read_jsonl(wave / ".wavedev/events.jsonl")
    assert cli.main([*prefix, "events", "--since", str(rows[0]["seq"]), "--limit", "1"]) == 0
    assert json.loads(capsys.readouterr().out) == [rows[1]]


def test_record_change_attributes_merge_to_manager(wave, monkeypatch, capsys):
    (wave / "01_task.md").touch()
    (wave / "02_duplicate.md").touch()
    prefix = ["--wave", str(wave)]
    assert cli.main([*prefix, "manager"]) == 0
    capsys.readouterr()
    monkeypatch.setenv("WAVEDEV_CHAT", "manager")
    assert cli.main([*prefix, "record_change", "merge", "2", "--why", "same scope", "--merged-into", "1"]) == 0
    change = json.loads(capsys.readouterr().out)
    assert change["by"] == {"chat": "manager"} and change["merged_into"] == "01"
    assert guides.lookup(wave, "2").status == "dropped"


def test_prompts_path_and_copy(tmp_path, capsys):
    assert cli.main(["prompts", "path"]) == 0
    source = Path(capsys.readouterr().out.strip())
    target = Path.home() / ".config/wavedev/prompts"
    assert cli.main(["prompts", "copy", "planner.md"]) == 0
    assert capsys.readouterr().out.splitlines() == [str(target / "planner.md")]
    assert (target / "planner.md").read_bytes() == (source / "planner.md").read_bytes()

    custom = tmp_path / "custom"
    assert cli.main(["prompts", "copy", "--dir", str(custom)]) == 0
    assert {p.name: p.read_bytes() for p in custom.iterdir()} == {p.name: p.read_bytes() for p in source.glob("*.md")}


def test_prompts_copy_preflights_all_names_and_destinations(tmp_path, capsys):
    target = tmp_path / "custom"
    copy = ["prompts", "copy", "--dir", str(target)]
    assert cli.main([*copy, "plan", "unknown"]) == 1
    assert "unknown" in capsys.readouterr().err and not target.exists()
    target.mkdir()
    plan = target / "plan.md"
    plan.write_text("custom")
    args = [*copy, "review", "plan.md", "review.md"]
    assert cli.main(args) == 1
    error = capsys.readouterr().err
    assert "plan.md" in error and "--force" in error
    assert not (target / "review.md").exists() and plan.read_text() == "custom"
    assert cli.main([*args, "--force"]) == 0
    assert capsys.readouterr().out.splitlines() == [str(target / "review.md"), str(plan)]
    assert plan.read_bytes() == (Path(cli.__file__).parent / "data/prompts/plan.md").read_bytes()
    plan.write_text("keep")
    (target / "impl.md").symlink_to(tmp_path / "missing.md")
    assert cli.main([*copy, "plan", "impl", "--force"]) == 1
    assert "symlink" in capsys.readouterr().err and plan.read_text() == "keep"


def test_prompts_copy_rejects_bundled_directory(capsys):
    assert cli.main(["prompts", "path"]) == 0
    source = capsys.readouterr().out.strip()
    assert cli.main(["prompts", "copy", "--dir", source]) == 1
    assert "overlap" in capsys.readouterr().err


def test_skills_install_refuses_overlapping_paths(tmp_path):
    # Exercise a disposable package copy so a regression cannot erase the real skills.
    package = tmp_path / "wavedev"
    shutil.copytree(Path(cli.__file__).parent, package)
    bundled = package / "data/skills"
    original = {p: p.read_bytes() for p in bundled.rglob("*") if p.is_file()}
    for target in (bundled / "child", bundled, bundled.parent):
        result = subprocess.run([sys.executable, "-m", "wavedev", "skills", "install", "--dir", str(target)],
                                cwd=tmp_path)
        assert result.returncode == 1
        assert {p: p.read_bytes() for p in bundled.rglob("*") if p.is_file()} == original


def test_skills_path_and_install(tmp_path, capsys):
    assert cli.main(["skills", "path"]) == 0
    bundled = Path(capsys.readouterr().out.strip())
    for name in ("wavedev", "wavedev-onboarding", "wavedev-adapter"):
        meta, _ = wave_mod.parse_front_matter((bundled / name / "SKILL.md").read_text(encoding="utf-8"))
        assert meta["name"] == name and meta.get("description")

    custom = tmp_path / "custom-skills"
    assert cli.main(["skills", "install", "--dir", str(custom)]) == 0
    capsys.readouterr()
    assert (custom / "wavedev-onboarding/references/config.md").is_file()
    assert (custom / "wavedev-adapter/references/contracts.md").is_file()
    # Re-install refreshes cleanly and removes stale files inside bundled skill dirs.
    stale = custom / "wavedev-onboarding/stale.txt"
    stale.write_text("old", encoding="utf-8")
    unrelated = custom / "my-other-skill/SKILL.md"
    unrelated.parent.mkdir()
    unrelated.write_text("keep", encoding="utf-8")
    assert cli.main(["skills", "install", "--dir", str(custom)]) == 0
    capsys.readouterr()
    assert not stale.exists() and unrelated.read_text(encoding="utf-8") == "keep"

    home = Path.home()
    (home / ".claude").mkdir(parents=True)
    assert cli.main(["skills", "install"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert (home / ".agents/skills/wavedev/SKILL.md").is_file()
    assert str(home / ".agents/skills/wavedev-onboarding") in lines
    assert str(home / ".claude/skills/wavedev-adapter") in lines
    assert not (home / ".codex").exists()


def test_user_adapter_setup_and_custom_doctor(tmp_path, monkeypatch, capsys):
    home = Path.home()
    adapters = home / ".config/wavedev/adapters"
    (adapters / "harness").mkdir(parents=True)
    (adapters / "frontend").mkdir(parents=True)
    (adapters / "harness/custom-api.py").write_text(
        'NAME = "custom-api"\nCAPS = set()\n'
        'def setup(): return "custom configured"\n'
        'def doctor():\n'
        '    import os\n'
        '    return [] if os.environ.get("CUSTOM_TOKEN") else ["missing CUSTOM_TOKEN"]\n',
        encoding="utf-8",
    )
    (adapters / "frontend/custom-ui.py").write_text(
        'NAME = "custom-ui"\nCAPS = set()\n'
        'def doctor(): return []\n',
        encoding="utf-8",
    )
    project = tmp_path / "project"
    project.mkdir()
    (project / "wavedev.toml").write_text(
        'root = true\nfrontend = "custom-ui"\n'
        '[chats.default]\nharness = "custom-api"\n[chats.cheap]\nharness = "custom-api"\n',
        encoding="utf-8",
    )
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "git").write_text("#!/bin/sh\n")
    (bin_dir / "git").chmod(0o755)
    monkeypatch.setenv("PATH", str(bin_dir))
    monkeypatch.delenv("CUSTOM_TOKEN", raising=False)
    monkeypatch.chdir(project)

    assert cli.main(["setup", "custom-api"]) == 0
    assert "custom configured" in capsys.readouterr().out
    assert cli.main(["doctor"]) == 1
    assert "missing CUSTOM_TOKEN" in capsys.readouterr().out
    monkeypatch.setenv("CUSTOM_TOKEN", "ok")
    assert cli.main(["doctor"]) == 0
    assert "ok" in capsys.readouterr().out


def _bin(tmp_path, *names):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    for name in names:
        (bin_dir / name).write_text("#!/bin/sh\n")
        (bin_dir / name).chmod(0o755)
    return bin_dir


def _run(capsys, *argv):
    code = cli.main(list(argv))
    lines = capsys.readouterr().out.splitlines()
    return code, [line for line in lines if line.startswith("FAIL")]


def test_doctor_first_run_detects_tools_and_points_to_onboarding(tmp_path, monkeypatch, capsys):
    project = Path.home() / "project"
    project.mkdir()
    (Path.home() / "wavedev.toml").write_text('frontend = "none"\n')  # Never loaded: config walks stop below HOME.
    monkeypatch.chdir(project)
    monkeypatch.setenv("PATH", str(_bin(tmp_path, "git", "codex")))
    assert cli.main(["doctor"]) == 0  # Missing default tmux/claude is not a broken install before onboarding.
    out = capsys.readouterr().out
    assert "found on PATH: git, codex" in out and "FAIL" not in out
    assert "wavedev init" in out.splitlines()[-1]  # Onboarding skill not installed yet.
    assert cli.main(["init"]) == 0
    assert "wavedev-onboarding" in (last := capsys.readouterr().out.splitlines()[-1]) and "codex" in last

    (tmp_path / "bin/codex").unlink()
    code, failures = _run(capsys, "doctor")
    assert code == 1 and len(failures) == 1 and "harness" in failures[0]

    config = Path.home() / ".config/wavedev/config.toml"
    config.parent.mkdir(parents=True)
    config.write_text("")  # Configured: defaults (tmux + claude) are now checked for real.
    code, failures = _run(capsys, "doctor")
    assert code == 1 and any("tmux" in line for line in failures) and any("claude" in line for line in failures)


def test_init_is_idempotent_and_refreshes_stale_skills(tmp_path, monkeypatch, capsys):
    project = tmp_path / "project"
    project.mkdir()
    (project / "wavedev.toml").write_text(
        'root = true\nfrontend = "none"\n[chats.default]\nharness = "codex"\n[chats.cheap]\nharness = "codex"\n')
    codex_home = tmp_path / "codex"
    monkeypatch.setenv("PATH", str(_bin(tmp_path, "git", "codex")))
    monkeypatch.setenv("CODEX_HOME", str(codex_home))
    monkeypatch.chdir(project)
    skills = Path.home() / ".agents/skills"
    snapshot = lambda: {p: p.read_bytes() for root in (skills, codex_home) for p in root.rglob("*") if p.is_file()}

    failures = _run(capsys, "init")[1]
    assert (skills / "wavedev-onboarding/SKILL.md").is_file() and (codex_home / "hooks.json").is_file()
    assert len(failures) == 1 and "/hooks" in failures[0]  # Setup ran; only the manual Codex trust step remains.
    first = snapshot()
    assert _run(capsys, "init")[1] == failures and snapshot() == first

    (skills / "wavedev-adapter/SKILL.md").write_text("old")
    failures = _run(capsys, "doctor")[1]
    assert any("stale" in line and str(skills) in line and "wavedev init" in line for line in failures)
    _run(capsys, "init")
    assert snapshot() == first

