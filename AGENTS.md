# AGENTS.md

`wavedev` v1.0 — file-based, daemonless orchestrator for parallel agent chats.

## Source of Truth
- `DECISIONS.md` (what/why) and `DESIGN.md` (how). If they disagree, `DECISIONS.md` wins.
- `ROADMAP.md` tracks milestone order, exit criteria, and current status. Work only on the active milestone; do not pull forward later steps.

## Hard Boundaries
- **Stack:** Python ≥ 3.11, `pyproject.toml`. Only runtime dependency is `PyYAML` (dev deps like `pytest` belong in `[dependency-groups]` / optional extras). Do not add runtime dependencies.
- **Layering:** `src/wavedev/core/` must never import `src/wavedev/adapters/` or harness/frontend specifics. Adapters plug in through the §8/§9 interfaces.
- **State split:** Machine-local data (pane handles, run scripts, locks, logs, harness source `transcript_path`) goes in `.wavedev/local/` only. Shareable files stay portable.
- **Front matter:** Wavedev writes only `status`, `dropped_reason`, `merged_into`, `split_from` to guide YAML front matter (line-level edits preserving comments). Per-guide runtime overrides (`set`) go in `guides/NN.json`.
- **No PoC migration:** Clean break from the v0.1 PoC (`~/work/wavedev`); do not add PoC compatibility shims. For v1.0+ format evolution, use explicit `schema_version` migrations (`DESIGN.md` §4.8).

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
- Update `ROADMAP.md` status only in the commit that satisfies the milestone's exit criteria and passes tests.
