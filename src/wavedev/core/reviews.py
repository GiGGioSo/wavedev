import hashlib
import os
import re
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from tempfile import NamedTemporaryFile

from . import WavedevError, chats, config, events, git, guides, history, store

ROUTES = ("none", "each")


def _record_path(wave, rid):
    if not re.fullmatch(r"R[1-9][0-9]*", rid):
        raise WavedevError(f"invalid review ID: {rid}")
    return store.wavedev_dir(wave) / "reviews" / f"{rid}.json"


def _read(wave, rid):
    review = store.read_json(_record_path(wave, rid))
    if not review or review.get("id") != rid:
        raise WavedevError(f"unknown review: {rid}")
    return review


def _snapshots(wave, versions):
    """Fetch guide + report blobs for all guides in one batched cat-file call."""
    trees = {}
    specs = []
    for gid, sha in versions.items():
        if sha not in trees:
            trees[sha] = history._git(wave, "ls-tree", "--name-only", "-z", "--end-of-options", sha).stdout.split("\0")
        matches = [name for name in trees[sha] if name.startswith(gid + "_") and name.endswith(".md")]
        if len(matches) != 1:
            raise WavedevError(f"expected one guide {gid} in snapshot {sha}")
        specs.append((sha, matches[0]))
        specs.append((sha, f"reports/{gid}.md"))
    env = os.environ.copy()
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        env.pop(key, None)
    cmd = ["git", f"--git-dir={history._directory(wave)}", "cat-file", "--batch"]
    payload = "".join(f"{sha}:{name}\n" for sha, name in specs).encode("utf-8")
    proc = subprocess.run(cmd, cwd=wave, env=env, input=payload, capture_output=True)
    if proc.returncode:
        raise WavedevError(f"history git cat-file: {proc.stderr.decode('utf-8', 'replace').strip()}")
    raw, pos, blocks = proc.stdout, 0, []
    for sha, name in specs:
        nl = raw.index(b"\n", pos)
        header = raw[pos:nl].decode("utf-8").split()
        if len(header) != 3 or header[1] != "blob":
            raise WavedevError(f"missing snapshot blob {sha}:{name}")
        size = int(header[2])
        start = nl + 1
        blocks.append(f"{name} at {sha}:\n" + raw[start:start + size].decode("utf-8"))
        pos = start + size + 1
    return "\n\n".join(blocks)


def _write_diff(wave, path, states):
    repo = git.repo(wave)
    commits, patches = set(), set()
    with path.open("xb") as stream:
        for state in states:
            if state["patch"]:
                patch = (store.wavedev_dir(wave) / "patches" / f"{state['id']}.patch").read_bytes()
                digest = hashlib.sha256(patch).digest()
                if digest not in patches:
                    stream.write(patch)
                    patches.add(digest)
            else:
                for claim in state["commits"]:
                    sha = claim["sha"]
                    if sha not in commits:
                        stream.write(git.run(repo, "show", "--format=", "--binary", "--no-ext-diff", "--no-textconv",
                                             "--diff-merges=first-parent", "--end-of-options", sha, "--", text=False).stdout)
                        commits.add(sha)


def start(wave, gids, route, caller):
    if not gids or route not in ROUTES:
        raise WavedevError("review requires guides and route none or each")
    wave = wave.resolve()
    with store.lock(wave):
        states, versions = [], {}
        review_key = None
        for gid in dict.fromkeys(g.zfill(2) for g in gids):
            guide = guides.lookup(wave, gid)
            if guide.status == "dropped":
                continue
            state = guides.load_state(wave, gid)
            sha = state["seen"]["done"]
            if state["phase"] != "done" or not sha:
                raise WavedevError(f"guide {gid} is not done")
            gcfg = guides.settings(wave, guide)
            profile, settings = config.resolve_role_chat(gcfg, "review")
            key = profile, settings.get("harness"), settings.get("model"), config.role_prompt(gcfg, "review", settings)
            if review_key is None:
                review_key, cfg = key, gcfg
            elif key != review_key:
                raise WavedevError(
                    "guides have conflicting review settings; review them separately or align their overrides"
                )
            states.append(state)
            versions[gid] = sha
        if not states:
            raise WavedevError("all review guides are dropped")
        snapshots_text = _snapshots(wave, versions)
        directory = store.wavedev_dir(wave) / "reviews"
        directory.mkdir(exist_ok=True)
        n = max((int(p.stem[1:]) for p in directory.iterdir() if re.fullmatch(r"R[0-9]+", p.stem)), default=0) + 1
        rid = f"R{n}"
        diff = directory / f"{rid}.diff"
        try:
            _write_diff(wave, diff, states)
            chats._new_chat(wave, cfg, None, rid, "review", git.repo(wave), prompt_vars={
                "guides": ", ".join(versions), "diff": diff, "snapshots": snapshots_text,
            })
        except Exception:
            diff.unlink(missing_ok=True)
            raise
        review = dict(id=rid, guides=list(versions), chat=rid, status="open", versions=versions, route=route,
                      counts={}, created=datetime.now(UTC).isoformat(), done=None)
        store.write_json(_record_path(wave, rid), review)
        for state in states:
            state["reviews"].append(rid)
            guides.save_state(wave, state)
        events._record(wave, "review.started", None, rid, {"guides": list(versions), "by": caller})
    return rid


