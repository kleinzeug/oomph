"""Linux: the alert hooks (03 App. A, CLI-A-4 step 4, 1.16): the scripts in /etc/oomph/alert.d run for each incident the
logger opens, kills in and closes (oomph-alert.service, `oomph alert --run-hooks`), their environment and sandbox,
and `oomph alert --test`. Apart from oomph.py, which forwards these names here on first use: only a Linux logger's
service and the alert command load them. oomph's own names are read as oomph.name. Standard library only."""
import datetime
import json
import os
import pwd
import re
import shutil
import stat
import subprocess
import sys
import time

import oomph  # (loaded already: this module is oomph's sibling, imported from it)


# ----- alert hooks (Linux, roadmap 03 §5.13): the logger writes a record per open, kill and close into
# LOG_DIR/alerts; oomph-alert.path notices it and oomph-alert.service (a DynamicUser that may reach the
# network, which the logger may not) runs this, which runs the administrator's scripts.
ALERT_SAFE = re.compile(r"[^A-Za-z0-9 .,:;()/%+@_-]")


ALERT_NAME = re.compile(r"(\d{8}-\d{6})\.(open|kill|close)\.json")


ALERT_HOOK_S = 30            # each script gets this long per record


ALERT_RUN_S = 270            # one start of the runner (the unit allows 300)


ALERT_FIRST_S = 600          # without a cursor (the first start), records younger than this are run


ALERT_VARS = ("event", "incident", "level", "host", "title", "message", "report")


def alert_dir():
    return oomph.PATHS_HERE.get("alert_d") or "/etc/oomph/alert.d"


def alert_hooks(d=None, unrunnable=None):
    """The scripts of `d` (/etc/oomph/alert.d) that may run, by name: executable regular files owned by root
    (or by the account that runs them: itself, a test), writable by neither group nor others, in a folder of
    the same kind. A dot file, a backup (~, .dpkg-*, .rpm*), a .md or .example is skipped. The runner is a
    throwaway account, not root: a script others may not read and run (0700, 0750) would fail at every real
    alert, so it is left out too, and named in `unrunnable` (a list) for doctor and `alert --test`."""
    d = d or os.environ.get("OOMPH_ALERT_D") or alert_dir()
    ok = (0, os.geteuid())
    try:
        st = os.lstat(d)
        names = sorted(os.listdir(d))
    except OSError:
        return []
    if not stat.S_ISDIR(st.st_mode) or st.st_uid not in ok or st.st_mode & 0o022:
        return []
    out, open_dir = [], st.st_mode & 0o005 == 0o005
    for n in names:
        if n.startswith(".") or n.endswith(("~", ".md", ".example", ".txt")) or ".dpkg-" in n or ".rpm" in n:
            continue
        f = os.path.join(d, n)
        try:
            st = os.lstat(f)
        except OSError:
            continue
        if stat.S_ISREG(st.st_mode) and st.st_uid in ok and not st.st_mode & 0o022 and st.st_mode & 0o111:
            if open_dir and st.st_mode & 0o005 == 0o005:
                out.append(f)
            elif unrunnable is not None:
                unrunnable.append(f)
    return out


ALERT_CRED = re.compile(r"/[A-Za-z0-9/._@:-]{1,200}")


