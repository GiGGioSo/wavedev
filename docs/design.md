# wavedev design

This document explains how wavedev tracks guides, runs chats and coordinates work across a wave.
See [Design decisions](decisions.md) for the reasoning behind it.

## 1. Vocabulary

| Term | Meaning |
|---|---|
| wave | A directory with an index (`00_*.md`) and plan guides (`NN_*.md`). |
| guide | One unit of work. Its ID is the `NN` filename prefix, and it never changes. |
| chat | A tracked conversation with a harness. Its role is `planner`, `manager`, `plan`, `impl`, or `review`. A guide's plan and implementation usually share a chat. `ask` is a temporary role for a read-only fork. |
| chat profile | Harness, model, prompt includes, and native passthrough. It is not tied to a role; a wave profile picks one for each role. |
| wave profile | A named bundle of config keys, including `roles.<role> = "<chat profile>"`. |
| frontend | Where interactive chats live: `tmux`, `tern`, or the current terminal (`none`). |
| harness | The agent CLI: `claude`, `codex`, or `omp`. |
| version | A snapshot of a guide (or the index) in the wave's version store. Shown as `vN` for each guide. |
| change | An entry in the audit log: what changed, why, who changed it, and links. |
| trigger | A one-shot rule that runs a wavedev or shell command when an event matches. |

## 2. Code layout

```
pyproject.toml                 # [project.scripts] wavedev = "wavedev.cli:main"; requires-python >= 3.11; dependencies = ["PyYAML"]
src/wavedev/
  __main__.py                  # python -m wavedev
  cli.py                       # argparse, setup and diagnostics, skills, commands, hook/mcp/tool entry points
  core/
    wave.py                    # find the wave, load the index and guides, YAML front matter, guide IDs, dropped status
    store.py                   # JSON/JSONL files, fcntl.flock, atomic replace
    migrate.py                 # schema checks, compatibility and state migration
    config.py                  # config layers, profile expansion, env, flags
    events.py                  # emit(): append the event, update state, run triggers, outbound handlers, notices
    guides.py                  # guide state transitions (observed lifecycle), done check
    chats.py                   # launch/resume/send/ask/close through the adapters
    reviews.py                 # review snapshots, diffs, findings and routing
    history.py                 # version store (separate git dir), drift detection, changes.jsonl
    git.py                     # base/head, ranges, commit claiming, patch, worktrees
    tools.py                   # tool definitions, implementations, and role → tool table
    mcp.py                     # stdio MCP server (JSON-RPC 2.0) exposing one chat's tools
    triggers.py                # register, match and dispatch one-shot triggers
    runner.py                  # run triggers, outbound handlers and manager notice delivery outside the wave lock
    prompts.py                 # template lookup: wave > dir layers > user > shipped
  adapters/
    harness/{claude,codex,omp}.py
    frontend/{tmux,tern,none}.py
  data/
    defaults.toml
    prompts/{planner,manager,plan,impl,review,ask,findings,guide-update,answer}.md
    omp/wavedev.ts             # omp extension: hooks + native tools
    skills/                    # wavedev, wavedev-onboarding, and wavedev-adapter
```

Adapters live in `harness/` or `frontend/` under each adapter directory. wavedev looks for `<name>.py` in `adapters_path` (last entry first, relative to the wave), then in `~/.config/wavedev/adapters/`, then in the built-ins. The first match wins. Only use adapter directories you trust: wavedev executes their Python code.

## 3. A wave on disk

```
<wave>/
  00_index.md
  01_auth.md                   # guides: markdown with optional --- YAML front matter ---
  reports/01.md                # written only through the `report` tool
  findings/R1.md               # written only through the `findings` tool
  .wavedev/
    .gitignore                 # history.git/ and local/ (also transcripts/ if share_transcripts = false)
    config.toml                # wave config layer
    wave.json                  # id, created, repo, planner and manager chat IDs, last_trigger when used
    guides/01.json             # guide state (§4.2)
    chats/01-a.json            # chat records (§4.3); IDs: <guide>-<letter>, planner, manager, R1 (`ask` forks get no record)
    reviews/R1.json, R1.diff   # review records (§4.7)
    plans/01.md                # approved plan, if the harness supplied the text
    patches/01.patch           # non-empty patch saved at done when commit.instruct = false
    transcripts/01-a.jsonl.gz  # exported on chat end if enabled and the source is available
    events.jsonl               # every event, append-only
    changes.jsonl              # audit entries, append-only
    triggers.json
    history.git/               # version store (default location, `history_dir` to move it)
    local/                     # this machine only: frontend handles, harness transcript paths, run scripts, locks, logs
      handles.json             # chat ID → frontend, handle, launch ID, transcript path, handoff state; manager notice cursor
      run/<chat>.sh, hook-errors.log, handlers.log, triggers.log
```

Git ignores `local/` and the default `history.git/`. A clone does not include live handles, run scripts or the version store. Copy the store separately to preserve the snapshots referenced by guide and review records. If the project moves, set `repo` in config. wavedev remaps chat working directories under the original repo to the new location.

**Wave discovery (CLI):** `--wave <path>` takes precedence over `WAVEDEV_WAVE`. Otherwise wavedev walks up from the current directory looking for `.wavedev/wave.json`, then checks `<repo-git-dir>/wavedev`. `plan`, `up` and `use <wave_dir>` write this active-wave pointer in a Git repo.

## 4. Schemas
The examples show the payloads used by core, without the on-disk version fields and wrappers described in §4.8. SHAs are abbreviated.

### 4.1 Guide front matter

The front matter is YAML between `---` lines, read with PyYAML's `safe_load`. That is the convention GitHub, Obsidian and agents already use. PyYAML is wavedev's only runtime dependency, installed automatically by `uv tool install`/`pipx`.

```yaml
---
status: active                 # active | dropped
dropped_reason: ""
merged_into: ""                # set when a merge dropped this guide
split_from: ""                 # set on guides created by a split
depends_on: ["01"]             # display + default base under guide isolation; never schedules
profile: deep                  # wave profile for this guide
isolation: guide               # any other config key overrides config for this guide
commit:
  instruct: false
---
```

