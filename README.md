<p align="center">
  <img src="https://raw.githubusercontent.com/GiGGioSo/wavedev/main/docs/banner.jpg" alt="Detail of Kazimir Malevich, The Knife Grinder (1912–13)" width="100%">
</p>

# wavedev

[![CI](https://github.com/GiGGioSo/wavedev/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/GiGGioSo/wavedev/actions/workflows/ci.yml)
[![License: Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-informational.svg)](https://github.com/GiGGioSo/wavedev/blob/main/LICENSE)

Run parallel, long-lived coding agent chats around one shared plan — and stay the one they talk to.

You shape a **wave** (`00_index.md` plus numbered guides `01_*.md`, `02_*.md`, …) with a planner chat. Each guide gets its own worker chat in `tmux`, Tern, or your own terminal, running Claude Code (`claude`), Codex (`codex`), or Oh My Pi (`omp`). wavedev tracks every chat, scope change, review, and commit in plain files with no daemon.

```text
$ wavedev status
Wave auth  /Users/me/waves/auth
planner: planner
manager: manager
01  done     session-store  v1  01-a idle
02  impl     token-refresh  v2  behind v1→v2  deps: 01  02-a waiting
03  plan     rollout-docs  v1  03-a working
reason missing: C4 02 (by user)
review open: R1 01 (chat R1)
question: 02-a form (wavedev question 02-a)
```

## Why wavedev

- **Direct chats first, automation on your terms.** wavedev starts human-in-the-loop — you talk directly to each agent and decide when work moves forward, with nothing automated behind your back. Because every workflow piece is explicit (profiles, prompts, triggers, `events.jsonl`, handlers, adapters), wavedev grows with you as you automate more of your workflow over time.
- **Around the chats, never inside.** It coordinates across parallel sessions without recreating what a single agent or its subagents already do well.
- **Extreme adaptation over a tiny core.** Plain files, no daemon, a separate `.wavedev/history.git` version store, one runtime dependency (`PyYAML`), and single-file adapters — built so you and your agents can reshape config, methodology, and integrations from wave to wave or guide to guide.

## Install

Requires `git`, Python ≥ 3.11, and at least one agent CLI (`claude`, `codex`, or `omp`). `tmux` or Tern is recommended.

**PyPI (recommended)**

```sh
uv tool install wavedev && wavedev init
```

Or with pipx: `pipx install wavedev && wavedev init`.

**Homebrew (macOS and Linux)**

```sh
brew install GiGGioSo/tap/wavedev && wavedev init
```

**Shell installer (no uv or Homebrew needed)**

```sh
curl -fsSL https://github.com/GiGGioSo/wavedev/releases/latest/download/install.sh | sh
```

The [installer](https://github.com/GiGGioSo/wavedev/blob/main/install.sh) uses `uv`, `pipx`, or a Python virtual environment, then runs `wavedev init`. It never uses `sudo` or edits your shell profile.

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

`wavedev init` installs the bundled agent skills (`wavedev`, `wavedev-onboarding`, `wavedev-adapter`), configures your harnesses, and runs diagnostics. Re-run it after changing config or upgrading.

## How a wave works

| Role | What it does |
|---|---|
| **Planner** | Keeps your intent across the wave: writes `00_index.md` and `NN_*.md` guides with you, pulls worker questions and drafts answers, records scope amendments. |
| **Manager** | Optional fresh chat on a cheaper model for routine ops: starting workers, arranging layouts, routing review findings, proposing commits, scheduling one-shot triggers. |
| **Workers** | One chat per guide (`plan` → `impl` → `done`). You talk to each worker directly. |
| **Reviewers** | One chat per review across one or more completed guides, against the exact guide snapshots and combined diff. |

**1. Configure.** Ask your agent to run the **`wavedev-onboarding`** skill. It audits your tools and repo, drafts `~/.config/wavedev/config.toml`, and verifies the setup. Using Codex? Trust wavedev's hooks once in Codex `/hooks`.

**2. Run a wave.** In any agent chat, ask *"Start a wave for auth"* or *"Turn this chat into a wave"* — the bundled **`wavedev`** skill handles the CLI. Or run commands directly:

```sh
cd ~/src/myproject
wavedev plan ~/waves/auth     # create a wave and open the planner (or `wavedev plan auth` with waves_dir)
# …shape 00_index.md and 01_*.md, 02_*.md with the planner…
wavedev start 01 02           # one worker chat per guide
wavedev status                # progress, behind guides, open questions, reviews
wavedev impl 01               # approve 01's plan and enter implementation
wavedev when 01 02 done -- review 01 02 --route each
wavedev manager               # optional helper chat
```

Already deep in a chat? Run `wavedev up ~/waves/auth` and exit the chat. With Tern or `tmux`, wavedev arranges to open the wave session with your conversation as planner alongside a manager. Run `wavedev enter` to enter manually. With `frontend = "none"`, use `wavedev open planner` in the current terminal.

## What makes it different

- **Observed lifecycle, explicit `done`.** Harness hooks report status (`working`, `waiting`, `idle`) and plan approval; ending a turn never finishes a guide. Workers finish by submitting a structured `report` (`## Summary`, `## Checks`) and calling `done`, which verifies claimed commits or saved patches. Operational guides can set `code_changes: false` to allow zero commits.
- **Worker questions & safe delivery.** The planner pulls open questions (`question`/`peek`) or queries a read-only fork (`ask`), drafts an answer, and sends only after your approval. `send` dismisses structured question forms automatically but refuses pending plan or permission prompts so typing never accidentally approves them.
- **Mid-wave scope changes & drift.** Every guide, index, report, and finding is versioned in `.wavedev/history.git` (never touching your project repo). Unrecorded hand edits stay allowed and surface as `reason missing` until annotated with `why`; edited guides mark active workers `behind v1→v2` and send the diff only on request.
- **Flexible git isolation.** Run in one working tree (`none`), one worktree per wave (`wave`), or one worktree and branch per guide (`guide`, branching from the first `depends_on` guide). Commit attribution is tracked per guide, with `commit_propose` flagging shared edits before any commit.
- **Cross-guide reviews & one-shot triggers.** Review several guides together against one deduplicated diff; `findings` splits results into `## <id>` sections so `--route each` sends each worker only its own findings. Schedule one-shot wavedev commands with `when` (shell `--sh` triggers are human-CLI only), and attach outbound `[[on]]` shell handlers for desktop alerts or external sync.
- **Stock defaults, easy customization.** Shipped prompts carry neutral wavedev methodology with zero personal rules baked in. Run `wavedev prompts copy <role>` to customize any template in `~/.config/wavedev/prompts/` (delete the copy to fall back), or drop a single-file Python adapter into `~/.config/wavedev/adapters/{harness,frontend}/` using the **`wavedev-adapter`** skill.

## Configure

Most setups need one file, `~/.config/wavedev/config.toml`. **Chat profiles** (`[chats.<name>]`) bind a harness, model, prompt includes, and native harness settings; **wave profiles** (`[profiles.<name>]`) assign a chat profile to each role.

```toml
schema_version = 1
frontend = "tmux"                     # tmux | tern | none | <custom adapter>
waves_dir = "~/waves"                 # wavedev plan auth creates ~/waves/auth
isolation = "guide"                   # none | wave | guide (git worktrees)

[commit]
rules = "@/home/me/rules/commits.md"  # inline text or "@path"

# Chat profiles. model = "<name>:<effort>"
[chats.default]
harness = "claude"
model = "opus:high"

[chats.fast]
harness = "codex"
model = "gpt-5.5:medium"
include = ["@/home/me/rules/style.md"]

[chats.cheap]
harness = "claude"
model = "haiku"

[chats.default.config.hooks]          # deep-merged into native harness config
Stop = [{ hooks = [{ type = "command", command = "say done" }] }]

# Wave profiles. Unlisted roles inherit defaults.
[profiles.default.roles]
impl = "fast"

[profiles.quick]                      # wavedev plan auth --profile quick
plan = false                          # workers start implementing right away
isolation = "none"

# Outbound handlers (run outside the harness sandbox; event JSON on stdin)
[[on]]
event = "guide.done"                  # globs work: "guide.*"
run = "ntfy publish wave '{guide} done'"
```

`@` paths are absolute or relative to the wave folder. Settings layer from defaults down to a single guide:

| Layer | Example |
|---|---|
| `wavedev.toml` above your waves | `root = true` plus shared settings for every wave under it |
| `<wave>/.wavedev/config.toml` | settings for one wave |
| Guide front matter | `profile: quick` or `code_changes: false` at the top of `03_docs.md` |
| Runtime override | `wavedev set 03 profile quick` |
| Environment | `WAVEDEV_FRONTEND=none wavedev start 01` |

Inspect effective settings with `wavedev config [guide]`. Browse `wavedev docs` or see [design §5](https://github.com/GiGGioSo/wavedev/blob/main/docs/design.md#5-config) for defaults and merge order.

## More

- [Design](https://github.com/GiGGioSo/wavedev/blob/main/docs/design.md) (how it works), [Decisions](https://github.com/GiGGioSo/wavedev/blob/main/docs/decisions.md) (why), [Roadmap](https://github.com/GiGGioSo/wavedev/blob/main/ROADMAP.md), [Changelog](https://github.com/GiGGioSo/wavedev/blob/main/CHANGELOG.md).
- **Upgrades & compatibility:** Follows semantic versioning with versioned state and config schemas (`schema_version`) — existing waves keep working across upgrades (even mid-wave), and `wavedev migrate --wave <dir>` upgrades a wave's files in place.
- [Contributing](https://github.com/GiGGioSo/wavedev/blob/main/CONTRIBUTING.md) · [Apache-2.0](https://github.com/GiGGioSo/wavedev/blob/main/LICENSE) · Banner: Kazimir Malevich, *The Knife Grinder (Principle of Glittering)*, 1912–13, public domain.
