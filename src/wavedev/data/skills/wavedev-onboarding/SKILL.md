---
name: wavedev-onboarding
description: Onboard a user to wavedev — audit their dev tools, agent configs, and repo workflow, explain wavedev cleanly without assuming prior familiarity, co-design an elevated multi-agent setup (profiles, rules, native harness features, outbound hooks, or custom adapters), and write + verify their config. Use when setting up wavedev for the first time, redesigning profiles/harnesses/frontends, or troubleshooting initial setup.
---

# wavedev Onboarding

Act as a workflow architect, not a form filler. Audit what the user actually has on their machine and in their repo, explain `wavedev` clearly, and co-design a setup that matches — and upgrades — how they work.

## 1. Deep Read-Only Audit (Before Talking)

Run one quiet, read-only pass (never read API keys, tokens, or auth files):
- **CLI & terminal landscape:** Check `wavedev`, `git`, built-in frontends (`tmux`, `tern`), built-in harnesses (`claude`, `codex`, `omp`), **non-built-in** alternatives (`zellij`, `wezterm`, `kitty`, `cursor-agent`, `opencode`, `aider`), and notification/integration CLIs (`ntfy`, `terminal-notifier`, `osascript`, `notify-send`, `gh`).
- **Existing agent ecosystem:** Inspect non-secret config files if present (`~/.omp/agent/config.yml`, `~/.claude/settings.json`, `~/.codex/config.toml`) plus personal rules/skills (`~/.agents/skills/`, `~/.claude/skills/`, `~/.claude/CLAUDE.md`) to see which models, reasoning efforts, skills, and coding rules the user already trusts.
- **Existing wavedev state:** Check `~/.config/wavedev/config.toml`, `~/.config/wavedev/adapters/`, and run `wavedev doctor` if `wavedev` is installed. (Remember: waves resolve `wavedev.toml` walking up from the **wave dir**, never from the project repo or shell `cwd`.)
- **Project / repo dissection:** If `cwd` is a git repo (otherwise ask which repo they primarily work on), inspect `AGENTS.md`/`CLAUDE.md`, recent `git log -n 10 --oneline` (commit conventions → `commit.rules`), and project shape (shared DBs, fixed ports, Docker Compose, heavy builds → whether `isolation = "guide"` worktrees are safe or need care).

## 2. Reflect Back & Establish Mental Model

Never skip the mental model just because tools are already installed — only calibrate depth after the user tells you their familiarity.
1. **Reflect what you found:** Concisely summarize their detected stack (harnesses, models, terminals, personal rules/skills, repo commit style & parallelism constraints) and note any non-built-in tools or untapped capabilities.
2. **Ground `wavedev` in 4 points:**
   - **Orchestrates around chats, not inside them:** File-based, daemonless orchestrator for **parallel, long-lived chats you talk to directly**. Not an autonomous software factory.
   - **A wave:** A directory of numbered Markdown guides (`01_*.md`–`99_*.md`, optional `00_*.md` index) + `.wavedev/` state + separate `history.git` version store.
   - **Roles:** **Planner** (intent keeper; curates guides, pulls worker questions, drafts answers — nothing sent without your OK; start via `wavedev plan` or adopt an existing chat via `wavedev up`), **Manager** *(optional, cheaper model for mechanical ops, layouts, findings routing, commits, `when` triggers)*, **Workers** (`plan` → `impl` → `done`; ending a turn ≠ done — workers submit `report` and call `done`), **Reviewer** (diffs + structured `findings`).
   - **Small & hackable:** ~3.7k LOC Python, single runtime dependency (`PyYAML`). Built-in adapters are 50–220 LOC single files, and custom adapters drop straight into `~/.config/wavedev/adapters/{frontend,harness}/<name>.py`.

## 3. Outcome-Driven Workflow Design

Prefer the harness's interactive question/form tool (`ask`, `AskUserQuestion`, `request_user_input`) when available; otherwise ask focused batches (2–4 questions). Ask about **what they are trying to achieve and what slows them down**, not just bare config keys:

**Round 1 — Goals, familiarity, and structure:**
1. **Familiarity & goal:** New to `wavedev` / parallel chats, or tuning an existing workflow? What's the main friction they want `wavedev` to solve (context switching, keeping parallel tasks aligned, review loops, cleaner commits)?
2. **Config scope:** Global `~/.config/wavedev/config.toml` (default — applies to every wave), a waves-directory `wavedev.toml` (e.g. `~/work/waves/wavedev.toml` with `root = true` — applies to waves under it, *not* repos outside it), or per-wave `<wave>/.wavedev/config.toml` (write before first `wavedev start`)?
3. **Frontend & harnesses:** Confirm terminal frontend and harnesses — and if the audit found a preferred non-built-in multiplexer or agent CLI (e.g. Zellij, WezTerm, Cursor), actively offer to build a drop-in adapter via `wavedev-adapter` instead of settling for `none`.

**Round 2 — Elevating the workflow (propose concrete upgrades, don't hide them):**
Propose options grounded in their audit rather than waiting for them to ask:
4. **Role & model specialization:** Same model everywhere, or split roles across harnesses/tiers (e.g. deep reasoning for `planner`/`plan`/`review`, fast/cheap coding model for `impl`, cheap model for `manager`)?
5. **Wave profiles:** Offer 2–3 named profiles matching how their work varies (e.g. `default` balanced with `plan = true`, `fast` skipping plan mode with `plan = false`, `deep` with `isolation = "guide"` worktrees and stronger models) plus git/commit style (`isolation`, `commit.instruct`, `commit.rules` distilled from their repo's `git log`).
6. **Personal rules, native harness features & reactive hooks:**
   - Wire discovered personal rules/skills into `include = ["@/abs/path/..."]` or `commit.rules`.
   - Leverage `[chats.<name>.config]` deep-merge for harness-native features (`omp.yml` settings like `prewalk`, Claude `settings.json` custom `hooks`, Codex `-c` overrides).
   - Offer trusted `[[on]]` outbound handlers for notifications (`ntfy`, `osascript`/`notify-send`) or reactive external sync (e.g. a small script updating Notion/Linear/Slack on `guide.*` / `review.done` events).

## 4. Propose Blueprint, Write & Verify

Read `references/config.md` before drafting TOML so every key, path rule, and merge behavior is exact.
1. **Present a tailored blueprint** explaining *why* each section exists (profiles, role splits, includes, native `config`, `[[on]]` handlers). Omit untouched defaults from `defaults.toml` so the file stays readable, and always stamp `schema_version = 1`.
2. **Confirm before writing** (explicitly flag any `[[on]]` shell commands or custom hooks — `[[on]]` runs outside harness sandboxes). Iterate if they want adjustments.
3. **Write & verify:**
   - Write the approved config file(s).
   - Run `wavedev init` (refreshes skills, runs `setup` for configured harnesses such as Codex, and runs `wavedev doctor`). If Codex is configured, remind the user to trust the hooks in Codex `/hooks`.
   - Resolve any `doctor` failures until clean.
4. **Finish with a repo-tailored first-wave sequence:**
   - Show the exact commands for their repo and setup (`cd <repo> && wavedev plan <wave_dir>` or `wavedev up <wave_dir>` — noting that after `up`, exit and run `wavedev open planner` to load wavedev's tools and hooks — followed by `start`, `status`, `impl`).

## 5. Custom Adapters

Whenever the user prefers a non-built-in terminal or agent CLI — or wants to extend a built-in — hand off to **`wavedev-adapter`** and encourage building a single-file Python adapter in `~/.config/wavedev/adapters/{frontend,harness}/<name>.py`.
