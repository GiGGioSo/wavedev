import os
import subprocess
from datetime import datetime, timedelta

import pytest

from wavedev.core import WavedevError, store
from wavedev.core.wave import create, find_wave, load_guides, parse_front_matter, set_front_matter, write_pointer


def test_load_guides(tmp_path):
    text = "---\ndepends_on: [1]\nsplit_from: 02\nprofile: deep\n---\n# Details\n"
    (tmp_path / "03_ship.md").write_text(text)
    (tmp_path / "00_index.md").write_text("# Index")
    (tmp_path / "01_first.md").write_text("No metadata\n")
    first, ship = load_guides(tmp_path)
    assert (first.id, first.status, first.meta) == ("01", "active", {})
    assert (ship.id, ship.title, ship.depends_on, ship.split_from) == ("03", "ship", ["01"], "02")
    meta, body = parse_front_matter(text)
    assert meta == ship.meta == {"depends_on": [1], "split_from": 2, "profile": "deep"}
    assert body == "# Details\n"
    assert parse_front_matter(body) == ({}, body)


def test_front_matter_refuses_symlinked_guide(wave):
    sentinel = wave.parent / "outside.md"
    sentinel.write_text("# Outside\n")
    (wave / "01_guide.md").symlink_to(sentinel)
    guide, = load_guides(wave)
    with pytest.raises(WavedevError):
        set_front_matter(guide.path, {"status": "dropped"})
    assert sentinel.read_text() == "# Outside\n"


def test_update_front_matter_preserves_other_text(tmp_path):
    old, new = [tmp_path / name for name in ("01_existing.md", "02_new.md")]
    old.write_text("---\n# owner\nprofile: deep\nstatus: active  # keep\n---\nText\n")
    new.write_text("# New\n")
    set_front_matter(old, {"status": "dropped", "dropped_reason": "moved: #2"})
    set_front_matter(new, {"split_from": "01"})
    first, second = load_guides(tmp_path)
    assert (first.status, first.dropped_reason, first.meta["profile"]) == ("dropped", "moved: #2", "deep")
    assert (second.split_from, second.meta["split_from"]) == ("01", "01")
    assert '# owner\nprofile: deep\nstatus: "dropped"  # keep\n' in old.read_text()
    assert parse_front_matter(new.read_text())[1] == "# New\n"


def test_empty_front_matter_and_unset_fields(tmp_path):
    (tmp_path / "01_empty.md").write_text("---\n---\n")
    (tmp_path / "02_unset.md").write_text(
        "---\nmerged_into:\nsplit_from:\ndepends_on:\ndropped_reason:\nstatus:\n---\n"
    )
    empty, unset = load_guides(tmp_path)
    assert empty.meta == {}
    for guide in (empty, unset):
        assert (guide.status, guide.merged_into, guide.split_from, guide.depends_on,
                guide.dropped_reason) == ("active", "", "", [], "")


@pytest.mark.parametrize("gid", ["00", "01"])
def test_duplicate_ids_name_both_files(tmp_path, gid):
    files = [tmp_path / f"{gid}_{name}.md" for name in ("one", "two")]
    for path in files:
        path.touch()
    with pytest.raises(WavedevError) as exc:
        load_guides(tmp_path)
    assert all(path.name in str(exc.value) for path in files)


@pytest.mark.parametrize("front", ["status: hidden", "- list", "bad: ["])
def test_bad_front_matter_names_source(tmp_path, front):
    (tmp_path / "05_invalid.md").write_text(f"---\n{front}\n---\n")
    with pytest.raises(WavedevError, match=r"05_invalid\.md"):
        load_guides(tmp_path)


@pytest.mark.parametrize("share", [True, False])
def test_create_wave(tmp_path, share, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    for key in list(os.environ):
        if key.startswith("WAVEDEV_"):
            monkeypatch.delenv(key)
    config = tmp_path / ".config/wavedev/config.toml"
    config.parent.mkdir(parents=True)
    config.write_text(f"share_transcripts = {str(share).lower()}\n")
    wave = tmp_path / "delivery"
    record = create(wave, repo=tmp_path)
    directory = wave / ".wavedev"
    assert store.read_json(directory / "wave.json") == record
    assert record["id"] == "delivery" and record["repo"] == str(tmp_path)
    assert datetime.fromisoformat(record["created"]).utcoffset() == timedelta(0)
    assert record["planner"] is None and record["manager"] is None
    ignored = (directory / ".gitignore").read_text().splitlines()
    assert {"history.git/", "local/"}.issubset(ignored)
    assert ("transcripts/" in ignored) == (not share)
    with pytest.raises(WavedevError):
        create(wave, repo=tmp_path / "different")
    assert store.read_json(directory / "wave.json") == record
    assert [event["name"] for event in store.read_jsonl(directory / "events.jsonl")] == ["wave.created"]


def test_discovery_precedence_and_linked_worktree(tmp_path):
    repo = tmp_path / "repo"
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.org",
                    "-c", "commit.gpgsign=false", "commit", "-qm", "init", "--allow-empty"], cwd=repo, check=True)
    linked = tmp_path / "linked"
    subprocess.run(["git", "worktree", "add", "-q", "--detach", str(linked)], cwd=repo, check=True)
    subdir = repo / "src"
    subdir.mkdir()
    explicit, env_wave, local, active = [tmp_path / name for name in ("arg", "env", "repo/local", "active")]
    for wave in (explicit, env_wave, local, active):
        store.write_json(wave / ".wavedev/wave.json", {"id": wave.name})
    write_pointer(repo, active)
    assert find_wave(subdir, env={}) == find_wave(linked, env={}) == active
    cwd = local / "nested"
    cwd.mkdir()
    env = {"WAVEDEV_WAVE": str(env_wave)}
    assert find_wave(cwd, str(explicit), env) == explicit
    assert find_wave(cwd, env=env) == env_wave
    assert find_wave(cwd, env={}) == local
    with pytest.raises(WavedevError, match="not a wave"):
        find_wave(cwd, str(tmp_path), env)
    with pytest.raises(WavedevError, match="not a wave"):
        find_wave(cwd, env={"WAVEDEV_WAVE": str(tmp_path)})
    (active / ".wavedev/wave.json").unlink()
    with pytest.raises(WavedevError, match="not a wave"):
        find_wave(linked, env={})
