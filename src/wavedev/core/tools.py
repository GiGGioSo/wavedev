import json
from pathlib import Path

from . import WavedevError, chats, events, guides, history, store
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
    "send": ("Send text or a guide update to a chat or guide.", {"target": _STRING},
             {"text": _STRING, "guide_update": {"type": "boolean"}}),
    "record_change": ("Record an amend, add, split, merge, drop or index change.",
                      {"kind": _STRING, "guides": _STRINGS, "why": _STRING},
                      {"question": _STRING, "split_from": _STRING, "merged_into": _STRING}),
    "why": ("Set the reason for a recorded change.", {"change": _STRING, "text": _STRING}, {}),
    "changes": ("List recorded changes, optionally for one guide.", {}, {"guide": _STRING}),
    "start": ("Start workers for the specified guides.", {"guides": _STRINGS}, {}),
    "impl": ("Approve a guide's plan and enter implementation.", {"guide": _STRING}, {}),
    "prune": ("Close selected chats, or idle and done workers when omitted.", {}, {"chats": _STRINGS}),
    "reopen": ("Resume a closed chat.", {"target": _STRING}, {}),
    "report": ("Write this guide's report with Summary and Checks sections.", {"text": _STRING}, {}),
    "done": ("Check this guide's report and work, then mark it done.", {}, {}),
}


def for_role(role: str) -> list[str]:
    if role in ("planner", "manager"):
        return [name for name in _TOOLS if name not in ("report", "done")]
    if role in ("plan", "impl"):
        return ["report", "done"]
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
        case "send":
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
        case "start":
            return "\n".join(chats.start_guides(wave, args["guides"], caller))
        case "impl":
            chats.impl(wave, args["guide"], caller)
            return args["guide"]
        case "prune":
            return "\n".join(chats.prune(wave, args.get("chats"), caller))
        case "reopen":
            return chats.reopen(wave, args["target"])
        case "report" | "done":
            if not chat or not chat.get("guide"):
                raise WavedevError(f"{name} needs a caller with a guide")
            gid = chat["guide"]
            if name == "report":
                guides.write_report(wave, gid, args["text"])
                return f"report for guide {gid} saved"
            reasons = guides.check_done(wave, gid)
            if reasons:
                raise WavedevError("\n".join(reasons))
            events.emit(wave, "guide.done", gid, caller, {"head": guides.head(wave)})
            return f"guide {gid} is done"
