# wavedev (v1.0): decisions

A fresh, standalone v1.0 rewrite with a clean break from the initial v0.1 PoC (`~/work/wavedev`): no migration from the PoC, and PoC waves finish on the PoC.
Open questions stay in the design chat until they are settled. This file records only settled decisions.

## Goal

An orchestrator that works with any harness, is easy to extend, and adapts to each user. It runs a **wave**: an index plus numbered plan guides, with each guide worked by its own agent chat. It must leave the user free to work differently from wave to wave and from guide to guide.

## Principles

- wavedev's value is the **parallel, long-lived chats the user talks to directly**. It is not automation.
- wavedev orchestrates *around* chats, never inside them. It does not recreate what one agent or its subagents already do.
- The user writes the guides with the planner. Workers ask the user questions in their own chats, and the user often turns to the planner to understand those questions and answer them in line with their intent.
- Scope changes and grows mid-wave. That must stay possible, and the changes must be recorded: what changed, why, and how it links to sessions and commits.
- Files are the source of truth for intent, and keeping them tidy is a priority: they must not become a dump of agent thoughts and decisions.

## Audience

- Phase 1: a cleaner tool for the author and a few colleagues.
- Later: a public repo that other developers can install.
- Stack: Python ≥ 3.11, packaged with `pyproject.toml`, installable with `uv tool install` or `pipx`. The only runtime dependency is PyYAML, for guide front matter (YAML between `---` lines).
- First release (`v1.0`) adapters:
  - harnesses: claude, codex, omp
  - frontends: tmux, tern, none
- Later: a GUI (frontend), and (deferred) cursor-agent (harness), GitHub (forge).

## Architecture

- **Core** owns:
  - the wave/guide model
  - the lifecycle
  - the event bus
  - git
  - the state store
- The core knows nothing about specific harnesses or frontends.
- **Adapters** plug into the core. Each adapter is one Python module, and built-in adapters ship the same way as user adapters. The kinds:
  - **Harness adapters**: claude, codex, cursor-agent, omp, …
  - **Frontend adapters**: where interactive chats live. tmux and tern first, a standalone GUI application later.
  - **Forge adapters**: GitHub in the future.
- **No frontend** (headless) is supported but minimal, and not a recommended way of working: tmux is the lightweight option. Chats run interactively in whatever terminal the user starts them from, and wavedev only tracks them. It never types into them, so sending a message to a chat that isn't running is refused ("open it first").

## Lifecycle

- A guide's lifecycle is **observed, not driven**: its state comes from hooks plus the explicit done signal.
- wavedev moves chats forward only when the user explicitly asks. Example: "when 02 finishes, review 01 and 02 together, then route each its findings."
  - Such requests become **one-shot triggers** stored in the wave state (`wavedev when 02 done -- …`). Usually the manager writes them from the user's words.
  - A trigger runs either a wavedev command or a shell command. Shell triggers run unattended, outside the harness's sandbox, so one created by an agent stays pending until the user approves it (`wavedev triggers approve N`). Triggers the user creates, and wavedev-command triggers, are active right away.
  - Whichever process records the event runs the trigger. Triggers can be listed and cancelled.
- No workflow engine and no supervisor process. An autonomous "software factory" flow is not a goal, but triggers keep it possible.

## Roles

- **Planner**: the keeper of the user's intent across the whole wave.
  - It curates the index and guides.
  - It has access to every wavedev tool. Example: after a guide changes, it can update the affected workers directly.
  - There are two equally supported ways in:
    - start a new planner chat on a wave directory, which may still be empty (the wave is created along with the planner)
    - turn an existing chat into the planner: `wavedev up` registers it in the wave and prints the command to run; the user exits the chat and runs that command, which resumes the same conversation inside the wave with the planner profile and tools
  - Either way the planner becomes a tracked chat.
- **Manager**: a fresh chat on a cheaper model, seeded with the manager instructions and the wave index and status. It is not a copy of the planner's conversation. It does mechanical work:
  - starting chats and arranging layouts
  - routing findings
  - writing commit messages when asked
  - carrying out short sequences the user describes
- **Workers and reviewers**: one chat per guide or review. The user talks to each one directly.
- Worker questions reach the planner by **pull**: the user asks the planner to help with a worker, and the planner fetches that worker's current question, guide, and status.
  - Each harness adapter decides how to read the question, structured where possible (questions plus options). If it can't, a built-in fallback reads the worker's screen.
- Answers: the planner drafts an answer, the user approves it in the planner chat, and then the planner sends it to the worker. Nothing is sent without the user's approval.
  - If the worker has a question form open (`question.kind == "form"`), wavedev dismisses it and sends the answers as one normal message.
  - Sending a message to a worker waiting on a proposed plan (`question.kind == "plan"`) or permission prompt (`question.kind == "permission"`) must **never** blindly dismiss or auto-approve it (harnesses differ — e.g. typing/Enter into an open `omp` plan review can auto-approve the plan). `send` refuses those states unless the user approves (`impl`) or handles them in the worker's terminal.
  - A profile may turn question forms off (`question_forms = false`; on by default).
