from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timedelta

from wavedev.core import store
from wavedev.core.events import emit


def _emit_batch(wave):
    return [emit(wave, "guide.started", guide="01")["seq"] for _ in range(8)]


def test_events_survive_concurrent_emitters(tmp_path):
    first = emit(tmp_path, "chat.started", "01", "01-a", {"session": "abc"})
    assert first == {"seq": 1, "ts": first["ts"], "name": "chat.started", "guide": "01",
                     "chat": "01-a", "data": {"session": "abc"}}
    assert datetime.fromisoformat(first["ts"]).utcoffset() == timedelta(0)
    with ProcessPoolExecutor(max_workers=3) as pool:
        batches = list(pool.map(_emit_batch, [tmp_path] * 6))
    records = store.read_jsonl(tmp_path / ".wavedev/events.jsonl")
    assert sorted(seq for batch in batches for seq in batch) == list(range(2, 50))
    assert [event["seq"] for event in records] == list(range(1, 50))
    assert records[0] == first


def test_emit_continues_from_last_complete_event(tmp_path):
    path = tmp_path / ".wavedev/events.jsonl"
    first = emit(tmp_path, "chat.started", data={"text": "x" * 20000})
    with path.open("ab") as stream:
        stream.write(b"x" * 20000)
    second = emit(tmp_path, "chat.stopped")
    assert second["seq"] == 2
    assert store.read_jsonl(path) == [first, second]
