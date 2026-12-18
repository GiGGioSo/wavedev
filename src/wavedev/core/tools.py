import json
from pathlib import Path

from . import WavedevError, chats, config, docs, events, git, guides, history, reviews, store, triggers
from . import wave as waves

_STRING = {"type": "string"}
_STRINGS = {"type": "array", "items": _STRING, "minItems": 1}
_COUNT = {"type": "integer", "minimum": 0}
# Required arguments, then optional ones. The same definitions validate calls.
_TOOLS = {
    "status": ("Show wave and guide status.", {}, {"all": {"type": "boolean"}}),
    "config": ("Show resolved config, profiles, chats, and effective roles for the wave or a guide.",
               {}, {"guide": _STRING}),
    "docs": ("Read bundled wavedev reference docs (list pages, read a page, or search sections).",
             {}, {"page": _STRING, "query": _STRING, "limit": _COUNT}),
    "manager": ("Start the wave's manager chat if not already registered.", {}, {}),
    "peek": ("Read the last lines of a chat screen.", {"target": _STRING}, {"lines": _COUNT}),
    "events": ("Read recent events, or page forward after a sequence number.", {}, {"since": _COUNT, "limit": _COUNT}),
    "question": ("Read the current question or screen for a chat.", {"target": _STRING}, {}),
    "ask": ("Ask a chat a question in a read-only fork of its session; its live chat is untouched.",
            {"target": _STRING, "question": _STRING}, {}),
    "send": ("Send text, saved review findings, a guide update with an optional note, or plan revision feedback.",
             {"target": _STRING | {"description": "Chat or guide ID."}},
             {"text": _STRING | {"description": "Message, guide update note, or plan revision feedback."},
              "findings": _STRING | {"description": "Review ID; do not combine with other send modes."},
              "guide_update": {"type": "boolean", "description": "Send the guide diff and reasons, then optional text."},
              "revise_plan": {"type": "boolean", "description": "Use text as feedback on a pending plan without "
                             "approving it. Do not combine with findings or guide_update."}}),
    "record_change": ("Record a guide or index change. Use amend for guide edits and index for index edits.",
                      {"kind": {"type": "string", "enum": list(history.KINDS)}, "guides": _STRINGS, "why": _STRING},
                      {"question": _STRING, "split_from": _STRING, "merged_into": _STRING}),
    "why": ("Set the reason for a recorded change.", {"change": _STRING, "text": _STRING}, {}),
    "changes": ("List recorded changes, optionally for one guide.", {}, {"guide": _STRING}),
    "set": (f"Override a guide setting ({guides.ALLOWED_SETTINGS_TEXT}).",
            {"guide": _STRING, "key": _STRING, "value": _STRING}, {}),
    "layout": ("Arrange live chats in tabs, side, stack or tiled mode.",
               {"mode": {"type": "string", "enum": list(chats.LAYOUTS)}}, {"chats": _STRINGS}),
    "start": ("Start workers for the specified guides. When plan=true, starts in the plan role first "
              "(switching to impl on approval). Pass model/harness to override both plan and impl, "
              "or overrides for specific roles (roles.plan.model, roles.impl.model).",
              {"guides": _STRINGS}, {"profile": _STRING, "plan": {"type": "boolean"}, "isolation": _STRING,
                                     "model": _STRING, "harness": _STRING,
                                     "overrides": {"type": "object", "additionalProperties": _STRING}}),
    "impl": ("Approve a guide's plan and enter implementation.", {"guide": _STRING}, {}),
    "review": ("Review completed guides.", {"guides": _STRINGS},
               {"route": {"type": "string", "enum": list(reviews.ROUTES)}}),
    "when": ("Run a wavedev command once a guide condition matches.",
             {"guides": _STRINGS, "event": _STRING,
              "run": _STRINGS | {"description": "Public wavedev subcommand followed by separate argument tokens, "
                                               "without the wavedev prefix."}}, {}),
    "triggers": ("List active triggers.", {}, {}),
    "cancel_trigger": ("Cancel an active trigger.", {"id": _COUNT}, {}),
    "prune": ("Close selected chats, or only workers of done guides and finished reviewers when omitted.",
              {}, {"chats": _STRINGS}),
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
        elif kind == "object":
            valid = isinstance(value, dict) and all(isinstance(k, str) and isinstance(v, str) for k, v in value.items())
        elif kind == "integer":
            valid = type(value) is int and value >= 0
        elif kind == "boolean":
            valid = isinstance(value, bool)
        else:
            valid = isinstance(value, str)
        if not valid:
            raise WavedevError(f"invalid {key}: expected {kind}")
        if (choices := fields[key].get("enum")) is not None and value not in choices:
            raise WavedevError(f"invalid {key}: {value}; expected one of: {', '.join(choices)}")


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
        case "config":
            return config.format_summary(config.describe(wave, args.get("guide")))
        case "docs":
            if "page" in args and "query" in args:
                raise WavedevError("docs accepts either page or query, not both")
            if "page" in args:
                return docs.read_page(args["page"])["content"]
            if "query" in args:
                return docs.format_search(docs.search(args["query"].split(), limit=args.get("limit", 20)))
            return docs.format_index()
        case "manager":
            cid = chats.ensure_manager(wave)
            return chats.launch_hint(wave, cid) if cid else "manager already registered"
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
            guide_update = args.get("guide_update", False)
            revise_plan = args.get("revise_plan", False)
            text = args.get("text")
            if "findings" in args:
                if revise_plan:
                    raise WavedevError("findings cannot be combined with revise_plan=true")
                if text is not None or guide_update:
                    raise WavedevError("findings cannot be combined with text or guide_update=true")
                return reviews.send(wave, args["target"], args["findings"], caller)
            if revise_plan:
                if guide_update:
                    raise WavedevError("guide_update=true cannot be combined with revise_plan=true")
                if not text or not text.strip():
                    raise WavedevError("plan revision requires non-empty feedback text")
            return chats.send(wave, args["target"], text, caller, guide_update=guide_update, revise_plan=revise_plan)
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
            overrides = {}
            if "profile" in args:
                overrides["profile"] = args["profile"]
            if "plan" in args:
                overrides["plan"] = "true" if args["plan"] else "false"
            if "isolation" in args:
                overrides["isolation"] = args["isolation"]
            if "harness" in args:
                overrides["roles.plan.harness"] = overrides["roles.impl.harness"] = args["harness"]
            if "model" in args:
                overrides["roles.plan.model"] = overrides["roles.impl.model"] = args["model"]
            overrides.update(args.get("overrides", {}))
            cids = chats.start_guides(wave, args["guides"], caller, overrides=overrides or None)
            lines = []
            for cid in cids:
                rec = chats.read(wave, cid)
                lines.append(f"{chats.launch_hint(wave, cid)} ({rec['role']}: harness={rec['harness']} model={rec['model']})")
            return "\n".join(lines)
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
            claimed = guides.finish(wave, gid, caller)
            return json.dumps({"guide": gid, "report": str(wave / "reports" / f"{gid}.md"), "auto_claimed": claimed})
