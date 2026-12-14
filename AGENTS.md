# AGENTS.md

`wavedev` — file-based, daemonless orchestrator for parallel agent chats.

## Source of Truth
- [`docs/decisions.md`](docs/decisions.md) (what/why) and [`docs/design.md`](docs/design.md) (how). If they disagree, `docs/decisions.md` wins.
- [`ROADMAP.md`](ROADMAP.md) lists planned milestones. Work only on the milestone you were given; do not pull later ones forward.

## Hard Boundaries
- **Stack:** Python ≥ 3.11, `pyproject.toml`. Only runtime dependency is `PyYAML` (dev deps like `pytest` belong in `[dependency-groups]`). Do not add runtime dependencies.
- **Layering:** `src/wavedev/core/` must never import `src/wavedev/adapters/` or harness/frontend specifics. Adapters plug in through the interfaces in `docs/design.md` §8/§9.
- **State split:** Machine-local data (pane handles, run scripts, locks, logs, harness source `transcript_path`) goes in `.wavedev/local/` only. Shareable files stay portable.
- **Front matter:** Wavedev writes only `status`, `dropped_reason`, `merged_into`, `split_from` to guide YAML front matter (line-level edits preserving comments). Per-guide runtime overrides (`set`) go in `guides/NN.json`.
- **Format changes:** Evolve persisted formats only through explicit `schema_version` migrations in `core/migrate.py` (`docs/design.md` §4.8); no compatibility code elsewhere.

## Commands
- Focused run while iterating: `uv run pytest tests/<file>.py`
- Full suite before handoff: `uv run ruff check .` and `uv run pytest` (CI runs both)
- CLI smoke check: `uv run wavedev --help`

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
- Update `ROADMAP.md` in the commit that ships or changes a milestone, once tests pass.
