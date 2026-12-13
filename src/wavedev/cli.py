import argparse
import json
import os
import shutil
import sys
from importlib.resources import as_file, files
from pathlib import Path

from .core import (
    WavedevError,
    chats,
    config,
    git,
    mcp,
    migrate,
    store,
    tools,
    triggers,
    wave,
)


def _prepare_wave(path, repo, profile=None, session=None):
    directory = store.wavedev_dir(path)
    settings = {k: v for k, v in (("profile", profile), ("session", session)) if v is not None}
    if (directory / "wave.json").exists():
        if settings:
            raise WavedevError("--profile and --session are only available for a new wave")
    else:
        repo = repo.resolve()
        if not repo.is_dir():
            raise WavedevError(f"not a directory: {repo}")
        path.mkdir(parents=True, exist_ok=True)
        if settings:
            config.resolve(path, flags=settings)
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


def _doctor(cwd, wave_arg):
    try:
        path = wave.find_wave(cwd, wave_arg)
    except WavedevError:
        if wave_arg:
            raise
        path = cwd  # Outside a wave, check the directory/user config layers.
    cfg = config.resolve(path)
    problems = [] if shutil.which("git") else ["git not found on PATH: install git"]
    if cfg["frontend"] != "none":
        adapter = chats.load_adapter("frontend", cfg["frontend"], cfg, path)
        if hasattr(adapter, "doctor"):
            problems.extend(adapter.doctor())
        elif not shutil.which(adapter.NAME):
            problems.append(f"frontend {adapter.NAME} not found on PATH: install it or set frontend = \"none\"")
    harnesses = set()
    for role, name in cfg["roles"].items():
        if name not in cfg["chats"]:
            problems.append(f"role {role} uses undefined chat {name!r}: add [chats.{name}]")
        else:
            harnesses.add(cfg["chats"][name]["harness"])
    for name in sorted(harnesses):
        adapter = chats.load_adapter("harness", name, cfg, path)
        if hasattr(adapter, "doctor"):
            problems.extend(adapter.doctor())
        elif not shutil.which(adapter.NAME):
            problems.append(f"harness {adapter.NAME} not found on PATH: install it or pick another harness")
    for problem in problems:
        print(f"FAIL {problem}")
    print(f"checked git, frontend {cfg['frontend']}, harnesses {', '.join(sorted(harnesses))}: "
          + (f"{len(problems)} problem(s)" if problems else "ok"))
    return 1 if problems else 0


