import subprocess

import pytest

from wavedev.core import WavedevError, chats, events, guides

REPORT = "## Summary\nFinished.\n\n## Checks\nInspected results.\n"


@pytest.mark.parametrize("text", ["missing", "## Summary\n\n## Checks\nx", REPORT + "## Extra\nx", REPORT + REPORT])
def test_invalid_report_preserves_previous_report(wave, text):
    (wave / "01_feature.md").touch()
    guides.write_report(wave, "1", REPORT)
    with pytest.raises(WavedevError):
        guides.write_report(wave, "01", text)
    assert (wave / "reports/01.md").read_text() == REPORT


def test_done_requires_implementation_report_and_commit(wave):
    (wave / "01_feature.md").write_text("---\nplan: false\n---\n")
    assert guides.check_done(wave, "01")
    chats.start_guides(wave, ["1"], by=None)
    assert len(guides.check_done(wave, "01")) == 2
    guides.write_report(wave, "01", REPORT)
    assert len(guides.check_done(wave, "01")) == 1
    repo = wave.parent / "repo"
    subprocess.run(["git", "commit", "--allow-empty", "-m", "change"], cwd=repo, check=True)
    assert guides.check_done(wave, "01") == []
    (repo / "edited.py").write_text("x = 1\n")
    events.emit(wave, "file.edited", "01", "01-a", {"paths": [str(repo / "edited.py")]})
    assert guides.check_done(wave, "01") == ["edited files have uncommitted changes"]
    subprocess.run(["git", "add", "edited.py"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-qm", "edit"], cwd=repo, check=True)
    assert guides.check_done(wave, "01") == []


def test_operational_guide_allows_empty_range(wave):
    (wave / "04_ops.md").write_text("---\ncode_changes: false\nplan: false\n---\n")
    guides.write_report(wave, "4", REPORT)
    assert guides.check_done(wave, "4")
    chats.start_guides(wave, ["4"], by=None)
    assert guides.check_done(wave, "4") == []


def test_commit_off_accepts_untracked_and_tracked_changes(wave):
    (wave / "02_change.md").write_text("---\ncommit: {instruct: false}\nplan: false\n---\n")
    chats.start_guides(wave, ["2"], by=None)
    guides.write_report(wave, "2", REPORT)
    assert guides.check_done(wave, "2")
    repo = wave.parent / "repo"
    (repo / "new").write_text("new")
    assert guides.check_done(wave, "2") == []
    subprocess.run(["git", "add", "new"], cwd=repo, check=True)
    assert guides.check_done(wave, "2") == []


@pytest.mark.parametrize("directory", [True, False])
def test_report_refuses_symlinks(wave, directory):
    (wave / "01_feature.md").touch()
    sentinel = wave.parent / "01.md"
    sentinel.write_text("outside")
    reports = wave / "reports"
    if directory:
        reports.symlink_to(sentinel.parent)
    else:
        reports.mkdir()
        (reports / "01.md").symlink_to(sentinel)
    with pytest.raises(WavedevError):
        guides.write_report(wave, "01", REPORT)
    assert sentinel.read_text() == "outside"


def test_role_settings_record_effective_values_and_clear_cleanly(wave):
    (wave / "01_task.md").touch()
    (wave / "wavedev.toml").write_text('[chats.custom]\nharness = "local"\nmodel = "base:low"')
    changes = [
        ("roles.impl", " custom ", "default", "custom"),
        ("roles.impl.model", "123", "base:low", "123"),
        ("roles.impl.model", ":medium", "123", "base:medium"),
        ("roles.impl.harness", "fake", "local", "fake"),
        ("roles.impl.model", "", "base:medium", "base:low"),
        ("roles.impl.harness", "", "fake", "local"),
        ("roles.impl", "", "custom", "default"),
    ]
    for key, raw, _, _ in changes:
        guides.set_setting(wave, "1", key, raw, "manager")
        if raw == ":medium":
            assert guides.load_state(wave, "01")["overrides"]["role_overrides"]["impl"]["model"] == raw
    state = guides.load_state(wave, "01")
    assert state["overrides"] == {}
    assert [(e["key"], e["from"], e["to"], e["by"]) for e in state["settings_history"]] == [
        (key, old, new, "manager") for key, _, old, new in changes
    ]


@pytest.mark.parametrize(("key", "raw"), [
    ("roles.manager", "cheap"), ("roles.impl", "missing"), ("roles.impl.harness", "a/b"), ("roles.impl.model", ":"),
    ("roles.impl.harness", "nonexistent-adapter"),
])
def test_invalid_role_settings_do_not_persist(wave, key, raw):
    (wave / "01_task.md").touch()
    with pytest.raises(WavedevError):
        guides.set_setting(wave, "1", key, raw, None)
    assert not guides.load_state(wave, "01")["settings_history"]


def test_batch_validates_simulated_settings_for_every_guide_before_saving(wave):
    (wave / "01_first.md").touch()
    (wave / "02_second.md").write_text("---\nchats:\n  custom:\n    model: ''\n---\n")
    (wave / "wavedev.toml").write_text('[chats.custom]\nmodel = "base"')
    guides.set_setting(wave, "1", "plan", "false", None)
    before = guides.load_state(wave, "01")
    settings = {"roles.impl": "custom", "roles.impl.model": ":medium"}
    with pytest.raises(WavedevError, match="no base model"):
        guides.apply_overrides(wave, ["1", "2"], settings, "manager")
    assert guides.load_state(wave, "01") == before
    assert not (wave / ".wavedev/guides/02.json").exists()
    (wave / "02_second.md").write_text("---\nchats:\n  custom:\n    model: other\n---\n")
    entries = guides.apply_overrides(wave, ["1", "2"], settings, "manager")
    assert [entry["to"] for entry in entries] == ["custom", "base:medium", "custom", "other:medium"]
    assert guides.load_state(wave, "02")["settings_history"] == entries[2:]
