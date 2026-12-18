---
name: wavedev
description: Start or adopt a wavedev wave from an existing chat, switch or manage an active wave, inspect wave status, reopen chats, or customize wavedev prompts, config, and adapters. Use whenever the user asks to start a wave, turn the current chat into a wave, check wave status, or tweak wavedev defaults.
---

# wavedev

## Context check

If `WAVEDEV_CHAT` is set, wavedev already manages this chat. Use the attached
wavedev tools directly, not shell CLI commands. Stay within this chat's role.
If the tools disappear, ask the user to exit this chat and run `wavedev reopen <chat>`
(or `wavedev open <chat>` in a terminal). Don't reconstruct caller settings or substitute shell commands.

## Start or adopt a wave from an unmanaged chat

Work from the project repo. Decide where the wave belongs before creating it:

1. Check `<repo-git-dir>/wavedev` for an active wave. Inspect it with `wavedev status`
   and reuse it if it covers this work rather than creating a duplicate.
2. Check `WAVEDEV_WAVES_DIR` and `waves_dir` (resolved from the current directory upward:
   `~/.config/wavedev/config.toml` or any `wavedev.toml` above cwd).
   With a configured folder, a bare name like `auth` resolves under it. Otherwise
   a bare name uses the current directory; pick or confirm a path like `~/waves/auth`.
3. Keep the wave outside the project's working tree unless the user explicitly
   asks otherwise. Explicit paths bypass `waves_dir`.

**Adopt this chat** to keep the current conversation as planner:

Run `wavedev up <wave_dir> [--profile <name>] [--session <id>] [--no-manager] [--no-handoff]`.
If detection fails, look up the harness session ID or ask the user, then retry with
`--harness <h> --session <id>`. To reuse the current frontend session, set
`session = "current"` in config, not `up --session`.

Tell the user to exit this chat. If the frontend isn't `none` and handoff is armed,
exiting opens the planner and manager (if enabled) and focuses the wave session.
Otherwise tell the user to run `wavedev enter` from the repo after exiting (add
`--no-manager` to skip the manager), or `wavedev open planner` with `frontend = "none"`.

**Start fresh** for a new planner conversation:

Run `wavedev plan <wave_dir> [--profile <name>] [--session <name|current>] [--no-manager]`.
It opens the planner, starts the manager unless `auto_manager = false` or `--no-manager`,
and focuses the wave session. With `frontend = "none"`, only the planner runs in this terminal.
If the planner isn't running interactively, tell the user to run `wavedev open planner` in a terminal.

## Operate an active wave from an unmanaged chat or terminal

| Command | Purpose |
| --- | --- |
| `wavedev status [--all]` | Inspect progress, questions, ongoing reviews and finished reviewers whose chats are still open. |
| `wavedev use <wave_dir>` | Switch the repo's active wave. An existing local wave wins over `waves_dir`. |
| `wavedev enter [--no-manager]` | Return to the wave session and focus the planner. |
| `wavedev config [guide] [--json]` | Inspect resolved settings, profiles and roles. |
| `wavedev docs [page \| search ...]` | List, read or search bundled reference pages. |
| `wavedev manager` | Start a manager chat for routine operations. |
| `wavedev reopen <target>` | Resume a closed chat through the frontend. |
| `wavedev open <target>` | Run the chat in the current terminal. |
| `wavedev events` | Read recent wave events. |
| `wavedev changes` | Inspect recorded guide and index changes. |
| `wavedev triggers` | List active triggers. |
| `wavedev prune [CHAT ...]` | Close named chats, or only workers of done guides and finished reviewers if none are named. |
| `wavedev peek TARGET` | Inspect a live screen, including rendered surfaces in Tern. |
| `wavedev send TARGET TEXT ...` | Send a message; not a response to a pending plan or permission prompt. |
| `wavedev send TARGET --findings REVIEW` | Send saved review findings without additional text. |
| `wavedev send TARGET [TEXT ...] --guide-update` | Send a guide update with an optional note in one message. |
| `wavedev send TARGET --revise-plan "FEEDBACK"` | Give a live omp worker feedback on its pending plan without approving it; requires the updated extension. |

Choose worktree isolation before `wavedev start`: the worker plans there from its first launch.
Record nonblank reasons with `record_change` or `why` before sending a guide update.
Use explicit revision only for plan feedback. On unsupported harnesses, have the user give feedback
in the worker's terminal. Approve in the harness, or use `wavedev impl GUIDE` only after user approval.
Leave permission prompts to the user in the worker's terminal.
When a `.sent` event says `confirmed: false`, do not assume the harness accepted the prompt.

For wavedev command triggers, pass separate tokens, e.g. `wavedev when 01 done -- review 01`.
Check `status` or `events` after `trigger.fired`; dispatch is not successful completion.

Shell triggers (`wavedev when <guides> <event> --sh "<cmd>"`) run unattended
outside the harness sandbox. Only a human at the CLI may register them.

## Customize stock defaults

- **Prompts:** `wavedev prompts path` locates bundled templates. Run `wavedev prompts copy <name>`
  (e.g. `planner`, `manager`, `plan`, `impl`, `review`) and edit `~/.config/wavedev/prompts/<name>.md`.
  Add `--dir <wave>/.wavedev/prompts` for a wave-only copy. Delete the copy to
  restore the next applicable template, or stock if no other override applies.
  Put role-specific rules in `[role_overrides.<role>]` `include` rather than duplicating
  them across chat profiles. See `wavedev docs profiles` for ordering and precedence.
- **Config and profiles:** Edit `~/.config/wavedev/config.toml`, a directory's `wavedev.toml`,
  or `<wave>/.wavedev/config.toml`. Use **`wavedev-onboarding`** to redesign profiles, roles, or hooks.
- **Custom frontends or harnesses:** Use **`wavedev-adapter`**.