- When a guide changes while its worker is active, wavedev flags the worker as behind and offers to send the update (a diff plus the reason). It never sends the update on its own.

## Completion ("done")

- A guide is done only on an **explicit signal from the agent**, checked by wavedev. Ending a turn never means done.
- Hooks only drive status (working/waiting/idle) and phase transitions (for example, plan approved).
- Operational / non-code guides are supported as an exception via `code_changes = false` (in guide front matter or `wavedev set`): `done` still requires a report, but allows zero commits / an empty patch. Workers cannot set this themselves.

## Agent tools

- Each chat gets only the tools its role needs. The manager and planner get all of them.
- Tools are exposed over MCP when the harness can register a server for a single launch, and as native tools otherwise (omp: through its extension).
- The CLI remains the interface for humans.

## Events

- **Inbound**: each harness adapter translates native hooks into a small shared event set.
- **Outbound**: user-configured handlers run on wavedev events.
- Adapters may also emit extra namespaced events (for example, `claude.PreCompact`). The core never depends on them.
- `file.edited` is a shared event, mapped from each harness's edit tools. It records which files each guide's chats edited. Changes made through the shell are not seen.
- Hooks are registered per launch where the harness allows it. Codex only runs hooks that the user has trusted, so `wavedev setup codex` writes them once into `~/.codex/hooks.json`, where the user trusts them once. They do nothing unless the chat is managed by wavedev (`WAVEDEV_CHAT` is set).
- `[wavedev]` notices (done, review finished, trigger fired or failed) go to the manager's pane (if there is one), the frontend's status display, and outbound handlers. They never go to the planner, which checks state through its tools.

## Profiles (two levels)

- **Chat profiles** are not tied to a role: any profile can serve any role (planner, manager, plan, impl, review, ask, …), so planning and implementing can use different models or harnesses.
  - Each sets the harness, model, prompt includes, skills, native passthrough (`args`, `env`, `files`), and harness-specific native config overrides (`config`, merged into e.g. `omp.yml` for features like `prewalk`, Claude `settings.json` + custom user hooks, or Codex `-c` overrides). The role's prompt template comes from the role.
  - A wave profile picks exactly one chat profile per role, and may include profile-scoped settings (`plan = false` to skip planning mode, `[[on]]` custom outbound hooks, etc.).
- **Wave profiles**, a higher level:
  - Each holds wavedev settings and picks the chat profile for each role.
  - They express an overall way of working. Examples:
    - focused on end-product and user-facing details
    - focused on implementation detail and a deep understanding of the product
- Both kinds of profile can be defined at every config layer.
- A guide can override its wave profile, or any single setting, in its front matter.

## Defaults

- The shipped defaults are neutral.
- Personal choices (ponytail, grill-me, ponytail-review, …) live in the user's own profiles.
- Prompt templates can be overridden.

## Git

- Isolation is `none` (the default), `wave` (one worktree per wave), or `guide` (one worktree and branch per guide).
- Isolation is configurable per wave and per guide. The user and the manager can change it through wavedev until the guide starts implementing. After that it is fixed.
- wavedev must not assume that guides can run in parallel (some projects allow only one live environment at a time) or that they must run in sequence.
- Under `wave` and `guide` isolation, wavedev creates worktrees and branches (`wavedev/<wave>/wave` for `wave`, `wavedev/<wave>/<id>` for `guide`; git cannot hold a `wavedev/<wave>` branch next to `wavedev/<wave>/<id>`, so both modes can mix in one wave) and removes them only when explicitly asked (`wavedev worktree remove`), never automatically.
  - Default location: `<repo>/.wavedev-worktrees/<wave>/<id>` (or `…/<wave>/wave` for `wave` isolation; configurable), hidden from git via the repo's `.git/info/exclude`.
  - Merging back is up to the user or the manager, with plain git.
- The base commit is taken when implementation starts: at plan approval, or at start when there is no plan step. This is the same moment isolation becomes fixed.
- Commits:
  - The implementer commits its own work, following configurable `commit.rules`.
  - wavedev records the commit range from the base commit to the head and checks it at done.
  - The commit instruction can be disabled per wave and per guide. When it is disabled, wavedev saves a patch file at done: the diff from the base commit to the working tree, including untracked files.
  - The manager can make commits when asked, but it never chooses which files go in a commit on its own. wavedev proposes paths from `file.edited`, marks files edited by more than one guide as candidates for a shared commit, and the user confirms the list.
  - A commit can be attributed to more than one guide, for files that several guides edited.
  - With isolation `none`, some git bookkeeping is left to the user (parallel guides, a dirty tree). wavedev does not go out of its way to solve attribution.

