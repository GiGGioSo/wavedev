#!/bin/sh
# Install wavedev for this user and run init. Use --dry-run to preview.
# WAVEDEV_SRC selects a local checkout instead of WAVEDEV_REPO at WAVEDEV_REF.
# Never uses sudo or edits shell profiles. Everything runs from main, so a truncated download runs nothing.
set -eu

run() {
    if "$dry_run"; then
        printf '+ %s\n' "$*"
    else
        "$@"
    fi
}

main() {
    dry_run=false
    if [ "$#" -eq 1 ] && [ "$1" = --dry-run ]; then
        dry_run=true
    elif [ "$#" -ne 0 ]; then
        printf '%s\n' 'usage: install.sh [--dry-run]' >&2
        exit 2
    fi

    repo="${WAVEDEV_REPO:-https://github.com/GiGGioSo/wavedev.git}"
    ref="${WAVEDEV_REF:-v1.1.0}"
    spec="${WAVEDEV_SRC:-git+$repo@$ref}"
    local_bin="$HOME/.local/bin"

    if command -v uv >/dev/null 2>&1; then
        run uv tool install --force "$spec"
        if "$dry_run"; then bin='$(uv tool dir --bin)'; else bin="$(uv tool dir --bin)"; fi
    elif command -v pipx >/dev/null 2>&1; then
        run pipx install --force "$spec"
        if "$dry_run"; then bin='$(pipx environment --value PIPX_BIN_DIR)'; else bin="$(pipx environment --value PIPX_BIN_DIR)"; fi
    elif command -v python3 >/dev/null 2>&1 &&
        python3 -I -c 'import sys; sys.exit(sys.version_info < (3, 11))'; then
        # -I: never import venv/pip shadows from the current directory.
        bin="$local_bin"
        venv="$HOME/.local/share/wavedev/venv"
        if [ -e "$bin/wavedev" ] && [ ! -L "$bin/wavedev" ]; then
            printf '%s\n' "$bin/wavedev exists and is not a symlink; remove it and re-run." >&2
            exit 1
        fi
        run python3 -I -m venv "$venv"
        run "$venv/bin/python" -I -m pip install --upgrade "$spec"
        run mkdir -p "$bin"
        run ln -sfn "$venv/bin/wavedev" "$bin/wavedev"
    else
        printf '%s\n' 'Install uv (https://docs.astral.sh/uv/) or Python 3.11 or newer.' >&2
        exit 1
    fi

    case ":$PATH:" in
        *":$local_bin:"*) ;;
        *) printf '%s\n' 'To put ~/.local/bin on PATH, run: export PATH="$HOME/.local/bin:$PATH"' ;;
    esac
    run "$bin/wavedev" init
}

main "$@"
