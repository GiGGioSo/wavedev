"""Project repository git: base/head, ranges, commit claiming, patches, worktrees."""

import os
import re
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from . import WavedevError, config, store

_HEX40 = re.compile(r"[0-9a-f]{40}")


def configured_repo(wave: Path, cfg: dict) -> Path | None:
    return (wave / Path(cfg["repo"]).expanduser()).resolve() if cfg["repo"] else None


def repo(wave: Path) -> Path:
    configured = configured_repo(wave, config.resolve(wave))
    return configured or Path(store.read_json(store.wavedev_dir(wave) / "wave.json")["repo"])


def run(cwd: Path, *args, allowed=(0,), env=None, text=True) -> subprocess.CompletedProcess:
    result = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=text, env=env)
    if result.returncode not in allowed:
        raise WavedevError(f"git {args[0]}: {result.stderr.strip()}")
    return result


def head(cwd: Path) -> str | None:
    dot_git = cwd / ".git"
    if not os.environ.get("GIT_DIR") and dot_git.is_dir():
        head_file = dot_git / "HEAD"
        if head_file.is_file():
            ref = head_file.read_text(encoding="utf-8").strip()
            if _HEX40.fullmatch(ref):
                return ref
            if ref.startswith("ref: refs/") and ".." not in Path(ref[5:]).parts:
                target = dot_git / ref[5:]
                if target.is_file():
                    sha = target.read_text(encoding="utf-8").strip()
                    if _HEX40.fullmatch(sha):
                        return sha
                elif not (dot_git / "packed-refs").is_file() and not (dot_git / "reftable").exists():
                    return None
    result = run(cwd, "rev-parse", "--verify", "HEAD", allowed=(0, 128))
    return result.stdout.strip() if not result.returncode else None


def worktrees_dir(wave: Path, cfg: dict) -> Path:
    wave_id = store.read_json(store.wavedev_dir(wave) / "wave.json")["id"]
    root = repo(wave)
    return root / cfg["worktrees_dir"].replace("{repo}", str(root)).replace("{wave}", wave_id)


def workdir(wave: Path, state: dict, cfg: dict) -> Path:
    """The guide's working tree: its worktree, or the project repo."""
    return worktrees_dir(wave, cfg) / state["worktree"] if state["worktree"] else repo(wave)


def relative_path(cwd, path):
    """Keep the leaf symlink itself, never a path through an outside directory."""
    candidate = cwd / path
    try:
        parent = candidate.parent.resolve()
        return str((parent / candidate.name).relative_to(cwd.resolve())) if path and candidate.name != ".." else None
    except ValueError:
        return None


def edited_paths(cwd, state):
    return {p for raw in state["edited"] if (p := relative_path(cwd, raw)) is not None}


def dirty_paths(cwd, state):
    paths = edited_paths(cwd, state)
    if not paths:
        return []
    status = run(cwd, "--literal-pathspecs", "--no-optional-locks", "status", "--porcelain=v1", "-z",
                 "--no-renames", "--untracked-files=all", "--", *paths, text=False)
    return sorted(os.fsdecode(row[3:]) for row in status.stdout.split(b"\0") if row)


def patch(cwd, base, exclude=None):
    paths = ["."]
    if exclude is not None:
        root, excluded = cwd.resolve(), exclude.resolve()
        if excluded.is_relative_to(root):
            paths.append(f":(exclude,literal){excluded.relative_to(root)}")
    # Copy the worktree's index so even force-added ignored files remain tracked.
    with TemporaryDirectory() as tmp:
        index = Path(tmp) / "index"
        real = Path(run(cwd, "rev-parse", "--path-format=absolute", "--git-path", "index").stdout.rstrip("\n"))
        if real.exists():
            shutil.copyfile(real, index)
        env = os.environ | {"GIT_INDEX_FILE": str(index)}
        run(cwd, "add", "-A", "--", *paths, env=env)
        return run(cwd, "diff", "--cached", "--binary", "--no-ext-diff", "--no-textconv", base, "--", *paths,
                   text=False, env=env).stdout


def select_paths(cwd, paths):
    selected = [relative_path(cwd, p) for p in paths]
    if not selected or None in selected:
        raise WavedevError("commit needs nonempty paths inside the guide's working tree")
    return selected


def commit_paths(cwd, selected, message):
    run(cwd, "--literal-pathspecs", "add", "-A", "--", *selected)
    run(cwd, "--literal-pathspecs", "commit", "-m", message, "--", *selected, text=False)
    return head(cwd)


def resolve_commits(cwd, refs):
    return list(dict.fromkeys(run(cwd, "rev-parse", "--verify", "--end-of-options", ref + "^{commit}").stdout.strip()
                              for ref in refs))


