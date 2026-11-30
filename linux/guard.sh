# shellcheck shell=sh
# oomph: the guards linux/install.sh and linux/uninstall.sh share (LINUX-5, 1.16), sourced by both.

# root_as_itself MESSAGE: root only as itself (a container, `su -`), with HOME root's own folder; never someone
# under sudo (MESSAGE says what to do instead)
root_as_itself() {
  [ "$(id -u)" = 0 ] || return 0
  case "${SUDO_UID:-0}${SUDO_USER:-root}" in 0root) ;; *) echo "oomph: $1" >&2; exit 1 ;; esac
  RHOME=$(getent passwd 0 2>/dev/null | cut -d: -f6 || true)
  [ -n "$RHOME" ] || RHOME=$(awk -F: '$3 == 0 { print $6; exit }' /etc/passwd 2>/dev/null || true)
  [ -n "${HOME:-}" ] && [ -n "$RHOME" ] && [ "$(cd "$HOME" 2>/dev/null && pwd -P)" = "$(cd "$RHOME" 2>/dev/null && pwd -P)" ] || {
    echo "oomph: as root, HOME must be root's own folder ($RHOME), not ${HOME:-unset}" >&2; exit 1; }
}

# install_root SCRIPT: --system's prefix, PFX: OOMPH_INSTALL_ROOT (tests: below that folder, never as root), else
# empty, and then only root may go on
install_root() {
  PFX="${OOMPH_INSTALL_ROOT:-}"
  if [ -n "$PFX" ]; then
    case "$PFX" in /?*) ;; *) echo "oomph: OOMPH_INSTALL_ROOT must be an absolute path" >&2; exit 1 ;; esac
    [ "$(id -u)" != 0 ] || { echo "oomph: OOMPH_INSTALL_ROOT is for tests, not for root" >&2; exit 1; }
  else
    [ "$(id -u)" = 0 ] || { echo "oomph: linux/$1 --system must run as root: sudo $0 --system" >&2; exit 1; }
  fi
}
