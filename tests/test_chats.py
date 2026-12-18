import gzip
import json
import os
import shlex
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event

import pytest

from wavedev.core import WavedevError, chats, events, git, guides, prompts, store


def native(wave, cid, name, data, *, launch=None):
    env = {"WAVEDEV_CHAT": cid, "WAVEDEV_WAVE": str(wave),
           "WAVEDEV_LAUNCH": launch or store.read_json(wave / ".wavedev/local/handles.json")[cid]["launch"]}
    chats.hook("fake", name, json.dumps(data), env)


def test_hooks_transition_plan_and_route_answer(wave, fake_frontend):
    (wave / "01_feature.md").write_text("# Feature")
    cid, = chats.start_guides(wave, ["1"], by="manager")
    record = chats.read(wave, cid)
    assert (cid, record["role"], record["profile"], record["guide"]) == ("01-a", "plan", "default", "01")
    assert guides.load_state(wave, "01")["chats"] == [cid]
    plan_start = guides.load_state(wave, "01")["seen"]["plan_start"]
    assert plan_start and plan_start == guides.load_state(wave, "01")["seen"]["last_sent"]
    assert record["session"] and guides.load_state(wave, "01")["base"] is None
    pane = fake_frontend()["panes"][chats.handle(wave, cid)]
    assert pane["argv"] == ["sh", str(wave / f".wavedev/local/run/{cid}.sh")]
    assert pane["cwd"] == str(wave.parent / "repo") and pane["session"] == "wave-wave"
    with pytest.raises(WavedevError):
        chats.start_guides(wave, ["01"], by="manager")
    native(wave, cid, "chat.started", {"session": record["session"], "transcript_path": "/private/log"})
    native(wave, cid, "chat.started", {"session": "other", "transcript_path": "/nested/log"}, launch="old")
    assert chats.read(wave, cid)["session"] == record["session"]
    assert store.read_json(wave / ".wavedev/local/handles.json")[cid]["transcript_path"] == "/private/log"
    assert "/private/log" not in (wave / ".wavedev/events.jsonl").read_text()
    native(wave, cid, "plan.approved", {"plan": "approved plan"})
    state = guides.load_state(wave, "01")
    assert (state["phase"], state["isolation"], state["base"]) == ("impl", "none", git.head(git.repo(wave)))
    assert state["seen"]["plan_approved"] == state["seen"]["impl_start"] == plan_start
    assert (wave / ".wavedev/plans/01.md").read_text() == "approved plan"
    assert chats.read(wave, cid)["role"] == "impl"
    native(wave, cid, "file.edited", {"paths": ["src/file", "src/file"]})
    assert guides.load_state(wave, "01")["edited"] == {"src/file": [cid]}
    native(wave, cid, "chat.waiting", {"kind": "form", "question": {"items": [{"q": "which?"}]}})
    assert chats.question(wave, "1") == {"chat": cid, "status": "waiting", "question": {"kind": "form", "items": [{"q": "which?"}]}}
    chats.send(wave, "01", "choice $2", by="planner")
    pane = fake_frontend()["panes"][chats.handle(wave, cid)]
    assert pane["keys"] == ["Escape", "Enter"] and "choice $2" in pane["submitted"][-1]
    assert pane["typed"][-1] != "choice $2"


