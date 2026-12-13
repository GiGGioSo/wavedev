from pathlib import Path

from . import WavedevError, store

CURRENT = 1
# v1 wraps these bare v0 payloads; keyed by the last two path parts so chat ids cannot collide.
_WRAPPED = {(".wavedev", "triggers.json"): "triggers", ("local", "handles.json"): "handles"}
STATE = ("wave.json", "guides/*.json", "chats/*.json", "reviews/*.json", "triggers.json", "local/handles.json")


def check(path: Path, version) -> None:
    if type(version) is not int or version not in range(CURRENT + 1):
        raise WavedevError(f"{path}: schema_version {version!r} is not supported "
                           f"(this wavedev reads up to {CURRENT}); upgrade wavedev")


def load(path: Path, data):
    """Return a state file's version-free payload, upgrading v0 in memory."""
    key = _WRAPPED.get(path.parts[-2:])
    if isinstance(data, dict) and "schema_version" in data:
        check(path, data.pop("schema_version"))
        if key:
            if key not in data:
                raise WavedevError(f"{path}: missing {key}")
            data = data[key]
    return data


def dump(path: Path, data) -> dict:
    key = _WRAPPED.get(path.parts[-2:])
    return {"schema_version": CURRENT, key: data} if key else {"schema_version": CURRENT, **data}


def load_record(path: Path, record: dict) -> dict:
    check(path, record.pop("v", CURRENT))
    return record


def load_config(path, data: dict) -> dict:
    check(path, data.pop("schema_version", CURRENT))
    return data


def migrate(wave: Path) -> int:
    """Rewrite every state file at the current schema; JSONL history stays as written."""
    root = store.wavedev_dir(wave)
    with store.lock(wave):
        # Read and validate everything before the first write.
        files = [(path, store.read_json(path)) for pattern in STATE for path in sorted(root.glob(pattern))]
        for path, data in files:
            expected = list if path == root / "triggers.json" else dict
            if not isinstance(data, expected):
                raise WavedevError(f"{path}: expected {expected.__name__} payload")
        for path, data in files:
            store.write_json(path, data)
    return len(files)
