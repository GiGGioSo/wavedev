import json
import os
import subprocess
from pathlib import Path

import pytest

from wavedev.core.wave import create


@pytest.fixture(autouse=True)
def isolated_env(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    monkeypatch.setenv("HOME", str(home))
    for name in list(os.environ):
        if name == "TMUX" or name.startswith("WAVEDEV_"):
            monkeypatch.delenv(name)


@pytest.fixture
def wave(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    for args in (["init", "-q"], ["config", "user.name", "Tester"],
                 ["config", "user.email", "tester@example.invalid"],
                 ["commit", "-q", "--allow-empty", "-m", "base"]):
        subprocess.run(["git", *args], cwd=repo, check=True)
    wave = tmp_path / "wave"
    create(wave, repo)
    fakes = Path(__file__).resolve().parent / "fakes"
    (wave / ".wavedev/config.toml").write_text(
        f'adapters_path = [{json.dumps(str(fakes))}]\nfrontend = "fake"\n'
        '[chats.default]\nharness = "fake"\n[chats.cheap]\nharness = "fake"\n')
    monkeypatch.setenv("FAKE_FRONTEND", str(tmp_path / "frontend.json"))
    return wave


@pytest.fixture
def fake_frontend():
    return lambda: json.loads(Path(os.environ["FAKE_FRONTEND"]).read_text())
