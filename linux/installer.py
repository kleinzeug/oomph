#!/usr/bin/python3 -I
"""The Python steps of the Linux installers (LINUX-5, 1.16: they were programs in shell strings, which neither
py_compile nor a 3.9 check saw). Run by linux/install.sh and linux/system.sh as `"$PY" -I installer.py STEP ...`
with the Python they install for; standard library only, Python 3.9.

    swap TARGET LINK                 point LINK at TARGET by renaming a new link over it (atomic, also over a link
                                     to a directory)
    stamp OOMPH_PY VERSION COMMIT PY the version, the commit and this Python into oomph.py and the launcher beside it
    own MODE FOLDER OWNER            a folder's mode, and its owner (when OWNER is not empty), set through its
                                     descriptor, opened without following a link
    unit SRC DEST PY JOURNAL         a systemd unit with @PY@ filled in (JOURNAL not 1: without the journal group)

The first sample's wait stays in system.sh: it runs as the logger's account, which cannot read a checkout in a home
folder."""
import os
import re
import secrets
import sys


def swap(target, link):
    tmp = os.path.join(os.path.dirname(link), ".%s.link.%s" % (os.path.basename(link), secrets.token_hex(4)))
    os.symlink(target, tmp)
    os.replace(tmp, link)


def stamp(oomph_py, ver, commit, py):
    for p in (oomph_py, os.path.join(os.path.dirname(oomph_py), "oomph")):   # oomph.py and the launcher
        if not os.path.isfile(p):
            continue
        s = open(p).read()
        s = re.sub(r"\A#![^\n]*", "#!%s -I" % py, s, count=1)
        s, n = re.subn(r"(?m)^VERSION = \"dev\".*$", "VERSION = \"%s\"" % ver, s, count=1)
        if not n:  # a stamp that did nothing would derive 0.0.0-nogit for ever (AI-UPGRADE-5)
            sys.exit("oomph: the version was not stamped into %s" % os.path.basename(p))
        s = re.sub(r"(?m)^COMMIT = \"\".*$", "COMMIT = \"%s\"" % commit, s, count=1)
        open(p, "w").write(s)


def own(mode, path, owner):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError as e:
        sys.exit("oomph: %s is not a folder (%s); not touching it" % (path, e.strerror))
    if owner:
        import grp
        import pwd
        os.fchown(fd, pwd.getpwnam(owner).pw_uid, grp.getgrnam(owner).gr_gid)
    os.fchmod(fd, int(mode, 8))


def unit(src, dest, py, journal):
    s = open(src).read().replace("@PY@", py)
    if journal != "1":
        s = "".join(x for x in s.splitlines(True) if not x.startswith("SupplementaryGroups=systemd-journal"))
    tmp = dest + ".new"
    open(tmp, "w").write(s)
    os.chmod(tmp, 0o644)
    os.replace(tmp, dest)


STEPS = {"swap": (swap, 2), "stamp": (stamp, 4), "own": (own, 3), "unit": (unit, 4)}

if __name__ == "__main__":
    step = STEPS.get(sys.argv[1] if len(sys.argv) > 1 else "")
    if step is None or len(sys.argv) != 2 + step[1]:
        sys.exit("usage: installer.py %s" % " | ".join(STEPS))
    step[0](*sys.argv[2:])
