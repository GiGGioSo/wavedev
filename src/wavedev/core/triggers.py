import json
import os
from datetime import UTC, datetime

from . import WavedevError, events, guides, runner, store
from .wave import load_guides

_STATEFUL = {"guide.done", "plan.approved", "review.done"}


def _path(wave):
    return store.wavedev_dir(wave) / "triggers.json"


def list_triggers(wave):
    return store.read_json(_path(wave), [])


def add(wave, gids, event, run=None, sh=None, caller=None):
    event = "guide.done" if event == "done" else event
    if not isinstance(event, str) or not event.strip():
        raise WavedevError("expected a trigger event name")
    if (run is None) == (sh is None):
        raise WavedevError("provide exactly one of run or sh")
    if run is not None and (not isinstance(run, list) or not run or not run[0]
                            or not all(isinstance(arg, str) and '\0' not in arg for arg in run)):
        raise WavedevError("expected wavedev command arguments")
    if run is not None:
        from ..cli import public_commands

        first = run[0]
        if first.startswith(("_", "-")):
            raise WavedevError("expected a public command; cannot trigger internal commands or global flags")
        public = public_commands()
        if first not in public:
            words = first.split()
            if len(words) > 1 and words[0] in public:
                raise WavedevError(f"pass each trigger argument as a separate token: {json.dumps(words + run[1:])}")
            raise WavedevError(f"unknown public wavedev command: {first}")
    if sh is not None and (not isinstance(sh, str) or not sh.strip() or '\0' in sh):
        raise WavedevError("expected a shell command")
    if sh is not None and (caller is not None or "WAVEDEV_CHAT" in os.environ):
        raise WavedevError("shell triggers require a terminal outside a wavedev chat")
    with store.lock(wave):
        known = {g.id: g.status for g in load_guides(wave)}
        ids = list(dict.fromkeys(str(gid).zfill(2) for gid in gids))
        if not ids or any(gid not in known for gid in ids):
            raise WavedevError("expected existing guide IDs")
        if all(known[gid] == "dropped" for gid in ids):
            raise WavedevError("all trigger guides are dropped")
        if len(ids) > 1 and event not in _STATEFUL:
            raise WavedevError("a transient trigger requires one guide")
        directory = store.wavedev_dir(wave)
        meta = store.read_json(directory / "wave.json")
        meta["last_trigger"] = number = meta.get("last_trigger", 0) + 1
        store.write_json(directory / "wave.json", meta)
        trigger = {"id": number, "when": {"event": event, "guides": ids},
                   "by": "user" if caller is None else caller, "created": datetime.now(UTC).isoformat()}
        trigger.update({"run": run} if sh is None else {"sh": sh})
        if caller == "user":  # A chat named 'user' is not a trusted terminal.
            trigger["agent"] = True
        store.write_json(_path(wave), [*list_triggers(wave), trigger])
    return trigger


def _find(records, number):
    for trigger in records:
        if trigger["id"] == number:
            return trigger
    raise WavedevError(f"unknown trigger: {number}")


def cancel(wave, id):
    with store.lock(wave):
        records = list_triggers(wave)
        trigger = _find(records, id)
        records.remove(trigger)
        store.write_json(_path(wave), records)
    return trigger


def _affected(event):
    if event["guide"]:
        return (event["guide"],)
    if event["name"] in ("review.done", "review.started", "change.recorded"):
        return event["data"].get("guides", ())
    return ()


def _reached(wave, name, live):
    if name == "guide.done":
        return all(guides.load_state(wave, gid)["phase"] == "done" for gid in live)
    if name == "plan.approved":
        return all(guides.load_state(wave, gid)["seen"]["plan_approved"] for gid in live)
    if name == "review.done":
        remaining = set(live)
        for path in (store.wavedev_dir(wave) / "reviews").glob("R*.json"):
            review = store.read_json(path)
            if review["status"] == "done":
                remaining.difference_update(review["guides"])
                if not remaining:
                    return True
    return False


def collect(wave, event):
    """Called after applying an event, while still holding the wave lock."""
    records = list_triggers(wave)
    if not records:
        return []
    dropped = {g.id for g in load_guides(wave) if g.status == "dropped"}
    keep, fire = [], []
    affected = set(_affected(event))
    for trigger in records:
        when = trigger["when"]
        live = set(when["guides"]) - dropped
        if not live:
            continue
        name = when["event"]
        matches = event["name"] == name and not live.isdisjoint(affected)
        if name in _STATEFUL:
            if event["name"] == "change.recorded":
                matches = not affected.isdisjoint(when["guides"])
            matches = matches and _reached(wave, name, live)
        if matches:
            fire.append(trigger)
        else:
            keep.append(trigger)
    if len(keep) != len(records):
        store.write_json(_path(wave), keep)
    return fire


def dispatch(wave, trigger, event):
    args = {}
    if "run" in trigger:
        args["run"] = trigger["run"]
        if trigger["by"] != "user" or trigger.get("agent"):
            args["caller"] = trigger["by"]
    else:
        args["sh"] = trigger["sh"]
    try:
        runner.spawn(wave, event, trigger=trigger["id"], **args)
    except (OSError, ValueError) as exc:
        events.emit(wave, "trigger.failed", event["guide"], event["chat"],
                    {"id": trigger["id"], "error": str(exc)})
        return
    events.emit(wave, "trigger.fired", event["guide"], event["chat"], {"id": trigger["id"]})
