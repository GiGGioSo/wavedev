from datetime import UTC, datetime
from fnmatch import fnmatchcase
from pathlib import Path

from . import WavedevError, config, store


def local_error(wave: Path, message: str) -> None:
    try:
        path = store.wavedev_dir(wave) / "local/hook-errors.log"
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as stream:
            stream.write(f"{datetime.now(UTC).isoformat()} {message!r}\n")
    except OSError:
        pass


def set_handle(wave, chat, **updates):
    """Caller holds the wave lock; a SessionStart may precede handle discovery."""
    path = store.wavedev_dir(wave) / "local/handles.json"
    handles = store.read_json(path, {})
    handles.setdefault(chat, {"handle": None, "transcript_path": None}).update(updates)
    store.write_json(path, handles)


def _impl_entry(wave, gid, cfg):
    from . import git

    if cfg["roles"]["impl"] not in cfg["chats"]:
        raise WavedevError(f"unknown chat profile: {cfg['roles']['impl']}")
    tree, branch = git.ensure_worktree(wave, gid, cfg["isolation"], cfg)
    entry = dict(isolation=cfg["isolation"], worktree=tree, branch=branch)
    entry["base"] = git.head(git.workdir(wave, entry, cfg))
    return entry


def _apply(wave, name, gid, chat, data, ts, impl_entry=None):
    from . import guides, history

    directory = store.wavedev_dir(wave)
    path = directory / "chats" / f"{chat}.json" if chat and Path(chat).name == chat else None
    record = store.read_json(path) if path else None
    if record:
        if name == "chat.started":
            record["session"] = record["session"] or data.get("session")
            if data.get("transcript_path") and record["session"] == data.get("session"):
                set_handle(wave, chat, transcript_path=data["transcript_path"])
        elif name == "chat.session_switched" and data["previous_session"] == record["session"]:
            record["session"] = data["session"]
            set_handle(wave, chat, transcript_path=data.get("transcript_path"))
        elif name == "chat.ended":
            record.update(status="exited", ended=ts)
            from . import chats

            try:
                chats.export_transcript(wave, record)
            except Exception as exc:
                local_error(wave, f"transcript {chat}: {exc}")
            set_handle(wave, chat, handle=None)
        elif name in ("chat.prompt", "chat.idle"):
            record.update(status="idle" if name == "chat.idle" else "working", question=None)
        elif name == "chat.waiting":
            # Claude follows ExitPlanMode with a permission Notification for the same pending plan.
            if not (data["kind"] == "permission" and record["status"] == "waiting"
                    and (record["question"] or {}).get("kind") == "plan"):
                question = data.get("question", {})
                question = question if isinstance(question, dict) else {"text": question}
                record.update(status="waiting", question=question | {"kind": data["kind"]})
        elif name == "plan.proposed":
            record.update(status="waiting", question={"kind": "plan", "text": data.get("plan", "")})
        else:
            record = None
        if record is not None:
            store.write_json(path, record)
    if not gid or name not in ("guide.started", "plan.approved", "guide.done", "file.edited",
                               "message.sent", "findings.sent", "guide_update.sent"):
        return
    if not (len(gid) == 2 and gid.isdigit()):
        raise ValueError(f"invalid guide ID: {gid}")
    state = guides.load_state(wave, gid)
    if name == "guide.started" and data.get("phase"):
        chat = data["chat"]
        state["phase"] = data["phase"]
        state["chats"].append(chat)
        sha = history.snapshot(wave)
        state["seen"][f"{state['phase']}_start"] = state["seen"]["last_sent"] = sha
    elif name == "plan.approved" and state["phase"] == "plan":
        state["phase"] = "impl"
        sha = history.snapshot(wave)
        state["seen"].update(plan_approved=sha, impl_start=sha)
        if data.get("plan"):
            plans = directory / "plans"
            plans.mkdir(exist_ok=True)
            (plans / f"{gid}.md").write_text(data["plan"], encoding="utf-8")
        worker = directory / "chats" / f"{state['chats'][-1]}.json"
        record = store.read_json(worker)
        record["role"] = "impl"
        if record["status"] != "exited":
            record.update(status="working", question=None)
        store.write_json(worker, record)
    elif name == "guide.done":
        state.update(phase="done", head=data["head"])
        state["seen"]["done"] = history.snapshot(wave)
    elif name == "file.edited" and chat:
        for edited in data["paths"]:
            workers = state["edited"].setdefault(edited, [])
            if chat not in workers:
                workers.append(chat)
    elif name == "guide_update.sent":
        state["seen"]["last_sent"] = data["version"]
        if state["phase"] == "done":
            state["phase"] = "impl"
    elif name in ("message.sent", "findings.sent") and state["phase"] == "done":
        state["phase"] = "impl"
    else:
        return
    if name in ("guide.started", "plan.approved") and state["phase"] == "impl":
        state.update(impl_entry or _impl_entry(wave, gid, guides.settings(wave, guides.lookup(wave, gid))))
    guides.save_state(wave, state)


