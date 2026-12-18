import re
from datetime import UTC, datetime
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


_SETTINGS = {
    "plan": bool, "code_changes": bool, "isolation": str, "profile": str,
    "commit.instruct": bool,
}


ROLE_OVERRIDE_ROLES = ("plan", "impl", "review", "ask")
ALLOWED_SETTINGS_TEXT = ", ".join(_SETTINGS) + ", roles.<role>, roles.<role>.model, roles.<role>.harness"


def _prepare_setting(wave, guide, state, key, raw, by):
    overrides = state["overrides"]
    cfg = config.resolve(wave, guide.meta, overrides)
    if key in _SETTINGS:
        value = config.parse_value(raw)
        if not isinstance(value, _SETTINGS[key]):
            raise WavedevError(f"{key} requires {_SETTINGS[key].__name__}")
        if key == "isolation":
            if value not in ("none", "wave", "guide"):
                raise WavedevError("isolation must be none, wave or guide")
            if state["isolation"] is not None:
                raise WavedevError("cannot change isolation after the guide starts")
        if key == "profile" and value not in cfg["profiles"]:
            raise WavedevError(f"unknown profile: {value}")
        if key == "profile" and state["worktree"]:
            raise WavedevError("cannot change profile after the guide's worktree is created")
        if key == "profile" and state["isolation"] == "none":
            after = config.resolve(wave, guide.meta, config.deep_merge(overrides, {"profile": value}))
            if after["worktrees_dir"] != cfg["worktrees_dir"]:
                raise WavedevError("profile would move the guide's configured worktrees directory")
        *parents, field = key.split(".")
        for parent in parents:
            overrides = overrides.setdefault(parent, {})
            cfg = cfg[parent]
        previous = cfg[field]
        overrides[field] = value
    else:
        match = re.fullmatch(r"roles\.(\w+)(?:\.(model|harness))?", key)
        if not match or match[1] not in ROLE_OVERRIDE_ROLES:
            raise WavedevError(f"unknown setting {key}; allowed: {ALLOWED_SETTINGS_TEXT}")
        role, field = match.groups()
        value = str(raw).strip()
        if field is None:
            if value and value not in cfg["chats"]:
                raise WavedevError(f"unknown chat profile: {value}")
            previous = cfg["roles"].get(role)
            table = overrides.setdefault("roles", {})
            if value:
                table[role] = value
            else:
                table.pop(role, None)
                if not table:
                    del overrides["roles"]
        else:
            if field == "harness" and value:
                from . import chats

                chats.load_adapter("harness", value, cfg, wave)
            previous = config.resolve_role_chat(cfg, role)[1].get(field)
            table = overrides.setdefault("role_overrides", {})
            fields = table.setdefault(role, {})
            if value:
                fields[field] = value
            else:
                fields.pop(field, None)
                if not fields:
                    del table[role]
                if not table:
                    del overrides["role_overrides"]
        after = config.resolve(wave, guide.meta, overrides)
        profile, settings = config.resolve_role_chat(after, role)
        value = settings.get(field) if field else profile

    entry = {"ts": datetime.now(UTC).isoformat(), "key": key, "from": previous, "to": value, "by": by or "user"}
    state["settings_history"].append(entry)
    return entry


def apply_overrides(wave: Path, gids: list[str], overrides: dict[str, str], by: str | None,
                    *, require_todo=False) -> list[dict]:
    with store.lock(wave):
        selected = [lookup(wave, gid) for gid in gids]
        states = {}
        for guide in selected:
            if guide.status == "dropped":
                raise WavedevError(f"guide {guide.id} is dropped")
            if guide.id not in states:
                states[guide.id] = load_state(wave, guide.id)
                if require_todo and (phase := states[guide.id]["phase"]) != "todo":
                    raise WavedevError(f"guide {guide.id} already started ({phase})")
        entries = []
        for guide in selected:
            for key, raw in overrides.items():
                entries.append(_prepare_setting(wave, guide, states[guide.id], key, raw, by))
        if entries:
            for state in states.values():
                save_state(wave, state)
        return entries


def set_setting(wave: Path, gid: str, key: str, raw: str, by: str | None) -> dict:
    return apply_overrides(wave, [gid], {key: raw}, by)[0]


def other_states(wave, gid):
    directory = store.wavedev_dir(wave) / "guides"
    return (store.read_json(p) for p in sorted(directory.glob("*.json")) if p.stem != gid)


def _require_worker(guide, state, caller):
    if guide.status != "active" or not state["chats"] or state["chats"][-1] != caller:
        raise WavedevError(f"{caller} is not the current worker of an active guide {guide.id}")


def write_report(wave: Path, gid: str, text: str, caller: str | None = None) -> None:
    from . import history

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
        guide = lookup(wave, gid)
        if caller is not None:
            _require_worker(guide, load_state(wave, guide.id), caller)
        path = wave / "reports" / f"{guide.id}.md"
        path.parent.mkdir(exist_ok=True)
        store.replace_file(path, data)
        history.snapshot(wave)


def _check(wave, guide, state, cfg) -> tuple[list[str], list[str], bytes | None, str | None]:
    gid = guide.id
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
            patch = git.patch(cwd, base, exclude=wave)
        if cfg["code_changes"] and not patch:
            reasons.append("no changes since base" if base else "no base commit")
    return reasons, new, patch, head


def check_done(wave: Path, gid: str) -> list[str]:
    with store.lock(wave):
        guide = lookup(wave, gid)
        reasons, _, _, _ = _check(wave, guide, load_state(wave, guide.id), settings(wave, guide))
        return reasons


def finish(wave: Path, gid: str, by: str) -> list[str]:
    with store.lock(wave):
        guide = lookup(wave, gid)
        gid = guide.id
        state = load_state(wave, gid)
        _require_worker(guide, state, by)
        cfg = settings(wave, guide)
        reasons, new, patch, head = _check(wave, guide, state, cfg)
        if reasons:
            raise WavedevError("\n".join(reasons))

        if new:
            git.update_claims(wave, state, (), new, ())
            events._record(wave, "commit.claimed", gid, by, {"commits": new})
        if not cfg["commit"]["instruct"] or state["patch"]:
            path = store.wavedev_dir(wave) / "patches" / f"{gid}.patch"
            if patch:
                path.parent.mkdir(exist_ok=True)
                path.write_bytes(patch)
            else:
                path.unlink(missing_ok=True)
            state["patch"] = str(path.relative_to(wave)) if patch else None
            save_state(wave, state)
        events._record(wave, "guide.done", gid, by, {"head": head, "auto_claimed": new})
    return new
