---
name: wavedev-adapter
description: Write, customize, or debug a wavedev frontend or harness adapter. Use when integrating a terminal multiplexer, editor/GUI frontend, or agent CLI not built into wavedev, or when overriding a built-in adapter in ~/.config/wavedev/adapters/.
---

# wavedev Custom Adapter Authoring

`wavedev` is a small Python package with one runtime dependency (`PyYAML`). Built-in adapters are single self-contained modules, and user adapters drop into place with no registration boilerplate.

## 1. Where User Adapters Live

- **Global:** `~/.config/wavedev/adapters/{frontend,harness}/<name>.py`
- **Project / wave:** any directory listed in `adapters_path` in config, under `{frontend,harness}/<name>.py`
- **Override rule:** A user adapter with the same `<name>` as a built-in (`tmux`, `tern`, `none`, `claude`, `codex`, `omp`) replaces the built-in cleanly.

## 2. Gather Requirements

Prefer the harness's interactive question/form tool (`ask`, `AskUserQuestion`, `request_user_input`) when available:
1. **Kind & target:** Frontend (e.g. Zellij, WezTerm, Kitty, Ghostty, custom) or Harness (e.g. Cursor Agent, OpenCode, Aider, custom CLI)?
2. **Scope:** User-wide (`~/.config/wavedev/adapters/`) or repo-local (`adapters_path`)?
3. **Desired capabilities:** Which optional `CAPS` matter (frontend: `type`, `respawn`, `status`, `layout`, `focus`; harness: `preset_session`, `ask`, `plan_mode`, `question_forms`, `plan_capture`, `mcp`, `busy_prompt`)?

## 3. Inspect Built-Ins & Probe Target Live

Before writing code:
1. Read `references/contracts.md` for the current interfaces and invariants.
2. Locate and read the closest built-in adapter from the installed `wavedev` package:
   ```sh
   python3 -c 'import wavedev, pathlib; print(pathlib.Path(wavedev.__file__).parent / "adapters")'
   ```
   - Frontends: `tmux.py`, `tern.py`, `none.py`
   - Harnesses: `claude.py`, `codex.py`, `omp.py`
3. **Probe the target CLI live** (`--help`, subcommands, JSON output, hook/IPC/resume/fork flags). Never guess CLI flags or hook payload shapes.

## 4. Implement Minimally

- Keep it a single Python module using stdlib only (plus `wavedev.core` helpers like `WavedevError`, `Chat`, `Launch`, `deep_merge`).
- **Frontends:** Guard against stale pane/window ID reuse by stamping a per-launch ownership token (see `tmux.py` `@wavedev` or `tern.py` `WAVEDEV_TERN_BLOCK`).
  - Declare `"focus"` in `CAPS` if `focus(handle: str) -> None` can bring a pane to the foreground.
  - Optionally identify the caller's session with `current_session(env: Mapping) -> str | None` and check its pane with `same_pane(handle: str, env: Mapping) -> bool`.
  - Separate pasting from submitting. Delivery calls `type_text(..., submit=False)` once and can retry `keys(..., "Enter")`. Capture rendered surfaces as well as terminal text when the frontend has both.
- **Harnesses:**
  - Deep-merge `chat.settings.get("config", {})` without clobbering wavedev's own hooks/tools.
  - Wire hooks to `[*chat.hook_argv, native]` and tools to `chat.mcp_argv` (or `wavedev tool --list` / `wavedev tool <name> --json`).
  - Raise `ValueError` on unsupported `launch()` modes or `mode="resume"` without `chat.session`.
  - Keep `translate()` side-effect free and return `[]` for unknown native events.
  - Report the actual session in `chat.started` and emit `chat.prompt` with submitted text only on submission. Declare `busy_prompt` only if a busy chat can submit immediately and emit that hook with the text.

## 5. Wire & Verify

1. Reference the new adapter in `~/.config/wavedev/config.toml` or project `wavedev.toml` (`frontend = "<name>"` or `[chats.<profile>] harness = "<name>"`).
2. Run the contract checks from `references/contracts.md` against the new module.
3. Run `wavedev doctor` to verify binary detection and optional `doctor()` checks for user adapters and built-ins. It never imports project adapters; a project-only adapter reports `SKIP`.
4. Smoke-test in a throwaway wave dir (`wavedev plan /tmp/wavedev-smoke --repo <repo>`), then clean up `/tmp/wavedev-smoke`.
