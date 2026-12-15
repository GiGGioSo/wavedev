---
description: Core, CLI, and adapter invariants for wavedev Python modules
globs:
  - src/wavedev/core/**
  - src/wavedev/adapters/**
  - src/wavedev/cli.py
---

- `src/wavedev/core/` must never import `src/wavedev/adapters/` or hardcode harness/frontend specifics; plug in through `docs/design.md` §8/§9 contracts.
- Keep `WAVEDEV_CHAT` (caller identity) separate from `WAVEDEV_EVENT_CHAT` (event subject in handlers/`sh` triggers); enforce caller-role checks on every mutating CLI entrypoint (`plan`, `up`, `enter`, `manager`, `_handoff`, `worktree`, `migrate`), bind `mcp --chat`/`--wave` to `WAVEDEV_CHAT`/`WAVEDEV_WAVE` when set, and keep internal `_*` commands hidden from `--help` and blocked in `when` triggers.
- `setup`, `init`, and `doctor` load only built-ins and `~/.config/wavedev/adapters/`, never project `adapters_path` plugins.
- Write persisted files atomically via `store.replace_file`, preflight/refuse symlinks on untrusted writes and wave reads (`O_NOFOLLOW` + `S_ISREG` on index/transcripts), and regenerate launch scripts via `_script` rather than executing cached `local/run/*.sh`.
- Keep read-only probes side-effect-free (`same_pane` before `own_handle`; validate phase and overrides before mutating `guides/NN.json`) and wire every new config/override key through every affected role (`plan`, `impl`, `review`, `ask`, `events`).
- Format agent-facing outputs with explicit labeled tokens (`harness=… model=…`, never joining with `/`) and echo launched state; detached PID watchers must validate `pid > 1`, pair PIDs with `lstart` stamps, enforce finite timeouts, and stay opt-out (`--no-handoff`) in tests.
- Keep machine-local state (handles, run scripts, locks, logs, `transcript_path`) strictly inside `.wavedev/local/`.
- Evolve persisted JSON/JSONL/config formats only via explicit `schema_version` migrations in `src/wavedev/core/migrate.py`.
- Keep runtime dependencies strictly limited to `PyYAML` (stdlib everywhere else).
