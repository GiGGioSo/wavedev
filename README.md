# wavedev

Run parallel agent chats on one project, coordinated through plain files.

- A **wave** is a folder of numbered Markdown guides (`01_*.md`, `02_*.md`, …).
- A **planner** chat shapes the guides; each guide gets a **worker** chat; an optional **manager** handles routine ops.
- Chats run in `tmux`, `tern`, or your own terminal, with `claude`, `codex`, or `omp`.
- No daemon, no database: state is files under the wave.

Design docs: [DECISIONS.md](DECISIONS.md) (what/why), [DESIGN.md](DESIGN.md) (how).

## Install

Needs `git` and Python ≥ 3.11 (`uv` brings its own Python).

```sh
uv tool install git+https://github.com/GiGGioSo/wavedev.git@v1.0.0 && wavedev init
```

<details>
<summary>Other ways: pipx, install script, agent, checkout</summary>

```sh
# pipx
pipx install git+https://github.com/GiGGioSo/wavedev.git@v1.0.0 && wavedev init

# install script: uses uv, else pipx, else a venv; no sudo, no shell-profile edits
curl -fsSL https://raw.githubusercontent.com/GiGGioSo/wavedev/v1.0.0/install.sh | sh
# …or inspect and preview first
f="$(mktemp)" && curl -fsSL https://raw.githubusercontent.com/GiGGioSo/wavedev/v1.0.0/install.sh -o "$f" &&
  less "$f" && sh "$f" --dry-run && sh "$f"

# from a checkout
uv tool install . && wavedev init
```

Or paste this into Claude Code, Codex, or omp:

```text
Install wavedev with `uv tool install git+https://github.com/GiGGioSo/wavedev.git@v1.0.0`, run `wavedev init`, then use the wavedev-onboarding skill to set me up.
```

</details>

`wavedev init` installs the agent skills, sets up your harnesses, and checks everything. Re-run it after upgrades.

## Set up

Ask your agent to **use the `wavedev-onboarding` skill**. It looks at your tools and repo, proposes a config, and writes it after you approve.

Using Codex? Trust wavedev's hooks once in Codex `/hooks`. If you reinstall wavedev somewhere else, run `wavedev setup codex` again.

## Use

```sh
cd ~/src/myproject
wavedev plan ~/waves/auth     # create a wave and open the planner
# …write guides 01_*.md, 02_*.md with the planner…
wavedev start 01 02           # one worker per guide, starting with a plan
wavedev status                # progress, reviews, open questions
wavedev impl 01               # approve 01's plan
wavedev when 01 02 done -- review 01 02 --route each
wavedev manager               # optional helper chat
```

Already in an agent chat? `wavedev up ~/waves/auth` makes it the planner. `wavedev --help` lists everything.

## Config

Most people need only `~/.config/wavedev/config.toml`. You can also put `wavedev.toml` files above a wave or a `.wavedev/config.toml` inside one; config is found from the wave folder upward, not from your repo.

```toml
frontend = "tmux"            # tmux | tern | none
isolation = "none"           # none | wave | guide (git worktrees)

[profiles.default.roles]     # which chat each role uses
impl = "fast"

[chats.fast]
harness = "codex"
model = "gpt-5.5"

[[on]]                       # runs outside the agent sandbox: trusted commands only
event = "guide.done"
run = "ntfy publish wave '{guide} done'"
```

Full reference and merge order: [DESIGN.md §5](DESIGN.md#5-config).

## Upgrading waves

Older waves keep working. To rewrite one at the current format: `wavedev migrate --wave ~/waves/auth`.

## Development

```sh
uv run ruff check .
uv run pytest
```
