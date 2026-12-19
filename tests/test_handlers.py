import json
import os
import select
from contextlib import ExitStack

import pytest

from wavedev.core import chats, config, events, history, store


def test_history_changes_dispatch_to_layered_handlers_and_frontend(wave, fake_frontend):
    guide = wave / "01_task.md"
    guide.write_text("# Original\n")
    chats.start_guides(wave, ["01"], None)
    directory = store.wavedev_dir(wave)
    config = directory / "config.toml"

    def handler(event, name, table="on"):
        command = (f'printf "{name}:%s\\n" "$PWD|$WAVEDEV_EVENT|$WAVEDEV_GUIDE"; '
                   f'cat > {name}.json && cat {name}.json > {name}.fifo')
        return f'\n[[{table}]]\nevent = "{event}"\nrun = {json.dumps(command)}\n'

    # Handlers are appended across layers, not replaced by the nearest layer.
    (wave / "wavedev.toml").write_text(handler("change.*", "change"))
    config.write_text('profile = "focused"\n' + config.read_text() +
                      '\n[notify]\nevents = ["change.*", "guide.behind"]\n' +
                      handler("guide.behind", "behind", "profiles.focused.on"))
    repo = wave.parent / "repo"
    guide.write_text("# Revised\n")
    with ExitStack() as stack:
        pipes = []
        for name in ("change", "behind"):
            path = repo / f"{name}.fifo"
            os.mkfifo(path)
            fd = os.open(path, os.O_RDWR | os.O_NONBLOCK)
            stack.callback(os.close, fd)
            pipes.append(fd)
        change = history.record(wave, "amend", ["01"], "New scope", {"user": True})
        records = []
        for fd in pipes:
            assert select.select([fd], [], [], 4)[0], "detached handler did not deliver an event"
            records.append(json.loads(os.read(fd, 4096)))

    events = store.read_jsonl(directory / "events.jsonl")
    assert records == [event for event in events if event["seq"] >= records[0]["seq"]]
    assert records[0]["data"]["id"] == change["id"]
    assert records[1]["guide"] == "01"
    assert json.loads((repo / "behind.json").read_text()) == records[1]
    log = (directory / "local/handlers.log").read_text()
    assert f"change:{repo}|change.recorded|" in log
    assert f"behind:{repo}|guide.behind|01" in log
    assert {"change.recorded", "guide.behind"} <= {notice.split()[1] for notice in fake_frontend()["status"]}


@pytest.fixture
def notice_manager(wave, ready_chat):
    path = store.wavedev_dir(wave) / "config.toml"
    base = path.read_text()

    def configure(*patterns, enabled=True, prompt_handler=False):
        body = f"\n[notify]\nmanager = {str(enabled).lower()}\nevents = {json.dumps(patterns)}\n"
        if prompt_handler:
            body += '\n[[on]]\nevent = "chat.prompt"\nrun = "cat > notice.fifo"\n'
        path.write_text(base + body)

    configure(enabled=False)
    cid = chats.start_chat(wave, "manager")["id"]
    env = ready_chat(cid)
    chats.hook("fake", "chat.idle", "{}", env)
    configure("guide.done", "trigger.*")
    return cid, env, configure


@pytest.fixture
def prompt_fifo(wave):
    path = wave.parent / "repo" / "notice.fifo"
    os.mkfifo(path)
    fd = os.open(path, os.O_RDWR | os.O_NONBLOCK)
    try:
        yield fd
    finally:
        os.close(fd)


def _prompt(fd):
    assert select.select([fd], [], [], 8)[0], "detached manager did not submit a prompt"
    return json.loads(os.read(fd, 4096))


def _ignore_enter(wave, cid, count):
    frontend = chats._frontend(wave, config.resolve(wave), chats._local(wave, cid))
    with frontend.state() as data:
        data["panes"][chats.handle(wave, cid)]["ignore_enter"] = count


def _trigger_burst(wave, trigger_id):
    with store.lock(wave):
        return [events._record(wave, name, "01", None, {"id": trigger_id})
                for name in ("trigger.fired", "trigger.failed")]


def test_manager_confirms_burst_and_defers_for_pending_form(
    wave, notice_manager, fake_frontend, prompt_fifo,
):
    cid, env, configure = notice_manager
    configure("guide.done", "trigger.*", "chat.pr*", prompt_handler=True)
    handle = chats.handle(wave, cid)
    _ignore_enter(wave, cid, 1)
    (wave / "01_task.md").touch()
    claimed = "abc1234" + "0" * 33
    with store.lock(wave):
        events._record(wave, "guide.done", "01", None, {"head": claimed, "auto_claimed": [claimed]})
        events._record(wave, "trigger.fired", "01", None, {"id": 5})
        failed = events._record(wave, "trigger.failed", "01", None, {"id": 5})

    receipt = _prompt(prompt_fifo)
    with chats._delivery_lock(wave, cid):
        assert receipt["chat"] == cid and receipt["seq"] > failed["seq"]
        assert chats._local(wave, cid)["notified_seq"] == failed["seq"]
    text = (f"[wavedev] guide.done 01 {wave / 'reports/01.md'} auto-claimed abc1234\n"
            "[wavedev] trigger.fired 5\n[wavedev] trigger.failed 5")
    first = fake_frontend()["panes"][handle]
    assert first["typed"] == first["submitted"] == [text]
    assert first["keys"] == ["Enter", "Enter"]

    chats.hook("fake", "chat.waiting", '{"kind":"form","question":"Which?"}', env)
    assert chats.read(wave, cid)["question"]["kind"] == "form"
    _, deferred_tail = _trigger_burst(wave, 6)
    assert fake_frontend()["panes"][handle] == first
    assert chats._local(wave, cid)["notified_seq"] == failed["seq"]
    assert chats.read(wave, cid)["question"]["kind"] == "form"

    chats.hook("fake", "chat.idle", "{}", env)  # No matching filter; idle itself wakes delivery.
    receipt = _prompt(prompt_fifo)
    with chats._delivery_lock(wave, cid):
        pane = fake_frontend()["panes"][handle]
        assert receipt["chat"] == cid and receipt["seq"] > deferred_tail["seq"]
        assert chats._local(wave, cid)["notified_seq"] == receipt["seq"] - 1
    assert pane["typed"] == pane["submitted"] == [text, "[wavedev] trigger.fired 6\n[wavedev] trigger.failed 6"]
    assert pane["keys"] == ["Enter", "Enter", "Enter"]
    assert not any(event["name"] == "message.sent" for event in store.read_jsonl(wave / ".wavedev/events.jsonl"))


