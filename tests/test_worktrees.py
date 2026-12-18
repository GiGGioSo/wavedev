import shutil
from pathlib import Path

import pytest

from wavedev import cli
from wavedev.core import WavedevError, chats, git, guides, store, tools


def guide(wave, gid, fields):
    path = wave / f"{gid}_guide.md"
    path.write_text(f"---\n{fields}\n---\n")
    return path


def test_guide_worktrees_branch_from_first_dependency(wave, fake_frontend):
    guide(wave, "01", "plan: false\nisolation: guide")
    guide(wave, "02", 'plan: false\nisolation: guide\ndepends_on: ["01"]')
    cid, = chats.start_guides(wave, ["1"], by=None)
    root = git.repo(wave)
    directory = root / ".wavedev-worktrees/wave"
    state = guides.load_state(wave, "01")
    assert state["phase"] == chats.read(wave, cid)["role"] == "impl"
    cwd = directory / "01"
    assert state["worktree"] == "01" and state["base"] == git.head(cwd) == git.head(root)
    assert state["branch"] == git.run(cwd, "branch", "--show-current").stdout.strip() == "wavedev/wave/01"
    assert chats.read(wave, cid)["cwd"] == fake_frontend()["panes"][chats.handle(wave, cid)]["cwd"] == str(cwd)
    git.run(cwd, "commit", "--allow-empty", "-m", "dependency")
    chats.start_guides(wave, ["2"], by=None)
    assert guides.load_state(wave, "02")["base"] == git.head(directory / "02") == git.head(cwd) != git.head(root)
    assert (root / ".git/info/exclude").read_text().splitlines().count("/.wavedev-worktrees/wave/") == 1
    assert not git.run(root, "status", "--porcelain").stdout


def test_wave_worktree_reuse_and_explicit_removal(wave, capsys):
    for gid in ("01", "02"):
        guide(wave, gid, "plan: false\nisolation: wave")
    cid, other = chats.start_guides(wave, ["1", "2"], by=None)
    cwd = Path(chats.read(wave, cid)["cwd"])
    branch = "wavedev/wave/wave"
    assert str(cwd) == chats.read(wave, other)["cwd"] and cwd.name == "wave"
    assert git.run(cwd, "branch", "--show-current").stdout.strip() == branch
    (cwd / "dirty").touch()
    with pytest.raises(WavedevError):
        git.remove_worktree(wave, None, delete_branch=True)
    assert (cwd / "dirty").is_file()
    (cwd / "dirty").unlink()
    assert cli.main(["--wave", str(wave), "worktree", "remove"]) == 0
    assert capsys.readouterr().out.strip() == str(cwd) and not cwd.exists()
    assert git.run(git.repo(wave), "rev-parse", branch).stdout.strip() == guides.load_state(wave, "01")["base"]
    with pytest.raises(WavedevError):
        git.remove_worktree(wave, None, False)


def test_approval_changes_profile_in_existing_worktree(wave, fake_frontend):
    guide(wave, "01", "isolation: guide\nroles: {plan: default, impl: cheap}\n"
          "chats: {default: {model: thinker}, cheap: {model: builder}}")
    cid, = chats.start_guides(wave, ["1"], by=None)
    record = chats.read(wave, cid)
    pane = chats.handle(wave, cid)
    cwd = git.repo(wave) / ".wavedev-worktrees/wave/01"
    assert record["cwd"] == fake_frontend()["panes"][pane]["cwd"] == str(cwd)
    assert (record["profile"], record["model"]) == ("default", "thinker")
    chats.impl(wave, "1", by=None)
    state = guides.load_state(wave, "01")
    assert state["isolation"] == "guide" and state["chats"] == [cid]
    new = chats.read(wave, cid)
    assert new["session"] == record["session"] and new["profile"] == "cheap" and new["role"] == "impl"
    assert new["model"] == "builder"
    assert chats.handle(wave, cid) == pane
    assert fake_frontend()["panes"][pane]["cwd"] == new["cwd"] == str(cwd)
    assert f"fake-agent resume {cid}" in Path(fake_frontend()["panes"][pane]["argv"][1]).read_text()
    assert cli.main(["worktree", "remove", "1", "--delete-branch", "--wave", str(wave)]) == 0
    assert not cwd.exists() and not git.run(git.repo(wave), "branch", "--list", state["branch"]).stdout


