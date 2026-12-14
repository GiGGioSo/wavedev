<p align="center">
  <img src="https://raw.githubusercontent.com/GiGGioSo/wavedev/main/docs/banner.jpg" alt="Detail of Kazimir Malevich, The Knife Grinder (1912–13)" width="100%">
</p>

# wavedev

[![CI](https://github.com/GiGGioSo/wavedev/actions/workflows/ci.yml/badge.svg)](https://github.com/GiGGioSo/wavedev/actions/workflows/ci.yml)

Run parallel agent chats on one project, coordinated through plain files.

- A **wave** is a folder of numbered Markdown guides (`01_*.md`, `02_*.md`, …).
- A **planner** chat shapes the guides, each guide gets a **worker** chat, and an optional **manager** handles routine ops.
- Chats run in tmux, Tern, or your own terminal, with Claude Code (`claude`), Codex (`codex`), or Oh My Pi (`omp`).
- No daemon, no database: all state is files under the wave.

## Install

**PyPI (recommended, Python ≥ 3.11)**

```sh
uv tool install wavedev && wavedev init
```

Or use pipx: `pipx install wavedev && wavedev init`.

**Homebrew (macOS and Linux)**

```sh
brew install GiGGioSo/tap/wavedev && wavedev init
```

**Shell installer (no uv or Homebrew needed)**

```sh
curl -fsSL https://github.com/GiGGioSo/wavedev/releases/latest/download/install.sh | sh
```

The [installer](https://github.com/GiGGioSo/wavedev/blob/main/install.sh) uses `uv`, `pipx`, or a Python virtual environment, then runs `wavedev init`. It never uses `sudo` or edits your shell profile.

You need `git` and at least one agent CLI (`claude`, `codex`, or `omp`). tmux or Tern is recommended.

<details>
<summary>Other ways to install</summary>

Preview the script first:

```sh
cd "$(mktemp -d)"
curl -fsSL https://github.com/GiGGioSo/wavedev/releases/latest/download/install.sh -o install.sh
less install.sh
sh install.sh --dry-run
sh install.sh
```

From a checkout: `uv tool install . && wavedev init`.

Or let your agent do it. Paste into Claude Code, Codex, or omp:

```text
Install wavedev with `uv tool install wavedev`, run `wavedev init`, then use the wavedev-onboarding skill to set me up.
```

</details>

`wavedev init` installs the agent skills, sets up the harnesses your config uses, and checks everything. Re-run it after changing config or upgrading.

## Get started

**1. Configure.** Ask your agent to use the **`wavedev-onboarding`** skill. It looks at your tools and repo, proposes a config, and writes it once you approve. Using Codex? Trust wavedev's hooks once in Codex `/hooks`.

**2. Run a wave.**

In any agent chat, ask “Start a wave for auth” or “Use this chat as the planner for a new wave.” The **`wavedev`** skill installed by `wavedev init` handles the CLI flags.

Or run the commands yourself:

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

Already in an agent chat? Run `wavedev up ~/waves/auth`, exit the chat, then `wavedev open planner` to continue it as the planner. `wavedev --help` lists every command.

## Configure

Most setups need one file, `~/.config/wavedev/config.toml`. Two ideas cover most of it:

- **Chat profiles** (`[chats.<name>]`): a harness and a model, plus optional prompt files and native harness settings.
- **Wave profiles** (`[profiles.<name>]`): which chat profile each role uses (`planner`, `manager`, `plan`, `impl`, `review`, `ask`), plus settings such as skipping the plan phase.

```toml
frontend = "tmux"                     # tmux | tern | none
waves_dir = "~/waves"                 # wavedev plan auth creates ~/waves/auth
isolation = "guide"                   # none | wave | guide (one git worktree per guide)

[commit]
rules = "@/home/me/rules/commits.md"  # inline text or "@path"

# Chat profiles. model = "<name>:<effort>"
[chats.default]
harness = "claude"
model = "opus:high"

[chats.fast]
harness = "codex"
model = "gpt-5.5:medium"
include = ["@/home/me/rules/style.md"]    # appended to the role prompt

[chats.cheap]
harness = "claude"
model = "haiku"

[chats.default.config.hooks]          # merged into Claude's settings.json
Stop = [{ hooks = [{ type = "command", command = "say done" }] }]

# Wave profiles. Unlisted roles keep their defaults.
[profiles.default.roles]
impl = "fast"

[profiles.quick]                      # wavedev plan ~/waves/x --profile quick
plan = false                          # workers start implementing right away
isolation = "none"

# Notifications: run a command on events (outside the agent sandbox)
[[on]]
event = "guide.done"                  # globs work: "guide.*"
run = "ntfy publish wave '{guide} done'"
```

`@` paths are absolute or relative to the wave folder.

`wavedev prompts copy <role>` copies a stock template to `~/.config/wavedev/prompts/` for editing. Delete the copy to fall back to the next override or stock.

Settings can also change per wave or per guide:

| Where | Example |
|---|---|
| `wavedev.toml` in a folder above your waves | `root = true` plus shared settings for every wave under it |
| `<wave>/.wavedev/config.toml` | settings for one wave |
| guide front matter | `profile: quick` or `code_changes: false` at the top of `03_docs.md` |
| `wavedev set <guide> <key> <value>` | `wavedev set 03 profile quick` |
| environment | `WAVEDEV_FRONTEND=none wavedev start 01` |

Wave settings are resolved from the wave folder upward. Full reference, defaults and merge order: [design §5](https://github.com/GiGGioSo/wavedev/blob/main/docs/design.md#5-config).

## More

- [Design](https://github.com/GiGGioSo/wavedev/blob/main/docs/design.md) (how it works), [Decisions](https://github.com/GiGGioSo/wavedev/blob/main/docs/decisions.md) (why), [Roadmap](https://github.com/GiGGioSo/wavedev/blob/main/ROADMAP.md), [Changelog](https://github.com/GiGGioSo/wavedev/blob/main/CHANGELOG.md).
- **Upgrades & compatibility:** Follows semantic versioning with versioned state and config schemas (`schema_version`) — existing waves keep working across upgrades (even mid-wave), and `wavedev migrate --wave <dir>` upgrades a wave's files in place.
- Custom terminals or agent CLIs: one Python file in `~/.config/wavedev/adapters/`; the `wavedev-adapter` skill walks your agent through it.
- [Contributing](https://github.com/GiGGioSo/wavedev/blob/main/CONTRIBUTING.md) · [Apache-2.0](https://github.com/GiGGioSo/wavedev/blob/main/LICENSE) · Banner: Kazimir Malevich, *The Knife Grinder (Principle of Glittering)*, 1912–13, public domain.
