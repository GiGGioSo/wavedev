import re
from pathlib import Path

from . import WavedevError, config, events, git, store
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


def other_states(wave, gid):
    directory = store.wavedev_dir(wave) / "guides"
    return (store.read_json(p) for p in sorted(directory.glob("*.json")) if p.stem != gid)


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


def check_done(wave: Path, gid: str, *, finish_by: str | None = None) -> list[str]:
    """Without a caller, check only; otherwise check and finish under the same lock."""
    notices = []
    with store.lock(wave):
        guide = lookup(wave, gid)
        gid = guide.id
        state = load_state(wave, gid)
        cfg = settings(wave, guide)
        cwd = git.workdir(wave, state, cfg)
        base, head = state["base"], git.head(cwd)
        reasons, new = [], []
        patch = None
        if not (wave / "reports" / f"{gid}.md").is_file():
            reasons.append("report missing")
        if state["phase"] != "impl":
            reasons.append("guide is not implementing")
        if cfg["commit"]["instruct"]:
            if base and head and base != head:
                claimed = {c["sha"] for s in other_states(wave, gid) for c in s["commits"]}
                claimed.update(c["sha"] for c in state["commits"])
                commits = git.run(cwd, "rev-list", "--reverse", f"{base}..{head}").stdout.splitlines()
                new = [sha for sha in commits if sha not in claimed]
            if cfg["code_changes"] and not (state["commits"] or new):
                reasons.append("no claimed or unclaimed commits since base")
            if git.dirty_paths(cwd, state):
                reasons.append("edited files have uncommitted changes")
        else:
            if base:
                patch = git.patch(cwd, base)
            if cfg["code_changes"] and not patch:
                reasons.append("no changes since base" if base else "no base commit")
        if reasons or finish_by is None:
            return reasons

        if new:
            git.update_claims(wave, state, (), new, ())
            notices.append(events._record(wave, "commit.claimed", gid, finish_by, {"commits": new}))
        if not cfg["commit"]["instruct"] or state["patch"]:
            path = store.wavedev_dir(wave) / "patches" / f"{gid}.patch"
            if patch:
                path.parent.mkdir(exist_ok=True)
                path.write_bytes(patch)
            else:
                path.unlink(missing_ok=True)
            state["patch"] = str(path.relative_to(wave)) if patch else None
            save_state(wave, state)
        notices.append(events._record(wave, "guide.done", gid, finish_by, {"head": head}))
    for event in notices:
        events._notify(wave, event)
    return []
