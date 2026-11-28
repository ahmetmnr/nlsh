#!/usr/bin/env bash
# Builds the nlsh .deb with plain dpkg-deb (no debhelper needed).
#
#   packaging/build-deb.sh [OUTPUT_DIR]      (default: dist/)
#
# The tree is assembled in a temporary directory on the Linux side with explicit
# modes (install -m), so the result is right even when the sources live on a
# filesystem without Unix permissions (e.g. /mnt/c in WSL). Owner root:root comes
# from dpkg-deb --root-owner-group (no fakeroot). Timestamps are clamped to the
# changelog date, so two builds of the same sources give the same file.
set -euo pipefail

SRC=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
PKG=$SRC/packaging
OUT=${1:-$SRC/dist}

say() { printf 'build-deb: %s\n' "$*"; }
die() { printf 'build-deb: error: %s\n' "$*" >&2; exit 1; }

command -v dpkg-deb >/dev/null 2>&1 || die "dpkg-deb not found (run this on Debian/Ubuntu)"
command -v python3 >/dev/null 2>&1 || die "python3 not found"

VERSION=$(sed -n 's/^__version__ = "\(.*\)"$/\1/p' "$SRC/nlsh/__init__.py")
[[ -n $VERSION ]] || die "could not read __version__ from nlsh/__init__.py"
CHANGELOG_VERSION=$(sed -n '1s/^nlsh (\([^)]*\)).*/\1/p' "$PKG/debian/changelog")
[[ $CHANGELOG_VERSION == "$VERSION" ]] || die "version mismatch: __version__=$VERSION, changelog=$CHANGELOG_VERSION"
CHANGELOG_DATE=$(sed -n 's/^ -- .*>  //p' "$PKG/debian/changelog" | head -n 1)
[[ -n $CHANGELOG_DATE ]] || die "could not read the date of the first changelog entry (' -- Name <e-mail>  date')"
export SOURCE_DATE_EPOCH=${SOURCE_DATE_EPOCH:-$(date -d "$CHANGELOG_DATE" +%s)}

umask 022
WORK=$(mktemp -d "${TMPDIR:-/tmp}/nlsh-deb.XXXXXX")
trap 'rm -rf "$WORK"' EXIT
ROOT=$WORK/root

# --- checks on what goes in ----------------------------------------------------------
for doc in README.md README.tr.md docs/ACTIONS.md docs/VOICE.md; do
    [[ -f $SRC/$doc ]] || die "$doc is missing (the READMEs, docs/ACTIONS.md and docs/VOICE.md go into /usr/share/doc/nlsh)"
done
[[ -f $SRC/LICENSE ]] || die "LICENSE is missing"
# /usr/share/doc/nlsh/copyright (DEP-5) must carry LICENSE's holder and its MIT text
# (License: Expat), word for word apart from the DEP-5 indentation.
python3 - "$SRC/LICENSE" "$PKG/debian/copyright" <<'EOF' || die "debian/copyright does not match LICENSE (holder or License: Expat text)"
import re, sys
with open(sys.argv[1], encoding="utf-8") as fh:
    lic = fh.read()
with open(sys.argv[2], encoding="utf-8") as fh:
    cop = fh.read()
body = None
for para in cop.split("\n\n"):
    lines = para.strip("\n").split("\n")
    if lines[0] == "License: Expat" and len(lines) > 1:
        body = "\n".join("" if line == " ." else line[1:] for line in lines[1:])
words = lambda s: s.split()
holder = re.search(r"^Copyright \(c\) (.+)$", lic, re.M)
start = lic.find("Permission is hereby granted")
ok = (body is not None and start >= 0 and words(body) == words(lic[start:]) and holder is not None
      and re.search(r"^Copyright: " + re.escape(holder.group(1)) + "$", cop, re.M) is not None)
