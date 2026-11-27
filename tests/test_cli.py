import subprocess

from wavedev import cli
from wavedev.core import guides, store


def test_status_and_active_wave(tmp_path, monkeypatch, capsys):
    wave = tmp_path / "design"
    directory = wave / ".wavedev"
    store.write_json(directory / "wave.json", {"id": "my-wave", "planner": "p", "manager": "m"})
    (wave / "01_feature.md").write_text("---\ndepends_on: [2, 3]\n---\n")
    (wave / "02_obsolete.md").write_text("---\nstatus: dropped\nmerged_into: 1\ndropped_reason: duplicate\n---\n")
    (wave / "03_next.md").touch()
    state = guides.load_state(wave, "01")
    state.update(phase="impl", chats=["01-a", "01-b"])
    guides.save_state(wave, state)
    store.write_json(directory / "chats/01-b.json", {"id": "01-b", "status": "waiting"})
    repo = tmp_path / "repo"
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    monkeypatch.chdir(repo)
    monkeypatch.delenv("WAVEDEV_WAVE", raising=False)
    assert cli.main(["use", str(wave)]) == 0
    assert str(wave) in capsys.readouterr().out
    assert cli.main(["status"]) == 0
    out = capsys.readouterr().out
    assert "my-wave" in out and str(wave) in out.splitlines()[0]
    for role, chat in (("planner", "p"), ("manager", "m")):
        assert any(role in line and chat in line.split() for line in out.splitlines())
    row = next(line for line in out.splitlines() if line.startswith("01"))
    assert all(token in row for token in ("feature", "impl", "02", "03", "01-b", "waiting"))
    assert "obsolete" not in out and "01-a" not in out
    assert any(line.startswith("03") and "todo" in line and "next" in line for line in out.splitlines())
    monkeypatch.chdir(tmp_path)
    for args in (["--wave", str(wave), "status", "--all"], ["status", "--all", "--wave", str(wave)]):
        assert cli.main(args) == 0
        dropped = next(line for line in capsys.readouterr().out.splitlines() if line.startswith("02"))
        assert all(token in dropped for token in ("obsolete", "dropped", "01", "duplicate"))


def test_no_wave_reports_actionable_error(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("WAVEDEV_WAVE", raising=False)
    assert cli.main(["status"]) == 1
    err = capsys.readouterr().err
    assert "wavedev:" in err and "--wave" in err and "use" in err
