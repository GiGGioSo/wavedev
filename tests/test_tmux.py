import shutil
import subprocess
from tempfile import TemporaryDirectory

import pytest

from wavedev.adapters.frontend import tmux
from wavedev.core import WavedevError, chats, events


@pytest.fixture
def server(tmp_path, monkeypatch):
    if not shutil.which("tmux"):
        pytest.skip("tmux is not installed")
    monkeypatch.delenv("TMUX", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    # pytest's full tmp_path can exceed the Unix socket path limit on macOS.
    with TemporaryDirectory(dir="/tmp") as short:
        monkeypatch.setenv("TMUX_TMPDIR", short)
        try:
            yield tmp_path
        finally:
            subprocess.run(["tmux", "kill-server"], capture_output=True)


def _wait(channel):
    subprocess.run(["tmux", "wait-for", channel], check=True, timeout=5)


def test_layout(server):
    handles = [tmux.open("wave", str(i), str(i), ["cat"], server) for i in range(3)]
    tmux.open("unrelated", "other", "other", ["cat"], server)

    def positions():
        return [
            subprocess.check_output(
                ["tmux", "display-message", "-p", "-t", handle.partition(":")[0],
                 "#{window_id} #{pane_left} #{pane_top}"], text=True
            ).split()
            for handle in handles
        ]

    tmux.layout("side", handles)
    windows, left, top = zip(*positions(), strict=True)
    assert len(set(windows)) == len(set(top)) == 1
    assert int(left[0]) < int(left[1]) < int(left[2])
    tmux.layout("stack", handles)
    windows, left, top = zip(*positions(), strict=True)
    assert len(set(windows)) == len(set(left)) == 1
    assert int(top[0]) < int(top[1]) < int(top[2])
    tmux.layout("tabs", handles)
    assert len({window for window, _, _ in positions()}) == 3
    windows = subprocess.check_output(["tmux", "list-windows", "-t", "wave", "-F", "#{window_name}"], text=True)
    assert sorted(windows.split()) == ["0", "1", "2"]
    assert all(tmux.alive(handle) for handle in handles)


def test_current_session_and_focus(server):
    tmux.open("wave", "first", "first", ["cat"], server)
    script = 'printf "%s\\n" "$TMUX" "$TMUX_PANE" > identity; tmux wait-for -S ready; exec cat'
    handle = tmux.open("wave", "second", "second", ["sh", "-c", script], server)
    _wait("ready")
    socket, pane = (server / "identity").read_text().splitlines()
    assert tmux.current_session({"TMUX": socket, "TMUX_PANE": pane}) == "wave"
    tmux.focus(handle)
    active = subprocess.check_output(["tmux", "display-message", "-p", "-t", "wave:", "#{pane_id}"], text=True)
    assert active.strip() == pane
    tmux.close(handle)
    with pytest.raises(WavedevError):
        tmux.focus(handle)


def test_failed_open_preserves_callers_pane_ownership(server, wave, monkeypatch):
    monkeypatch.setenv("WAVEDEV_FRONTEND", "tmux")
    chats.adopt(wave, ("fake", "existing"))
    target = tmux.open("wave", "planner", "planner", ["cat"], server)
    events.set_handle(wave, "planner", handle=target, frontend="tmux")
    script = 'echo "$TMUX" > socket; tmux wait-for -S ready; exec cat'
    caller = tmux.open("wave", "other", "other", ["sh", "-c", script], server)
    _wait("ready")
    monkeypatch.setenv("TMUX", (server / "socket").read_text().strip())
    monkeypatch.setenv("TMUX_PANE", caller.partition(":")[0])
    with pytest.raises(WavedevError, match="already open"):
        chats.open_argv(wave, "planner")
    assert tmux.alive(caller) and tmux.alive(target)


def test_panes(server):
    script = "stty -echo; printf 'ready\\n'; tmux wait-for -S ready; cat > input; tmux wait-for -S saved; exec cat"
    pane = tmux.open("wave", "01-a", "plan:01", ["sh", "-c", script], server)
    _wait("ready")
    assert tmux.alive(pane)
    assert "ready" in tmux.capture(pane, 10).split()
    second = tmux.open("wave", "manager", "manager", ["cat"], server)
    assert second != pane and tmux.alive(second)
    tmux.status("wave", "worker idle")
    assert subprocess.check_output(["tmux", "show-options", "-qv", "-t", "wave", "status-right"], text=True).strip() == "worker idle"

    tmux.type_text(pane, "first\nsecond", submit=False)
    tmux.type_text(pane, " line")
    tmux.keys(pane, "C-d")
    _wait("saved")
    assert (server / "input").read_bytes() == b"first\nsecond line\n"

    assert tmux.respawn(pane, ["sh", "-c", "echo restarted; tmux wait-for -S respawned; exec cat"], server) == pane
    _wait("respawned")
    assert "restarted" in tmux.capture(pane, 10).split()
    tmux.close(pane)
    assert not tmux.alive(pane) and tmux.alive(second)
    tmux.close(second)
    tmux.status("wave", "no session")

    # After a server restart pane ids are reused; an unrelated pane must not count as the chat's.
    subprocess.run(["tmux", "kill-server"], capture_output=True)
    subprocess.run(["tmux", "new-session", "-d", "cat"], check=True)
    assert not tmux.alive(pane)
    with pytest.raises(WavedevError):
        tmux.type_text(pane, "rm -rf ~")
