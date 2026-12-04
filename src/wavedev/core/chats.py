import importlib
import importlib.util
import json
import os
import re
import shlex
import subprocess
import sys
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from types import ModuleType
from uuid import uuid4

from . import WavedevError, events, git, guides, prompts, store, tools
from .wave import status_text

# -P: never import a same-named module from the chat cwd (the project checkout).
WAVEDEV_ARGV = [sys.executable, "-P", "-m", "wavedev"]


@dataclass
class Launch:
    argv: list[str]
    env: dict[str, str] = field(default_factory=dict)
    files: dict[str, str] = field(default_factory=dict)


@dataclass
class Chat:
    id: str
    role: str
    guide: str | None
    phase: str | None
    profile: str
    settings: dict
    model: str
    session: str | None
    cwd: Path
    add_dirs: list[str]
    tools: list[str]
    mcp_argv: list[str]
    hook_argv: list[str]
    wave: Path


def load_adapter(kind: str, name: str, cfg: dict, wave: Path) -> ModuleType:
    if kind not in ("harness", "frontend") or not re.fullmatch(r"[\w-]+", name):
        raise WavedevError(f"invalid {kind} adapter: {name}")
    roots = [Path.home() / ".config/wavedev/adapters", *(wave / p for p in cfg.get("adapters_path", []))]
    for root in reversed(roots):
        path = root / kind / f"{name}.py"
        if path.is_file():
            spec = importlib.util.spec_from_file_location(f"wavedev_{kind}_{name}", path)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            return module
    try:
        return importlib.import_module(f"wavedev.adapters.{kind}.{name}")
    except ModuleNotFoundError as exc:
        raise WavedevError(f"cannot load {kind} adapter {name}: {exc}") from exc


def _path(wave, chat_id):
    if not re.fullmatch(r"[\w-]+", chat_id):
        raise WavedevError(f"invalid chat: {chat_id}")
    return store.wavedev_dir(wave) / "chats" / f"{chat_id}.json"


def read(wave: Path, chat_id: str) -> dict:
    record = store.read_json(_path(wave, chat_id))
    if record is None:
        raise WavedevError(f"missing chat record: {chat_id}")
    return record


def resolve_target(wave: Path, target: str) -> str:
    if _path(wave, target).is_file():
        return target
    if re.fullmatch(r"[0-9]{1,2}", target):
        ids = guides.load_state(wave, target.zfill(2))["chats"]
        if ids:
            return ids[-1]
    raise WavedevError(f"no chat for target: {target}")


def handle(wave, chat_id):
    handles = store.read_json(store.wavedev_dir(wave) / "local/handles.json", {})
    return handles.get(chat_id, {}).get("handle")


def _guide(wave, gid, active=False):
    guide = guides.lookup(wave, gid) if gid is not None else None
    if guide and active and guide.status == "dropped":
        raise WavedevError(f"guide {guide.id} is dropped")
    return guide


def _context(wave, record, cfg, phase):
    cid, role = record["id"], record["role"]
    cwd = Path(record["cwd"])
    add_dirs = list(cfg["add_dirs"])
    if not wave.is_relative_to(cwd) and str(wave) not in add_dirs:
        add_dirs.append(str(wave))
    return Chat(cid, role, record["guide"], phase, record["profile"], cfg["chats"][record["profile"]],
                record["model"], record["session"], cwd, add_dirs, tools.for_role(role),
                WAVEDEV_ARGV + ["mcp", "--wave", str(wave), "--chat", cid],
                WAVEDEV_ARGV + ["hook", record["harness"]], wave)


def _script(chat, launch):
    run = store.wavedev_dir(chat.wave) / "local/run"
    files = run / chat.id
    run.mkdir(mode=0o700, exist_ok=True)
    files.mkdir(exist_ok=True)
    settings = chat.settings
    extra = {k: prompts.content(chat.wave, v) for k, v in settings.get("files", {}).items()}
    for name, value in (extra | launch.files).items():
        target = (files / name).resolve()
        if not target.is_relative_to(files) or target == files:
            raise WavedevError(f"invalid launch file name: {name}")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(value, encoding="utf-8")
    env = settings.get("env", {}) | launch.env | {"WAVEDEV_WAVE": str(chat.wave), "WAVEDEV_CHAT": chat.id}
    lines = ["#!/bin/sh"]
    for key, value in env.items():
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
            raise WavedevError(f"invalid environment variable: {key}")
        lines.append(f"export {key}={shlex.quote(str(value).replace('{files}', str(files)))}")
    argv = launch.argv.copy()
    i = argv.index("--") if "--" in argv else len(argv)
    argv[i:i] = settings.get("args", [])
    lines += [f"cd {shlex.quote(str(chat.cwd))} || exit 1",
              shlex.join(arg.replace("{files}", str(files)) for arg in argv),
              shlex.join(chat.hook_argv + ["exit"]) + " </dev/null"]
    script = run / f"{chat.id}.sh"
    script.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return ["sh", str(script)]


