import json

import pytest

from wavedev.core.store import append_jsonl, lock, read_json, read_jsonl, write_json


def test_json_replaces_without_disturbing_open_reader(tmp_path):
    path = tmp_path / "state/guide.json"
    assert read_json(path, {"missing": True}) == {"missing": True}
    write_json(path, {"version": 1})
    with path.open() as old:
        write_json(path, {"version": 2})
        assert json.loads(old.read()) == {"version": 1}
    assert read_json(path) == {"version": 2}
    assert list(path.parent.iterdir()) == [path]


@pytest.mark.parametrize(("contents", "committed"), [
    (b'{"n":1}\n{"truncated":"\xc3', [{"n": 1}]),
    (b'{"n":1}\n' + b'x' * 20000, [{"n": 1}]),
    (b'x' * 9000, []),
], ids=["partial-utf8", "long-tail", "no-newline"])
def test_uncommitted_tail_is_ignored_then_replaced(tmp_path, contents, committed):
    path = tmp_path / "events.jsonl"
    assert read_jsonl(path) == []
    path.write_bytes(contents)
    assert read_jsonl(path) == committed
    with lock(tmp_path):
        append_jsonl(path, {"n": 2})
    assert read_jsonl(path) == committed + [{"n": 2}]
