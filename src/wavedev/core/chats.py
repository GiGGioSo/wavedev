import fcntl
import gzip
import importlib
import importlib.util
import json
import math
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
import time
from collections.abc import Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory
from types import ModuleType
from uuid import uuid4

from . import WavedevError, config, events, git, guides, prompts, store
from .wave import status_text

# -P: never import a same-named module from the chat cwd (the project checkout).
WAVEDEV_ARGV = [sys.executable, "-P", "-m", "wavedev"]
LAYOUTS = ("tabs", "side", "stack", "tiled")
_READY_TIMEOUT = 30
_SUBMIT_WAITS = (3, 4, 6)
_FORM_DISMISS_TIMEOUT = 2
_POLL = 0.05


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
    harness_settings: dict = field(default_factory=dict)
    transcript_path: str | None = None


def _adapter_roots(wave, cfg):
    return [Path.home() / ".config/wavedev/adapters", *(wave / p for p in cfg.get("adapters_path", []))]


def load_adapter(kind: str, name: str, cfg: dict, wave: Path) -> ModuleType:
    if kind not in ("harness", "frontend") or not re.fullmatch(r"[\w-]+", name):
        raise WavedevError(f"invalid {kind} adapter: {name}")
    for root in reversed(_adapter_roots(wave, cfg)):
        path = root / kind / f"{name}.py"
        if path.is_file():
            spec = importlib.util.spec_from_file_location(f"wavedev_{kind}_{name}", path)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            return module
    return load_builtin(kind, name)


def load_builtin(kind, name):
    if kind not in ("harness", "frontend") or not re.fullmatch(r"[\w-]+", name):
        raise WavedevError(f"invalid {kind} adapter: {name}")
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
    if not isinstance(record, dict) or record.get("id") != chat_id:
        raise WavedevError(f"mismatched chat record: {chat_id}")
    return record


def resolve_target(wave: Path, target: str) -> str:
    if _path(wave, target).is_file():
        return target
    if re.fullmatch(r"[0-9]{1,2}", target):
        ids = guides.load_state(wave, target.zfill(2))["chats"]
        if ids:
            return ids[-1]
    raise WavedevError(f"no chat for target: {target}")


def _local(wave, chat_id):
    handles = store.read_json(store.wavedev_dir(wave) / "local/handles.json", {})
    return handles.get(chat_id, {})


def handle(wave, chat_id):
    return _local(wave, chat_id).get("handle")


def _guide(wave, gid, active=False):
    guide = guides.lookup(wave, gid) if gid is not None else None
    if guide and active and guide.status == "dropped":
        raise WavedevError(f"guide {guide.id} is dropped")
    return guide


def _context(wave, record, cfg, phase):
    from . import tools

    cid, role = record["id"], record["role"]
    cwd = Path(record["cwd"])
    if cfg["repo"]:
        original = Path(store.read_json(store.wavedev_dir(wave) / "wave.json")["repo"])
        effective = git.repo(wave)
        already_rebased = effective.is_relative_to(original) and cwd.is_relative_to(effective)
        if cwd.is_relative_to(original) and not already_rebased:
            cwd = effective / cwd.relative_to(original)
    add_dirs = list(cfg["add_dirs"])
    if not wave.is_relative_to(cwd) and str(wave) not in add_dirs:
        add_dirs.append(str(wave))
    settings = cfg["chats"][record["profile"]] | {"model": record["model"], "harness": record["harness"]}
    return Chat(cid, role, record["guide"], phase, record["profile"], settings,
                record["model"], record["session"], cwd, add_dirs, tools.for_role(role),
                WAVEDEV_ARGV + ["mcp", "--wave", str(wave), "--chat", cid],
                WAVEDEV_ARGV + ["hook", record["harness"]], wave,
                cfg.get("harness", {}).get(record["harness"], {}), _local(wave, cid).get("transcript_path"))


def _write_files(files, contents):
    for name, value in contents.items():
        target = (files / name).resolve()
        if not target.is_relative_to(files) or target == files:
            raise WavedevError(f"invalid launch file name: {name}")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(value, encoding="utf-8")


def _script(chat, launch):
    run = store.wavedev_dir(chat.wave) / "local/run"
    files = run / chat.id
    run.mkdir(mode=0o700, exist_ok=True)
    if run.is_symlink() or files.is_symlink():
        raise WavedevError(f"unsafe launch directory: {files}")
    files.mkdir(exist_ok=True)
    settings = chat.settings
    extra = {k: prompts.content(chat.wave, v) for k, v in settings.get("files", {}).items()}
    _write_files(files, extra | launch.files)
    env = settings.get("env", {}) | launch.env | {"WAVEDEV_WAVE": str(chat.wave), "WAVEDEV_CHAT": chat.id}
    env["WAVEDEV_LAUNCH"] = uuid4().hex
    lines = ["#!/bin/sh"]
    for key, value in env.items():
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
            raise WavedevError(f"invalid environment variable: {key}")
        lines.append(f"export {key}={shlex.quote(str(value).replace('{files}', str(files)))}")
    argv = launch.argv.copy()
    i = argv.index("--") if "--" in argv else len(argv)
    argv[i:i] = settings.get("args", [])
    # A pid handle identifies this shell. Forward prune's TERM to the interactive child.
    lines += [f"cd {shlex.quote(str(chat.cwd))} || exit 1",
              'manual=$1',
              'run() {',
              '    if [ "$manual" != pid ]; then "$@" 3<&-; return; fi',
              '    "$@" <&3 3<&- & child=$!',
              "    trap 'kill -TERM \"$child\" 2>/dev/null; wait \"$child\"' TERM HUP",
              '    wait "$child"; }',
              'run ' + shlex.join(arg.replace("{files}", str(files)) for arg in argv) + ' 3<&0',
              shlex.join(chat.hook_argv + ["exit"]) + " </dev/null"]
    script = run / f"{chat.id}.sh"
    store.replace_file(script, ("\n".join(lines) + "\n").encode())
    events.set_handle(chat.wave, chat.id, launch=env["WAVEDEV_LAUNCH"], starting=True, submitted=None)
    return ["sh", str(script)]


