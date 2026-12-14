# wavedev

File-based, daemonless orchestrator for parallel agent chats. A **wave** is a folder of numbered Markdown guides (`01_*.md` … `99_*.md`, plus an optional `00_*.md` index). wavedev runs a planner chat, an optional manager, and one worker chat per guide in `tmux`, `tern`, or your own terminal, with `claude`, `codex`, or `omp` as the harness.

Design: [DECISIONS.md](DECISIONS.md) (what/why) and [DESIGN.md](DESIGN.md) (how).

## Install

Requires `git`; wavedev itself needs Python ≥ 3.11 (`uv` fetches one for you). Pick one path, all end with `wavedev init` — it installs the `wavedev-onboarding` and `wavedev-adapter` skills, sets up configured harnesses, runs `wavedev doctor`, and prints your next step. Re-run it after every upgrade.

**1. Recommended: `uv` or `pipx`**

```sh
uv tool install git+https://github.com/GiGGioSo/wavedev.git@v1.0.0 && wavedev init
# or: pipx install git+https://github.com/GiGGioSo/wavedev.git@v1.0.0 && wavedev init
# try without installing: uvx --from git+https://github.com/GiGGioSo/wavedev.git@v1.0.0 wavedev --help
```

**2. One-liner, no `uv` needed:** [`install.sh`](install.sh) uses `uv`, else `pipx`, else a `python3 -m venv` in `~/.local/share/wavedev`. It never uses `sudo` or edits your shell profile; it pins `v1.0.0` (override with `WAVEDEV_REF`, or `WAVEDEV_SRC=<checkout>`).

```sh
curl -fsSL https://raw.githubusercontent.com/GiGGioSo/wavedev/v1.0.0/install.sh | sh
# or inspect first:
f="$(mktemp)" && curl -fsSL https://raw.githubusercontent.com/GiGGioSo/wavedev/v1.0.0/install.sh -o "$f" &&
  less "$f" && sh "$f" --dry-run && sh "$f"
```

**3. Agent-assisted:** paste into Claude Code, Codex, or omp:

```text
Install wavedev with `uv tool install git+https://github.com/GiGGioSo/wavedev.git@v1.0.0` (or pipx), run `wavedev init`, then use the wavedev-onboarding skill to set me up.
```

From a checkout: `uv tool install . && wavedev init`.

Then ask your agent to help set up wavedev — the `wavedev-onboarding` skill explains how it works, generates your config, and points to `wavedev-adapter` if you want a custom frontend or harness adapter. Run it from any directory: a wave finds its config from the wave dir upward (`~/.config/wavedev/config.toml`, `wavedev.toml` files above the wave, `<wave>/.wavedev/config.toml`), not from the project repo or your shell's `cwd`. Most people want the global file.

For Codex, `wavedev init` registers the hooks once Codex is in your config (or run `wavedev setup codex`); then trust them in Codex `/hooks`. After reinstalling wavedev into a different environment, re-run `wavedev setup codex` (or `wavedev init` from a directory your Codex config applies to); the hooks call the interpreter wavedev was installed with.

## Quickstart

```sh
cd ~/src/myproject
wavedev plan ~/waves/auth            # create the wave and start the planner (repo = cwd)
# …write guides 01_*.md, 02_*.md with the planner…
wavedev start 01 02                  # one plan chat per guide
wavedev status                       # guides, versions, open reviews, questions
wavedev impl 01                      # approve 01's plan
wavedev when 01 02 done -- review 01 02 --route each
wavedev triggers                     # list active one-shot triggers
wavedev when 01 done --sh 'make lint' # human CLI only; agents can schedule wavedev commands only
wavedev manager                      # optional: a cheap chat that watches the wave for you
```

Already inside a harness chat? `wavedev up ~/waves/auth` adopts it as the planner. `wavedev use <wave_dir>` sets the repo's active wave; `--wave PATH` overrides it per command. `wavedev --help` lists every command.

## Config

Settings merge from lowest to highest priority: shipped defaults, `~/.config/wavedev/config.toml`, `wavedev.toml` files walking up from the wave dir (stop with `root = true`), `.wavedev/config.toml`, guide front matter, `wavedev set <guide> <key> <value>`, `WAVEDEV_<PATH>` env vars (`__` nests), command flags.

```toml
frontend = "tmux"                 # tmux | tern | none
isolation = "none"                # none | wave | guide (git worktrees)
profile = "default"

[profiles.default.roles]          # role → chat profile
planner = "default"
manager = "cheap"
plan = "default"
impl = "fast"
review = "default"
ask = "default"

[profiles.default]
plan = false                      # skip the plan phase for this profile

[chats.fast]
harness = "codex"
model = "gpt-5.5"
include = ["@rules/commits.md"]  # appended to the role prompt; @ paths are wave-relative
config = { model_reasoning_effort = "high" }  # codex -c overrides

[chats.omp]
harness = "omp"
config = { prewalk = false }      # merged into omp.yml

[chats.default.config.hooks]      # Claude settings.json; your hooks run alongside wavedev's
Stop = [{ hooks = [{ type = "command", command = "say done" }] }]

[[on]]                            # outbound handler, event JSON on stdin
event = "guide.done"
run = "ntfy publish wave '{guide} done'"
```

`chats.<name>.config` is deep-merged into the harness's native settings at launch without replacing wavedev's own wiring. `[[on]]` handlers run outside the harness sandbox: define them only in config you trust. Full reference: [DESIGN.md §5](DESIGN.md#5-config).

## Migration

State files carry `schema_version`. wavedev reads older waves as they are and refuses files newer than it understands. To rewrite a wave's state at the current schema (safe while chats are running):

```sh
wavedev migrate --wave ~/waves/auth
```

## Development

```sh
uv run ruff check .
uv run pytest
```