def _skills(action: str, directory: Path | None) -> int:
    source_ref = files("wavedev") / "data" / "skills"
    if action == "path":
        print(source_ref)
        return 0
    if directory is not None:
        targets = [directory.expanduser().resolve()]
    else:
        home = Path.home()
        targets = [home / ".agents/skills"]
        for dot in (".claude", ".codex"):
            if (home / dot).is_dir():
                targets.append(home / dot / "skills")
    with as_file(source_ref) as source:
        skills = sorted(p for p in source.iterdir() if p.is_dir() and (p / "SKILL.md").is_file())
        for target in targets:
            target.mkdir(parents=True, exist_ok=True)
            for skill in skills:
                dest = target / skill.name
                if dest.is_symlink() or dest.is_file():
                    dest.unlink()
                elif dest.exists():
                    shutil.rmtree(dest)
                shutil.copytree(skill, dest)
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


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--wave", metavar="PATH", default=argparse.SUPPRESS)
    parser = argparse.ArgumentParser(prog="wavedev", parents=[common])
    commands = parser.add_subparsers(dest="command", required=True)

    def command(name, help):
        return commands.add_parser(name, parents=[common], help=help)

    command("status", "show wave and guide state").add_argument("--all", action="store_true")
    events = command("events", "read recent events")
    events.add_argument("--since", type=int, default=argparse.SUPPRESS)
    events.add_argument("--limit", type=int, default=argparse.SUPPRESS)
    command("use", "set this repository's active wave").add_argument("wave_dir", type=Path)
    plan = command("plan", "start the wave's planner")
    up = command("up", "adopt the current harness session as planner")
    for sub in (plan, up):
        sub.add_argument("wave_dir", type=Path)
        sub.add_argument("--repo", type=Path, default=Path.cwd())
        sub.add_argument("--session")
    up.add_argument("--harness")
    plan.add_argument("--profile")
    command("open", "run a chat in this terminal").add_argument("target")
    command("doctor", "check prerequisites for this wave's config")
    command("setup", "configure a harness for wavedev").add_argument("harness")
    skills = command("skills", "install or locate bundled onboarding and adapter skills").add_subparsers(dest="action", required=True)
    skills_install = skills.add_parser("install", parents=[common], help="install bundled skills for your agent harnesses")
    skills_install.add_argument("--dir", type=Path)
    skills.add_parser("path", parents=[common], help="print path to bundled skills directory")
    tool = command("tool", "list or call chat tools")
    tool.add_argument("name", nargs="?")
    mode = tool.add_mutually_exclusive_group(required=True)
    mode.add_argument("--list", action="store_true")
    mode.add_argument("--json", action="store_true")
    review = command("review", "review completed guides")
    review.add_argument("guides", nargs="+")
    review.add_argument("--route", choices=("none", "each"), default="none")
    command("findings", "submit the current review's findings from stdin")
    when = command("when", "register a one-shot trigger")
    when.add_argument("condition", nargs="+", metavar="GUIDE ... EVENT")
    when.add_argument("--sh", default=argparse.SUPPRESS)
    trigger_list = command("triggers", "list or approve triggers")
    approve = trigger_list.add_subparsers(dest="action").add_parser("approve", parents=[common])
    approve.add_argument("id", type=int)
    command("cancel_trigger", "cancel a trigger").add_argument("id", type=int)
    command("manager", "start the wave's manager")
    command("start", "start worker chats").add_argument("guides", nargs="+")
    command("impl", "approve a guide's plan").add_argument("guide")
    setting = command("set", "override a guide setting")
    setting.add_argument("guide")
    setting.add_argument("key")
    setting.add_argument("value")
    layout = command("layout", "arrange live chats")
    layout.add_argument("mode", choices=chats.LAYOUTS)
    layout.add_argument("chats", nargs="*")
    ask = command("ask", "ask a question in a read-only fork of a chat")
    ask.add_argument("target")
    ask.add_argument("question", nargs="+")
    send = command("send", "send a message to a chat")
    send.add_argument("--findings", metavar="REVIEW", default=argparse.SUPPRESS)
    send.add_argument("target")
    send.add_argument("text", nargs="*", default=argparse.SUPPRESS)
    send.add_argument("--guide-update", action="store_true")
    change = command("record_change", "record a guide or index change")
    change.add_argument("kind")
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
    command("prune", "close selected chats or idle and done workers").add_argument("chats", nargs="*")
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
    args = parser.parse_args(argv)
    cwd = Path.cwd()
    try:
        if args.command == "hook":
            try:
                chats.hook(args.harness, args.native, sys.stdin.read(), os.environ)
            except (OSError, ValueError):
                pass  # A broken stdin must not fail the harness.
        elif args.command == "use":
            wave.write_pointer(cwd, args.wave_dir)
            print(args.wave_dir.resolve())
        elif args.command == "tool":
            return _tool(args)
        elif args.command == "doctor":
            return _doctor(cwd, getattr(args, "wave", None))
        elif args.command == "setup":
            # Only trusted user adapters (~/.config/wavedev/adapters) and built-ins; never wave adapters_path.
            adapter = chats.load_adapter("harness", args.harness, {}, cwd)
            if not hasattr(adapter, "setup"):
                raise WavedevError(f"{args.harness} needs no setup")
            print(adapter.setup())
        elif args.command == "skills":
            return _skills(args.action, getattr(args, "dir", None))
        elif args.command in ("plan", "up"):
            path = args.wave_dir.resolve()
            if args.command == "up":
                session = chats.detect_session(path, config.resolve(path), args.harness, args.session, os.environ)
                _prepare_wave(path, args.repo)
                record = chats.adopt(path, session)
            else:
                _prepare_wave(path, args.repo, args.profile, args.session)
                record = chats.start_chat(path, "planner")
            repo = Path(record["cwd"])
            if wave.repo_git_dir(repo) is not None:
                wave.write_pointer(repo, path)
            print("wavedev open planner" if args.command == "up" else chats.launch_hint(path, "planner"), flush=True)
            if args.command == "plan" and config.resolve(path)["frontend"] == "none":
                _open(path, "planner")
        else:
            params = vars(args)
            name = params.pop("command")
            path = wave.find_wave(cwd, params.pop("wave", None))
            if name == "mcp":
                mcp.serve(path, args.chat, sys.stdin, sys.stdout)
            elif name == "manager":
                print(chats.launch_hint(path, chats.start_chat(path, name)["id"]))
            elif name == "open":
                _open(path, args.target)
            elif name == "worktree":
                print(git.remove_worktree(path, args.id, args.delete_branch))
            elif name == "migrate":
                print(f"migrated {migrate.migrate(path)} state files to schema {migrate.CURRENT}")
            elif name == "triggers" and params.pop("action") == "approve":
                print(json.dumps(triggers.approve(path, args.id)))
            elif name == "findings":
                print(tools.call(path, name, {"text": sys.stdin.read()}, os.environ.get("WAVEDEV_CHAT")))
            else:
                caller = None
                if name in ("send", "why") and "text" in params:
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
                    params["guides"], params["event"] = condition[:-1], condition[-1]
                if name in ("ask", "when", "set", "record_change"):
                    caller = os.environ.get("WAVEDEV_CHAT") or None
                print(tools.call(path, name, params, caller=caller))
    except (WavedevError, OSError, ValueError) as exc:
        print(f"wavedev: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