@pytest.mark.parametrize("isolation", ["guide", "wave"])
def test_observed_approval_stays_in_worktree_without_respawn(wave, fake_frontend, ready_chat, isolation):
    guide(wave, "01", f"isolation: {isolation}")
    cid, = chats.start_guides(wave, ["1"], by=None)
    env = ready_chat(cid)
    pane = chats.handle(wave, cid)
    cwd = git.repo(wave) / ".wavedev-worktrees/wave" / ("01" if isolation == "guide" else "wave")
    assert fake_frontend()["panes"][pane]["cwd"] == chats.read(wave, cid)["cwd"] == str(cwd)
    assert guides.load_state(wave, "01")["base"] is None
    with pytest.raises(WavedevError, match="isolation"):
        guides.set_setting(wave, "01", "isolation", "none", None)
    with pytest.raises(WavedevError, match="worktree"):
        guides.set_setting(wave, "01", "profile", "default", None)
    chats.hook("fake", "plan.approved", '{"plan":"go"}', env)
    state = guides.load_state(wave, "01")
    assert state["base"] == git.head(cwd) and (wave / ".wavedev/plans/01.md").read_text() == "go"
    assert fake_frontend()["panes"][pane]["cwd"] == chats.read(wave, cid)["cwd"] == str(cwd)
    assert store.read_json(wave / ".wavedev/local/handles.json")[cid]["launch"] == env["WAVEDEV_LAUNCH"]


def test_switching_harness_starts_fresh_chat_in_original_pane(wave, fake_frontend):
    path = Path.home() / ".config/wavedev/adapters/harness/alternate.py"
    path.parent.mkdir(parents=True)
    path.symlink_to(Path(__file__).parent.resolve() / "fakes/harness/fake.py")
    guide(wave, "01", "isolation: guide\ncode_changes: false\nroles: {impl: cheap}\n"
          "chats: {cheap: {harness: alternate, model: test-model}}")
    cid, = chats.start_guides(wave, ["1"], by=None)
    pane = chats.handle(wave, cid)
    chats.impl(wave, "1", by=None)
    assert guides.load_state(wave, "01")["chats"] == [cid, "01-b"]
    new = chats.read(wave, "01-b")
    assert (new["harness"], new["role"], new["model"]) == ("alternate", "impl", "test-model")
    assert new["session"] != chats.read(wave, cid)["session"]
    assert chats.handle(wave, cid) is None and chats.handle(wave, "01-b") == pane
    assert "fake-agent start 01-b" in Path(fake_frontend()["panes"][pane]["argv"][1]).read_text()
    report = {"text": "## Summary\nImplemented.\n## Checks\nVerified.\n"}
    tools.call(wave, "report", report, new["id"])
    with pytest.raises(WavedevError):
        tools.call(wave, "report", report, cid)
    with pytest.raises(WavedevError):
        tools.call(wave, "done", {}, cid)
    tools.call(wave, "done", {}, new["id"])
    assert guides.load_state(wave, "01")["phase"] == "done"


def test_approval_of_closed_pane_updates_reopen_directory(wave, fake_frontend):
    guide(wave, "01", "isolation: guide")
    cid, = chats.start_guides(wave, ["1"], by=None)
    chats.prune(wave, [cid], by=None)
    chats.impl(wave, "1", by=None)
    cwd = git.repo(wave) / ".wavedev-worktrees/wave/01"
    assert chats.read(wave, cid)["cwd"] == str(cwd)
    chats.reopen(wave, "1")
    assert fake_frontend()["panes"][chats.handle(wave, cid)]["cwd"] == str(cwd)


def test_failed_worktree_creation_does_not_start_guide(wave):
    guide(wave, "01", "isolation: guide")
    path = git.repo(wave) / ".wavedev-worktrees/wave/01"
    path.mkdir(parents=True)
    with pytest.raises(WavedevError):
        chats.start_guides(wave, ["1"], by=None)
    assert guides.load_state(wave, "01")["phase"] == "todo"
    assert not list((wave / ".wavedev/chats").glob("01-*.json"))


def test_legacy_plan_chat_is_replaced_not_resumed_in_new_directory(wave, fake_frontend, ready_chat):
    guide(wave, "01", "isolation: none")
    cid, = chats.start_guides(wave, ["01"], None)
    env = ready_chat(cid)
    pane = chats.handle(wave, cid)
    assert chats.read(wave, cid)["cwd"] == str(git.repo(wave))
    # 1.3.0 did not persist isolation while the worker was planning.
    guides.save_state(wave, guides.load_state(wave, "01") | {"isolation": None})
    guide(wave, "01", "isolation: guide")
    chats.hook("fake", "plan.proposed", '{"plan":"the approved plan"}', env)
    chats.impl(wave, "01", None)

    old, new = guides.load_state(wave, "01")["chats"]
    assert old == cid and chats.read(wave, old)["status"] == "exited"
    assert chats.handle(wave, old) is None and chats.handle(wave, new) == pane
    cwd = git.repo(wave) / ".wavedev-worktrees/wave/01"
    assert Path(fake_frontend()["panes"][pane]["cwd"]) == Path(chats.read(wave, new)["cwd"]) == cwd
    script = Path(fake_frontend()["panes"][pane]["argv"][1]).read_text()
    assert f"fake-agent start {new}" in script and ".wavedev/plans/01.md" in script
    assert (wave / ".wavedev/plans/01.md").read_text() == "the approved plan"


