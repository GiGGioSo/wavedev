import os
import subprocess
from collections.abc import Mapping
from pathlib import Path
from uuid import uuid4

from wavedev.core import WavedevError

NAME = "tmux"
CAPS = {"type", "respawn", "status", "layout", "focus"}


def _run(*args, text=None, check=True, env=None):
    result = subprocess.run(["tmux", *args], input=text, text=True, capture_output=True, env=env)
    if check and result.returncode:
        raise WavedevError(f"tmux {args[0]}: {result.stderr.strip()}")
    return result


def _owner(handle: str) -> tuple[str, str]:
    """Pane id and its liveness; pane ids are reused after a server restart, so check the stamped token."""
    pane, _, token = handle.partition(":")
    result = _run("display-message", "-p", "-t", pane, "#{pane_dead} #{@wavedev}", check=False)
    owned = result.returncode == 0 and result.stdout.split()[1:] == [token]
    return pane, result.stdout.split()[0] if owned else ""


def _pane(handle: str) -> str:
    pane, dead = _owner(handle)
    if not dead:
        raise WavedevError(f"tmux pane {pane} is not this chat's pane")
    return pane


def open(session: str, chat_id: str, label: str, argv: list[str], cwd: Path) -> str:
    target = f"={session}:"
    if _run("has-session", "-t", target, check=False).returncode == 0:
        cmd = ["new-window", "-d", "-t", target]
    else:
        cmd = ["new-session", "-d", "-s", session]
    pane = _run(*cmd, "-n", label, "-c", cwd, "-P", "-F", "#{pane_id}", "--", *argv).stdout.strip()
    _run("set-option", "-p", "-t", pane, "@wavedev-label", label)
    return _stamp(pane)


def same_pane(handle: str, env: Mapping) -> bool:
    return bool(env.get("TMUX") and env.get("TMUX_PANE") and env["TMUX_PANE"] == handle.partition(":")[0])


def own_handle(env, pid):
    pane = env.get("TMUX_PANE")
    return _stamp(pane) if pane and env.get("TMUX") else None


def current_session(env: Mapping) -> str | None:
    if not env.get("TMUX") or not env.get("TMUX_PANE"):
        return None
    result = _run(
        "display-message", "-p", "-t", env["TMUX_PANE"], "#{session_name}", check=False, env=os.environ | dict(env)
    )
    if result.returncode:
        return None
    return result.stdout.strip() or None


def _stamp(pane):
    token = uuid4().hex
    _run("set-option", "-p", "-t", pane, "@wavedev", token)
    return f"{pane}:{token}"


def respawn(handle: str, argv: list[str], cwd: Path) -> str:
    _run("respawn-pane", "-k", "-t", _pane(handle), "-c", cwd, "--", *argv)
    return handle


def alive(handle: str) -> bool:
    return _owner(handle)[1] == "0"


def type_text(handle: str, text: str, submit: bool = True) -> None:
    pane = _pane(handle)
    # Buffers are server-wide; simultaneous sends must never paste each other's text.
    buffer = f"wavedev-{uuid4().hex}"
    _run("load-buffer", "-b", buffer, "-", ";", "paste-buffer", "-p", "-d", "-b", buffer,
         "-t", pane, *([";", "send-keys", "-t", pane, "Enter"] if submit else []), text=text)


def keys(handle: str, *keys: str) -> None:
    _run("send-keys", "-t", _pane(handle), "--", *keys)


def capture(handle: str, lines: int) -> str:
    # -S -N returns N scrollback lines plus the whole visible pane; keep only the last N.
    output = _run("capture-pane", "-p", "-J", "-S", f"-{lines}", "-t", _pane(handle)).stdout
    return "\n".join(output.rstrip().splitlines()[-lines:])


def focus(handle: str) -> None:
    pane = _pane(handle)
    _run("select-window", "-t", pane)
    _run("select-pane", "-t", pane)
    if os.environ.get("TMUX"):
        _run("switch-client", "-t", pane, check=False)


def layout(mode: str, handles: list[str]) -> None:
    panes = [_pane(handle) for handle in handles]
    if mode == "tabs":
        for pane in panes:
            session, count, *label = _run(
                "display-message", "-p", "-t", pane, "#{session_id} #{window_panes} #{@wavedev-label}"
            ).stdout.strip().split(maxsplit=2)
            # Joined windows keep the anchor's name and broken-out ones take the program's: restore labels.
            if int(count) > 1:
                _run("break-pane", "-d", "-s", pane, "-t", f"{session}:", *(["-n", label[0]] if label else []))
            elif label:
                _run("rename-window", "-t", pane, label[0])
        return

    anchor = panes[0]
    window = _run("display-message", "-p", "-t", anchor, "#{window_id}").stdout
    # Each join inserts immediately after the anchor.
    for pane in reversed(panes[1:]):
        if _run("display-message", "-p", "-t", pane, "#{window_id}").stdout != window:
            # Don't halve the anchor on every join before the final resize.
            _run("join-pane", "-d", "-h", "-l", "1", "-s", pane, "-t", anchor)
    preset = {"side": "even-horizontal", "stack": "even-vertical", "tiled": "tiled"}
    _run("select-layout", "-t", anchor, preset[mode])


def close(handle: str) -> None:
    _run("kill-pane", "-t", _pane(handle))


def status(session: str, text: str) -> None:
    target = f"={session}:"
    if _run("has-session", "-t", target, check=False).returncode == 0:
        _run("set-option", "-t", target, "status-right", text.replace("#", "##"))