`depends_on`, `merged_into`, `split_from`, `status` and `dropped_reason` are reserved metadata keys. Every other key is a config layer for this guide. `00` is reserved for the index (`00_*.md`); guides use `01`–`99` (`^(?!00)\d{2}_.*\.md$`), and duplicate `NN` prefixes are an error on load. Guide IDs are normalized to two-digit strings, because YAML reads an unquoted `01` as the integer 1. wavedev itself writes only `status`, `dropped_reason`, `merged_into` and `split_from` to front matter, as line-level edits of those top-level keys, so the user's comments and formatting survive. Per-guide runtime setting changes (`wavedev set`) are stored in `guides/NN.json` (`overrides`), not in front matter.

### 4.2 Guide state: `.wavedev/guides/NN.json`

```jsonc
{
  "id": "03",
  "phase": "impl",                         // todo | plan | impl | done   (dropped comes from front matter)
  "chats": ["03-a"],                       // in order; the last one is the latest worker
  "isolation": "none",                     // fixed when the guide starts
  "worktree": null, "branch": null,        // worktree relative to worktrees_dir
  "base": "a1b2c3d",                       // taken when implementation starts
  "head": "e4f5678",                       // recorded at done
  "commits": [{"sha": "e4f5678", "shared_with": ["02"]}],
  "patch": null,
  "seen": {"plan_start": "1a2b3c4", "plan_approved": "5d6e7f8", "impl_start": "5d6e7f8", "done": null, "last_sent": "5d6e7f8"},
  "edited": {"src/auth.py": ["03-a"]},    // from file.edited
  "reviews": ["R1"],
  "overrides": {"isolation": "none"},      // written by `wavedev set`; config layer above front matter
  "settings_history": [{"ts": "…", "key": "isolation", "from": "guide", "to": "none", "by": "manager"}]
}
```

`seen.*` stores the version store's commit SHA. Displays show `vN`, the count of history commits that touched this guide's file. A guide is **behind** when its current version differs from `seen.last_sent` (the version last sent, which can be unconfirmed). `commits[].shared_with` is updated symmetrically across all guides sharing a SHA on `wavedev commits --add/--remove`.

### 4.3 Chat record: `.wavedev/chats/<id>.json`

```json
{"id": "03-a", "role": "impl", "guide": "03", "harness": "claude", "profile": "opus-deep",
 "model": "opus:high", "session": "6f1c…", "cwd": "/…/platform", "status": "waiting",
 "question": {"kind": "form", "items": [{"q": "…", "options": ["…"]}]},
 "started": "…", "ended": null, "transcript": null}
```

- Resuming a session keeps the same wavedev chat. Only the current launch can update its session and machine-local transcript source, whether through `chat.started` or a session switch within that launch.
- Switching harnesses between plan and implementation, or moving a legacy plan chat out of the main checkout, adds a chat to `guide.chats`. An `ask` fork creates no chat record.
- `status` is `working`, `waiting`, `idle`, or `exited`.
- `transcript` is the exported relative path (`.wavedev/transcripts/<id>.jsonl.gz`); the harness's machine-local source `transcript_path` lives in `local/handles.json`.

### 4.4 Change entry: `changes.jsonl`

```json
{"id": "C7", "ts": "…", "kind": "amend", "guides": ["03"], "why": "API returns 409, not 400",
 "by": {"chat": "planner"}, "question": {"chat": "03-a", "event": 412},
 "versions": {"03": ["5d6e7f8", "9a0b1c2"]}, "split_from": null, "merged_into": null}
```

- `kind` is one of `amend`, `add`, `split`, `merge`, `drop`, `index`, or `drift`.
- `versions` maps each affected guide to `[before_sha, after_sha]` in `history.git` (displayed as `vN`).
- Drift entries have `why: null` and appear in `status` as *reason missing* until `wavedev why C7 "…"` appends `{"id":"C7","why":"…"}`. The log is append-only, and readers combine entries that share an ID.

### 4.5 Event: `events.jsonl`

```json
{"seq": 412, "ts": "…", "name": "chat.waiting", "guide": "03", "chat": "03-a",
 "data": {"kind": "permission", "question": "Allow this command?"}}
```

### 4.6 Trigger: `triggers.json`

```json
[{"id": 3, "when": {"event": "guide.done", "guides": ["01", "02"]},
  "run": ["review", "01", "02", "--route", "each"], "by": "manager", "created": "…"},
 {"id": 4, "when": {"event": "guide.done", "guides": ["03"]},
  "sh": "make deploy-staging", "by": "user", "created": "…"}]
```

- A trigger is removed under the wave lock before it runs. Dropped guides do not count. If all listed guides are dropped, wavedev rejects a new trigger or cancels an existing one without firing it.
- For `guide.done`, `plan.approved` and `review.done`, every remaining guide must meet the condition. wavedev checks on a matching event and on `change.recorded` for a listed guide, including a newly dropped one. Transient events such as `chat.idle` require exactly one guide.
- It has either `run` (argv: a public wavedev subcommand followed by separate argument tokens) or `sh` (a shell command). Registration validates the command name, not its arguments. Omit the `wavedev` prefix. CLI: `wavedev when 03 done -- review 03` or `wavedev when 03 done --sh 'make deploy-staging'`.
- `sh` triggers use the same runner as outbound handlers: `sh -c` in the wave `repo`, event JSON on stdin, `WAVEDEV_*` env, output in `local/triggers.log`, and a non-zero exit emits `trigger.failed`.
- Agents can register only `run` triggers. Shell commands run unattended outside the harness sandbox, so `--sh` is for the human CLI only and is refused when `WAVEDEV_CHAT` is set. This environment check guards against accidental invocation, not a process that can change its environment. Triggers are active immediately; there is no approval step.

### 4.7 Review record: `.wavedev/reviews/R<n>.json`

```jsonc
{
  "id": "R1",
  "guides": ["01", "02"],
  "chat": "R1",
  "status": "done",                        // open | done
  "versions": {"01": "5d6e7f8", "02": "8c9d0e1"},
  "route": "each",                         // none | each
  "counts": {"01": 2, "02": 0, "unrelated": 1},
  "findings_version": "9a0b1c2",
  "created": "…",
  "done": "…"
}
```

