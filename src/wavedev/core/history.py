"""Wave history. ensure, snapshot and emit_behind run under the caller's wave lock."""

import os
import re
import subprocess
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path

from . import WavedevError, config, store

KINDS = ("amend", "add", "split", "merge", "drop", "index")

_EXCLUDE = "*\n!00_*.md\n![0-9][0-9]_*.md\n!reports/\n!reports/*.md\n!findings/\n!findings/*.md\n"
_TRACKED = (":(glob)[0-9][0-9]_*.md", ":(glob)reports/*.md", ":(glob)findings/*.md")
_HEX40 = re.compile(r"[0-9a-f]{40}")


def _directory(wave):
    return wave.resolve() / config.resolve(wave)["history_dir"]


def _git(wave, *args, allowed=(0,), directory=None):
    env = os.environ.copy()
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        env.pop(key, None)
    git_dir = _directory(wave) if directory is None else directory
    cmd = ["git", f"--git-dir={git_dir}", f"--work-tree={wave.resolve()}",
           "-c", "user.name=wavedev", "-c", "user.email=wavedev@localhost",
           "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null", *args]
    result = subprocess.run(cmd, cwd=wave, env=env, capture_output=True, encoding="utf-8")
    if result.returncode not in allowed:
        raise WavedevError(f"history git {args[0]}: {result.stderr.strip()}")
    return result


def _gid(value):
    if not re.fullmatch(r"[0-9]{1,2}", str(value)):
        raise WavedevError(f"invalid guide ID: {value!r}")
    return str(value).zfill(2)


def _spec(gid):
    return f":(glob){_gid(gid)}_*.md"


def _stage(wave, specs, directory=None) -> bool:
    # Enumerate matching dirty/untracked files so empty globs are fine and a worktree
    # .gitignore cannot widen or narrow the history allowlist.
    names = _git(wave, "ls-files", "--modified", "--deleted", "--others", "-z", "--", *specs,
                 directory=directory).stdout
    if not names:
        return False
    unique = list(dict.fromkeys(names.rstrip("\0").split("\0")))
    _git(wave, "--literal-pathspecs", "add", "-fA", "--", *unique, directory=directory)
    return True


def _commit(wave, subject, directory=None):
    last = store.last_jsonl(store.wavedev_dir(wave) / "events.jsonl")
    _git(wave, "commit", "--allow-empty", "-qm", subject, "-m", f"seq: {last['seq'] if last else 0}",
         directory=directory)
    return head(wave, directory=directory)


def ensure(wave: Path, directory=None) -> str:
    directory = _directory(wave) if directory is None else directory
    if directory.exists():
        # Never stage or commit into an unrelated repository selected by a bad setting.
        marker = directory / "info/exclude"
        if not marker.is_file() or marker.read_text(encoding="utf-8") != _EXCLUDE:
            raise WavedevError(f"not a wavedev history store: {directory}")
        if current := head(wave, directory=directory):
            return current
    else:
        _git(wave, "init", "-q", "--template=", directory=directory)
        (directory / "info").mkdir(exist_ok=True)
        (directory / "info/exclude").write_text(_EXCLUDE, encoding="utf-8")
    _stage(wave, _TRACKED, directory=directory)
    return _commit(wave, "Wave baseline", directory=directory)


def head(wave, directory=None) -> str | None:
    directory = _directory(wave) if directory is None else directory
    if not directory.exists():
        return None
    head_file = directory / "HEAD"
    if head_file.is_file():
        ref = head_file.read_text(encoding="utf-8").strip()
        if _HEX40.fullmatch(ref):
            return ref
        if ref.startswith("ref: refs/") and ".." not in Path(ref[5:]).parts:
            target = directory / ref[5:]
            if target.is_file():
                sha = target.read_text(encoding="utf-8").strip()
                if _HEX40.fullmatch(sha):
                    return sha
            elif not (directory / "packed-refs").is_file() and not (directory / "reftable").exists():
                return None
    return _git(wave, "rev-parse", "--verify", "--quiet", "HEAD", allowed=(0, 1),
                directory=directory).stdout.strip() or None


