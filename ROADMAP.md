# wavedev v1.0 Roadmap

Delivery roadmap for `wavedev` v1.0 (M1–M10) and planned post-v1.0 milestones (M11–M13). Each milestone ends with passing tests against fake harness and frontend adapters before moving on.

**Maintenance rules:** Flip a milestone to `Done` (with date) only in the commit that satisfies its exit criteria and passes tests. Never reuse milestone IDs (insert `M7.5` or append `M14`; mark cut items `Dropped`). Prune detailed bullets of shipped milestones once stable.

## Progress

| ID | Milestone | Release | Depends on | Status |
|---|---|---|---|---|
| M1 | Core foundation & `status` | v1.0.0 | — | Done (2026-11-27) |
| M2 | Claude + tmux vertical slice | v1.0.0 | M1 | Done (2026-11-27) |
| M3 | Version store & change audit | v1.0.0 | M1 | Done (2026-12-03) |
| M4 | Project git, commits & isolation | v1.0.0 | M2 | Done (2026-12-04) |
| M5 | Remaining adapters, `up` & transcripts | v1.0.0 | M2 | Done (2026-12-08) |
| M6 | Reviews, triggers & outbound handlers | v1.0.0 | M2, M3, M4 | Done (2026-12-08) |
| M7 | Spec closure, plan-send safety & harness config | v1.0.0 | M6 | Done (2026-12-13) |
| M8 | Ephemeral `ask` queries | v1.0.0 | M5 | Done (2026-12-13) |
| M9 | Schema versioning & mid-wave migration | v1.0.0 | M7 | Done (2026-12-13) |
| M10 | Operational polish & v1.0.0 release gate | v1.0.0 | M7, M8, M9 | Done (2026-12-13) |
| M11 | Merger helper | Post-v1.0 | M10 | Not started |
| M12 | Opt-in `consult_planner` worker tool | Post-v1.0 | M8, M10 | Not started |
| M13 | Standalone GUI frontend | Post-v1.0 | M10 | Not started |
| M14 | Extension / integration adapters (clarify scope first) | Post-v1.0 | M10 | Not started |

---

## Shipped Core (M1–M6)
Completed and verified (166 passing tests across real `tmp_path`/git/`fcntl.flock` and boundary fakes):
- **M1:** Store, 8-layer config + two-pass profile merge, wave discovery, guides, events, `status`/`use`.
- **M2:** Claude + tmux vertical slice, stdio MCP tools, hooks, `report`/`done` (incl. `code_changes = false`), `local/run/<chat>.sh` exit hook.
- **M3:** Separate `history.git` version store, drift detection + `events.jsonl` attribution, `record_change`/`why`/`changes`, `send --guide-update`.
- **M4:** Project git base/isolation locking, `wave`/`guide` worktrees & branches (`wavedev/<wave>/wave`, `wavedev/<wave>/<id>`), commit claiming, patches, `commit_propose`/`commit`/`commits`.
- **M5:** `codex` (`setup codex`), `omp` (`data/omp/wavedev.ts`), `tern`, `none` (`open`), `up` session adoption, transcript export, live `[verify]` checks.
- **M6:** `review` (`R<n>.diff`, `seen.done` snapshots, `findings` validation, `--route each`), one-shot triggers (`when`/`triggers`/`cancel_trigger`; `sh` triggers are human-CLI only), detached `[[on]]` outbound handlers.

---

## v1.0.0 Release Milestones

### M7 — Spec closure, plan-send safety & harness config
**Scope:** `DESIGN.md` §§4.2, 5, 8–10, 14 (`tools.py`, `cli.py`, `chats.py`, `config.py`, `tmux.py`, `tern.py`, `claude.py`, `codex.py`, `omp.py`, `data/prompts/{planner,manager}.md`).
**Exit criteria:**
- `set(guide, key, value)` works via tool and CLI: writes `guides/NN.json` `overrides` + `settings_history`, validates keys, and refuses changing `isolation` once `impl` has started.
- `layout` works via tool and CLI, with `layout()` implemented in `tmux` and `tern` adapters.
- `send` only auto-dismisses open question forms (`question.kind == "form"`); it refuses when `question.kind` is `"plan"` or `"permission"` so pending plans (notably in `omp` and `claude`) are never auto-approved by an incoming message. Verified live on `omp` and `claude`.
- `[chats.<name>.config]` deep-merges harness-native settings at launch without clobbering wavedev wiring: `omp.yml` (e.g. `prewalk`), Claude `settings.json` (merging user custom `hooks` alongside wavedev hooks), and Codex `-c` overrides. Split `plan`/`impl` models, `plan = false`, and profile-scoped `[[on]]` custom hooks are verified end-to-end.
- Shipped `planner.md`/`manager.md` prompts cover all v1.0 tools (`review`, `when`, `triggers`, `cancel_trigger`, `set`, `layout`); `events` and `record_change` are exposed on the CLI.