- `review` skips dropped guides and refuses an empty remaining set or any remaining guide not yet `done` (so `versions` always captures each reviewed guide's `seen.done` SHA).
- `findings(text)` requires one `## <id>` section per guide and one `## unrelated` section. It saves the findings and marks the review done before routing. Submission is final; the result includes the path to `findings/RN.md`.
- With `--route each`, wavedev sends each non-empty guide section to its worker. Successful delivery returns the guide to `impl`. Delivery errors are reported per guide. The unrelated section stays with the user or manager.
- `wavedev send <guide> --findings R<n>` sends the guide section from the saved `findings_version`.

### 4.8 Schema versioning & migration

wavedev accepts older state files and writes the current schema, so a wave can span an upgrade.

- **Persisted JSON state files** carry `"schema_version": 1`:
  - `.wavedev/wave.json`, `.wavedev/guides/NN.json`, `.wavedev/chats/<id>.json`, `.wavedev/reviews/R<n>.json`
  - `.wavedev/triggers.json`: wrapped as `{"schema_version": 1, "triggers": [...]}` (bare array read as `v0`)
  - `.wavedev/local/handles.json`: wrapped as `{"schema_version": 1, "handles": {...}}` (flat map read as `v0`)
- **Append-only JSONL logs** (`events.jsonl`, `changes.jsonl`): records carry `"v": 1` (omitted treated as `v1`), allowing mixed-version entries across mid-wave upgrades without rewriting history.
- **Config files** (`config.toml`, `wavedev.toml`, `~/.config/wavedev/config.toml`): optional top-level `schema_version = 1` (defaults to `1` when omitted).
- **Read / write rules (`core/migrate.py`):**
  - Missing `schema_version` on JSON state files is read as `v0` and upgraded in memory to the current schema.
  - A file with `schema_version > CURRENT` fails fast with an error naming the file and version, preventing silent corruption by an older binary.
  - New writes always stamp the current `schema_version`.
  - Readers hand callers the version-free payload (`schema_version` and `v` are stripped; `triggers`/`handles` unwrapped), so v0 and v1 files behave identically in memory.
  - `wavedev migrate` (CLI only) acquires the wave lock, reads and validates every state file first, then rewrites each one atomically (temp file + rename) at the current schema. A newer file aborts before any write. Running chats keep working mid-wave because every reader accepts both versions. JSONL logs and TOML configs are not rewritten.

## 5. Config

Layers, from lowest to highest priority:
1. shipped `defaults.toml`
2. `~/.config/wavedev/config.toml`
3. `wavedev.toml` files found by walking up from the wave dir; the farthest is applied first, and the walk stops at `$HOME` or at a file with `root = true` (`root` is a walk-only marker and is stripped before merging into config)
4. `.wavedev/config.toml`
5. the guide's front matter
6. per-guide runtime overrides (`guides/NN.json` `overrides`, written by `wavedev set` or `wavedev start`)
7. `WAVEDEV_<PATH>` environment variables (`__` separates nested keys, e.g. `WAVEDEV_FRONTEND`, `WAVEDEV_COMMIT__INSTRUCT`, `WAVEDEV_PROFILES__DEFAULT__ROLES__IMPL`; values are parsed as TOML, otherwise as a string). Context variables such as `WAVEDEV_WAVE`, `WAVEDEV_CHAT` and `WAVEDEV_REPO` are not config overrides.
8. command flags that override settings (action flags such as `send --revise-plan` select a command mode instead; see §6)

**Merge & profile resolution (two-pass):**
1. Merge `[profiles.*]` and `[chats.*]` definitions across all layers first (dicts deep-merge; lists replace across layers, except `[[on]]` appends).
2. Apply layers 1→8 in order: `profile = "<name>"` in any layer expands the merged `[profiles.<name>]` at that layer, *under* that layer's own explicit keys. Selecting the same profile again does not append its handlers twice.

`wavedev config [guide]` shows the merged settings, available profiles and effective chat, harness, model and prompt options for each role. For `plan`, `impl`, `review` or `ask`, use `wavedev set <guide> roles.<role> <chat>` to select a chat profile. `roles.<role>.model` and `roles.<role>.harness` override individual fields (stored under `role_overrides.<role>`) without changing the profile. For example, `wavedev set 03 roles.impl.model :medium` changes only effort. An empty string clears a role override.

Choose isolation before `start`, including for a guide that plans first. With a worktree in place, `set` refuses changes to the guide's wave profile; role-specific chat profile, model and harness overrides still apply at launch.

Set `include` and `prompt` under `[role_overrides.<role>]` in any config layer, or under `[profiles.<name>.role_overrides.<role>]` to scope them to a wave profile. Guide front matter can also supply a `role_overrides` mapping; `set` and `start --set` do not edit prompt options. An `include` list replaces the lower layer's list for the same key, just like a chat profile's `include`.

The [shipped defaults](../src/wavedev/data/defaults.toml) are:

```toml
frontend = "tmux"               # tmux | tern | none
session = "wave-{wave}"         # tmux/tern session name; {wave} is the wave directory name at creation
                                # "current" reuses the caller's frontend session
auto_manager = true             # start the manager alongside the planner on tmux and Tern
repo = ""                       # project repo path; "" = cwd when the wave is created
waves_dir = ""                  # base for bare names in plan, up and use; "" = cwd
                                # explicit paths stay literal; use prefers an existing local wave
add_dirs = []
plan = true                     # false: `start` enters `impl` directly, skipping the plan phase
code_changes = true             # false: operational/non-code guide; done allows 0 commits / empty patch (report still required)
isolation = "none"              # none | wave | guide
worktrees_dir = "{repo}/.wavedev-worktrees/{wave}"
history_dir = ".wavedev/history.git"
transcripts = true
share_transcripts = true        # false: .wavedev/.gitignore also ignores transcripts/
profile = "default"

[commit]
instruct = true                 # tell the implementer to commit
rules = ""                      # text, or "@path/to/rules.md"

[notify]
manager = true
events = ["guide.done", "review.done", "trigger.fired", "trigger.failed"]

[profiles.default.roles]        # wave profile: role → chat profile
planner = "default"
manager = "cheap"
plan = "default"
impl = "default"
review = "default"
ask = "default"

[chats.default]                 # chat profile
harness = "claude"
model = "opus:high"
include = []                    # extra prompt files appended to the role prompt ("@path"); this is how skills and personal rules get in
prompt = ""                     # replaces the role template ("@path"); empty = role template
question_forms = true           # false: the adapter disables the harness's question form tool
args = []                       # native passthrough
env = {}
files = {}                      # {"<relative name>": "@path or text"}: written to local/run/<chat>/; reference them as {files}/<relative name> inside args
config = {}                     # harness-native config deep-merged at launch (e.g. omp.yml keys like prewalk, claude settings.json + custom hooks, codex -c overrides)

[chats.cheap]
harness = "claude"
model = "haiku"
```

Set `waves_dir` in `~/.config/wavedev/config.toml`, a `wavedev.toml` walking up from the current directory, or `WAVEDEV_WAVES_DIR` (relative values resolve against the current directory). Because no wave exists yet when resolving a bare name, `waves_dir` is looked up from the current directory rather than the wave directory. With `waves_dir = "~/waves"`, `wavedev plan auth` creates `~/waves/auth`, while `wavedev plan ./auth` still creates a wave in the current directory.

`notify.events` uses case-sensitive event globs for frontend status and manager notices. `notify.manager = false` pauses manager delivery without consuming its cursor; it does not disable frontend status or handlers (see §7).

Optional settings, not enabled by default:

```toml
adapters_path = []              # extra adapter dirs ({harness,frontend}/<name>.py), relative to the wave; searched last-first

[[on]]                          # outbound handlers; fire-and-forget, event JSON on stdin
event = "guide.done"            # accepts globs such as "guide.*"
run = "ntfy publish wave '{guide} done'"

[harness.omp.providers]         # longest matching model prefix selects the provider order
opus = ["anthropic"]
gpt = ["openai", "openai-codex"]

[role_overrides.impl]
include = ["@/absolute/path/to/impl-rules.md"]
```

Handlers run in the wave's project repo outside the harness sandbox. Enable them only in trusted wave, directory, user, or environment configuration. Handlers and triggers receive the event on stdin and `WAVEDEV_WAVE`, `WAVEDEV_REPO`, `WAVEDEV_EVENT`, `WAVEDEV_GUIDE`, and, for chat events, `WAVEDEV_EVENT_CHAT` in the environment. Only `run` triggers created by a chat get `WAVEDEV_CHAT`, identifying the creator for role checks. The optional `{guide}` substitution is a two-digit guide ID or empty. Handler output goes to `.wavedev/local/handlers.log`.

## 6. Lifecycle

```mermaid
stateDiagram-v2
  [*] --> todo
  todo --> plan: start
  todo --> impl: start (plan step skipped)
  plan --> impl: plan.approved, or `impl` command
  impl --> done: done tool + check passes
  done --> impl: findings or messages sent
  todo --> dropped
  plan --> dropped
  impl --> dropped
```

- Phases change only through observed events or explicit commands.
- `start` fixes isolation and creates or reuses the worktree for `wave` or `guide` isolation. A worker launched in `plan` works read-only in that same directory.
- On entry to `impl`, wavedev records `base` (§12) and `seen.impl_start`. Native plan approval changes the role to `impl` without relaunching if the chat profile, model, harness and handoff includes do not require a different launch. An explicit `wavedev impl` forces the handoff so the harness leaves its plan UI.
- With the same harness and working directory, a relaunch resumes the existing chat. The approval message appends impl role and impl chat includes missing from the plan prompt, in that order and without duplicates. Those includes alone can trigger a resume.
- A harness switch starts a new impl chat. So does approving a legacy plan chat that started in the main checkout but needs a worktree: a native resume can return to the original directory. The new chat links to `.wavedev/plans/NN.md` if an approved plan was captured. The impl role and chat profile's `prompt` overrides apply only to a new impl chat, not a resumed plan chat.
- Sending findings, a guide update or a message to a `done` guide returns it to `impl`. A frontend with typing support resumes a closed chat to deliver the message.
- Dropped status comes from front matter, not the stored phase:
  - `start`, `impl`, `set` and `send` refuse a dropped guide
  - triggers and reviews skip it
  - `status` hides it unless `--all` is given

### Message delivery

Sends to the same chat are serialized. Before typing into a relaunched chat, wavedev waits up to 30 seconds for the current launch's `chat.started` (the harness's session-start hook). While waiting for hooks it must not hold the wave lock.

