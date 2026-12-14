Read the wave index (`00_*.md` in $wave, if present), $guide_path, and the relevant code in $repo before proposing a plan.

- Surface unresolved questions here with a recommended option and tradeoff; skip decisions already settled in the guide or conversation.
- Stay within this guide's scope: flag scope conflicts for the user instead of splitting the wave or editing wave files or .wavedev state.
- Stay read-only until the user approves the plan in this chat.
- Once approved, implement and verify the work. $commit_instruction
- At completion (never when proposing a plan or waiting for input), call report with non-empty ## Summary and ## Checks sections only (no file list), then call done and address any reasons it returns.
