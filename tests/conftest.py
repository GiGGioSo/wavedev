import ctypes
import fcntl
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from wavedev.core.wave import create

# Run the slowest individual tests and modules first (LPT scheduling) so every xdist worker
# starts a heavy test at t=0 and finishes with tiny unit tests (zero tail idle time).
_SLOWEST_TESTS = {
    "test_tern_blocks": 0,
    "test_local_install": 1,
    "test_combines_only_claimed_commits_and_saved_patches_using_done_versions": 2,
    "test_layout": 3,
    "test_commit_hook_can_read_wave_status": 4,
    "test_empty_patch_allowed_only_without_required_code_changes": 5,
    "test_one_undeliverable_section_does_not_block_others": 6,
    "test_validates_snapshots_and_routes_only_nonempty_guide_sections": 7,
    "test_done_claims_only_unowned_range_and_keeps_claim_on_reentry": 8,
    "test_worktrees_mix_isolation_and_survive_removal": 9,
}

_SLOW_MODULES = {
    "test_tern.py": 10,
    "test_reviews.py": 11,
    "test_commits.py": 12,
    "test_tmux.py": 13,
    "test_worktrees.py": 14,
    "test_triggers.py": 15,
    "test_none.py": 16,
    "test_cli.py": 17,
    "test_history.py": 18,
    "test_tools.py": 19,
    "test_up.py": 20,
    "test_chats.py": 21,
}

_CLONEFILE = None
if sys.platform == "darwin":
    try:
        _CLONEFILE = ctypes.CDLL("libc.dylib", use_errno=True).clonefile
        _CLONEFILE.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint32]
        _CLONEFILE.restype = ctypes.c_int
    except (OSError, AttributeError):
        _CLONEFILE = None


def _copy_tree(src: Path, dst: Path) -> None:
    if _CLONEFILE is not None and _CLONEFILE(os.fsencode(src), os.fsencode(dst), 0) == 0:
        return
    shutil.copytree(src, dst, copy_function=shutil.copyfile)


def pytest_xdist_auto_num_workers(config):
    # Focused single-file/nodeid, --pdb, or -s runs skip xdist worker spawn overhead.
    if getattr(config.option, "usepdb", False) or getattr(config.option, "capture", None) == "no":
        return 0
    targets = [arg for arg in config.args if not arg.startswith("-")]
    if len(targets) == 1 and ("::" in targets[0] or Path(targets[0]).is_file()):
        return 0
    return min(os.cpu_count() or 1, 10)


def pytest_configure(config):
    # Run once in the controller so xdist workers inherit the fast git PATH and env.
    if not os.environ.get("PYTEST_XDIST_WORKER"):
        if sys.platform == "darwin" and shutil.which("git") == "/usr/bin/git":
            try:
                probe = subprocess.run(["xcrun", "-f", "git"], capture_output=True, text=True)
            except OSError:
                probe = None
            resolved = probe.stdout.strip() if probe and probe.returncode == 0 else ""
            if resolved and resolved != "/usr/bin/git" and Path(resolved).is_file():
                git_dir = str(Path(resolved).parent)
                os.environ["PATH"] = f"{git_dir}:{os.environ.get('PATH', '')}"
        # Skip global/system gitconfig, gitattributes, and fsync barriers for ephemeral tmp_path repos.
        os.environ["GIT_CONFIG_GLOBAL"] = os.devnull
        os.environ["GIT_CONFIG_NOSYSTEM"] = "1"
        os.environ["GIT_ATTR_NOSYSTEM"] = "1"
        os.environ["GIT_CONFIG_COUNT"] = "2"
        os.environ["GIT_CONFIG_KEY_0"] = "init.defaultBranch"
        os.environ["GIT_CONFIG_VALUE_0"] = "main"
        os.environ["GIT_CONFIG_KEY_1"] = "core.fsync"
        os.environ["GIT_CONFIG_VALUE_1"] = "none"


