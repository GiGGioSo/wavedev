import json
import os
import re
import subprocess
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import yaml

from . import WavedevError, config, events, store

GUIDE_RE = re.compile(r"^(?!00)(\d{2})_.*\.md$")
_DELIMITER = re.compile(r"^---[ \t]*(?:\r?\n|\Z)", re.MULTILINE)


@dataclass
class Guide:
    id: str
    path: Path
    title: str
    meta: dict
    status: str
    dropped_reason: str
    merged_into: str
    split_from: str
    depends_on: list[str]


def parse_front_matter(text: str) -> tuple[dict, str]:
    start = _DELIMITER.match(text)
    if not start:
        return {}, text
    end = _DELIMITER.search(text, start.end())
    if not end:
        raise WavedevError("unterminated front matter")
    try:
        meta = yaml.safe_load(text[start.end():end.start()])
    except yaml.YAMLError as exc:
        raise WavedevError(f"invalid front matter: {exc}") from exc
    if meta is None:
        meta = {}
    if not isinstance(meta, dict):
        raise WavedevError("front matter must be a mapping")
    return meta, text[end.end():]


def set_front_matter(path: Path, updates: dict) -> None:
    if updates.keys() - {"status", "dropped_reason", "merged_into", "split_from"}:
        raise WavedevError("unsupported guide front matter update")
    text = path.read_bytes().decode("utf-8")
    parse_front_matter(text)
    newline = "\r\n" if "\r\n" in text else "\n"
    start = _DELIMITER.match(text)
    if not start:
        text = "---" + newline + "---" + newline + text
        start = _DELIMITER.match(text)
    end = _DELIMITER.search(text, start.end())
    block = text[start.end():end.start()]
    values = {key: json.dumps(value, ensure_ascii=False) for key, value in updates.items()}
    # YAML offsets locate only the scalar, leaving quoting, nested keys and comments elsewhere intact.
    node = yaml.compose(block)
    for key, value in reversed(node.value if node else []):
        if key.value not in values:
            continue
        begin, finish = value.start_mark.index, value.end_mark.index
        replacement = values.pop(key.value)
        if begin and block[begin - 1] == ":":
            replacement = " " + replacement
        if block[begin:finish].endswith("\n"):
            replacement += newline
        block = block[:begin] + replacement + block[finish:]
    block += "".join(f"{key}: {value}{newline}" for key, value in values.items())
    text = text[:start.end()] + block + text[end.start():]
    meta, _ = parse_front_matter(text)
    if any(meta.get(key) != value for key, value in updates.items()):
        raise WavedevError(f"{path}: cannot update front matter {sorted(updates)}")
    store.replace_file(path, text.encode("utf-8"))


def _guide_id(value) -> str:
    text = str(value)
    if not re.fullmatch(r"[0-9]{1,2}", text) or int(text) == 0:
        raise WavedevError(f"invalid guide ID: {value!r}")
    return text.zfill(2)


def load_guides(wave: Path) -> list[Guide]:
    guides = []
    paths = {}
    for path in sorted(wave.glob("*.md")):
        if not path.is_file():
            continue
        match = GUIDE_RE.fullmatch(path.name)
        if not match and not path.name.startswith("00_"):
            continue
        gid = match[1] if match else "00"
        if gid in paths:
            raise WavedevError(f"duplicate {gid}: {paths[gid]} and {path}")
        paths[gid] = path
        if gid == "00":
            continue
        try:
            meta, _ = parse_front_matter(path.read_text(encoding="utf-8"))
            fields = {k: v for k, v in meta.items() if v is not None}
            status = fields.get("status", "active")
            if status not in ("active", "dropped"):
                raise WavedevError(f"invalid status: {status!r}")
            deps = fields.get("depends_on", [])
            if not isinstance(deps, list):
                raise WavedevError("depends_on must be a list")
            reason = fields.get("dropped_reason", "")
            if not isinstance(reason, str):
                raise WavedevError("dropped_reason must be text")
            links = [fields.get(key, "") for key in ("merged_into", "split_from")]
            merged, split = (_guide_id(value) if value != "" else "" for value in links)
            guides.append(Guide(gid, path, path.stem[3:], meta, status, reason,
                                merged, split, [_guide_id(value) for value in deps]))
        except (WavedevError, UnicodeError) as exc:
            raise WavedevError(f"{path}: {exc}") from exc
    return guides