def _record(wave, name, guide, chat, data, *, impl_entry=None):
    """Append and apply together; caller holds the wave lock."""
    from . import triggers

    path = store.wavedev_dir(wave) / "events.jsonl"
    previous = store.last_jsonl(path)
    data = {} if data is None else data
    # The harness transcript path is machine-local: keep it out of the shareable log.
    shared = {k: v for k, v in data.items() if k != "transcript_path"}
    event = {"seq": previous["seq"] + 1 if previous is not None else 1,
             "ts": datetime.now(UTC).isoformat(), "name": name,
             "guide": guide, "chat": chat, "data": shared}
    store.append_jsonl(path, event)
    _apply(wave, name, guide, chat, data, event["ts"], impl_entry)
    matching = triggers.collect(wave, event)
    store.after_unlock(lambda: _dispatch(wave, event, matching))
    return event


def _dispatch(wave, event, matching):
    from . import runner, triggers

    for trigger in matching:
        try:
            triggers.dispatch(wave, trigger, event)
        except Exception as exc:
            local_error(wave, f"trigger dispatch: {exc}")
    try:
        cfg = config.resolve(wave)
        for handler in cfg.get("on", ()):
            try:
                if fnmatchcase(event["name"], handler["event"]):
                    gid = event["guide"] or ""
                    # Do not interpolate arbitrary event data into shell code.
                    gid = gid if len(gid) == 2 and gid.isascii() and gid.isdecimal() else ""
                    runner.spawn(wave, event, sh=handler["run"].replace("{guide}", gid))
            except Exception as exc:
                local_error(wave, f"handler: {exc}")
        _notify(wave, event, cfg)
    except Exception as exc:
        local_error(wave, f"event dispatch: {exc}")


def _notify(wave, event, cfg):
    try:
        if not any(fnmatchcase(event["name"], pattern) for pattern in cfg["notify"]["events"]):
            return
        from . import chats

        record = store.read_json(store.wavedev_dir(wave) / "wave.json")
        frontend = chats.load_adapter("frontend", cfg["frontend"], cfg, wave)
        name, data = event["name"], event["data"]
        detail = event["guide"]
        if name in ("trigger.fired", "trigger.failed") and "id" in data:
            detail = str(data["id"])
        elif name == "guide.done" and detail:
            detail = f"{detail} {wave / 'reports' / f'{detail}.md'}"
            if claimed := data.get("auto_claimed"):
                detail += " auto-claimed " + ",".join(sha[:7] for sha in claimed)
        elif name == "review.done" and (rid := event["chat"]):
            detail = f"{rid} {wave / 'findings' / f'{rid}.md'}"
        text = f"[wavedev] {name} {detail or ''}".rstrip()
        if "type" in frontend.CAPS and cfg["notify"]["manager"] and record["manager"]:
            try:
                local = chats._local(wave, record["manager"])
                handle = local.get("handle")
                if (handle and local.get("frontend", cfg["frontend"]) == cfg["frontend"]
                        and frontend.alive(handle) and chats.read(wave, record["manager"])["status"] != "waiting"):
                    frontend.type_text(handle, text)
            except Exception as exc:
                local_error(wave, f"manager notice: {exc}")
        if "status" in frontend.CAPS:
            frontend.status(chats.resolve_session_name(wave, cfg).replace("{wave}", record["id"]), text)
    except Exception as exc:
        local_error(wave, f"notice: {exc}")


def emit(wave: Path, name: str, guide: str | None = None, chat: str | None = None,
         data: dict | None = None) -> dict:
    with store.lock(wave):
        return _record(wave, name, guide, chat, data)