@pytest.mark.parametrize(("hook", "payload"), [
    ("plan.proposed", {"plan": "Approve the plan?"}),
    ("chat.waiting", {"kind": "permission", "question": "Allow this?"}),
])
def test_manager_notice_never_interacts_with_waiting_plan_or_permission(
    wave, notice_manager, fake_frontend, hook, payload,
):
    cid, env, configure = notice_manager
    configure("trigger.*", enabled=False)
    cursor = chats._local(wave, cid)["notified_seq"]
    chats.hook("fake", hook, json.dumps(payload), env)
    first, _ = _trigger_burst(wave, 7)
    configure("trigger.*")
    events.drain_manager_notices(wave, first["seq"])
    pane = fake_frontend()["panes"][chats.handle(wave, cid)]
    assert pane["typed"] == pane["keys"] == []
    assert chats._local(wave, cid)["notified_seq"] == cursor


def test_manager_advances_uncertain_batch_without_repasting(wave, notice_manager, fake_frontend, monkeypatch):
    cid, env, configure = notice_manager
    configure("trigger.*", enabled=False)
    monkeypatch.setattr(chats, "_SUBMIT_WAITS", (0, 0, 0))
    _ignore_enter(wave, cid, 3)
    first, last = _trigger_burst(wave, 8)
    configure("trigger.*")
    events.drain_manager_notices(wave, first["seq"])
    pane = fake_frontend()["panes"][chats.handle(wave, cid)]
    assert pane["typed"] == ["[wavedev] trigger.fired 8\n[wavedev] trigger.failed 8"]
    assert pane.get("submitted", []) == [] and pane["keys"] == ["Enter"] * 3
    assert chats._local(wave, cid)["notified_seq"] == last["seq"]
    log = (wave / ".wavedev/local/handlers.log").read_text()
    assert f"uncertain delivery for event seqs {first['seq']}, {last['seq']}" in log
    assert "wavedev peek manager" in log

    chats.hook("fake", "chat.idle", "{}", env)
    assert fake_frontend()["panes"][chats.handle(wave, cid)] == pane


def test_manager_rescans_when_wakes_arrive_while_send_is_locked(wave, notice_manager, fake_frontend):
    cid, _, configure = notice_manager
    configure("trigger.*", enabled=False)
    first = events.emit(wave, "trigger.fired", "01", data={"id": 9})
    frontend = chats._frontend(wave, config.resolve(wave), chats._local(wave, cid))
    with frontend.state() as data:
        data["panes"][chats.handle(wave, cid)]["after_submit"] = [
            ("trigger.failed", {"id": 9}), ("chat.idle", {}),
        ]
    configure("trigger.*", "chat.id*", "chat.pr*")
    events.drain_manager_notices(wave, first["seq"])
    pane = fake_frontend()["panes"][chats.handle(wave, cid)]
    assert pane["typed"] == pane["submitted"] == ["[wavedev] trigger.fired 9", "[wavedev] trigger.failed 9"]
    assert pane["keys"] == ["Enter", "Enter"]
    latest = store.last_jsonl(wave / ".wavedev/events.jsonl")
    assert latest["name"] == "chat.prompt" and chats._local(wave, cid)["notified_seq"] == latest["seq"] - 1


def test_manager_upgrade_delivers_first_new_event_without_replay(wave, notice_manager, fake_frontend, prompt_fifo):
    cid, _, configure = notice_manager
    configure("trigger.*", enabled=False)
    _trigger_burst(wave, 10)
    path = wave / ".wavedev/local/handles.json"
    with store.lock(wave):
        handles = store.read_json(path)
        del handles[cid]["notified_seq"]
        store.write_json(path, handles)

    # Events recorded with notifications disabled must not initialize a missing cursor.
    _trigger_burst(wave, 99)
    assert "notified_seq" not in chats._local(wave, cid)
    configure("trigger.*", prompt_handler=True)
    new = events.emit(wave, "trigger.fired", "01", data={"id": 11})
    assert _prompt(prompt_fifo)["chat"] == cid
    with chats._delivery_lock(wave, cid):
        assert chats._local(wave, cid)["notified_seq"] == new["seq"]
    pane = fake_frontend()["panes"][chats.handle(wave, cid)]
    assert pane["submitted"] == ["[wavedev] trigger.fired 11"]


def test_disabling_manager_notices_leaves_frontend_status_enabled(wave, notice_manager, fake_frontend):
    cid, _, configure = notice_manager
    configure("trigger.*", enabled=False)
    cursor = chats._local(wave, cid)["notified_seq"]
    first, _ = _trigger_burst(wave, 12)
    events.drain_manager_notices(wave, first["seq"])
    data = fake_frontend()
    assert data["status"][-2:] == ["[wavedev] trigger.fired 12", "[wavedev] trigger.failed 12"]
    assert data["panes"][chats.handle(wave, cid)]["typed"] == []
    assert chats._local(wave, cid)["notified_seq"] == cursor
