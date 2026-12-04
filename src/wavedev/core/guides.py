import re
import subprocess
from pathlib import Path

from . import WavedevError, config, store
from .wave import Guide, load_guides


def load_state(wave: Path, gid: str) -> dict:
    state = store.read_json(store.wavedev_dir(wave) / "guides" / f"{gid}.json")
    if state is not None:
        return state
    return {
        "id": gid, "phase": "todo", "chats": [], "isolation": None,
        "worktree": None, "branch": None, "base": None, "head": None,
        "patch": None, "commits": [],
        "seen": dict.fromkeys(("plan_start", "plan_approved", "impl_start", "done", "last_sent")),
        "edited": {}, "reviews": [], "overrides": {}, "settings_history": [],
    }


def save_state(wave: Path, state: dict) -> None:
    store.write_json(store.wavedev_dir(wave) / "guides" / f"{state['id']}.json", state)


def lookup(wave: Path, gid: str) -> Guide:
    for guide in load_guides(wave):
        if guide.id == gid.zfill(2):
            return guide
    raise WavedevError(f"unknown guide: {gid}")


def settings(wave: Path, guide: Guide | None) -> dict:
    if guide is None:
        return config.resolve(wave)
    return config.resolve(wave, guide.meta, load_state(wave, guide.id)["overrides"])


def _git(wave, *args):
    repo = store.read_json(store.wavedev_dir(wave) / "wave.json")["repo"]
    return subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True)


def head(wave: Path) -> str | None:
    result = _git(wave, "rev-parse", "--verify", "HEAD")
    return result.stdout.strip() if not result.returncode else None


def write_report(wave: Path, gid: str, text: str) -> None:
    from . import history

    guide = lookup(wave, gid)
    pieces = re.split(r"^##[ \t]+(.*?)[ \t]*\r?$", text, flags=re.MULTILINE)
    if pieces[0].strip() or pieces[1::2] != ["Summary", "Checks"]:
        raise WavedevError("report must have exactly ## Summary followed by ## Checks")
    if not all(body.strip() for body in pieces[2::2]):
        raise WavedevError("report sections cannot be empty")
    try:
        data = text.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise WavedevError(f"report is not valid text: {exc}") from exc
    with store.lock(wave):
        path = wave / "reports" / f"{guide.id}.md"
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(data)
        history.snapshot(wave)


def check_done(wave: Path, gid: str) -> list[str]:
    guide = lookup(wave, gid)
    state = load_state(wave, guide.id)
    cfg = settings(wave, guide)
    reasons = []
    if not (wave / "reports" / f"{guide.id}.md").is_file():
        reasons.append("report missing")
    if state["phase"] != "impl":
        reasons.append("guide is not implementing")
    if cfg["code_changes"]:
        base = state["base"]
        if not base:
            reasons.append("no base commit")
        elif cfg["commit"]["instruct"]:
            commits = _git(wave, "rev-list", "--count", f"{base}..HEAD")
            if commits.returncode or int(commits.stdout) == 0:
                reasons.append("no commits since base")
        else:
            diff = _git(wave, "diff", "--quiet", base, "--")
            untracked = _git(wave, "ls-files", "--others", "--exclude-standard")
            if diff.returncode not in (0, 1) or untracked.returncode:
                reasons.append("could not check changes since base")
            elif not diff.returncode and not untracked.stdout:
                reasons.append("no changes since base")
    if cfg["commit"]["instruct"] and state["edited"]:
        repo = Path(store.read_json(store.wavedev_dir(wave) / "wave.json")["repo"]).resolve()
        paths = [p for p in state["edited"] if (repo / p).resolve().is_relative_to(repo)]
        if paths and _git(wave, "status", "--porcelain", "--", *paths).stdout:
            reasons.append("edited files have uncommitted changes")
    return reasons