def create(wave: Path, repo: Path) -> dict:
    from . import history

    wave = wave.resolve()
    directory = store.wavedev_dir(wave)
    with store.lock(wave):
        if (directory / "wave.json").exists():
            raise WavedevError(f"wave already exists: {wave}")
        ignored = "history.git/\nlocal/\n"
        if not config.resolve(wave)["share_transcripts"]:
            ignored += "transcripts/\n"
        (directory / ".gitignore").write_text(ignored, encoding="utf-8")
        record = {"id": wave.name, "created": datetime.now(UTC).isoformat(),
                  "repo": str(repo), "planner": None, "manager": None}
        store.write_json(directory / "wave.json", record)
        history.ensure(wave)
    events.emit(wave, "wave.created")
    return record


def repo_git_dir(cwd: Path) -> Path | None:
    if not os.environ.get("GIT_DIR") and not os.environ.get("GIT_CEILING_DIRECTORIES"):
        resolved = cwd.resolve()
        for parent in (resolved, *resolved.parents):
            dot = parent / ".git"
            if dot.is_dir() and (dot / "HEAD").is_file():
                return dot
            if dot.is_file():
                break
        else:
            return None
    result = subprocess.run(["git", "rev-parse", "--path-format=absolute", "--git-common-dir"],
                            cwd=cwd, capture_output=True, text=True)
    return None if result.returncode else Path(result.stdout.rstrip("\n"))


def _require_wave(path: Path) -> Path:
    path = path.resolve()
    if not (store.wavedev_dir(path) / "wave.json").is_file():
        raise WavedevError(f"not a wave: {path}")
    return path


def write_pointer(cwd: Path, wave: Path) -> None:
    target = _require_wave(cwd / wave)
    git_dir = repo_git_dir(cwd)
    if git_dir is None:
        raise WavedevError(f"not a git repository: {cwd}")
    (git_dir / "wavedev").write_text(f"{target}\n", encoding="utf-8")


def find_wave(cwd: Path, wave_arg: str | None = None, env: Mapping | None = None) -> Path:
    cwd = cwd.resolve()
    if wave_arg is None:
        wave_arg = (os.environ if env is None else env).get("WAVEDEV_WAVE")
    if wave_arg is not None:
        return _require_wave(cwd / wave_arg)
    for parent in (cwd, *cwd.parents):
        if (store.wavedev_dir(parent) / "wave.json").is_file():
            return parent
    git_dir = repo_git_dir(cwd)
    if git_dir is not None and (git_dir / "wavedev").is_file():
        pointer = (git_dir / "wavedev").read_text(encoding="utf-8").removesuffix("\n")
        if not Path(pointer).is_absolute():
            raise WavedevError(f"invalid wave pointer in {git_dir / 'wavedev'}")
        return _require_wave(Path(pointer))
    raise WavedevError("no wave found; pass --wave or run wavedev use <wave_dir>")


def status_text(wave: Path, show_all: bool = False) -> str:
    from . import history
    from .guides import load_state

    directory = store.wavedev_dir(wave)
    record = store.read_json(directory / "wave.json")
    lines = [f"Wave {record['id']}  {wave}"]
    for role in ("planner", "manager"):
        if record.get(role):
            lines.append(f"{role}: {record[role]}")
    current = history.head(wave)
    for guide in load_guides(wave):
        if guide.status == "dropped" and not show_all:
            continue
        state = load_state(wave, guide.id)
        phase = state["phase"] if guide.status == "active" else "dropped"
        parts = [f"{guide.id}  {phase:<7}  {guide.title}"]
        current_version = history.version(wave, guide.id, current)
        parts.append(f"v{current_version}")
        sent = state["seen"]["last_sent"]
        if sent and sent != current:
            sent_version = history.version(wave, guide.id, sent)
            if sent_version != current_version:
                parts.append(f"behind v{sent_version}→v{current_version}")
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
        lines.append("  ".join(parts))
    for change in history.changes(wave):
        if change["why"] is None:
            author = change["by"].get("chat", "user")
            lines.append(f"reason missing: {change['id']} {','.join(change['guides'])} (by {author})")
    for path in sorted((directory / "reviews").glob("R*.json"), key=lambda p: int(p.stem[1:])):
        review = store.read_json(path)
        if review["status"] == "open":
            lines.append(f"review open: {review['id']} {','.join(review['guides'])} (chat {review['chat']})")
        elif review["status"] == "done":
            cid = review["chat"]
            chat = store.read_json(directory / "chats" / f"{cid}.json")
            if chat is not None and chat["status"] != "exited":
                rid = review["id"]
                lines.append(f"review done: {rid} {','.join(review['guides'])} "
                             f"findings/{rid}.md (chat {cid} still open; wavedev prune {cid})")
    for path in sorted((directory / "chats").glob("*.json")):
        chat = store.read_json(path)
        if chat["status"] == "waiting" and chat.get("question"):
            lines.append(f"question: {chat['id']} {chat['question']['kind']} (wavedev question {chat['id']})")
    return "\n".join(lines)