Ordinary `send` refuses pending plan or permission prompts. It uses the harness's dismissal keys (normally Escape) only for an open question form. For a live submit it pastes once, then presses Enter, retrying Enter alone with backoff unless the dialog changes. Confirmation requires `chat.prompt` from the current launch with `prompt` metadata matching the submitted text after normalization. A status-only `chat.prompt`, such as form dismissal, cannot confirm. Core keeps only the digest and event sequence locally, not the prompt text. If confirmation is expected but never arrives, the send fails without a `.sent` event.

A busy harness may not submit anything immediately. Claude and Codex get one attempt while busy, recorded with `confirmed: false`; omp declares `busy_prompt` and can confirm a submission while working. A closed chat is resumed with the message as its launch prompt; that is also recorded with `confirmed: false`, not as a confirmed submit.

Confirmation means the harness accepted the input, not that it finished the turn. Approving a plan can replace the process, so let queued messages reach the worker before handoff.

`wavedev send TARGET --revise-plan "feedback"` only addresses a live worker waiting on a pending plan. The built-in support is omp and requires a launch with the updated wavedev extension. It uses native refinement, never terminal keys or a resume, and leaves the worker in `plan` without approving the plan or advancing `seen.last_sent`. Permissions are not eligible. Use the worker's terminal on unsupported harnesses; if confirmation is missing, inspect the chat before retrying.

The sender publishes an expiring local request scoped to the current launch and session. The extension binds it to the native review and acknowledges only after both native refinement and the exact feedback user message are observed. Request and receipt files are transient under `local/run/<chat>/`; shared events carry neither the feedback nor request or review IDs.

### Done check (the `done` tool)

1. The caller is the latest worker for an active guide in `impl`. A report exists. The `report` tool requires two non-empty sections, `## Summary` followed by `## Checks`.
2. With `commit.instruct = true`:
   - Commits in `base..HEAD` that no other guide has claimed get claimed. At least one total claimed commit is required unless `code_changes = false` (on re-entry from `done` → `impl`, prior claimed commits also satisfy this if no new commits were needed).
   - The guide's `edited` files must have no uncommitted changes.
   - Concurrent guides in the same checkout or shared worktree can claim each other's commits. Use `isolation = "guide"` or fix attribution with `wavedev commits 03 --add/--remove <sha>`.
3. With `commit.instruct = false`:
   - wavedev saves the diff from `base` to the working tree in `patches/NN.patch`. It includes non-ignored untracked files but excludes the wave directory. An empty diff fails unless `code_changes = false`, in which case wavedev keeps no patch.
   - A shared working tree can include other guides' changes in the patch. Use `guide` isolation to keep patches separate.
4. `head` is recorded, a version snapshot is taken (`seen.done`), the phase becomes `done`, and `guide.done` is emitted.
   The result includes the `report` path and `auto_claimed` SHAs from this completion, if any.

If the check fails, the tool returns the reasons to the agent and nothing changes.

