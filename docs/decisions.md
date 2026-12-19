# wavedev decisions

These are the choices behind wavedev and why they matter. See the [design](design.md) for how wavedev works and the [roadmap](../ROADMAP.md) for what comes next.

## Goal

wavedev is a bet on **generality, extensibility, and extreme user adaptation** over a tiny, boring core. It starts with a human-in-the-loop entrypoint — parallel, long-lived agent chats around one shared wave (`00_index.md` plus numbered guides `NN_*.md`) that you talk to directly — and gives you the file-based primitives to reshape and progressively automate your workflow on your own terms, from wave to wave and guide to guide, without locking into one harness or one methodology.

## Principles

- **Human-in-the-loop entrypoint, progressive automation by choice.** Direct parallel chats are where wavedev starts, not a rigid ceiling. Nothing runs behind the user's back by default, yet every piece (layered config, profiles, customizable prompts, one-shot triggers, `events.jsonl`, outbound handlers, adapters) is explicit and composable so users can automate more of their workflow over time as their trust and practices evolve.
- **Generality and extreme adaptation over opinionated pipelines.** Keep the core small, file-based, and workflow-agnostic; push methodology, taste, and automation into user-modifiable config, prompts, skills, and single-file adapters that both humans and agents can extend without fighting the core.
- **Coordinate around chats, never inside them.** Leave work inside a chat to the agent and its subagents.
- **Keep intent in the files, and let scope evolve.** The user writes guides with the planner; workers ask questions in their own chats, and the planner can help interpret and answer them consistently with the rest of the wave. Mid-wave scope changes stay possible and audited (what changed, why, and how it links to sessions and commits), while guides describe the work rather than logging every thought.

## Architecture

- **Core** owns the wave and guide model, lifecycle, event bus, git operations and state store. It works through adapter interfaces rather than depending on specific harnesses or frontends.
- **Small footprint as a product goal:** keep the codebase compact (~3.7k LOC, single `PyYAML` runtime dependency, single-file ~50–220 LOC adapters) so users and their agents can read, customize, or write new adapters in one session.
- **Adapters** are Python modules. Built-in and user adapters follow the same contracts so users can add integrations without changing the core.
  - Harness adapters connect wavedev to coding agents: `claude`, `codex` and `omp`.
  - Frontend adapters host interactive chats: `tmux`, `tern` and `none`.
  - **Outbound integrations & future extensions:** simple reactive sync (notifications, Notion/Linear/Slack status updates) runs today via `[[on]]` shell handlers. Planned `extension` adapters (`M14`) add ordered `events.jsonl` cursor catch-up, isolated `.wavedev/ext/<name>.json` state, and optional role-scoped tools without introducing a daemon or coupling `core/` to any tracker or forge.
- **No frontend** (`none`) is deliberately minimal. The user opens chats in a terminal and types messages there. wavedev tracks the chats but cannot type into them, even when they are open. Use tmux for a lightweight frontend with message delivery.
- **Packaging, versioning & licensing:** `pyproject.toml` with Python ≥ 3.11 and `PyYAML` as the sole runtime dependency. wavedev is in beta and follows **Semantic Versioning** for `0.x`: minor releases may change CLI, config and adapter contracts, and patch releases only fix bugs. Releases 1.0.0–1.3.0 predate the beta renumbering and are yanked. Licensed under **Apache-2.0** so teams can adopt wavedev and write private internal adapters importing `wavedev.core` with zero copyleft friction, while keeping an explicit patent grant and modified-file attribution.
- **Same-UID trust model:** wavedev is daemonless and runs under the user's UID, so environment checks (`WAVEDEV_CHAT`) are guardrails against accidental agent calls and sandboxed MCP escapes, never adversarial OS isolation. For that reason, `sh` triggers are human-CLI only (no brittle agent approval gate), and `setup`/`init`/`doctor` load only built-ins and `~/.config/wavedev/adapters/`, never untrusted repo `adapters_path` plugins.

## Installation & onboarding

- **Agent-native setup and operation:** wavedev bundles three skills. `wavedev` lets users start a wave, adopt the current chat as its planner, or operate a wave from any chat without memorizing CLI syntax. `wavedev-onboarding` audits installed tools, non-secret harness configs, personal rules/skills, and repo conventions to design a config with the user instead of a TUI wizard. `wavedev-adapter` scaffolds custom single-file adapters.
- **Single idempotent entry point:** `wavedev init` installs/refreshes bundled skills, runs `setup()` for configured trusted harnesses, and runs `wavedev doctor` (which detects stale skills and gives first-run guidance when unconfigured).
- **Auditable bootstrapper:** `install.sh` is a thin POSIX `sh` script pinned to the release's PyPI version (`WAVEDEV_VERSION`, with `WAVEDEV_SRC` for local/git checkouts), supporting `--dry-run` and a `uv` → `pipx` → stdlib `venv` fallback. It never uses `sudo` and never edits shell rc files.

