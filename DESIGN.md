# wavedev v1.0: design

`DECISIONS.md` records *what* was decided and *why*. This document describes *how* it gets built. Points that were not explicitly decided in the design chat and still need review are marked **[review]**. Facts not yet checked on a live harness are marked **[verify]**.

## 1. Vocabulary

| Term | Meaning |
|---|---|
| wave | A directory with an index (`00_*.md`) and plan guides (`NN_*.md`). |
| guide | One unit of work. Its ID is the `NN` filename prefix, and it never changes. |
| chat | One harness session that wavedev tracks. Each chat has a role: `planner`, `manager`, `plan`, `impl`, `review`, or `ask`. A guide's plan and impl usually share one chat. |
| chat profile | Harness, model, prompt includes, and native passthrough. It is not tied to a role; a wave profile picks one for each role. |
| wave profile | A named bundle of config keys, including `roles.<role> = "<chat profile>"`. |
| frontend | Where interactive chats live: `tmux`, `tern`, or `none` (later a GUI). |
| harness | The agent CLI: `claude`, `codex`, or `omp` (later cursor-agent). |
| version | A snapshot of a guide (or the index) in the wave's version store. Shown as `vN` for each guide. |
| change | An entry in the audit log: what changed, why, who changed it, and links. |
| trigger | A one-shot "when X happens, run this wavedev command". |

## 2. Code layout

```
pyproject.toml                 # [project.scripts] wavedev = "wavedev.cli:main"; requires-python >= 3.11; dependencies = ["PyYAML"]
src/wavedev/
  cli.py                       # argparse; human commands; internal entry points hook/mcp/tool
  core/
    wave.py                    # find the wave, load the index and guides, YAML front matter, guide IDs, dropped status
    store.py                   # JSON/JSONL files, fcntl.flock, atomic replace
    config.py                  # config layers, profile expansion, env, flags
    events.py                  # emit(): append the event, update state, run triggers, outbound handlers, notices
    guides.py                  # guide state transitions (observed lifecycle), done check
    chats.py                   # launch/resume/send/ask/close through the adapters
    history.py                 # version store (separate git dir), drift detection, changes.jsonl
    git.py                     # base/head, ranges, commit claiming, patch, worktrees
    tools.py                   # tool definitions, implementations, and role → tool table
    mcp.py                     # stdio MCP server (JSON-RPC 2.0) exposing one chat's tools
    triggers.py
    prompts.py                 # template lookup: wave > dir layers > user > shipped
  adapters/
    harness/{claude,codex,omp}.py
    frontend/{tmux,tern,none}.py
  data/
    defaults.toml
    prompts/{planner,manager,plan,impl,review,ask,findings,guide-update,answer}.md
    omp/wavedev.ts             # omp extension: hooks + native tools
```

Adapters are loaded from built-ins first, then from `~/.config/wavedev/adapters/{harness,frontend}/*.py`, then from any `adapters_path` entries in config. A user adapter with the same name replaces the built-in one.

## 3. A wave on disk

```
<wave>/
  00_index.md
  01_auth.md                   # guides: markdown with optional --- YAML front matter ---
  reports/01.md                # written only through the `report` tool
  findings/R1.md               # written only through the `findings` tool
  .wavedev/
    .gitignore                 # history.git/ and local/ (transcripts/ too when wave.share_transcripts = false)
    config.toml                # wave config layer
    wave.json                  # {id, created, repo, planner: chat id, manager: chat id}
    guides/01.json             # guide state (§4.2)
    chats/01-a.json            # chat records (§4.3); IDs: <guide>-<letter>, planner, manager, R1 (`ask` forks get no record)
    reviews/R1.json, R1.diff   # review records (§4.7)
    plans/01.md                # captured approved plan
    patches/01.patch           # written at done when the guide has commits turned off
    transcripts/01-a.jsonl.gz  # exported when the chat ends or is closed (if `transcripts` is on)
    events.jsonl               # every event, append-only
    changes.jsonl              # audit entries, append-only
    triggers.json
    history.git/               # version store (default location, `history_dir` to move it)
    local/                     # this machine only: frontend handles, harness transcript paths, run scripts, locks, logs
      handles.json             # chat id → {handle, transcript_path}
      run/<chat>.sh, hook-errors.log, handlers.log, triggers.log
```

