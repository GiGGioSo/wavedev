from pathlib import Path

from . import store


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
