import argparse
import json
import os
import shutil
import sys
from functools import cache
from importlib.resources import as_file, files
from itertools import takewhile
from pathlib import Path
from tempfile import TemporaryDirectory

from .core import (
    WavedevError,
    chats,
    config,
    docs,
    git,
    guides,
    history,
    mcp,
    migrate,
    reviews,
    store,
    tools,
    triggers,
    wave,
)


def _resolve_wave_dir(raw: str, cwd: Path, *, prefer_local: bool = False) -> Path:
    if raw in ("", ".", "..") or raw.startswith("~") or os.path.isabs(raw) or "/" in raw or "\\" in raw:
        return (cwd / Path(raw).expanduser()).resolve()
    if prefer_local:
        local = (cwd / raw).resolve()
        if (store.wavedev_dir(local) / "wave.json").is_file():
            return local
    waves_dir = config.resolve(cwd).get("waves_dir", "")
    if not isinstance(waves_dir, str):
        raise WavedevError(f"waves_dir must be a string, got {waves_dir!r}")
    if waves_dir:
        return (cwd / Path(waves_dir).expanduser() / raw).resolve()
    return (cwd / raw).resolve()


def _prepare_wave(path, repo, profile=None, session=None):
    directory = store.wavedev_dir(path)
    settings = {k: v for k, v in (("profile", profile), ("session", session)) if v is not None}
    if (directory / "wave.json").exists():
        if settings:
            raise WavedevError("--profile and --session are only available for a new wave")
    else:
        cfg = config.resolve(path, flags=settings)
        if cfg["session"] == "current" and not (directory / "config.toml").exists():
            settings["session"] = chats.resolve_session_name(path, cfg, os.environ)
        configured = git.configured_repo(path, cfg)
        repo = (repo or configured or Path.cwd()).expanduser().resolve()
        if configured and configured != repo:
            settings["repo"] = str(repo)
        if not repo.is_dir():
            raise WavedevError(f"not a directory: {repo}")
        path.mkdir(parents=True, exist_ok=True)
        if settings:
            directory.mkdir(exist_ok=True)
            # Never truncate a hand-written wave config, even before wave creation.
            with (directory / "config.toml").open("x", encoding="utf-8") as stream:
                for key, value in settings.items():
                    quoted = json.dumps(value, ensure_ascii=False).replace("\x7f", "\\u007f")
                    stream.write(f"{key} = {quoted}\n")
        wave.create(path, repo)


def _open(path, cid):
    argv = chats.open_argv(path, cid)
    os.execv(argv[0], argv)


def _locate(cwd, wave_arg):
    """Return the directory whose config applies and whether any user/wave config exists yet."""
    try:
        path = wave.find_wave(cwd, wave_arg)
    except WavedevError:
        if wave_arg:
            raise
        path = cwd.resolve()  # Outside a wave, check the directory/user config layers.
    else:
        return path, True
    home = Path.home().resolve()
    directories = takewhile(lambda directory: directory != home, (path, *path.parents))  # Same walk as config.resolve.
    layers = [home / ".config/wavedev/config.toml", store.wavedev_dir(path) / "config.toml",
              *(directory / "wavedev.toml" for directory in directories)]
    return path, any(layer.is_file() for layer in layers)


def _harnesses(cfg):
    return {cfg["chats"][name]["harness"] for name in cfg["roles"].values() if name in cfg["chats"]}


