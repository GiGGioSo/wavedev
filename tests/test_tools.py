import json
import subprocess

import pytest

from wavedev.core import WavedevError, chats, events, guides, store, tools


def test_done_checks_report_and_commits_before_recording_head(wave):
    (wave / "01_feature.md").write_text("---\nplan: false\n---\n")
    worker, = chats.start_guides(wave, ["01"], None)
    with pytest.raises(WavedevError):
        tools.call(wave, "done", {}, worker)
    with pytest.raises(WavedevError):
        tools.call(wave, "report", {"text": "just a summary"}, worker)
    report = "## Summary\nImplemented feature.\n\n## Checks\nExercised feature.\n"
    tools.call(wave, "report", {"text": report}, worker)
    assert (wave / "reports/01.md").read_text().strip() == report.strip()
    with pytest.raises(WavedevError):
        tools.call(wave, "done", {}, worker)
    assert guides.load_state(wave, "01")["phase"] == "impl"

    repo = chats.read(wave, worker)["cwd"]
    subprocess.run(["git", "commit", "--allow-empty", "-qm", "implement feature"], cwd=repo, check=True)
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()
    tools.call(wave, "done", {}, worker)
    state = guides.load_state(wave, "01")
    assert (state["phase"], state["head"]) == ("done", head)
    events = store.read_jsonl(wave / ".wavedev/events.jsonl")
    done, = [row for row in events if row["name"] == "guide.done"]
    assert (done["guide"], done["chat"], done["data"]["head"]) == ("01", worker, head)

    assert json.loads(tools.call(wave, "events", {"since": events[0]["seq"], "limit": 1}, None)) == events[1:2]
    assert json.loads(tools.call(wave, "events", {"limit": 1}, None)) == events[-1:]


def test_planner_amend_reaches_worker_once(wave, fake_frontend, ready_chat):
    path = wave / "01_feature.md"
    path.write_text("---\nplan: false\n---\n# Feature\n")
    planner = chats.start_chat(wave, "planner")["id"]
    worker, = chats.start_guides(wave, ["1"], planner)
    ready_chat(worker)
    seen = guides.load_state(wave, "01")["seen"]
    assert seen["impl_start"] and seen["impl_start"] == seen["last_sent"]

    question = events.emit(wave, "chat.waiting", "01", worker, {"kind": "form", "question": "Which input?"})
    path.write_text(path.read_text() + "Accept unsigned input.\n")
    amend = {"kind": "amend", "guides": ["01"], "why": "Negative values are invalid", "question": "1"}
    change = json.loads(tools.call(wave, "record_change", amend, planner))
    assert change["by"] == {"chat": planner}
    assert change["question"] == {"chat": worker, "event": question["seq"]}
    assert "behind" in tools.call(wave, "status", {}, planner)

    update = {"target": "01", "guide_update": True, "text": "Confirm the bounds too."}
    tools.call(wave, "send", update, planner)
    pane = fake_frontend()["panes"][chats.handle(wave, worker)]
    assert pane["keys"] == ["Escape", "Enter"]
    delivered, = pane["submitted"]
    assert amend["why"] in delivered
    assert delivered.index("+Accept unsigned input.") < delivered.index(update["text"])
    assert store.last_jsonl(wave / ".wavedev/events.jsonl")["name"] == "guide_update.sent"
    assert guides.load_state(wave, "01")["seen"]["last_sent"] == change["versions"]["01"][1] != seen["last_sent"]
    assert "behind" not in tools.call(wave, "status", {}, planner)
    with pytest.raises(WavedevError, match="not behind"):
        tools.call(wave, "send", update, planner)


def test_guide_update_requires_every_unsent_reason(wave, fake_frontend, ready_chat):
    guide = wave / "01_feature.md"
    guide.write_text("---\nplan: false\n---\n# Feature\n")
    other = wave / "02_other.md"
    other.write_text("# Other\n")
    cid, = chats.start_guides(wave, ["01"], None)
    ready_chat(cid)
    before = guides.load_state(wave, "01")["seen"]["last_sent"]
    guide.write_text(guide.read_text() + "First edit.\n")
    tools.call(wave, "status", {}, None)
    guide.write_text(guide.read_text() + "Second edit.\n")
    other.write_text("# Unrelated edit\n")
    request = {"target": "01", "guide_update": True}
    with pytest.raises(WavedevError, match="changes without reasons") as refused:
        tools.call(wave, "send", request, None)
    pending = json.loads(tools.call(wave, "changes", {}, None))
    ids = [row["id"] for row in pending
           if row["guides"] == ["01"] and not row["why"] and row["versions"]["01"][1] != before]
    unrelated = [row["id"] for row in pending if row["guides"] == ["02"] and not row["why"]]
    assert len(ids) == 2 and ", ".join(ids) in str(refused.value)
    assert unrelated and not any(cid in str(refused.value) for cid in unrelated)
    request["text"] = "Read these together."
    with pytest.raises(WavedevError, match=", ".join(ids)):
        tools.call(wave, "send", request, None)
    handle = chats.handle(wave, cid)
    assert fake_frontend()["panes"][handle]["typed"] == []
    assert guides.load_state(wave, "01")["seen"]["last_sent"] == before
    for change, reason in zip(ids, ("First reason", "Second reason"), strict=True):
        tools.call(wave, "why", {"change": change, "text": reason}, None)
    tools.call(wave, "send", request, None)
    delivered, = fake_frontend()["panes"][handle]["submitted"]
    assert "First reason" in delivered and "Second reason" in delivered
    assert delivered.index("+Second edit.") < delivered.index(request["text"])
    assert guides.load_state(wave, "01")["seen"]["last_sent"] != before


