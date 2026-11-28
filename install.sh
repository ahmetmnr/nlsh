#!/usr/bin/env bash
# nlsh installer: installs for the current user (under ~/.local), no sudo needed.
set -euo pipefail

usage() {
    cat <<'EOF'
Usage: ./install.sh [--uninstall [--purge]] [--no-bashrc] [--no-systemd] [--no-desktop]

  (no options)   installs nlsh under ~/.local, adds the loading line to ~/.bashrc,
                 installs and enables the nlshd user service (systemd socket),
                 adds the desktop launcher and the short command `ai` (= nlsh; only
                 if no other program called `ai` is on PATH)
                 (safe to run again: updates the files, adds the line only once)
  --uninstall    removes the installed files, the service and the ~/.bashrc line
                 (the config file stays)
  --purge        with --uninstall: also deletes the config file and the cache
  --no-bashrc    leaves ~/.bashrc alone
  --no-systemd   does not install the nlshd user service (skipped anyway without a
                 systemd user session)
  --no-desktop   does not install the desktop launcher (.desktop)
EOF
}

SRC_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
DATA_HOME=${XDG_DATA_HOME:-$HOME/.local/share}
CONFIG_DIR=${XDG_CONFIG_HOME:-$HOME/.config}/nlsh
CACHE_DIR=${XDG_CACHE_HOME:-$HOME/.cache}/nlsh
DEST=$DATA_HOME/nlsh
BIN_DIR=$HOME/.local/bin
AI_LINK=$BIN_DIR/ai
BASHRC=$HOME/.bashrc
MARK_BEGIN='# >>> nlsh >>>'
MARK_END='# <<< nlsh <<<'
UNIT_DIR=$DATA_HOME/systemd/user
APP_DIR=$DATA_HOME/applications
DESKTOP_FILE=$APP_DIR/nlsh.Launcher.desktop
NLSH_BIN=$DEST/bin/nlsh
# The system package (.deb). When both are installed, this per-user copy wins for
# this user: ~/.local/bin comes first on PATH, and the unit and launcher here shadow
# the package's ones (same names); the package's ~/.bashrc block skips itself.
PKG_ROOT=${NLSH_PACKAGE_ROOT:-/usr/share/nlsh}
PKG_MARK='# >>> nlsh (paket) >>>'     # a marker written by `nlsh setup`: not translated

package_installed() {
    [[ -f $PKG_ROOT/nlsh/__init__.py ]]
}

mode=install
purge=0
touch_bashrc=1
use_systemd=1
use_desktop=1
for arg in "$@"; do
    case $arg in
        --uninstall|uninstall) mode=uninstall ;;
        --purge) purge=1 ;;
        --no-bashrc) touch_bashrc=0 ;;
        --no-systemd) use_systemd=0 ;;
        --no-desktop) use_desktop=0 ;;
        -h|--help) usage; exit 0 ;;
        *) printf 'install.sh: unknown option: %s\n\n' "$arg" >&2; usage >&2; exit 2 ;;
    esac
done

say() { printf 'nlsh: %s\n' "$*"; }

# A running systemd user manager we can talk to (not the case in containers, some
# WSL setups, or a plain `su` shell).
user_systemd() {
    command -v systemctl >/dev/null 2>&1 && systemctl --user show-environment >/dev/null 2>&1
}

