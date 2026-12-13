import json
import os
import select
from contextlib import ExitStack

from wavedev.core import chats, history, store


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
