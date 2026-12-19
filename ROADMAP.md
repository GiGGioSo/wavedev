# Roadmap

wavedev is in beta (`0.x`). These are the next planned milestones. Milestone IDs continue from earlier milestones and are never reused.

**Direction:** Keep `core/` tiny, daemonless, file-based, and workflow-agnostic. Expand wavedev outward through opt-in primitives and the three adapter contracts — harnesses, frontends (including a standalone GUI), and daemonless `events.jsonl`-cursor extensions — so users start with direct parallel chats and progressively adapt or automate as far as they choose without turning the core into a monolithic platform.

## Next

### M11 — Merger helper

Help users resolve conflicts when merging a wave or guide branch back into the project. A helper or dedicated chat can guide the merge, but must never merge automatically or remove worktrees or branches without an explicit request.

### M12 — Opt-in `consult_planner` worker tool

- Add a `consult_planner` setting, `false` by default. Allow overrides by wave, profile, guide front matter or `wavedev set`. Workers cannot enable it themselves.
- Build on `ask` so `consult_planner(question)` queries a read-only fork of the planner session. Keep implementation details out of the live planner's context and record a `planner.consulted` event.

### M13 — Standalone GUI frontend

Build a desktop frontend that implements the [frontend adapter interface (§9)](docs/design.md#9-frontend-adapter-interface), including chat control, screen capture, status and layout. It must pass the shared frontend contract tests.

### M14 — Extension and integration adapters

- Add a third adapter type without tying the core to a tracker or forge. Agree on the first integration and its mix of event sync, role-specific tools and CLI commands with the user before building. Ship at least one verified integration without new runtime dependencies.
- Let adapters catch up and retry in order without a daemon. Each adapter tracks the last `seq` it processed in `events.jsonl` and keeps its state in `.wavedev/ext/<name>.json`.
- Support optional role-specific tools through MCP and the omp extension, plus `setup()` and `doctor()` hooks.

## Out of scope

- A `cursor-agent` harness adapter.
- A dedicated GitHub forge adapter.
- Built-in automatic linting and similar checks on `file.edited`. Users can add their own with `[[on]]` handlers.