def _frontend(wave, cfg):
    return load_adapter("frontend", cfg["frontend"], cfg, wave)


def _launch(chat, cfg, harness, mode, prompt, respawn=None):
    argv = _script(chat, harness.launch(chat, mode, prompt))
    frontend = _frontend(chat.wave, cfg)
    if respawn is not None:
        pane = frontend.respawn(respawn, argv, chat.cwd)
    else:
        wave_id = store.read_json(store.wavedev_dir(chat.wave) / "wave.json")["id"]
        session = cfg["session"].replace("{wave}", wave_id)
        pane = frontend.open(session, chat.id, f"{chat.role}:{chat.guide}" if chat.guide else chat.role, argv, chat.cwd)
    events.set_handle(chat.wave, chat.id, handle=pane)


def _worker_id(wave, gid):
    for letter in "abcdefghijklmnopqrstuvwxyz":
        cid = f"{gid}-{letter}"
        if not _path(wave, cid).exists():
            return cid
    raise WavedevError(f"no free chat ID for {gid}")


def _new_chat(wave, cfg, guide, cid, role, cwd, pane=None):
    gid = guide.id if guide else None
    profile = cfg["roles"][role]
    if profile not in cfg["chats"]:
        raise WavedevError(f"unknown chat profile: {profile}")
    settings = cfg["chats"][profile]
    harness = load_adapter("harness", settings["harness"], cfg, wave)
    record = dict(id=cid, role=role, guide=gid, harness=settings["harness"], profile=profile,
                  model=settings["model"], session=str(uuid4()) if "preset_session" in harness.CAPS else None,
                  cwd=str(cwd), status="working", question=None, started=datetime.now(UTC).isoformat(),
                  ended=None, transcript=None)
    chat = _context(wave, record, cfg, role if guide else None)
    variables = dict(wave=wave, guide=gid, guide_path=guide.path if guide else "", chat=cid, repo=chat.cwd,
                     commit_instruction="Commit your changes before calling done." if cfg["commit"]["instruct"] else "")
    if role == "manager":
        index = next(wave.glob("00_*.md"), None)
        variables.update(index=index.read_text(encoding="utf-8") if index else "", status=status_text(wave))
    prompt = prompts.render(wave, role, cfg, settings, variables)
    _launch(chat, cfg, harness, "start", prompt, respawn=pane)
    store.write_json(_path(wave, cid), record)
    return record


def _start(wave, role, gid, by=None):
    wave = wave.resolve()
    event = None
    with store.lock(wave):
        guide = _guide(wave, gid, active=True)
        cfg = guides.settings(wave, guide)
        wave_path = store.wavedev_dir(wave) / "wave.json"
        info = store.read_json(wave_path)
        start_guide = role is None
        entry = None
        cwd = info["repo"]
        if guide:
            gid = guide.id
            state = guides.load_state(wave, gid)
            phase = state["phase"]
            if start_guide:
                if phase != "todo":
                    raise WavedevError(f"guide {gid} already started ({phase})")
                role = "plan" if cfg["plan"] else "impl"
            if role not in ("plan", "impl"):
                raise WavedevError(f"invalid worker role: {role}")
            cid = _worker_id(wave, gid)
            if role == "impl":
                if state["isolation"] is None:
                    entry = events._impl_entry(wave, gid, cfg)
                cwd = git.workdir(wave, entry or state, cfg)
        else:
            if role not in ("planner", "manager"):
                raise WavedevError(f"role {role} requires a guide")
            cid = role
            if info[role]:
                raise WavedevError(f"{role} already registered; reopen it instead")
        record = _new_chat(wave, cfg, guide, cid, role, cwd)
        if not guide:
            info[role] = cid
            store.write_json(wave_path, info)
        if start_guide:
            event = events._record(wave, "guide.started", gid, cid, {"phase": role, "chat": cid, "by": by},
                                   impl_entry=entry)
    if event:
        events._notify(wave, event)
    return record