## 7. Events

| Event | Emitted by | Data |
|---|---|---|
| `chat.started` | adapter | `session`; a `transcript_path` supplied by the hook is kept only in local state |
| `chat.prompt` | adapter | Optional `prompt` is transient, omitted from the log and supplied only for actual submission; status-only events do not confirm a send |
| `chat.idle` | adapter (turn ended) | `last_message` if available |
| `chat.waiting` | adapter | `question` (structured or text), `kind`: `form` or `permission` |
| `plan.proposed` | adapter | `plan` text if available; sets the chat to waiting with `kind = plan` |
| `plan.approved` | adapter, or the `impl` command | `plan` text if available; `worktree_refresh` explains a skipped refresh when the current start ref differs (§12) |
| `file.edited` | adapter | `paths` |
| `chat.ended` | launch script on process exit, `prune` or replacement with a new chat | |
| `chat.session_switched` | adapter (omp: a new session inside the same process, e.g. plan approval) | `previous_session`, `session`; applied only for the current launch and when `previous_session` matches the chat's session |
| `wave.created`, `guide.behind` | core | |
| `guide.started`, `guide.done` | core | `phase`, `chat`, `by` and initial `worktree_start` SHA for isolated planning on start; `head`, `auto_claimed` (newly auto-claimed SHAs) on completion |
| `change.recorded` | core | `id`, `kind`, `guides` |
| `message.sent`, `findings.sent`, `guide_update.sent` | core | `by`, `confirmed` (boolean), plus `revise_plan: true` for confirmed plan feedback, `review` for findings or `version` for updates |
| `review.started`, `review.done` | core | `guides`, plus `by` on start or `counts` on completion |
| `commit.claimed` | core | `commits`: newly claimed SHAs |
| `trigger.fired`, `trigger.failed` | core | trigger ID, plus error or exit code on failure |
| `<harness>.<Native>` | adapter, optional (none built in) | adapter-defined; core never depends on them |

`emit()` does the following, in order and under the wave lock:
1. Append the event.
2. Update state.
3. Collect and remove the triggers that now match (removing under the lock prevents concurrent events from double-firing a trigger).

After releasing the lock, wavedev starts matching triggers and outbound handlers in detached processes. It does not wait for them to finish. For events matching `notify.events`, it updates the frontend status display if supported and, with `notify.manager` enabled, wakes a detached manager deliverer. Manager `chat.idle` and `chat.started` also wake it when enabled, independent of the filter. The manager's own `chat.prompt` and `chat.idle` are not notice content. Notices never go to the planner.
Guide and review completion notices name the report or findings path. Guide notices also show any auto-claimed SHAs in short form.

The event log is the only notice queue. The manager's local handle stores `notified_seq`, seeded at registration. For an existing manager with no cursor, the first deliverer seeds it just before the event that woke it, so it includes that event without replaying older history. The cursor survives relaunches. Under the manager's send lock, the deliverer captures a committed event tail and filters unread events up to that tail using the current settings. Matching lines in that snapshot form one ordered message, with no batching timer.

Delivery requires a ready, idle manager on a live frontend that can type. A refusal before paste leaves the cursor unchanged for a later wake. Notices never dismiss prompts or resume a chat. A matching current-launch `chat.prompt` confirms delivery, with bounded Enter-only retries as for an ordinary send. Confirmation advances the cursor through the scanned tail; a scan with no matches also advances it. If paste may have begun and delivery is uncertain, wavedev logs the attempted sequence IDs and reason to `local/handlers.log`, advances through that tail and does not re-paste the batch. Inspect `wavedev peek manager` before intervening. There is no separate `message.sent` event or durable in-flight record for a process interrupted during delivery.

## 8. Harness adapter interface

```python
NAME = "claude"
CAPS = {"preset_session", "ask", "plan_mode", "question_forms", "plan_capture", "mcp"}

def launch(chat: Chat, mode: str, prompt: str | None) -> Launch:
    """mode: start | resume | ask.
    Returns Launch(argv, env, files). The adapter wires in its own hooks (to `wavedev hook <NAME> <native>`)
    and the chat's tools (`chat.tools`, served by `chat.mcp_argv`), deep-merging `chat.settings.get("config", {})`
    into native harness config (preserving wavedev hooks). For mode="resume" with chat.phase == "impl",
    the adapter leaves plan mode itself. mode="ask" returns a one-shot, read-only, forked query of
    `chat.session` whose stdout is the answer, with no wavedev hooks or tools; core writes `files` to a
    private temp dir and substitutes `{files}` in argv."""

def own_session(env: Mapping) -> str | None:
    """Session ID for `up`: CLAUDE_CODE_SESSION_ID, CODEX_THREAD_ID or PI_SESSION_ID."""

def translate(native: str, payload: dict, chat: Chat) -> list[dict]:
    """Return zero or more events (shared events from §7, or optional '<NAME>.<Native>' events),
    each with a name and a data dictionary."""

def dismiss_keys() -> list[str]:
    """Keys that close an open question form, e.g. ["Escape"]."""

def transcript(chat: Chat, transcript_path: str | None) -> Path | None:
    """Session file to export; core passes local/handles.json transcript_path (or None → harness lookup)."""

def setup() -> str:
    """Optional one-time machine setup, run by `wavedev setup <harness>` (codex only)."""

def doctor() -> list[str]:
    """Optional machine checks for `wavedev doctor`; one actionable problem per item (codex only)."""
```

Core reads `preset_session` (wavedev assigns the session ID), `ask` (read-only forks), `busy_prompt` (a busy harness submits immediately and emits the same prompt hook as an idle harness) and `revise_plan` (native, confirmed refinement of a pending plan; see §6). The other harness capabilities are descriptive.

`Chat` carries the chat ID, role, guide, phase, profile name, profile `settings`, model, session, `cwd`, `add_dirs`, wave path, `harness_settings` (the `[harness.<name>]` config table, e.g. `[harness.omp.providers]`) and local `transcript_path`. It also provides the allowed tool names (`tools`) and the command arrays `mcp_argv` and `hook_argv`. Adapters use these arrays to invoke the same wavedev installation as the parent process.

Hooks call `wavedev hook <harness> <native>` with JSON on stdin. The launch script sets `WAVEDEV_WAVE`, `WAVEDEV_CHAT` and `WAVEDEV_LAUNCH`. It calls the `exit` hook when the process exits. `chat.started` marks readiness and installs the reported session and transcript source only if `WAVEDEV_LAUNCH` matches the active launch in `local/handles.json`. An older launch cannot replace them or mark the new chat exited. Attach `prompt` metadata to `chat.prompt` only on actual submission, not on status changes such as form dismissal. Hook errors go to `local/hook-errors.log` rather than failing the agent.