@pytest.fixture
def detached_respawns(monkeypatch):
    # Deliver detached approval hooks explicitly, leaving git and other subprocesses alone.
    scheduled = []
    popen = subprocess.Popen

    def defer_respawn(argv, **kwargs):
        if argv[-3:] == ["hook", "fake", "respawn"]:
            scheduled.append(kwargs["env"]["WAVEDEV_CHAT"])
        else:
            return popen(argv, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", defer_respawn)
    return scheduled


@pytest.mark.parametrize("harness", ["fake", "other"])
def test_approval_respawns_for_role_overrides_on_same_profile(wave, harness, detached_respawns):
    (wave / "01_feature.md").touch()
    with (wave / ".wavedev/config.toml").open("a") as out:
        out.write('\n[role_overrides.impl]\nprompt = "impl template"\ninclude = ["impl rule"]\n')
    if harness == "other":
        adapter = Path.home() / ".config/wavedev/adapters/harness/other.py"
        adapter.parent.mkdir(parents=True)
        shutil.copyfile(Path(__file__).parent / "fakes/harness/fake.py", adapter)
    overrides = {"roles.impl.model": ":medium", "roles.impl.harness": harness}
    cid, = chats.start_guides(wave, ["01"], by=None, overrides=overrides)
    original = chats.read(wave, cid)
    assert original["model"] == "opus:high" and original["harness"] == "fake"
    native(wave, cid, "plan.approved", {"plan": "approved"})
    assert detached_respawns == [cid]
    assert store.read_json(wave / ".wavedev/local/handles.json")[cid]["respawn"] is True
    native(wave, cid, "respawn", {})
    current = guides.load_state(wave, "01")["chats"][-1]
    impl = chats.read(wave, current)
    assert impl["role"] == "impl" and impl["profile"] == original["profile"]
    assert (impl["model"], impl["harness"]) == ("opus:medium", harness)
    assert (current == cid) == (harness == "fake")
    script = (wave / f".wavedev/local/run/{current}.sh").read_text()
    if harness == "fake":
        assert f"resume {cid} --prompt" in script
        assert "Plan approved. Implement it.\n\nimpl rule" in script and "impl template" not in script
    else:
        assert f"start {current} --prompt" in script
        assert "impl template\n\nimpl rule" in script


def test_approval_hands_over_missing_impl_includes(wave):
    (wave / "01_feature.md").touch()
    (wave / "shared.md").write_text("shared rule")
    with (wave / ".wavedev/config.toml").open("a") as out:
        out.write("""
[profiles.default.roles]
impl = "builder"
[chats.builder]
harness = "fake"
model = "opus:high"
include = ["impl chat rule", "shared rule", "impl role rule $guide"]
prompt = "new impl template"
[role_overrides.plan]
include = ["@shared.md"]
[role_overrides.impl]
include = ["impl role rule $guide", "shared rule"]
prompt = "role impl template"
""")
    cid, = chats.start_guides(wave, ["1"], by=None)
    assert "shared rule" in (wave / f".wavedev/local/run/{cid}.sh").read_text()

    chats.impl(wave, "1", by="planner")

    script = (wave / f".wavedev/local/run/{cid}.sh").read_text()
    assert f"resume {cid} --prompt" in script
    assert "Plan approved. Implement it.\n\nimpl role rule 01\n\nimpl chat rule" in script
    assert script.count("impl role rule 01") == 1
    assert "shared rule" not in script and "impl template" not in script


@pytest.mark.parametrize("plan_include", [None, "impl rule", "@shared.md"])
def test_native_approval_resumes_only_for_missing_impl_includes(wave, detached_respawns, plan_include):
    (wave / "01_feature.md").touch()
    (wave / "shared.md").write_text("impl rule")
    with (wave / ".wavedev/config.toml").open("a") as out:
        out.write(f"""
[role_overrides.impl]
include = ["impl rule"]
[role_overrides.plan]
include = {json.dumps([plan_include] if plan_include else [])}
""")
    cid, = chats.start_guides(wave, ["1"], by=None)
    native(wave, cid, "plan.approved", {"plan": "approved"})
    assert guides.load_state(wave, "01")["phase"] == "impl"
    script = wave / f".wavedev/local/run/{cid}.sh"
    assert detached_respawns == ([] if plan_include == "impl rule" else [cid])
    if detached_respawns:
        native(wave, cid, "respawn", {})
    text = script.read_text()
    if plan_include:
        assert f"start {cid} --prompt" in text
    else:
        assert f"resume {cid} --prompt" in text
        assert "Plan approved. Implement it.\n\nimpl rule" in text


def test_native_approval_is_recorded_before_reading_impl_include(wave, detached_respawns):
    (wave / "01_feature.md").touch()
    with (wave / ".wavedev/config.toml").open("a") as out:
        out.write('\n[role_overrides.impl]\ninclude = ["@missing.md"]\n')
    cid, = chats.start_guides(wave, ["1"], by=None)

    native(wave, cid, "plan.approved", {"plan": "approved"})

    assert guides.load_state(wave, "01")["phase"] == "impl"
    assert (wave / ".wavedev/plans/01.md").read_text() == "approved"
    assert detached_respawns == [cid]


def test_open_adopted_planner_only_reuses_own_live_pane(wave, monkeypatch):
    chats.adopt(wave, ("fake", "existing"))
    frontend = chats.load_adapter("frontend", "fake", guides.settings(wave, None), wave)
    pane = frontend.open("existing", "planner", "planner", ["sh"], wave)
    events.set_handle(wave, "planner", handle=pane, frontend="fake")
    monkeypatch.setenv("FAKE_PANE", "different")
    with pytest.raises(WavedevError, match="already open"):
        chats.open_argv(wave, "planner")
    monkeypatch.setenv("FAKE_PANE", pane)
    assert "resume planner --prompt" in Path(chats.open_argv(wave, "planner")[1]).read_text()
    assert chats.handle(wave, "planner") == pane


def test_reopen_preserves_initial_adoption_prompt(wave, fake_frontend, monkeypatch):
    monkeypatch.setenv("WAVEDEV_CHATS__DEFAULT__INCLUDE", '["adoption instructions"]')
    chats.adopt(wave, ("fake", "existing"))
    (wave / ".wavedev/local/run/planner.sh").write_text("replaced after adoption")
    assert chats.reopen(wave, "planner") == "planner"
    pane = fake_frontend()["panes"][chats.handle(wave, "planner")]
    assert "adoption instructions" in Path(pane["argv"][1]).read_text()
    assert chats.read(wave, "planner")["status"] == "working"
    chats.prune(wave, ["planner"], by=None)
    chats.reopen(wave, "planner")
    assert "adoption instructions" not in Path(pane["argv"][1]).read_text()


def test_manager_rejects_symlinked_index(wave):
    outside = wave.parent / "private"
    outside.write_text("not for the manager")
    (wave / "00_index.md").symlink_to(outside)
    with pytest.raises(WavedevError, match="unsafe index file"):
        chats.start_chat(wave, "manager")
    assert not (wave / ".wavedev/local/run/manager.sh").exists()


def test_failed_batch_start_does_not_change_guide_settings(wave):
    (wave / "01_first.md").touch()
    (wave / "02_started.md").touch()
    chats.start_guides(wave, ["2"], by=None)
    with pytest.raises(WavedevError, match="guide 02 already started"):
        chats.start_guides(wave, ["1", "2"], by=None, overrides={"roles.impl.model": "new"})
    for gid in ("01", "02"):
        state = guides.load_state(wave, gid)
        assert not state["overrides"] and not state["settings_history"]
    assert guides.load_state(wave, "01")["phase"] == "todo"


def test_ask_fallback_uses_live_worker_overrides(wave, monkeypatch):
    monkeypatch.setenv("WAVEDEV_CHATS__DEFAULT__HARNESS", "claude")
    monkeypatch.setenv("WAVEDEV_CHATS__CHEAP__HARNESS", "claude")
    (wave / "01_feature.md").touch()
    overrides = {"plan": "false", "roles.impl.harness": "fake", "roles.impl.model": "worker-model"}
    cid, = chats.start_guides(wave, ["1"], by=None, overrides=overrides)
    answer = json.loads(chats.ask(wave, cid, "Which model?"))
    assert answer["model"] == "worker-model"
    assert answer["session"] == chats.read(wave, cid)["session"]


@pytest.mark.parametrize("harness", ["fake", "other"])
def test_ask_uses_compatible_profile_without_touching_live_chat(wave, monkeypatch, harness):
    (wave / "01_feature.md").touch()
    cid, = chats.start_guides(wave, ["1"], by=None)
    record = chats.read(wave, cid)
    root = wave / ".wavedev"
    with (root / "config.toml").open("a") as config:
        config.write(f'''
[profiles.default.roles]
ask = "query"
[chats.query]
harness = "{harness}"
model = "query-model"
args = ["--interactive"]
prompt = "replaced role template"
include = ["ask chat rule"]
env = {{PROFILE_ENV = "query", WAVEDEV_CHAT = "forbidden"}}
[role_overrides.ask]
prompt = "replaced ask template"
include = ["ask role rule"]
''')
    monkeypatch.setenv("WAVEDEV_WAVE", str(wave))
    monkeypatch.delenv("PROFILE_ENV", raising=False)
    paths = [root / "events.jsonl", root / "local/handles.json", *root.glob("chats/*.json")]
    before = {path: path.read_bytes() for path in paths}
    question = "What about '$x' and $(whoami)?"
    answer = json.loads(chats.ask(wave, "1", question))
    assert question in answer["prompt"] and cid in answer["prompt"]
    assert answer["prompt"].endswith("ask role rule\n\nask chat rule" if harness == "fake" else "ask role rule")
    assert answer["session"] == record["session"] and answer["cwd"] == record["cwd"]
    assert answer["wave_env"] == [] and answer["unlocked"]
    expected = ("query-model", "query") if harness == "fake" else (record["model"], None)
    assert (answer["model"], answer["profile_env"]) == expected
    assert all(path.read_bytes() == data for path, data in before.items())
    assert list(root.glob("chats/*.json")) == [root / f"chats/{cid}.json"]
    assert not list((root / "local/run").glob("ask-*"))


def test_ask_rejects_missing_session_and_failed_or_empty_fork(wave):
    record = chats.start_chat(wave, "manager")
    with pytest.raises(WavedevError, match="fork failed"):
        chats.ask(wave, "manager", "FAIL_ASK")
    with pytest.raises(WavedevError, match="no answer"):
        chats.ask(wave, "manager", "EMPTY_ASK")
    assert not list((wave / ".wavedev/local/run").glob("ask-*"))
    store.write_json(wave / ".wavedev/chats/manager.json", record | {"session": None})
    with pytest.raises(WavedevError, match="manager has no session"):
        chats.ask(wave, "manager", "Ready?")


@pytest.mark.parametrize("kind", ["plan", "permission", "unknown"])
def test_send_never_confirms_a_waiting_prompt(wave, fake_frontend, kind):
    (wave / "01_feature.md").touch()
    cid, = chats.start_guides(wave, ["1"], by=None)
    native(wave, cid, "chat.waiting", {"kind": kind})
    with pytest.raises(WavedevError):
        chats.send(wave, "1", "continue", by="planner")
    pane = fake_frontend()["panes"][chats.handle(wave, cid)]
    assert pane["typed"] == pane["keys"] == []
    # A pane that looks dead must not resume the session with the text either.
    chats.load_adapter("frontend", "fake", guides.settings(wave, None), wave).close(chats.handle(wave, cid))
    with pytest.raises(WavedevError):
        chats.send(wave, "1", "continue", by="planner")
    assert len(fake_frontend()["panes"]) == 1
    assert not any(e["name"] == "message.sent" for e in store.read_jsonl(wave / ".wavedev/events.jsonl"))


def test_permission_notice_keeps_pending_plan_for_impl(wave):
    (wave / "01_feature.md").touch()
    cid, = chats.start_guides(wave, ["1"], by=None)
    native(wave, cid, "plan.proposed", {"plan": "do it"})
    native(wave, cid, "chat.waiting", {"kind": "permission", "question": "approve the plan?"})
    assert chats.read(wave, cid)["question"] == {"kind": "plan", "text": "do it"}
    chats.impl(wave, "01", by="user")
    approved = [e for e in store.read_jsonl(wave / ".wavedev/events.jsonl") if e["name"] == "plan.approved"]
    assert approved[-1]["data"]["plan"] == "do it"


def test_layout_rejects_bad_modes_and_unsupported_frontends(wave, monkeypatch):
    chats.start_chat(wave, "manager")
    with pytest.raises(WavedevError):
        chats.layout(wave, "diagonal", None)
    monkeypatch.setenv("WAVEDEV_FRONTEND", "none")
    with pytest.raises(WavedevError, match="none"):
        chats.layout(wave, "side", None)


def test_prune_done_and_send_reopen(wave, fake_frontend):
    (wave / "03_ops.md").write_text("---\nplan: false\n---\n")
    cid, = chats.start_guides(wave, ["03"], by=None)
    chats.start_chat(wave, "manager")
    chats.start_chat(wave, "planner")
    with pytest.raises(WavedevError):
        chats.start_chat(wave, "manager")
    events.emit(wave, "chat.idle", "03", cid)
    assert chats.prune(wave, None, by=None) == []
    events.emit(wave, "guide.done", "03", cid, {"head": git.head(git.repo(wave))})
    old = chats.handle(wave, cid)
    assert chats.prune(wave, None, by=None) == [cid]
    assert chats.read(wave, cid)["ended"] and not fake_frontend()["panes"][old]["alive"]
    assert chats.send(wave, "3", "inspect again", by=None) == cid
    chat = chats.read(wave, cid)
    assert chat["ended"] is None and chat["status"] == "working"
    assert guides.load_state(wave, "03")["phase"] == "impl"
    panes = fake_frontend()["panes"]
    assert old != chats.handle(wave, cid)
    script = Path(panes[chats.handle(wave, cid)]["argv"][1])
    assert "resume" in script.read_text() and "inspect again" in script.read_text()
    assert panes[chats.handle(wave, "manager")]["typed"] == []
    notice, = fake_frontend()["status"]
    assert "guide.done" in notice and str(wave / "reports/03.md") in notice
    assert panes[chats.handle(wave, "planner")]["typed"] == []


def test_wrapper_runs_exit_hook_and_logs_bad_input(wave, monkeypatch):
    binary = wave.parent / "fake-agent"
    binary.symlink_to(shutil.which("true"))
    monkeypatch.setenv("PATH", f"{binary.parent}:{os.environ['PATH']}")
    (wave / "01_env.md").write_text("---\nplan: false\n---\n")
    config = wave / ".wavedev/config.toml"
    config.write_text(config.read_text() + '''\n[chats.default.env]\nGREETING = "not $(touch bad)"\n[chats.default.files]\n"nested/extra" = "@input.txt"\n''')
    (wave / "input.txt").write_text("attachment")
    cid, = chats.start_guides(wave, ["1"], by=None)
    local = wave / ".wavedev/local"
    script = local / f"run/{cid}.sh"
    assert (local / f"run/{cid}/nested/extra").read_text() == "attachment"
    assert "export GREETING=" + shlex.quote("not $(touch bad)") in script.read_text()
    subprocess.run(["sh", script], cwd=wave, check=True)
    assert chats.read(wave, cid)["status"] == "exited"
    native(wave, cid, "exit", {})
    assert [e["name"] for e in store.read_jsonl(wave / ".wavedev/events.jsonl")].count("chat.ended") == 1
    chats.hook("fake", "broken", "not JSON", {"WAVEDEV_CHAT": cid, "WAVEDEV_WAVE": str(wave)})
    assert "broken" in (local / "hook-errors.log").read_text()


def test_impl_command_resumes_and_dropped_worker_refuses_mutation(wave):
    path = wave / "01_guide.md"
    path.touch()
    cid, = chats.start_guides(wave, ["1"], by=None)
    chats.impl(wave, "1", by="planner")
    assert guides.load_state(wave, "01")["phase"] == "impl"
    assert "resume" in (wave / f".wavedev/local/run/{cid}.sh").read_text()
    path.write_text("---\nstatus: dropped\n---\n")
    with pytest.raises(WavedevError):
        chats.send(wave, cid, "hi", by=None)


def test_prompt_layering_includes_and_commit_rules(wave):
    directory = wave.parent / "wavedev-prompts"
    directory.mkdir()
    (directory / "impl.md").write_text("project $guide")
    (wave / "personal").write_text("include $guide")
    cfg = {"commit": {"instruct": True, "rules": "commit $guide"}}
    settings = {"include": ["@personal"]}
    variables = {"guide": "03"}
    assert prompts.render(wave, "impl", cfg, settings, variables).splitlines()[::2] == ["project 03", "include 03", "commit 03"]
    local = wave / ".wavedev/prompts"
    local.mkdir()
    (local / "impl.md").write_text("wave")
    assert prompts.render(wave, "impl", cfg, {}, variables).startswith("wave")
    assert prompts.render(wave, "impl", cfg, {"prompt": "@personal"}, variables).startswith("include 03")


@pytest.mark.parametrize(("extra", "env", "expected"), [
    ("", {}, ("stock 01", "role 01")),
    ("", {"WAVEDEV_CHATS__DEFAULT__INCLUDE": '["chat $guide"]'}, ("stock 01", "role 01", "chat 01")),
    ('prompt = "role template"', {}, ("role template", "role 01")),
    ('prompt = "role template"', {"WAVEDEV_CHATS__DEFAULT__PROMPT": "chat template"}, ("chat template", "role 01")),
    ('[profiles.fast.role_overrides.impl]\ninclude = ["fast rule"]\nprompt = "@fast.md"',
     {"WAVEDEV_PROFILE": "fast"}, ("fast template", "fast rule")),
])
def test_role_prompt_layers_at_launch(wave, monkeypatch, extra, env, expected):
    (wave / "01_feature.md").write_text("---\nplan: false\n---\n")
    (wave / "role.md").write_text("role $guide")
    (wave / "fast.md").write_text("fast template")
    templates = wave / ".wavedev/prompts"
    templates.mkdir(exist_ok=True)
    (templates / "impl.md").write_text("stock $guide")
    with (wave / ".wavedev/config.toml").open("a") as out:
        out.write(f'\n[role_overrides.impl]\ninclude = ["@role.md"]\n{extra}\n')
    for key, value in env.items():
        monkeypatch.setenv(key, value)

    cid, = chats.start_guides(wave, ["1"], by=None)

    script = (wave / f".wavedev/local/run/{cid}.sh").read_text()
    prompt = "\n\n".join(expected)
    assert f"--prompt {shlex.quote(prompt)} 3<&0" in script


def test_read_refuses_record_with_wrong_identity(wave):
    store.write_json(wave / ".wavedev/chats/planner.json", {"id": "../outside"})
    with pytest.raises(WavedevError):
        chats.read(wave, "planner")


def test_failed_respawn_blocks_send_until_impl_retry(wave, fake_frontend, ready_chat):
    (wave / "01_task.md").touch()
    cid, = chats.start_guides(wave, ["1"], by=None)
    config = wave / ".wavedev/config.toml"
    original = config.read_text()
    config.write_text(original + '\n[chats.default.env]\n"bad-key" = "value"\n')
    with pytest.raises(WavedevError, match="bad-key"):
        chats.impl(wave, "1", by=None)
    config.write_text(original)
    with pytest.raises(WavedevError, match="impl 01"):
        chats.send(wave, cid, "premature", by=None)
    chats.impl(wave, "1", by=None)
    ready_chat(cid)
    chats.send(wave, cid, "ready", by=None)
    assert fake_frontend()["panes"][chats.handle(wave, cid)]["typed"] == ["ready"]
    assert [e["name"] for e in store.read_jsonl(wave / ".wavedev/events.jsonl")].count("plan.approved") == 1
    with pytest.raises(WavedevError):
        chats.impl(wave, "1", by=None)


def test_stale_exit_after_reopen(wave):
    cid = chats.start_chat(wave, "planner")["id"]
    handles = wave / ".wavedev/local/handles.json"
    env = {"WAVEDEV_CHAT": cid, "WAVEDEV_WAVE": str(wave),
           "WAVEDEV_LAUNCH": store.read_json(handles)[cid].get("launch")}
    chats.prune(wave, [cid], by=None)
    chats.reopen(wave, cid)
    pane = chats.handle(wave, cid)
    chats.hook("fake", "exit", "", env)
    assert chats.handle(wave, cid) == pane and chats.read(wave, cid)["status"] == "idle"
    env["WAVEDEV_LAUNCH"] = store.read_json(handles)[cid]["launch"]
    chats.hook("fake", "exit", "", env)
    assert chats.handle(wave, cid) is None and chats.read(wave, cid)["status"] == "exited"


@pytest.mark.parametrize("parent", [True, False])
def test_launch_refuses_symlinked_script(wave, parent):
    run = wave / ".wavedev/local/run"
    outside = wave.parent / "outside"
    outside.mkdir()
    sentinel = outside / "planner.sh"
    sentinel.write_text("untouched")
    if parent:
        run.symlink_to(outside, target_is_directory=True)
    else:
        run.mkdir()
        (run / sentinel.name).symlink_to(sentinel)
    with pytest.raises(WavedevError):
        chats.start_chat(wave, "planner")
    assert sentinel.read_text() == "untouched" and list(outside.iterdir()) == [sentinel]


def test_mismatched_harness_cannot_close_chat(wave):
    cid = chats.start_chat(wave, "planner")["id"]
    local = wave / ".wavedev/local"
    env = {"WAVEDEV_CHAT": cid, "WAVEDEV_WAVE": str(wave),
           "WAVEDEV_LAUNCH": store.read_json(local / "handles.json")[cid].get("launch")}
    chats.hook("claude", "exit", "", env)
    assert chats.handle(wave, cid) and chats.read(wave, cid)["status"] == "working"
    assert "claude" in (local / "hook-errors.log").read_text()


def test_opaque_pid_handle_uses_owning_frontend(wave, monkeypatch, fake_frontend, ready_chat):
    cid = chats.start_chat(wave, "manager")["id"]
    old = chats.handle(wave, cid)
    chats.prune(wave, [cid], by=None)
    pane = "pid:custom"
    state = fake_frontend()
    state["panes"][pane] = state["panes"].pop(old) | {"alive": True}
    Path(os.environ["FAKE_FRONTEND"]).write_text(json.dumps(state))
    monkeypatch.setenv("FAKE_PANE", pane)
    assert "pid" not in chats.open_argv(wave, cid)
    ready_chat(cid)
    assert chats.layout(wave, "tabs", [cid]) == [cid]
    monkeypatch.setenv("WAVEDEV_FRONTEND", "none")
    chats.send(wave, cid, "hello", by=None)
    assert fake_frontend()["panes"][pane]["typed"] == ["hello"]


def test_respawn_follows_current_session_for_ask_and_export(wave, ready_chat):
    (wave / "01_task.md").touch()
    cid, = chats.start_guides(wave, ["01"], None)
    old = ready_chat(cid)["WAVEDEV_LAUNCH"]
    chats.impl(wave, "01", None)
    new_path = wave.parent / "continuation.jsonl"
    new_path.write_bytes(b'{"turn":"continued"}\n')
    native(wave, cid, "chat.started", {"session": "continued", "transcript_path": str(new_path)})
    native(wave, cid, "chat.started", {"session": "stale", "transcript_path": "/old.jsonl"}, launch=old)
    native(wave, cid, "chat.session_switched", {"previous_session": "continued", "session": "stale"}, launch=old)
    assert json.loads(chats.ask(wave, cid, "Which session?"))["session"] == "continued"
    chats.prune(wave, [cid], None)
    transcript = chats.read(wave, cid)["transcript"]
    assert gzip.decompress((wave / transcript).read_bytes()) == new_path.read_bytes()


@pytest.mark.parametrize("silent_dismiss", [False, True])
def test_back_to_back_sends_dismiss_only_the_pending_form(wave, ready_chat, fake_frontend, monkeypatch, silent_dismiss):
    cid = chats.start_chat(wave, "manager")["id"]
    ready_chat(cid)
    native(wave, cid, "chat.waiting", {"kind": "form", "question": "Which?"})
    if silent_dismiss:
        monkeypatch.setattr(chats, "_FORM_DISMISS_TIMEOUT", 0)
        frontend = fake_frontend()
        frontend["panes"][chats.handle(wave, cid)]["silent_dismiss"] = True
        Path(os.environ["FAKE_FRONTEND"]).write_text(json.dumps(frontend))
    chats.send(wave, cid, "first", None)
    native(wave, cid, "chat.idle", {})
    chats.send(wave, cid, "second", None)
    pane = fake_frontend()["panes"][chats.handle(wave, cid)]
    assert pane["submitted"] == ["first", "second"]
    assert pane["keys"] == ["Escape", "Enter", "Enter"]
    sent = [e for e in store.read_jsonl(wave / ".wavedev/events.jsonl") if e["name"] == "message.sent"]
    assert [event["data"]["confirmed"] for event in sent] == [True, True]


def test_send_during_respawn_never_pastes_before_ready(wave, fake_frontend, ready_chat, monkeypatch):
    (wave / "01_task.md").touch()
    cid, = chats.start_guides(wave, ["01"], None)
    ready_chat(cid)
    chats.impl(wave, "01", None)
    monkeypatch.setattr(chats, "_READY_TIMEOUT", 0.02)
    with pytest.raises(WavedevError, match="has not started"):
        chats.send(wave, cid, "premature", None)
    assert fake_frontend()["panes"][chats.handle(wave, cid)]["typed"] == []
    ready_chat(cid)
    assert chats.send(wave, cid, "now ready", None) == cid


@pytest.mark.parametrize("dropped", [1, 3])
def test_send_retries_enter_but_not_the_paste(wave, ready_chat, fake_frontend, monkeypatch, dropped):
    cid = chats.start_chat(wave, "manager")["id"]
    ready_chat(cid)
    native(wave, cid, "chat.idle", {})
    monkeypatch.setattr(chats, "_SUBMIT_WAITS", (0.01, 0.01, 0.01))
    handle = chats.handle(wave, cid)
    frontend = fake_frontend()
    frontend["panes"][handle]["ignore_enter"] = dropped
    Path(os.environ["FAKE_FRONTEND"]).write_text(json.dumps(frontend))
    if dropped == 1:
        chats.send(wave, cid, "one draft", None)
    else:
        with pytest.raises(WavedevError, match="did not confirm"):
            chats.send(wave, cid, "one draft", None)
    pane = fake_frontend()["panes"][handle]
    assert pane["typed"] == ["one draft"]
    assert pane["keys"] == ["Enter"] * min(3, dropped + 1)
    sent = [e["data"]["confirmed"] for e in store.read_jsonl(wave / ".wavedev/events.jsonl")
            if e["name"] == "message.sent"]
    assert sent == ([True] if dropped == 1 else [])


def test_busy_harness_without_submit_hook_does_not_retry(wave, ready_chat, fake_frontend):
    cid = chats.start_chat(wave, "manager")["id"]
    ready_chat(cid)
    chats.send(wave, cid, "while working", None)
    pane = fake_frontend()["panes"][chats.handle(wave, cid)]
    assert pane["submitted"] == ["while working"] and pane["keys"] == ["Enter"]
    assert store.last_jsonl(wave / ".wavedev/events.jsonl")["data"]["confirmed"] is False


@pytest.mark.parametrize("kind", [None, "form", "permission"])
def test_revise_plan_refuses_without_a_pending_plan(wave, ready_chat, fake_frontend, kind):
    (wave / "01_task.md").touch()
    cid, = chats.start_guides(wave, ["01"], None)
    ready_chat(cid)
    if kind:
        native(wave, cid, "chat.waiting", {"kind": kind, "question": "Waiting"})
    with pytest.raises(WavedevError, match="no pending plan"):
        chats.send(wave, cid, "revise it", None, revise_plan=True)
    assert not (wave / f".wavedev/local/run/{cid}/plan-revision.json").exists()
    pane = fake_frontend()["panes"][chats.handle(wave, cid)]
    assert pane["typed"] == pane["keys"] == []


def test_revise_plan_refuses_unsupported_harness(wave, fake_frontend):
    (wave / "01_task.md").touch()
    cid, = chats.start_guides(wave, ["01"], None, overrides={"roles.plan.harness": "claude"})
    local = store.read_json(wave / ".wavedev/local/handles.json")[cid]
    env = {"WAVEDEV_CHAT": cid, "WAVEDEV_WAVE": str(wave), "WAVEDEV_LAUNCH": local["launch"]}
    chats.hook("claude", "PreToolUse", '{"tool_name":"ExitPlanMode","tool_input":{"plan":"draft"}}', env)
    with pytest.raises(WavedevError, match="claude does not support plan revision"):
        chats.send(wave, cid, "revise it", None, revise_plan=True)
    assert not (wave / f".wavedev/local/run/{cid}/plan-revision.json").exists()
    pane = fake_frontend()["panes"][chats.handle(wave, cid)]
    assert pane["typed"] == pane["keys"] == []


@pytest.mark.parametrize("response", ["wrong-id", "stale-session", "close-only"])
def test_revise_plan_requires_a_current_matching_receipt(wave, ready_chat, monkeypatch, response):
    (wave / "01_task.md").touch()
    cid, = chats.start_guides(wave, ["01"], None)
    ready_chat(cid)
    native(wave, cid, "plan.proposed", {"plan": "draft"})
    monkeypatch.setattr(chats, "_SUBMIT_WAITS", (0.6,))
    directory = wave / f".wavedev/local/run/{cid}"
    mailbox = directory / "plan-revision.json"

    def consume():
        tick = Event()
        for _ in range(120):
            try:
                request = json.loads(mailbox.read_text())
                break
            except FileNotFoundError:
                tick.wait(0.005)
        else:
            pytest.fail("no plan revision request")
        if response == "stale-session":
            native(wave, cid, "chat.session_switched",
                   {"previous_session": request["session"], "session": "replacement"})
        elif response == "close-only":
            native(wave, cid, "chat.prompt", {})
        else:
            store.replace_file(directory / f"plan-revision-{request['request_id']}.receipt", b"wrong-id")

    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(consume)
        error = "changed during plan revision" if response == "stale-session" else "did not confirm plan revision"
        with pytest.raises(WavedevError, match=error):
            chats.send(wave, cid, "revise it", None, revise_plan=True)
        future.result()
    assert not mailbox.exists() and not list(directory.glob("*.receipt"))
    assert guides.load_state(wave, "01")["phase"] == "plan"
    assert not {"message.sent", "plan.approved"} & {
        row["name"] for row in store.read_jsonl(wave / ".wavedev/events.jsonl")
    }
