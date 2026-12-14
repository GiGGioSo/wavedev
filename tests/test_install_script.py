import os
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "install.sh"
VERSION = tomllib.loads((SCRIPT.parent / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
PIN = f"wavedev=={VERSION}"
HINT = 'export PATH="$HOME/.local/bin:$PATH"'


def test_shell_syntax():
    subprocess.run(["sh", "-n", SCRIPT], check=True)


def preview(tmp_path, tools, *args, python_status=0, **env):
    home = Path.home()
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name in ("mkdir", "ln"):
        (bin_dir / name).symlink_to(shutil.which(name))
    for name in tools:
        stub = bin_dir / name
        probe = f'[ "$2" = -c ] && exit {python_status}\n' if name == "python3" else ""
        stub.write_text(f'#!/bin/sh\n{probe}echo "$@" >> "$HOME/unexpected"\nexit 99\n')
        stub.chmod(0o755)
    result = subprocess.run(
        [SCRIPT, "--dry-run", *args], text=True, capture_output=True,
        env={"HOME": str(home), "PATH": str(bin_dir), **env},
    )
    assert not list(home.iterdir())
    return result


@pytest.mark.parametrize(("tools", "command"), [
    (["uv", "pipx", "python3"], "uv tool install --force"),
    (["pipx", "python3"], "pipx install --force"),
    (["python3"], "venv/bin/python -I -m pip install --upgrade"),
])
def test_dry_run_ladder(tmp_path, tools, command):
    result = preview(tmp_path, tools)
    assert result.returncode == 0, result.stderr
    assert f"{command} {PIN}" in result.stdout
    assert HINT in result.stdout
    assert result.stdout.rstrip().endswith("/wavedev init")
    if tools == ["python3"]:
        venv = Path.home() / ".local/share/wavedev/venv"
        bin_dir = Path.home() / ".local/bin"
        assert f"python3 -I -m venv {venv}" in result.stdout
        assert f"mkdir -p {bin_dir}" in result.stdout
        assert f"ln -sfn {venv}/bin/wavedev {bin_dir}/wavedev" in result.stdout


def test_version_overrides_pin(tmp_path):
    result = preview(tmp_path, ["uv"], WAVEDEV_VERSION="9.9.9")
    assert result.returncode == 0, result.stderr
    assert "uv tool install --force wavedev==9.9.9" in result.stdout


def test_local_checkout_overrides_pin_and_path_already_set(tmp_path):
    result = preview(tmp_path, ["uv"], WAVEDEV_SRC="/local checkout",
                     PATH=f"{tmp_path}/bin:{Path.home()}/.local/bin")
    assert result.returncode == 0, result.stderr
    assert "uv tool install --force /local checkout" in result.stdout
    assert PIN not in result.stdout
    assert HINT not in result.stdout


@pytest.mark.parametrize("tools", [[], ["python3"]])
def test_no_compatible_python(tmp_path, tools):
    result = preview(tmp_path, tools, python_status=1)
    assert result.returncode == 1
    assert "3.11" in result.stderr and "https://docs.astral.sh/uv/" in result.stderr


def test_unknown_argument(tmp_path):
    result = preview(tmp_path, ["uv"], "--unknown")
    assert result.returncode == 2
    assert "usage" in result.stderr


@pytest.fixture(scope="session")
def uv_cache():
    # Resolve before isolated_env replaces HOME so the real cache is reused (fresh CI caches download hatchling/PyYAML).
    uv = shutil.which("uv")
    assert uv is not None
    return subprocess.check_output([uv, "cache", "dir"], text=True).strip()


def test_local_install(tmp_path, uv_cache):
    bin_dir = tmp_path / "tool bin"
    tools = tmp_path / "path"
    tools.mkdir()
    (tools / "uv").symlink_to(shutil.which("uv"))
    (tools / "git").symlink_to(shutil.which("git"))
    (tools / "codex").write_text("#!/bin/sh\n")  # One agent harness, so first-run doctor passes on any host.
    (tools / "codex").chmod(0o755)
    env = dict(
        os.environ, WAVEDEV_SRC=str(SCRIPT.parent), UV_TOOL_DIR=str(tmp_path / "tools"),
        UV_TOOL_BIN_DIR=str(bin_dir), UV_CACHE_DIR=uv_cache,
        UV_PYTHON=sys.executable, PATH=f"{tools}:/usr/bin:/bin",
    )
    subprocess.run([SCRIPT], cwd=tmp_path, env=env, check=True)
    assert (bin_dir / "wavedev").is_file()
    output = subprocess.check_output([bin_dir / "wavedev", "--version"], cwd=tmp_path, env=env, text=True)
    assert output.strip() == f"wavedev {VERSION}"
    assert (Path.home() / ".agents/skills/wavedev-onboarding/SKILL.md").is_file()
