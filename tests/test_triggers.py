import json
import os
import select
import shlex
from concurrent.futures import ThreadPoolExecutor

import pytest

from wavedev.core import WavedevError, chats, events, guides, history, store, tools, triggers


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


@pytest.mark.parametrize("handler", [True, False])
def test_shell_receives_event_not_caller_identity(wave, tmp_path, monkeypatch, handler):
    _guides(wave, "01")
    fifo = tmp_path / "delivery"
    os.mkfifo(fifo)
    shell = ('printf "%s:%s" "${WAVEDEV_CHAT-unset}" "$WAVEDEV_EVENT_CHAT" > identity; '
             f'cat > {shlex.quote(str(fifo))}')
    if handler:
        with (wave / ".wavedev/config.toml").open("a") as config:
            config.write(f'\n[[on]]\nevent = "guide.done"\nrun = {json.dumps(shell)}\n')
    else:
        triggers.add(wave, ["1"], "done", sh=shell)
    monkeypatch.setenv("WAVEDEV_CHAT", "manager")
    done = events.emit(wave, "guide.done", "01", "01-a", {"head": "v1"})
    assert _read_delivery(fifo) == done
    assert (wave.parent / "repo/identity").read_text() == "unset:01-a"


def test_manager_tool_cannot_schedule_shell(wave):
    _guides(wave, "01")
    manager = chats.start_chat(wave, "manager")["id"]
    with pytest.raises(WavedevError):
        tools.call(wave, "when", {"guides": ["01"], "event": "done", "sh": ":"}, manager)
    assert not triggers.list_triggers(wave)


def test_tool_validates_only_public_trigger_command_token(wave):
    _guides(wave, "01")
    manager = chats.start_chat(wave, "manager")["id"]
    condition = {"guides": ["01"], "event": "done"}
    for run, error in [
        (["review 04 05"], r'\["review", "04", "05"\]'),
        (["typo"], "unknown public wavedev command: typo"),
        (["_handoff"], "cannot trigger internal commands"),
    ]:
        with pytest.raises(WavedevError, match=error):
            tools.call(wave, "when", condition | {"run": run}, manager)
    assert not triggers.list_triggers(wave)

    for number, run in enumerate((["review", "04", "05"], ["skills", "path"]), start=1):
        trigger = json.loads(tools.call(wave, "when", condition | {"run": run}, manager))
        assert trigger["id"] == number and trigger["run"] == run and trigger["by"] == manager


def test_multi_guide_drop_and_one_shot_under_concurrency(wave):
    _guides(wave, "01", "02", "03")
    trigger = triggers.add(wave, ["01", "02", "03"], "done", sh=":")
    cancelled = triggers.add(wave, ["03"], "chat.idle", run=["status"], caller="manager")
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
    assert next_id > cancelled["id"]
    triggers.cancel(wave, next_id)
    assert triggers.add(wave, ["02"], "done", run=["status"])["id"] > next_id


@pytest.mark.parametrize("drop_first", [True, False])
def test_review_trigger_skips_dropped_guide(wave, tmp_path, drop_first):
    (wave / "01_task.md").write_text("---\nplan: false\ncode_changes: false\n---\n")
    _guides(wave, "02")
    worker, = chats.start_guides(wave, ["01"], None)
    guides.write_report(wave, "01", "## Summary\nImplemented\n## Checks\nVerified\n")
    fifo = tmp_path / "review"
    os.mkfifo(fifo)
    with (wave / ".wavedev/config.toml").open("a") as config:
        command = json.dumps(f"cat > {shlex.quote(str(fifo))}")
        for event in ("review.started", "trigger.failed"):
            config.write(f'\n[[on]]\nevent = "{event}"\nrun = {command}\n')
    trigger = triggers.add(wave, ["01", "02"], "done", run=["review", "01", "02"])
    for drop in (drop_first, not drop_first):
        assert not _fired(wave)
        if drop:
            history.record(wave, "drop", ["02"], "obsolete", {"user": True})
        else:
            tools.call(wave, "done", {}, worker)
    assert _fired(wave) == [trigger["id"]]
    started = _read_delivery(fifo)
    assert started["name"] == "review.started"
    assert started["data"]["guides"] == ["01"]


def test_review_events_can_cover_different_groups_of_guides(wave):
    _guides(wave, "01", "02", "03")
    t = triggers.add(wave, ["01", "02"], "review.done", sh=":")
    for rid, group in [("R1", ["02", "03"]), ("R2", ["01"])]:
        store.write_json(wave / f".wavedev/reviews/{rid}.json", {"status": "done", "guides": group})
        assert not _fired(wave)
        events.emit(wave, "review.done", chat=rid, data={"guides": group})
    assert _fired(wave) == [t["id"]]


def test_detached_agent_command_retains_creator_and_reports_event_chat(wave, tmp_path):
    _guides(wave, "01")
    fifo = tmp_path / "failure"
    os.mkfifo(fifo)
    with (wave / ".wavedev/config.toml").open("a") as config:
        command = json.dumps(f"cat > {shlex.quote(str(fifo))}")
        config.write(f'\n[[on]]\nevent = "trigger.failed"\nrun = {command}\n')
    manager = chats.start_chat(wave, "manager")["id"]
    chained = triggers.add(wave, ["01"], "chat.idle",
                           run=["when", "01", "done", "--sh", ":"], caller=manager)
    events.emit(wave, "chat.idle", "01", "01-a")
    failed = _read_delivery(fifo)
    assert failed["data"]["id"] == chained["id"]
    assert failed["data"]["returncode"] != 0
    assert failed["chat"] == "01-a"
    assert not triggers.list_triggers(wave)