## Lifecycle

- A guide's lifecycle is **observed, not driven**. Hooks report progress. The worker explicitly signals completion.
- A chat's current launch owns its session and transcript. A resume need not keep the same native session ID, and a delayed hook from an older launch must not make `ask` or transcript export use stale state.
- wavedev moves chats forward only at the user's request. For example: “When 02 finishes, review 01 and 02 together and send each worker its findings.”
  - The manager can turn a request into a **one-shot trigger** stored in the wave (`wavedev when 02 done -- …`). Triggers are active immediately. The user can list or cancel them.
  - Agent tools can register only wavedev commands (`run`). Check the public command name at registration so a whole command accidentally passed as one token fails before it can dispatch. Shell triggers (`sh`) run unattended outside the harness sandbox, so only a human should register them with `wavedev when … --sh` outside a managed chat.
  - The process that records the event runs the trigger. This supports explicit sequences without a workflow engine or a supervisor process.

## Roles

- **Planner**: the keeper of the user's intent across the whole wave.
  - It curates the index and guides.
  - It can use all coordination tools, including sending guide updates to affected workers.
  - Both ways of starting a planner produce a tracked chat:
    - `wavedev plan` starts a new planner and creates the wave if needed. The directory can be empty.
    - `wavedev up` adopts an existing conversation. Exit the chat to hand it off to wavedev, or run `wavedev enter` after exiting if automatic handoff is unavailable or disabled.
  - On tmux and Tern, `plan` and `enter` bring the planner and manager into the same session as the workers and focus the planner. The manager starts by default (`auto_manager = true`); use `--no-manager` to skip it once. With `frontend = "none"`, resume an adopted planner with `wavedev open planner`.
- **Manager**: a fresh chat on a cheaper model by default. It starts with the manager instructions, wave index and status, not a copy of the planner's conversation. Its tasks include:
  - starting chats and arranging layouts
  - routing findings
  - writing commit messages when asked
  - carrying out short sequences the user describes
- **Workers and reviewers**: normally one chat per guide or review. The user talks to each one directly. Native plan approval keeps the worker running unless its impl launch settings or handoff includes require a relaunch. Explicit `impl` leaves the harness's plan UI by relaunching. A harness switch or a legacy plan chat moving from the project checkout to an isolated worktree starts a fresh impl chat, with a link to the captured plan when available; resuming could otherwise bring it back to the wrong folder.
- Worker questions reach the planner by **pull**. At the user's request, the planner checks the worker's guide, status and current question. Harness adapters provide structured questions and options where possible. If there is no recorded question, wavedev asks the frontend for the worker's screen.
- The planner's instructions require it to draft an answer and get the user's approval before sending it. This is a rule for the planner, not an approval dialog in `send`.
  - For an open question form (`question.kind == "form"`), `send` dismisses the form and sends all answers as one message. Profiles can disable forms with `question_forms = false`. They are on by default.
  - Ordinary `send` refuses plans and permissions. Typing into a plan review can approve it accidentally. Explicit `--revise-plan` uses native refinement, not terminal input, and leaves the plan unapproved. Only omp with the updated extension supports it; elsewhere give feedback in the worker's terminal. Use `impl` only after user approval, and leave permission decisions to the user in the terminal.
  - Sends are serialized per chat and wait for the current launch to start. An ordinary live send needs evidence of submission, not just a successful paste or a status change. A best-effort attempt to a busy harness without immediate submit support, or resuming a closed chat with a launch prompt, is recorded as unconfirmed.
- A guide edit can leave its worker behind. wavedev sends the diff, reasons and optional note only on request, and only after every included change has a reason. Keeping a reasonless snapshot is useful for audit; sending it as an instruction is not.

## Completion ("done")

- A guide is done only on an **explicit signal from the agent**, checked by wavedev. Ending a turn never means done.
- Hooks report status (working, waiting or idle) and phase transitions such as plan approval. They do not decide whether the work is complete.
- For operational guides, `code_changes = false` in front matter or via `wavedev set` allows zero commits or an empty patch. The report is still required. Worker tools cannot change this setting.

## Agent tools

- The planner and manager get all coordination tools. Only workers get `report` and `done`, and only reviewers get `findings`. Each role submits its own work.
- Tools are exposed over MCP when the harness can register a server for a single launch, and as native tools otherwise (omp: through its extension).
- The CLI remains the interface for humans.

## Events