Machine-local handles, run scripts, locks, logs, and harness source transcript paths stay in `local/`. Copying a wave to another machine loses only `local/` (`wave.json`'s `repo` and `chats/*.json`'s `cwd` are informational and can be overridden via config `repo = ...`).

**Wave discovery (CLI):** `--wave <path>` or `WAVEDEV_WAVE`, else walk up from `cwd` for `.wavedev/`, else read `<repo-git-dir>/wavedev` (the active-wave path written by `wavedev plan`, `up`, or `use <wave_dir>` so commands work from the project repo without `--wave`).

## 4. Schemas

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

```json
{
  "id": "03",
  "phase": "impl",                         // todo | plan | impl | done   (dropped comes from front matter)
  "chats": ["03-a"],                       // in order; the last one is the live worker
  "isolation": "none",                     // fixed when implementation starts
  "worktree": null, "branch": null,        // worktree relative to worktrees_dir
  "base": "a1b2c3d",                       // taken when implementation starts
  "head": "e4f5678",                       // recorded at done
  "commits": [{"sha": "e4f5678", "shared_with": ["02"]}],
  "patch": null,
  "seen": {"plan_start": "1a2b3c4", "plan_approved": "5d6e7f8", "impl_start": "5d6e7f8", "done": null, "last_sent": "5d6e7f8"},
  "edited": {"src/auth.py": ["03-a"]},    // from file.edited
  "reviews": ["R1"],
  "overrides": {"isolation": "guide"},     // written by `wavedev set`; config layer above front matter
  "settings_history": [{"ts": "…", "key": "isolation", "from": "none", "to": "guide", "by": "manager"}]
}
```

