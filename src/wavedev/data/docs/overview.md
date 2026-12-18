# Wave overview

Start or adopt a planner, turn work into numbered guides and supervise workers through review.

## Start from the project repository

Run `wavedev init` to install skills, configure supported harnesses and check prerequisites.
Keep the wave directory separate from the project checkout so plans and reports stay out of project commits.
Pick one way to start:

- `wavedev plan ~/waves/auth` starts a fresh planner in the configured frontend.
- `wavedev up ~/waves/auth` adopts the current harness conversation as planner.
  Exit that conversation after adoption so the handoff can resume it in the wave session.
- `wavedev enter` brings you back to the planner. Use it after exit if handoff is unavailable
  or if you chose `up --no-handoff`.

With `auto_manager = true`, normal frontend startup also brings up the manager.
Use `--no-manager` on `plan`, `up` or `enter` to opt out, then `wavedev manager` when needed.
The default session is `wave-{wave}`. Set `session = "current"` to reuse the current frontend session.
For a chat in this terminal rather than the frontend, use `wavedev open planner`.
With `frontend = "none"`, run chats in your own terminals.

## Locate the active wave

`plan`, `up` and `use` set the project's active-wave pointer in Git.
`wavedev status` checks `--wave PATH`, then `WAVEDEV_WAVE`, then a wave in or above
this directory, then the pointer. Use `wavedev use ~/waves/auth` to switch the pointer.
A bare wave name resolves under `waves_dir` when configured; a path bypasses that setting.

## Wave files and roles

- The planner maintains the `00_*.md` index and `NN_*.md` guides, e.g. `01_login.md`.
  Give each guide a goal, boundaries and observable acceptance checks.
- The manager handles requested launches, questions, routing and layout.
  Both coordination roles can inspect settings with `config` and look up `docs`.
- A worker owns one guide. `plan` and `impl` are its planning and implementation roles.
  Its `report` tool writes `reports/NN.md`; don't edit that file by hand.
- A reviewer checks completed work and submits `findings/R1.md` through `findings`.
- The `ask` role answers in a read-only fork without interrupting the live conversation.

Optional YAML front matter between `---` lines holds guide metadata and settings.
The guide's `active` or `dropped` status is distinct from its execution phase.
`.wavedev/` stores wave configuration, chat and guide state, events and history.
Use commands and tools for state changes; don't edit generated records.

## Guide lifecycle: todo -> plan -> impl -> done

1. Inspect `wavedev config 01` before launch. Run `wavedev start 01` for a todo guide.
   Choose isolation first: with guide or wave isolation, planning starts in the worktree.
2. During planning, read the proposal and resolve questions. With the updated omp extension,
   `wavedev send 01 --revise-plan "Add a rollback check"` gives feedback without approval.
   Otherwise give feedback in the worker's terminal. When ready, approve in the worker's plan UI
   or run `wavedev impl 01`. If planning is unnecessary, `start 01 --no-plan` enters implementation directly.
3. The worker implements, checks its work, submits a report and calls `done`.
   Ending a turn or closing a pane does not complete the guide.
4. Check `wavedev status` and optionally run `wavedev review 01` for a separate review.

## Human control and automation

Use `question`, `peek` or `ask` to investigate before sending instructions.
Never send approval as chat text. Leave permission decisions to the human in the worker terminal.
Record a nonblank reason for each guide change before sending an update to its worker.
Use `when` only for agreed one-shot actions, such as starting a dependent guide after completion.
See `wavedev docs triggers` for conditions and the trust boundary around shell commands.