def test_record_change_rejects_unknown_kind_with_valid_list(wave):
    schema, = tools.schemas(["record_change"])
    kinds = schema["inputSchema"]["properties"]["kind"]["enum"]
    assert set(kinds) == {"amend", "add", "split", "merge", "drop", "index"}
    with pytest.raises(WavedevError) as exc:
        tools.call(wave, "record_change", {"kind": "edit", "guides": ["01"], "why": "Correct the guide"}, None)
    assert ", ".join(kinds) in str(exc.value)


def test_set_records_effective_value_and_keeps_frozen_isolation(wave):
    (wave / "01_task.md").write_text("---\nplan: false\ncommit:\n  instruct: false\n---\n")
    manager = chats.start_chat(wave, "manager")["id"]
    args = {"guide": "1", "key": "commit.instruct", "value": "true"}
    entry = json.loads(tools.call(wave, "set", args, manager))
    state = guides.load_state(wave, "01")
    assert state["overrides"] == {"commit": {"instruct": True}}
    assert state["settings_history"] == [entry]
    assert entry.pop("ts")
    assert entry == {"key": "commit.instruct", "from": False, "to": True, "by": manager}
    assert guides.settings(wave, guides.lookup(wave, "1"))["commit"]["instruct"] is True

    worker, = chats.start_guides(wave, ["1"], manager)
    with pytest.raises(WavedevError):
        tools.call(wave, "set", args | {"value": "false"}, worker)
    with pytest.raises(WavedevError):
        tools.call(wave, "set", {"guide": "1", "key": "isolation", "value": "guide"}, manager)
    with (wave / ".wavedev/config.toml").open("a") as config:
        config.write('[profiles.moved]\nworktrees_dir = "{repo}/elsewhere"\n')
    with pytest.raises(WavedevError):
        tools.call(wave, "set", {"guide": "1", "key": "profile", "value": "moved"}, manager)
    assert guides.load_state(wave, "01")["settings_history"] == state["settings_history"]


def test_set_rejects_unsafe_keys_bad_values_and_dropped_guides(wave):
    (wave / "01_task.md").touch()
    for key, raw in [("on", "[]"), ("commit.rules", "@/private"), ("plan", "1"),
                     ("code_changes", '"false"'), ("isolation", "repo"), ("profile", "unknown")]:
        with pytest.raises(WavedevError):
            guides.set_setting(wave, "1", key, raw, None)
    (wave / "01_task.md").write_text("---\nstatus: dropped\n---\n")
    with pytest.raises(WavedevError):
        guides.set_setting(wave, "1", "code_changes", "false", None)
    assert not guides.load_state(wave, "01")["settings_history"]


def test_layout_orders_live_chats_and_requires_all_explicit_targets(wave, fake_frontend):
    for gid in ("01", "02", "03"):
        (wave / f"{gid}_task.md").touch()
    second, first, closed = chats.start_guides(wave, ["2", "1", "3"], None)
    chats.prune(wave, [closed], None)
    chats.start_chat(wave, "manager")
    chats.start_chat(wave, "planner")
    ordered = ["planner", "manager", first, second]
    result = tools.call(wave, "layout", {"mode": "tiled"}, "manager")
    assert result.splitlines() == ordered
    with pytest.raises(WavedevError):
        chats.layout(wave, "side", ["1", "3"])
    assert fake_frontend()["layouts"] == [
        {"mode": "tiled", "handles": [chats.handle(wave, cid) for cid in ordered]}]


def test_dropped_worker_cannot_report_or_finish(wave):
    (wave / "01_feature.md").write_text("---\nplan: false\ncode_changes: false\n---\n")
    worker, = chats.start_guides(wave, ["01"], None)
    report = {"text": "## Summary\nImplemented.\n## Checks\nVerified.\n"}
    tools.call(wave, "report", report, worker)
    tools.call(wave, "record_change", {"kind": "drop", "guides": ["01"], "why": "obsolete"}, None)
    with pytest.raises(WavedevError):
        tools.call(wave, "report", report, worker)
    with pytest.raises(WavedevError):
        tools.call(wave, "done", {}, worker)
    assert guides.load_state(wave, "01")["phase"] == "impl"


def test_start_tool_model_and_harness_apply_to_plan_and_impl_and_echo_launch(wave):
    (wave / "01_feature.md").touch()
    out = tools.call(wave, "start", {
        "guides": ["01"], "model": "sol:medium", "harness": "fake",
        "overrides": {"roles.impl.model": "sol:low"},
    }, None)
    assert out == "01-a (plan: harness=fake model=sol:medium)"
    assert chats.read(wave, "01-a")["model"] == "sol:medium"
    assert guides.load_state(wave, "01")["overrides"]["role_overrides"] == {
        "plan": {"harness": "fake", "model": "sol:medium"},
        "impl": {"harness": "fake", "model": "sol:low"},
    }
