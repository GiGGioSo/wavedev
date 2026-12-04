import argparse
import json
import os
import sys
from pathlib import Path

from .core import WavedevError, chats, config, git, mcp, store, tools, wave


def _plan(path, repo, profile, session):
    path = path.resolve()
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
        if wave.repo_git_dir(repo) is not None:
            wave.write_pointer(repo, path)
    return chats.start_chat(path, "planner")["id"]


def main(argv=None) -> int:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--wave", metavar="PATH", default=argparse.SUPPRESS)
    parser = argparse.ArgumentParser(prog="wavedev", parents=[common])
    commands = parser.add_subparsers(dest="command", required=True)

    def command(name, help):
        return commands.add_parser(name, parents=[common], help=help)

    command("status", "show wave and guide state").add_argument("--all", action="store_true")
    command("use", "set this repository's active wave").add_argument("wave_dir", type=Path)
    plan = command("plan", "start the wave's planner")
    plan.add_argument("wave_dir", type=Path)
    plan.add_argument("--repo", type=Path, default=Path.cwd())
    plan.add_argument("--profile")
    plan.add_argument("--session")
    command("manager", "start the wave's manager")
    command("start", "start worker chats").add_argument("guides", nargs="+")
    command("impl", "approve a guide's plan").add_argument("guide")
    send = command("send", "send a message to a chat")
    send.add_argument("target")
    send.add_argument("text", nargs="*", default=argparse.SUPPRESS)
    send.add_argument("--guide-update", action="store_true")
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
        elif args.command == "plan":
            print(_plan(args.wave_dir, args.repo, args.profile, args.session))
        else:
            params = vars(args)
            name = params.pop("command")
            path = wave.find_wave(cwd, params.pop("wave", None))
            if name == "mcp":
                mcp.serve(path, args.chat, sys.stdin, sys.stdout)
            elif name == "manager":
                print(chats.start_chat(path, name)["id"])
            elif name == "worktree":
                print(git.remove_worktree(path, args.id, args.delete_branch))
            else:
                if name in ("send", "why") and "text" in params:
                    params["text"] = " ".join(params["text"])
                if name == "prune" and not params["chats"]:
                    del params["chats"]
                print(tools.call(path, name, params, caller=None))
    except (WavedevError, OSError) as exc:
        print(f"wavedev: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