def update_claims(wave, state, others, add, remove):
    """Persist only changed holders; caller holds the wave lock."""
    from . import guides

    gid = state["id"]
    held = {entry["sha"] for entry in state["commits"]}
    added = [sha for sha in add if sha not in held]
    removed = held.intersection(remove)
    if not added and not removed:
        return []
    shared = {sha: [] for sha in added}
    for other in others:
        changed = False
        for entry in other["commits"]:
            sha = entry["sha"]
            if sha in shared:
                shared[sha].append(other["id"])
                entry["shared_with"] = sorted([*entry["shared_with"], gid])
                changed = True
            elif sha in removed:
                entry["shared_with"].remove(gid)
                changed = True
        if changed:
            guides.save_state(wave, other)
    state["commits"] = [c for c in state["commits"] if c["sha"] not in removed]
    state["commits"].extend({"sha": sha, "shared_with": sorted(peers)} for sha, peers in shared.items())
    guides.save_state(wave, state)
    return added


def _branch(wave, gid):
    wave_id = store.read_json(store.wavedev_dir(wave) / "wave.json")["id"]
    # Guide IDs are two digits, so `wave` never collides with a guide branch.
    return f"wavedev/{wave_id}/{gid or 'wave'}"


def _check_worktree(root, path, branch):
    listing = run(root, "worktree", "list", "--porcelain", "-z").stdout
    for entry in listing.split("\0\0"):
        fields = entry.split("\0")
        if fields[0] == f"worktree {path}" and f"branch refs/heads/{branch}" in fields:
            return
    raise WavedevError(f"not the expected worktree on {branch}: {path}")


def _has_branch(root, branch):
    return not run(root, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}", allowed=(0, 1)).returncode


def _start_ref(wave, gid, isolation, root):
    from . import guides

    if isolation == "guide" and (deps := guides.lookup(wave, gid).depends_on):
        dep = guides.load_state(wave, deps[0])["branch"]
        if dep and _has_branch(root, dep):
            return f"refs/heads/{dep}"
    return "HEAD"


def refresh_worktree(wave, gid, entry, cwd, initial):
    """Fast-forward an untouched plan worktree to its current start ref."""
    root = repo(wave)
    ref = _start_ref(wave, gid, entry["isolation"], root)
    target = run(root, "rev-parse", "--verify", ref).stdout.strip()
    current = head(cwd)
    if target == current:
        return current, None
    if current != initial:
        return current, "skipped: worktree HEAD changed during planning"
    if run(cwd, "status", "--porcelain", "--untracked-files=all").stdout:
        return current, "skipped: worktree has uncommitted changes"
    if run(cwd, "merge-base", "--is-ancestor", current, target, allowed=(0, 1)).returncode:
        return current, "skipped: start ref cannot fast-forward the worktree"
    result = run(cwd, "merge", "--ff-only", "--no-overwrite-ignore", target, allowed=(0, 1, 128))
    if result.returncode:
        return head(cwd), f"skipped: git merge --ff-only failed: {result.stderr.strip()}"
    return target, None


def ensure_worktree(wave, gid, isolation, cfg):
    if isolation == "none":
        return None, None
    if isolation not in ("wave", "guide"):
        raise WavedevError(f"unknown isolation: {isolation!r}")
    root = repo(wave)
    directory = worktrees_dir(wave, cfg).resolve()
    name = gid if isolation == "guide" else "wave"
    branch = _branch(wave, gid if isolation == "guide" else None)
    path = directory / name
    if path.exists():
        _check_worktree(root, path, branch)
    elif _has_branch(root, branch):  # kept by an earlier `worktree remove`
        run(root, "worktree", "add", str(path), branch)
    else:
        start = _start_ref(wave, gid, isolation, root)
        run(root, "worktree", "add", "-b", branch, str(path), start)
    if directory.is_relative_to(root) and directory != root:
        common = Path(run(root, "rev-parse", "--path-format=absolute", "--git-common-dir").stdout.rstrip("\n"))
        exclude = common / "info/exclude"
        exclude.parent.mkdir(exist_ok=True)
        relative = directory.relative_to(root).as_posix()
        entry = "/" + "".join("\\" + c if c in "\\[*?" else c for c in relative) + "/"
        with exclude.open("a+", encoding="utf-8") as stream:
            stream.seek(0)
            content = stream.read()
            if entry not in content.splitlines():
                stream.write(("\n" if content and not content.endswith("\n") else "") + entry + "\n")
    return name, branch


def remove_worktree(wave, gid: str | None, delete_branch: bool) -> str:
    from . import guides

    with store.lock(wave):
        guide = guides.lookup(wave, gid) if gid is not None else None
        root = repo(wave)
        path = worktrees_dir(wave, guides.settings(wave, guide)).resolve() / (guide.id if guide else "wave")
        branch = _branch(wave, guide.id if guide else None)
        _check_worktree(root, path, branch)
        run(root, "worktree", "remove", str(path))
        if delete_branch:
            run(root, "branch", "-D", branch)
    return str(path)