def pytest_collection_modifyitems(items):
    def priority(item):
        base = item.name.partition("[")[0]
        if base in _SLOWEST_TESTS:
            return _SLOWEST_TESTS[base]
        return _SLOW_MODULES.get(item.path.name, 99)

    items.sort(key=priority)


@pytest.fixture(scope="session")
def _wave_template(tmp_path_factory):
    # Share one read-only template repo + wave across all xdist workers.
    base = tmp_path_factory.getbasetemp().parent if os.environ.get("PYTEST_XDIST_WORKER") else tmp_path_factory.getbasetemp()
    root = base / "wavedev_wave_template"
    lock_path = base / "wavedev_wave_template.lock"
    ready = root / ".ready"
    repo = root / "repo"
    wave = root / "wave"
    if not ready.exists():
        with lock_path.open("w") as lock_file:
            fcntl.flock(lock_file, fcntl.LOCK_EX)
            if not ready.exists():
                root.mkdir(exist_ok=True)
                home = root / "home"
                home.mkdir(exist_ok=True)
                repo.mkdir(exist_ok=True)
                fakes = Path(__file__).resolve().parent / "fakes"
                with pytest.MonkeyPatch.context() as mp:
                    mp.setenv("HOME", str(home))
                    for name in list(os.environ):
                        if name == "TMUX" or name.startswith("WAVEDEV_"):
                            mp.delenv(name)
                    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
                    # Keep .git/hooks/ dir for hook tests, but drop the 14 unused *.sample files.
                    for sample in (repo / ".git/hooks").glob("*.sample"):
                        sample.unlink()
                    with (repo / ".git/config").open("a", encoding="utf-8") as cfg:
                        cfg.write("[user]\n\tname = Tester\n\temail = tester@example.invalid\n")
                    subprocess.run(["git", "commit", "-q", "--allow-empty", "-m", "base"], cwd=repo, check=True)
                    create(wave, repo)
                (wave / ".wavedev/config.toml").write_text(
                    f'adapters_path = [{json.dumps(str(fakes))}]\nfrontend = "fake"\n'
                    '[chats.default]\nharness = "fake"\n[chats.cheap]\nharness = "fake"\n')
                ready.write_text("ok\n", encoding="utf-8")
    return repo, wave


@pytest.fixture(autouse=True)
def isolated_env(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    monkeypatch.setenv("HOME", str(home))
    for name in list(os.environ):
        if name == "TMUX" or name.startswith("WAVEDEV_"):
            monkeypatch.delenv(name)


@pytest.fixture
def wave(tmp_path, monkeypatch, _wave_template):
    repo_tmpl, wave_tmpl = _wave_template
    repo = tmp_path / "repo"
    wave = tmp_path / "wave"
    _copy_tree(repo_tmpl, repo)
    _copy_tree(wave_tmpl, wave)
    meta_path = wave / ".wavedev/wave.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    meta["repo"] = str(repo)
    meta_path.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    hist_cfg = wave / ".wavedev/history.git/config"
    hist_cfg.write_text(
        hist_cfg.read_text(encoding="utf-8").replace(str(wave_tmpl.resolve()), str(wave.resolve())),
        encoding="utf-8",
    )
    monkeypatch.setenv("FAKE_FRONTEND", str(tmp_path / "frontend.json"))
    return wave


@pytest.fixture
def fake_frontend():
    return lambda: json.loads(Path(os.environ["FAKE_FRONTEND"]).read_text())


@pytest.fixture
def ready_chat(wave):
    """Deliver the fake harness's SessionStart after the open/respawn call returns."""
    from wavedev.core import chats, store

    def ready(cid):
        launch = store.read_json(wave / ".wavedev/local/handles.json")[cid]["launch"]
        env = {"WAVEDEV_WAVE": str(wave), "WAVEDEV_CHAT": cid, "WAVEDEV_LAUNCH": launch}
        chats.hook("fake", "chat.started", json.dumps({"session": chats.read(wave, cid)["session"]}), env)
        return env

    return ready