def version(wave, gid: str, sha: str | None) -> int:
    directory = _directory(wave)
    if sha is None or not directory.exists():
        return 0
    # seen.* is shared but history.git is not: a fresh clone's store may lack the SHA.
    result = _git(wave, "rev-list", "--count", "--end-of-options", f"{sha}^{{commit}}", "--", _spec(gid),
                  allowed=(0, 128), directory=directory)
    return int(result.stdout) if not result.returncode else 0


def is_behind(wave, gid: str, state: dict) -> bool:
    sent = state["seen"]["last_sent"]
    current = head(wave)
    return sent is not None and sent != current and version(wave, gid, sent) != version(wave, gid, current)


def diff(wave, gid: str, since: str) -> str:
    return _git(wave, "diff", "--end-of-options", since, "HEAD", "--", _spec(gid)).stdout


def changes(wave, guide: str | None = None) -> list[dict]:
    entries = {}
    for row in store.read_jsonl(store.wavedev_dir(wave) / "changes.jsonl"):
        entries.setdefault(row["id"], {}).update(row)
    if guide is None:
        return list(entries.values())
    gid = _gid(guide)
    return [row for row in entries.values() if gid in row["guides"]]


def changes_since(wave, gid: str, since: str) -> list[dict]:
    gid = _gid(gid)
    return [row for row in changes(wave, gid) if _git(
        wave, "merge-base", "--is-ancestor", "--", row["versions"][gid][1], since, allowed=(0, 1)
    ).returncode]


def emit_behind(wave, gids) -> None:
    from . import events, guides
    from .wave import load_guides

    active = {g.id for g in load_guides(wave) if g.status == "active"}
    for gid in gids:
        if gid in active and is_behind(wave, gid, guides.load_state(wave, gid)):
            events._record(wave, "guide.behind", gid, None, {})


def _append(wave, kind, gids, why, by, versions, question=None, split_from=None, merged_into=None):
    from . import events

    number = max((int(row["id"][1:]) for row in changes(wave)), default=0) + 1
    row = {"id": f"C{number}", "ts": datetime.now(UTC).isoformat(), "kind": kind, "guides": gids,
           "why": why, "by": by, "versions": versions, "question": question,
           "split_from": split_from, "merged_into": merged_into}
    store.append_jsonl(store.wavedev_dir(wave) / "changes.jsonl", row)
    events._record(wave, "change.recorded", None, None, {k: row[k] for k in ("id", "kind", "guides")})
    emit_behind(wave, gids)
    return row


def _editors(wave, previous, directory=None):
    wavedev_dir = store.wavedev_dir(wave)
    edits = [e for e in store.read_jsonl(wavedev_dir / "events.jsonl")
             if e["name"] == "file.edited" and e["chat"] and Path(e["chat"]).name == e["chat"]]
    if not edits:
        return {}
    seq = int(_git(wave, "log", "-1", "--format=%b", previous, directory=directory).stdout.strip().removeprefix("seq: "))
    editors = {}
    for event in edits:
        if event["seq"] <= seq:
            continue
        chat = event["chat"]
        record = store.read_json(wavedev_dir / "chats" / f"{chat}.json", {})
        for name in event["data"]["paths"]:
            path = Path(name)
            if not path.is_absolute():
                if not record.get("cwd"):
                    continue
                path = Path(record["cwd"]) / path
            editors[path.resolve()] = {"chat": chat}
    return editors


def _staged(wave, directory=None) -> list[tuple[str, str]]:
    parts = _git(wave, "diff", "--cached", "--no-renames", "--name-status", "-z",
                 directory=directory).stdout.split("\0")[:-1]
    return [(parts[i], parts[i + 1]) for i in range(0, len(parts), 2)]


def _prior_ids(wave, sha, directory=None):
    return {name[:2] for name in _git(wave, "ls-tree", "--name-only", "-z", sha,
                                      directory=directory).stdout.split("\0")
            if re.fullmatch(r"[0-9]{2}_.*\.md", name, re.DOTALL)}


