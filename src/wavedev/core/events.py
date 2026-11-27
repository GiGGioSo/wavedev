from datetime import UTC, datetime
from pathlib import Path

from . import store


def emit(wave: Path, name: str, guide: str | None = None, chat: str | None = None,
         data: dict | None = None) -> dict:
    path = store.wavedev_dir(wave) / "events.jsonl"
    with store.lock(wave):
        previous = store.last_jsonl(path)
        event = {"seq": previous["seq"] + 1 if previous is not None else 1,
                 "ts": datetime.now(UTC).isoformat(), "name": name,
                 "guide": guide, "chat": chat, "data": {} if data is None else data}
        store.append_jsonl(path, event)
    return event