### M8 — Ephemeral `ask` queries
**Scope:** `DESIGN.md` §§1, 8, 10, 14 (`claude.py`, `codex.py`, `omp.py`, `chats.py`, `tools.py`, `cli.py`, `data/prompts/ask.md`).
**Exit criteria:**
- `mode="ask"` runs read-only, non-mutating forked queries on `claude` (`-p --resume --fork-session`), `codex` (`exec fork --ephemeral`), and `omp` (`-p --resume` on a copy of the session file in a temp `--session-dir`), leaving the target chat's live context untouched.
- `ask(target, question)` works via MCP/omp tools and CLI, returning the answer text cleanly and failing cleanly on closed/unstarted chats without a session.

### M9 — Schema versioning & mid-wave migration
**Scope:** `DESIGN.md` §4.8 (`core/migrate.py`, `store.py`, `wave.py`, `guides.py`, `chats.py`, `reviews.py`, `triggers.py`, `events.py`, `history.py`, `config.py`, `cli.py`).
**Exit criteria:**
- Persisted JSON state files (`wave.json`, `guides/NN.json`, `chats/*.json`, `reviews/*.json`, `triggers.json`, `local/handles.json`) stamp `"schema_version": 1`; append-only JSONL logs (`events.jsonl`, `changes.jsonl`) stamp `"v": 1`; TOML configs accept optional `schema_version = 1`.
- Readers stay backward-compatible with pre-versioned (`v0`) waves/files by upgrading in memory, and fail fast with a clear error when encountering a `schema_version` newer than supported.
- `wavedev migrate` acquires the wave lock and atomically upgrades all `.wavedev/` state files in place, proven safe mid-wave in tests (active chats, registered triggers, in-flight guides, mixed-version JSONL logs).

### M10 — Operational polish & v1.0.0 release gate
**Scope:** CLI ergonomics, tooling, docs, packaging (`cli.py`, `wave.py`, `pyproject.toml`, `AGENTS.md`, `README.md`).
**Exit criteria:**
- `wavedev doctor` verifies prerequisites (`git`, configured frontend `tmux`/`tern`, configured harness binaries, Codex hook trust status) and reports actionable fixes.
- `wavedev status` surfaces open reviews, and active waiting questions alongside guide progress.
- `ruff` check is configured in `pyproject.toml`, documented in `AGENTS.md`, and wired into CI; stray repo artifacts (`wavedev.zip`) are removed.
- `README.md` covers installation (`uv tool install` / `pipx`), quickstart, profiles/hooks/harness config, and migration; live dogfood run passes and `v1.0.0` is tagged.

---

## Post-v1.0 Roadmap

### M11 — Merger helper
**Scope:** Post-v1.0 worktree/branch merge-back workflow (`DECISIONS.md` Planned Post-v1.0).
**Exit criteria:**
- Guided merger helper or merger chat assists with resolving conflicts when merging `wavedev/<wave>/wave` or `wavedev/<wave>/<id>` branches back, without violating wavedev's explicit-removal and no-auto-merge principles.

### M12 — Opt-in `consult_planner` worker tool
**Scope:** Worker-to-planner consultation (`DECISIONS.md` Planned Post-v1.0; builds on M8 `ask`).
**Exit criteria:**
- Controlled by `consult_planner = false` (default off), overridable per wave, profile, guide front matter, or `wavedev set`; workers cannot enable it themselves.
- When enabled for a guide, workers receive `consult_planner(question)`, which queries a read-only **forked** copy of the planner session (zero context pollution in the live planner chat) and emits a `planner.consulted` audit event.

### M13 — Standalone GUI frontend
**Scope:** Dedicated desktop/GUI frontend adapter implementing `DESIGN.md` §9 (`DECISIONS.md` Architecture).
**Exit criteria:**
- GUI frontend implements the §9 adapter interface (`open`, `respawn`, `alive`, `type_text`, `keys`, `capture`, `close`, `status`, `layout`) and passes the shared frontend contract tests.

### M14 — Extension / integration adapters
**Before building:** Clarify with the user what they want built first — exact target integrations (e.g. Notion, Linear, GitHub), whether they need ordered event sync, role-scoped agent tools, CLI commands, or a combination.
**Scope:** Daemonless third adapter kind (e.g. `adapters/extension/<name>.py`) alongside `harness` and `frontend`, keeping `core/` tracker/forge-agnostic.
**Exit criteria:**
- Extension adapters subscribe to `events.jsonl` via a monotonic `seq` cursor (ordered catch-up and retry without a background daemon) and keep their own state isolated under `.wavedev/ext/<name>.json`.
- Optional role-scoped tool contributions, `setup()`, and `doctor()` hooks integrate cleanly with `tools.py` / MCP / `omp` and `wavedev doctor`.
- Ships with at least one verified integration matching the user's clarified target, without adding runtime dependencies to `wavedev`.

---

## Out of Scope (Deferred)
Not scheduled; do not implement unless promoted to a milestone:
- `cursor-agent` harness adapter.
- Automatic linting driven by `file.edited` handlers.