## Change audit

- Recorded changes:
  - edits to a guide's content
  - guides added, split, merged, or dropped
  - edits to the index or scope
  - decisions, where they can be identified
- Changes to per-guide settings (isolation, profile, commit) are recorded in that guide's own metadata history.
- Detection works two ways:
  - explicit amends, which carry a reason: the planner edits the file with its own edit tool, then records the change with its reason
  - drift detection, which catches edits that were never recorded (including hand edits) and flags them as "reason missing"
- Each entry records:
  - a one-line reason
  - the author (the user, a planner session, or a worker session)
  - links to the triggering question, when there is one
  - the guide version before and after
- Every guide has **versions**. A worker's state records the guide version current at each of these moments: plan start, plan approval, implementation start, and done.
- wavedev must not be obsessive about tracking: editing wave files by hand stays allowed.
- Versions live in a **separate git repo**: its git dir is separate, and its working tree is the wave dir. By default it is `.wavedev/history.git`, so the wave stays self-contained. A setting can move it outside the wave dir. It never touches the project repo.
- The version store tracks every human-facing file: the index, the guides, reports, and findings.
- wavedev writes `.wavedev/.gitignore`, so a repo that tracks the wave dir ignores the version store and the machine-local state.
- wavedev commits a version only at meaningful moments: when a worker reads a guide, at an explicit amend, when a report or findings file is written, and when it detects drift.
- **No separate decision log.** A decision counts only once it lands in a guide or the index through an amend, and the amend's reason is the record. Smaller choices stay in the exported transcripts.
- wavedev owns a fixed set of human-facing files: the index, the guides, one report per guide (a short summary plus the checks run, with no file list), and review findings. Guides and the index are free-form (edited directly, with changes recorded via `record_change` or caught as drift); reports and findings are written only through tools, which enforce their shape. Everything else lives in `.wavedev/`, which only machines write.

## Guides

- A guide's ID is its filename number `NN` and never changes.
  - A split creates guides with the next free numbers and records `split_from`.
  - A merge keeps one guide and marks the others as dropped, with `merged_into`.
- A dropped guide stays in place, marked `status: dropped` with its reason in front matter. Every wavedev action respects that: `start` refuses to start it, triggers and reviews skip it, and status views hide it unless asked.
- `depends_on` in front matter is optional. It is used only for status display and as the default base under `guide` isolation. It never schedules anything.

## Reviews

- The review diff is the union of the reviewed guides' commit ranges (the saved patch, for guides with commits off).
- The reviewer gets the guide version each worker had at done.
- Findings keep the per-guide `## <id>` sections plus `## unrelated`, and the `findings` tool enforces that shape.

## State

- Everything stays file-based: no SQLite, and each wave stays a self-contained directory.
- Shareable files are kept separate from machine-local state (panes, run scripts, hook errors).
- File locking prevents concurrent writers (hooks and commands) from clobbering each other.
- Each guide records:
  - its full session history (harness, role, model, session id)
  - the approved plan
  - the report
  - the commit range: base commit, head, and commits
- When a chat finishes or is closed, its harness transcript is exported into the wave (compressed). This can be turned off per wave.
- **Schema versioning & mid-wave migration:** Every persisted state file carries an explicit `schema_version` (and append-only JSONL records carry optional `v`; config files support optional `schema_version`). Readers stay backward-compatible with older versions (upgrading cleanly in memory) and fail fast on newer unsupported versions; `wavedev migrate` provides an explicit atomic upgrade path, safe even mid-wave.

## Configuration

- Everything is configurable, through config files or environment variables.
- From lowest to highest priority, settings come from:
  1. shipped defaults
  2. the user config (`~/.config/wavedev/config.toml`)
  3. directory-level `wavedev.toml` files, found by walking up from the wave dir like editorconfig (nearest wins; the walk stops at `$HOME` or at a file with `root = true`), so that waves created under a project's directory inherit a consistent setup
  4. the wave config (`.wavedev/config.toml`)
  5. the guide's front matter
  6. per-guide runtime overrides (`wavedev set`, stored in the guide's state)
  7. environment variables (`WAVEDEV_*`)
  8. command flags
- The tmux/Tern session name is chosen when the wave is created. The default is one session per wave (`wave-{wave}`).

## Planned Post-v1.0

- A merger chat, or some other helper, for conflicts when merging guide or wave branches.
- An opt-in `consult_planner` worker tool (`consult_planner = false` by default, overridable per wave or per guide via front matter / `wavedev set`). Workers query a read-only **forked** copy of the planner (never the live planner session) so worker implementation chatter cannot pollute the planner's context window.
- A standalone GUI frontend adapter.

## Deferred (Out of Scope)

- `cursor-agent` harness and GitHub forge adapter.
- Automatic linting and similar checks driven by `file.edited`, through outbound handlers.
