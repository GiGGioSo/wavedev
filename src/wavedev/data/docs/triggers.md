# Triggers and event handlers

Schedule one wavedev action with when, or configure recurring outbound shell handlers for trusted events.

## One-shot commands

Use `wavedev when GUIDE ... EVENT -- COMMAND ...` before the expected event.
The first token after `--` is a public wavedev subcommand, followed by separate argument tokens.
Omit the `wavedev` prefix. Do not quote the entire command as one argument.
For example, start guide 03 once guides 01 and 02 are both done:

```sh
wavedev when 01 02 done -- start 03
wavedev triggers
```

The planner or manager can register the same action with the `when` tool:

```json
{"guides": ["01", "02"], "event": "guide.done", "run": ["start", "03"]}
```

For `run`, use `["review", "04", "05"]`, not `["review 04 05"]`. wavedev checks the first
token at registration; it does not validate the child command's arguments or interpret shell syntax.
Use `wavedev cancel_trigger ID` to remove a pending action by its numeric ID.
A match consumes the trigger before dispatch. Failure does not put it back on the list.

## Multi-guide conditions

`done` is shorthand for `guide.done`. Only three conditions support multiple guides:

- `guide.done`: every remaining guide is in the done phase.
- `plan.approved`: each has recorded approval. Skipping planning is not an approval event.
- `review.done`: completed reviews cover every remaining guide, not necessarily in a single review.

All guide IDs must exist. Dropped guides no longer count, and a trigger with no remaining
live guides is discarded. Other events are transient and require a single guide.
Registration does not replay past events. A matching event or a relevant recorded change
causes stateful conditions to be checked. Use `wavedev events` to inspect what happened.

## Human-only shell triggers

Only a human at the CLI outside a managed chat may register `--sh` instead of `-- COMMAND`.
The shell command runs unattended in the project repository, outside the harness sandbox.
Never paste untrusted commands or interpolate untrusted text into them.

```sh
wavedev when 01 done --sh 'printf "completed %s\n" "$WAVEDEV_GUIDE"'
```

## Recurring handlers

A trusted TOML `[[on]]` entry runs for each matching event, unlike a one-shot trigger.
Handlers append across config layers. `event` accepts case-sensitive glob patterns such as `guide.*`.
`run` here is a shell string, not the argument list used by the `when` tool.

```toml
[[on]]
event = "guide.done"
run = "echo 'Guide {guide} finished'"
```

`{guide}` becomes the two-digit guide ID or an empty string. Handlers run via `sh -c`
outside the harness sandbox. Audit handler configuration before using a wave.

## Event context and logs

Commands receive the event as JSON on standard input. `WAVEDEV_WAVE` and `WAVEDEV_REPO`
identify the wave and repository. `WAVEDEV_EVENT` names the event and `WAVEDEV_GUIDE` is
its guide ID, empty if absent. `WAVEDEV_EVENT_CHAT` identifies the event's chat when present.

`WAVEDEV_CHAT` identifies the caller, not the source of the event. An agent's `run` trigger
retains that agent's identity and role restrictions. Shell actions do not inherit chat identity.

`trigger.fired` signals dispatch, not successful completion. Check `wavedev status` or
`wavedev events` for the expected outcome, and `trigger.failed` and `.wavedev/local/triggers.log`
for errors. Handler output goes to `.wavedev/local/handlers.log`.

## Manager notices

By default, guide and review completion and trigger dispatch or failure produce `[wavedev]`
notices. wavedev uses a local cursor to deliver matching events from the wave's event log in order.
Events already pending when delivery scans can share one message; there is no fixed batching window.
Frontend status and outbound handlers work independently of manager delivery.

Notices wait for the manager to be live, ready and idle. If blocked before paste, they stay pending
until a later matching event or the manager's next start or idle event wakes delivery.
wavedev does not dismiss a prompt. If paste may have begun but submission cannot
be confirmed, wavedev logs the attempted sequence numbers in `.wavedev/local/handlers.log` and
advances the cursor without re-pasting. Inspect `wavedev peek manager` before intervening.
