# wavedev Config Reference

## Priority Layers (lowest → highest)
1. Shipped `defaults.toml`
2. `~/.config/wavedev/config.toml`
3. `wavedev.toml` walking up from the wave dir (nearest wins; walk stops at `$HOME` or a file with `root = true`, which is stripped before merging)
4. `<wave>/.wavedev/config.toml`
5. Guide YAML front matter (excluding reserved keys: `status`, `dropped_reason`, `merged_into`, `split_from`, `depends_on`)
6. Per-guide runtime overrides (`wavedev set <guide> <key> <value>` or `start` overrides, stored in `guides/NN.json`): `plan`, `code_changes`, `isolation`, `profile`, `commit.instruct`, `roles.<role>`, `roles.<role>.model`, `roles.<role>.harness`.
7. `WAVEDEV_<PATH>` env vars (`__` nests, e.g. `WAVEDEV_COMMIT__INSTRUCT=false`)
8. CLI flags

For `plan`, `impl`, `review` or `ask`, select a chat profile with `roles.<role>` or override just its model or harness. `wavedev set 01 roles.impl.model :medium` changes only effort (`:effort` shorthand). An empty string clears a role override. Inspect resolved settings and profiles with `wavedev config [guide]`.

**Two-pass merge:** `[profiles.*]` and `[chats.*]` definitions merge across all layers first (dicts deep-merge; lists replace, except `[[on]]` appends). Then layers 1→8 apply in order, expanding `profile = "<name>"` *under* that layer's own explicit keys.

## Keys & Shipped Defaults

```toml
schema_version = 1

frontend = "tmux"                          # tmux | tern | none | <custom adapter>
session = "wave-{wave}"                    # {wave} = wave.json id (defaults to wave dir name)
                                           # "current" reuses the current frontend session
auto_manager = true                        # start the manager alongside the planner on pane frontends
repo = ""                                  # project repo path; "" = cwd when wave is created
waves_dir = ""                             # bare wave names in plan/up/use (resolved from cwd upward; "" = cwd)
add_dirs = []                              # extra directories passed to harnesses
adapters_path = []                         # extra dirs searched for {harness,frontend}/*.py
plan = true                                # false: `start` enters `impl` directly
code_changes = true                        # false: operational guide; done allows 0 commits / empty patch
isolation = "none"                         # none | wave | guide (git worktrees)
worktrees_dir = "{repo}/.wavedev-worktrees/{wave}"
history_dir = ".wavedev/history.git"
transcripts = true
share_transcripts = true                   # false: .wavedev/.gitignore also ignores transcripts/
profile = "default"

[commit]
instruct = true                            # true: require claimed commits at done; false: save patch
rules = ""                                 # inline text or "@/abs/path/to/rules.md"

[notify]
manager = true                             # delivery to a ready, idle manager; status display is independent
events = ["guide.done", "review.done", "trigger.fired", "trigger.failed"]

# Outbound handlers (run via `sh -c` in repo, outside harness sandbox, event JSON on stdin):
# Env: WAVEDEV_WAVE, WAVEDEV_REPO, WAVEDEV_EVENT, WAVEDEV_GUIDE, WAVEDEV_EVENT_CHAT
# [[on]]
# event = "guide.done"                     # fnmatch glob, e.g. "guide.*"
# run = "ntfy publish wave '{guide} done'" # {guide} is two-digit guide ID or empty

[profiles.default.roles]
planner = "default"
manager = "cheap"
plan = "default"
impl = "default"
review = "default"
ask = "default"

# [role_overrides.impl]                     # or [profiles.fast.role_overrides.impl]
# include = ["@/absolute/path/to/impl-rules.md"]

[chats.default]
harness = "claude"                         # claude | codex | omp | <custom adapter>
model = "opus:high"                        # "<model>" or "<model>:<effort>"
include = []                               # ["@/abs/path/to/file.md"] appended to role prompt
prompt = ""                                # "@/abs/path/to/template.md" replaces role prompt
question_forms = true                      # false disables harness question-form tool
args = []                                  # extra CLI args (before `--`); supports {files}/<name>
env = {}                                   # extra env vars; supports {files}/<name>
files = {}                                 # {"rel.json": "@/abs/path or text"} written to local/run/<chat>/
config = {}                                # deep-merged into native harness config at launch

[chats.cheap]
harness = "claude"
model = "haiku"
```

