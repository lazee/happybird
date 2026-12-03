#!/bin/sh
set -eu

REPO="https://github.com/lazee/happybird"
UV_REPO="https://github.com/astral-sh/uv"
UV_INSTALLER="https://astral.sh/uv/install.sh"

# Print a message to stderr.
say() {
    printf '%s\n' "$*" >&2
}

# Print an error and stop the installer.
die() {
    printf 'error: %s\n' "$*" >&2
    exit 1
}

# Print the path of a usable uv binary, checking PATH and the places uv's installer puts it.
find_uv() {
    if command -v uv >/dev/null 2>&1; then
        command -v uv
        return 0
    fi
    for candidate in "${UV_INSTALL_DIR:-}/uv" "${XDG_BIN_HOME:-}/uv" "$HOME/.local/bin/uv" "$HOME/.cargo/bin/uv"; do
        if [ -x "$candidate" ]; then
            printf '%s\n' "$candidate"
            return 0
        fi
    done
    return 1
}

# Ask a yes/no question on the terminal (not stdin, which is this script under curl | sh); empty answer means yes.
confirm() {
    printf '%s [Y/n]? ' "$1" >&2
    if ! read -r answer 2>/dev/null </dev/tty; then
        printf '\n' >&2
        die "no terminal to ask on. Install uv yourself ($UV_REPO) and run this script again."
    fi
    case "$answer" in
        "" | y | Y | yes | Yes | YES) return 0 ;;
        *) return 1 ;;
    esac
}

# Download a URL to stdout with curl, or wget if curl is missing.
fetch() {
    if command -v curl >/dev/null 2>&1; then
        curl -LsSf "$1"
    elif command -v wget >/dev/null 2>&1; then
        wget -qO- "$1"
    else
        die "need curl or wget to download $1"
    fi
}

# Warn Linux users when PortAudio is missing, since the game is silent without it.
check_portaudio() {
    [ "$(uname -s)" = "Linux" ] || return 0
    if command -v ldconfig >/dev/null 2>&1 && ldconfig -p 2>/dev/null | grep -q libportaudio; then
        return 0
    fi
    say ""
    say "Note: PortAudio was not found, so the game will run without sound."
    say "  Debian/Ubuntu: sudo apt install libportaudio2"
    say "  Fedora:        sudo dnf install portaudio"
    say "  Arch:          sudo pacman -S portaudio"
}

# Install uv if needed (after asking), then install or upgrade Happy Bird as a uv tool.
main() {
    if ! uv_bin="$(find_uv)"; then
        say "Happy Bird needs uv, a Python package manager, and it is not installed."
        if ! confirm "This will install UV from $UV_REPO, Continue?"; then
            say "Aborted. Nothing was installed."
            exit 1
        fi
        fetch "$UV_INSTALLER" | sh
        uv_bin="$(find_uv)" || die "uv was installed but could not be found. Open a new terminal and run this script again."
    fi

    say "Installing Happy Bird..."
    "$uv_bin" tool install --upgrade "git+$REPO"

    check_portaudio

    bin_dir="$("$uv_bin" tool dir --bin)"
    say ""
    case ":$PATH:" in
        *":$bin_dir:"*)
            say "Done! Start the game with: happybird"
            ;;
        *)
            say "Done! Start the game with: $bin_dir/happybird"
            say "To use just 'happybird', run '$uv_bin tool update-shell' and open a new terminal."
            ;;
    esac
}

main "$@"
