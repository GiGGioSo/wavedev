import json
import os
import subprocess
from collections.abc import Mapping
from pathlib import Path
from uuid import uuid4

from wavedev.core import WavedevError

NAME = "tern"
CAPS = {"type", "respawn", "layout", "focus"}
_MARKER = "env WAVEDEV_TERN_BLOCK="


def _run(command, *args, env=None):
    result = subprocess.run(["tern", command, "--json", *args], env=env, text=True, capture_output=True)
    if result.returncode:
        raise WavedevError(result.stderr.strip())
    return json.loads(result.stdout)


def _socket_stamp(path):
    stat = os.stat(path)
    return f"{stat.st_dev}:{stat.st_ino}:{stat.st_ctime_ns}"


def _lookup(handle):
    pane, token, socket = json.loads(handle)
    # The CLI defaults to the caller's window, not necessarily the block's window.
    env = os.environ | {"TERN_PANE": pane}
    if socket:
        # Adopted panes have no launch marker. Their ids belong to this daemon instance only.
        try:
            if _socket_stamp(socket) != token:
                return None
        except FileNotFoundError:
            return None
        env.update(TERN_DAEMON_SOCKET=socket, TERN_PANE_SOCKET=socket)
    for session in _run("ls", env=env)["sessions"]:
        for tab in session["tabs"]:
            for block in tab["blocks"]:
                if str(block["id"]) == pane and (socket or (block["command"] or "").startswith(f"{_MARKER}{token} ")):
                    return pane, session, tab, block, env
    return None


def _owned(handle):
    block = _lookup(handle)
    if block is None:
        raise WavedevError("Tern block no longer belongs to this chat")
    return block


def _new(kind, target, label, argv, cwd, env=None):
    token = uuid4().hex
    result = _run("new", kind, target, "--cwd", cwd, "--keep-open", "--", "env", f"WAVEDEV_TERN_BLOCK={token}", *argv, env=env)
    pane = str(result["block"])
    try:
        _run("rename", pane, label, env=env)
    except WavedevError:
        _run("close", pane, env=env)
        raise
    return json.dumps([pane, token, None])


def open(session: str, chat_id: str, label: str, argv: list[str], cwd: Path) -> str:
    for item in _run("ls")["sessions"]:
        if item["name"] == session:
            return _new("tab", str(item["id"]), label, argv, cwd)
    return _new("session", session, label, argv, cwd)


def respawn(handle: str, argv: list[str], cwd: Path) -> str:
    _, session, tab, _, env = _owned(handle)
    new = _new("tab", str(session["id"]), tab["name"] or session["name"], argv, cwd, env)
    try:
        close(handle)
    except WavedevError:
        close(new)
        raise
    return new


def alive(handle: str) -> bool:
    try:
        found = _lookup(handle)
    except (WavedevError, FileNotFoundError):
        return False
    return bool(found and found[3]["live"] and found[3]["exited"] is None)


def type_text(handle: str, text: str, submit: bool = True) -> None:
    pane, _, _, _, env = _owned(handle)
    # The separator also protects literal paste content such as '--json' and '--window'.
    _run("send", pane, "paste", "--", text, env=env)
    if submit:
        _run("send", pane, "keys", "Enter", env=env)


def keys(handle: str, *keys: str) -> None:
    pane, _, _, _, env = _owned(handle)
    _run("send", pane, "keys", *("Ctrl+" + k[2:] if k.startswith("C-") else k for k in keys), env=env)


def capture(handle: str, lines: int) -> str:
    pane, _, _, _, env = _owned(handle)
    text = _run("capture", pane, "--scrollback", "--surfaces", env=env)["text"]
    return "\n".join(text.rstrip("\n").splitlines()[-lines:]) if lines > 0 else ""


def focus(handle: str) -> None:
    pane, _, _, _, env = _owned(handle)
    _run("focus", pane, env=env)


def layout(mode: str, handles: list[str]) -> None:
    if mode == "tabs":
        for handle in handles:
            # Re-list per block: earlier moves change tab membership.
            pane, _, tab, _, env = _owned(handle)
            if len(tab["blocks"]) > 1:
                _run("move", pane, "new-tab", env=env)
        return
    blocks = [_owned(handle) for handle in handles]
    for i in range(1, len(blocks)):
        pane, _, _, _, env = blocks[i]
        if mode == "tiled" and i > 1:
            _run("move", pane, "below", blocks[i - 2][0], env=env)
        else:
            direction = "below" if mode == "stack" else "right-of"
            _run("move", pane, direction, blocks[i - 1][0], env=env)


def close(handle: str) -> None:
    pane, _, _, _, env = _owned(handle)
    _run("close", pane, env=env)


def same_pane(handle: str, env: Mapping) -> bool:
    try:
        pane, token, socket = json.loads(handle)
    except (ValueError, TypeError):
        return False
    return env.get("TERN_PANE") == pane and (
        env.get("TERN_PANE_SOCKET") == socket if socket else env.get("WAVEDEV_TERN_BLOCK") == token
    )


def _candidates(env):
    pane = env.get("TERN_PANE", "")
    if not pane.isascii() or not pane.isdigit():
        return
    if token := env.get("WAVEDEV_TERN_BLOCK"):
        yield json.dumps([pane, token, None])
    if socket := env.get("TERN_PANE_SOCKET"):
        try:
            yield json.dumps([pane, _socket_stamp(socket), socket])
        except FileNotFoundError:
            return


def own_handle(env: Mapping, pid: int) -> str | None:
    return next((handle for handle in _candidates(env) if alive(handle)), None)


def current_session(env: Mapping) -> str | None:
    handle = next(_candidates(env), None)
    if not handle:
        return None
    try:
        found = _lookup(handle)
    except (WavedevError, FileNotFoundError):
        return None
    if not found or not found[3]["live"] or found[3]["exited"] is not None:
        return None
    return found[1].get("name") or None
