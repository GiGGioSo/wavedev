# Contributing

## Setup

Requires [uv](https://docs.astral.sh/uv/) and `git`.

```sh
git clone https://github.com/GiGGioSo/wavedev.git && cd wavedev
uv run ruff check .
uv run pytest
uv run wavedev --help
```

CI runs `ruff` and `pytest` on every push and pull request.

## Ground rules

- **Read first:** [docs/decisions.md](docs/decisions.md) (why) and [docs/design.md](docs/design.md) (how). If they disagree, decisions win.
- **One runtime dependency:** `PyYAML`. Dev tools go in `[dependency-groups]`.
- **Layering:** `src/wavedev/core/` never imports `src/wavedev/adapters/`. Adapters plug in through the interfaces in [design §8](docs/design.md#8-harness-adapter-interface) and [§9](docs/design.md#9-frontend-adapter-interface).
- **Small diffs:** no speculative options or "for later" hooks.

## Tests

Tests prove real behavior with minimal machinery:

- Use real files (`tmp_path`), real `git` repos, real file locks, and real `core/` modules.
- Fake only external boundaries: the harness and frontend fakes in `tests/fakes/`, plus fixed clocks or env where needed.
- Assert observable outcomes (persisted files, commits, exit codes, events), not internal call order or exact wording.
- No `skip`, `xfail`, or `sleep` to hide failures.

The full rules live in [AGENTS.md](AGENTS.md), which coding agents read too.

## Custom adapters

New frontends and harnesses don't need to live in this repo: drop a single file in `~/.config/wavedev/adapters/{frontend,harness}/<name>.py`. The `wavedev-adapter` skill (installed by `wavedev init`) walks an agent through it.

## License

Unless you state otherwise, contributions you submit are licensed under the [Apache License 2.0](LICENSE) (section 5). Only submit material you have the right to license.

## Releasing

1. Bump `version` in `pyproject.toml` and the `WAVEDEV_VERSION` default in `install.sh`. Add a `## [X.Y.Z] - YYYY-MM-DD` entry to `CHANGELOG.md`.
2. Run `uv lock`, `uv run ruff check .`, and `uv run pytest`. The installer tests check that `install.sh` matches `pyproject.toml`.
3. Commit and push `main`, then push an annotated tag: `git tag -a vX.Y.Z -m "wavedev vX.Y.Z" && git push origin vX.Y.Z`.
4. Monitor `.github/workflows/release.yml`. It verifies the release, publishes to PyPI via OIDC Trusted Publishing, attaches the wheel, source distribution, `install.sh`, and `SHA256SUMS` to the GitHub Release, updates `GiGGioSo/homebrew-tap` when `HOMEBREW_TAP_TOKEN` is set, and refreshes the `data-fact` elements on wavedev.art (`GiGGioSo/wavedev-art`: version, core + CLI line count, prompt template count, built-in adapters) when `SITE_DEPLOY_KEY` is set.
