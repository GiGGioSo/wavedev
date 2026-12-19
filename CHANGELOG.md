# Changelog

## [0.4.1] - 2026-12-19

### Changed

- The README carries a names-free copyright notice, `Copyright The wavedev Authors`, and the package metadata no longer lists a personal author.
- The release workflow computes the version, core + CLI line count, prompt template count and built-in adapters shown on [wavedev.art](https://wavedev.art/) from the released code.

## [0.4.0] - 2026-12-19

wavedev is now in beta and versioned `0.x`; this release follows 1.3.0. Releases 1.0.0–1.3.0 were published before the renumbering and are yanked from PyPI. If you installed 1.x, reinstall once: `uv tool install --force wavedev`, `pipx install --force wavedev`, or `brew update && brew upgrade wavedev`.

### Added

- Role-level prompts: `[role_overrides.<role>]` accepts `include` and `prompt` in any config layer, profile or guide front matter. Role includes come before chat includes, and a chat `prompt` wins over a role `prompt`. When a plan is approved, the worker also gets the impl includes that weren't in its plan prompt.
- `wavedev send <chat> --revise-plan TEXT` (tool: `revise_plan`) sends feedback to a pending plan through omp's native refine path. The plan stays unapproved. Other harnesses refuse it.
- `wavedev send <chat> TEXT --guide-update` delivers a guide update and a note as one message.

### Changed

- The project homepage on PyPI and Homebrew is now [wavedev.art](https://wavedev.art/), and the package summary reads “File-based CLI for parallel AI coding agent chats around one shared plan”.
- The README documents what data leaves your machine (only through the agent CLIs and handlers you configure) and that transcripts are not git-ignored by default.
- The README cover now loads from a fixed commit URL, so published READMEs keep their image; its sources and rights are recorded in `docs/artwork.md`.
- Sends to live chats are confirmed: wavedev waits for a restarted chat to be ready, dismisses only question forms, sends one message at a time per chat, presses Enter again if needed, and records `*.sent` only once the harness accepts the text. Claude/Codex sends to a busy chat are recorded with `confirmed: false`.
- Guide workers plan and implement in the same worktree; it is created when the guide starts, not at approval. A clean worktree fast-forwards to its start branch on approval. Plan chats started in the main checkout before this release get a fresh impl chat in the worktree.
- Manager notices are read from the event log in order and delivered as one confirmed message. They wait while the manager is busy or answering a question, and they are no longer lost when several arrive at once.
- A plain `prune` closes only workers of done guides and finished reviewers. `status` lists finished reviews whose chats are still open.
- `guide.done` and `review.done` notices and results include the report or findings path, and `done` lists the commits it auto-claimed.
- Guide updates are refused until every unsent change has a reason. A `record_change` that resolves several changes returns all of them.
- `when` rejects a command passed as one string (e.g. `["review 04 05"]`) when the trigger is created, and suggests the split form.
- The `record_change` kinds are listed in the tool schema and `--help`.
- Planner and manager prompts: every send, including plan revision, needs user approval; check `status` after `trigger.fired`; if wavedev tools disappear, ask for `wavedev reopen`.

### Fixed

- After an omp restart that opens a new session, `ask` and transcript export follow the new session instead of the plan-phase one.
- `peek` and `question` show omp's screen in Tern instead of a blank capture.
- Pruning a chat whose pane is already gone records its exit, so it no longer shows as open.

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
