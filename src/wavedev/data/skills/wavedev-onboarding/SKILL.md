---
name: wavedev-onboarding
description: Onboard a user to wavedev — explain how it works, understand their workflow and skill level, generate and verify their wavedev config, and point them to custom adapter authoring when their terminal or agent CLI is not built in. Use when setting up wavedev for the first time, tuning profiles/harnesses/frontends, or troubleshooting initial setup.
---

# wavedev Onboarding

Guide the user from zero to a clean, working `wavedev` configuration tailored to how they work.

## 1. Probe Silently First

Before asking anything, inspect the environment in one quick pass:
- Check available binaries: `wavedev`, `git`, `tmux`, `tern`, `claude`, `codex`, `omp` (and note other installed multiplexers/agent CLIs if obvious).
- Check existing config: `~/.config/wavedev/config.toml`, `~/.config/wavedev/adapters/`, and any `wavedev.toml` walking up from the wave dir the user plans to use (from `cwd` only if they have none yet). Config is found from the **wave dir**, never from the project repo or `cwd`, so the folder the user runs onboarding in doesn't matter.
- If `wavedev` is installed, run `wavedev doctor`.

## 2. Explain `wavedev` Briefly

Give a concise mental model grounded in what you found on their machine, then check their experience level (new to parallel agent chats, comfortable with agent CLIs, or power user):
- **Not an autonomous factory:** `wavedev` is a file-based, daemonless orchestrator for **parallel, long-lived chats you talk to directly**. It orchestrates *around* chats, never inside them.
- **A wave:** A directory of numbered Markdown guides (`01_*.md`–`99_*.md`, optional `00_*.md` index) plus `.wavedev/` state and a separate `history.git` version store.
- **Roles:**
  - **Planner:** Holds intent across the wave, edits guides, pulls worker questions and drafts answers (nothing is sent without your approval). Start fresh (`wavedev plan`) or adopt your current chat (`wavedev up`).
  - **Manager** *(optional, cheaper model)*: Mechanical ops — starting workers, layouts, routing review findings, proposing commits, one-shot triggers (`when`).
  - **Workers:** One chat per guide (`plan` → `impl` → `done`). Ending a turn is never done; workers submit `report` and call `done`.
  - **Reviewer:** Reviews completed guides' diffs and writes structured `findings`.
- **Small & hackable:** ~3.7k LOC of Python with one runtime dependency (`PyYAML`). Built-in adapters are 50–220 LOC single files, and custom adapters drop straight into `~/.config/wavedev/adapters/{frontend,harness}/<name>.py`.

## 3. Adaptive Interview

Prefer the harness's interactive question/form tool (`ask`, `AskUserQuestion`, `request_user_input`) when available; otherwise ask short plain-text batches (2–4 questions at a time). Skip anything already obvious from your probe.

**Core (everyone):**
1. **Experience & scope:** New / intermediate / power user? Where should the config live? (default: global)
   - Global `~/.config/wavedev/config.toml`: every wave on this machine.
   - A `wavedev.toml` in a folder that holds waves (e.g. `~/work/waves/wavedev.toml`, `root = true` to stop the walk): every wave under it. A `wavedev.toml` in the project repo applies only to waves stored inside that repo.
   - One wave's `<wave>/.wavedev/config.toml`: that wave only; write it before the first `wavedev start`.
2. **Frontend:** `tmux`, `tern`, `none` (manual terminals), or another terminal/multiplexer (e.g. Zellij, WezTerm, Kitty → offer to build a custom adapter with `wavedev-adapter`)?
3. **Harnesses & role split:** Which installed harnesses (`claude`, `codex`, `omp`, or custom → `wavedev-adapter`)? One model everywhere, or split by role (e.g. stronger `planner`/`plan`/`review`, faster `impl`, cheap `manager`)?
4. **Workflow defaults:** Plan step before implementing (`plan = true` vs `false`)? Workers commit their own work (`commit.instruct = true`) or save a patch (`false`)? Default git isolation (`none`, `wave`, or `guide` worktrees)?

**Power-user options (only if they want them):**
5. **Wave profiles:** Named ways of working (e.g. `default`, `fast` with `plan = false`, `deep` with `isolation = "guide"` and stronger models)?
6. **Personal rules & prompt includes:** Extra prompt files (`include = ["@/abs/path/to/rules.md"]`) or `commit.rules`?
7. **Harness-native settings & outbound hooks:** Per-chat `config` deep-merge (`omp.yml` settings like `prewalk`, Claude `settings.json` custom `hooks`, Codex `-c` overrides) and trusted `[[on]]` notifications?

## 4. Generate Config & Verify

Before writing TOML, read `references/config.md` for exact keys, merge rules, and pitfalls.
- Emit **minimal** TOML: include `schema_version = 1` and only keys that differ from `defaults.toml`.
- Show the exact file path and contents for approval before writing (especially if `[[on]]` shell handlers or custom hooks are included — `[[on]]` runs outside harness sandboxes).
- Write the approved config file(s).
- If Codex is configured, run `wavedev setup codex` and remind the user to trust the hooks in Codex `/hooks`.
- Run `wavedev doctor` and resolve any reported issues until it exits clean.
- End with a tailored 4-line first-wave command sequence (`cd <project repo> && wavedev plan <wave_dir>` or `wavedev up <wave_dir>`, `start`, `status`, `impl`). After `up`, the user exits and runs `wavedev open planner` to get wavedev's tools and hooks in that chat.

## 5. Custom Adapters

Whenever the user prefers a terminal multiplexer or agent CLI that isn't built in — or wants to customize a built-in adapter — encourage building one rather than settling for `none`. Hand off to the **`wavedev-adapter`** skill (a drop-in single Python file in `~/.config/wavedev/adapters/{frontend,harness}/<name>.py`).