def _frontend(wave, cfg, local=None):
    name = local.get("frontend", cfg["frontend"]) if local and local.get("handle") else cfg["frontend"]
    return load_adapter("frontend", name, cfg, wave)


def resolve_session_name(wave: Path, cfg: dict, env: Mapping | None = None) -> str:
    if cfg["session"] != "current":
        return cfg["session"]
    frontend = _frontend(wave, cfg)
    current = frontend.current_session(os.environ if env is None else env) if hasattr(frontend, "current_session") else None
    return current or "wave-{wave}"


def _open_pane(frontend, chat, cfg, argv):
    wave_id = store.read_json(store.wavedev_dir(chat.wave) / "wave.json")["id"]
    session = resolve_session_name(chat.wave, cfg).replace("{wave}", wave_id)
    label = f"{chat.role}:{chat.guide}" if chat.guide else chat.role
    return frontend.open(session, chat.id, label, argv, chat.cwd)


def _launch(chat, cfg, harness, mode, prompt, respawn=None):
    previous = _local(chat.wave, chat.id)
    argv = _script(chat, harness.launch(chat, mode, prompt))
    frontend = _frontend(chat.wave, cfg, respawn)
    try:
        if respawn is not None:
            pane = frontend.respawn(respawn["handle"], argv, chat.cwd)
            name = respawn.get("frontend", cfg["frontend"])
        else:
            name = cfg["frontend"]
            pane = _open_pane(frontend, chat, cfg, argv)
    except BaseException:
        # The old process still carries the previous token; keep its exit hook valid.
        events.set_handle(chat.wave, chat.id, **{k: previous.get(k) for k in ("launch", "starting", "submitted")})
        raise
    events.set_handle(chat.wave, chat.id, handle=pane, frontend=name, manual=name if pane is None else None)
    return pane


def _worker_id(wave, gid):
    for letter in "abcdefghijklmnopqrstuvwxyz":
        cid = f"{gid}-{letter}"
        if not _path(wave, cid).exists():
            return cid
    raise WavedevError(f"no free chat ID for {gid}")


def _prompt_variables(wave, cfg, guide, cid, cwd):
    return dict(wave=wave, guide=guide.id if guide else None, guide_path=guide.path if guide else "",
                chat=cid, repo=cwd,
                commit_instruction="Commit your changes before calling done." if cfg["commit"]["instruct"] else "")