`seen.*` stores the version store's commit SHA. Displays show `vN`, the count of history commits that touched this guide's file. A guide is **behind** when its current version is not the version in `seen.last_sent` (the worker's last-known version). `commits[].shared_with` is updated symmetrically across all guides sharing a SHA on `wavedev commits --add/--remove`.

### 4.3 Chat record: `.wavedev/chats/<id>.json`

```json
{"id": "03-a", "role": "impl", "guide": "03", "harness": "claude", "profile": "opus-deep",
 "model": "opus:high", "session": "6f1c…", "cwd": "/…/platform", "status": "waiting",
 "question": {"kind": "form", "items": [{"q": "…", "options": ["…"]}]},
 "started": "…", "ended": null, "transcript": null}
```

- One chat is one harness session. Resuming the same session keeps the same chat.
- A new session (for example after a fork or harness switch) is a new chat in `guide.chats`.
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
{"seq": 412, "ts": "…", "name": "chat.waiting", "guide": "03", "chat": "03-a", "data": {…}}
```

### 4.6 Trigger: `triggers.json`

```json
[{"id": 3, "when": {"event": "guide.done", "guides": ["01", "02"]},
  "run": ["review", "01", "02", "--route", "each"], "by": "manager", "created": "…"},
 {"id": 4, "when": {"event": "guide.done", "guides": ["03"]},
  "sh": "make deploy-staging", "by": "user", "created": "…"}]
```

- A trigger fires on the matching event once **every** listed guide that isn't dropped has reached that state. It is removed inside the wave lock before spawning. If *all* listed guides are dropped, the trigger is cancelled without firing.
- Multi-guide "every listed guide has reached that state" applies to stateful events (`guide.done`, `plan.approved`, `review.done`). Recheck these conditions on `change.recorded` for any listed guide, including a newly dropped one. Transient events (`chat.idle`, etc.) match a single guide/event directly.
- It has either `run` (a wavedev command, spawned detached as `wavedev <args>`) or `sh` (a shell command). CLI: `wavedev when 03 done -- review 03` or `wavedev when 03 done --sh 'make deploy-staging'`.
- `sh` triggers use the same runner as outbound handlers: `sh -c` in the wave `repo`, event JSON on stdin, `WAVEDEV_*` env, output in `local/triggers.log`, and a non-zero exit emits `trigger.failed`.
- Agents can register only `run` triggers. Shell commands run unattended outside the harness sandbox, so `--sh` is for the human CLI only and is refused when `WAVEDEV_CHAT` is set. This environment check guards against accidental invocation, not a process that can change its environment. Triggers are active immediately; there is no approval step.

### 4.7 Review record: `.wavedev/reviews/R<n>.json`

```json
{
  "id": "R1",
  "guides": ["01", "02"],
  "chat": "R1",
  "status": "done",                        // open | done
  "versions": {"01": "5d6e7f8", "02": "8c9d0e1"},
  "route": "each",                         // none | each
  "counts": {"01": 2, "02": 0, "unrelated": 1},
  "created": "…",
  "done": "…"
}
```

- `review` skips dropped guides and refuses an empty remaining set or any remaining guide not yet `done` (so `versions` always captures each reviewed guide's `seen.done` SHA).
- With `--route each`, when `findings()` finishes the review, each non-empty `## <id>` section is sent to that guide's worker (re-entering `impl` and resuming its chat if closed); `## unrelated` is left for the user or manager.
- Use `wavedev send <guide> --findings R<n>` to send a saved guide section manually.

### 4.8 Schema versioning & migration

To allow clean upgrades (including mid-wave) while staying backward-compatible when reading older files:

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
6. per-guide runtime overrides (`guides/NN.json` `overrides`, written by `wavedev set`)
7. `WAVEDEV_<PATH>` env vars (`__` separates nested keys at any depth, e.g. `WAVEDEV_FRONTEND`, `WAVEDEV_COMMIT__INSTRUCT`, `WAVEDEV_PROFILES__DEFAULT__ROLES__IMPL`; values are parsed as TOML, otherwise as a string)
8. command flags

**Merge & profile resolution (two-pass):**
1. Merge `[profiles.*]` and `[chats.*]` definitions across all layers first (dicts deep-merge; lists replace across layers, except `[[on]]` appends).
2. Apply layers 1→8 in order: `profile = "<name>"` in any layer expands the merged `[profiles.<name>]` at that layer, *under* that layer's own explicit keys.

```toml
frontend = "tmux"               # tmux | tern | none
session = "wave-{wave}"         # tmux/tern session name; {wave} = wave.json id (defaults to wave dir basename); stored in wave config
repo = ""                       # project repo path; "" = cwd when the wave is created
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

[[on]]                          # outbound handlers; fire-and-forget, event JSON on stdin
event = "guide.done"            # glob: "guide.*", "claude.*"
run = "ntfy publish wave '{guide} done'"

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

[harness.omp.providers]         # adapter-specific settings live under harness.<name>
opus = ["anthropic"]
gpt = ["openai", "openai-codex"]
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
- When a guide enters `impl`:
  - `isolation` becomes fixed
  - `base` is recorded
  - its worktree is created (wave/guide isolation)
  - `seen.impl_start` is recorded
  - on `plan` → `impl`: if `isolation != "none"` (new worktree cwd) or `roles.plan != roles.impl`, wavedev respawns/resumes the chat in the new worktree with the `roles.impl` profile (or starts a new chat in `guide.chats` if the harness changes) and sets `chat.role = "impl"`.
- When a `done` guide receives findings or a message (`send`), it transitions back to `impl` and resumes its chat if closed (except on `none` frontend).
- Every command checks `status = "dropped"`:
  - `start`, `impl` and `send` refuse a dropped guide
  - triggers and reviews skip it
  - `status` hides it unless `--all` is given

### Done check (the `done` tool)

1. A report exists (written with the `report` tool).
2. With `commit.instruct = true`:
   - Commits in `base..HEAD` that no other guide has claimed get claimed. At least one total claimed commit is required unless `code_changes = false` (on re-entry from `done` → `impl`, prior claimed commits also satisfy this if no new commits were needed).
   - The guide's `edited` files must have no uncommitted changes.
   - Under `none` with parallel guides, the user fixes attribution with `wavedev commits 03 --add/--remove <sha>`.
3. With `commit.instruct = false`:
   - wavedev writes `patches/NN.patch`: base → working tree, untracked files included. The patch must not be empty unless `code_changes = false` (when empty and allowed, no patch file is written).
   - Under `none` with parallel guides the patch contains other guides' changes too. That is left to the user (decided).
4. `head` is recorded, a version snapshot is taken (`seen.done`), the phase becomes `done`, and `guide.done` is emitted.

If the check fails, the tool returns the reasons to the agent and nothing changes.

## 7. Events

| Event | Emitted by | Data |
|---|---|---|
| `chat.started` | adapter | session |
| `chat.prompt` | adapter | |
| `chat.idle` | adapter (turn ended) | `last_message` if available |
| `chat.waiting` | adapter | `question` (structured or text), `kind`: form/permission/plan |
| `plan.proposed` | adapter | `plan` text if available |
| `plan.approved` | adapter, or the `impl` command | `plan` text if available |
| `file.edited` | adapter | `paths` |
| `chat.ended` | adapter, or `local/run/<chat>.sh` on process exit | |
| `chat.session_switched` | adapter (omp: a new session inside the same process, e.g. plan approval) | `previous_session`, `session`; applied only when `previous_session` matches the chat's session |
| `wave.created`, `guide.started`, `guide.done`, `guide.behind` | core | |
| `change.recorded` | core | change id, kind |
| `message.sent`, `findings.sent`, `guide_update.sent` | core | |
| `review.started`, `review.done` | core | counts per section |
| `commit.claimed`, `trigger.fired`, `trigger.failed` | core | |
| `<harness>.<Native>` | adapter, optional | raw payload |

`emit()` does the following, in order and under the wave lock:
1. Append the event.
2. Update state.
3. Collect and remove the triggers that now match (removing under the lock prevents concurrent events from double-firing a trigger).

Then, outside the lock:
4. Spawn the matching triggers (`run` as detached `wavedev <args>`, `sh` via `sh -c`) and outbound handlers detached (`start_new_session`), so a tool call or hook returns immediately.
5. Send notices for `notify.events` to the manager's pane and the frontend's status display. Notices never go to the planner.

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
    """The session id of the chat running this process (for `up`): claude `CLAUDE_CODE_SESSION_ID` (checked),
    codex `CODEX_THREAD_ID` (checked), omp `PI_SESSION_ID` (checked)."""

def translate(native: str, payload: dict, chat: Chat) -> list[Event]:
    """Native hook → shared events, plus any optional '<NAME>.*' events."""

def dismiss_keys() -> list[str]:
    """Keys that close an open question form, e.g. ["Escape"]."""

def transcript(chat: Chat, transcript_path: str | None) -> Path | None:
    """Session file to export; core passes local/handles.json transcript_path (or None → harness lookup)."""

def setup() -> str:
    """Optional one-time machine setup, run by `wavedev setup <harness>` (codex only)."""

def doctor() -> list[str]:
    """Optional machine checks for `wavedev doctor`; one actionable problem per item (codex only)."""
```

`Chat` carries:
- id, role, guide, phase
- the resolved profile, model, session
- cwd, add_dirs
- `tools` (names), `mcp_argv` (`["wavedev", "mcp", "--wave", W, "--chat", ID]`)
- the wave dir (`W`)

Hooks reach wavedev through `wavedev hook <harness> <native>`, with the payload on stdin or as an argument and `WAVEDEV_WAVE` (path to `<wave>/`) and `WAVEDEV_CHAT` in the environment. `local/run/<chat>.sh` wraps the harness command and calls `wavedev hook <harness> exit` when the process exits, emitting `chat.ended` uniformly across frontends. A hook never fails the agent: errors go to `local/hook-errors.log`.

### v1.0 adapters

| | claude | codex | omp |
|---|---|---|---|
| session | preset `--session-id` | `thread-id` from the first hook | session id from the extension's `session_start`; the session file goes to `local/handles.json` and `--resume <file>` resumes across cwds (checked) |
| hooks | `--settings` JSON (per launch) | `wavedev setup codex`, once: writes hooks to `~/.codex/hooks.json`, the user trusts them in `/hooks`; each hook exits immediately unless `WAVEDEV_CHAT` is set | `-e data/omp/wavedev.ts` |
| tools | `--mcp-config` JSON | `-c mcp_servers.wavedev.{command,args}` (runs outside the sandbox) | extension `registerTool` from `wavedev tool --list`, calling `wavedev tool <name> --json` (args JSON on stdin) |
| plan.proposed/approved | `PreToolUse`/`PostToolUse(ExitPlanMode)`; plan = `tool_input.plan` | none: codex 0.166 hooks report `permission_mode` from the approval policy, never plan mode (checked in source), so plan → impl only via `wavedev impl` | plan review requested/resolved; plan text (checked live) |
| question | `PreToolUse(AskUserQuestion)` input; `Notification` for permissions | `PermissionRequest` (question in `tool_input.description`); forms = `PreToolUse(request_user_input)`, only when the codex `default_mode_request_user_input` feature is on; Escape emits `Interrupt` → `chat.idle` (checked live) | `ask` tool arguments (checked live) |
| file.edited | `PostToolUse(Edit\|Write\|MultiEdit\|NotebookEdit)` | `PostToolUse(apply_patch)`, paths parsed from `tool_input.command` (checked live) | `tool_execution_end` for edit/write (checked live) |
| ask (checked live: claude 2.1.311, codex 0.166.0, omp 19.6.0) | `-p --resume <session> --fork-session --no-session-persistence --tools Read,Grep,Glob --allowedTools Read,Grep,Glob --permission-mode dontAsk --strict-mcp-config`; `--settings` = profile `config` minus `hooks`/`mcpServers`, plus `disableAllHooks: true` | `exec fork --ephemeral --ignore-user-config --disable apps --skip-git-repo-check -c sandbox_mode="read-only" -c approval_policy="never" -- <session> <prompt>`; drops the user's `~/.codex` MCP servers, plugins and hooks, so the profile `config` (minus `mcp_servers`) is the whole codex config; answer not checked live (codex auth expired) | omp 19.6.0 has no `--fork`: the session file is copied to a temp `--session-dir` and run as `-p --resume <copy> --no-tools --tools read,grep,glob` (a live omp holding the session makes the copy save to a new file; the original is never written) |
| forms off | `--disallowedTools AskUserQuestion` | `-c tools.experimental_request_user_input.enabled=false` (checked in source) | per-launch `ask.enabled = false` overlay, keeping the user's other tools (checked live) |
| transcript | `transcript_path` from hooks | `transcript_path` from hooks | session file |

Folder trust (checked): Claude 2.1.311 trusts a new folder under an already-trusted folder without asking. Worktrees under `<repo>/.wavedev-worktrees/` therefore inherit the repo's trust. Codex reads hooks for a linked worktree from the main checkout's project layer.

**`ask` (core):** `ask(target, question)` resolves the target chat and requires its `session` (a chat that never started fails in the harness, e.g. claude "No conversation found"). It uses the `roles.ask` chat profile when its harness matches the target's, else the target's own profile (a fork cannot change harness). The `ask.md` template wraps the question (a profile `prompt` never replaces it). Codex chats register the wavedev MCP server with `tool_timeout_sec = 3600` so a long fork is not cut off at codex's 60s default. The fork runs in the target's `cwd` outside the wave lock, with every `WAVEDEV_*` variable removed and without profile `args`; it creates no chat record, event or handle, and the target's live session is never written. The omp extension registers the tool as `wavedev_ask`, since omp's built-in question tool is `ask`.

## 9. Frontend adapter interface

```python
NAME = "tmux"
CAPS = {"type", "layout", "status", "respawn", "passthrough"}

def open(session, chat_id, label, argv, cwd) -> str | None: ...  # a handle; None = cannot open panes (none)
def respawn(handle, argv, cwd) -> str: ...                     # may return a new handle (tern)
def alive(handle) -> bool: ...
def type_text(handle, text, submit=True): ...                   # requires "type"
def keys(handle, *keys): ...                                    # requires "type"
def capture(handle, lines) -> str: ...                          # peek, and the question fallback
def close(handle): ...
def status(session, text): ...                                  # requires "status"
def own_handle(env, pid) -> str | None: ...                     # which pane this process runs in
def layout(mode, handles): ...                                  # optional
def passthrough(args) -> str: ...                               # optional
```

`none` frontend (minimal, not a recommended way of working; tmux is the lightweight option):
- `open` returns no handle; `start`/`plan`/`manager` print `wavedev open <chat>`. `wavedev open <chat>` runs the chat in the current terminal (`exec`); it works on any frontend and records `own_handle` (the tmux/tern pane, else `pid:<n>`).
- It has no `type` capability. `send` always fails: to a live chat with "type it in its terminal", to a closed chat with "open it first".

## 10. Tools

There is one implementation (`core/tools.py`), with three ways to reach it: MCP (`wavedev mcp`), the omp extension (`wavedev tool <name> --json`), and the human CLI.

| Tool | planner | manager | plan/impl | review |
|---|---|---|---|---|
| `status`, `peek(target)`, `events`, `changes` | ✓ | ✓ | | |
| `question(target)`: structured, or the screen fallback | ✓ | ✓ | | |
| `send(target, text \| findings \| guide_update)` | ✓ | ✓ | | |
| `ask(target, question)` | ✓ | ✓ | | |
| `start`, `impl`, `review`, `prune(chats?)`, `reopen(target)`, `layout` | ✓ | ✓ | | |
| `record_change(kind, guides, why, question?, split_from?, merged_into?)` | ✓ | ✓ | | |
| `why(change, text)` | ✓ | ✓ | | |
| `set(guide, key, value)`: per-guide setting (`guides/NN.json` `overrides`), history kept | ✓ | ✓ | | |
| `when(guides, event, run)`, `triggers`, `cancel_trigger` | ✓ | ✓ | | |
| `commit_propose(guide)`, `commit(guide, paths, message)`, `commits(guide, add/remove)` | ✓ | ✓ | | |
| `report(text)`: shape checked (guide from `WAVEDEV_CHAT`) | | | ✓ | |
| `done()`: runs the done check (guide from `WAVEDEV_CHAT`) | | | ✓ | |
| `findings(text)`: shape checked; marks review done (review from `WAVEDEV_CHAT`) | | | | ✓ |

Notes:
- **Target resolution:** `target` accepts either a chat ID (`03-a`, `planner`, `R1`) or a guide ID (`03`, resolved to that guide's latest chat).
- **`status` extras:** after guide rows, `status` lists missing change reasons, open reviews, and chats waiting on a question (`kind`).
- **`wavedev doctor` (CLI only):** checks `git`, the configured frontend binary (skipped for `none`), the harness binary of every role's chat, and adapter-specific checks via an optional harness `doctor() -> list[str]` (Codex: wavedev hooks present in `~/.codex/hooks.json` and trusted in `config.toml` `hooks.state`; only trust presence is checked, not a stale hash). Prints one `FAIL <problem>: <fix>` line per problem and exits 1 if any.
  - Only built-ins and user adapters in `~/.config/wavedev/adapters` are loaded. A project-only adapter is reported as `SKIP`, not a failure.
  - Also flags stale installed skills: a default skills dir (`~/.agents/skills`, `~/.claude/skills`, `~/.codex/skills`) holding any wavedev skill whose files differ from the bundled copy (`run wavedev init`).
  - **First run:** with no wave, no `~/.config/wavedev/config.toml`, no `wavedev.toml` above cwd and no `.wavedev/config.toml`, it skips the default frontend/harness checks, lists which of `git`, `tmux`, `tern`, `claude`, `codex`, `omp` are on `PATH`, and fails only on missing `git` or no agent harness.
  - Ends with a `next: <step>` line (onboarding skill on first run, otherwise fix FAILs or `wavedev plan`).
- **`wavedev init` (CLI only, idempotent):** `skills install` to the default targets, `setup()` of every configured harness that defines it (built-ins and user adapters only), then `doctor`; exits with doctor's status. Run after install and every upgrade.
- **`prune` and `reopen`:** `prune(chats?)` closes the specified chats (or idle/done worker chats when omitted), triggering transcript export; `reopen(target)` reopens a closed chat's pane/session.
- **Recording an amend:** the planner edits guide files with its own edit tool, then calls `record_change`. That takes a version snapshot and writes the entry. An edit without a `record_change` call shows up as drift. Guides are free-form, so only reports and findings have their shape enforced.
- **Dismissing an open form & plan-review safety:** `send` to a chat whose `status = waiting` with `question.kind = form` first sends `dismiss_keys()`, then the message (template `answer.md`). When `question.kind` is `plan` or `permission`, `send` refuses instead of dismissing/typing — preventing harnesses (notably `omp`) from auto-approving a proposed plan on an incoming message. Use `impl` to approve a plan, or respond directly in the worker's terminal.
- **The answer template** includes: "from the planner, approved by the user".
- **User confirmation for `commit`:** the commit tool can't enforce it. The manager and planner prompts require showing `commit_propose` output and getting the user's OK first.

## 11. Version store and changes

- Every git call uses `git --git-dir=<history_dir> --work-tree=<wave>`.
- Tracked files: every human-facing file: `00_*.md`, `NN_*.md`, `reports/`, `findings/`. The store's `info/exclude` uses an allowlist (`*`, `!00_*.md`, `![0-9][0-9]_*.md`, `!reports/`, `!reports/*.md`, `!findings/`, `!findings/*.md`) so `.wavedev/` and stray scratch files are never tracked.
- **Snapshot moments:**
  - wave creation (baseline snapshot so pre-existing guides are not flagged as drift)
  - a worker reads a guide (`start`, `plan.approved`, impl start, `done`, `send --guide-update`)
  - `record_change`
  - `report` and `findings` tool calls
  - drift checks
- **Drift check:** runs at each snapshot moment and on `status` (so `status` acquires the wave lock). Tracked files that differ from the last snapshot are committed as `kind = drift`, `why = null`, and the change is attributed to whoever is known:
  - a chat, by scanning `file.edited` events in `events.jsonl` since the last snapshot (covering planner, manager, and workers)
  - otherwise the user
- `send 03 --guide-update` sends the diff `seen.last_sent..current` for 03's file, plus the `why` of each change in between. It then sets `seen.last_sent`.
- New guide files are detected as `add`.
- `record_change` with `kind = merge/drop` also writes the front matter (`status`, `merged_into`, `dropped_reason`).
- With `kind = split`, it sets `split_from` on the new guides.

## 12. Git (project repo)

- **Base:** `HEAD` of the guide's working tree when implementation starts.
- **Worktrees:**
  - `wave` isolation: one worktree at `<worktrees_dir>/wave` on branch `wavedev/<wave>/wave` (not `wavedev/<wave>`: git cannot hold that ref next to `wavedev/<wave>/<id>`, so wave and guide isolation can mix in one wave).
  - `guide` isolation: `git worktree add <worktrees_dir>/<id> -b wavedev/<wave>/<id> <start>`, where `<start>` is the branch of the first `depends_on` guide if it has one, otherwise `HEAD`.
  - The worktrees dir is added to `.git/info/exclude`.
- **Removal:** only by `wavedev worktree remove [<id>]` (omit `<id>` for `wave` isolation), never automatically. Branches are kept for merging unless `--delete-branch` is passed. Merging back is plain git.
- **Review diff:** the union of the guides' `base..claimed commits`, or of their patches; it goes to `.wavedev/reviews/R1.diff` (guides with `code_changes = false` may contribute no diff; the reviewer still gets their guide and report).

## 13. Main flows

| Flow | What happens |
|---|---|
| New wave + planner | `wavedev plan <wave_dir> [--repo R] [--profile P] [--session S]`: creates the dir if missing, `.wavedev/`, the version store (with baseline snapshot) and `wave.json`, writes `<repo-git-dir>/wavedev` as the active-wave pointer, then starts the planner chat (with `none`: in this terminal). `--session` is written to the wave config. |
| Switch active wave | `wavedev use <wave_dir>`: updates `<repo-git-dir>/wavedev` so subsequent CLI commands from the repo target that wave without `--wave`. |
| Adopt the current chat | `wavedev up <wave_dir> [--harness H] [--session S]` from inside a chat: harness and session come from `own_session` (or the explicit flags if undetectable), the wave is created, `<repo-git-dir>/wavedev` is updated, and the chat is registered as the planner. It prints `wavedev open planner`; the user exits the chat and runs it, which resumes the same session with the planner profile and tools. |
| Manager | `wavedev manager`: a fresh chat seeded with the manager prompt, index and status. |
| Workers | `start 01 03` → a `plan` chat per guide (or `impl` when the profile sets `plan = false`). The user talks to it directly. |
| Worker question → planner | User: "help with 03" → the planner calls `question("03")`, explains, drafts. User approves → planner calls `send("03-a", answer)`. A decision becomes `record_change(amend, …, question=…)`. |
| Guide change | Planner edits + `record_change` → 03 is marked behind. The user (or the planner, on request) runs `send --guide-update`. |
| Sequences | `wavedev when 01 02 done -- review 01 02 --route each`; list with `wavedev triggers`, cancel with `wavedev cancel_trigger <id>`. |
| Close/export | `prune`, or the chat exits → `chat.ended` → transcript copied to `transcripts/`. |

## 14. Shipped prompts

- Shipped: role templates (planner, manager, plan, impl, review, ask) plus the `findings`, `guide-update` and `answer` message templates.
- They explain the tools, the done contract and the file rules, and nothing else.
- The "keep files tidy" rule is in the planner's and manager's prompts. It is enforced by the tool shapes and by drift detection.
- Personal content (grill-me, to-ticket, ponytail, review skills, commit rules) comes from profile `include`s and `commit.rules`, which the user points at their own files.

## 15. Open points (decide before building)

- **O1: codex hooks.** Decided: `wavedev setup codex` writes the hooks once into `~/.codex/hooks.json`. They do nothing unless `WAVEDEV_CHAT` is set, and the user trusts them once in `/hooks`.
- **O2:** Settled: YAML front matter with PyYAML (§4.1); `sh` triggers are human-CLI only (§4.6).
- **O3:** The **[verify]** cells in §8 were checked live in M5. M7 adds live checks for plan-review `send` refusal/safety and `[chats.<name>.config]` native config deep-merge (`omp.yml` e.g. `prewalk`, Claude `settings.json` + custom hooks).

## 16. Build order

Tracked with exit criteria in `ROADMAP.md`:

1. **M1–M6 (Done):** Core store/config/wave/events/CLI, claude + tmux, version store & change audit, project git/commits/isolation, codex/omp/tern/none/`up`/transcripts, reviews/triggers/handlers.
2. **M7–M10 (v1.0.0 release):** Spec closure (`set`, `layout`, plan-review `send` safety, harness-native profile config & custom hooks), ephemeral `ask`, schema versioning & `wavedev migrate`, operational polish (`doctor`, richer `status`, lint/CI, `README.md`, live dogfooding).
3. **M11–M13 (Post-v1.0):** Merger helper, opt-in `consult_planner` (forked read-only planner query), standalone GUI frontend.

Each milestone ends with a test run against fake harness and frontend adapters (the way the PoC's `fake_agent.py` worked).
