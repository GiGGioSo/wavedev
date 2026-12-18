---
name: wavedev-onboarding
description: Onboard a user to wavedev — audit their tools, agent configs, and repo, explain wavedev briefly, co-design their config (profiles, role models, rules, native harness settings, hooks, custom adapters), then write and verify it. Use when setting up wavedev for the first time, redesigning profiles/harnesses/frontends, or troubleshooting initial setup.
---

# wavedev Onboarding

Goal: a working, tailored config in as few exchanges as possible.

## Style

- **Lean by default, deep on request.** One short sentence per idea; no preambles, recaps, or feature tours. Expand only when the user asks or a choice truly needs it.
- **Decide, don't survey.** Each question carries your recommendation, chosen from the audit, so the user can just accept it. Skip questions the audit already answers.
- **Small batches.** At most 3 questions at a time, via the harness's question/form tool (`ask`, `AskUserQuestion`, `request_user_input`) when available.
- **Show, don't describe.** Prefer a short TOML draft over paragraphs about keys.

## 1. Audit quietly (read-only, never read secrets or auth files)

- **Tools on PATH:** `wavedev`, `git`, `tmux`/`tern`, `claude`/`codex`/`omp`; also note non-built-in terminals/agents (`zellij`, `wezterm`, `kitty`, `cursor-agent`, `opencode`, `aider`) and notifiers (`ntfy`, `terminal-notifier`, `osascript`, `notify-send`).
- **Agent setup:** non-secret configs (`~/.omp/agent/config.yml`, `~/.claude/settings.json`, `~/.codex/config.toml`) and personal rules/skills (`~/.agents/skills/`, `~/.claude/skills/`, `~/.claude/CLAUDE.md`): models and efforts they already use.
- **wavedev state:** `~/.config/wavedev/config.toml`, `~/.config/wavedev/adapters/`, `wavedev doctor`.
- **Repo** (cwd, else ask): `AGENTS.md`/`CLAUDE.md`, `git log -n 10 --oneline` (→ `commit.rules`), and parallelism hazards (shared DBs, fixed ports, Docker Compose, heavy builds → whether `isolation = "guide"` is safe).

## 2. Open with findings + the 30-second model

In one compact message:
- What you found (3–5 bullets, only what matters for config).
- wavedev in four lines:
  - Orchestrates parallel, long-lived chats you talk to directly; file-based, no daemon.
  - A wave = a folder of numbered Markdown guides (`01_*.md`…) plus `.wavedev/` state.
  - Roles: planner (keeps intent, curates guides), optional cheap manager (routine ops), one worker per guide (`plan` → `impl` → `done`), reviewer (diff findings).
  - Small and hackable: custom adapters are one Python file in `~/.config/wavedev/adapters/`.
- First questions (below). Offer "want more detail?" instead of front-loading it.

## 3. Questions (recommend a default for each)

**Round 1 — essentials:**
1. **Main friction** wavedev should fix (context switching, aligning parallel tasks, review loops, commits) — shapes everything else.
2. **Config scope:** global `~/.config/wavedev/config.toml` (recommended), a waves-dir `wavedev.toml` with `root = true`, or per-wave `.wavedev/config.toml`. Wave settings resolve from the wave dir upward (only `waves_dir`, used before a wave path exists, resolves from cwd upward).
3. **Frontend + harnesses:** confirm from the audit. If they prefer a non-built-in terminal or agent CLI, offer a `wavedev-adapter` build rather than `frontend = "none"`.

**Round 2 — upgrades, only those the audit supports** (propose concretely, one line each):
- **Wave location:** suggest `waves_dir = "~/waves"` in the user config so `wavedev plan auth` and `wavedev up auth` use `~/waves/auth` outside the repo.
- **Role models:** e.g. strong model for planner/plan/review, fast one for impl, cheap one for manager.
- **Profiles:** 2–3 named profiles (e.g. `default`, `fast` with `plan = false`, `deep` with `isolation = "guide"`).
- **Rules:** use `[role_overrides.<role>]` `include` for role-specific rules, `[chats.<name>]` `include` for rules tied to a chat profile, and `commit.rules` for commit policy.
- **Native settings:** `[chats.<name>.config]` (omp `prewalk`, Claude `hooks`, Codex `-c` overrides).
- **Notifications:** `[[on]]` handlers (`ntfy`, `osascript`/`notify-send`).

## 4. Draft, write, verify

Read `references/config.md` before drafting so keys, paths, and merge rules are exact.
1. Show the TOML with one-line comments only where a choice isn't obvious. Omit defaults; stamp `schema_version = 1`.
2. Get explicit OK before writing; call out any `[[on]]` command or custom hook (they run outside harness sandboxes).
3. Write it, run `wavedev init`, and fix `doctor` failures until clean. If Codex is configured, tell the user to trust the hooks in Codex `/hooks`.
4. Finish with the exact first-wave commands for their repo: `cd <repo> && wavedev plan <wave_dir>` (or `wavedev up <wave_dir>`, then exit and `wavedev open planner`), then `start`, `status`, `impl`.
   They can also ask any agent chat to start a wave or adopt the current conversation via the bundled **`wavedev`** skill. To tweak a stock prompt, run `wavedev prompts copy <role>` and edit the copy.

## 5. Custom adapters

Non-built-in terminal or agent CLI, or extending a built-in → hand off to **`wavedev-adapter`** (single file in `~/.config/wavedev/adapters/{frontend,harness}/<name>.py`).