def snapshot(wave: Path, exclude: Iterable[str] = ()) -> str:
    directory = _directory(wave)
    previous = ensure(wave, directory=directory)
    if not _stage(wave, [*_TRACKED, *(f":(glob,exclude){_gid(gid)}_*.md" for gid in exclude)], directory=directory):
        return previous
    staged = _staged(wave, directory=directory)
    if not staged:
        return previous
    guide_changes = [(status, name) for status, name in staged if "/" not in name]
    # Only an added guide file can introduce a new guide ID; edits/deletes always existed in previous.
    prior = (_prior_ids(wave, previous, directory=directory) if any(st == "A" for st, _ in guide_changes)
             else {name[:2] for _, name in guide_changes})
    editors = _editors(wave, previous, directory=directory) if guide_changes else {}
    after = _commit(wave, "Snapshot wave changes", directory=directory)
    # A rename within the same guide ID is one change, not a deletion and an add.
    affected = {}
    for _, name in guide_changes:
        gid = name[:2]
        if gid not in affected or (wave / name).exists():
            affected[gid] = editors.get((wave / name).resolve(), {"user": True})
    for gid, by in affected.items():
        new = gid not in prior
        _append(wave, "add" if new and gid != "00" else "drift", [gid], None, by,
                {gid: [None if new else previous, after]})
    return after


def _reason(text):
    if not isinstance(text, str) or not text.strip():
        raise WavedevError("reason must be non-empty text")
    return text.strip()


def _resolve(wave, entry, text, **extra):
    update = {"id": entry["id"], "why": text, **extra}
    store.append_jsonl(store.wavedev_dir(wave) / "changes.jsonl", update)
    return entry | update


def set_why(wave, change_id: str, text: str) -> dict:
    text = _reason(text)
    with store.lock(wave):
        for entry in changes(wave):
            if entry["id"] == change_id:
                return _resolve(wave, entry, text)
        raise WavedevError(f"unknown change: {change_id}")


def record(wave, kind, guides: list[str], why: str, by: dict, question: dict | None = None,
           split_from: str | None = None, merged_into: str | None = None) -> dict:
    from .wave import load_guides, set_front_matter

    if kind not in KINDS:
        raise WavedevError(f"invalid change kind: {kind}; expected one of: {', '.join(KINDS)}")
    why = _reason(why)
    split_from = _gid(split_from) if split_from is not None else None
    merged_into = _gid(merged_into) if merged_into is not None else None
    gids = list(dict.fromkeys([*(_gid(gid) for gid in guides), *filter(None, (merged_into, split_from))]))
    if not gids:
        raise WavedevError("a change requires at least one guide or index")
    with store.lock(wave):
        known = {g.id: g for g in load_guides(wave)}
        for gid in gids:
            if gid not in known and not (gid == "00" and next(wave.glob("00_*.md"), None)):
                raise WavedevError(f"unknown guide: {gid}")
        if kind in ("split", "merge", "drop") and "00" in gids:
            raise WavedevError(f"cannot {kind} the wave index")
        if kind == "merge" and (merged_into not in known or known[merged_into].status != "active"):
            raise WavedevError("merge requires an active merged_into guide")
        if kind == "split" and split_from not in known:
            raise WavedevError("split requires an existing split_from guide")
        for gid in gids:
            if kind == "drop" or (kind == "merge" and gid != merged_into):
                fields = {"status": "dropped", "dropped_reason": why}
                if kind == "merge":
                    fields["merged_into"] = merged_into
                set_front_matter(known[gid].path, fields)
            elif kind == "split" and gid != split_from:
                set_front_matter(known[gid].path, {"split_from": split_from})
        previous = snapshot(wave, exclude=gids)
        _stage(wave, [_spec(gid) for gid in gids])
        if not _staged(wave):
            latest = {}
            for row in changes(wave):
                for gid in row["guides"]:
                    latest[gid] = row
            if not all(gid in latest and latest[gid]["why"] is None for gid in gids):
                raise WavedevError("no changes to record")
            unresolved = {latest[gid]["id"]: latest[gid] for gid in gids}
            for change_id, row in unresolved.items():
                result = _resolve(wave, row, why, kind=kind, by=by, question=question,
                                  split_from=split_from, merged_into=merged_into)
                unresolved[change_id] = result
            if len(unresolved) > 1:
                return result | {"resolved": list(unresolved.values())}
            return result
        prior = _prior_ids(wave, previous)
        after = _commit(wave, f"{kind}: {', '.join(gids)}")
        versions = {gid: [previous if gid in prior else None, after] for gid in gids}
        return _append(wave, kind, gids, why, by, versions, question, split_from, merged_into)
