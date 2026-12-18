from contextlib import ExitStack
from datetime import UTC, datetime
from fnmatch import fnmatchcase
from hashlib import sha256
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


def _notice_error(wave, message):
    try:
        with (store.wavedev_dir(wave) / "local/handlers.log").open("a", encoding="utf-8") as stream:
            print(f"manager notice: {message}", file=stream)
    except OSError:
        local_error(wave, f"manager notice: {message}")


def _last_seq(path):
    previous = store.last_jsonl(path)
    return previous["seq"] if previous is not None else 0


def _seed_manager_cursor(wave, directory, previous_seq):
    try:
        manager = store.read_json(directory / "wave.json")["manager"]
        if manager:
            local = store.read_json(directory / "local/handles.json", {}).get(manager, {})
            if local.get("notified_seq") is None:
                set_handle(wave, manager, notified_seq=previous_seq)
    except Exception as exc:
        _notice_error(wave, f"cannot initialize event cursor: {exc}")


def set_handle(wave, chat, **updates):
    """Caller holds the wave lock; a SessionStart may precede handle discovery."""
    path = store.wavedev_dir(wave) / "local/handles.json"
    handles = store.read_json(path, {})
    handles.setdefault(chat, {"handle": None, "transcript_path": None}).update(updates)
    store.write_json(path, handles)


def _worktree_entry(wave, gid, cfg):
    from . import git, guides

    isolation = guides.load_state(wave, gid)["isolation"] or cfg["isolation"]
    tree, branch = git.ensure_worktree(wave, gid, isolation, cfg)
    return dict(isolation=isolation, worktree=tree, branch=branch)


def _impl_entry(wave, gid, cfg):
    from . import git

    if cfg["roles"]["impl"] not in cfg["chats"]:
        raise WavedevError(f"unknown chat profile: {cfg['roles']['impl']}")
    entry = _worktree_entry(wave, gid, cfg)
    entry["base"] = git.head(git.workdir(wave, entry, cfg))
    return entry


def _approval(wave, gid, cfg):
    from . import git

    entry = _impl_entry(wave, gid, cfg)
    data = {}
    if entry["worktree"]:
        log = store.wavedev_dir(wave) / "events.jsonl"
        initial = next((e["data"].get("worktree_start") for e in reversed(store.read_jsonl(log))
                        if e["guide"] == gid and e["name"] == "guide.started"), None)
        if initial:
            cwd = git.workdir(wave, entry, cfg)
            entry["base"], note = git.refresh_worktree(wave, gid, entry, cwd, initial)
            if note:
                data["worktree_refresh"] = note
    return entry, data


def _prompt_digest(text):
    return sha256(text.replace("\r\n", "\n").replace("\r", "\n").strip().encode()).hexdigest()


def _apply(wave, name, gid, chat, data, ts, seq, impl_entry=None, *, hook=False):
    from . import guides, history

    directory = store.wavedev_dir(wave)
    path = directory / "chats" / f"{chat}.json" if chat and Path(chat).name == chat else None
    record = store.read_json(path) if path else None
    if record:
        if name == "chat.started":
            session = data.get("session")
            if hook:
                record["session"] = session or record["session"]
                set_handle(wave, chat, starting=False, transcript_path=data.get("transcript_path"))
            elif session:
                record["session"] = record["session"] or session
                if record["session"] == session and data.get("transcript_path"):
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
            set_handle(wave, chat, handle=None, starting=False)
        elif name in ("chat.prompt", "chat.idle"):
            record.update(status="idle" if name == "chat.idle" else "working", question=None)
            if hook and name == "chat.prompt" and isinstance(data.get("prompt"), str):
                set_handle(wave, chat, submitted=[seq, _prompt_digest(data["prompt"])])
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
    if name in ("guide.started", "plan.approved"):
        if impl_entry is None:
            cfg = guides.settings(wave, guides.lookup(wave, gid))
            entry = _impl_entry if state["phase"] == "impl" else _worktree_entry
            impl_entry = entry(wave, gid, cfg)
        state.update(impl_entry)
    guides.save_state(wave, state)


def _record(wave, name, guide, chat, data, *, impl_entry=None, hook=False):
    """Append and apply together; caller holds the wave lock."""
    from . import triggers

    directory = store.wavedev_dir(wave)
    path = directory / "events.jsonl"
    previous_seq = _last_seq(path)
    data = {} if data is None else data
    # Harness paths and submit text are not part of the shareable log.
    private = ("transcript_path", "prompt") if name == "chat.prompt" else ("transcript_path",)
    shared = {k: v for k, v in data.items() if k not in private}
    event = {"seq": previous_seq + 1,
             "ts": datetime.now(UTC).isoformat(), "name": name,
             "guide": guide, "chat": chat, "data": shared}
    store.append_jsonl(path, event)
    _apply(wave, name, guide, chat, data, event["ts"], event["seq"], impl_entry, hook=hook)
    _seed_manager_cursor(wave, directory, previous_seq)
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


