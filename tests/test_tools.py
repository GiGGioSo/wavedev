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


def test_planner_amend_reaches_worker_once(wave, fake_frontend):
    path = wave / "01_feature.md"
    path.write_text("---\nplan: false\n---\n# Feature\n")
    planner = chats.start_chat(wave, "planner")["id"]
    worker, = chats.start_guides(wave, ["1"], planner)
    seen = guides.load_state(wave, "01")["seen"]
    assert seen["impl_start"] and seen["impl_start"] == seen["last_sent"]

    question = events.emit(wave, "chat.waiting", "01", worker, {"kind": "form", "question": "Which input?"})
    path.write_text(path.read_text() + "Accept unsigned input.\n")
    amend = {"kind": "amend", "guides": ["01"], "why": "Negative values are invalid", "question": "1"}
    change = json.loads(tools.call(wave, "record_change", amend, planner))
    assert change["by"] == {"chat": planner}
    assert change["question"] == {"chat": worker, "event": question["seq"]}
    assert "behind" in tools.call(wave, "status", {}, planner)

    update = {"target": "01", "guide_update": True}
    tools.call(wave, "send", update, planner)
    pane = fake_frontend()["panes"][chats.handle(wave, worker)]
    assert pane["keys"] == ["Escape"]
    assert "+Accept unsigned input." in pane["typed"][-1] and amend["why"] in pane["typed"][-1]
    assert guides.load_state(wave, "01")["seen"]["last_sent"] == change["versions"]["01"][1] != seen["last_sent"]
    assert "behind" not in tools.call(wave, "status", {}, planner)
    with pytest.raises(WavedevError, match="not behind"):
        tools.call(wave, "send", update, planner)
