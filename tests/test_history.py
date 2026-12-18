import json
import subprocess

import pytest

from wavedev.core import WavedevError, events, history, store, tools
from wavedev.core.wave import create, load_guides


def _tracked(wave):
    return subprocess.run(["git", f"--git-dir={wave}/.wavedev/history.git", "ls-files"],
                          capture_output=True, text=True, check=True).stdout.split()


def _drift(wave):
    with store.lock(wave):
        history.snapshot(wave)
    return history.changes(wave)


def test_store_tracks_only_human_files_with_baseline(tmp_path):
    wave = tmp_path / "wave"
    (wave / "reports").mkdir(parents=True)
    (wave / "00_index.md").write_text("index\n")
    (wave / "01_auth.md").write_text("auth\n")
    (wave / "reports/01.md").write_text("report\n")
    (wave / "notes.txt").write_text("scratch\n")
    create(wave, tmp_path)
    assert sorted(_tracked(wave)) == ["00_index.md", "01_auth.md", "reports/01.md"]
    assert _drift(wave) == []
    (wave / "findings").mkdir()
    (wave / "findings/R1.md").write_text("finding\n")
    assert _drift(wave) == []  # committed, but findings are not guide changes
    assert "findings/R1.md" in _tracked(wave)


def test_drift_is_attributed_to_editing_chat_or_user(wave):
    (wave / "01_auth.md").write_text("v1\n")
    (wave / "02_api.md").write_text("v1\n")
    _drift(wave)
    store.write_json(wave / ".wavedev/chats/planner.json", {"id": "planner", "cwd": str(wave)})
    (wave / "01_auth.md").write_text("v2\n")
    events.emit(wave, "file.edited", None, "planner", {"paths": ["01_auth.md"]})
    (wave / "02_api.md").write_text("v2\n")
    (wave / "03_new.md").write_text("new\n")
    rows = {row["guides"][0]: row for row in _drift(wave)[2:]}
    assert {gid: (row["kind"], row["why"], row["by"]) for gid, row in rows.items()} == {
        "01": ("drift", None, {"chat": "planner"}),
        "02": ("drift", None, {"user": True}),
        "03": ("add", None, {"user": True}),
    }
    before, after = rows["01"]["versions"]["01"]
    assert history.version(wave, "01", before) + 1 == history.version(wave, "01", after) == 2
    assert rows["03"]["versions"]["03"][0] is None


def test_merge_split_drop_write_front_matter_and_separate_drift(wave):
    (wave / "01_auth.md").write_text("---\n# owner: me\nprofile: deep\n---\nauth\n")
    (wave / "02_login.md").write_text("login\n")
    (wave / "03_api.md").write_text("api\n")
    _drift(wave)
    (wave / "03_api.md").write_text("api edited\n")
    merge = history.record(wave, "merge", ["2"], "same scope", {"chat": "planner"}, merged_into="1")
    assert merge["guides"] == ["02", "01"] and merge["merged_into"] == "01"
    unrelated = history.changes(wave, "03")[-1]
    assert (unrelated["kind"], unrelated["why"]) == ("drift", None)
    assert "# owner: me\nprofile: deep\n" in (wave / "01_auth.md").read_text()
    (wave / "04_api_more.md").write_text("more\n")
    history.record(wave, "split", ["3", "4"], "too big", {"user": True}, split_from="3")
    history.record(wave, "drop", ["4"], "not needed", {"user": True})
    guides = {g.id: g for g in load_guides(wave)}
    assert (guides["02"].status, guides["02"].merged_into, guides["02"].dropped_reason) == ("dropped", "01", "same scope")
    assert guides["01"].status == "active"
    assert (guides["03"].split_from, guides["04"].split_from) == ("", "03")
    assert (guides["04"].status, guides["04"].dropped_reason) == ("dropped", "not needed")
    assert [row["kind"] for row in history.changes(wave, "04")] == ["split", "drop"]


def test_record_resolves_caught_drift_and_refuses_empty_change(wave):
    (wave / "01_auth.md").write_text("v1\n")
    history.set_why(wave, _drift(wave)[-1]["id"], "initial guide")
    with pytest.raises(WavedevError):
        history.record(wave, "amend", ["01"], "nothing", {"user": True})
    (wave / "01_auth.md").write_text("v2\n")
    drift = _drift(wave)[-1]
    question = {"chat": "01-a", "event": 7}
    entry = history.record(wave, "amend", ["01"], "API returns 409", {"chat": "planner"}, question)
    expected = (drift["id"], "amend", "API returns 409", {"chat": "planner"}, question)
    fields = ("id", "kind", "why", "by", "question")
    assert tuple(entry[k] for k in fields) == tuple(history.changes(wave, "01")[-1][k] for k in fields) == expected
    assert "resolved" not in entry
    with pytest.raises(WavedevError):
        history.record(wave, "amend", ["01"], "again", {"user": True})


def test_record_change_tool_returns_all_resolved_rows_without_persisting_batch(wave):
    edits = [wave / "01_auth.md", wave / "02_api.md"]
    for path in edits:
        path.write_text("original\n")
    history.record(wave, "add", ["01", "02"], "Initial scope", {"user": True})

    pending = []
    for path in edits:
        path.write_text("revised\n")
        pending.append(_drift(wave)[-1])
    reason = "The endpoint contract changed"
    result = json.loads(tools.call(wave, "record_change",
                                  {"kind": "amend", "guides": ["02", "01"], "why": reason}, None))
    expected = [row | {"kind": "amend", "why": reason, "by": {"user": True}} for row in reversed(pending)]
    assert result == expected[-1] | {"resolved": expected}
    changes = json.loads(tools.call(wave, "changes", {}, None))
    assert changes[-2:] == expected[::-1]
    assert all("resolved" not in row for row in store.read_jsonl(wave / ".wavedev/changes.jsonl"))


def test_record_refuses_unwritable_front_matter_and_unknown_versions(wave):
    path = wave / "01_auth.md"
    path.write_text("---\n{profile: deep}\n---\nauth\n")
    with pytest.raises(WavedevError):
        history.record(wave, "drop", ["01"], "gone", {"user": True})
    assert path.read_text() == "---\n{profile: deep}\n---\nauth\n"
    assert history.version(wave, "01", "0" * 40) == 0  # shared seen.* SHA missing from a fresh store
