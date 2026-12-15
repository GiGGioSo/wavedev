---
description: Prevent core modules from importing adapter modules
condition:
  - from\s+.*adapters\b|import\s+.*adapters\b
scope:
  - tool:edit(src/wavedev/core/**)
  - tool:write(src/wavedev/core/**)
---

`src/wavedev/core/` must never import `src/wavedev/adapters/` (hard boundary in `AGENTS.md`). Load adapters dynamically through the §8/§9 interface in `core/chats.py`.
