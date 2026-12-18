# Profiles and role overrides

Choose wave settings and chat defaults, or change one guide's model, effort or harness without editing global config.

## Wave profiles versus chat profiles

A wave profile groups settings such as `plan` and `isolation` with a role-to-chat mapping.
A chat profile describes a launch: its harness, model, prompt options and native configuration.
For example, `profile = "fast"` selects `[profiles.fast]`, not `[chats.fast]`.
Under `[profiles.fast.roles]`, `impl = "builder"` selects `[chats.builder]` for implementation.

```toml
[profiles.fast]
plan = false
isolation = "guide"

[profiles.fast.roles]
impl = "builder"

[chats.builder]
harness = "omp"
model = "sol:high"
```

Place this example in `<wave>/.wavedev/config.toml` to make the names available in one wave.
Use `wavedev set 01 profile fast` to select the profile for a single guide.

## Inheritance and fallback

The shipped `default` wave profile supplies the base mapping. Its manager uses `cheap`;
planner, plan, impl, review and ask use `default`. The bundled chats use `claude`,
with `haiku` for `cheap` and `opus:high` for `default`.

Named definitions merge across files before selection. Selecting another wave profile overlays
its settings on the accumulated configuration; omitted roles keep their earlier assignments.
For example, `fast` above changes only `impl` among roles. It does not reset the manager.
Explicit keys in the selecting layer win over that profile. An unknown name is an error.
Provide the harness and model when defining a new chat instead of assuming it copies another chat.

## Inspect the effective model

Compare `wavedev config` and `wavedev config 01` before starting work.
Check the selected profile, resolved chat, harness, model and prompt options for each role.
Use `wavedev config 01 --json` for structured output. If a change seems ineffective,
check guide front matter, runtime overrides and higher-priority environment settings.
For a multi-guide `review`, all guides must resolve to the same review chat, harness, model and prompt options.

## Override one guide with set

`wavedev set GUIDE KEY VALUE` records a wave-local change for that guide.
No edits to `~/.config/wavedev/config.toml` are needed. Supported general keys are
`profile`, `plan`, `code_changes`, `isolation` and `commit.instruct`.
Choose isolation before starting the guide; a wave profile change is refused while the guide's
worktree exists.

For `<role>` equal to `plan`, `impl`, `review` or `ask`, use these keys:

- `roles.<role>` selects a named chat, not a model.
- `roles.<role>.model` sets a model, optionally with `:effort`. A value like `:medium`
  keeps the selected chat's base model and replaces only the effort suffix.
- `roles.<role>.harness` selects the harness. Choose a compatible model.
  It keeps the base chat's `include`, `args`, `env` and `config`. If the new harness needs
  different native `config` or `args`, switch chats with `roles.<role>` instead.

```sh
wavedev set 01 roles.impl builder
wavedev set 01 roles.impl.model :medium
wavedev set 01 roles.plan.harness omp
wavedev set 01 roles.plan.model sol:medium
```

The builder example resolves to `sol:medium` for implementation. Field overrides apply on top
of the selected chat. Pass `""` to clear an individual role override and restore fallback:

```sh
wavedev set 01 roles.impl.model ""
wavedev set 01 roles.impl ""
```

## Override at start

```sh
wavedev start 02 --profile fast --plan --plan-model :medium
wavedev start 03 --impl-harness omp --impl-model sol:medium --set roles.ask.model=:medium
```

Use `--model` and `--harness` for worker settings or the `--plan-` and `--impl-` variants
for a particular phase. `--set KEY=VALUE` accepts guide settings, not arbitrary TOML.
Overrides affect role resolution at launch, not an already running process.

## Role prompts

Put shared implementation instructions under `[role_overrides.impl]`, or use
`[profiles.fast.role_overrides.impl]` to apply them only when `fast` is selected:

```toml
[role_overrides.impl]
include = ["@/absolute/path/to/impl-rules.md"]
```

`include` is a list of inline text or `@path` entries, relative to the wave unless absolute.
A higher config layer replaces a lower list for the same key; it does not extend it.
The prompt starts with the template, then role includes, then chat includes, then commit rules
if enabled for plan or impl. A non-empty chat `prompt` beats a role `prompt`, which beats
the template. `ask` accepts includes but keeps its question template.
For one guide, use a `role_overrides` mapping in its front matter, not `set` or `start --set`.

Native approval keeps the worker running if the chat profile, model, harness and handoff
includes do not require a relaunch. Explicit `impl` relaunches to leave the harness's plan UI.
When the same chat resumes, the approval message adds impl role and chat includes that were
not in the plan prompt, without duplicates. New includes can trigger a resume even when the
launch settings match. Neither `role_overrides.impl.prompt` nor the impl chat's `prompt`
is sent in that handoff: the plan prompt already covers implementation. Those replacements
apply only to a new impl chat: when planning is skipped, approval switches harness, or a
legacy plan chat must move from the main checkout into its worktree.

## Chat options

See **Role prompts** for `include` and `prompt` precedence. `question_forms` controls forms.
`args` and `env` pass launch arguments and variables. `files` supplies per-chat files referenced
as `{files}/name` in arguments or environment. `config` provides native harness settings.