- **Inbound**: each harness adapter translates native hooks into a small shared event set.
- **Outbound**: user-configured handlers run on wavedev events.
- Adapters may also emit extra events under their own namespace (`<harness>.<event>`); the built-in adapters do not. The core never depends on them.
- `file.edited` is a shared event, mapped from each harness's edit tools. It records which files each guide's chats edited. Changes made through the shell are not seen.
- Hooks are registered per launch where the harness allows it. Codex only runs hooks that the user has trusted, so `wavedev setup codex` writes them once into `~/.codex/hooks.json`, where the user trusts them once. They do nothing unless the chat is managed by wavedev (`WAVEDEV_CHAT` is set).
- **Caller vs. event-subject env separation:** `WAVEDEV_CHAT` always identifies the *caller* running a wavedev process (enforcing role checks on mutating CLI commands), whereas `[[on]]` handlers and `sh` triggers receive `WAVEDEV_EVENT_CHAT` for the chat that emitted the event so trusted user handlers never inherit a worker's restricted role.
- By default, guide completion, review completion, and trigger dispatch or failure produce `[wavedev]` notices. Frontend status is independent of manager delivery, and the planner checks state through tools. The manager drains ordered events from a local cursor instead of relying on the timing of individual event callbacks. Deliver only to a ready, idle manager, without dismissing prompts. Defer if blocked before paste; once paste may have happened, log uncertainty and advance rather than risk a duplicate submission.
- Completion notices tell the manager where to read the report or findings, without requiring a lookup in wave state.

## Profiles (two levels)

- **Chat profiles** are not tied to roles. Planning and implementation can use different models or harnesses.
  - A profile selects a harness and model. It can add prompt content such as skill instructions, override the role's prompt template and pass through native `args`, `env` and `files`.
  - `config` supplies harness-specific settings: for example, `prewalk` in `omp.yml`, custom Claude hooks alongside wavedev's hooks, or Codex `-c` overrides.
- **Wave profiles** describe a way of working, such as a focus on user-facing details or on implementation. The resolved settings select one chat profile per role (`planner`, `manager`, `plan`, `impl`, `review`, `ask`). A wave profile can also skip planning (`plan = false`) or add outbound handlers (`[[on]]`).
- Both kinds of profile can be defined at every config layer. A guide can override its wave profile or individual settings in front matter.

## Defaults

- **Neutral defaults ≠ empty prompts:** shipped role prompts (`planner`, `manager`, `plan`, `impl`, `review`) include wavedev's own neutral workflow methodology (repo-first research, outcome-sized guides, read-only planning before approval, snapshot-based review, direction-only manager) so a fresh install is immediately productive.
- Prompt templates can be overridden per wave, directory, user, role, or chat profile. `wavedev prompts copy` leaves the originals untouched and puts editable copies in `~/.config/wavedev/prompts/`. Use `--dir` for a wave's `.wavedev/prompts/` or a shared `wavedev-prompts/` folder. Delete a copy to remove that override.
- Personal skills, rubrics, and taste (e.g. `ponytail`, `grill-me`) stay out of shipped defaults and belong in user config (`include` on a role override or chat profile).

## Git

- Isolation is `none` (the default), `wave` (one worktree per wave), or `guide` (one worktree and branch per guide).
- Isolation is configurable per wave and per guide, but fixed for a guide at `start`. Planning takes place in the same worktree as implementation; planning remains read-only. `set` refuses a wave profile change while the guide's worktree exists.
- Do not assume guides must run in parallel or in sequence. Some projects allow only one live environment at a time.
- Wave and guide worktrees use branches named `wavedev/<wave>/wave` and `wavedev/<wave>/<id>`. The extra `/wave` lets both modes coexist: git cannot store a `wavedev/<wave>` branch alongside `wavedev/<wave>/<id>`.
  - The default worktree directory is `<repo>/.wavedev-worktrees/<wave>/<id>` (or `…/<wave>/wave`). It is configurable. When the worktree directory is inside the repo, wavedev excludes it through the repo's `.git/info/exclude`.
  - The user or manager merges back with plain git. Nothing merges or disappears automatically. `wavedev worktree remove` keeps the branch unless explicitly asked to delete it.
- The base commit is taken when implementation starts: at plan approval, or at start when there is no plan step. If the start ref moved while planning, refresh only by fast-forwarding a clean, unadvanced worktree; otherwise the approval event explains why it stayed put.
- Commits:
  - The implementer commits its own work, following configurable `commit.rules`.
  - wavedev records the base and head. At `done`, it claims commits in that range that no guide has claimed yet.
  - The commit instruction can be disabled per wave or per guide. In that case, `done` saves any changes as a patch from the base commit to the working tree, including untracked files but excluding the wave directory.
  - The manager can commit on request. Its instructions require the user to confirm the paths first. wavedev proposes paths from `file.edited` and flags files edited by multiple guides as shared commit candidates.
  - A commit can be attributed to more than one guide, for files that several guides edited.
  - With isolation `none`, some git bookkeeping is left to the user (parallel guides, a dirty tree). wavedev does not go out of its way to solve attribution.

