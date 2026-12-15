import os
import signal

from wavedev.core import WavedevError
from wavedev.core.chats import _pid_start

NAME = "none"
CAPS = set()


def open(session, chat_id, label, argv, cwd):
    return None


def same_pane(handle, env) -> bool:
    return False


def own_handle(env, pid):
    start = _pid_start(pid)
    return f"pid:{pid}:{start}" if start else None


def current_session(env) -> None:
    return None


def _pid(handle):
    prefix, _, rest = handle.partition(":")
    number, _, start = rest.partition(":")
    if prefix != "pid" or not number.isascii() or not number.isdecimal() or int(number) < 1:
        raise WavedevError(f"invalid process handle: {handle}")
    pid = int(number)
    return pid if start and _pid_start(pid) == start else None


def alive(handle):
    return _pid(handle) is not None


def close(handle):
    if (pid := _pid(handle)) is not None:
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            pass


def capture(handle, lines):
    raise WavedevError("this terminal has no screen capture")