def _doctor(cwd, wave_arg):
    path, configured = _locate(cwd, wave_arg)
    problems = [] if shutil.which("git") else ["git not found on PATH: install git"]
    problems += [f"stale wavedev skills in {target}: run wavedev init" for target in _stale_skills()]
    if not configured:
        found = [name for name in ("git", "tmux", "tern", "claude", "codex", "omp") if shutil.which(name)]
        agents = [name for name in ("claude", "codex", "omp") if name in found]
        if not agents:
            problems.append("no agent harness on PATH: install claude, codex, or omp")
        print(f"first run: no wavedev config yet; found on PATH: {', '.join(found) or 'nothing'}")
        summary = "checked git, skills, agent harnesses"
        agent = "/".join(agents) or "claude, codex, or omp"
        next_step = f"ask your agent ({agent}) to run the wavedev-onboarding skill to create your config"
        if not any((target / "wavedev-onboarding/SKILL.md").is_file() for target in _skill_targets()):
            next_step = "run wavedev init to install the wavedev-onboarding skill"
    else:
        cfg = config.resolve(path)

        def check(kind, name, remedy):
            try:
                adapter = chats.load_adapter(kind, name, {}, path)
            except WavedevError as exc:
                if any((path / root / kind / f"{name}.py").is_file() for root in cfg.get("adapters_path", [])):
                    print(f"SKIP {kind} {name}: doctor does not execute project adapters")
                else:
                    problems.append(str(exc))
                return
            if hasattr(adapter, "doctor"):
                problems.extend(adapter.doctor())
            elif not shutil.which(adapter.NAME):
                problems.append(f"{kind} {adapter.NAME} not found on PATH: {remedy}")

        if cfg["frontend"] != "none":
            check("frontend", cfg["frontend"], 'install it or set frontend = "none"')
        for role, name in cfg["roles"].items():
            if name not in cfg["chats"]:
                problems.append(f"role {role} uses undefined chat {name!r}: add [chats.{name}]")
        harnesses = sorted(_harnesses(cfg))
        for name in harnesses:
            check("harness", name, "install it or pick another harness")
        summary = f"checked git, skills, frontend {cfg['frontend']}, harnesses {', '.join(harnesses)}"
        next_step = "fix the FAIL lines above, then run wavedev doctor" if problems else \
            "cd <repo> && wavedev plan <wave_dir>"
    for problem in problems:
        print(f"FAIL {problem}")
    print(f"{summary}: " + (f"{len(problems)} problem(s)" if problems else "ok"))
    print(f"next: {next_step}")
    return 1 if problems else 0


def _init(cwd, wave_arg):
    path, configured = _locate(cwd, wave_arg)
    for name in sorted(_harnesses(config.resolve(path))) if configured else ():
        try:
            # Only trusted user adapters (~/.config/wavedev/adapters) and built-ins; never wave adapters_path.
            adapter = chats.load_adapter("harness", name, {}, path)
        except WavedevError:
            continue  # Project adapters are never executed here; doctor reports them.
        if hasattr(adapter, "setup"):
            print(adapter.setup())
    _skills("install", None)  # After setup, which may create ~/.codex and so add a skills target.
    return _doctor(cwd, wave_arg)


def _skill_targets(directory: Path | None = None) -> list[Path]:
    if directory is not None:
        return [directory.expanduser()]
    home = Path.home()
    return [home / ".agents/skills", *(home / dot / "skills" for dot in (".claude", ".codex") if (home / dot).is_dir())]


