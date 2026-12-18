# Git isolation and commit claims

Choose where workers edit, how completion records work and when to remove worktrees.

## Choose isolation before starting a guide

`isolation` controls the worker's directory from its first launch, including read-only planning.
Set the wave default in TOML, use `wavedev set 01 isolation guide` or pass
`wavedev start 01 --isolation guide`. Isolation is fixed at `start`, and `set` refuses wave
profile changes while the guide's worktree exists.

- `none` (default): edit directly in the project checkout. Other workers can touch the same files.
- `wave`: share one separate worktree and branch among workers using wave isolation.
- `guide`: give each guide a separate worktree and branch. Prefer this for overlapping edits.

## Worktrees and branches

The default `worktrees_dir` is `{repo}/.wavedev-worktrees/{wave}`.
A shared worktree uses the `wave` subdirectory and branch `wavedev/<wave>/wave`.
Guide 01 uses subdirectory `01` and branch `wavedev/<wave>/01`.
A worktree directory under the project is excluded locally through Git's `info/exclude`.

New branches are based on the refs at guide start. They normally start at project `HEAD`.
With guide isolation, the first `depends_on` entry supplies the starting branch if it has
a recorded branch that still exists. This does not merge all dependencies. A retained branch
is reused when recreating its worktree. An existing worktree must be on the expected branch.

## Base and head

At plan approval, wavedev can fast-forward the worktree to the current start ref only if
its `HEAD` is still the initial `HEAD`, the worktree is clean and the update is a fast-forward.
If the ref differs but the worktree cannot be refreshed, `plan.approved` includes a
`worktree_refresh` reason; the checkout stays as it is.

The guide's `base` records the resulting working tree commit at approval, or the commit at
start if planning is skipped. `head` records the commit at completion. In a shared checkout
the range `base..head` can include work by other guides; check claims.

An isolated guide already planning in the main checkout before this change gets a new
implementation chat in the worktree rather than resuming in the old directory. When wavedev
captured the plan, the new chat includes a link to it.

## Commit mode

With `commit.instruct = true` (default), commit the guide's work before calling `done`.
Use `commit.rules` for inline instructions or an `@path` to a rules file.
The worker must submit a report and leave its recorded edited paths clean.
For a code-changing guide, completion requires a claim or unclaimed commits since base.
`done` claims previously unclaimed commits in the range; it does not steal other guides' claims.
Guides running concurrently in the same checkout or shared worktree can claim each other's commits.
`done` returns the SHAs it auto-claimed, and the completion notice shows their short forms.
Use `isolation = "guide"` for concurrent guides, or correct attribution with `commits`.

Planner and manager tools can help resolve attribution:

- `commit_propose` takes a guide and lists dirty edited paths and candidates shared with other guides.
- `commit` takes a guide, selected paths and a message. It stages and commits those paths,
  then claims the commit. Inspect shared files first: path selection is not hunk selection.
- `commits` lists claims or adjusts them with `add` and `remove`. A claim can be shared.

```sh
wavedev commits 01
wavedev commits 01 --add HEAD
wavedev commits 01 --remove abc1234
```

Add a reference that resolves to a commit. Remove by a unique prefix of a claimed SHA.
Removing a claim changes attribution, not repository history.

## Patch mode and operational guides

With `commit.instruct = false`, completion saves a nonempty diff against base in
`.wavedev/patches/NN.patch`. This includes uncommitted changes and nonignored new files,
not just the worker's recorded paths. Keep unrelated work out of the same checkout.
The wave directory is excluded if inside the working tree.

`code_changes = false` allows an operational guide to finish without commits or a patch.
It does not waive the report, implementation phase or clean edited paths in commit mode.

## Remove a worktree

Integrate or preserve the work first. `done` is not a merge or a cleanup command.
Use `wavedev worktree remove 01` for guide 01 or `wavedev worktree remove` for the shared wave.
The branch is kept by default. `--delete-branch` force-deletes it after worktree removal,
even if unmerged. Do not use that flag if you still need the branch.