### Built-in harnesses

| | Claude | Codex | omp |
|---|---|---|---|
| Session | Preset `--session-id` | `session_id` from `SessionStart` | `session_start` and `session_switch` from the extension |
| Hooks | Per-launch `--settings` JSON | User hooks installed by `wavedev setup codex` | `-e` loads `data/omp/wavedev.ts` |
| Tools | `--mcp-config` JSON | `-c mcp_servers.wavedev.*` with a 3,600-second tool timeout (runs outside the Codex sandbox) | Extension registers schemas from `wavedev tool --list` and calls `wavedev tool <name> --json` |
| Plan | `PreToolUse` and `PostToolUse` for `ExitPlanMode`, with `tool_input.plan` when available | No plan events. Use `wavedev impl <guide>` after approval to enter implementation. | `plan_review_requested` and `plan_review_resolved` with plan text; updated extension supports native feedback without approval |
| Questions | `AskUserQuestion` forms and permission notifications | `PermissionRequest` and, only when `default_mode_request_user_input` is on, `request_user_input` forms. `Interrupt` returns the chat to idle. | `ask` form HTML and tool approval requests |
| Edits | `PostToolUse` for `Edit`, `Write`, `MultiEdit` and `NotebookEdit` | `PostToolUse` for `apply_patch`, parsing paths from `tool_input.command` | `tool_execution_end` for successful edits and writes |
| Forms off | `--disallowedTools AskUserQuestion` | `-c tools.experimental_request_user_input.enabled=false` | `ask.enabled = false` in the launch config |
| Transcript | Hook `transcript_path` | Hook `transcript_path` or session lookup | Session file, also used for `--resume`; resuming can return to the session's original working directory |

**Codex setup.** `wavedev setup codex` merges wavedev hooks into `hooks.json` under `CODEX_HOME` (default `~/.codex`). Review and trust the commands in Codex `/hooks`. They do nothing unless `WAVEDEV_CHAT` is set. wavedev launches Codex with `--no-daemon` so hooks inherit the chat's environment.

**Folder trust.** Claude trusts a new folder inside an already-trusted folder without asking, so worktrees under the default `<repo>/.wavedev-worktrees/` inherit the repo's trust. Codex reads hooks for a linked worktree from the main checkout's project layer.

### Read-only forks

`ask(target, question)` needs a session ID. It uses `roles.ask` if that profile matches the target's harness, otherwise the target's own profile. The `ask.md` template wraps the question even when the profile specifies a replacement prompt.

The fork runs outside the wave lock in the target's working directory. Core strips `WAVEDEV_*` variables, omits profile `args` and writes adapter files to a private temporary directory. It returns the answer from stdout without registering a chat, event or handle, and never writes the target's session.

- Claude uses `--resume`, `--fork-session` and `--no-session-persistence`. It limits tools to `Read,Grep,Glob`, sets `--permission-mode dontAsk` and `--strict-mcp-config`, removes profile hooks and MCP servers, and disables hooks.
- Codex uses `exec fork --ephemeral --ignore-user-config --disable apps --skip-git-repo-check`. Because it ignores the user's `~/.codex` config (MCP servers, plugins, hooks), the profile `config` minus `mcp_servers` is the fork's whole Codex config. It sets `sandbox_mode = "read-only"` and `approval_policy = "never"`.
- omp resumes a temporary copy of the session file inside a temporary `--session-dir`, so a live omp holding the original is unaffected, and runs it with `--no-tools --tools read,grep,glob`. The extension exposes the wavedev tool as `wavedev_ask` to avoid a collision with omp's own `ask`.

## 9. Frontend adapter interface

```python
NAME = "tmux"
CAPS = {"type", "layout", "status", "respawn", "focus"}

def open(session, chat_id, label, argv, cwd) -> str | None: ...  # a handle; None = cannot open panes (none)
def respawn(handle, argv, cwd) -> str: ...                      # requires "respawn"; may return a new handle (tern)
def alive(handle) -> bool: ...
def type_text(handle, text, submit=True): ...                   # requires "type"
def keys(handle, *keys): ...                                    # requires "type"
def capture(handle, lines) -> str: ...                          # peek, and the question fallback
def close(handle): ...
def status(session, text): ...                                  # requires "status"
def own_handle(env, pid) -> str | None: ...                     # which pane this process runs in
def current_session(env) -> str | None: ...                     # caller's session name, if known, for session = "current"
def focus(handle): ...                                          # requires "focus"; select the chat's pane and session
def layout(mode, handles): ...                                  # requires "layout"
def doctor() -> list[str]: ...                                  # optional; replaces the PATH check in wavedev doctor
```

tmux supports all five capabilities above. Tern supports all except status. Both accept `tabs`, `side`, `stack` and `tiled` layouts.

For `send`, `type_text(handle, text, submit=False)` pastes without submitting and `keys(handle, "Enter")` submits the draft. Tern capture includes rendered surfaces; `peek` treats a blank capture as an error rather than returning an empty screen.

The `none` frontend opens no panes. `plan` runs the planner in the current terminal. `start`, `manager` and `review` print `wavedev open <chat>` for the user to run. `none` cannot type or capture the screen, so `send`, `peek` and the screen fallback for `question` are unavailable.

On any frontend, `wavedev open <chat>` runs the chat in the current terminal. It records the frontend's `own_handle` if available, otherwise a `none` handle containing the process ID and start time.

## 10. Tools

`core/tools.py` defines the tools, checks arguments and enforces chat roles. MCP (`wavedev mcp`) and the omp extension (`wavedev tool <name> --json`) expose the same tools. Most also have CLI commands. `commit_propose`, `commit`, `report` and `done` have no dedicated CLI command.

The `tool NAME --json` adapter command returns text in an envelope. Shell callers should use `wavedev question TARGET` or `wavedev events` for direct JSON output.

