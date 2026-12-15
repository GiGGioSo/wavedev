import json
import os
from contextlib import contextmanager
from pathlib import Path

from wavedev.core import WavedevError

NAME = "fake"
CAPS = {"type", "respawn", "status", "layout", "focus"}


@contextmanager
def state():
    path = Path(os.environ["FAKE_FRONTEND"])
    data = json.loads(path.read_text()) if path.exists() else {"panes": {}, "status": []}
    yield data
    path.write_text(json.dumps(data))


def open(session, chat_id, label, argv, cwd):
    with state() as data:
        handle = f"fake:{len(data['panes']) + 1}"
        data["panes"][handle] = dict(session=session, chat=chat_id, label=label, argv=argv,
                                     cwd=str(cwd), alive=True, typed=[], keys=[], screen="")
    return handle


def respawn(handle, argv, cwd):
    with state() as data:
        data["panes"][handle].update(argv=argv, cwd=str(cwd), alive=True)
    return handle


def alive(handle):
    with state() as data:
        return data["panes"].get(handle, {}).get("alive", False)


def type_text(handle, text, submit=True):
    with state() as data:
        data["panes"][handle]["typed"].append(text)


def keys(handle, *keys):
    with state() as data:
        data["panes"][handle]["keys"].extend(keys)


def capture(handle, lines):
    with state() as data:
        return "\n".join(data["panes"][handle]["screen"].splitlines()[-lines:])


def close(handle):
    with state() as data:
        data["panes"][handle]["alive"] = False


def focus(handle):
    with state() as data:
        if not data["panes"].get(handle, {}).get("alive"):
            raise WavedevError(f"pane {handle} is not alive")
        data.setdefault("focused", []).append(handle)


def layout(mode, handles):
    with state() as data:
        data.setdefault("layouts", []).append({"mode": mode, "handles": handles})


def status(session, text):
    with state() as data:
        data["status"].append(text)


def same_pane(handle, env):
    return bool(env.get("FAKE_PANE")) and env.get("FAKE_PANE") == handle


def own_handle(env, pid):
    return env.get("FAKE_PANE")


def current_session(env):
    return env.get("FAKE_SESSION_NAME") or None
