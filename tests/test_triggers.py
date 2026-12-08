import json
import os
import select
import shlex
from concurrent.futures import ThreadPoolExecutor

import pytest

from wavedev.core import WavedevError, events, history, store, triggers


def _guides(wave, *ids):
    for gid in ids:
        (wave / f"{gid}_guide.md").write_text(f"Guide {gid}\n")


def _fired(wave):
    return [e["data"]["id"] for e in store.read_jsonl(wave / ".wavedev/events.jsonl")
            if e["name"] == "trigger.fired"]


def _read_delivery(fifo):
    fd = os.open(fifo, os.O_RDWR | os.O_NONBLOCK)
    try:
        assert select.select([fd], [], [], 5)[0]
        return json.loads(os.read(fd, 4096))
    finally:
        os.close(fd)


def test_pending_shell_approval_delivers_original_event(wave, tmp_path, monkeypatch):
    _guides(wave, "01")
    fifo = tmp_path / "delivery"
    os.mkfifo(fifo)
    shell = f"cat > {shlex.quote(str(fifo))}"
    with monkeypatch.context() as m:
        m.setenv("WAVEDEV_CHAT", "manager")
        trigger = triggers.add(wave, ["1"], "done", sh=shell)
        done = events.emit(wave, "guide.done", "01", data={"head": "v1"})
        assert triggers.list_triggers(wave) == [trigger]
        notice = next(e for e in store.read_jsonl(wave / ".wavedev/events.jsonl")
                      if e["name"] == "trigger.pending")
        assert notice["data"]["sh"] == shell
        assert notice["data"]["approve"] == f"wavedev triggers approve {trigger['id']}"
        for chat in ("manager", ""):
            m.setenv("WAVEDEV_CHAT", chat)
            with pytest.raises(WavedevError, match="approval"):
                triggers.approve(wave, trigger["id"])
    triggers.approve(wave, trigger["id"])
    assert _read_delivery(fifo) == done
    assert _fired(wave) == [trigger["id"]]
    assert not triggers.list_triggers(wave)


def test_approval_checks_current_state_not_historical_done(wave):
    _guides(wave, "01")
    trigger = triggers.add(wave, ["01"], "done", sh=":", caller="planner")
    events.emit(wave, "guide.done", "01", data={"head": "before"})
    events.emit(wave, "message.sent", "01")
    triggers.approve(wave, trigger["id"])
    assert not _fired(wave)
    events.emit(wave, "guide.done", "01", data={"head": "after"})
    assert _fired(wave) == [trigger["id"]]


def test_multi_guide_drop_and_one_shot_under_concurrency(wave):
    _guides(wave, "01", "02", "03")
    trigger = triggers.add(wave, ["01", "02", "03"], "done", sh=":")
    pending = triggers.add(wave, ["03"], "chat.idle", sh=":", caller="manager")
    history.record(wave, "drop", ["03"], "out of scope", {"user": True})
    assert triggers.list_triggers(wave) == [trigger]
    events.emit(wave, "guide.done", "01", data={"head": "first"})
    assert not _fired(wave)
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(lambda head: events.emit(wave, "guide.done", "02", data={"head": head}),
                      ["second", "second"]))
    assert _fired(wave) == [trigger["id"]]
    assert not triggers.list_triggers(wave)
    next_id = triggers.add(wave, ["01"], "chat.idle", run=["status"])["id"]
    assert next_id > pending["id"]
    triggers.cancel(wave, next_id)
    assert triggers.add(wave, ["02"], "done", run=["status"])["id"] > next_id


def test_transient_approval_only_catches_up_matching_events_since_registration(wave):
    _guides(wave, "01", "02")
    events.emit(wave, "chat.idle", "01")
    first = triggers.add(wave, ["01"], "chat.idle", sh=":", caller="manager")
    second = triggers.add(wave, ["02"], "chat.idle", sh=":", caller="manager")
    events.emit(wave, "chat.idle", "02")
    triggers.approve(wave, first["id"])
    assert not _fired(wave)
    triggers.approve(wave, second["id"])
    assert _fired(wave) == [second["id"]]
    events.emit(wave, "chat.idle", "01")
    assert _fired(wave) == [second["id"], first["id"]]


def test_review_events_can_cover_different_groups_of_guides(wave):
    _guides(wave, "01", "02", "03")
    t = triggers.add(wave, ["01", "02"], "review.done", sh=":")
    for rid, group in [("R1", ["02", "03"]), ("R2", ["01"])]:
        store.write_json(wave / f".wavedev/reviews/{rid}.json", {"status": "done", "guides": group})
        assert not _fired(wave)
        events.emit(wave, "review.done", chat=rid, data={"guides": group})
    assert _fired(wave) == [t["id"]]


def test_detached_agent_command_cannot_approve_pending_shell(wave, tmp_path):
    _guides(wave, "01")
    fifo = tmp_path / "failure"
    os.mkfifo(fifo)
    with (wave / ".wavedev/config.toml").open("a") as config:
        command = json.dumps(f"cat > {shlex.quote(str(fifo))}")
        config.write(f'\n[[on]]\nevent = "trigger.failed"\nrun = {command}\n')
    pending = triggers.add(wave, ["01"], "done", sh=":", caller="manager")
    chained = triggers.add(wave, ["01"], "chat.idle",
                           run=["triggers", "approve", str(pending["id"])], caller="manager")
    events.emit(wave, "chat.idle", "01")  # A user-originated event must not elevate the command.
    failed = _read_delivery(fifo)
    assert failed["data"]["id"] == chained["id"]
    assert failed["data"]["returncode"] != 0
    assert failed["chat"] == "manager"
    assert triggers.list_triggers(wave) == [pending]