@pytest.mark.parametrize("blocked", [None, "dirty", "committed", "diverged"])
def test_plan_approval_refreshes_only_clean_untouched_worktrees(wave, blocked):
    guide(wave, "01", "plan: false\nisolation: guide")
    guide(wave, "02", 'isolation: guide\ndepends_on: ["01"]')
    dep, dependent = chats.start_guides(wave, ["01", "02"], None)
    source, cwd = (Path(chats.read(wave, c)["cwd"]) for c in (dep, dependent))
    initial = git.head(cwd)
    assert initial == git.head(source)
    if blocked == "dirty":
        (cwd / "keep").touch()
    elif blocked == "committed":
        git.run(cwd, "commit", "--allow-empty", "-m", "worker commit")
    elif blocked == "diverged":
        git.run(source, "switch", "--orphan", "rewritten")
        git.run(source, "commit", "--allow-empty", "-m", "new root")
        git.run(source, "branch", "-f", "wavedev/wave/01", "HEAD")
    if blocked != "diverged":
        (source / "dependency").write_text("done")
        git.run(source, "add", "dependency")
        git.run(source, "commit", "-m", "finish dependency")
    before = git.head(cwd)
    target = git.run(source, "rev-parse", "refs/heads/wavedev/wave/01").stdout.strip()
    assert target != initial

    chats.impl(wave, "02", None)

    assert guides.load_state(wave, "02")["base"] == git.head(cwd) == (before if blocked else target)
    approval, = [e for e in store.read_jsonl(wave / ".wavedev/events.jsonl") if e["name"] == "plan.approved"]
    if blocked:
        assert approval["data"]["worktree_refresh"].startswith("skipped:")
    else:
        assert (cwd / "dependency").read_text() == "done"


def test_worktrees_mix_isolation_and_survive_removal(wave):
    guide(wave, "01", "plan: false\nisolation: guide")
    guide(wave, "02", 'plan: false\nisolation: guide\ndepends_on: ["01"]')
    guide(wave, "03", "plan: false\nisolation: wave")
    guide(wave, "04", "plan: false\nisolation: wave")
    chats.start_guides(wave, ["1"], by=None)
    git.remove_worktree(wave, "01", delete_branch=True)
    chats.start_guides(wave, ["2"], by=None)
    assert guides.load_state(wave, "02")["base"] == git.head(git.repo(wave))
    chats.start_guides(wave, ["3"], by=None)  # guide 02's branch still exists: isolation modes mix
    tree = git.repo(wave) / ".wavedev-worktrees/wave/wave"
    git.run(tree, "commit", "--allow-empty", "-m", "wave work")
    git.remove_worktree(wave, None, delete_branch=False)
    chats.start_guides(wave, ["4"], by=None)
    assert guides.load_state(wave, "04")["base"] == git.head(tree) != git.head(git.repo(wave))
    assert guides.load_state(wave, "04")["branch"] == "wavedev/wave/wave"


def test_relocated_repo_drives_git_and_reopened_chat(wave, fake_frontend):
    guide(wave, "01", "plan: false")
    cid, = chats.start_guides(wave, ["01"], None)
    chats.prune(wave, [cid], None)
    original = git.repo(wave)
    relocated = shutil.copytree(original, wave.parent / "copy")
    git.run(relocated, "commit", "--allow-empty", "-m", "relocated")
    (wave / "wavedev.toml").write_text('repo = "../copy"\n')
    chats.reopen(wave, cid)
    assert fake_frontend()["panes"][chats.handle(wave, cid)]["cwd"] == str(relocated)
    guide(wave, "02", "plan: false")
    chats.start_guides(wave, ["02"], None)
    assert guides.load_state(wave, "02")["base"] == git.head(relocated) != git.head(original)


@pytest.mark.parametrize("explicit", [False, True])
def test_plan_repo_precedence(wave, fake_frontend, explicit, monkeypatch):
    monkeypatch.chdir(wave.parent)
    fresh = wave.parent / "fresh"
    configured = Path.home() / "configured"
    configured.mkdir()
    (wave.parent / "wavedev.toml").write_text('repo = "~/configured"\n' + (wave / ".wavedev/config.toml").read_text())
    repo = wave.parent / "repo" if explicit else configured
    flags = ["--repo", str(repo)] if explicit else []
    assert cli.main(["plan", str(fresh), *flags]) == 0
    assert store.read_json(fresh / ".wavedev/wave.json")["repo"] == str(repo)
    assert fake_frontend()["panes"][chats.handle(fresh, "planner")]["cwd"] == str(repo)
