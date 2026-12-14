# wavedev

[![CI](https://github.com/GiGGioSo/wavedev/actions/workflows/ci.yml/badge.svg)](https://github.com/GiGGioSo/wavedev/actions/workflows/ci.yml)

Run parallel agent chats on one project, coordinated through plain files.

- A **wave** is a folder of numbered Markdown guides (`01_*.md`, `02_*.md`, …).
- A **planner** chat shapes the guides; each guide gets a **worker** chat; an optional **manager** handles routine ops.
- Chats run in `tmux`, Tern, or your own terminal, with Claude Code (`claude`), Codex (`codex`), or Oh My Pi (`omp`).
- No daemon, no database: state is files under the wave.

Docs: [design](docs/design.md) (how it works), [decisions](docs/decisions.md) (why), [roadmap](ROADMAP.md).

## Install

Needs `git`, Python ≥ 3.11 (`uv` brings its own), and at least one agent CLI: `claude`, `codex`, or `omp`. `tmux` (the default frontend) or `tern` is recommended.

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

`wavedev init` installs the agent skills, sets up the harnesses your config uses, and checks everything. Re-run it after writing or changing config, and after upgrades.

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

Already in an agent chat? Run `wavedev up ~/waves/auth`, exit the chat, then `wavedev open planner` to continue it as the planner. `wavedev --help` lists everything.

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

Full reference and merge order: [design §5](docs/design.md#5-config).

## Upgrading waves

Older waves keep working. To rewrite one at the current format: `wavedev migrate --wave ~/waves/auth`.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). Licensed under [Apache-2.0](LICENSE).
