import os
import signal
import subprocess

from wavedev.core import WavedevError

NAME = "none"
CAPS = set()


def open(session, chat_id, label, argv, cwd):
    return None


def _start(pid):
    if pid < 1:
        return None
    result = subprocess.run(["ps", "-o", "lstart=", "-p", str(pid)], text=True, capture_output=True,
                            env=os.environ | {"LC_ALL": "C", "TZ": "UTC"})
    return result.stdout.strip() if result.returncode == 0 else None


def own_handle(env, pid):
    start = _start(pid)
    return f"pid:{pid}:{start}" if start else None


def _pid(handle):
    prefix, _, rest = handle.partition(":")
    number, _, start = rest.partition(":")
    if prefix != "pid" or not number.isascii() or not number.isdecimal() or int(number) < 1:
        raise WavedevError(f"invalid process handle: {handle}")
    pid = int(number)
    return pid if start and _start(pid) == start else None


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
