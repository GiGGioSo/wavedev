# Chat tools by role

Use the attached tools for your role to coordinate a wave, finish a guide or submit review findings.

## Planner and manager: inspect

Both coordination roles have the following tools. Use the attached tool schemas for argument names;
CLI flags are not tool arguments. In omp the read-only `ask` tool is called `wavedev_ask`.
If the attached tools disappear, ask the user to exit the affected chat and run `wavedev reopen <chat>`
(or `wavedev open <chat>` in a terminal). Do not reconstruct caller settings or substitute shell commands.

- `docs`: list bundled pages, read a page or search sections before guessing behavior.
- `config`: inspect merged wave settings, optionally for a guide. Check resolved role models before launch.
- `status`: show progress, waiting chats, ongoing reviews and finished reviews with chats still open;
  `all` includes additional state.
- `events`: read recent events, or page forward with `since` and `limit`.
- `peek`: inspect a target screen; a blank capture is an error.
  `question`: read its pending question or fall back to the screen.
- `ask`: pass a `target` and `question` to a read-only fork; the live chat is untouched.

From a shell, use `wavedev question TARGET` or `wavedev events` for direct JSON output.
`wavedev tool NAME --json` is adapter plumbing; it wraps output in a string `text` field.

## Planner and manager: launch and configure

`manager` brings up the manager chat. `start` takes a list of guide IDs in `guides`.
Optional `profile`, `plan` and `isolation` select a wave profile, planning mode and working tree.
When `plan` is true, `start` launches `roles.plan` first and switches to `roles.impl` on approval.
With isolation, the worker plans in the worktree from its first launch.
Pass `model` and/or `harness` to override both `plan` and `impl`, or `overrides` for role-specific keys. For example:

```json
{
  "guides": ["01", "02"],
  "model": "openai-codex/gpt-6.2-sol:medium",
  "harness": "omp",
  "overrides": {"roles.plan.model": "anthropic/claude-opus-5-5:high"}
}
```

`set` takes `guide`, `key` and a string `value`. Allowed keys are `plan`, `code_changes`,
`isolation`, `profile`, `commit.instruct`, `roles.<role>`, `roles.<role>.model` and
`roles.<role>.harness`. The role must be `plan`, `impl`, `review` or `ask`.
Use a named chat for `roles.<role>`, `:medium` to change only model effort,
or an empty string to clear a role override. Isolation is fixed at `start`; `set` refuses
wave profile changes while the guide's worktree exists. See `profiles` for examples.

## Planner and manager: send versus impl

`send` takes a target and one of four modes:

- `text` alone answers a normal question or sends a note.
- `findings` alone relays a review's saved section; pass the review ID.
- `guide_update: true` refreshes a behind worker. Optional `text` follows the guide diff
  and reasons in the same message. If any included change has no reason, nothing is sent.
  Supply a reason for each listed change with `why` or `record_change` before retrying.
- `revise_plan: true` with nonblank `text` sends feedback to a live worker waiting on a plan.
  Only omp with the updated wavedev extension supports this. It leaves the plan unapproved
  and does not type into the pane or resume the worker.

Ordinary `send` dismisses open question forms but refuses pending plans and permissions.
If plan feedback is uncertain, check `question` before retrying; use the worker's terminal
on unsupported harnesses. Use `impl` with the guide ID only after the user approves the plan.
It relaunches the worker to exit the plan UI. Have the user respond to permissions in the worker's terminal.

A `.sent` event with `confirmed: false` means wavedev attempted delivery without submit
evidence, as for a busy Claude or Codex chat or a closed chat resumed with a launch prompt.
Do not treat that as a confirmed submission. A guide update recorded as sent still advances
the guide's last-sent version.

## Planner and manager: coordinate

- `layout`: arrange live chats as `tabs`, `side`, `stack` or `tiled`.
- `prune`: close selected chats, or only workers of done guides and finished reviewers when omitted.
  `reopen`: resume a closed target.
- `record_change`: record a guide or index edit with `kind` (`amend`, `add`, `split`, `merge`,
  `drop`, or `index`), guides and reason (`why`). Use `changes` to inspect history and `why`
  to supply a missing reason. When a call resolves multiple previously recorded changes, the
  result keeps the last entry's fields and adds `resolved` with every updated entry in order.
- `commit_propose`, `commit`, `commits`: inspect paths, commit selected paths or adjust claims.
- `review`: start a review of done guides. `route: "each"` routes guide sections to workers;
  the default is `none`. Send a saved section later with `send` and `findings`.
- `when`: schedule one public wavedev subcommand via `run`, e.g. `["review", "04", "05"]`.
  The first token is validated at registration; omit `wavedev` and put each argument in its own
  element. Inspect `triggers` or use `cancel_trigger` by ID. Shell triggers are not chat tools.

## Workers: report and done

The `plan` and `impl` roles have only `report` and `done` as wavedev tools.
Implement the approved guide, run relevant checks and submit `report` with a `text` argument.
Use exactly these two headings, in order, with nonempty bodies and no preamble:

```markdown
## Summary
Added input validation and documented rejected values.

## Checks
Ran the validation tests; all passed.
```

Then call `done` without arguments. Only the current worker can complete an active guide in `impl`.
Address any missing report, dirty edits or missing work reported by the checks and call `done` again.
On success, the result includes the `report` path and `auto_claimed` SHAs (empty if no new commits were claimed).
Ending a turn does not mark a guide done.

## Reviewers: findings

The review role has only `findings`. Submit `text` with exactly one `## NN` section per reviewed
guide and a `## unrelated` section. Use a top-level bullet per finding and leave empty sections
when there are no issues. Only guide sections route to workers. Submit findings only once;
the result includes the `findings` path.
