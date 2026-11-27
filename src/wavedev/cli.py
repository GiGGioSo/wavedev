import argparse
import sys
from pathlib import Path

from .core import WavedevError, guides, store
from .core.wave import find_wave, load_guides, write_pointer


def _status(wave: Path, show_all: bool) -> None:
    directory = store.wavedev_dir(wave)
    record = store.read_json(directory / "wave.json")
    print(f"Wave {record['id']}  {wave}")
    for role in ("planner", "manager"):
        if record.get(role):
            print(f"{role}: {record[role]}")
    for guide in load_guides(wave):
        if guide.status == "dropped" and not show_all:
            continue
        state = guides.load_state(wave, guide.id)
        phase = state["phase"] if guide.status == "active" else "dropped"
        parts = [f"{guide.id}  {phase:<7}  {guide.title}"]
        if phase == "dropped":
            if guide.merged_into:
                parts.append(f"merged into {guide.merged_into}")
            if guide.dropped_reason:
                parts.append(guide.dropped_reason)
        if guide.depends_on:
            parts.append("deps: " + ",".join(guide.depends_on))
        if state["chats"]:
            chat_id = state["chats"][-1]
            chat = store.read_json(directory / "chats" / f"{chat_id}.json")
            if chat is None:
                raise WavedevError(f"missing chat record: {chat_id}")
            parts.append(f"{chat_id} {chat['status']}")
        print("  ".join(parts))


def main(argv=None) -> int:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--wave", metavar="PATH", default=argparse.SUPPRESS)
    parser = argparse.ArgumentParser(prog="wavedev", parents=[common])
    commands = parser.add_subparsers(dest="command", required=True)
    status = commands.add_parser("status", parents=[common], help="show wave and guide state")
    status.add_argument("--all", action="store_true", help="include dropped guides")
    use = commands.add_parser("use", parents=[common], help="set this repository's active wave")
    use.add_argument("wave_dir", type=Path)
    args = parser.parse_args(argv)
    cwd = Path.cwd()
    try:
        if args.command == "use":
            write_pointer(cwd, args.wave_dir)
            print(args.wave_dir.resolve())
        else:
            _status(find_wave(cwd, getattr(args, "wave", None)), args.all)
    except (WavedevError, OSError) as exc:
        print(f"wavedev: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