def _notice_matches(name, patterns):
    return any(fnmatchcase(name, pattern) for pattern in patterns)


def _manager_notice_content(event, manager):
    return event["chat"] != manager or event["name"] not in ("chat.prompt", "chat.idle")


def _notice_text(wave, event):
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
    return f"[wavedev] {name} {detail or ''}".rstrip()


def _wake_manager(wave):
    from . import runner

    try:
        runner.wake_manager_notices(wave)
    except Exception as exc:
        _notice_error(wave, f"cannot start delivery: {exc}")


def _notify(wave, event, cfg):
    name = event["name"]
    matched = _notice_matches(name, cfg["notify"]["events"])
    ready_event = name in ("chat.idle", "chat.started")
    if not matched and (not ready_event or not cfg["notify"]["manager"]):
        return
    try:
        from . import chats

        record = store.read_json(store.wavedev_dir(wave) / "wave.json")
        manager = record["manager"]
        if manager and cfg["notify"]["manager"] and (
            (matched and _manager_notice_content(event, manager)) or (ready_event and event["chat"] == manager)
        ):
            _wake_manager(wave)
        if matched:
            frontend = chats.load_adapter("frontend", cfg["frontend"], cfg, wave)
            if "status" in frontend.CAPS:
                frontend.status(chats.resolve_session_name(wave, cfg).replace("{wave}", record["id"]),
                                _notice_text(wave, event))
    except Exception as exc:
        local_error(wave, f"notice: {exc}")


def drain_manager_notices(wave):
    from . import chats

    directory = store.wavedev_dir(wave)
    metadata = directory / "wave.json"
    manager = store.read_json(metadata)["manager"]
    if not manager:
        return
    path = directory / "events.jsonl"
    with ExitStack() as send_lock:
        try:
            send_lock.enter_context(chats._delivery_lock(wave, manager, blocking=False))
        except BlockingIOError:
            return
        while True:
            with store.lock(wave):
                cfg = config.resolve(wave)
                local = chats._local(wave, manager)
                pane, cursor = local.get("handle"), local.get("notified_seq")
                if (store.read_json(metadata)["manager"] != manager or not cfg["notify"]["manager"]
                        or cursor is None or not pane or not local.get("launch")
                        or local.get("starting") or local.get("respawn")):
                    send_lock.close()
                    return
                tail = _last_seq(path)
                if cursor >= tail or (record := chats.read(wave, manager))["status"] != "idle":
                    # Append/wake either preceded this check or can acquire the released send lock.
                    send_lock.close()
                    return

            patterns = cfg["notify"]["events"]
            batch = [event for event in store.read_jsonl(path)
                     if cursor < event["seq"] <= tail and _manager_notice_content(event, manager)
                     and _notice_matches(event["name"], patterns)]
            ready, uncertain = True, False
            if batch:
                frontend = chats._frontend(wave, cfg, local)
                ready = "type" in frontend.CAPS and frontend.alive(pane)
                if ready:
                    text = "\n".join(_notice_text(wave, event) for event in batch)
                    try:
                        chats._live_delivery(wave, manager, frontend, local, record, None, text, idle_only=True)
                    except chats.UncertainDelivery as exc:
                        uncertain = True
                        seqs = ", ".join(str(event["seq"]) for event in batch)
                        _notice_error(wave, f"uncertain delivery for event seqs {seqs}: {exc}; "
                                      "inspect with wavedev peek manager")
                    except WavedevError:
                        ready = False  # Refused before paste; leave the rows pending.

            with store.lock(wave):
                if not ready:
                    # A wake while checking the frontend or attempting paste may have lost the lock race.
                    if _last_seq(path) > tail:
                        continue
                    send_lock.close()
                    return
                if store.read_json(metadata)["manager"] != manager:
                    send_lock.close()
                    return
                set_handle(wave, manager, notified_seq=tail)
                if uncertain:
                    send_lock.close()
                    if _last_seq(path) > tail:
                        store.after_unlock(lambda: _wake_manager(wave))
                    return


def emit(wave: Path, name: str, guide: str | None = None, chat: str | None = None,
         data: dict | None = None) -> dict:
    with store.lock(wave):
        return _record(wave, name, guide, chat, data)
