import json
import shlex
import subprocess
import sys

import pytest

from wavedev import cli
from wavedev.core import WavedevError, chats, events, guides, store, tools


def start(wave, gid, settings=""):
    (wave / f"{gid}_guide.md").write_text(f"---\nplan: false\nisolation: none\n{settings}---\n")
    worker, = chats.start_guides(wave, [gid], None)
    guides.write_report(wave, gid, "## Summary\nFinished.\n## Checks\nVerified.\n")
    return worker


def git(repo, *args):
    return subprocess.check_output(["git", *args], cwd=repo)


def claims(wave, gid):
    return json.loads(tools.call(wave, "commits", {"guide": gid}, None))


def test_done_claims_only_unowned_range_and_keeps_claim_on_reentry(wave, ready_chat):
    first, second = start(wave, "01"), start(wave, "02")
    repo = wave.parent / "repo"
    git(repo, "commit", "-qm", "first change", "--allow-empty")
    sha = git(repo, "rev-parse", "HEAD").decode().strip()
    result = json.loads(tools.call(wave, "done", {}, first))
    assert result["auto_claimed"] == [sha] and result["report"] == str(wave / "reports/01.md")
    assert claims(wave, "01") == [{"sha": sha, "shared_with": []}]
    with pytest.raises(WavedevError, match="commits"):
        tools.call(wave, "done", {}, second)
    assert claims(wave, "02") == [] and guides.load_state(wave, "02")["phase"] == "impl"
    ready_chat(first)
    chats.send(wave, "01", "Check the change again", None)
    assert json.loads(tools.call(wave, "done", {}, first))["auto_claimed"] == []
    assert guides.load_state(wave, "01")["phase"] == "done"
    rows = store.read_jsonl(wave / ".wavedev/events.jsonl")
    assert [(r["guide"], r["data"]) for r in rows if r["name"] == "commit.claimed"] == [("01", {"commits": [sha]})]
    assert [r["data"]["auto_claimed"] for r in rows if r["name"] == "guide.done"] == [[sha], []]
    git(repo, "commit", "-qm", "second change", "--allow-empty")
    tools.call(wave, "done", {}, second)
    assert claims(wave, "02") == [{"sha": git(repo, "rev-parse", "HEAD").decode().strip(), "shared_with": []}]


def test_dirty_edited_path_blocks_claim_and_done(wave):
    worker = start(wave, "01")
    repo = wave.parent / "repo"
    git(repo, "commit", "-qm", "candidate", "--allow-empty")
    (repo / "pending").touch()
    events.emit(wave, "file.edited", "01", worker, {"paths": [str(repo / "pending")]})
    before = guides.load_state(wave, "01")
    log = (wave / ".wavedev/events.jsonl").read_bytes()
    with pytest.raises(WavedevError, match="uncommitted"):
        tools.call(wave, "done", {}, worker)
    assert guides.load_state(wave, "01") == before
    assert (wave / ".wavedev/events.jsonl").read_bytes() == log


def test_patch_matches_worktree_not_index(wave):
    repo = wave.parent / "repo"
    tracked = repo / "tracked"
    tracked.write_text("original\n")
    git(repo, "add", "tracked")
    git(repo, "commit", "-qm", "tracked base")
    worker = start(wave, "01", "commit: {instruct: false}\n")
    tracked.write_text("staged\n")
    git(repo, "add", "tracked")
    tracked.write_text("working\xff\n", encoding="latin1")
    (repo / "new").write_bytes(b"new\0binary")
    status = git(repo, "status", "--porcelain")
    staged = git(repo, "diff", "--cached")
    tools.call(wave, "done", {}, worker)
    state = guides.load_state(wave, "01")
    assert state["patch"] == ".wavedev/patches/01.patch" and state["phase"] == "done"
    patch = wave / state["patch"]
    assert b"+working\xff" in patch.read_bytes() and b"diff --git a/new b/new" in patch.read_bytes()
    git(repo, "apply", "--reverse", "--check", str(patch))
    assert git(repo, "status", "--porcelain") == status and git(repo, "diff", "--cached") == staged


def test_empty_patch_allowed_only_without_required_code_changes(wave):
    worker = start(wave, "01", "commit: {instruct: false}\n")
    with pytest.raises(WavedevError, match="no changes"):
        tools.call(wave, "done", {}, worker)
    assert guides.load_state(wave, "01")["phase"] == "impl"
    for gid, settings in [("02", "commit: {instruct: false}\n"), ("03", "")]:
        worker = start(wave, gid, settings + "code_changes: false\n")
        tools.call(wave, "done", {}, worker)
        state = guides.load_state(wave, gid)
        assert state["phase"] == "done" and not state["commits"] and state["patch"] is None
    assert not list((wave / ".wavedev/patches").glob("*.patch"))