## Pitfalls to Avoid
- **`@path` does NOT expand `~`:** `prompts.py` resolves `@path` via `wave / path`. In `~/.config/wavedev/config.toml`, always use **absolute paths** (`@/absolute/path/to/rules.md`), never `@~/...`. Relative `@rules.md` only works for wave-local files.
- **Keep configs minimal:** Only write keys that differ from `defaults.toml` (plus `schema_version = 1`).
- **Worktree isolation:** Choose isolation and wave profile before starting a guide. The worker plans in its implementation worktree; isolation is fixed at start, and `set` refuses wave profile changes while the worktree exists.
- **Manager notices:** `notify.events` accepts case-sensitive event globs. Disabling `notify.manager` pauses its cursor, not frontend status or handlers. See `wavedev docs triggers`.
- **Native `config` deep-merge (`chats.<name>.config`):**
  - **Claude:** merged into launch `settings.json`; user `config.hooks` lists are preserved alongside wavedev's hooks.
  - **Codex:** flattened into `-c key=value` overrides.
  - **omp:** merged into launch `omp.yml` (e.g. `prewalk = false`, `modelProviderOrder`, etc.); `[harness.omp.providers]` also sets per-model-family provider order. `wavedev send TARGET --revise-plan "FEEDBACK"` requires the updated extension in the live worker and never approves its plan.
- **Trust boundary:** `[[on]]` handlers run unattended outside harness sandboxes. Never copy untrusted commands into `[[on]]`.
- **Prompt template overrides:** Run `wavedev prompts copy <role>` and edit `~/.config/wavedev/prompts/<role>.md`. Use `--dir <wave>/.wavedev/prompts/` or `--dir <dir>/wavedev-prompts/` for narrower overrides without changing `chats.<name>.prompt`.
- **Role prompts:** Add role includes before chat includes. A higher layer replaces the include list for the same key. The chat `prompt` wins over the role `prompt`; `ask` keeps its question template. On approval, a resumed plan chat receives only missing impl includes, not an impl template.

## Recipes

### 1. Minimal Single-Harness (`~/.config/wavedev/config.toml`)
```toml
schema_version = 1
frontend = "tmux"

[chats.default]
harness = "claude"
model = "opus:medium"

[chats.cheap]
harness = "claude"
model = "haiku"
```

### 2. Multi-Harness Split Roles + Native Harness Config
```toml
schema_version = 1
frontend = "tern"
isolation = "guide"

[profiles.default.roles]
planner = "claude-deep"
manager = "cheap"
plan = "claude-deep"
impl = "codex-impl"
review = "claude-deep"
ask = "claude-fast"

[profiles.fast]
plan = false
isolation = "none"

[profiles.fast.roles]
impl = "omp-fast"

[chats.claude-deep]
harness = "claude"
model = "opus:high"
include = ["@/absolute/path/to/rules/coding.md"]

[chats.claude-fast]
harness = "claude"
model = "sonnet:medium"

[chats.codex-impl]
harness = "codex"
model = "gpt-5.5:high"

[chats.omp-fast]
harness = "omp"
model = "sonnet:medium"
config = { prewalk = false }
```

### 3. Waves-Directory `wavedev.toml` (e.g. `~/work/waves/wavedev.toml`)
```toml
schema_version = 1
root = true
isolation = "wave"

[commit]
rules = "@/absolute/path/to/docs/commit-rules.md"
```

### 4. Notifications & External Sync (`[[on]]` Handlers)
```toml
[[on]]
event = "guide.done"
run = "osascript -e 'display notification \"Guide {guide} done\" with title \"wavedev\"'"

[[on]]
event = "guide.*"
run = "uv run --with notion-client /absolute/path/to/hooks/notion_sync.py"
```

After writing or editing config, run `wavedev init` to refresh bundled skills, register configured harness hooks (e.g. Codex), and run `wavedev doctor`.
