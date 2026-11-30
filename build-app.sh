#!/bin/bash
# Builds oomph.app (menu bar) into ~/Applications, bundling the daemon + install scripts.
#   ./build-app.sh [DEST]      DEST defaults to ~/Applications
# The version comes from git history (tools/version.sh) and is stamped into the bundle.
# OOMPH_NO_KILL=1 leaves a running oomph alone (an in-app upgrade builds into a staging folder).
#
# CONTRACT, frozen by every released app: an in-app upgrade runs the installed app's own
# oomph_upgrade.build(), which clones main and runs THIS script of the new tree. So whatever changes inside,
# these hold for every release since in-app upgrades began (1.5.0); tools/selftest.py runs the real script
# against them ("build-app.sh keeps its contract"):
#   - the path build-app.sh at the repository's root, run by /bin/bash with the root as its folder
#   - $1 is DEST; the bundle is DEST/oomph.app exactly, its program DEST/oomph.app/Contents/MacOS/oomph
#     (installUpgrade moves that folder over the running app's)
#   - OOMPH_NO_KILL=1 suppresses `pkill -x oomph`
#   - progress arrives as lines that start with "==> "
#   - it needs only what the old upgraders' tools() check: git, swiftc, a SwiftUI SDK, codesign, plutil
#   - the new app accepts --after-upgrade
# SWIFTC and CODESIGN may name stand-ins (the test's); unset, they are swiftc and codesign.
set -euo pipefail
cd "$(dirname "$0")"
DEST="${1:-$HOME/Applications}"
APP="$DEST/oomph.app"
BUILD=$(mktemp -d)
trap 'rm -rf "$BUILD"' EXIT
VER=$(tools/version.sh)
COMMIT=$(tools/version.sh --commit)

# every Swift file of the app in one swiftc call (sorted, so the build is the same everywhere); the deployment
# target is Info.plist's, one place for it
SOURCES=()
while IFS= read -r f; do SOURCES+=("$f"); done < <(LC_ALL=C ls app/*.swift)
MINOS=$(/usr/bin/plutil -extract LSMinimumSystemVersion raw app/Info.plist)

echo "==> Compiling oomph $VER"
# -wmo: the files as one module, as the single file was (APP-B-1: the chart's generic per-frame paths keep their
# cross-file specialisation)
"${SWIFTC:-swiftc}" -O -wmo -swift-version 5 -parse-as-library -target "$(uname -m)-apple-macos$MINOS" \
  -o "$BUILD/oomph" "${SOURCES[@]}" -framework AppKit -framework SwiftUI -framework Charts -framework Security

echo "==> Assembling the app bundle"
[ -n "${OOMPH_NO_KILL:-}" ] || pkill -x oomph 2>/dev/null || true
mkdir -p "$DEST"
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
cp "$BUILD/oomph" "$APP/Contents/MacOS/"
cp app/Info.plist "$APP/Contents/"
/usr/bin/plutil -replace CFBundleShortVersionString -string "$VER" "$APP/Contents/Info.plist"
/usr/bin/plutil -replace CFBundleVersion -string "${COMMIT:0:12}" "$APP/Contents/Info.plist"
/usr/bin/plutil -replace OOMPHCommit -string "$COMMIT" "$APP/Contents/Info.plist"
R="$APP/Contents/Resources"
cp daemon/oomph*.py daemon/oomph daemon/local.oomph.daemon.plist install.sh uninstall.sh "$R/"   # every module (ARCH-9), the launcher (ARCH-1)
# one version for everything: the bundled CLI and daemon report what the app reports
/usr/bin/sed -i '' -e "s/^VERSION = \"dev\".*/VERSION = \"$VER\"/" -e "s/^COMMIT = \"\".*/COMMIT = \"$COMMIT\"/" "$R/oomph.py"
# a stamp that did nothing (the line's shape changed) would make the bundle derive 0.0.0-nogit and offer an
# upgrade for ever: fail the build instead (AI-UPGRADE-5)
grep -q "^VERSION = \"$VER\"" "$R/oomph.py" || { echo "build-app.sh: the version was not stamped into oomph.py" >&2; exit 1; }
/usr/bin/sed -i '' -e "s/^VERSION = \"dev\".*/VERSION = \"$VER\"/" "$R/oomph"
grep -q "^VERSION = \"$VER\"" "$R/oomph" || { echo "build-app.sh: the version was not stamped into the launcher" >&2; exit 1; }
mkdir -p "$R/skills/oomph" && cp skills/oomph/SKILL.md "$R/skills/oomph/"
chmod 755 "$R/"*.sh "$R/"*.py "$R/oomph"
# the bundle's own bytecode (ARCH-2): the app's spawns (engine, links, reports, AI, upgrade) import instead of
# compiling; relative and checked by hash, so it survives the move into /Applications and an in-app upgrade's.
# Before codesign, so it is signed with the rest
/usr/bin/python3 -I -m compileall -q --invalidation-mode checked-hash "$R" >/dev/null

echo "==> Signing (ad hoc)"
"${CODESIGN:-codesign}" --force --sign - "$APP" >/dev/null
echo "==> Built $APP"
echo "$APP"
