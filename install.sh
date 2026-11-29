#!/bin/bash
# Installs/updates the oomph root LaunchDaemon. Run: sudo ./install.sh
# Works from the repo (files in ./daemon) and from oomph.app/Contents/Resources (flat).
#
# Installs are side by side: the files go into a new /usr/local/libexec/oomph-<version>, and
# /usr/local/libexec/oomph is a symbolic link to it, swapped by one rename once that directory
# is complete. The LaunchDaemon and /usr/local/bin/oomph go through the link; a process that is
# running keeps importing from the directory it started in (it resolves its real path), so it
# never mixes two versions. Directories replaced more than 7 days ago are removed (a process
# still running from one by then, such as an MCP server left open for over a week, loses the
# modules it hasn't imported yet; restarting it fixes that). The first install over the old
# layout (a real directory) moves that directory aside the same way. The link is only as safe
# as its folder, so /usr/local/libexec becomes root:wheel 755 (as /usr/local/bin always did).
#
# OOMPH_INSTALL_ROOT=<dir> installs below that directory instead of /, for tests: no root
# needed, no launchd, no memwatch migration, files owned by whoever runs it. Run as root, it is
# honoured only for a directory that root owns all the way up and nobody else can change.
set -euo pipefail
# On Linux: linux/install.sh; under sudo for the machine (--system: the logger as a service, 1.13.0)
if [ "$(uname -s)" = Linux ]; then
  if [ "$(id -u)" = 0 ] && [ -n "${SUDO_UID:-}" ]; then exec "$(dirname "$0")/linux/install.sh" --system "$@"; fi
  exec "$(dirname "$0")/linux/install.sh" "$@"