def test_cli_claims_and_removals_update_all_holders(wave, capsys):
    gids = ["01", "02", "03"]
    for gid in gids:
        (wave / f"{gid}_guide.md").touch()
    sha = git(wave.parent / "repo", "rev-parse", "HEAD").decode().strip()
    for gid in gids:
        assert cli.main(["--wave", str(wave), "commits", gid, "--add", sha[:10]]) == 0
        assert json.loads(capsys.readouterr().out)[0]["sha"] == sha
    for gid in gids:
        assert claims(wave, gid) == [{"sha": sha, "shared_with": [g for g in gids if g != gid]}]
    with pytest.raises(WavedevError):
        tools.call(wave, "commits", {"guide": "02", "remove": [sha, "bad-ref"]}, None)
    assert claims(wave, "02") == [{"sha": sha, "shared_with": ["01", "03"]}]
    assert cli.main(["--wave", str(wave), "commits", "02", "--remove", sha]) == 0
    assert not claims(wave, "02")
    assert claims(wave, "01") == [{"sha": sha, "shared_with": ["03"]}]
    assert claims(wave, "03") == [{"sha": sha, "shared_with": ["01"]}]


def test_propose_and_commit_only_selected_literal_paths(wave):
    first, second = start(wave, "01"), start(wave, "02")
    repo = wave.parent / "repo"
    name = "a[1]"
    (repo / name).write_text("selected")
    (repo / "a1").write_text("not selected")
    git(repo, "add", "a1")
    events.emit(wave, "file.edited", "01", first, {"paths": [name, "unchanged"]})
    events.emit(wave, "file.edited", "02", second, {"paths": [str(repo / name)]})
    args = {"guide": "01", "message": "selected only"}
    planner = chats.start_chat(wave, "planner")["id"]
    proposal = json.loads(tools.call(wave, "commit_propose", {"guide": "01"}, planner))
    assert proposal == {"paths": [name], "shared": {name: ["02"]}}
    for paths in ([], [""], [name, str(wave / "01_guide.md")]):
        with pytest.raises(WavedevError):
            tools.call(wave, "commit", args | {"paths": paths}, planner)
    with pytest.raises(WavedevError, match="cannot call"):
        tools.call(wave, "commit", args | {"paths": [name]}, first)
    tools.call(wave, "commit", args | {"paths": [name]}, planner)
    assert git(repo, "diff-tree", "--no-commit-id", "--name-only", "-r", "HEAD").decode().splitlines() == [name]
    assert git(repo, "diff", "--cached", "--name-only") == b"a1\n"
    sha = git(repo, "rev-parse", "HEAD").decode().strip()
    assert claims(wave, "01") == [{"sha": sha, "shared_with": []}]
    event = store.last_jsonl(wave / ".wavedev/events.jsonl")
    assert (event["name"], event["guide"], event["data"]) == ("commit.claimed", "01", {"commits": [sha]})
    (wave / "01_guide.md").write_text("---\nstatus: dropped\n---\n")
    with pytest.raises(WavedevError, match="dropped"):
        tools.call(wave, "commit", args | {"paths": ["a1"]}, planner)
    assert git(repo, "diff", "--cached", "--name-only") == b"a1\n"


def test_patch_excludes_in_repo_wave(wave):
    repo = wave.parent / "repo"
    wave = wave.rename(repo / "plans[1]")
    worker = start(wave, "01", "commit: {instruct: false}\ncode_changes: true\n")
    git(repo, "add", "--", "plans[1]/reports/01.md")
    with pytest.raises(WavedevError, match="no changes"):
        tools.call(wave, "done", {}, worker)
    (repo / "source.py").write_text("x = 1\n")
    tools.call(wave, "done", {}, worker)
    patch = (wave / ".wavedev/patches/01.patch").read_bytes()
    assert b"diff --git a/source.py b/source.py" in patch and b"plans[1]/" not in patch


def test_commit_hook_can_read_wave_status(wave):
    start(wave, "01")
    repo = wave.parent / "repo"
    (repo / "source.py").touch()
    hook = repo / ".git/hooks/pre-commit"
    cmd = [sys.executable, "-P", "-m", "wavedev", "--wave", str(wave), "status"]
    hook.write_text("#!/bin/sh\nexec " + shlex.join(cmd) + "\n")
    hook.chmod(0o755)
    subprocess.run([sys.executable, "-P", "-c",
                    "from pathlib import Path; import sys; from wavedev.core import tools; "
                    "tools.call(Path(sys.argv[1]), 'commit', "
                    "{'guide': '01', 'paths': ['source.py'], 'message': 'change'}, None)", str(wave)],
                   timeout=5, check=True)
    sha = git(repo, "rev-parse", "HEAD").decode().strip()
    assert claims(wave, "01") == [{"sha": sha, "shared_with": []}]