def _render_role_prompt(wave, cfg, guide, cid, role, cwd, settings, prompt_vars=None):
    variables = _prompt_variables(wave, cfg, guide, cid, cwd)
    if role == "manager":
        index = next(wave.glob("00_*.md"), None)
        text = ""
        if index:
            try:
                fd = os.open(index, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
                with os.fdopen(fd, encoding="utf-8") as stream:
                    if not stat.S_ISREG(os.fstat(fd).st_mode):
                        raise WavedevError(f"unsafe index file: {index}")
                    text = stream.read()
            except OSError as exc:
                raise WavedevError(f"unsafe index file: {index}") from exc
        variables.update(index=text, status=status_text(wave))
    if prompt_vars:
        variables.update(prompt_vars)
    return prompts.render(wave, role, cfg, config.role_prompt(cfg, role, settings), variables)


def _new_chat(wave, cfg, guide, cid, role, cwd, pane=None, adopted=None, prompt_vars=None, *, approved=False):
    gid = guide.id if guide else None
    profile, settings = config.resolve_role_chat(cfg, role)
    if adopted and settings["harness"] != adopted[0]:
        profile = next((p for p, s in cfg["chats"].items() if s.get("harness") == adopted[0]), None)
        if profile is None:
            raise WavedevError(f"add a chat profile for harness {adopted[0]}")
        settings = dict(cfg["chats"][profile])
    name = settings["harness"]
    harness = load_adapter("harness", name, cfg, wave)
    session = adopted[1] if adopted else (str(uuid4()) if "preset_session" in harness.CAPS else None)
    record = dict(id=cid, role=role, guide=gid, harness=name, profile=profile,
                  model=settings["model"], session=session,
                  cwd=str(cwd), status="working", question=None, started=datetime.now(UTC).isoformat(),
                  ended=None, transcript=None)
    chat = _context(wave, record, cfg, role if guide else None)
    prompt = _render_role_prompt(wave, cfg, guide, cid, role, chat.cwd, settings, prompt_vars)
    if approved:
        plan = store.wavedev_dir(wave) / "plans" / f"{gid}.md"
        if plan.is_file():
            prompt += f"\n\nRead the approved plan at {plan} before implementing."
    if adopted:
        record["status"] = "idle"
        if source := harness.transcript(chat, None):
            chat.transcript_path = str(source)
        events.set_handle(wave, cid, adopted=True, transcript_path=chat.transcript_path)
        _script(chat, harness.launch(chat, "resume", prompt))
    else:
        _launch(chat, cfg, harness, "start", prompt, respawn=pane)
    store.write_json(_path(wave, cid), record)
    return record


def _start(wave, role, gid, by=None, adopted=None, *, if_missing=False):
    wave = wave.resolve()
    with store.lock(wave):
        guide = _guide(wave, gid, active=True)
        cfg = guides.settings(wave, guide)
        wave_path = store.wavedev_dir(wave) / "wave.json"
        info = store.read_json(wave_path)
        start_guide = role is None
        entry = None
        cwd = git.repo(wave)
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
            if start_guide or state["isolation"] is None:
                prepare = events._impl_entry if role == "impl" else events._worktree_entry
                entry = prepare(wave, gid, cfg)
            cwd = git.workdir(wave, entry or state, cfg)
        else:
            if role not in ("planner", "manager"):
                raise WavedevError(f"role {role} requires a guide")
            cid = role
            if info[role]:
                if if_missing:
                    return None
                raise WavedevError(f"{role} already registered; reopen it instead")
        record = _new_chat(wave, cfg, guide, cid, role, cwd, adopted=adopted)
        if not guide:
            info[role] = cid
            if role == "manager":
                previous = store.last_jsonl(store.wavedev_dir(wave) / "events.jsonl")
                events.set_handle(wave, cid, notified_seq=previous["seq"] if previous else 0)
            store.write_json(wave_path, info)
        if start_guide:
            data = {"phase": role, "chat": cid, "by": by}
            if role == "plan" and entry["worktree"]:
                data["worktree_start"] = git.head(cwd)
            events._record(wave, "guide.started", gid, cid, data, impl_entry=entry)
    return record


def start_chat(wave, role, guide=None) -> dict:
    return _start(wave, role, guide)


def _harness_names(wave, cfg, planner):
    yield planner
    for root in [*_adapter_roots(wave, cfg), Path(__file__).parent.parent / "adapters"]:
        for path in sorted((root / "harness").glob("*.py")):
            if path.stem != "__init__" and re.fullmatch(r"[\w-]+", path.stem):
                yield path.stem


def detect_session(wave, cfg, name, session, env):
    _, settings = config.resolve_role_chat(cfg, "planner")
    names = [name] if name else dict.fromkeys(_harness_names(wave, cfg, settings["harness"]))
    for candidate in names:
        adapter = load_adapter("harness", candidate, cfg, wave)
        detected = adapter.own_session(env) if not (name and session) else None
        if detected or (name and session):
            return candidate, session or detected
    raise WavedevError("cannot detect this session; pass --harness and --session")


def adopt(wave, session):
    return _start(wave, "planner", None, adopted=session)


def launch_hint(wave, cid):
    return f"wavedev open {cid}" if _local(wave, cid).get("manual") else cid


def start_guides(wave, gids: list[str], by, *, overrides: dict[str, str] | None = None) -> list[str]:
    if overrides or len(gids) > 1:
        guides.apply_overrides(wave, gids, overrides or {}, by, require_todo=True)
    return [_start(wave, None, gid, by)["id"] for gid in gids]


def _current(wave, target, active=False):
    cid = resolve_target(wave, target)
    record = read(wave, cid)
    guide = _guide(wave, record["guide"], active=active)
    cfg = guides.settings(wave, guide)
    phase = guides.load_state(wave, guide.id)["phase"] if guide else None
    return _context(wave, record, cfg, phase), cfg, record


def focus(wave: Path, target: str) -> bool:
    chat, cfg, _ = _current(wave, target)
    local = _local(wave, chat.id)
    pane = local.get("handle")
    frontend = _frontend(wave, cfg, local)
    if pane and "focus" in frontend.CAPS and frontend.alive(pane):
        frontend.focus(pane)
        return True
    return False


def ensure_manager(wave: Path) -> str | None:
    record = _start(wave, "manager", None, if_missing=True)
    return record["id"] if record else None


def enter(wave: Path, *, auto_manager: bool | None = None) -> dict:
    info = store.read_json(store.wavedev_dir(wave) / "wave.json")
    if not info.get("planner"):
        raise WavedevError("no planner registered; run wavedev plan or wavedev up")
    cfg = guides.settings(wave, None)
    if cfg["frontend"] == "none":
        return {"planner": "wavedev open planner", "manager": None, "focused": False, "manual": True}
    reopen(wave, "planner", if_closed=True)
    want_manager = cfg["auto_manager"] if auto_manager is None else auto_manager
    manager = None
    if want_manager:
        manager = ensure_manager(wave) or reopen(wave, "manager", if_closed=True)
    try:
        focused = focus(wave, "planner")
    except WavedevError:
        focused = False
    return {"planner": "planner", "manager": manager, "focused": focused, "manual": False}


def _pid_start(pid: int) -> str | None:
    if pid < 1:
        return None
    result = subprocess.run(["ps", "-o", "lstart=", "-p", str(pid)], text=True, capture_output=True,
                            env=os.environ | {"LC_ALL": "C", "TZ": "UTC"})
    return result.stdout.strip() if result.returncode == 0 else None


def find_harness_pid(harness_name: str, start_pid: int | None = None) -> int | None:
    pid = os.getppid() if start_pid is None else start_pid
    for _ in range(12):
        if pid <= 1:
            break
        try:
            result = subprocess.run(["ps", "-o", "ppid=,comm=,args=", "-p", str(pid)], capture_output=True, text=True)
        except OSError:
            break
        fields = result.stdout.split(maxsplit=2)
        if result.returncode or len(fields) != 3 or not fields[0].isdigit():
            break
        parent, comm, args = fields
        name = Path(comm).name
        if name == harness_name or (name in ("node", "bun", "python", "python3")
                                    and any(Path(tok).name == harness_name for tok in args.split(maxsplit=2)[:2])):
            return pid
        pid = int(parent)
    return None


def arm_handoff(wave: Path, pid: int, *, auto_manager: bool | None = None, timeout: int = 300) -> None:
    argv = WAVEDEV_ARGV + ["_handoff", "--wave", str(wave), "--pid", str(pid), "--timeout", str(timeout)]
    if start := _pid_start(pid):
        argv.extend(["--start", start])
    if auto_manager is False:
        argv.append("--no-manager")
    subprocess.Popen(argv, start_new_session=True, stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def run_handoff(wave: Path, pid: int, *, auto_manager: bool | None = None, timeout: float = 300.0,
                poll: float = 0.25, start: str | None = None) -> bool:
    if not isinstance(pid, int) or pid <= 1:
        raise WavedevError("handoff pid must be greater than 1")
    if not math.isfinite(timeout) or not 0 < timeout <= 3600:
        raise WavedevError("handoff timeout must be greater than 0 and at most 3600 seconds")
    if not math.isfinite(poll) or poll <= 0:
        raise WavedevError("handoff poll interval must be finite and positive")
    deadline = time.monotonic() + timeout
    while True:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            break
        except PermissionError:
            pass
        if start is not None and _pid_start(pid) != start:
            break
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        time.sleep(min(poll, remaining))
    try:
        enter(wave, auto_manager=auto_manager)
    except Exception as exc:
        events.local_error(wave, f"handoff: {exc}")
        return False
    return True


def ask(wave: Path, target: str, question: str) -> str:
    with store.lock(wave):
        chat, cfg, record = _current(wave, target)
        if not chat.session:
            raise WavedevError(f"chat {chat.id} has no session")
        name = record["harness"]
        harness = load_adapter("harness", name, cfg, wave)
        if "ask" not in harness.CAPS:
            raise WavedevError(f"{name} does not support ask")
        profile, settings = config.resolve_role_chat(cfg, "ask")
        if settings["harness"] != name:
            profile, settings = chat.profile, chat.settings
        fork = replace(chat, role="ask", profile=profile, settings=settings, model=settings["model"], tools=[])
        prompt = prompts.render(wave, "ask", cfg, config.role_prompt(cfg, "ask", settings), {
            "question": question, "chat": chat.id, "guide": chat.guide or "", "wave": wave})
        launch = harness.launch(fork, "ask", prompt)

    run = store.wavedev_dir(wave) / "local/run"
    run.mkdir(mode=0o700, exist_ok=True)
    with TemporaryDirectory(dir=run, prefix=f"ask-{chat.id}-") as files:
        _write_files(Path(files), launch.files)
        argv = [arg.replace("{files}", files) for arg in launch.argv]
        env = os.environ | settings.get("env", {}) | launch.env
        env = {k: str(v) for k, v in env.items() if not k.startswith("WAVEDEV_")}
        try:
            result = subprocess.run(argv, cwd=chat.cwd, env=env, stdin=subprocess.DEVNULL,
                                    capture_output=True, text=True)
        except OSError as exc:
            raise WavedevError(f"ask {chat.id} failed: {exc}") from exc
    if result.returncode:
        detail = "\n".join(result.stderr.strip().splitlines()[-20:]) or f"exit {result.returncode}"
        raise WavedevError(f"ask {chat.id} failed: {detail}")
    answer = result.stdout.strip()
    if not answer:
        raise WavedevError(f"ask {chat.id} returned no answer")
    return answer


def _respawn_impl(wave, record, cfg, *, force=False):
    gid, cid = record["guide"], record["id"]
    state = guides.load_state(wave, gid)
    if state["phase"] != "impl" or state["chats"][-1] != cid:
        events.set_handle(wave, cid, respawn=False)
        return
    cwd = git.workdir(wave, state, cfg)
    profile, settings = config.resolve_role_chat(cfg, "impl")
    extra = []
    if settings["harness"] == record["harness"]:
        extra = prompts.handoff_includes(wave, cfg, cfg["chats"][record["profile"]], settings)
    if (not force and not extra and record["cwd"] == str(cwd) and record["profile"] == profile
            and record["model"] == settings["model"] and record["harness"] == settings["harness"]):
        events.set_handle(wave, cid, respawn=False)
        return
    local = _local(wave, cid)
    pane = local.get("handle")
    respawn = None
    if pane:
        frontend = _frontend(wave, cfg, local)
        if frontend.alive(pane):
            if "respawn" not in frontend.CAPS:
                raise WavedevError(f"close chat {cid}, then rerun wavedev impl {gid}")
            respawn = local
    if settings["harness"] != record["harness"] or record["cwd"] != str(cwd):
        new_id = _worker_id(wave, gid)
        _new_chat(wave, cfg, guides.lookup(wave, gid), new_id, "impl", cwd, respawn, approved=True)
        state["chats"].append(new_id)
        guides.save_state(wave, state)
        events._record(wave, "chat.ended", gid, cid, {})
        record = read(wave, cid)
        record["role"] = "plan"
    else:
        record.update(cwd=str(cwd), profile=profile, model=settings["model"], role="impl")
        if respawn or local.get("manual"):
            chat = _context(wave, record, cfg, "impl")
            harness = load_adapter("harness", record["harness"], cfg, wave)
            prompt = prompts.APPROVED
            if extra:
                variables = _prompt_variables(wave, cfg, guides.lookup(wave, gid), cid, chat.cwd)
                prompt = prompts.approval(extra, variables)
            if respawn:
                _launch(chat, cfg, harness, "resume", prompt, respawn=respawn)
            else:
                _script(chat, harness.launch(chat, "resume", prompt))
    store.write_json(_path(wave, cid), record)
    events.set_handle(wave, cid, respawn=False)


def impl(wave, gid, by) -> None:
    with store.lock(wave):
        guide = _guide(wave, gid, active=True)
        chat, cfg, record = _current(wave, guide.id)
        if _local(wave, chat.id).get("respawn"):
            return _respawn_impl(wave, record, cfg, force=True)
        if chat.phase != "plan":
            raise WavedevError(f"guide {gid} is not in plan")
        entry, approval = events._approval(wave, guide.id, cfg)
        question = record["question"] or {}
        plan = {"plan": question["text"]} if question.get("kind") == "plan" and question.get("text") else {}
        events._record(wave, "plan.approved", guide.id, chat.id, {"by": by} | plan | approval, impl_entry=entry)
        events.set_handle(wave, chat.id, respawn=True)
        _respawn_impl(wave, read(wave, chat.id), cfg, force=True)


def _resume(chat, cfg, record, prompt):
    harness = load_adapter("harness", record["harness"], cfg, chat.wave)
    if _launch(chat, cfg, harness, "resume", prompt) is None:
        return f"wavedev open {chat.id}"
    record.update(status="working" if prompt else "idle", question=None, ended=None)
    store.write_json(_path(chat.wave, chat.id), record)
    return chat.id


def _started(wave, cid):
    return any(e["chat"] == cid and e["name"] == "chat.started"
               for e in store.read_jsonl(store.wavedev_dir(wave) / "events.jsonl"))


def reopen(wave, target, prompt=None, *, if_closed=False) -> str | None:
    with store.lock(wave):
        chat, cfg, record = _current(wave, target)
        local = _local(wave, chat.id)
        pane = local.get("handle")
        if pane and _frontend(wave, cfg, local).alive(pane):
            if if_closed:
                return None
            raise WavedevError(f"chat {chat.id} is already open")
        if local.get("adopted") and not _started(wave, chat.id):
            prompt = _render_role_prompt(wave, cfg, None, chat.id, chat.role, chat.cwd, chat.settings)
            harness = load_adapter("harness", record["harness"], cfg, wave)
            if _launch(chat, cfg, harness, "resume", prompt) is None:
                return f"wavedev open {chat.id}"
            events.set_handle(wave, chat.id, adopted=False)
            record.update(status="working", question=None, ended=None)
            store.write_json(_path(wave, chat.id), record)
            return chat.id
        # A manually launched chat may never have started; preserve its initial prompt.
        if local.get("manual") == cfg["frontend"]:
            return f"wavedev open {chat.id}"
        return _resume(chat, cfg, record, prompt)


def open_argv(wave, target):
    with store.lock(wave):
        chat, cfg, record = _current(wave, target)
        local = _local(wave, chat.id)
        pane = local.get("handle")
        pid = os.getpid()
        name = cfg["frontend"]
        frontend = _frontend(wave, cfg, local)
        if pane and frontend.alive(pane) and not (
            name != "none" and hasattr(frontend, "same_pane") and frontend.same_pane(pane, os.environ)
        ):
            raise WavedevError(f"chat {chat.id} is already open")
        directory = store.wavedev_dir(wave)
        started = _started(wave, chat.id)
        if started or local.get("adopted"):
            prompt = None
            if not started:
                prompt = _render_role_prompt(wave, cfg, None, chat.id, chat.role, chat.cwd, chat.settings)
            harness = load_adapter("harness", record["harness"], cfg, wave)
            script = _script(chat, harness.launch(chat, "resume", prompt))[1]
        else:
            script = str(directory / "local/run" / f"{chat.id}.sh")
            if not Path(script).is_file():
                raise WavedevError(f"missing start script: {script}")
        pane = _frontend(wave, cfg).own_handle(os.environ, pid)
        if not pane:
            name = "none"
            pane = load_builtin("frontend", "none").own_handle(os.environ, pid)
            if not pane:
                raise WavedevError("cannot identify this terminal process")
        events.set_handle(wave, chat.id, handle=pane, frontend=name, adopted=False)
        record.update(ended=None, status="working", question=None)
        store.write_json(_path(wave, chat.id), record)
    return ["/bin/sh", script, *(["pid"] if name == "none" else [])]


def export_transcript(wave, record):
    chat, cfg, _ = _current(wave, record["id"])
    if not cfg["transcripts"]:
        return
    directory = store.wavedev_dir(wave)
    harness = load_adapter("harness", record["harness"], cfg, wave)
    source = harness.transcript(chat, chat.transcript_path)
    if source and stat.S_ISREG(os.lstat(source).st_mode):
        if not cfg["share_transcripts"]:
            ignore = directory / ".gitignore"
            if ignore.is_symlink():
                raise WavedevError(f"unsafe ignore file: {ignore}")
            data = ignore.read_bytes() if ignore.exists() else b""
            if b"transcripts/" not in data.splitlines():
                if data and not data.endswith(b"\n"):
                    data += b"\n"
                store.replace_file(ignore, data + b"transcripts/\n")
        dest = directory / "transcripts"
        if dest.is_symlink() or not dest.resolve().is_relative_to(wave.resolve()):
            raise WavedevError(f"unsafe transcript directory: {dest}")
        dest.mkdir(exist_ok=True)
        target = dest / f"{chat.id}.jsonl.gz"
        with NamedTemporaryFile(dir=directory / "local", delete=False) as tmp:
            try:
                with (os.fdopen(os.open(source, os.O_RDONLY | os.O_NOFOLLOW), "rb") as src,
                      gzip.GzipFile(filename="", fileobj=tmp, mode="wb") as dst):
                    shutil.copyfileobj(src, dst)
                tmp.flush()
                # Don't follow a directory symlink swapped in while compression was running.
                fd = os.open(dest, os.O_DIRECTORY | os.O_NOFOLLOW)
                try:
                    os.replace(tmp.name, target.name, dst_dir_fd=fd)
                finally:
                    os.close(fd)
            finally:
                Path(tmp.name).unlink(missing_ok=True)
        record["transcript"] = str(target.relative_to(wave))


@contextmanager
def _delivery_lock(wave, cid, *, blocking=True):
    # Never acquire this lock while holding the wave lock: prompt hooks need the latter.
    path = store.wavedev_dir(wave) / "local" / f"{cid}.send.lock"
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "rb") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
        yield


def _pause(deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        return False
    time.sleep(min(_POLL, remaining))
    return True


def _check_prompt(record, *, form=True):
    if record["status"] != "waiting":
        return
    kind = (record["question"] or {}).get("kind")
    if kind == "form" and form:
        return
    guide = record["guide"]
    raise WavedevError(f"chat {record['id']} is waiting on a {kind}: " + (
        f"approve it with wavedev impl {guide}" if kind == "plan" and guide
        else "answer it in its terminal"))


class UncertainDelivery(WavedevError):
    """A notice may have reached the terminal; never paste it again."""


def _live_delivery(wave, cid, frontend, local, record, harness, text, *, idle_only=False):
    pane, launch = local["handle"], local.get("launch")

    def observe():
        current = _local(wave, cid)
        if current.get("launch") != launch or current.get("handle") != pane or current.get("respawn"):
            raise WavedevError(f"chat {cid} changed launches during delivery")
        return read(wave, cid), current.get("submitted") or (0, "")

    status = record["status"]
    if status == "waiting" and not idle_only:
        frontend.keys(pane, *harness.dismiss_keys())
        deadline = time.monotonic() + _FORM_DISMISS_TIMEOUT
        while True:
            with store.lock(wave):
                current, _ = observe()
                _check_prompt(current)
            if current["status"] != "waiting" or not _pause(deadline):
                break

    with store.lock(wave):
        current, previous = observe()
        if idle_only:
            if current["status"] != "idle" or previous != (local.get("submitted") or (0, "")):
                raise WavedevError(f"chat {cid} is not ready for a notice")
        else:
            _check_prompt(current, form=status == "waiting" and current["question"] == record["question"])
    confirm = idle_only or status == "waiting" or current["status"] != "working" or "busy_prompt" in harness.CAPS
    expected = events._prompt_digest(text) if confirm else None

    def acknowledged(*, before_enter=False):
        with store.lock(wave):
            current, submitted = observe()
            if submitted[0] > previous[0] and submitted[1] == expected:
                return True
            # A dismissed form can remain in state until the next real submit.
            same_form = status == "waiting" and current["question"] == record["question"]
            if (current["status"] == "waiting" and not same_form) or submitted[0] > previous[0] or (
                idle_only and before_enter and current["status"] != "idle"
            ):
                raise WavedevError(f"chat {cid} changed prompts before confirming delivery; inspect with wavedev peek {cid}")
            return None if current["status"] == "waiting" else False

    try:
        frontend.type_text(pane, text, submit=False)
        if idle_only and acknowledged(before_enter=True):
            return True
        frontend.keys(pane, "Enter")
        if not confirm:
            return False
        for i, wait in enumerate(_SUBMIT_WAITS):
            deadline = time.monotonic() + wait
            while True:
                result = acknowledged()
                if result or not _pause(deadline):
                    break
            if result:
                return True
            if result is None:
                break
            if i + 1 < len(_SUBMIT_WAITS):
                if idle_only and acknowledged(before_enter=True):
                    return True
                frontend.keys(pane, "Enter")
        raise WavedevError(f"chat {cid} did not confirm delivery; text may still be in the input box (wavedev peek {cid})")
    except (WavedevError, OSError, ValueError) as exc:
        if idle_only:
            raise UncertainDelivery(str(exc)) from exc
        raise


def _send(wave, target, compose):
    cid = resolve_target(wave, target)
    with _delivery_lock(wave, cid):
        deadline = time.monotonic() + _READY_TIMEOUT
        while True:
            with store.lock(wave):
                chat, cfg, record = _current(wave, target, active=True)
                if chat.id != cid:
                    raise WavedevError(f"chat for {target} changed; retry send")
                local = _local(wave, cid)
                if local.get("respawn"):
                    raise WavedevError(f"chat {cid} is awaiting handoff; retry wavedev impl {chat.guide}")
                _check_prompt(record)
                pane = local.get("handle")
                frontend = _frontend(wave, cfg, local)
                alive = pane and frontend.alive(pane)
                if "type" not in frontend.CAPS:
                    raise WavedevError("type it in its terminal" if alive else "open it first")
                if not alive or not local.get("starting"):
                    text, name, data = compose(chat, cfg)
                    if not text.strip():
                        raise WavedevError("send requires non-empty text")
                    if not alive:
                        _resume(chat, cfg, record, text)
                        events._record(wave, name, chat.guide, cid, data | {"confirmed": False})
                        return cid
                    harness = load_adapter("harness", record["harness"], cfg, wave)
                    break
            if not _pause(deadline):
                raise WavedevError(f"chat {cid} has not started yet; retry once it is ready")
        confirmed = _live_delivery(wave, cid, frontend, local, record, harness, text)
        with store.lock(wave):
            events._record(wave, name, chat.guide, cid, data | {"confirmed": confirmed})
    return cid


def _send_findings(wave, target, rid, sections, by):
    def compose(chat, cfg):
        if not sections.get(chat.guide):
            raise WavedevError(f"no findings for {target} in {rid}")
        text = prompts.render(wave, "findings", cfg, {}, {
            "review": rid, "guide": chat.guide, "findings": sections[chat.guide],
        })
        return text, "findings.sent", {"review": rid, "by": by}

    return _send(wave, target, compose)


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
    changes = history.changes_since(wave, gid, since)
    missing = [change["id"] for change in changes if not (change["why"] or "").strip()]
    if missing:
        raise WavedevError(f"guide {gid} has changes without reasons: {', '.join(missing)}; "
                           'use wavedev why <ID> "<reason>" or record_change for pending edits')
    reasons = [f"{c['id']} ({c['kind']}, {c['by'].get('chat', 'user')}): {c['why']}" for c in changes]
    variables = dict(guide=gid, from_version=history.version(wave, gid, since), to_version=history.version(wave, gid, sha),
                     reasons="\n".join(reasons), diff=history.diff(wave, gid, since))
    return prompts.render(wave, "guide-update", cfg, {}, variables), sha


def _revision_received(path, request_id):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return False
    with os.fdopen(fd, "rb") as stream:
        return stat.S_ISREG(os.fstat(stream.fileno()).st_mode) and stream.read(len(request_id) + 1) == request_id.encode()


def _revise_plan(wave, target, text, by):
    cid = resolve_target(wave, target)
    with _delivery_lock(wave, cid):
        with store.lock(wave):
            chat, cfg, record = _current(wave, target, active=True)
            if chat.id != cid:
                raise WavedevError(f"chat for {target} changed; retry send")
            if (chat.phase != "plan" or chat.role != "plan" or record["status"] != "waiting"
                    or (record["question"] or {}).get("kind") != "plan"):
                raise WavedevError(f"chat {cid} has no pending plan to revise")
            harness = load_adapter("harness", record["harness"], cfg, wave)
            if "revise_plan" not in harness.CAPS:
                raise WavedevError(f"{record['harness']} does not support plan revision; answer in the worker's terminal")
            local = _local(wave, cid)
            launch, pane = local.get("launch"), local.get("handle")
            if not (launch and chat.session and pane and _frontend(wave, cfg, local).alive(pane)) or (
                local.get("starting") or local.get("respawn")
            ):
                raise WavedevError(f"chat {cid} has no live plan review; open it and wait for a plan")
            directory = store.wavedev_dir(wave) / "local/run" / cid
            request_id = uuid4().hex
            request = directory / "plan-revision.json"
            receipt = directory / f"plan-revision-{request_id}.receipt"
            wait = sum(_SUBMIT_WAITS)
            deadline = time.monotonic() + wait
            now = time.time()
            store.replace_file(request, json.dumps({
                "launch": launch, "session": chat.session, "request_id": request_id,
                "feedback": f"Plan revision feedback:\n\n{text}",
                "created_at_ms": int(now * 1000), "expires_at_ms": int((now + wait) * 1000),
            }).encode())
        try:
            while True:
                with store.lock(wave):
                    current, current_local = read(wave, cid), _local(wave, cid)
                    if (current_local.get("launch") != launch or current_local.get("handle") != pane
                            or current_local.get("respawn") or current["session"] != chat.session
                            or current["status"] == "exited" or current["role"] != "plan"):
                        raise WavedevError(f"chat {cid} changed during plan revision; inspect with wavedev question {cid}")
                    if _revision_received(receipt, request_id):
                        events._record(wave, "message.sent", chat.guide, cid,
                                       {"by": by, "confirmed": True, "revise_plan": True})
                        return cid
                if not _pause(deadline):
                    raise WavedevError(f"chat {cid} did not confirm plan revision; inspect with wavedev question {cid} "
                                       f"or wavedev reopen {cid} to load the updated extension")
        finally:
            request.unlink(missing_ok=True)
            receipt.unlink(missing_ok=True)


def send(wave, target, text: str | None, by: str | None, *, guide_update=False, revise_plan=False) -> str:
    if revise_plan:
        if guide_update or not text or not text.strip():
            raise WavedevError("plan revision requires non-empty text without a guide update")
        return _revise_plan(wave, target, text.strip(), by)
    if text is None and not guide_update:
        raise WavedevError("send requires text, guide_update=true, or both")

    def compose(chat, cfg):
        data = {"by": by}
        note = prompts.render(wave, "answer", cfg, {}, {"text": text}) if text and by == "planner" else text
        if guide_update:
            update, data["version"] = _guide_update(chat, cfg)
            return f"{update.rstrip()}\n\n{note}" if note else update, "guide_update.sent", data
        return note, "message.sent", data

    return _send(wave, target, compose)


def peek(wave, target, lines=40) -> str:
    chat, cfg, _ = _current(wave, target)
    local = _local(wave, chat.id)
    pane = local.get("handle")
    frontend = _frontend(wave, cfg, local)
    if not pane or not frontend.alive(pane):
        raise WavedevError(f"chat {chat.id} is closed")
    screen = frontend.capture(pane, lines)
    if not screen.strip():
        raise WavedevError(f"screen capture of chat {chat.id} is empty")
    return screen


def question(wave, target) -> dict:
    cid = resolve_target(wave, target)
    record = read(wave, cid)
    result = {"chat": cid, "status": record["status"]}
    if record["question"] is not None:
        return result | {"question": record["question"]}
    return result | {"screen": peek(wave, cid)}


def layout(wave: Path, mode: str, targets: list[str] | None) -> list[str]:
    if mode not in LAYOUTS:
        raise WavedevError(f"layout must be one of: {', '.join(LAYOUTS)}")
    cfg = guides.settings(wave, None)
    frontend = _frontend(wave, cfg)
    if "layout" not in frontend.CAPS:
        raise WavedevError(f"frontend {cfg['frontend']} does not support layout")
    with store.lock(wave):
        directory = store.wavedev_dir(wave)
        local = store.read_json(directory / "local/handles.json", {})
        if targets is None:
            priority = {"planner": 0, "manager": 1}
            ids = sorted((p.stem for p in (directory / "chats").glob("*.json")),
                         key=lambda cid: (priority.get(cid, 2), cid))
        else:
            ids = [resolve_target(wave, target) for target in targets]
        panes = {}
        for cid in ids:
            pane = local.get(cid, {}).get("handle")
            if pane and local[cid].get("frontend", cfg["frontend"]) == cfg["frontend"] and frontend.alive(pane):
                panes[cid] = pane
            elif targets is not None:
                raise WavedevError(f"no live frontend handle for {cid}")
        if not panes:
            raise WavedevError("no live chats to arrange")
        frontend.layout(mode, list(panes.values()))
        return list(panes)


def prune(wave, chat_ids: list[str] | None, by) -> list[str]:
    directory = store.wavedev_dir(wave)
    targets = chat_ids if chat_ids is not None else sorted(p.stem for p in (directory / "chats").glob("*.json"))
    closed = []
    for target in targets:
        with store.lock(wave):
            cid = resolve_target(wave, target)
            record = read(wave, cid)
            guide = _guide(wave, record["guide"])
            if chat_ids is None:
                if guide:
                    if guide.status != "active" or guides.load_state(wave, guide.id)["phase"] != "done":
                        continue
                elif record["role"] == "review":
                    review = store.read_json(directory / "reviews" / f"{cid}.json")
                    if review is None or review["status"] != "done":
                        continue
                else:
                    continue
            local = _local(wave, cid)
            pane = local.get("handle")
            if not pane:
                continue
            frontend = _frontend(wave, guides.settings(wave, guide), local)
            if not frontend.alive(pane):
                continue
            frontend.close(pane)
            events._record(wave, "chat.ended", record["guide"], cid, {"by": by})
            closed.append(cid)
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
            if harness != record["harness"]:
                events.local_error(wave, f"ignoring {harness}/{native} for {cid}: expected {record['harness']}")
                return
            launch = env.get("WAVEDEV_LAUNCH")
            if launch != _local(wave, cid).get("launch") or record["status"] == "exited" and native != "respawn":
                return
            if native == "respawn":
                _respawn_impl(wave, record, guides.settings(wave, _guide(wave, record["guide"])))
                return
            if native == "exit":
                translated = [{"name": "chat.ended", "data": {}}]
            else:
                chat, cfg, _ = _current(wave, cid)
                translated = load_adapter("harness", harness, cfg, wave).translate(native, payload, chat)
            for event in translated:
                entry = None
                if event["name"] == "plan.approved" and chat.phase == "plan":
                    entry, approval = events._approval(wave, chat.guide, cfg)
                    event["data"].update(approval)
                    impl_profile, impl_settings = config.resolve_role_chat(cfg, "impl")
                    respawn = (chat.cwd != git.workdir(wave, entry, cfg) or chat.profile != impl_profile
                               or record["model"] != impl_settings["model"]
                               or record["harness"] != impl_settings["harness"]
                               or bool(prompts.handoff_includes(wave, cfg, chat.settings, impl_settings)))
                    chat.phase = "impl"
                events._record(wave, event["name"], record["guide"], cid, event["data"], impl_entry=entry, hook=True)
                if respawn and entry:
                    events.set_handle(wave, cid, respawn=True)
        if respawn:
            subprocess.Popen(WAVEDEV_ARGV + ["hook", harness, "respawn"],
                             env=os.environ | {"WAVEDEV_WAVE": str(wave), "WAVEDEV_CHAT": cid,
                                               "WAVEDEV_LAUNCH": launch or ""},
                             start_new_session=True, stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception as exc:
        events.local_error(wave, f"{harness}/{native}: {exc}")
