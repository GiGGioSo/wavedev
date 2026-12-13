import json
from pathlib import Path

from . import WavedevError, chats, events, git, guides, history, reviews, store, triggers
from . import wave as waves

_STRING = {"type": "string"}
_STRINGS = {"type": "array", "items": _STRING, "minItems": 1}
_COUNT = {"type": "integer", "minimum": 0}
# Required arguments, then optional ones. The same definitions validate calls.
_TOOLS = {
    "status": ("Show wave and guide status.", {}, {"all": {"type": "boolean"}}),
    "peek": ("Read the last lines of a chat screen.", {"target": _STRING}, {"lines": _COUNT}),
    "events": ("Read recent events, or page forward after a sequence number.", {}, {"since": _COUNT, "limit": _COUNT}),
    "question": ("Read the current question or screen for a chat.", {"target": _STRING}, {}),
    "ask": ("Ask a chat a question in a read-only fork of its session; its live chat is untouched.",
            {"target": _STRING, "question": _STRING}, {}),
    "send": ("Send text, review findings, or a guide update to a chat or guide.", {"target": _STRING},
             {"text": _STRING, "findings": _STRING, "guide_update": {"type": "boolean"}}),
    "record_change": ("Record an amend, add, split, merge, drop or index change.",
                      {"kind": _STRING, "guides": _STRINGS, "why": _STRING},
                      {"question": _STRING, "split_from": _STRING, "merged_into": _STRING}),
    "why": ("Set the reason for a recorded change.", {"change": _STRING, "text": _STRING}, {}),
    "changes": ("List recorded changes, optionally for one guide.", {}, {"guide": _STRING}),
    "set": ("Override a guide setting.", {"guide": _STRING, "key": _STRING, "value": _STRING}, {}),
    "layout": ("Arrange live chats in tabs, side, stack or tiled mode.", {"mode": _STRING}, {"chats": _STRINGS}),
    "start": ("Start workers for the specified guides.", {"guides": _STRINGS}, {}),
    "impl": ("Approve a guide's plan and enter implementation.", {"guide": _STRING}, {}),
    "review": ("Review completed guides.", {"guides": _STRINGS}, {"route": _STRING}),
    "when": ("Run a wavedev command once a guide condition matches.",
             {"guides": _STRINGS, "event": _STRING, "run": _STRINGS}, {}),
    "triggers": ("List active triggers.", {}, {}),
    "cancel_trigger": ("Cancel an active trigger.", {"id": _COUNT}, {}),
    "prune": ("Close selected chats, or idle and done workers when omitted.", {}, {"chats": _STRINGS}),
    "reopen": ("Resume a closed chat.", {"target": _STRING}, {}),
    "commit_propose": ("List dirty edited paths and shared candidates.", {"guide": _STRING}, {}),
    "commit": ("Commit the selected paths and claim the commit.", {"guide": _STRING, "paths": _STRINGS,
               "message": _STRING}, {}),
    "commits": ("List or adjust a guide's claims.", {"guide": _STRING}, {"add": _STRINGS, "remove": _STRINGS}),
    "report": ("Write this guide's report with Summary and Checks sections.", {"text": _STRING}, {}),
    "done": ("Check this guide's report and work, then mark it done.", {}, {}),
    "findings": ("Finalize this review with per-guide findings and an unrelated section.", {"text": _STRING}, {}),
}


def for_role(role: str) -> list[str]:
    if role in ("planner", "manager"):
        return [name for name in _TOOLS if name not in ("report", "done", "findings")]
    if role in ("plan", "impl"):
        return ["report", "done"]
    if role == "review":
        return ["findings"]
    raise WavedevError(f"unknown role: {role}")


def schemas(names: list[str]) -> list[dict]:
    result = []
    for name in names:
        description, required, optional = _TOOLS[name]
        result.append({"name": name, "description": description, "inputSchema": {
            "type": "object", "properties": required | optional, "required": list(required),
            "additionalProperties": False,
        }})
    return result


def _validate(name, args):
    _, required, optional = _TOOLS[name]
    fields = required | optional
    if not isinstance(args, dict) or required.keys() - args.keys() or args.keys() - fields.keys():
        raise WavedevError(f"invalid arguments for {name}; required: {list(required)}, optional: {list(optional)}")
    for key, value in args.items():
        kind = fields[key]["type"]
        if kind == "array":
            valid = isinstance(value, list) and value and all(isinstance(v, str) for v in value)
        elif kind == "integer":
            valid = type(value) is int and value >= 0
        elif kind == "boolean":
            valid = isinstance(value, bool)
        else:
            valid = isinstance(value, str)
        if not valid:
            raise WavedevError(f"invalid {key}: expected {kind}")