def _sections(text, gids):
    expected = {*gids, "unrelated"}
    sections, counts = {}, {}
    section = fence = None
    for line in text.splitlines(keepends=True):
        # A heading or list item quoted in a fenced example is not review structure.
        marker = re.match(r"^ {0,3}(`{3,}|~{3,})(.*)$", line.rstrip("\r\n"))
        if fence:
            if marker and marker[1].startswith(fence) and not marker[2].strip():
                fence = None
        elif marker:
            fence = marker[1]
        elif heading := re.match(r"^ {0,3}##(?!\S)(.*)$", line.rstrip("\r\n")):
            section = heading[1].strip()
            if section not in expected or section in sections:
                raise WavedevError(f"unexpected or duplicate findings heading: {section}")
            sections[section], counts[section] = [], 0
            continue
        elif section and re.match(r"^(?:[-*+]|\d+[.)])[ \t]+\S", line):
            counts[section] += 1
        if section:
            sections[section].append(line)
        elif line.strip():
            raise WavedevError("findings must start with a section heading")
    if sections.keys() != expected:
        raise WavedevError("findings require exactly one heading for each guide and ## unrelated")
    bodies = {name: "".join(lines).strip() for name, lines in sections.items()}
    return bodies, {name: counts[name] or int(bool(body)) for name, body in bodies.items()}


def finish(wave, review_id, text):
    with store.lock(wave):
        review = _read(wave, review_id)
        if review["status"] != "open":
            raise WavedevError(f"review {review_id} is already done")
        sections, counts = _sections(text, review["guides"])
        path = wave / "findings" / f"{review_id}.md"
        if path.parent.is_symlink():
            raise WavedevError("findings directory cannot be a symlink")
        path.parent.mkdir(exist_ok=True)
        try:
            data = text.encode("utf-8")
        except UnicodeEncodeError as exc:
            raise WavedevError(f"findings are not valid text: {exc}") from exc
        with NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
            try:
                tmp.write(data)
                tmp.flush()
                Path(tmp.name).replace(path)
            finally:
                Path(tmp.name).unlink(missing_ok=True)
        version = history.snapshot(wave)
        review.update(status="done", done=datetime.now(UTC).isoformat(), counts=counts, findings_version=version)
        store.write_json(_record_path(wave, review_id), review)
        events._record(wave, "review.done", None, review_id, {"guides": review["guides"], "counts": counts})
        errors = {}
        if review["route"] == "each":
            for gid in review["guides"]:
                if sections[gid]:
                    try:
                        chats._send_findings(wave, gid, review_id, sections, review_id)
                    except (WavedevError, OSError) as exc:
                        errors[gid] = str(exc)
        return review | {"findings": str(path)} | ({"delivery_errors": errors} if errors else {})


def send(wave, target, review_id, caller):
    with store.lock(wave):
        review = _read(wave, review_id)
        if review["status"] != "done":
            raise WavedevError(f"review {review_id} is not done")
        text = history._git(wave, "cat-file", "blob", f"{review['findings_version']}:findings/{review_id}.md").stdout
        sections, _ = _sections(text, review["guides"])
        return chats._send_findings(wave, target, review_id, sections, caller)
