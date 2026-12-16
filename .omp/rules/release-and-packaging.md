---
description: Release, installer, CI, and distribution hygiene for wavedev
globs:
  - pyproject.toml
  - install.sh
  - .github/**
  - README.md
  - CHANGELOG.md
  - tests/test_install_script.py
---

- Keep `pyproject.toml` version, `uv.lock`, `install.sh` default version, and `CHANGELOG.md` strictly in sync (`tests/test_install_script.py` enforces `pyproject.toml` == `install.sh`).
- `README.md` is rendered on PyPI: use absolute GitHub URLs for all links and images (`raw.githubusercontent.com` for images), and avoid hardcoded release tags in install commands.
- `install.sh` must remain POSIX `sh` (`sh -n install.sh`), support `--dry-run` and `WAVEDEV_SRC`, never use `sudo`, and never mutate shell rc files.
- `release.yml` must verify tag == `pyproject.toml` == `install.sh`, run full checks + wheel smoke test, publish to PyPI via OIDC Trusted Publishing (`environment: pypi`) BEFORE creating the GitHub Release assets, updating `GiGGioSo/homebrew-tap`, or bumping the wavedev.art version (`GiGGioSo/wavedev-art`, `<span data-version>`).
