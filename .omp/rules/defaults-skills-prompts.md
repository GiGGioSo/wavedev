---
description: Stock defaults, bundled skills, and prompt template standards
globs:
  - src/wavedev/data/**
---

- Everything under `src/wavedev/data/` ships to every user: keep it 100% stock, neutral, and free of personal skills, rules, or local home paths.
- Role prompts (`prompts/*.md`) state the chat's role explicitly on line 1 and carry only non-obvious workflow invariants — never restate tool lists or arguments already defined in `core/tools.py`; verify `$variable` substitution leaves no stray `$`.
- Bundled skills (`skills/*/SKILL.md`) must have valid YAML front matter (`name` matching folder name, single-line `description`) and stay accurate against current CLI commands and flags.
- Any CLI flag, tool argument, or `defaults.toml` key change must also update `data/docs/*.md`, `skills/wavedev-onboarding/references/config.md`, and `docs/design.md` §5.
- After adding or moving files under `src/wavedev/data/`, verify `uv build --wheel` packages them.
