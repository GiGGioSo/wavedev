# Configuration

Inspect effective settings and trace which layers supply wave defaults, role choices and guide overrides.

## Inspect before changing

Run `wavedev config` for the wave and `wavedev config 01` for guide 01.
Add `--json` for structured output with the full effective `include` and `prompt` values.
Compare roles with the named profiles and chat definitions. A definition alone does not select a profile.

## Priority layers, lowest to highest

1. Bundled `defaults.toml`.
2. User `~/.config/wavedev/config.toml`.
3. Directory `wavedev.toml` files from outermost to nearest. Discovery walks upward from
   the wave, stopping before `$HOME` or after a file with `root = true`. `root` is removed.
4. Wave `<wave>/.wavedev/config.toml`.
5. Guide YAML front matter, except `status`, `dropped_reason`, `merged_into`, `split_from`, `depends_on`.
6. Per-guide runtime settings from `set` and launch overrides, stored in `.wavedev/guides/NN.json`.
7. `WAVEDEV_*` configuration environment variables.
8. Explicit CLI configuration flags.

## Two-pass merge

First merge named `[profiles.*]` and `[chats.*]` definitions across all layers.
Then apply layers in priority order. A layer selecting `profile = "fast"` expands that merged
profile beneath its own explicit keys. Tables merge recursively; later lists replace earlier lists.
For example, `role_overrides.impl.include` replaces the same key in lower layers, just like `chats.builder.include`.
Top-level `[[on]]` handlers append. Selecting the same profile again does not duplicate its handlers.
When plan approval resumes the same chat, it adds only missing impl includes, not an impl template.
See `wavedev docs profiles` for prompt order, the plan-to-impl handoff, and guide-specific overrides.

## Locations and startup defaults

```toml
frontend = "tmux"
session = "wave-{wave}"
auto_manager = true
repo = ""
waves_dir = ""
add_dirs = []
profile = "default"
```

`{wave}` is the wave ID, normally the directory name. Use `session = "current"` to reuse
an existing frontend session. Other frontend choices include `tern` and `none`.
`auto_manager` controls automatic manager startup, not delivery of notifications.
An empty `repo` uses the working directory at creation unless `--repo` is supplied.
Bare names for `plan`, `up` and `use` use `waves_dir` resolved from the current directory;
empty means the current directory. Explicit paths bypass it.
`add_dirs` supplies extra harness directories. `adapters_path` can list trusted adapter directories.

## Work, history and notifications

```toml
plan = true
code_changes = true
isolation = "none"
worktrees_dir = "{repo}/.wavedev-worktrees/{wave}"
history_dir = ".wavedev/history.git"
transcripts = true
share_transcripts = true

[commit]
instruct = true
rules = ""

[notify]
manager = true
events = ["guide.done", "review.done", "trigger.fired", "trigger.failed"]
```

`plan = false` skips planning. `code_changes = false` permits operational work without a diff.
Choose `isolation` before starting a guide; it also applies during planning. See `wavedev docs git`
for worktree, commit and patch rules. Disable `share_transcripts` to ignore transcripts in wave
Git, or disable `transcripts` to turn off export.

`notify.events` accepts case-sensitive globs for status messages and manager notices.
`notify.manager = false` pauses delivery to the manager without consuming its notice cursor.
It does not disable frontend status or outbound handlers. See `wavedev docs triggers` for delivery behavior.

## Environment variables

Use `__` for nested keys, e.g. `WAVEDEV_COMMIT__INSTRUCT=false` or `WAVEDEV_PROFILE=fast`.
Names become lowercase keys. Values parse as TOML when possible, otherwise as strings.
`WAVEDEV_WAVE`, `WAVEDEV_CHAT`, `WAVEDEV_REPO`, `WAVEDEV_GUIDE`, `WAVEDEV_LAUNCH`,
`WAVEDEV_EVENT` and `WAVEDEV_EVENT_CHAT` describe runtime context, not configuration.

## File references and prompts

`@path` in commit rules, chat prompt and includes reads text from a file.
Relative paths resolve under the wave, not beside the TOML file. `~` does not expand after `@`.
Use `@/absolute/path/to/rules.md` in shared settings or `@rules.md` for a wave file.
`wavedev prompts copy impl` copies a template to `~/.config/wavedev/prompts/` by default.
Use `--dir <wave>/.wavedev/prompts` for a wave-only copy.
