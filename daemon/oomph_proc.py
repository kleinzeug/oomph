"""Children of the logger, read safely (LOGGER-8, 1.16): whatever the system or a child hands the root logger is read
with a cap and a deadline, and the child is always reaped (02 §10.5, 03 §12.3). One implementation for both backends
(each had its own, with opposite defaults), imported by them and by oomph; it imports nothing of oomph's.
Standard library only."""
import collections
import ipaddress
import os
import select
import subprocess
import time

ENV = {"PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "LC_ALL": "C"}


def nobody_ids(fallback_uid):
    """subprocess arguments that make a child of root nobody, with no other groups (nothing runs as root that does not
    have to); none for anyone else. Resolved here, in the parent: a lookup in the forked child of a threaded process can
    deadlock on a lock another thread held. `fallback_uid`: nobody's uid and gid where the account is missing (the
    system's own: 4294967294 on a Mac, 65534 on Linux)."""
    if os.geteuid() != 0:
        return {}
    import pwd
    try:
        pw = pwd.getpwnam("nobody")
        uid, gid = pw.pw_uid, pw.pw_gid
    except KeyError:
        uid = gid = fallback_uid
    return {"user": uid, "group": gid, "extra_groups": []}


def run_capped(cmd, cap, timeout, *, as_user, why=None, rc=None, tail=False, strict=True):
    """stdout of `cmd` (bytes), at most `cap` of them within `timeout` seconds, else None; the child is always reaped.

    `as_user`, required, so that no caller changes privilege by default: "self" (as this process: what needs root's
    view, as ioreg, arp or ss do), or the subprocess ids to run as (a backend's nobody_ids: nobody when this process is
    root, {} otherwise).
    `strict`: a child that did not exit 0 answers None (else its output counts as it is).
    `tail`: more than `cap` (or the deadline, or a read error) keeps the last whole lines within `cap` instead.
    `rc`, a list, gets the child's exit status when it ended by itself within both limits.
    `why`, a list, gets "missing", "timeout", "cap" or "exit N" when the answer is None for one of those."""
    if as_user != "self" and not isinstance(as_user, dict):
        raise ValueError("as_user: \"self\" or the ids to run as")
    why = why if why is not None else []
    try:
        p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, cwd="/",
                             env=ENV, **({} if as_user == "self" else as_user))
    except OSError:
        why.append("missing")
        return None
    out, n, cut, deadline = collections.deque(), 0, False, time.monotonic() + timeout
    fd = p.stdout.fileno()

    def kept():
        b = b"".join(out)
        return b[b.find(b"\n") + 1:] if cut else b   # a line cut at its front is dropped whole
    try:
        while True:
            left = deadline - time.monotonic()
            if left <= 0 or not select.select([fd], [], [], left)[0]:
                why.append("timeout")
                return kept() if tail else None
            b = os.read(fd, 1 << 16)
            if not b:
                break
            n += len(b)
            out.append(b)
            while n > cap:
                if not tail:
                    why.append("cap")
                    return None
                cut, drop = True, out.popleft()
                n -= len(drop)
                if n < cap:                           # keep what of it still fits
                    out.appendleft(drop[n - cap:])
                    n = cap
        p.wait(max(0.01, deadline - time.monotonic()))
        if rc is not None:
            rc.append(p.returncode)
        if p.returncode == 0 or not strict or (tail and out):
            return kept()
        why.append("exit %d" % p.returncode)
        return None
    except subprocess.TimeoutExpired:
        if tail and out:
            return kept()
        why.append("timeout")
        return None
    except OSError:
        if tail and out:
            return kept()
        why.append("missing")
        return None
    finally:
        if p.returncode is None:
            p.kill()
            try:
                p.wait(2)    # a child stuck in the kernel ignores even SIGKILL: the sampler goes on
            except subprocess.TimeoutExpired:
                pass
        p.stdout.close()


def run(cmd, timeout=10):
    """A trusted system tool's text output, "" on any failure (vm_stat, log show): no cap, a deadline."""
    try:
        return subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout).stdout
    except Exception:
        return ""


def v6(x):
    """An IPv6 address without its %scope, normalised, or None."""
    try:
        return ipaddress.IPv6Address(str(x or "").partition("%")[0])
    except ValueError:
        return None
