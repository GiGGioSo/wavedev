# Command line reference

Use wavedev commands to launch chats, inspect waves, configure guides and manage completed work.

## Invocation

Prefix each command below with `wavedev`. Use `--wave PATH` to select a wave explicitly,
`--help` for command syntax and `-V` or `--version` for the installed version.
A target can be a chat ID such as `planner`, `01-a` or `R1`, or a guide ID for its worker.

## Start and return

- `plan DIR [--repo PATH] [--profile NAME] [--session NAME] [--no-manager]`: launch a planner.
- `up DIR [--repo PATH] [--profile NAME] [--harness NAME] [--session ID] [--no-manager] [--no-handoff]`:
  adopt the current chat, then exit it. Here `--session` identifies the harness conversation,
  not a frontend session. Supply the harness and ID when detection fails.
- `enter [--no-manager]`: return to the planner, including after a manual handoff.
- `manager`: bring up the manager. `open TARGET`: run a chat in this terminal.
- `use DIR`: set the repository's active wave. An existing local wave wins over `waves_dir`.

## Inspect and configure

- `status [--all]`: inspect guides, waiting chats, ongoing reviews and finished reviews with chats still open.
- `events [--since SEQ] [--limit N]`: recent events, or events after a sequence number.
- `config [GUIDE] [--json]`: inspect merged settings, role assignments, profiles and chats.
- `docs [PAGE | search WORD ...] [--limit N] [--json]`: list pages, read one or search sections.
  Search requires all words in a section, including its heading and page title.
- `set GUIDE KEY VALUE`: persist a guide override. See `wavedev docs profiles` for allowed keys.

## Start workers

`start GUIDE ...` accepts the following settings for the selected guides:

- `--profile NAME`, `--plan` or `--no-plan`, `--isolation none|wave|guide`.
- `--model MODEL`, `--plan-model MODEL`, `--impl-model MODEL`.
- `--harness NAME`, `--plan-harness NAME`, `--impl-harness NAME`.
- `--set KEY=VALUE` for individual guide settings, including role overrides.

```sh
# Start planning with a lower effort; choose a different implementation model.
wavedev start 01 --plan-model :medium --impl-model sol:high --impl-harness omp
wavedev config 01
```

`impl GUIDE` approves the plan and hands off to implementation, relaunching to leave the
harness's plan UI. Use it only after the user approves. Native approval with unchanged
launch settings and no new handoff includes keeps the current chat running.

## Communicate and arrange

- `peek TARGET [--lines N]`: inspect the screen (default 40 lines). Tern includes rendered
  surfaces; a blank capture is an error.
- `question TARGET`: read the pending question or screen.
- `ask TARGET QUESTION ...`: query a read-only fork, leaving the live chat alone.
- `send TARGET TEXT ...`: send a message; refuses pending plan and permission prompts.
- `send TARGET --findings R1`: relay review findings without additional text.
- `send TARGET [TEXT ...] --guide-update`: relay an amended guide and an optional note
  after the diff and reasons, as one message. If it lists changes with missing reasons,
  use `why` or `record_change` before retrying.
- `send TARGET --revise-plan "FEEDBACK"`: give a live omp worker feedback on its pending plan
  without approving it. Requires the updated wavedev extension; do not add positional text or
  combine it with other send modes.
- `layout tabs|side|stack|tiled [CHAT ...]`: arrange live chats.
- `prune [CHAT ...]`: close named chats. With no arguments, close only workers of done guides
  and finished reviewers. Idle workers of unfinished guides stay open.
  Prune also clears stale open status for selected panes that are already gone.
- `reopen TARGET`: resume a closed chat through the frontend.

Sends to one chat run in order, waiting up to 30 seconds for a relaunched chat to start
before typing. Ordinary `send` dismisses open question forms, not plan or permission prompts.
The `.sent` event's `confirmed` flag records whether the harness reported submission.
A busy Claude or Codex chat gets one unconfirmed attempt; a closed chat gets the message
as an unconfirmed launch prompt on resume.

Plan revision never types into or resumes the worker. On an unsupported harness, give feedback
in the worker's terminal. If delivery is uncertain, run `wavedev question TARGET` before retrying.
If the worker is running an old extension, exit it and use `wavedev reopen TARGET` to load the
updated one. The user answers permission prompts directly and approves plans separately.

## Changes and review

- `record_change KIND GUIDE ... --why TEXT [--question TARGET] [--split-from ID] [--merged-into ID]`:
  record an `amend`, `add`, `split`, `merge`, `drop` or `index` change. If it resolves multiple
  previously recorded changes, `resolved` lists each updated entry in the result.
- `changes [GUIDE]`: inspect history. `why CHANGE TEXT ...`: supply a change reason.
- `review GUIDE ... [--route none|each]`: review completed guides, optionally routing sections to workers.
- `findings`: submit the current review's final findings from standard input in a review chat.
- `commits GUIDE [--add REF ...] [--remove SHA ...]`: list or change commit claims.
- `worktree remove [ID] [--delete-branch]`: remove a guide or shared wave worktree.
  Branch deletion is forced when requested; integrate the work first.

## Schedule

- `when GUIDE ... EVENT -- COMMAND ...`: schedule one public wavedev subcommand, without the
  `wavedev` prefix. Pass separate argument tokens, e.g. `-- review 04 05`, not `-- "review 04 05"`.
- `when GUIDE ... EVENT --sh 'COMMAND'`: human terminal only, outside managed chats and sandbox.
- `triggers`: list pending actions. `cancel_trigger ID`: cancel one by number.

## Setup and maintenance

- `init`: refresh bundled skills, set up configured harnesses and run diagnostics.
- `doctor`: check prerequisites. `setup HARNESS`: run harness-specific setup.
- `prompts path`: locate templates. `prompts copy [NAME ...] [--dir PATH] [--force]`:
  copy selected templates or all; `--force` replaces existing copies.
- `skills path`: locate bundled skills. `skills install [--dir PATH]`: install or refresh them.
- `migrate`: upgrade this wave's state files to the current schema.

## Harness integration

Adapters use `hook HARNESS NATIVE` for native events and `mcp --chat ID` for stdio tools.
`tool --list` and `tool NAME --json` are adapter plumbing and require `WAVEDEV_WAVE` and
`WAVEDEV_CHAT`. The latter reads arguments from stdin and wraps successful output in an `ok`
envelope with a string `text` field, even when the output is JSON. In a shell, use
`wavedev question TARGET` for a JSON object or `wavedev events` for a JSON array, without the
adapter envelope. In a managed chat, prefer the attached tools.