def start_chat(wave, role, guide=None) -> dict:
    return _start(wave, role, guide)


def start_guides(wave, gids: list[str], by) -> list[str]:
    return [_start(wave, None, gid, by)["id"] for gid in gids]


def _current(wave, target, active=False):
    cid = resolve_target(wave, target)
    record = read(wave, cid)
    guide = _guide(wave, record["guide"], active=active)
    cfg = guides.settings(wave, guide)
    phase = guides.load_state(wave, guide.id)["phase"] if guide else None
    return _context(wave, record, cfg, phase), cfg, record


def _respawn_impl(wave, record, cfg, *, force=False):
    gid, cid = record["guide"], record["id"]
    state = guides.load_state(wave, gid)
    if state["phase"] != "impl" or state["chats"][-1] != cid:
        return
    cwd = git.workdir(wave, state, cfg)
    profile = cfg["roles"]["impl"]
    if not force and record["cwd"] == str(cwd) and record["profile"] == profile:
        return
    settings = cfg["chats"][profile]
    frontend = _frontend(wave, cfg)
    pane = handle(wave, cid)
    if pane and ("respawn" not in frontend.CAPS or not frontend.alive(pane)):
        pane = None
    if settings["harness"] != record["harness"]:
        new_id = _worker_id(wave, gid)
        _new_chat(wave, cfg, guides.lookup(wave, gid), new_id, "impl", cwd, pane)
        state["chats"].append(new_id)
        guides.save_state(wave, state)
        events.set_handle(wave, cid, handle=None)
        record.update(role="plan", status="exited", ended=datetime.now(UTC).isoformat())
    else:
        record.update(cwd=str(cwd), profile=profile, model=settings["model"], role="impl")
        if pane:
            chat = _context(wave, record, cfg, "impl")
            harness = load_adapter("harness", record["harness"], cfg, wave)
            _launch(chat, cfg, harness, "resume", "Plan approved. Implement it.", respawn=pane)
    store.write_json(_path(wave, cid), record)


def impl(wave, gid, by) -> None:
    with store.lock(wave):
        guide = _guide(wave, gid, active=True)
        chat, cfg, record = _current(wave, guide.id)
        if chat.phase != "plan":
            raise WavedevError(f"guide {gid} is not in plan")
        entry = events._impl_entry(wave, guide.id, cfg)
        question = record["question"] or {}
        plan = {"plan": question["text"]} if question.get("kind") == "plan" and question.get("text") else {}
        event = events._record(wave, "plan.approved", guide.id, chat.id, {"by": by} | plan, impl_entry=entry)
        _respawn_impl(wave, read(wave, chat.id), cfg, force=True)
    events._notify(wave, event)


def _resume(chat, cfg, record, prompt):
    harness = load_adapter("harness", record["harness"], cfg, chat.wave)
    _launch(chat, cfg, harness, "resume", prompt)
    record.update(status="working" if prompt else "idle", question=None, ended=None)
    store.write_json(_path(chat.wave, chat.id), record)


def reopen(wave, target, prompt=None) -> str:
    with store.lock(wave):
        chat, cfg, record = _current(wave, target)
        pane = handle(wave, chat.id)
        if pane and _frontend(wave, cfg).alive(pane):
            raise WavedevError(f"chat {chat.id} is already open")
        _resume(chat, cfg, record, prompt)
    return chat.id


def _deliver(chat, cfg, record, text):
    wave = chat.wave
    pane = handle(wave, chat.id)
    frontend = _frontend(wave, cfg)
    if pane and frontend.alive(pane):
        # Enter in an open dialog would confirm its first option; close it before typing.
        if record["status"] == "waiting":
            harness = load_adapter("harness", record["harness"], cfg, wave)
            frontend.keys(pane, *harness.dismiss_keys())
        frontend.type_text(pane, text)
    else:
        _resume(chat, cfg, record, text)