def alert_env(rec):
    """The variables a hook gets: each field cut to 200 characters of [A-Za-z0-9 .,:;()/%+@_-], anything else
    a '?' (process names and purposes are text any local user chooses); the JSON on stdin has the original.
    Under oomph-alert.service also CREDENTIALS_DIRECTORY: where the unit put /etc/oomph/alert.secret."""
    env = {"PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "LC_ALL": "C", "HOME": "/"}
    cred = os.environ.get("CREDENTIALS_DIRECTORY") or ""
    if ALERT_CRED.fullmatch(cred) and ".." not in cred:
        env["CREDENTIALS_DIRECTORY"] = cred
    for k in ALERT_VARS:
        env["OOMPH_" + k.upper()] = ALERT_SAFE.sub("?", str(rec.get(k) if rec.get(k) is not None else ""))[:200]
    return env


def run_alert_hooks(rec, hooks, out=None, deadline=None):
    """Every hook once for one record, each at most ALERT_HOOK_S; returns [(hook, exit status or why)]. With a
    `deadline` (epoch), a hook that could run past it is not started: the list then ends before it."""
    res, data = [], json.dumps(rec).encode()
    for h in hooks:
        if deadline is not None and time.time() + ALERT_HOOK_S > deadline:
            break
        try:
            r = subprocess.run([h], input=data, env=alert_env(rec), cwd="/", stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, timeout=ALERT_HOOK_S)
            res.append((h, r.returncode, r.stdout[-300:].decode("utf-8", "replace")))
        except subprocess.TimeoutExpired:
            res.append((h, "timed out after %d s" % ALERT_HOOK_S, ""))
        except OSError as e:
            res.append((h, e.strerror or str(e), ""))
        if out:
            out("%s %s: %s" % (rec.get("event"), os.path.basename(h), res[-1][1]))
    return res


def _alert_records(d, after):
    """The alert records in `d` after the cursor (t, name), oldest first: [(t, name, record)]."""
    try:
        names = os.listdir(d)
    except OSError:
        return []
    got = []
    for n in names:
        if not ALERT_NAME.fullmatch(n):
            continue
        rec = oomph.loads_untrusted(oomph.read_bounded(os.path.join(d, n), 64 << 10) or b"")
        if not isinstance(rec, dict) or not oomph._num(rec.get("t"), 0, 1e11):
            continue
        k = (float(rec["t"]), n)
        if after is None or k > after:
            got.append((k[0], n, {x: rec.get(x) for x in ALERT_VARS + ("t", "iso", "v") if x in rec}))
    return sorted(got)


# oomph-alert.service's sandbox, for `alert --test` where `systemctl cat` cannot say what it is (as shipped)
ALERT_SANDBOX = ("DynamicUser=yes", "CapabilityBoundingSet=", "AmbientCapabilities=", "NoNewPrivileges=yes", "UMask=0077",
                 "ProtectSystem=strict", "ProtectHome=yes", "PrivateTmp=yes", "PrivateDevices=yes", "PrivateUsers=yes",
                 "ProtectControlGroups=yes", "ProtectKernelModules=yes", "ProtectKernelTunables=yes",
                 "ProtectKernelLogs=yes", "ProtectClock=yes", "ProtectHostname=yes", "ProtectProc=invisible",
                 "ProcSubset=pid", "KeyringMode=private", "RemoveIPC=yes",
                 "RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6", "RestrictNamespaces=yes", "RestrictRealtime=yes",
                 "RestrictSUIDSGID=yes", "LockPersonality=yes", "MemoryDenyWriteExecute=yes",
                 "SystemCallArchitectures=native", "SystemCallFilter=@system-service",
                 "SystemCallFilter=~@privileged @resources", "SystemCallErrorNumber=EPERM", "MemoryMax=256M", "TasksMax=64")


ALERT_UNIT_SKIP = ("ExecStart", "ExecStartPre", "ExecStartPost", "ExecStop", "ExecStopPost", "Type", "StateDirectory",
                   "LoadCredential", "SetCredential", "TimeoutStartSec", "TimeoutSec", "RuntimeMaxSec", "Restart",
                   "RemainAfterExit")


def _alert_unit_sandbox():
    """oomph-alert.service's [Service] settings as the machine has them (with an administrator's drop-ins, from
    `systemctl cat`), less how it starts, its cursor and its credential: what `alert --test` runs the hooks in.
    The shipped ones where systemctl cannot tell."""
    import shutil
    try:
        r = subprocess.run([shutil.which("systemctl", path="/usr/bin:/bin") or "/usr/bin/systemctl", "cat", "--no-pager", "oomph-alert.service"], stdin=subprocess.DEVNULL,
                           stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=10)
        text = r.stdout.decode("utf-8", "replace") if r.returncode == 0 else ""
    except (OSError, subprocess.TimeoutExpired):
        text = ""
    props, section = [], None
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("[") and line.endswith("]"):
            section = line
        elif section == "[Service]" and "=" in line and not line.startswith(("#", ";")) and not line.endswith("\\"):
            if line.split("=", 1)[0].strip() not in ALERT_UNIT_SKIP:
                props.append(line)
    return props or list(ALERT_SANDBOX)


def _alert_test_as_runner(hooks):
    """`sudo oomph alert --test` on a machine with systemd: the test run as oomph-alert.service runs the hooks, in
    its sandbox (a throwaway account, its system call filter, no JIT, no devices: _alert_unit_sandbox) with the
    secrets as a credential, so that a hook that passes here also works at a real alert (one only root may read,
    or one that needs a JIT, would not). None where systemd cannot do that."""
    import shutil
    run = shutil.which("systemd-run", path="/usr/bin:/bin")
    if os.geteuid() != 0 or os.environ.get("OOMPH_ALERT_INNER") == "1" or not run or not os.path.isdir("/run/systemd/system"):
        return None
    me = next((x for x in (os.path.join(oomph.PATHS_HERE["libexec"], oomph.CMD), os.path.join(oomph.PATHS_HERE["libexec"], "oomph.py"))
               if os.path.isfile(x)), os.path.realpath(oomph.__file__))   # the launcher where installed (ARCH-1)
    cmd = [run, "--quiet", "--wait", "--pipe", "--collect"]
    for prop in _alert_unit_sandbox():
        cmd += ["-p", prop]
    cmd += ["-p", "RuntimeMaxSec=%d" % (ALERT_HOOK_S * len(hooks) + 60), "--setenv=OOMPH_ALERT_INNER=1"]
    if os.environ.get("OOMPH_ALERT_D"):
        cmd.append("--setenv=OOMPH_ALERT_D=%s" % os.environ["OOMPH_ALERT_D"])
    if os.path.isfile(oomph.ALERT_SECRET):
        cmd += ["-p", "LoadCredential=alert:%s" % oomph.ALERT_SECRET]
    print("(run as oomph-alert.service runs them: a throwaway account in its sandbox, the secrets of %s as "
          "$CREDENTIALS_DIRECTORY/alert)" % oomph.ALERT_SECRET)
    sys.stdout.flush()
    try:
        return subprocess.run(cmd + [oomph.PY, "-I", "-B", me, "alert", "--test"], stdin=subprocess.DEVNULL,
                              timeout=ALERT_HOOK_S * len(hooks) + 90).returncode
    except (OSError, subprocess.TimeoutExpired) as e:
        print("%s: systemd-run failed: %s" % (oomph.CMD, e), file=sys.stderr)
        return 1


def cmd_alert(args):
    """`oomph alert --test`: every hook once with a test record, and what each said (as root: the way the unit runs
    them, _alert_test_as_runner). `oomph alert --run-hooks`: the runner oomph-alert.service starts when the logger
    writes a record, and only it (its STATE_DIRECTORY holds the cursor): every record after its cursor, each to
    every hook; then it looks again until nothing newer is left, waits 2 s, looks a last time and exits (a record
    written while hooks ran is not left behind; the logger's alerts/.beat starts it again anyway)."""
    if sys.platform == "darwin":
        print("%s alert: Linux only (on a Mac the logger notifies by itself)" % oomph.CMD, file=sys.stderr)
        return 2
    bad = []
    hooks = alert_hooks(unrunnable=bad)
    if args == ["--test"]:
        rc = _alert_test_as_runner(hooks) if hooks else None
        if rc is not None:
            return rc
        for h in bad:
            print("%-40s not run: others may not read and run it, and the unit runs hooks as a throwaway account "
                  "(chmod 755 it; secrets go into %s)" % (h, oomph.ALERT_SECRET))
        if not hooks:
            print("%s: no hooks to run in %s (executable, root's, writable by root only, readable by all)"
                  % (oomph.CMD, alert_dir()))
            return 1
        if os.geteuid() != 0 and os.environ.get("OOMPH_ALERT_INNER") != "1":
            print("(run as %s: oomph-alert.service runs them as a throwaway account, with %s; sudo %s alert --test "
                  "runs them that way)" % (oomph._whoami(), oomph.ALERT_SECRET, oomph.CMD))
        host = os.uname()[1].split(".")[0]
        rec = {"v": 1, "event": "test", "incident": "00000000-000000", "level": "notice", "host": host,
               "title": "Test from %s on %s" % (oomph.BRAND, host), "message": "%s alert --test: your hook works" % oomph.CMD,
               "report": "", "t": round(time.time(), 3), "iso": datetime.datetime.now().astimezone().isoformat(timespec="seconds")}
        res = run_alert_hooks(rec, hooks)
        for h, rc, said in res:
            print("%-40s %s%s" % (h, "ok" if rc == 0 else "exit %s" % rc if isinstance(rc, int) else rc,
                                  (": " + oomph.term_text(said.strip().splitlines()[-1])[:120]) if said.strip() else ""))
        return 0 if all(r[1] == 0 for r in res) and not bad else 1
    if args != ["--run-hooks"]:
        print("usage: %s alert --test | --run-hooks" % oomph.CMD, file=sys.stderr)
        return 2
    state = os.environ.get("STATE_DIRECTORY", "").split(":")[0]
    if not os.path.isabs(state):  # anyone else would replay a day of records through root's hooks
        print("%s alert --run-hooks: only oomph-alert.service runs this (it sets STATE_DIRECTORY); to try the hooks: "
              "sudo %s alert --test" % (oomph.CMD, oomph.CMD), file=sys.stderr)
        return 2
    os.makedirs(state, mode=0o700, exist_ok=True)
    cur_f = os.path.join(state, "cursor.json")
    c = oomph.loads_untrusted(oomph.read_bounded(cur_f, 16 << 10) or b"")
    after = (float(c["t"]), str(c["name"])) if isinstance(c, dict) and oomph._num(c.get("t"), 0, 1e11) and \
        isinstance(c.get("name"), str) else (time.time() - ALERT_FIRST_S, "")
    part = c.get("part") if isinstance(c, dict) and isinstance(c.get("part"), dict) else None  # a record half done:
    # the hooks that ran for it (a start stops before a hook that could outlast the unit's TimeoutStartSec)
    d, looked_last = os.path.join(oomph.LOG_DIR, "alerts"), False
    deadline = time.time() + ALERT_RUN_S
    while time.time() < deadline:
        recs = _alert_records(d, after)
        if not recs:
            if looked_last:
                break
            time.sleep(2)
            looked_last = True
            continue
        looked_last = False
        for t, n, rec in recs:
            done = set(x for x in part.get("done") or () if isinstance(x, str)) \
                if part and part.get("name") == n and isinstance(part.get("done"), list) else set()
            todo = [h for h in hooks if os.path.basename(h) not in done]
            res = run_alert_hooks(rec, todo, out=lambda x: sys.stderr.write("%s\n" % oomph.term_text(x)[:300]), deadline=deadline)
            done.update(os.path.basename(r[0]) for r in res)
            if len(res) == len(todo):
                after, part = (t, n), None
            else:
                part = {"name": n, "done": sorted(done)[:256]}
            tmp = "%s.%d.tmp" % (cur_f, os.getpid())
            with open(tmp, "w") as f:
                f.write(json.dumps(dict({"t": after[0], "name": after[1]}, **({"part": part} if part else {}))))
            os.replace(tmp, cur_f)
            if part:  # out of time: the next start (the logger's .beat) goes on with the hooks not yet run
                sys.stderr.write("%s alert: out of time; the next start runs the rest of %s\n" % (oomph.CMD, n))
                return 0
    return 0
