# Changelog

## [1.2.0] - 2026-12-14

### Added

- `wavedev --version` (or `-V`) prints the installed version.
- Install from PyPI with `uv tool install wavedev` or `pipx install wavedev`, or from Homebrew with `brew install GiGGioSo/tap/wavedev`.
- CI tests multiple Python versions and includes macOS. Release tags trigger PyPI Trusted Publishing via OIDC, GitHub Releases, and Homebrew tap updates.
- GitHub Releases include the wheel, source distribution, `install.sh`, and `SHA256SUMS`.

### Changed

- `install.sh` now installs the release's pinned PyPI wheel by default (`WAVEDEV_VERSION` replaces `WAVEDEV_REPO` and `WAVEDEV_REF`). Set `WAVEDEV_SRC` to install from a local checkout or Git URL instead.

## [1.1.0] - 2026-12-14

### Added

- The bundled `wavedev` skill lets you start, adopt, and operate waves from any chat.
- Set `waves_dir` to use bare wave names with `wavedev plan`, `up`, and `use`.
- `wavedev up --profile` selects a wave profile.
- `wavedev prompts path` and `wavedev prompts copy` let you find and customize prompts without editing the originals.

## [1.0.1] - 2026-12-14

### Added

- Brief, neutral wavedev workflow guidance in the bundled `planner`, `manager`, `plan`, `impl`, and `review` prompts.

## [1.0.0] - 2026-12-14

### Added

- Initial v1 release: file-based orchestration for parallel agent chats, with no daemon.
- Harness adapters for `claude`, `codex`, and `omp`, and frontends for `tmux`, `tern`, and `none`.
- A separate `history.git` version store, reviews, one-shot triggers, outbound handlers, and `schema_version` migrations.
- `wavedev init`, `wavedev doctor`, and the `wavedev-onboarding` and `wavedev-adapter` skills.
