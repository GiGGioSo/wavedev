# Changelog

## [Unreleased]

### Changed

- The project homepage on PyPI and Homebrew is now [wavedev.art](https://wavedev.art/), and the package summary reads “File-based CLI for parallel AI coding agent chats around one shared plan”.
- The README documents what data leaves your machine (only through the agent CLIs and handlers you configure) and that transcripts are not git-ignored by default; copyright is attributed to Gioele Pettarini.
- The README cover now loads from a fixed commit URL, so published READMEs keep their image; its sources and rights are recorded in `docs/artwork.md`.

## [1.3.0] - 2026-12-15

### Added

- Automatic manager startup (`auto_manager = true`, configurable across all layers or skipped with `--no-manager`) and a `manager` coordination tool.
- `wavedev enter` and detached post-exit handoff on `wavedev up` to open and focus `planner` and `manager` inside the wave's Tern or tmux session (`focus` frontend capability, `session = "current"` opt-in, and read-only `same_pane` stale-handle recovery).
- Built-in reference manual (`wavedev docs [PAGE | search WORD...] [--json]` and `docs` coordination tool) bundling 7 topic pages.
- Resolved configuration inspection (`wavedev config [guide] [--json]` and `config` coordination tool) showing merged profiles, chats, and effective roles.
- Wave-local per-guide role, model, effort (`:effort` shorthand), and harness overrides via `wavedev set` (`roles.<role>`, `roles.<role>.model`, `roles.<role>.harness`) and `wavedev start` (`--profile`, `--plan`/`--no-plan`, `--isolation`, `--model`, `--plan-model`, `--impl-model`, `--harness`, `--plan-harness`, `--impl-harness`, `--set KEY=VALUE`), honored across `plan` → `impl` respawn, `ask`, and `review`.

### Changed

- `wavedev start` now echoes each started chat's role, harness, and model; `wavedev config` formats `harness=... model=...` unambiguously.
- Streamlined stock `manager` and `planner` prompts and hardened trust boundaries around `plan`/`up`/`_handoff`, MCP caller identity, and symlinked index files.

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
