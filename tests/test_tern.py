import json
import os
import shutil
import subprocess
import time
from uuid import uuid4

import pytest

from wavedev.adapters.frontend import tern
from wavedev.core import WavedevError

_HOME = os.environ["HOME"]  # Tern's default daemon socket is relative to the real home.


@pytest.fixture
def session(monkeypatch):
    monkeypatch.setenv("HOME", _HOME)
    if not shutil.which("tern"):
        pytest.skip("tern is not installed")
    probe = subprocess.run(["tern", "ls", "--json"], text=True, capture_output=True)
    if probe.returncode and "no session daemon" in probe.stderr:
        pytest.skip("no Tern daemon reachable")
    probe.check_returncode()
    name = f"wavedev-test-{uuid4().hex}"
    try:
        yield name
    finally:
        subprocess.run(["tern", "kill", "session", name], capture_output=True)


def _screen(handle, marker):
    deadline = time.monotonic() + 5
    while marker not in tern.capture(handle, 20).splitlines():
        if time.monotonic() >= deadline:
            pytest.fail(f"Tern block did not print {marker!r}")


def test_adoption_rejects_selectors_and_replaced_daemons(tmp_path):
    assert tern.own_handle({"TERN_PANE": "@focused"}, 0) is None
    socket = tmp_path / "daemon.sock"
    socket.touch()
    handle = json.dumps(["3", tern._socket_stamp(socket), str(socket)])
    assert tern.same_pane(handle, {"TERN_PANE": "3", "TERN_PANE_SOCKET": str(socket)})
    assert not tern.same_pane(handle, {"TERN_PANE": "3", "TERN_PANE_SOCKET": "different"})
    launched = json.dumps(["3", "token", None])
    assert tern.same_pane(launched, {"TERN_PANE": "3", "WAVEDEV_TERN_BLOCK": "token"})
    assert not tern.same_pane(launched, {"TERN_PANE": "3", "WAVEDEV_TERN_BLOCK": "other"})
    socket.rename(tmp_path / "old.sock")
    socket.touch()
    assert not tern.alive(handle)
    with pytest.raises(WavedevError):
        tern.close(handle)


def test_layout(session, tmp_path):
    handles = [tern.open(session, str(i), str(i), ["cat"], tmp_path) for i in range(3)]
    ids = {json.loads(handle)[0] for handle in handles}

    def tabs():
        sessions = json.loads(subprocess.check_output(["tern", "ls", "--json"]))["sessions"]
        return next(item["tabs"] for item in sessions if item["name"] == session)

    for mode in ("tiled", "side", "stack"):
        tern.layout(mode, handles)
        assert [{str(block["id"]) for block in tab["blocks"]} for tab in tabs()] == [ids]
    tern.focus(handles[1])
    focused = [str(block["id"]) for block in tabs()[0]["blocks"] if block["focused"]]
    assert focused == [json.loads(handles[1])[0]]
    # The first listed block also leaves a shared tab.
    tern.layout("tabs", handles[1:] + handles[:1])
    separate = tabs()
    assert len(separate) == 3 and all(len(tab["blocks"]) == 1 for tab in separate)
    assert all(tern.alive(handle) for handle in handles)


def test_capture_includes_surface_text(session, tmp_path):
    script = r'''stty -echo
printf '\033_tsp;o;{"id":"test","mode":"flow"}\033\\'
printf '\033_tsp;f;{"sf":"test","s":1,"ops":[["add","main","test",null,{"id":"main","k":"el","p":{"tag":"p","text":"Surface-only output"}}]]}\033\\'
exec cat >/dev/null'''
    pane = tern.open(session, "01-a", "surface", ["sh", "-c", script], tmp_path)
    _screen(pane, "Surface-only output")


def test_tern_blocks(session, tmp_path):
    script = '''printf '%s\\n' "$TERN_PANE" "$TERN_PANE_SOCKET" "$WAVEDEV_TERN_BLOCK" > identity
stty -echo; echo ready
while IFS= read -r line; do printf '<%s>\\n' "$line"; done
echo EOF; exec cat'''
    pane = tern.open(session, "01-a", "plan:01", ["sh", "-c", script], tmp_path)
    _screen(pane, "ready")
    block, socket, token = (tmp_path / "identity").read_text().splitlines()
    env = {"TERN_PANE": block, "TERN_PANE_SOCKET": socket}
    assert tern.current_session(env) == session
    assert tern.own_handle(env | {"WAVEDEV_TERN_BLOCK": token}, 0) == pane
    adopted = tern.own_handle(env, 0)
    assert adopted and tern.alive(adopted)
    other = tern.open(session, "manager", "manager", ["cat"], tmp_path)

    tern.type_text(pane, "$(false)\nsecond", submit=False)
    tern.type_text(pane, " line")
    tern.type_text(pane, "--json")
    _screen(pane, "<--json>")
    assert tern.capture(pane, 3).splitlines() == ["<$(false)>", "<second line>", "<--json>"]
    tern.keys(pane, "C-d")
    _screen(pane, "EOF")

    new = tern.respawn(pane, ["sh", "-c", "echo restarted; exec cat"], tmp_path)
    _screen(new, "restarted")
    sessions = json.loads(subprocess.check_output(["tern", "ls", "--json"]))["sessions"]
    tabs = next(item["tabs"] for item in sessions if item["name"] == session)
    assert {tab["name"] for tab in tabs} == {"plan:01", "manager"}
    assert tern.alive(new) and not tern.alive(pane) and not tern.alive(adopted)
    with pytest.raises(WavedevError):
        tern.type_text(pane, "stale")
    tern.close(new)
    assert not tern.alive(new) and tern.alive(other)
    with pytest.raises(WavedevError):
        tern.focus(new)
