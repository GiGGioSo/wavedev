# wavedev v2 Roadmap

Delivery roadmap for v2.0, derived from `DESIGN.md` §16. Each milestone ends with passing tests against fake harness and frontend adapters before moving on.

**Maintenance rules:** Flip a milestone to `Done` (with date) only in the commit that satisfies its exit criteria and passes tests. Never reuse milestone IDs (insert `M2.5` or append `M7`; mark cut items `Dropped`). Prune detailed bullets of shipped milestones once stable.

## Progress

| ID | Milestone | Depends on | Status |
|---|---|---|---|
| M1 | Core foundation & `status` | — | Done (2026-11-27) |
| M2 | Claude + tmux vertical slice | M1 | Done (2026-11-27) |
| M3 | Version store & change audit | M1 | Done (2026-12-03) |
| M4 | Project git, commits & isolation | M2 | Done (2026-12-04) |
| M5 | Remaining adapters, `up` & transcripts | M2 | Done (2026-12-08) |
| M6 | Reviews, triggers & outbound handlers | M2, M3, M4 | Not started |

---

## M1 — Core foundation & `status`
**Scope:** `DESIGN.md` §§2–5, §7 (`store`, `config`, `wave`, `guides`, `events`, `cli` `status`/`use`).
**Exit criteria:**
- `wavedev` installs cleanly via `uv`/`pipx` with `PyYAML` as the sole runtime dependency; `core/` has zero adapter imports.
- 8-layer config + two-pass `[profiles.*]`/`[chats.*]` merge, `root = true` walk stop, `WAVEDEV_<PATH>` env parsing, and wave discovery (`--wave` → cwd walk → `<repo-git-dir>/wavedev`) work as specified.
- File-locked atomic store reads/writes `wave.json`, `guides/NN.json`, `chats/*.json`, `events.jsonl`; `wavedev status` renders wave/guide state accurately (hiding dropped guides unless `--all`).

## M2 — Claude + tmux vertical slice
**Scope:** `DESIGN.md` §§6, 8–10, 14 (`chats`, `tools`, `mcp`, `prompts`, `adapters/harness/claude.py`, `adapters/frontend/tmux.py`).
**Exit criteria:**
- `wavedev plan`, `manager`, `start`, `impl`, `send`, `question`, `peek`, `prune`, `reopen` work end-to-end against fake adapters and live `claude` + `tmux`.
- Role-scoped tools are served via stdio MCP (`wavedev mcp`); hooks (`wavedev hook claude …`) update chat/guide state and emit notices without failing the agent.
- `report` and `done` enforce the done contract (including `code_changes = false`), and `local/run/<chat>.sh` emits `chat.ended` on process exit.

## M3 — Version store & change audit
**Scope:** `DESIGN.md` §§4.4, 11 (`history.py`, `record_change`, `why`, `changes`, `send --guide-update`).
**Exit criteria:**
- Separate `history.git` snapshots human-facing files only (allowlist `info/exclude`), takes a baseline snapshot on wave creation, and records `amend`/`add`/`split`/`merge`/`drop`/`index` with front-matter edits on `merge`/`drop`/`split`.
- Unrecorded edits are detected as `drift` (`why: null`), attributed via `events.jsonl` `file.edited` or user, and resolvable via `wavedev why`.
- Guides behind `seen.last_sent` are flagged in `status`, and `send --guide-update` delivers the diff + reasons and advances `seen.last_sent`.

## M4 — Project git, commits & isolation
**Scope:** `DESIGN.md` §§6, 12 (`git.py`, `commit_propose`, `commit`, `commits`, `worktree remove`).
**Exit criteria:**
- `base` and `isolation` lock on `impl` entry; `plan` → `impl` respawns/resumes into the new worktree when `isolation != "none"` or `roles.plan != roles.impl`.
- `wave` and `guide` worktrees/branches (`wavedev/<wave>/wave`, `wavedev/<wave>/<id>`) are created with `.git/info/exclude` wiring and removed only via `wavedev worktree remove`.
- `done` claims `base..HEAD` commits (with symmetric `shared_with` via `wavedev commits`) or writes `patches/NN.patch` when `commit.instruct = false`; `commit_propose` groups `file.edited` paths and flags shared files.

## M5 — Remaining adapters, `up` & transcripts
**Scope:** `DESIGN.md` §§8–9, 13 (`codex`, `omp` + `data/omp/wavedev.ts`, `tern`, `none`, `wavedev up`, transcript export).
**Verify gates:** Live-check all `[verify]` items in `DESIGN.md` §8 (`codex` hooks/forms/apply_patch, `omp` plan events, `own_session` env vars).
**Exit criteria:**
- `codex` (`wavedev setup codex`), `omp` (extension hooks + native `registerTool`), `tern`, and `none` (`wavedev open`, refusing `send`) pass the shared adapter contract tests.
- `wavedev up` adopts an existing session (with `--harness`/`--session` fallbacks).
- Chat exit/prune exports compressed transcripts to `.wavedev/transcripts/` when `transcripts = true`.

## M6 — Reviews, triggers & outbound handlers
**Scope:** `DESIGN.md` §§4.6–4.7, 7, 10 (`triggers.py`, `review`, `findings`, `[[on]]` handlers).
**Exit criteria:**
- `review` builds `R<n>.diff` from done guides' commits/patches, gives the reviewer each guide's `seen.done` version, validates `findings` sections, and routes sections on `--route each`.
- `when` / `triggers` / `cancel_trigger` / `triggers approve` work end-to-end: triggers remove under lock before detached spawn, cancel if all guides drop, and `triggers approve` refuses when `WAVEDEV_CHAT` is set.
- Outbound `[[on]]` handlers run detached with event JSON on stdin and log to `local/handlers.log`.

**Carry-over from M3:** `history.py` records `change.recorded`/`guide.behind` via `events._record` only, never `events._notify`; route them through the notify/handler path so `[[on]]` and `notify.events` see them.

---

## Out of Scope (Post-v2.0)
Deferred per `DECISIONS.md` (do not implement in v2.0):
- `cursor-agent` harness, standalone GUI frontend, GitHub forge adapter.
- Merger chat / conflict resolution helper.
- Automatic linting via `file.edited` handlers.
- Opt-in `consult_planner` worker tool.
