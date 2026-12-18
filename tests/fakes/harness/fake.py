import sys
from pathlib import Path

from wavedev.core.chats import Launch

NAME = "fake"
CAPS = {"preset_session", "ask", "revise_plan"}


def launch(chat, mode, prompt):
    if mode == "ask":
        script = """
import fcntl, json, os, sys
from pathlib import Path
session_file, model, wave, prompt = sys.argv[1:]
with open(Path(wave) / ".wavedev/local/wave.lock", "a") as lock:
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        unlocked = True
    except BlockingIOError:
        unlocked = False
if "FAIL_ASK" in prompt:
    print("fork failed", file=sys.stderr)
    sys.exit(3)
if "EMPTY_ASK" not in prompt:
    print(json.dumps(dict(session=Path(session_file).read_text(), model=model, prompt=prompt,
                          cwd=os.getcwd(), profile_env=os.getenv("PROFILE_ENV"),
                          wave_env=[k for k in os.environ if k.startswith("WAVEDEV_")], unlocked=unlocked)))
"""
        return Launch([sys.executable, "-P", "-c", script, "{files}/session", chat.model, str(chat.wave), prompt],
                      env={"WAVEDEV_ARGV": "forbidden"}, files={"session": chat.session})
    return Launch(["fake-agent", mode, chat.id] + (["--prompt", prompt] if prompt else []))


def translate(native, payload, chat):
    return [{"name": native, "data": payload}]


def dismiss_keys():
    return ["Escape"]


def own_session(env):
    return env.get("FAKE_SESSION")


def transcript(chat, transcript_path):
    return Path(transcript_path) if transcript_path else None
