# ![wavedev](https://raw.githubusercontent.com/GiGGioSo/wavedev/371d735fb29b9c890d4432812855bf19b5e420c7/docs/cast-book.jpg)

**Run parallel, long-lived coding agent chats around one shared plan — and stay the one they talk to.** · [wavedev.art](https://wavedev.art/)

> **Beta (`0.x`).** wavedev works day to day but is still changing quickly: minor releases may change commands, config and adapter contracts. Existing waves keep working across upgrades.

A **wave** is a shared plan for a piece of work. You shape it with a planner chat and divide it into numbered Markdown files called **guides**. Each guide gets its own worker chat. You can follow one worker closely while the others work in parallel.

wavedev coordinates **between chats**. Inside each chat, your coding agent keeps its own tools, instructions and subagents.

```text
$ wavedev status
Wave auth  /Users/me/waves/auth
planner: planner
manager: manager
01  done     session-store  v1  01-a idle
02  impl     token-refresh  v2  behind v1→v2  02-a working
03  plan     rollout-docs  v1  03-a waiting
question: 03-a form (wavedev question 03-a)
```

Guide 01 is done. Worker `02-a` is still working from an older guide. Worker `03-a` has a question.

By default, you decide when to start workers, approve plans and request reviews. As your workflow takes shape, you can turn repeated instructions into prompts, assign different agents to different roles and automate the handoffs you trust. It all runs from plain files, without a daemon.

[Command reference](https://github.com/GiGGioSo/wavedev/blob/main/src/wavedev/data/docs/cli.md) · [Configuration](https://github.com/GiGGioSo/wavedev/blob/main/src/wavedev/data/docs/config.md) · [Changelog](https://github.com/GiGGioSo/wavedev/blob/main/CHANGELOG.md)

## Install

**Tell your agent**

```text
Install wavedev with
`uv tool install wavedev`, run
`wavedev init`, then use the
wavedev-onboarding skill to set me up.
```

**Or run it yourself**

```sh
uv tool install wavedev && wavedev init
```

Requires Git, Python 3.11+ and a coding agent CLI. Built-in adapters support Claude Code (`claude`), Codex (`codex`) and Oh My Pi (`omp`). The defaults use Claude Code in `tmux`.

`wavedev init` installs the bundled skills, runs setup for configured agents and checks your tools. The **`wavedev-onboarding`** skill inspects your tools and repo, helps you choose models and a terminal, and writes `~/.config/wavedev/config.toml` with your approval.

Re-run `wavedev init` after changing configuration or upgrading. In Codex, trust the hooks once in `/hooks`.

<details>
<summary>Other ways in · pipx, Homebrew, shell installer, source</summary>

**pipx**

```sh
pipx install wavedev && wavedev init
```

**Homebrew** · macOS and Linux

```sh
brew install GiGGioSo/tap/wavedev && wavedev init
```

**Shell installer** · uses uv, pipx or a Python virtual environment, then runs `wavedev init`. No `sudo` or shell profile edits.

```sh
curl -fsSL https://github.com/GiGGioSo/wavedev/releases/latest/download/install.sh | sh
```

To inspect the [installer](https://github.com/GiGGioSo/wavedev/blob/main/install.sh) before running it:

```sh
cd "$(mktemp -d)"
curl -fsSL https://github.com/GiGGioSo/wavedev/releases/latest/download/install.sh -o install.sh
less install.sh
sh install.sh --dry-run
```

**From a checkout**

```sh
uv tool install . && wavedev init
```

</details>

## How a wave works

A wave has its own folder, usually outside the project checkout. `00_index.md` describes the overall goal and how the work fits together. Each guide (`01_*.md`, `02_*.md`, …) describes one outcome, its scope and how to verify it.

| Role | Responsibility |
| --- | --- |
| **Planner** | Maintains the index and guides with you. Keeps track of decisions that affect more than one worker. |
| **Manager** | Handles routine requests like starting workers, arranging panes and routing findings. This optional chat keeps those details out of the planner’s conversation. |
| **Worker** | Owns one guide. Proposes a plan, implements it after approval and reports what changed and which checks ran. |
| **Reviewer** | Checks one or more completed guides against their combined diff and the exact instructions each worker finished with. |

`tmux` and Tern host the chats in one session and support layouts and message delivery. You can also use your own terminals.

### Start or resume a wave

From a coding agent chat in your project repo, ask **“Start a wave for auth”** or **“Turn this chat into a wave.”** The bundled `wavedev` skill handles the commands.

To start fresh from the terminal:

```sh
wavedev plan ~/waves/auth
```

This opens the planner and, in `tmux` or Tern, a manager by default. Add `--no-manager` to skip it. To keep an existing conversation as the planner, run `wavedev up ~/waves/auth` from that chat instead, then exit it to hand it over.

Once the guides exist, you can ask the planner or manager to coordinate the work, or use the CLI directly from the repo:

| Command | Effect |
| --- | --- |
| `wavedev start 01 02` | Open a worker chat for each guide. |
| `wavedev status` | Show progress, changed guides, questions and reviews. |
| `wavedev question 03` | Read the worker’s pending question. |
| `wavedev impl 01` | Approve guide 01’s plan and leave the harness’s plan UI. |
| `wavedev review 01 02` | Review both completed guides together. |
| `wavedev prune` | Close chats for completed guides and finished reviews; leave unfinished work open. |
| `wavedev enter` | Return to the active wave’s planner. |
| `wavedev reopen 02` | Resume a closed worker chat. |
| `wavedev use ~/waves/auth` | Switch the repo’s active wave. |

With `frontend = "none"`, use `wavedev open planner` or `wavedev open 02` to run a chat in the current terminal. Type replies there.

## Coordinating parallel work

**Progress.** A guide’s phase (`todo`, `plan`, `impl`, `done`) is separate from its chat’s activity (`working`, `waiting`, `idle`, `exited`). An idle worker may still have work left. To finish, it submits a report and calls `done`. wavedev checks its commits or saves a patch, depending on configuration.

**Questions.** You can answer a worker directly or ask the planner to read the question in context and draft a reply. Ordinary `wavedev send` refuses pending plans and permissions. If a send is marked unconfirmed, check the worker before assuming it arrived.

**Plan feedback.** With the updated omp extension, `wavedev send 01 --revise-plan "Add a rollback check"` sends feedback to a live worker’s pending plan without approving it. For other harnesses, revise in the worker’s terminal. Permission prompts always go to the user.

**Changes to guides.** Edit a guide yourself or revise it with the planner. `behind v1→v2` means wavedev last sent version 1 and the guide is now at version 2. Record the reason with `record_change`, or use `wavedev changes 02` and `wavedev why` to fill in missing reasons. `wavedev send 02 "Focus on the new edge case" --guide-update` sends the diff, reasons and optional note as one message; it refuses to send any of it while an included change has no reason.

**Git isolation.** Workers share your checkout by default (`none`). Before starting a guide, you can give the whole wave a shared worktree (`wave`) or each guide its own branch and worktree (`guide`). Its worker plans and implements in that directory; approving a plan in the harness normally keeps the same chat running. Nothing merges back automatically. The guides have their own version history in `.wavedev/history.git`, separate from the project’s commits.

Concurrent guides in one checkout can auto-claim each other's commits at `done`. Prefer `isolation = "guide"` for concurrent work, or use `wavedev commits` to fix attribution.

**Reviews and automation.** A reviewer can check related guides together. With `--route each`, wavedev sends each worker only its own findings. Request a review when you’re ready, or schedule it in advance:

```sh
wavedev when 01 02 done -- review 01 02 --route each
```

This dispatches once, when both guides are done. Check `wavedev status` or `wavedev events` to see what happened; firing does not establish success. For recurring actions, see [triggers, event handlers and manager notices](https://github.com/GiGGioSo/wavedev/blob/main/src/wavedev/data/docs/triggers.md). Only configure trusted `[[on]]` commands: they run outside the agent sandbox.

## Configuration

The agent, model and instructions can differ by role. A **chat profile** defines how to run a chat. A **wave profile** assigns chat profiles to roles and sets defaults for the work.

For example, this `~/.config/wavedev/config.toml` keeps the standard planner and manager, uses Codex for implementation and gives each guide its own worktree:

```toml
schema_version = 1
waves_dir = "~/waves"
isolation = "guide"

[chats.builder]
harness = "codex"
model = "gpt-5.5:medium"

[profiles.default.roles]
impl = "builder"
```

With `waves_dir` set, `wavedev plan auth` creates the wave under `~/waves`. Shared settings can be overridden for a directory of waves, a single wave or one guide. `wavedev config 02` shows the effective settings for guide 02.

**Prompts.** `wavedev prompts copy review` puts an editable copy of the reviewer’s instructions in `~/.config/wavedev/prompts/review.md`. Delete the copy to remove the override. Use `include` under `[role_overrides.<role>]` for rules that follow a role, or under `[chats.<name>]` for rules that follow a chat profile.

**Adapters.** The agent CLI and the terminal that hosts it are independent choices. Each adapter is a single Python file. You or your agent can add a new one without changing wavedev itself. The `wavedev-adapter` skill works from the same interfaces as the [built-in adapters](https://github.com/GiGGioSo/wavedev/tree/main/src/wavedev/adapters).

Run `wavedev docs` to browse the bundled manual, or search it with `wavedev docs search isolation`.

<details>
<summary>What’s stored in a wave?</summary>

The index and guides sit alongside `reports/` and `findings/`. The `.wavedev/` directory holds chat and guide state, events, configuration and version history. Machine-local files such as pane handles and logs live under `.wavedev/local/`.

</details>

## Privacy

wavedev sends no telemetry and uploads nothing to its maintainer. It launches agent CLIs that you install and sign in to separately, and those CLIs send your prompts, code and wave context to your provider under that provider’s terms and privacy settings ([Claude Code](https://code.claude.com/docs/en/legal-and-compliance), [Codex](https://help.openai.com/en/articles/11369540-using-codex)). Adapters and `[[on]]` handlers you configure can send data elsewhere.

By default, wavedev exports chat transcripts to `.wavedev/transcripts/` when available, and they are not git-ignored. Check them before sharing a wave. Set `share_transcripts = false` before creating a wave to git-ignore its transcripts, or `transcripts = false` to stop future exports. Neither setting removes copies already written or committed.

wavedev is an independent project, not affiliated with or endorsed by Anthropic or OpenAI.

---

[Profiles](https://github.com/GiGGioSo/wavedev/blob/main/src/wavedev/data/docs/profiles.md) · [Git and worktrees](https://github.com/GiGGioSo/wavedev/blob/main/src/wavedev/data/docs/git.md) · [Design](https://github.com/GiGGioSo/wavedev/blob/main/docs/design.md) · [Decisions](https://github.com/GiGGioSo/wavedev/blob/main/docs/decisions.md) · [Roadmap](https://github.com/GiGGioSo/wavedev/blob/main/ROADMAP.md) · [Contributing](https://github.com/GiGGioSo/wavedev/blob/main/CONTRIBUTING.md) · [CI](https://github.com/GiGGioSo/wavedev/actions/workflows/ci.yml) · [Apache-2.0](https://github.com/GiGGioSo/wavedev/blob/main/LICENSE)

Copyright 2026 Gioele Pettarini. Licensed under the [Apache License 2.0](https://github.com/GiGGioSo/wavedev/blob/main/LICENSE).

*Cover after Kazimir Malevich’s costume designs for Victory Over the Sun (1913): Old-timer and Athlete of the Future. The originals are in the public domain; the wavedev mark is drawn from the latter. [Artwork sources and rights](https://github.com/GiGGioSo/wavedev/blob/main/docs/artwork.md).*
