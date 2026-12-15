# Triggers and event handlers

Schedule one wavedev action with when, or configure recurring outbound shell handlers for trusted events.

## One-shot commands

Use `wavedev when GUIDE ... EVENT -- COMMAND ...` before the expected event.
The arguments after `--` are a wavedev subcommand, not shell text. Omit the `wavedev` prefix.
For example, start guide 03 once guides 01 and 02 are both done:

```sh
wavedev when 01 02 done -- start 03
wavedev triggers
```

The planner or manager can register the same action with the `when` tool:

```json
{"guides": ["01", "02"], "event": "guide.done", "run": ["start", "03"]}
```

`run` is an argument list. A pipeline or shell redirection is not interpreted.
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

`trigger.fired` signals dispatch, not successful completion. Check `trigger.failed` and
`.wavedev/local/triggers.log` for errors. Handler output goes to `.wavedev/local/handlers.log`.