# Copies a template, replacing @NLSH_BIN@ (no sed: the path may contain any character).
render() {
    local text
    text=$(<"$1")
    text=${text//@NLSH_BIN@/$NLSH_BIN}
    printf '%s\n' "$text" > "$2"
}

# systemd and desktop-entry quoting: refuse the few characters we would have to escape.
plain_path() {
    [[ $1 != *[\"\\\`\$%]* ]]
}

# --- the short command `ai` ----------------------------------------------------------
# An nlsh launcher is bin/nlsh: its second line starts with "# nlsh launcher". The
# package's /usr/bin/ai and our own ~/.local/bin/ai both resolve to one.
is_nlsh_launcher() {
    local second
    [[ -f $1 ]] || return 1
    second=$(sed -n '2{p;q}' -- "$1" 2>/dev/null) || return 1
    [[ $second == "# nlsh launcher"* ]]
}

# ~/.local/bin/ai is our symlink into $DEST (the only kind we create or remove).
own_ai_link() {
    [[ -L $AI_LINK && $(readlink -- "$AI_LINK") == "$DEST/"* ]]
}

# Prints the first executable `ai` on PATH that is not an nlsh launcher.
other_ai() {
    local dir
    local -a dirs
    IFS=: read -r -a dirs <<< "$PATH"
    for dir in "${dirs[@]}"; do
        [[ -n $dir && -f $dir/ai && -x $dir/ai ]] || continue
        is_nlsh_launcher "$dir/ai" && continue
        printf '%s\n' "$dir/ai"
        return 0
    done
    return 1
}

install_ai_link() {
    local other
    if other=$(other_ai); then
        # Never shadow another program; a link of ours from an earlier install goes.
        if own_ai_link; then
            rm -f -- "$AI_LINK"
        fi
        say "note: another program called 'ai' exists ($other), so the short command 'ai' was not added; use: nlsh"
        return 0
    fi
    if [[ -e $AI_LINK || -L $AI_LINK ]] && ! own_ai_link; then
        if ! is_nlsh_launcher "$AI_LINK"; then
            say "note: $AI_LINK already exists and is not nlsh's; left alone (the short command 'ai' was not added; use: nlsh)"
        fi
        return 0
    fi
    ln -sfn "$DEST/bin/nlsh" "$AI_LINK"
    say "Short command: $AI_LINK (same as nlsh)"
}

remove_units() {
    [[ -f $UNIT_DIR/nlshd.socket || -f $UNIT_DIR/nlshd.service ]] || return 0
    if user_systemd; then
        systemctl --user disable --now nlshd.socket nlshd.service >/dev/null 2>&1 || true
    fi
    rm -f "$UNIT_DIR/nlshd.socket" "$UNIT_DIR/nlshd.service"
    if user_systemd; then
        systemctl --user daemon-reload >/dev/null 2>&1 || true
        # The package's socket (enabled for every user) takes over in this session.
        if package_installed; then
            systemctl --user start nlshd.socket >/dev/null 2>&1 || true
        fi
    fi
    say "Removed the nlshd user service."
}

if [[ $EUID -eq 0 && -z ${NLSH_ALLOW_ROOT-} ]]; then
    say "warning: you are running as root; installing under $HOME. Run it without sudo, as your own user."
fi

remove_bashrc_block() {
    [[ -f $BASHRC ]] || return 0
    grep -qF "$MARK_BEGIN" "$BASHRC" || return 0
    local tmp
    tmp=$(mktemp "${TMPDIR:-/tmp}/nlsh-bashrc.XXXXXX")
    awk -v b="$MARK_BEGIN" -v e="$MARK_END" '
        $0 == b { skip = 1; next }
        skip && $0 == e { skip = 0; next }
        !skip { print }
    ' "$BASHRC" > "$tmp"
    # Write in place (keeps permissions, symlinks and the inode of ~/.bashrc).
    cat "$tmp" > "$BASHRC"
    rm -f "$tmp"
    say "Removed the nlsh line from ~/.bashrc."
}

if [[ $mode == uninstall ]]; then
    (( touch_bashrc )) && remove_bashrc_block
    remove_units
    # A GNOME shortcut would point at the launcher we are about to delete. Only with a
    # session bus: without one gsettings cannot reach the user's real settings anyway.
    if [[ -x $NLSH_BIN && -n ${DBUS_SESSION_BUS_ADDRESS-} ]] && command -v gsettings >/dev/null 2>&1; then
        "$NLSH_BIN" shortcut remove 2>&1 | sed 's/^nlsh: //' | while IFS= read -r line; do say "$line"; done || true
    fi
    if [[ -f $DESKTOP_FILE ]]; then
        rm -f "$DESKTOP_FILE"
        say "Removed the desktop launcher."
    fi
    if [[ -L $BIN_DIR/nlsh && $(readlink "$BIN_DIR/nlsh") == "$DEST/"* ]]; then
        rm -f "$BIN_DIR/nlsh"
    fi
    if own_ai_link; then
        rm -f -- "$AI_LINK"
    fi
    rm -rf "$DEST"
    if (( purge )); then
        rm -rf "$CONFIG_DIR" "$CACHE_DIR"
        say "Deleted the config file and the cache."
    else
        rm -rf "$CACHE_DIR"
        [[ -d $CONFIG_DIR ]] && say "Config file kept: $CONFIG_DIR/config.toml (to delete it too: --uninstall --purge)"
    fi
    say "nlsh removed. Terminals that are already open still have it loaded; open a new one."
    if package_installed; then
        if [[ -f $BASHRC ]] && grep -qF "$PKG_MARK" "$BASHRC"; then
            say "The system package is installed: this user uses it from now on (the package block in ~/.bashrc is now active)."
        else
            say "The system package is installed: for the shell integration and the shortcut, run as this user: nlsh setup"
        fi
    fi
    exit 0
fi

# --- install ---------------------------------------------------------------
if ! command -v python3 >/dev/null 2>&1; then
    say "error: python3 not found (sudo apt install python3)." >&2
    exit 1
fi
if ! python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)'; then
    say "error: Python 3.11 or newer is required (found: $(python3 -V 2>&1))." >&2
    exit 1
fi
bash_ok=$(bash -c 'echo $(( BASH_VERSINFO[0] > 4 || (BASH_VERSINFO[0] == 4 && BASH_VERSINFO[1] >= 4) ))')
if [[ $bash_ok != 1 ]]; then
    say "error: bash 4.4 or newer is required." >&2
    exit 1
fi

mkdir -p "$DATA_HOME"
staging=$(mktemp -d "$DATA_HOME/.nlsh-install.XXXXXX")
trap 'rm -rf "$staging"' EXIT
cp -R "$SRC_DIR/nlsh" "$SRC_DIR/bin" "$SRC_DIR/shell" "$SRC_DIR/systemd" "$SRC_DIR/desktop" "$staging/"
cp "$SRC_DIR/config.example.toml" "$SRC_DIR/README.md" "$staging/"
if [[ -f $SRC_DIR/README.tr.md ]]; then
    cp "$SRC_DIR/README.tr.md" "$staging/"
fi
find "$staging" -name '__pycache__' -type d -prune -exec rm -rf {} +
chmod 755 "$staging/bin/nlsh"
rm -rf "$DEST"
mv "$staging" "$DEST"
trap - EXIT
chmod 755 "$DEST"
say "Files installed: $DEST"

mkdir -p "$BIN_DIR"
ln -sfn "$DEST/bin/nlsh" "$BIN_DIR/nlsh"
say "Command: $BIN_DIR/nlsh"
install_ai_link

if [[ ! -f $CONFIG_DIR/config.toml ]]; then
    mkdir -p "$CONFIG_DIR"
    cp "$SRC_DIR/config.example.toml" "$CONFIG_DIR/config.toml"
    say "Config file created: $CONFIG_DIR/config.toml"
else
    say "Existing config file kept: $CONFIG_DIR/config.toml"
fi

if (( touch_bashrc )); then
    source_path=$DEST/shell/nlsh.bash
    [[ $source_path == "$HOME"/* ]] && source_path='$HOME'${source_path#"$HOME"}
    line="[ -f \"$source_path\" ] && . \"$source_path\""
    if [[ -f $BASHRC ]] && grep -qF "$MARK_BEGIN" "$BASHRC"; then
        say "~/.bashrc already loads nlsh (unchanged)."
    else
        if [[ -s $BASHRC && $(tail -c 1 "$BASHRC") != "" ]]; then
            printf '\n' >> "$BASHRC"
        fi
        printf '%s\n%s\n%s\n' "$MARK_BEGIN" "$line" "$MARK_END" >> "$BASHRC"
        say "Added the loading line to ~/.bashrc."
    fi
fi

# --- level 2: nlshd user service (socket-activated) and the desktop launcher -----
if (( use_systemd )); then
    if ! plain_path "$NLSH_BIN"; then
        say "warning: the install path has characters systemd cannot take ($NLSH_BIN); the nlshd service was not installed."
    elif user_systemd; then
        mkdir -p "$UNIT_DIR"
        cp "$DEST/systemd/nlshd.socket" "$UNIT_DIR/nlshd.socket"
        render "$DEST/systemd/nlshd.service.in" "$UNIT_DIR/nlshd.service"
        chmod 644 "$UNIT_DIR/nlshd.socket" "$UNIT_DIR/nlshd.service"
        systemctl --user daemon-reload || true
        if systemctl --user enable --now nlshd.socket >/dev/null 2>&1; then
            # A daemon from an earlier install keeps running old code until restarted.
            systemctl --user try-restart nlshd.service >/dev/null 2>&1 || true
            say "nlshd user service enabled (socket-activated: \$XDG_RUNTIME_DIR/nlsh/nlshd.sock)."
        else
            say "warning: could not enable nlshd.socket (systemctl --user status nlshd.socket). nlsh still works: it connects to the model server directly."
        fi
    else
        say "No systemd user session; the nlshd service was not installed. nlsh still works (it connects to the model server directly); to start the service by hand: nlsh daemon --foreground"
    fi
fi
if (( use_desktop )); then
    if plain_path "$NLSH_BIN"; then
        mkdir -p "$APP_DIR"
        render "$DEST/desktop/nlsh.Launcher.desktop.in" "$DESKTOP_FILE"
        chmod 644 "$DESKTOP_FILE"
        say "Desktop launcher: $DESKTOP_FILE (for a keyboard shortcut: nlsh shortcut install)"
    else
        say "warning: the install path has special characters; the desktop launcher was not installed."
    fi
fi

case ":$PATH:" in
    *":$BIN_DIR:"*) ;;
    *) say "note: $BIN_DIR is not on PATH; open a new session or add it to PATH." ;;
esac
if package_installed; then
    say "note: the system package (nlsh .deb) is installed too. For this user this installation takes precedence:" \
        "~/.local/bin/nlsh, the nlshd unit and the launcher here shadow the package's;" \
        "the package's ~/.bashrc block (if any) skips itself. To go back to the package: ./install.sh --uninstall"
fi
say "Installation complete. Open a new terminal (or: source ~/.bashrc), then: nlsh doctor"