def _commit_tool(wave, name, args, caller):
    def claim(state, add, remove):
        gid = state["id"]
        new = git.update_claims(wave, state, guides.other_states(wave, gid), add, remove)
        if new:
            events._record(wave, "commit.claimed", gid, caller, {"commits": new})
        return state["commits"]

    with store.lock(wave):
        guide = guides.lookup(wave, args["guide"])
        gid = guide.id
        state = guides.load_state(wave, gid)
        cwd = git.workdir(wave, state, guides.settings(wave, guide))
        if name == "commit_propose":
            paths = git.dirty_paths(cwd, state)
            shared = {}
            for other in guides.other_states(wave, gid):
                if paths and other["edited"]:
                    other_guide = guides.lookup(wave, other["id"])
                    root = git.workdir(wave, other, guides.settings(wave, other_guide))
                    for path in git.edited_paths(root, other).intersection(paths):
                        shared.setdefault(path, []).append(other["id"])
            return {"paths": paths, "shared": shared}
        if name == "commits":
            add = git.resolve_commits(cwd, args.get("add", ()))
            # Match claims, not git objects: a claimed commit may no longer exist.
            held = [c["sha"] for c in state["commits"]]
            remove = []
            for ref in args.get("remove", ()):
                match = [sha for sha in held if ref and sha.startswith(ref)]
                if len(match) != 1:
                    raise WavedevError(f"not a claimed commit of guide {gid}: {ref}")
                remove.append(match[0])
            if set(add).intersection(remove):
                raise WavedevError("cannot add and remove the same commit")
            return claim(state, add, remove)
        if guide.status == "dropped":
            raise WavedevError(f"guide {gid} is dropped")
        selected = git.select_paths(cwd, args["paths"])

    # Project hooks may call wavedev and take this same lock.
    sha = git.commit_paths(cwd, selected, args["message"])
    with store.lock(wave):
        if guides.lookup(wave, gid).status == "dropped":
            raise WavedevError(f"guide {gid} is dropped; commit {sha} was not claimed")
        return claim(guides.load_state(wave, gid), [sha], [])


def call(wave: Path, name: str, args: dict, caller: str | None) -> str:
    if name not in _TOOLS:
        raise WavedevError(f"unknown tool: {name}")
    chat = chats.read(wave, caller) if caller is not None else None
    if chat is not None and name not in for_role(chat["role"]):
        raise WavedevError(f"{chat['role']} cannot call {name}")
    _validate(name, args)
    match name:
        case "status":
            with store.lock(wave):
                history.snapshot(wave)
                return waves.status_text(wave, args.get("all", False))
        case "peek":
            return chats.peek(wave, args["target"], args.get("lines", 40))
        case "events":
            rows = store.read_jsonl(store.wavedev_dir(wave) / "events.jsonl")
            limit = args.get("limit", 50)
            if "since" in args:
                rows = [row for row in rows if row["seq"] > args["since"]][:limit]
            else:
                rows = rows[-limit:] if limit else []
            return json.dumps(rows)
        case "question":
            return json.dumps(chats.question(wave, args["target"]))
        case "ask":
            return chats.ask(wave, args["target"], args["question"])
        case "send":
            if "findings" in args:
                if "text" in args or args.get("guide_update"):
                    raise WavedevError("send requires exactly one of text, findings or guide_update=true")
                return reviews.send(wave, args["target"], args["findings"], caller)
            return chats.send(wave, args["target"], args.get("text"), caller, guide_update=args.get("guide_update", False))
        case "record_change":
            question = None
            if "question" in args:
                cid = chats.resolve_target(wave, args["question"])
                rows = store.read_jsonl(store.wavedev_dir(wave) / "events.jsonl")
                seq = next((e["seq"] for e in reversed(rows) if e["chat"] == cid and e["name"] == "chat.waiting"), None)
                question = {"chat": cid, "event": seq}
            by = {"chat": caller} if caller else {"user": True}
            return json.dumps(history.record(wave, args["kind"], args["guides"], args["why"], by,
                                             question, args.get("split_from"), args.get("merged_into")))
        case "why":
            return json.dumps(history.set_why(wave, args["change"], args["text"]))
        case "changes":
            return json.dumps(history.changes(wave, args.get("guide")))
        case "set":
            return json.dumps(guides.set_setting(wave, args["guide"], args["key"], args["value"], caller))
        case "layout":
            return "\n".join(chats.layout(wave, args["mode"], args.get("chats")))
        case "start":
            return "\n".join(chats.launch_hint(wave, cid) for cid in chats.start_guides(wave, args["guides"], caller))
        case "impl":
            chats.impl(wave, args["guide"], caller)
            return args["guide"]
        case "review":
            cid = reviews.start(wave, args["guides"], args.get("route", "none"), caller)
            return chats.launch_hint(wave, cid)
        case "when":
            return json.dumps(triggers.add(wave, args["guides"], args["event"], run=args["run"], caller=caller))
        case "triggers":
            return json.dumps(triggers.list_triggers(wave))
        case "cancel_trigger":
            return json.dumps(triggers.cancel(wave, args["id"]))
        case "findings":
            if chat is None:
                raise WavedevError("findings needs a review chat")
            return json.dumps(reviews.finish(wave, chat["id"], args["text"]))
        case "prune":
            return "\n".join(chats.prune(wave, args.get("chats"), caller))
        case "reopen":
            return chats.reopen(wave, args["target"])
        case "commit_propose" | "commit" | "commits":
            return json.dumps(_commit_tool(wave, name, args, caller))
        case "report" | "done":
            if not chat or not chat.get("guide"):
                raise WavedevError(f"{name} needs a caller with a guide")
            gid = chat["guide"]
            if name == "report":
                guides.write_report(wave, gid, args["text"], caller)
                return f"report for guide {gid} saved"
            reasons = guides.check_done(wave, gid, finish_by=caller)
            if reasons:
                raise WavedevError("\n".join(reasons))
            return f"guide {gid} is done"
