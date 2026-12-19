"""Run handler and trigger commands outside the emitting process and wave lock."""

import json
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryFile

from . import git, store


def spawn(wave: Path, event: dict, *, run: list[str] | None = None, sh: str | None = None,
          trigger: int | None = None, caller: str | None = None):
    if (run is None) == (sh is None):
        raise ValueError("runner needs exactly one of run or sh")
    repo = git.repo(wave)
    env = os.environ | {"WAVEDEV_WAVE": str(wave.resolve()), "WAVEDEV_REPO": str(repo),
                        "WAVEDEV_EVENT": event["name"], "WAVEDEV_GUIDE": event["guide"] or ""}
    env.pop("WAVEDEV_CHAT", None)
    env.pop("WAVEDEV_EVENT_CHAT", None)
    if event["chat"] is not None:
        env["WAVEDEV_EVENT_CHAT"] = event["chat"]
    if run is not None and caller is not None:
        env["WAVEDEV_CHAT"] = caller
    argv = ([sys.executable, "-P", "-m", "wavedev", "--wave", env["WAVEDEV_WAVE"], *run]
            if run is not None else ["/bin/sh", "-c", sh or ""])
    log = store.wavedev_dir(wave) / "local" / ("handlers.log" if trigger is None else "triggers.log")
    if trigger is not None:
        argv = [sys.executable, "-P", "-m", "wavedev.core.runner", str(trigger), *argv]
    with TemporaryFile() as stdin, log.open("ab") as output:
        stdin.write((json.dumps(event) + "\n").encode("utf-8"))
        stdin.seek(0)
        subprocess.Popen(argv, cwd=repo, env=env, stdin=stdin, stdout=output, stderr=output,
                         start_new_session=True)


def wake_manager_notices(wave: Path, wake_seq: int):
    wave = wave.resolve()
    repo = git.repo(wave)
    env = os.environ | {"WAVEDEV_WAVE": str(wave), "WAVEDEV_REPO": str(repo)}
    for key in ("WAVEDEV_CHAT", "WAVEDEV_LAUNCH", "WAVEDEV_EVENT", "WAVEDEV_EVENT_CHAT", "WAVEDEV_GUIDE"):
        env.pop(key, None)
    argv = [sys.executable, "-P", "-m", "wavedev.core.runner", "--manager-notices", str(wave), str(wake_seq)]
    with (store.wavedev_dir(wave) / "local/handlers.log").open("ab") as output:
        return subprocess.Popen(argv, cwd=repo, env=env, stdin=subprocess.DEVNULL,
                                stdout=output, stderr=output, start_new_session=True)


def _wait():
    from . import events

    trigger = int(sys.argv[1])
    try:
        code = subprocess.run(sys.argv[2:], check=False).returncode
        if not code:
            return
        detail = {"returncode": code}
    except (OSError, ValueError) as exc:
        detail = {"error": str(exc)}
    print(f"trigger {trigger} failed: {detail}", file=sys.stderr)
    events.emit(Path(os.environ["WAVEDEV_WAVE"]), "trigger.failed",
                os.environ.get("WAVEDEV_GUIDE") or None, os.environ.get("WAVEDEV_EVENT_CHAT"),
                {"id": trigger} | detail)


if __name__ == "__main__":
    if sys.argv[1] == "--manager-notices":
        from . import events

        events.drain_manager_notices(Path(sys.argv[2]), int(sys.argv[3]))
    else:
        _wait()
