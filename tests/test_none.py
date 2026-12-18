import os
import signal
import subprocess
import sys
from pathlib import Path

import pytest

from wavedev import cli
from wavedev.adapters.frontend import none
from wavedev.core import WavedevError, chats, events


def test_manual_worker_run_and_resume(wave, monkeypatch, capsys):
    monkeypatch.setenv("WAVEDEV_FRONTEND", "none")
    (wave / "01_task.md").touch()
    assert cli.main(["start", "1", "--wave", str(wave)]) == 0
    assert "wavedev open 01-a" in capsys.readouterr().out
    assert chats.handle(wave, "01-a") is None
    assert chats.reopen(wave, "01-a") == "wavedev open 01-a"
    with pytest.raises(WavedevError, match="open it first"):
        chats.send(wave, "1", "hello", by=None)
    script = Path(chats.open_argv(wave, "1")[1])
    assert "start 01-a --prompt" in script.read_text()
    assert chats.handle(wave, "01-a") == none.own_handle({}, os.getpid())
    with pytest.raises(WavedevError):
        chats.open_argv(wave, "1")
    with pytest.raises(WavedevError, match="type it in its terminal"):
        chats.send(wave, "1", "hello", by=None)
    with pytest.raises(WavedevError):
        chats.peek(wave, "1")
    events.emit(wave, "chat.started", "01", "01-a", {"session": "s"})
    events.emit(wave, "chat.ended", "01", "01-a")
    assert Path(chats.open_argv(wave, "1")[1]) == script
    assert "resume 01-a" in script.read_text() and "--prompt" not in script.read_text()


@pytest.mark.parametrize("hangup", [False, True])
def test_plan_runs_in_calling_terminal(wave, monkeypatch, hangup):
    monkeypatch.setenv("WAVEDEV_FRONTEND", "none")
    harness = wave.parent / "fake-agent"
    harness.write_text('#!/bin/sh\ntrap \'echo terminated; exit\' TERM\nread -r word || exit 1\n'
                       'printf "%s %s %s\\n" "$1" "$2" "$word"\nread -r word\n')
    harness.chmod(0o700)
    monkeypatch.setenv("PATH", f"{harness.parent}:{os.environ['PATH']}")
    with subprocess.Popen([sys.executable, "-m", "wavedev", "plan", str(wave)], stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, text=True) as proc:
        try:
            proc.stdin.write("interactive\n")
            proc.stdin.flush()
            assert proc.stdout.readline().strip() == "wavedev open planner"
            assert proc.stdout.readline().strip() == "start planner interactive"
            if hangup:
                proc.send_signal(signal.SIGHUP)
            else:
                assert chats.prune(wave, ["planner"], by=None) == ["planner"]
            assert proc.wait(timeout=5) == 0
            assert proc.stdout.readline().strip() == "terminated"
        finally:
            proc.stdin.close()
            proc.kill()
    assert chats.read(wave, "planner")["status"] == "exited"


def test_terminal_close_signals_only_valid_pid():
    with subprocess.Popen(["cat"], stdin=subprocess.PIPE) as child:
        pane = none.own_handle({}, child.pid)
        assert none.alive(pane)
        stale = f"pid:{child.pid}:unrelated process"
        assert not none.alive(stale)
        none.close(stale)
        assert child.poll() is None
        with pytest.raises(WavedevError):
            none.close("pid:0")
        none.close(pane)
        assert child.wait(timeout=3) < 0 and not none.alive(pane)


def test_manual_worker_must_close_before_explicit_handoff(wave, monkeypatch):
    monkeypatch.setenv("WAVEDEV_FRONTEND", "none")
    (wave / "01_task.md").write_text("---\nisolation: guide\n---\n")
    cid, = chats.start_guides(wave, ["1"], by=None)
    chats.open_argv(wave, cid)
    record = chats.read(wave, cid)
    cwd = wave.parent / "repo/.wavedev-worktrees/wave/01"
    assert record["cwd"] == str(cwd)
    events.emit(wave, "chat.started", "01", cid, {"session": record["session"]})
    with pytest.raises(WavedevError, match="impl 01"):
        chats.impl(wave, "1", by=None)
    assert chats.read(wave, cid)["cwd"] == record["cwd"]
    events.emit(wave, "chat.ended", "01", cid)
    chats.impl(wave, "1", by=None)
    assert chats.read(wave, cid)["cwd"] == str(cwd)
    assert str(cwd) in Path(chats.open_argv(wave, cid)[1]).read_text()
