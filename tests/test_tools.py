import json
import subprocess

import pytest

from wavedev.core import WavedevError, chats, guides, store, tools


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