def _guide_update(chat, cfg):
    from . import history

    wave, gid = chat.wave, chat.guide
    if gid is None:
        raise WavedevError("guide update requires a worker with a guide")
    sha = history.snapshot(wave)
    state = guides.load_state(wave, gid)
    since = state["seen"]["last_sent"]
    if since is None:
        raise WavedevError(f"guide {gid} has no last-sent version")
    if not history.is_behind(wave, gid, state):
        raise WavedevError(f"guide {gid} is not behind")
    reasons = []
    for change in history.changes_since(wave, gid, since):
        by = change["by"].get("chat", "user")
        reasons.append(f"{change['id']} ({change['kind']}, {by}): {change['why'] or 'reason missing'}")
    variables = dict(guide=gid, from_version=history.version(wave, gid, since), to_version=history.version(wave, gid, sha),
                     reasons="\n".join(reasons), diff=history.diff(wave, gid, since))
    return prompts.render(wave, "guide-update", cfg, {}, variables), sha


def send(wave, target, text: str | None, by: str | None, *, guide_update=False) -> str:
    if (text is not None) == guide_update:
        raise WavedevError("send requires exactly one of text or guide_update=true")
    with store.lock(wave):
        chat, cfg, record = _current(wave, target, active=True)
        data = {"by": by}
        if guide_update:
            text, data["version"] = _guide_update(chat, cfg)
        elif by == "planner":
            text = prompts.render(wave, "answer", cfg, {}, {"text": text})
        _deliver(chat, cfg, record, text)
        name = "guide_update.sent" if guide_update else "message.sent"
        event = events._record(wave, name, chat.guide, chat.id, data)
    events._notify(wave, event)
    return chat.id


def peek(wave, target, lines=40) -> str:
    chat, cfg, _ = _current(wave, target)
    pane = handle(wave, chat.id)
    frontend = _frontend(wave, cfg)
    if not pane or not frontend.alive(pane):
        raise WavedevError(f"chat {chat.id} is closed")
    return frontend.capture(pane, lines)


def question(wave, target) -> dict:
    cid = resolve_target(wave, target)
    record = read(wave, cid)
    result = {"chat": cid, "status": record["status"]}
    if record["question"] is not None:
        return result | {"question": record["question"]}
    return result | {"screen": peek(wave, cid)}


def prune(wave, chat_ids: list[str] | None, by) -> list[str]:
    targets = chat_ids if chat_ids is not None else sorted(p.stem for p in (store.wavedev_dir(wave) / "chats").glob("*.json"))
    closed = []
    for target in targets:
        with store.lock(wave):
            chat, cfg, record = _current(wave, target)
            if chat_ids is None and (not chat.guide or (chat.phase != "done" and record["status"] != "idle")):
                continue
            pane = handle(wave, chat.id)
            frontend = _frontend(wave, cfg)
            if not pane or not frontend.alive(pane):
                continue
            frontend.close(pane)
            event = events._record(wave, "chat.ended", chat.guide, chat.id, {"by": by})
            closed.append(chat.id)
        events._notify(wave, event)
    return closed


def hook(harness: str, native: str, stdin_text: str, env: Mapping) -> None:
    if not env.get("WAVEDEV_WAVE") or not env.get("WAVEDEV_CHAT"):
        return
    wave = Path(env["WAVEDEV_WAVE"])
    try:
        payload = json.loads(stdin_text) if stdin_text.strip() else {}
        cid = env["WAVEDEV_CHAT"]
        respawn = False
        with store.lock(wave):
            record = read(wave, cid)
            if native == "respawn":
                _respawn_impl(wave, record, guides.settings(wave, _guide(wave, record["guide"])))
                return
            if native == "exit":
                if record["status"] == "exited":
                    return
                translated = [{"name": "chat.ended", "data": {}}]
            else:
                chat, cfg, _ = _current(wave, cid)
                translated = load_adapter("harness", harness, cfg, wave).translate(native, payload, chat)
            recorded = []
            for event in translated:
                entry = None
                if event["name"] == "plan.approved" and chat.phase == "plan":
                    entry = events._impl_entry(wave, chat.guide, cfg)
                    respawn = chat.cwd != git.workdir(wave, entry, cfg) or chat.profile != cfg["roles"]["impl"]
                    chat.phase = "impl"
                recorded.append(events._record(wave, event["name"], record["guide"], cid, event["data"],
                                               impl_entry=entry))
        if respawn:
            subprocess.Popen(WAVEDEV_ARGV + ["hook", harness, "respawn"],
                             env=os.environ | {"WAVEDEV_WAVE": str(wave), "WAVEDEV_CHAT": cid},
                             start_new_session=True, stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for event in recorded:
            events._notify(wave, event)
    except Exception as exc:
        events.local_error(wave, f"{harness}/{native}: {exc}")