def _tree(root: Path) -> dict:
    return {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def _stale_skills() -> list[Path]:
    """Default targets holding any wavedev skill whose copy differs from the bundled one."""
    with as_file(files("wavedev") / "data" / "skills") as source:
        bundled = {p.name: _tree(p) for p in source.iterdir() if (p / "SKILL.md").is_file()}
    return [target for target in _skill_targets()
            if any((target / name).is_dir() for name in bundled)
            and any(not (target / name).is_dir() or _tree(target / name) != tree for name, tree in bundled.items())]


def _skills(action: str, directory: Path | None) -> int:
    source_ref = files("wavedev") / "data" / "skills"
    if action == "path":
        print(source_ref)
        return 0
    targets = _skill_targets(directory)
    with as_file(source_ref) as source:
        source = source.resolve()
        targets = [target.resolve() for target in targets]
        if any(target.is_relative_to(source) or source.is_relative_to(target) for target in targets):
            raise WavedevError("skills installation directory overlaps bundled skills")
        skills = sorted(p for p in source.iterdir() if p.is_dir() and (p / "SKILL.md").is_file())
        for target in targets:
            target.mkdir(parents=True, exist_ok=True)
            for skill in skills:
                dest = target / skill.name
                with TemporaryDirectory(dir=target) as tmp:
                    staged = Path(tmp) / "new"
                    previous = Path(tmp) / "old"
                    shutil.copytree(skill, staged)
                    if dest.is_symlink() or dest.exists():
                        dest.replace(previous)
                    try:
                        staged.replace(dest)
                    except OSError:
                        if previous.is_symlink() or previous.exists():
                            previous.replace(dest)
                        raise
                print(dest)
    return 0


def _prompts(args) -> int:
    source_ref = files("wavedev") / "data" / "prompts"
    if args.action == "path":
        print(source_ref)
        return 0
    with as_file(source_ref) as source:
        source = source.resolve()
        available = {p.stem: p for p in sorted(source.glob("*.md")) if p.is_file()}
        names = dict.fromkeys(name.removesuffix(".md") for name in args.names) or available
        for name in names:
            if name not in available:
                raise WavedevError(f"unknown prompt template: {name} (available: {', '.join(sorted(available))})")
        target = (args.dir.expanduser() if args.dir is not None else Path.home() / ".config/wavedev/prompts").resolve()
        if target.is_relative_to(source) or source.is_relative_to(target):
            raise WavedevError("prompts destination overlaps bundled prompts")
        destinations = {target / f"{name}.md": available[name] for name in names}
        if symlinks := [str(dest) for dest in destinations if dest.is_symlink()]:
            raise WavedevError(f"refusing to overwrite symlinked prompt files: {', '.join(symlinks)}")
        if not args.force:
            existing = [str(dest) for dest in destinations if dest.exists()]
            if existing:
                raise WavedevError(f"prompt files already exist: {', '.join(existing)} (use --force to overwrite)")
        target.mkdir(parents=True, exist_ok=True)
        for dest, template in destinations.items():
            store.replace_file(dest, template.read_bytes())
            print(dest)
    return 0


def _tool(args):
    try:
        if not (caller := os.environ.get("WAVEDEV_CHAT")) or not os.environ.get("WAVEDEV_WAVE"):
            raise WavedevError("WAVEDEV_CHAT and WAVEDEV_WAVE are required")
        path = wave.find_wave(Path.cwd(), os.environ["WAVEDEV_WAVE"])
        if args.list and not args.name:
            with store.lock(path):
                result = tools.schemas(tools.for_role(chats.read(path, caller)["role"]))
        elif args.json and args.name:
            result = {"ok": True, "text": tools.call(path, args.name, json.load(sys.stdin), caller)}
        else:
            raise WavedevError("use tool --list or tool <name> --json")
    except Exception as exc:  # Every tool failure uses the same machine-readable envelope.
        print(json.dumps({"ok": False, "error": str(exc)}))
        return 1
    print(json.dumps(result))
    return 0


def _start_args(args):
    params = {"guides": args.guides}
    for key in ("profile", "plan", "isolation"):
        if (value := getattr(args, key)) is not None:
            params[key] = value
    overrides = {}
    for field in ("model", "harness"):
        for role in ("plan", "impl"):
            value = getattr(args, f"{role}_{field}")
            if value is None:
                value = getattr(args, field)
            if value is not None:
                overrides[f"roles.{role}.{field}"] = value
    for item in args.set or ():
        key, sep, value = item.partition("=")
        if not sep:
            raise WavedevError(f"invalid --set {item!r}: expected KEY=VALUE")
        overrides[key] = value
    if overrides:
        params["overrides"] = overrides
    return params


def _docs(args):
    if not args.args:
        pages = docs.list_pages()
        return json.dumps(pages) if args.json else docs.format_index(pages)
    if args.args[0] == "search":
        results = docs.search(args.args[1:], limit=args.limit)
        return json.dumps(results) if args.json else docs.format_search(results)
    if len(args.args) == 1:
        page = docs.read_page(args.args[0])
        return json.dumps(page) if args.json else page["content"]
    raise WavedevError("usage: wavedev docs [PAGE | search WORD...]")


class _VersionAction(argparse.Action):
    def __init__(self, option_strings, dest=argparse.SUPPRESS, default=argparse.SUPPRESS, help="show program's version number and exit"):
        super().__init__(option_strings=option_strings, dest=dest, default=default, nargs=0, help=help)

    def __call__(self, parser, namespace, values, option_string=None):
        from importlib.metadata import version

        print(f"{parser.prog} {version('wavedev')}")
        parser.exit()


def _build_parser() -> tuple[argparse.ArgumentParser, frozenset[str]]:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--wave", metavar="PATH", default=argparse.SUPPRESS)
    parser = argparse.ArgumentParser(prog="wavedev", parents=[common])
    parser.add_argument("-V", "--version", action=_VersionAction)
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")
    public = set()

    def command(name, help, **kwargs):
        public.add(name)
        public.update(kwargs.get("aliases", ()))
        return commands.add_parser(name, parents=[common], help=help, **kwargs)

    command("status", "show wave and guide state").add_argument("--all", action="store_true")
    summary = command("config", "show resolved config, profiles, and effective roles")
    summary.add_argument("guide", nargs="?")
    summary.add_argument("--json", action="store_true")
    reference = command("docs", "read bundled wavedev reference documentation")
    reference.add_argument("args", nargs="*")
    reference.add_argument("--limit", type=int, default=20)
    reference.add_argument("--json", action="store_true")
    events = command("events", "read recent events")
    events.add_argument("--since", type=int, default=argparse.SUPPRESS)
    events.add_argument("--limit", type=int, default=argparse.SUPPRESS)
    command("use", "set this repository's active wave").add_argument("wave_dir")
    plan = command("plan", "start the wave's planner")
    up = command("up", "adopt the current harness session as planner")
    for sub in (plan, up):
        sub.add_argument("wave_dir")
        sub.add_argument("--profile")
        sub.add_argument("--repo", type=Path)
        sub.add_argument("--session")
    up.add_argument("--harness")
    up.add_argument("--no-handoff", action="store_true")
    enter = command("enter", "open or focus the wave session (planner + auto-manager)")
    handoff = commands.add_parser("_handoff", parents=[common])
    handoff.add_argument("--pid", type=int, required=True)
    handoff.add_argument("--start")
    handoff.add_argument("--timeout", type=float, default=300.0)
    for sub in (plan, up, enter, handoff):
        sub.add_argument("--no-manager", action="store_true")
    command("open", "run a chat in this terminal").add_argument("target")
    command("init", "install/refresh skills, set up configured harnesses, and run doctor (safe to re-run)")
    command("doctor", "check prerequisites for this wave's config")
    command("setup", "configure a harness for wavedev").add_argument("harness")
    skills = command("skills", "install or locate bundled wavedev skills").add_subparsers(dest="action", required=True)
    skills_install = skills.add_parser("install", parents=[common], help="install bundled skills for your agent harnesses")
    skills_install.add_argument("--dir", type=Path)
    skills.add_parser("path", parents=[common], help="print path to bundled skills directory")
    prompts = command("prompts", "inspect or copy bundled prompt templates").add_subparsers(dest="action", required=True)
    prompts.add_parser("path", parents=[common], help="print path to bundled prompts directory")
    copy = prompts.add_parser("copy", parents=[common], help="copy selected templates or all if none are named")
    copy.add_argument("names", nargs="*")
    copy.add_argument("--dir", type=Path)
    copy.add_argument("--force", action="store_true")
    tool = command("tool", "list or call chat tools")
    tool.add_argument("name", nargs="?")
    mode = tool.add_mutually_exclusive_group(required=True)
    mode.add_argument("--list", action="store_true")
    mode.add_argument("--json", action="store_true")
    review = command("review", "review completed guides")
    review.add_argument("guides", nargs="+")
    review.add_argument("--route", choices=reviews.ROUTES, default="none")
    command("findings", "submit the current review's findings from stdin")
    when = command("when", "register a one-shot trigger",
                   epilog="Pass an argv after --, one argument per token: -- review 04 05")
    when.add_argument("condition", nargs="+", metavar="GUIDE ... EVENT")
    when.add_argument("--sh", default=argparse.SUPPRESS)
    command("triggers", "list triggers")
    command("cancel_trigger", "cancel a trigger").add_argument("id", type=int)
    command("manager", "start the wave's manager")
    start = command("start", "start worker chats")
    start.add_argument("guides", nargs="+")
    start.add_argument("--profile")
    planning = start.add_mutually_exclusive_group()
    planning.add_argument("--plan", action="store_true", default=None)
    planning.add_argument("--no-plan", dest="plan", action="store_false")
    start.add_argument("--isolation")
    for field in ("model", "harness"):
        for prefix in ("", "plan-", "impl-"):
            start.add_argument(f"--{prefix}{field}")
    start.add_argument("--set", action="append", metavar="KEY=VALUE")
    command("impl", "accept a guide's plan and start implementation").add_argument("guide")
    setting = command("set", "override a guide setting", epilog=f"allowed keys: {guides.ALLOWED_SETTINGS_TEXT}")
    setting.add_argument("guide")
    setting.add_argument("key")
    setting.add_argument("value")
    layout = command("layout", "arrange live chats")
    layout.add_argument("mode", choices=chats.LAYOUTS)
    layout.add_argument("chats", nargs="*")
    ask = command("ask", "ask a question in a read-only fork of a chat")
    ask.add_argument("target")
    ask.add_argument("question", nargs="+")
    send = command("send", "send text, review findings, a guide update, or plan revision feedback")
    mode = send.add_mutually_exclusive_group()
    mode.add_argument("--findings", metavar="REVIEW", default=argparse.SUPPRESS)
    mode.add_argument("--guide-update", action="store_true")
    mode.add_argument("--revise-plan", dest="revision_feedback", metavar="TEXT", default=argparse.SUPPRESS,
                      help="send feedback on a pending plan without approving it")
    send.add_argument("target")
    send.add_argument("text", nargs="*", default=argparse.SUPPRESS)
    change = command("record_change", "record a guide or index change")
    change.add_argument("kind", choices=history.KINDS)
    change.add_argument("guides", nargs="+")
    change.add_argument("--why", required=True)
    change.add_argument("--question", default=argparse.SUPPRESS)
    change.add_argument("--split-from", default=argparse.SUPPRESS)
    change.add_argument("--merged-into", default=argparse.SUPPRESS)
    why = command("why", "set the reason for a recorded change")
    why.add_argument("change")
    why.add_argument("text", nargs="+")
    command("changes", "list recorded changes").add_argument("guide", nargs="?", default=argparse.SUPPRESS)
    commits = command("commits", "list or adjust a guide's claimed commits")
    commits.add_argument("guide")
    commits.add_argument("--add", nargs="+", default=argparse.SUPPRESS)
    commits.add_argument("--remove", nargs="+", default=argparse.SUPPRESS)
    command("question", "show a chat's current question").add_argument("target")
    peek = command("peek", "show a chat's screen")
    peek.add_argument("target")
    peek.add_argument("--lines", type=int, default=40)
    command("prune", "close selected chats or only finished workers and reviewers").add_argument("chats", nargs="*")
    command("reopen", "resume a closed chat").add_argument("target")
    worktree = command("worktree", "manage wave worktrees").add_subparsers(required=True)
    remove = worktree.add_parser("remove", parents=[common])
    remove.add_argument("id", nargs="?")
    remove.add_argument("--delete-branch", action="store_true")
    hook = command("hook", "handle a native harness hook")
    hook.add_argument("harness")
    hook.add_argument("native")
    command("mcp", "serve chat tools over stdio").add_argument("--chat", required=True)
    command("migrate", "upgrade this wave's state files to the current schema")
    return parser, frozenset(public)


@cache
def public_commands() -> frozenset[str]:
    return _build_parser()[1]


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    parser, _ = _build_parser()
    args, extra = parser.parse_known_args(argv)
    if extra:
        # argparse stops a '*' positional at an option (send NN --guide-update NOTE).
        if args.command != "send" or any(word.startswith("-") for word in extra):
            parser.error(f"unrecognized arguments: {' '.join(extra)}")
        args.text = getattr(args, "text", []) + extra
    cwd = Path.cwd()
    try:
        if args.command == "hook":
            try:
                chats.hook(args.harness, args.native, sys.stdin.read(), os.environ)
            except (OSError, ValueError):
                pass  # A broken stdin must not fail the harness.
        elif args.command == "use":
            path = _resolve_wave_dir(args.wave_dir, cwd, prefer_local=True)
            wave.write_pointer(cwd, path)
            print(path)
        elif args.command == "tool":
            return _tool(args)
        elif args.command == "doctor":
            return _doctor(cwd, getattr(args, "wave", None))
        elif args.command == "init":
            return _init(cwd, getattr(args, "wave", None))
        elif args.command == "setup":
            # Only trusted user adapters (~/.config/wavedev/adapters) and built-ins; never wave adapters_path.
            adapter = chats.load_adapter("harness", args.harness, {}, cwd)
            if not hasattr(adapter, "setup"):
                raise WavedevError(f"{args.harness} needs no setup")
            print(adapter.setup())
        elif args.command == "skills":
            return _skills(args.action, getattr(args, "dir", None))
        elif args.command == "prompts":
            return _prompts(args)
        elif args.command == "docs":
            print(_docs(args))
        elif args.command in ("plan", "up"):
            if "WAVEDEV_CHAT" in os.environ:
                raise WavedevError(f"{args.command} cannot run from a managed chat")
            path = _resolve_wave_dir(args.wave_dir, cwd)
            if args.command == "up":
                cfg = config.resolve(path, flags={"profile": args.profile} if args.profile is not None else None)
                session = chats.detect_session(path, cfg, args.harness, args.session, os.environ)
                _prepare_wave(path, args.repo, args.profile)
                record = chats.adopt(path, session)
            else:
                _prepare_wave(path, args.repo, args.profile, args.session)
                record = chats.start_chat(path, "planner")
            repo = Path(record["cwd"])
            if wave.repo_git_dir(repo) is not None:
                wave.write_pointer(repo, path)
            cfg = config.resolve(path)
            if args.command == "up":
                if cfg["frontend"] == "none":
                    print("wavedev open planner")
                else:
                    harness_pid = None if args.no_handoff else chats.find_harness_pid(session[0])
                    enter_hint = "wavedev enter --no-manager" if args.no_manager else "wavedev enter"
                    if harness_pid is not None:
                        chats.arm_handoff(path, harness_pid, auto_manager=False if args.no_manager else None)
                        print(f"handoff armed (pid {harness_pid}, 5m window): exit this chat to enter the wave, "
                              f"or run: {enter_hint}")
                    elif cfg["frontend"] == "tmux" and not os.environ.get("TMUX"):
                        session_name = chats.resolve_session_name(path, cfg).replace("{wave}", path.name)
                        print(f"{enter_hint}  (then: tmux attach -t {session_name})")
                    else:
                        print(enter_hint)
            elif cfg["frontend"] == "none":
                print(chats.launch_hint(path, "planner"), flush=True)
                _open(path, "planner")
            else:
                if cfg["auto_manager"] and not args.no_manager:
                    chats.ensure_manager(path)
                try:
                    chats.focus(path, "planner")
                except WavedevError:
                    pass
                print(chats.launch_hint(path, "planner"))
        else:
            params = vars(args)
            name = params.pop("command")
            if name == "_handoff" and "WAVEDEV_CHAT" in os.environ:
                raise WavedevError("handoff cannot run from a managed chat")
            path = wave.find_wave(cwd, params.pop("wave", None))
            if name in ("enter", "worktree", "migrate") and (cid := os.environ.get("WAVEDEV_CHAT")):
                if (role := chats.read(path, cid)["role"]) not in ("planner", "manager"):
                    raise WavedevError(f"{role} cannot call {name}")
            if name == "mcp":
                if env_chat := os.environ.get("WAVEDEV_CHAT"):
                    env_wave = os.environ.get("WAVEDEV_WAVE")
                    if args.chat != env_chat or (env_wave and path.resolve() != Path(env_wave).resolve()):
                        raise WavedevError("mcp caller identity mismatch")
                mcp.serve(path, args.chat, sys.stdin, sys.stdout)
            elif name == "config":
                info = config.describe(path, args.guide)
                print(json.dumps(info) if args.json else config.format_summary(info))
            elif name == "enter":
                result = chats.enter(path, auto_manager=False if args.no_manager else None)
                if result["manual"]:
                    _open(path, "planner")
                else:
                    print(result["planner"])
                    if result["manager"]:
                        print(result["manager"])
            elif name == "_handoff":
                chats.run_handoff(path, args.pid, auto_manager=False if args.no_manager else None,
                                  timeout=args.timeout, start=args.start)
            elif name == "open":
                _open(path, args.target)
            elif name == "worktree":
                print(git.remove_worktree(path, args.id, args.delete_branch))
            elif name == "migrate":
                print(f"migrated {migrate.migrate(path)} state files to schema {migrate.CURRENT}")
            else:
                caller = None
                if name not in ("status", "events", "question", "peek", "changes", "triggers"):
                    caller = os.environ.get("WAVEDEV_CHAT") or None
                if name == "start":
                    params = _start_args(args)
                if name == "findings":
                    params["text"] = sys.stdin.read()
                if name == "send" and "revision_feedback" in params:
                    if "text" in params:
                        raise WavedevError("--revise-plan takes its own feedback; do not include a positional note")
                    params["text"] = params.pop("revision_feedback")
                    params["revise_plan"] = True
                elif name in ("send", "why") and "text" in params:
                    params["text"] = " ".join(params["text"])
                if name == "ask":
                    params["question"] = " ".join(params["question"])
                if name in ("prune", "layout") and not params["chats"]:
                    del params["chats"]
                if name == "when":
                    condition = params.pop("condition")
                    if "--" in argv:
                        run = argv[argv.index("--") + 1:]
                        if not run:
                            raise WavedevError("expected a wavedev command after --")
                        del condition[-len(run):]
                        params["run"] = run
                    if len(condition) < 2:
                        raise WavedevError("when requires at least one guide and an event")
                    if "sh" in params:
                        print(json.dumps(triggers.add(path, condition[:-1], condition[-1], caller=caller, **params)))
                        return 0
                    params["guides"], params["event"] = condition[:-1], condition[-1]
                print(tools.call(path, name, params, caller=caller))
    except (WavedevError, OSError, ValueError) as exc:
        print(f"wavedev: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