| Tool | planner | manager | plan/impl | review |
|---|---|---|---|---|
| `status`, `peek(target)`, `events`, `changes` | ✓ | ✓ | | |
| `config(guide?)`: resolved settings and profiles; `docs`: list, read or search reference pages | ✓ | ✓ | | |
| `manager()`: start the manager if not running | ✓ | ✓ | | |
| `question(target)`: structured, or the screen fallback | ✓ | ✓ | | |
| `send`: plain text, findings alone, a guide update with optional note, or pending plan feedback | ✓ | ✓ | | |
| `ask(target, question)` | ✓ | ✓ | | |
| `start(guides, profile?, plan?, isolation?, overrides?)`, `impl(guide)`, `review(guides, route?)` | ✓ | ✓ | | |
| `prune(chats?)`, `reopen(target)`, `layout(mode, chats?)` | ✓ | ✓ | | |
| `record_change(kind, guides, why, question?, split_from?, merged_into?)` | ✓ | ✓ | | |
| `why(change, text)` | ✓ | ✓ | | |
| `set(guide, key, value)`: per-guide setting (`guides/NN.json` `overrides`), history kept | ✓ | ✓ | | |
| `when(guides, event, run)`, `triggers`, `cancel_trigger` | ✓ | ✓ | | |
| `commit_propose(guide)`, `commit(guide, paths, message)`, `commits(guide, add/remove)` | ✓ | ✓ | | |
| `report(text)`: validate and save the worker's report | | | ✓ | |
| `done()`: run the done check for the worker's guide | | | ✓ | |
| `findings(text)`: validate findings and finish the caller's review | | | | ✓ |

