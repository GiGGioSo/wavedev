# AGENTS.md

`wavedev` — file-based, daemonless orchestrator for parallel agent chats.

## Source of Truth
- [`docs/decisions.md`](docs/decisions.md) (what/why) and [`docs/design.md`](docs/design.md) (how). If they disagree, `docs/decisions.md` wins.
- [`ROADMAP.md`](ROADMAP.md) lists planned milestones. Work only on the milestone or task you were given; do not pull later ones forward.
- [`CHANGELOG.md`](CHANGELOG.md) records user-visible release changes.

## Product Standards
- **Vision — human-in-the-loop entrypoint, extreme adaptation & progressive automation:** Parallel chats you talk to directly are the default entrypoint — never automate behind the user's back or orchestrate inside a chat. Treat generality and extensibility as the core bet: expose small, composable file/event/CLI primitives, layered config, and thin adapter contracts so users (and their agents) can customize and progressively automate wavedev on their own terms.
- **Agent-native UX:** Prefer thin composable CLI/MCP verbs, config layers, and bundled skills/prompts over interactive TUI wizards or rigid workflow-engine state machines.
- **Complete, stock, easily modifiable defaults:** Fresh installs must work out of the box with neutral wavedev-native role prompts and bundled skills (`wavedev`, `wavedev-onboarding`, `wavedev-adapter`). Personal skills, taste, or paths never ship in defaults — they belong in user profiles or overrides (`~/.config/wavedev/{config.toml,prompts/,adapters/}`).
- **Small-footprint hackability:** Keep `core/` and adapters compact, readable, and boring (~50–220 LOC single-file adapters, no daemon, no TUI wizards, no speculative abstractions).
- **Beta versioning & mid-wave compatibility:** wavedev is in beta (`0.x`): minor releases may change CLI, config and adapter contracts; patch releases only fix bugs. Existing waves must keep working across upgrades, including mid-wave. Evolve persisted formats only through explicit `schema_version` migrations in `core/migrate.py` (`docs/design.md` §4.8); no compatibility shims elsewhere.
- **Trust boundaries (same-UID model):** Keep `WAVEDEV_CHAT` (caller identity) strictly separate from `WAVEDEV_EVENT_CHAT` (event subject). Shell triggers (`--sh`) stay human-CLI only. `setup`, `init`, and `doctor` never import untrusted repo `adapters_path` plugins.
- **Docs & packaging parity:** Any user-visible CLI, config, skill, or prompt change updates `docs/design.md`, `docs/decisions.md` (when a principle/contract changes), bundled docs (`data/docs/`), skills, and `README.md`. Keep `README.md` links and images as absolute GitHub URLs so PyPI renders cleanly without 404s.

## Hard Boundaries
- **Stack:** Python ≥ 3.11, `pyproject.toml`. Only runtime dependency is `PyYAML` (dev tools belong in `[dependency-groups]`). Do not add runtime dependencies.
- **Layering:** `src/wavedev/core/` must never import `src/wavedev/adapters/` or harness/frontend specifics. Adapters plug in through `docs/design.md` §8/§9.
- **State split:** Machine-local data (pane handles, run scripts, locks, logs, harness source `transcript_path`) goes in `.wavedev/local/` only. Shareable files stay portable.
- **Front matter:** Wavedev writes only `status`, `dropped_reason`, `merged_into`, `split_from` to guide YAML front matter (line-level edits preserving comments). Per-guide runtime overrides (`set`) go in `guides/NN.json`.

## Commands
- Focused run while iterating: `uv run pytest tests/<file>.py`
- Full checks before handoff: `uv run ruff check .` and `uv run pytest` (CI runs both)
- CLI & packaging smoke checks: `uv run wavedev --help`, `uv run wavedev --version`, and `uv build` (when touching packaging or `src/wavedev/data/`)

## Testing Rules
Tests must prove real contracts with minimal, non-brittle machinery.

- **Real internals, boundary fakes only:**
  - Use real `tmp_path` files, real `git` repos (`history.git` and project repo), real `fcntl.flock`, and real `core/` modules.
  - Fake only external boundaries: fake harness and fake frontend adapters (in `tests/fakes/`), plus fixed clocks/env where determinism requires it.
  - Never mock internal helpers, store functions, or stdlib (`os`, `pathlib`, `json`, `subprocess` for normal git calls).
- **What to assert:** Observable outcomes — persisted JSON/JSONL, git commits/diffs, exit codes, emitted events, trigger effects.
- **No useless tests:** Every test must guard a distinct contract or regression. Do not write tests for:
  - Wiring/pass-throughs, mock call counts, or private helper call order.
  - Exact prose, help text, or Markdown wording (assert structured fields, error types/codes, or key tokens).
  - Pinning default config values unless the default is an explicit compatibility contract.
  - Tautologies, bare "does not raise", or near-duplicates of an existing test (strengthen or consolidate instead).
- **Prohibitions:**
  - Never weaken or edit an assertion to make a broken implementation pass.
  - Never add `pytest.mark.skip`, `xfail`, or `time.sleep` to hide a failure or race.
  - Never delete a failing test without explicit user approval.
  - If a failure is ambiguous (bug vs. stale spec), stop and report both readings with evidence.

## Workflow
- Keep diffs minimal and boring; no speculative abstractions, unused options, or "for later" hooks.
- Update `ROADMAP.md` and `CHANGELOG.md` in the commit that ships or changes a milestone/release, once tests pass.