fi
root_only() {  # root_only DIR: DIR and every folder above it root's, not writable by others (sticky is fine)
  local d u m
  d=$(cd "$1" && pwd -P) || return 1
  while :; do
    read -r u m < <(/usr/bin/stat -f '%u %p' "$d") || return 1
    [ "$u" = 0 ] || return 1
    [ $(( 8#$m & 8#22 )) = 0 ] || [ $(( 8#$m & 8#1000 )) != 0 ] || return 1
    [ "$d" = / ] && return 0
    d=$(dirname "$d")
  done
}
PFX="${OOMPH_INSTALL_ROOT:-}"
if [ -n "$PFX" ]; then
  case "$PFX" in /?*) ;; *) echo "oomph: OOMPH_INSTALL_ROOT must be an absolute path" >&2; exit 1 ;; esac
  [ -d "$PFX" ] || { echo "oomph: OOMPH_INSTALL_ROOT $PFX is not a directory" >&2; exit 1; }
  [ "$(id -u)" != 0 ] || root_only "$PFX" || {
    echo "oomph: as root, OOMPH_INSTALL_ROOT must be root's all the way up and writable by nobody else" >&2; exit 1; }
else
  [ "$(id -u)" = 0 ] || { echo "oomph: install.sh must run as root (sudo ./install.sh)" >&2; exit 1; }
fi
HERE="$(cd "$(dirname "$0")" && pwd)"
if [ -f "$HERE/daemon/oomphd.py" ]; then SRC="$HERE/daemon"; else SRC="$HERE"; fi
LIBEXEC="$PFX/usr/local/libexec"
LIB="$LIBEXEC/oomph"
# The bytecode of every installed entry point, stdlib included (CLI-A-1): root's alone, named outside the oomph-*
# pattern the pruning below uses, given to Python on the command line (the shebang, the plist): -X pycache_prefix
PYC="$LIBEXEC/oomph_pyc"
PLIST="$PFX/Library/LaunchDaemons/local.oomph.daemon.plist"
KEEP_DAYS=7

# the system's tools by path: a GNU mv (no -h) or install first in PATH must not break a swap
inst() {  # install(1), owned by root:wheel unless this is a test prefix
  if [ -n "$PFX" ]; then /usr/bin/install "$@"; else /usr/bin/install -o root -g wheel "$@"; fi
}
relink() {  # relink TARGET LINK: point LINK at TARGET by renaming a new link over it (atomic)
  local tmp
  tmp="$(dirname "$2")/.$(basename "$2").link.$$"
  rm -f "$tmp"
  ln -s "$1" "$tmp"
  /bin/mv -fh "$tmp" "$2"
}
same() {  # same DIR1 DIR2: the same files (bytecode caches aside)
  [ -d "$2" ] && [ ! -L "$2" ] && /usr/bin/diff -r -x __pycache__ "$1" "$2" >/dev/null 2>&1
}
gitver() {  # tools/version.sh, as whoever ran sudo: git then neither balks at nor leaves root's files in their checkout
  # (without sudo, as from the password dialog of `osascript … with administrator privileges`, as the checkout's owner)
  u=${SUDO_UID:-}
  if [ "$(id -u)" = 0 ] && { [ -z "$u" ] || [ "$u" = 0 ]; }; then
    u=$(/usr/bin/stat -f %u "$HERE" 2>/dev/null || echo 0)
  fi
  if [ "$(id -u)" = 0 ] && [ -n "$u" ] && [ "$u" != 0 ]; then
    /usr/bin/sudo -u "#$u" "$HERE/tools/version.sh" "$@" || "$HERE/tools/version.sh" "$@"
  else
    "$HERE/tools/version.sh" "$@"
  fi
}
version_of() {  # the VERSION stamped into an oomph.py, as a safe directory name
  local v
  v=$({ /usr/bin/sed -n 's/^VERSION = "\([^"]*\)".*/\1/p' "$1" 2>/dev/null || true; } | head -n 1 | tr -d '\n' | tr -c 'A-Za-z0-9._+-' '_')
  echo "${v:-unknown}"
}
prefix_fill() {  # prefix_fill DIR...: their modules' bytecode in $PYC, at the paths Python will import them from
  (umask 022; /usr/bin/python3 -I -S -X pycache_prefix="$PYC" -c 'import importlib.util, os, py_compile, sys
bad = []
for d in sys.argv[1:]:
    for f in sorted(os.listdir(d)):
        if f.endswith(".py"):
            p = os.path.join(d, f)
            try:
                py_compile.compile(p, cfile=importlib.util.cache_from_source(p), doraise=True)
            except Exception as e:  # noqa: B902  said, not fatal
                bad.append("%s (%s)" % (p, e))
if bad:
    print("oomph: warning: no bytecode in the prefix for " + ", ".join(bad), file=sys.stderr)' "$@") || true
}
stdlib_fill() {  # the interpreter's own library in $PYC, once per interpreter (Apple's ships none, and -I reads none)
  (umask 022; /usr/bin/python3 -I -S -X pycache_prefix="$PYC" -c 'import importlib.util, os, py_compile, sys
lib = os.path.dirname(os.path.realpath(os.__file__))
mark = os.path.join(sys.pycache_prefix, ".stdlib")
key = "%s %s\n" % (lib, sys.version.split()[0])
try:
    if open(mark).read() == key:
        sys.exit(0)
except OSError:
    pass
skip = {"test", "tests", "idlelib", "tkinter", "turtledemo", "lib2to3", "ensurepip", "site-packages", "__pycache__"}
n = 0
for root, dirs, files in os.walk(lib):
    dirs[:] = [x for x in dirs if x not in skip]
    for f in files:
        if f.endswith(".py"):
            p = os.path.join(root, f)
            try:
                py_compile.compile(p, cfile=importlib.util.cache_from_source(p), doraise=True)
                n += 1
            except Exception:  # noqa: B902  a module that does not compile here is not one oomph imports
                pass
with open(mark, "w") as f:
    f.write(key)
print("oomph: the interpreter'"'"'s library compiled once (%d modules)" % n)') || true
}
compile_into() {  # compile_into DIR: bytecode for DIR's modules in DIR/__pycache__, said out loud
  # Every command then imports instead of compiling, and oomph top starts on it (its 40 MB budget, roadmap 04
  # §4.9, holds only so). Each file's .pyc path is given explicitly: compileall as root wrote no __pycache__ in
  # any install (1.15.7 and before), whatever prefix the interpreter had in mind. A cache that fails to build
  # costs speed and memory, not function, so it warns and the install goes on. Under umask 022 whatever sudo
  # passed on: root's bytecode is writable by root alone.
  (umask 022; /usr/bin/python3 -I -c 'import os, py_compile, sys
d, tag, bad = sys.argv[1], sys.implementation.cache_tag, []
for f in sorted(os.listdir(d)):
    if f.endswith(".py"):
        try:
            py_compile.compile(os.path.join(d, f), cfile=os.path.join(d, "__pycache__", "%s.%s.pyc" % (f[:-3], tag)),
                               doraise=True)
        except Exception as e:  # noqa: B902  said, not fatal
            bad.append("%s (%s)" % (f, e))
if sys.pycache_prefix:  # it would then read its bytecode there, not from __pycache__ (LOGGER-9: why root wrote none)
    print("oomph: note: this interpreter keeps bytecode under %s" % sys.pycache_prefix)
if bad:
    print("oomph: warning: no bytecode for " + ", ".join(bad) + " (prefix %r)" % (sys.pycache_prefix,), file=sys.stderr)
sys.exit(1 if bad else 0)' "$1") || true
  if ls "$1"/__pycache__/oomph.cpython-*.pyc >/dev/null 2>&1; then
    echo "oomph: bytecode compiled ($(ls "$1"/__pycache__/*.pyc | wc -l | tr -d ' ') modules)"
  else
    echo "oomph: warning: no bytecode in $1: every command compiles from source (slower, more memory)" >&2
  fi
}
free_name() {  # free_name BASE: BASE, or BASE-<time> when that is taken
  local n="$1"
  [ -e "$LIBEXEC/$n" ] || [ -L "$LIBEXEC/$n" ] || { echo "$n"; return; }
  n="$1-$(date +%Y%m%d%H%M%S)"
  [ -e "$LIBEXEC/$n" ] || { echo "$n"; return; }
  echo "$n-$$"
}

/usr/bin/python3 -I -c 'import sys; sys.exit(0)' || { echo "oomph: /usr/bin/python3 not usable (install Xcode Command Line Tools)" >&2; exit 1; }

if [ -z "$PFX" ]; then
  # migrate from the old name (memwatch): stop/remove it and keep its logs
  if [ -e /Library/LaunchDaemons/local.memwatch.daemon.plist ] || [ -d /usr/local/libexec/memwatch ]; then
    launchctl bootout system/local.memwatch.daemon 2>/dev/null || true
    rm -f /Library/LaunchDaemons/local.memwatch.daemon.plist /usr/local/bin/memwatch
    rm -rf /usr/local/libexec/memwatch
    echo "oomph: removed legacy memwatch daemon"
  fi
  if [ -d /Library/Logs/memwatch ] && [ ! -d /Library/Logs/oomph ]; then
    mv /Library/Logs/memwatch /Library/Logs/oomph
    echo "oomph: moved logs from /Library/Logs/memwatch"
  fi
fi
# root's and nobody else's: the LaunchDaemon runs what the link in $LIBEXEC points to
if [ -z "$PFX" ] && [ -d "$LIBEXEC" ] && [ "$(/usr/bin/stat -f '%u %Lp' "$LIBEXEC")" != "0 755" ]; then
  echo "oomph: $LIBEXEC was $(/usr/bin/stat -f '%Su %Lp' "$LIBEXEC"); making it root's (755) so nobody else can swap the link the daemon runs through"
fi
inst -d -m 755 "$LIBEXEC" "$PFX/usr/local/bin" "$PFX/Library/Logs/oomph"
[ -z "$PFX" ] || inst -d -m 755 "$(dirname "$PLIST")"

# 1. the new version, complete, in a directory of its own
NEW=$(mktemp -d "$LIBEXEC/.oomph-new.XXXXXX")
trap 'rm -rf "$NEW"' EXIT
# every module (ARCH-9: one glob, not a list kept by hand in eight places); the bundle has them flat beside this script.
# And the launcher (ARCH-1), the command itself: it imports oomph.py from bytecode instead of compiling it as a script
inst -m 755 "$SRC"/oomph*.py "$NEW/"
[ ! -f "$SRC/oomph" ] || inst -m 755 "$SRC/oomph" "$NEW/"
# from a git checkout: stamp the version like build-app.sh does (the app bundle is stamped already)
if [ -x "$HERE/tools/version.sh" ]; then
  VER=$(gitver); COMMIT=$(gitver --commit)
  /usr/bin/sed -i '' -e "s/^VERSION = \"dev\".*/VERSION = \"$VER\"/" -e "s/^COMMIT = \"\".*/COMMIT = \"$COMMIT\"/" "$NEW/oomph.py"
  /usr/bin/grep -q "^VERSION = \"$VER\"" "$NEW/oomph.py" || { echo "oomph: the version was not stamped into oomph.py" >&2; exit 1; }
fi
# /usr/local/bin/oomph runs this file: its shebang gives Python the prefix and -S (macOS passes every argument)
/usr/bin/sed -i '' -e "1s|^#!/usr/bin/python3 -I.*|#!/usr/bin/python3 -I -S -X pycache_prefix=$PYC|" "$NEW/oomph.py"
if [ -f "$NEW/oomph" ]; then   # the launcher: the same shebang, and oomph.py's version (a running MCP server reads it)
  /usr/bin/sed -i '' -e "1s|^#!/usr/bin/python3 -I.*|#!/usr/bin/python3 -I -S -X pycache_prefix=$PYC|" \
    -e "s/^VERSION = \".*\"/VERSION = \"$(version_of "$NEW/oomph.py")\"/" "$NEW/oomph"
fi
compile_into "$NEW"
if [ -f "$HERE/skills/oomph/SKILL.md" ]; then
  inst -d -m 755 "$NEW/skills" "$NEW/skills/oomph"
  inst -m 644 "$HERE/skills/oomph/SKILL.md" "$NEW/skills/oomph/SKILL.md"
fi
chmod 755 "$NEW"
[ -n "$PFX" ] || chown root:wheel "$NEW"
NAME="oomph-$(version_of "$NEW/oomph.py")"
CUR=$(readlink "$LIB" 2>/dev/null || true)
case "$CUR" in oomph-*) ;; *) CUR="" ;; esac
if [ -n "$CUR" ] && same "$NEW" "$LIBEXEC/$CUR"; then
  NAME="$CUR"; rm -rf "$NEW"  # the same files are installed already: keep using them
elif same "$NEW" "$LIBEXEC/$NAME"; then
  rm -rf "$NEW"
else
  NAME=""
fi
if [ -n "$NAME" ]; then  # kept: one installed before 1.15.9 has no bytecode yet
  ls "$LIBEXEC/$NAME"/__pycache__/oomph.cpython-*.pyc >/dev/null 2>&1 || compile_into "$LIBEXEC/$NAME"
else
  NAME="oomph-$(version_of "$NEW/oomph.py")"
  NAME=$(free_name "$NAME")
  /bin/mv "$NEW" "$LIBEXEC/$NAME"
fi
trap - EXIT

# 2. the switch: one rename of a link. The old layout's real directory is moved aside first.
OLD=""
if [ -L "$LIB" ]; then
  OLD=$(readlink "$LIB")
elif [ -d "$LIB" ]; then
  OLD=$(free_name "oomph-$(version_of "$LIB/oomph.py")")
  ln -s "$NAME" "$LIBEXEC/.oomph.link.$$"
  /bin/mv "$LIB" "$LIBEXEC/$OLD"
  /bin/mv -fh "$LIBEXEC/.oomph.link.$$" "$LIB"
elif [ -e "$LIB" ]; then
  rm -f "$LIB"
fi
[ "$(readlink "$LIB" 2>/dev/null)" = "$NAME" ] || relink "$NAME" "$LIB"
case "$OLD" in /*) ;; ?*) OLD="$LIBEXEC/$OLD" ;; esac
if [ -n "$OLD" ] && [ "$OLD" != "$LIBEXEC/$NAME" ] && [ -d "$OLD" ]; then
  touch "$OLD"  # its time now says when it was replaced
fi

# 2b. the prefix's bytecode, now that the folder has its final name (it is keyed by the absolute path, so compiled
# before the rename it would miss), under both paths Python meets it by: the version folder and the link
inst -d -m 755 "$PYC"
prefix_fill "$LIBEXEC/$NAME" "$LIB"
stdlib_fill

# 3. versions replaced more than KEEP_DAYS ago, and leftovers of interrupted installs (with their bytecode)
for d in "$LIBEXEC"/oomph-* "$LIBEXEC"/.oomph-new.*; do
  [ -d "$d" ] && [ ! -L "$d" ] && [ "$d" != "$LIBEXEC/$NAME" ] || continue
  if [ -n "$(/usr/bin/find "$d" -prune -mtime +"$KEEP_DAYS")" ]; then rm -rf "$d" "$PYC$d"; fi
done
for l in "$LIBEXEC"/.oomph.link.* "$PFX"/usr/local/bin/.oomph.link.*; do
  [ ! -L "$l" ] || rm -f "$l"
done

inst -m 644 "$SRC/local.oomph.daemon.plist" "$PLIST"
CMDFILE="$LIB/oomph.py"
[ ! -f "$LIBEXEC/$NAME/oomph" ] || CMDFILE="$LIB/oomph"   # the launcher, where this version has one (ARCH-1)
[ "$(readlink "$PFX/usr/local/bin/oomph" 2>/dev/null)" = "$CMDFILE" ] || relink "$CMDFILE" "$PFX/usr/local/bin/oomph"
if [ -n "$PFX" ]; then
  echo "oomph: installed $NAME into $PFX"; exit 0
fi
# The running logger is stopped only now, with the new version staged, compiled and linked: a step that failed
# above left the old one running. Bootout right before bootstrap (bootstrap refuses a loaded service).
# Bootout returns before launchd has let go of the service: a bootstrap in that window fails with
# "5: Input/output error" (seen on a Mac Studio, 1.15.9). Wait up to 10 s for it to be gone, then try
# the bootstrap up to three times a second apart.
launchctl bootout system/local.oomph.daemon 2>/dev/null || true
for _ in 1 2 3 4 5 6 7 8 9 10; do
  launchctl print system/local.oomph.daemon >/dev/null 2>&1 || break
  sleep 1
done
launchctl enable system/local.oomph.daemon
for try in 1 2 3; do
  launchctl bootstrap system "$PLIST" && break
  [ "$try" -lt 3 ] || exit 1
  echo "oomph: launchd still held the old logger, trying again" >&2
  sleep 1
done
# Sharing (roadmap 01 §4.2) has a switch of its own that installing never flips: when it is on, its
# LaunchDaemon is rendered again from the new code and restarted. Installing never turns it on.
if [ -f "/Library/Application Support/oomph/share/config.json" ]; then
  /usr/bin/python3 -I -B "$LIB/oomph.py" share reload || echo "oomph: sharing could not be reloaded (oomph share status)" >&2
fi
sleep 2
if launchctl print system/local.oomph.daemon 2>/dev/null | grep -q "state = running"; then
  echo "oomph: daemon running. Logs: /Library/Logs/oomph  ·  try: oomph status"
else
  echo "oomph: daemon did not start — see /Library/Logs/oomph/daemon.err" >&2; exit 1
fi
