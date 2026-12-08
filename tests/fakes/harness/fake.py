from pathlib import Path

from wavedev.core.chats import Launch

NAME = "fake"
CAPS = {"preset_session"}


def launch(chat, mode, prompt):
    return Launch(["fake-agent", mode, chat.id] + (["--prompt", prompt] if prompt else []))


def translate(native, payload, chat):
    return [{"name": native, "data": payload}]


def dismiss_keys():
    return ["Escape"]


def own_session(env):
    return env.get("FAKE_SESSION")


def transcript(chat, transcript_path):
    return Path(transcript_path) if transcript_path else None