Notes:
- **Target resolution:** `target` accepts either a chat ID (`03-a`, `planner`, `R1`) or a guide ID (`03`, resolved to that guide's latest chat).
- **`status` extras:** after guide rows, `status` lists missing change reasons, ongoing reviews, finished reviews whose chats have not exited, and chats waiting on a question (`kind`).
- **Guide settings:** `set` accepts `plan`, `code_changes`, `isolation`, `profile`, `commit.instruct` and the role keys in §5. `start` validates and saves settings for all selected guides before launching workers. Its `overrides` maps keys to strings, e.g. `{"roles.impl.model": ":medium"}`. Isolation is fixed at guide start, and `set` refuses wave profile changes while the guide's worktree exists.
- **`prune` and `reopen`:** `prune(chats?)` closes the specified chats, or only workers of done guides and finished reviewers when omitted. If a selected pane is already gone, prune records its exit so it no longer appears open. Closing triggers transcript export. `reopen(target)` reopens a closed chat's pane/session.
- **Recording an amend:** the planner edits guide files with its own edit tool, then calls `record_change`. That takes a version snapshot and writes the entry. An edit without a `record_change` call shows up as drift. Guides are free-form, so only reports and findings have their shape enforced.
- **Change kinds and results:** `record_change` lists and validates `amend`, `add`, `split`, `merge`, `drop` and `index` in the tool schema and CLI. When one call supplies reasons for multiple previously recorded changes, the response has the last change's fields plus `resolved`, the complete updated rows in resolution order. `resolved` is not stored in `changes.jsonl`.
- **Sending answers:** ordinary `send` refuses a pending plan or permission request, even if the pane appears closed. Use `impl` only after approval. Permission decisions stay in the worker's terminal. See §6 for form dismissal, submit confirmation and the separate plan feedback path.
- **Send modes:** send plain `text` alone, `findings` (a review ID) alone, `guide_update: true` with optional `text`, or `revise_plan: true` with nonblank feedback in `text`. With an update, the note follows the diff and reasons in one message (`wavedev send TARGET [TEXT ...] --guide-update`). Only plain text from the planner uses `answer.md`, which labels the answer as approved by the user.
- **User confirmation for `commit`:** the commit tool can't enforce it. The manager and planner prompts require showing `commit_propose` output and getting the user's OK first.

### Session and reference commands

- `wavedev enter [--no-manager]` opens or focuses the planner in the wave session and starts the manager if enabled.
- `wavedev config [guide] [--json]` inspects the resolved wave or guide configuration (§5).
- `wavedev docs [page | search words...] [--limit N] [--json]` lists bundled pages, reads one or searches their sections.

### Setup and maintenance commands

- `wavedev --version` (`-V`) prints the installed package version and exits.
- `wavedev init` runs `setup()` for configured harnesses that provide it, installs or refreshes the bundled skills, then runs `doctor` and returns its exit status. It is safe to repeat after upgrades. Without a wave or config file it skips harness setup.
- `wavedev skills path` prints the bundled skills directory. `wavedev skills install` replaces `wavedev`, `wavedev-onboarding` and `wavedev-adapter` in `~/.agents/skills` and, if their parent directories exist, `~/.claude/skills` and `~/.codex/skills`. `--dir <path>` selects a single destination instead.
- `wavedev prompts path` prints the bundled prompts directory. `wavedev prompts copy [NAME ...] [--dir DIR] [--force]` copies named templates (with or without `.md`), or all if none are named, and prints each written path. Before writing anything it rejects unknown names, destinations overlapping the bundled directory and, unless `--force` is given, existing target files.
- `wavedev setup <harness>` runs the adapter's setup directly. `setup`, `init` and `doctor` load only built-ins and user adapters, never project adapters from `adapters_path`. `doctor` reports project-only adapters as `SKIP`.
- `wavedev doctor` checks Git and flags stale or incomplete copies of the bundled skills in default destinations. It prints a `FAIL` line per problem, a summary and a next step. Any failure gives exit status 1.
  - **First run:** without a wave, user config, directory config or wave config, it lists which of `git`, `tmux`, `tern`, `claude`, `codex` and `omp` are on `PATH`. It requires at least one of `claude`, `codex` or `omp`, not the default Claude and tmux combination. It suggests `wavedev init` if the onboarding skill is missing, otherwise the onboarding skill itself.
  - **Configured:** it checks the frontend unless it is `none`, the chat profile for each role and the harnesses those profiles use. An adapter's `doctor()` replaces the generic binary check. Codex checks its binary, hooks and the presence of trust hashes in `config.toml`, not whether the hashes are current.
- `wavedev migrate` upgrades a wave's persisted state without rewriting logs or config (§4.8).

## 11. Version store and changes

- Every git call uses `git --git-dir=<history_dir> --work-tree=<wave>`.
- Tracked files: every human-facing file: `00_*.md`, `NN_*.md`, `reports/`, `findings/`. The store's `info/exclude` uses an allowlist (`*`, `!00_*.md`, `![0-9][0-9]_*.md`, `!reports/`, `!reports/*.md`, `!findings/`, `!findings/*.md`) so `.wavedev/` and stray scratch files are never tracked.
- **Snapshot moments:**
  - wave creation (baseline snapshot so pre-existing guides are not flagged as drift)
  - worker start, plan approval, implementation start, `done` and `send --guide-update`
  - `record_change`
  - `report` and `findings` tool calls
  - `status`
- **Drift check:** every snapshot, including the one `status` takes under the wave lock, commits unrecorded edits. An unrecorded edit to a guide or the index produces a `drift` entry with `why = null`. Reports and findings are versioned but do not produce change entries. wavedev attributes an edit to:
  - a chat, by scanning `file.edited` events in `events.jsonl` since the last snapshot (covering planner, manager, and workers)
  - otherwise the user
- `send 03 --guide-update` sends the diff `seen.last_sent..current` for 03's file, plus the `why` of each change in between and an optional note. If any included change lacks a nonblank reason, the snapshot stays recorded but nothing is sent and the checkpoint stays unchanged. Use `record_change` or `wavedev why` to supply reasons. The `guide_update.sent` event advances `seen.last_sent`, including when the send is recorded with `confirmed: false`.
- New guide files are detected as `add`.
- `record_change` with `kind = merge/drop` also writes the front matter (`status`, `merged_into`, `dropped_reason`).
- With `kind = split`, it sets `split_from` on the new guides.

## 12. Git (project repo)

- **Base:** `HEAD` of the guide's working tree when implementation starts, after any approval refresh. That is at plan approval, or at guide start if planning is skipped.
- **Worktrees:**
  - `wave` isolation: one worktree at `<worktrees_dir>/wave` on branch `wavedev/<wave>/wave` (not `wavedev/<wave>`: git cannot hold that ref next to `wavedev/<wave>/<id>`, so wave and guide isolation can mix in one wave).
  - `guide` isolation: `git worktree add <worktrees_dir>/<id> -b wavedev/<wave>/<id> <start>`, where `<start>` is the first `depends_on` guide's recorded branch if it exists, otherwise the project `HEAD`. Wavedev resolves the start ref when the guide starts; wave isolation starts from the project `HEAD`.
  - wavedev reuses existing worktrees and retained branches. If the worktrees directory is inside the repo, wavedev adds it to the common Git directory's `info/exclude`.
  - At approval, if the current start ref differs, wavedev fast-forwards the plan worktree only if its `HEAD` has not advanced from the initial `HEAD`, its working tree is clean, and the update is a fast-forward. Otherwise it keeps the checkout and includes the reason in `plan.approved` data as `worktree_refresh`. Refresh never merges dependencies or overwrites local edits.
- **Removal:** only by `wavedev worktree remove [<id>]` (omit `<id>` for `wave` isolation), never automatically. Branches are kept for merging unless `--delete-branch` is passed. Merging back is plain git.
- **Review diff:** `.wavedev/reviews/R1.diff` concatenates each guide's saved patch or the diffs of its claimed commits. Shared commits and identical patches appear only once. A guide with `code_changes = false` can contribute no diff. The reviewer still gets its guide and report at `seen.done`.

## 13. Main flows

| Flow | What happens |
|---|---|
| New wave + planner | `wavedev plan <wave_dir> [--repo R] [--profile P] [--session S] [--no-manager]` creates the directory if needed, initializes `.wavedev/` and the baseline snapshot, and sets the active-wave pointer in a Git repo. It saves the selected profile and frontend session, opens the planner and manager together, and focuses the planner. With `none`, only the planner runs in this terminal. |
| Switch active wave | `wavedev use <wave_dir>`: updates `<repo-git-dir>/wavedev` so subsequent CLI commands from the repo target that wave without `--wave`. |
| Adopt the current chat | Run `wavedev up <wave_dir> [--repo R] [--profile P] [--harness H] [--session ID] [--no-manager] [--no-handoff]` inside the chat. wavedev saves the selected profile, registers the detected or supplied harness session as planner and sets the active-wave pointer in a Git repo. If the planner profile uses a different harness, wavedev uses the first chat profile for the adopted harness and fails if there is none. |
| Resume after adoption | Exit the original chat. An armed handoff runs `wavedev enter` automatically. Otherwise run it manually after exit, or use `wavedev open planner` with `none`. On tmux and Tern, `enter` resumes the planner with wavedev tools, starts the manager if needed and focuses the planner in the wave session. Set `auto_manager = false` or pass `--no-manager` to skip automatic manager startup. |
| Manager | `wavedev manager`: a fresh chat seeded with the manager prompt, index and status. |
| Workers | `start 01 03` → a `plan` chat per guide in its chosen checkout or worktree (or `impl` when the profile sets `plan = false`). The user talks to it directly. |
| Worker question → planner | User: "help with 03" → the planner calls `question("03")`, explains, drafts. User approves → planner calls `send("03-a", answer)`. A decision becomes `record_change(amend, …, question=…)`. |
| Guide change | Planner edits + `record_change` with a reason → 03 is marked behind. The user (or the planner, on request) runs `send --guide-update`. |
| Sequences | `wavedev when 01 02 done -- review 01 02 --route each`; list with `wavedev triggers`, cancel with `wavedev cancel_trigger <id>`. |
| Close/export | `prune` or process exit emits `chat.ended`. When enabled and available, the transcript is compressed into `.wavedev/transcripts/`. |

## 14. Shipped prompts

wavedev ships neutral role templates for `planner`, `manager`, `plan`, `impl`, `review` and `ask`, plus message templates for `findings`, `guide-update` and `answer`. Each role template covers both tool/file rules and wavedev's core workflow (sizing and writing guides, planning before editing, verifying before `done`, reviewing against snapshots, and acting only on direction); personal skills and style rules stay in user profiles. The tools check report and findings structure; drift detection tracks unrecorded guide and index edits.

Template lookup starts in `.wavedev/prompts/`, then checks `wavedev-prompts/` from the wave directory upward, `~/.config/wavedev/prompts/` and finally the bundled templates. The directory walk uses the same boundaries as config lookup (§5).

Use `wavedev prompts path` to locate the originals and `wavedev prompts copy [NAME ...]` to edit copies in `~/.config/wavedev/prompts/`. For a narrower override, pass `--dir` with a wave or directory prompt folder. Delete the copy to resume normal lookup.

The first non-empty `prompt` wins: chat profile, then role override, then the template from normal lookup. `ask` always keeps its template. After the template, append the role's `include`, then the chat's `include`, then `commit.rules` for `plan` and `impl` when `commit.instruct` is true. Each entry accepts inline text or `@path`. Relative paths start at the wave directory.
