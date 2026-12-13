import json

import pytest

from wavedev import cli
from wavedev.core import WavedevError, chats, config, events, migrate, store, triggers

WRAPPED = {"triggers.json": "triggers", "handles.json": "handles"}


def _state(wave):
    root = store.wavedev_dir(wave)
    return {path: store.read_json(path) for pattern in migrate.STATE for path in sorted(root.glob(pattern))}


def test_v0_wave_reads_then_migrates_mid_wave(wave):
    for gid in ("01", "02"):
        (wave / f"{gid}_guide.md").write_text(f"Guide {gid}\n")
    chats.start_guides(wave, ["1", "2"], by=None)
    trigger = triggers.add(wave, ["02"], "done", run=["status"])
    before = _state(wave)
    root = store.wavedev_dir(wave)
    assert {root / "triggers.json", root / "local/handles.json", root / "guides/02.json"} <= set(before)
    for path in before:  # rewrite as a pre-versioned v0 wave
        raw = json.loads(path.read_text())
        assert raw.pop("schema_version") == 1
        path.write_text(json.dumps(raw[WRAPPED[path.name]] if path.name in WRAPPED else raw))
    log = root / "events.jsonl"
    rows = [json.loads(line) for line in log.read_text().splitlines()]
    assert len(rows) > 1 and all(row["v"] == 1 for row in rows)
    log.write_text("".join(json.dumps({k: v for k, v in row.items() if k != "v" or i % 2}) + "\n"
                           for i, row in enumerate(rows)))
    history = log.read_bytes()

    assert _state(wave) == before
    assert cli.main(["--wave", str(wave), "migrate"]) == 0

    for path, data in before.items():
        key = WRAPPED.get(path.name)
        assert json.loads(path.read_text()) == ({"schema_version": 1, key: data} if key
                                                else {"schema_version": 1, **data})
    assert log.read_bytes() == history
    events.emit(wave, "guide.done", "02", data={"head": "after"})
    fired = [e for e in store.read_jsonl(log) if e["name"] == "trigger.fired"]
    assert [e["data"]["id"] for e in fired] == [trigger["id"]]
    assert json.loads(log.read_text().splitlines()[-1])["v"] == 1


@pytest.mark.parametrize("target", ["wave.json", "triggers.json", "events.jsonl", "config.toml"])
def test_newer_schema_fails_fast_without_writing(wave, target):
    root = store.wavedev_dir(wave)
    guide = root / "guides/01.json"
    guide.parent.mkdir(exist_ok=True)
    guide.write_text('{"id": "01"}')
    path = root / target
    if target == "wave.json":
        path.write_text(json.dumps(json.loads(path.read_text()) | {"schema_version": 2}))
        read = lambda: store.read_json(path)
    elif target == "triggers.json":
        path.write_text('{"schema_version": 2, "triggers": []}')
        read = lambda: triggers.list_triggers(wave)
    elif target == "events.jsonl":
        path.write_text('{"v": 2, "name": "x"}\n')
        read = lambda: store.read_jsonl(path)
    else:
        path.write_text("schema_version = 2\n" + path.read_text())
        read = lambda: config.resolve(wave)
    with pytest.raises(WavedevError, match=f"{target}: schema_version 2 is not supported"):
        read()
    if target in ("wave.json", "triggers.json"):
        assert cli.main(["--wave", str(wave), "migrate"]) == 1
        assert guide.read_text() == '{"id": "01"}'


@pytest.mark.parametrize(("target", "data"), [
    ("reviews/R1.json", []),
    ("reviews/R1.json", {"schema_version": True}),
    ("triggers.json", {"schema_version": 1}),
    ("triggers.json", {"schema_version": 1, "triggers": {}}),
    ("local/handles.json", []),
])
def test_migration_rejects_malformed_state_before_writing(wave, target, data):
    root = store.wavedev_dir(wave)
    earlier = root / "guides/01.json"
    earlier.parent.mkdir(exist_ok=True)
    earlier.write_bytes(b'{"id":"01"}')
    bad = root / target
    bad.parent.mkdir(exist_ok=True)
    bad.write_text(json.dumps(data))
    with pytest.raises(WavedevError, match=target):
        migrate.migrate(wave)
    assert earlier.read_bytes() == b'{"id":"01"}'