## Change audit

- Record guide and index edits, scope changes, and guides added, split, merged or dropped. Per-guide overrides made with `wavedev set` have their own settings history.
- Hand edits stay possible. The planner edits files directly and calls `record_change` with a reason. Drift detection catches unrecorded edits and flags them as “reason missing”.
- A change entry links the versions before and after the edit. It records a short reason and the author (user or chat) when known, and can link to the question that prompted the change.
- A worker's state records the guide version at plan start, plan approval, implementation start and completion, as applicable.
- Versions live in a **separate git repo**: its git dir is separate, and its working tree is the wave dir. By default it is `.wavedev/history.git`, so the wave stays self-contained. A setting can move it outside the wave dir. It never touches the project repo.
- The version store tracks every human-facing file: the index, the guides, reports, and findings.
- wavedev writes `.wavedev/.gitignore`, so a repo that tracks the wave dir ignores the version store and the machine-local state.
- wavedev saves versions at meaningful points, including worker starts, plan approvals, completion, explicit amendments, reports, findings and detected drift.
- **No separate decision log.** A decision becomes part of the wave when it lands in a guide or the index. The amendment's reason is the record. Smaller choices stay in the conversation and any exported transcript.
- Keep human-facing files to the index, guides, one report per guide and review findings. The index and guides are free-form. Agents submit reports and findings through tools that enforce their shape. Reports contain a short summary and checks run, not a file list. Keep machine state in `.wavedev/`.

## Guides

- A guide's ID is its filename number `NN` and never changes.
  - For a split, give the new guides the next free numbers and record `split_from`.
  - A merge keeps one guide and marks the others as dropped, with `merged_into`.
- A dropped guide stays in place, marked `status: dropped` with its reason in front matter. Every wavedev action respects that: `start` refuses to start it, triggers and reviews skip it, and status views hide it unless asked.
- `depends_on` is optional. Status shows the dependencies. Under `guide` isolation, a new branch starts from the first dependency's branch if available at guide start, or the project `HEAD` otherwise. Dependencies never schedule work.

## Reviews

- The review diff combines the guides' claimed commits or saved patches. Shared commits and identical patches appear only once.
- The reviewer gets the guide version each worker had at done.
- Findings keep the per-guide `## <id>` sections plus `## unrelated`, and the `findings` tool enforces that shape.

## State

- Keep waves file-based and self-contained by default. No SQLite. Separate shareable files from machine-local state such as pane handles, run scripts and hook errors.
- File locking keeps hooks and commands from overwriting one another's changes.
- Keep each guide's chat history (harness, role, model and session ID), approved plan when the harness supplies it, report, base and head commits, and commit claims.
- When a chat ends, wavedev exports its harness transcript into the wave in compressed form if available. Export can be disabled per wave.
- **Schema versioning and mid-wave migration:** independent of the package version, existing waves keep working across upgrades (including mid-wave). JSON state files carry `schema_version`, config files accept an optional `schema_version`, and append-only JSONL records use `v`. Readers upgrade older state in memory and reject unsupported newer versions. `wavedev migrate` locks the wave, validates the state and replaces each JSON file atomically without rewriting append-only logs.

## Configuration

Settings apply in this order, from lowest to highest priority (see [design §5](design.md#5-config)):

1. Shipped defaults.
2. User config (`~/.config/wavedev/config.toml`).
3. Directory-level `wavedev.toml` files. Walk up from the wave directory, stopping before `$HOME` or after a file with `root = true`. The nearest file wins, so waves can inherit project settings. (`waves_dir`, used to resolve bare wave names before a wave path exists, walks up from the current directory instead.)
4. Wave config (`.wavedev/config.toml`).
5. Guide front matter.
6. Per-guide runtime overrides (`wavedev set` or `start` overrides, stored in guide state).
7. Environment variables (`WAVEDEV_*`).
8. Command flags.

The `session` setting names the tmux or Tern session. The default, `wave-{wave}`, gives each wave its own session. Use `session = "current"` to keep the wave in the session you're already using.

Use `wavedev config [guide]` to inspect resolved roles and profiles and `wavedev docs` to browse the bundled reference. `set` and `start` can change a guide's chat profile, model, effort or harness for one role without changing shared defaults.