sys.exit(0 if ok else 1)
EOF
shipped=("$SRC"/nlsh/*.py "$SRC/bin/nlsh" "$SRC/shell/nlsh.bash" "$SRC/systemd/nlshd.socket"
         "$SRC/systemd/nlshd.service.in" "$SRC/desktop/nlsh.Launcher.desktop.in" "$SRC/config.example.toml"
         "$SRC/README.md" "$SRC/README.tr.md" "$SRC/docs/ACTIONS.md" "$SRC/docs/VOICE.md"
         "$SRC"/examples/actions.d/*.toml
         "$PKG/nlsh-first-login.desktop" "$PKG"/debian/*)
for f in "${shipped[@]}"; do
    if LC_ALL=C grep -q $'\r' "$f"; then
        die "CRLF line endings: $f (must be LF only)"
    fi
done
python3 - "$SRC"/nlsh/*.py "$SRC/bin/nlsh" <<'EOF' || die "Python syntax error"
import sys
for path in sys.argv[1:]:
    with open(path, encoding="utf-8") as fh:
        compile(fh.read(), path, "exec")      # nothing is written
EOF
bash -n "$SRC/shell/nlsh.bash" || die "shell/nlsh.bash: syntax error"
for s in postinst prerm postrm; do
    sh -n "$PKG/debian/$s" || die "debian/$s: syntax error"
done

# --- the tree --------------------------------------------------------------------------
install -d -m 755 "$ROOT/DEBIAN" "$ROOT/usr/bin" "$ROOT/usr/share/nlsh/nlsh" "$ROOT/usr/share/nlsh/bin" \
    "$ROOT/usr/share/nlsh/shell" "$ROOT/usr/lib/systemd/user" "$ROOT/usr/share/applications" \
    "$ROOT/usr/share/doc/nlsh/examples/actions.d" "$ROOT/etc/nlsh" "$ROOT/etc/xdg/autostart"

# Private modules of an application: /usr/share/<package> (Debian Python Policy),
# laid out like the source tree so bin/nlsh and shell/nlsh.bash find each other.
install -m 644 "$SRC"/nlsh/*.py "$ROOT/usr/share/nlsh/nlsh/"
install -m 755 "$SRC/bin/nlsh" "$ROOT/usr/share/nlsh/bin/nlsh"
install -m 644 "$SRC/shell/nlsh.bash" "$ROOT/usr/share/nlsh/shell/nlsh.bash"
ln -s ../share/nlsh/bin/nlsh "$ROOT/usr/bin/nlsh"
ln -s ../share/nlsh/bin/nlsh "$ROOT/usr/bin/ai"          # the short command (same program)

render() {   # template -> file, @NLSH_BIN@ = /usr/bin/nlsh
    sed 's|@NLSH_BIN@|/usr/bin/nlsh|g' "$1" > "$2"
    chmod 644 "$2"
}
install -m 644 "$SRC/systemd/nlshd.socket" "$ROOT/usr/lib/systemd/user/nlshd.socket"
render "$SRC/systemd/nlshd.service.in" "$ROOT/usr/lib/systemd/user/nlshd.service"
render "$SRC/desktop/nlsh.Launcher.desktop.in" "$ROOT/usr/share/applications/nlsh.Launcher.desktop"
install -m 644 "$SRC/config.example.toml" "$ROOT/etc/nlsh/config.toml"
install -m 644 "$PKG/nlsh-first-login.desktop" "$ROOT/etc/xdg/autostart/nlsh-first-login.desktop"

install -m 644 "$PKG/debian/copyright" "$ROOT/usr/share/doc/nlsh/copyright"
gzip -9n -c "$PKG/debian/changelog" > "$ROOT/usr/share/doc/nlsh/changelog.gz"
gzip -9n -c "$SRC/README.md" > "$ROOT/usr/share/doc/nlsh/README.md.gz"
gzip -9n -c "$SRC/README.tr.md" > "$ROOT/usr/share/doc/nlsh/README.tr.md.gz"
gzip -9n -c "$SRC/docs/ACTIONS.md" > "$ROOT/usr/share/doc/nlsh/ACTIONS.md.gz"
gzip -9n -c "$SRC/docs/VOICE.md" > "$ROOT/usr/share/doc/nlsh/VOICE.md.gz"
chmod 644 "$ROOT"/usr/share/doc/nlsh/*.gz
# Example user-defined actions (uncompressed: they are meant to be copied as they are).
install -m 644 "$SRC"/examples/actions.d/*.toml "$ROOT/usr/share/doc/nlsh/examples/actions.d/"

# --- control files -------------------------------------------------------------------------
installed_size=$(du -s -k --apparent-size --exclude=DEBIAN "$ROOT" | cut -f1)
sed -e "s/@VERSION@/$VERSION/" -e "s/@INSTALLED_SIZE@/$installed_size/" "$PKG/debian/control.in" \
    > "$ROOT/DEBIAN/control"
printf '%s\n' /etc/nlsh/config.toml /etc/xdg/autostart/nlsh-first-login.desktop > "$ROOT/DEBIAN/conffiles"
for s in postinst prerm postrm; do
    install -m 755 "$PKG/debian/$s" "$ROOT/DEBIAN/$s"
done
(cd "$ROOT" && find . -type f ! -path './DEBIAN/*' -printf '%P\0' | LC_ALL=C sort -z | xargs -0 md5sum) \
    > "$ROOT/DEBIAN/md5sums"
chmod 644 "$ROOT/DEBIAN/control" "$ROOT/DEBIAN/conffiles" "$ROOT/DEBIAN/md5sums"

find "$ROOT" -exec touch -h -d "@$SOURCE_DATE_EPOCH" {} +

mkdir -p "$OUT"
deb=$OUT/nlsh_${VERSION}_all.deb
dpkg-deb --root-owner-group -Zxz --build "$ROOT" "$deb" >/dev/null
say "$deb ($(du -h "$deb" | cut -f1))"
