"""Upgrading oomph from its GitHub repository: check, changelog, build, install.

    oomph upgrade tools [--json]      are git, swiftc, the macOS SDK and codesign available?
    oomph upgrade check [--json]      fetch main; is there a newer release than this one?
    oomph upgrade log [--json]        the changelog: the releases on main, newest first
    oomph upgrade build [--out DIR]   build the newest release into DIR and check it (progress as JSON lines)
    oomph upgrade install [--wait] [--force]   ask the running app to upgrade itself; --wait follows it
                                      (--force: rebuild the newest release even if this is it already)
    oomph upgrade status [--json]     what the app's last upgrade did, or is doing

Everything lives in ~/Library/Application Support/oomph/upgrade.noindex (OOMPH_UPGRADE_DIR
moves it; `.noindex` keeps Spotlight out): src/ is a clone with the full history, so
`git describe` versions and the whole changelog are available; staging/ the build being
prepared; previous/ the app the last upgrade replaced; upgrade.json what the app's upgrade is
doing. A release is a commit on main with a `v*` tag; a commit after it (docs go straight onto
main) is not offered. Versions come from `git describe` over `v*` tags (tools/version.sh).
Building runs the release's own build-app.sh when it declares the contract this upgrader knows
(OOMPH_UPGRADE_CONTRACT), then checks the result before anything is replaced: the signature
verifies, it was built from the release, and its executable answers `--version --json` with
that commit. The menu-bar app swaps it in, starts it and stays until the new copy says it is
up; if it doesn't, the app puts itself back. Nothing here needs root; the logger update after
an upgrade is the app's existing Update step. OOMPH_REPO overrides the repository URL (tests
use a local one).
"""
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import time

import oomph

REPO = os.environ.get("OOMPH_REPO", "https://github.com/kleinzeug/oomph.git")
# the path table's state folder; `.noindex`: Spotlight stays out, so no staged or replaced copy is found
BASE = os.environ.get("OOMPH_UPGRADE_DIR") or os.path.join(oomph.STATE_DIR, "upgrade.noindex")
SRC = os.path.join(BASE, "src")
STAGING = os.path.join(BASE, "staging")
PREVIOUS = os.path.join(BASE, "previous")
STATUS = os.path.join(BASE, "upgrade.json")    # written by the app: what its upgrade is doing
REQUEST = os.path.join(BASE, "request.json")   # written by `upgrade install`: the app picks it up
# The build-app.sh interface this upgrader relies on (its OOMPH_UPGRADE_CONTRACT line, build-app.sh's
# CONTRACT comment): it builds DEST/oomph.app, honours OOMPH_NO_KILL and CODESIGN_IDENTITY, prints `==> `
# steps, and the app it builds answers `--version --json` without starting and takes `--after-upgrade
# --watchdog PID`, reporting `launched` in upgrade.json. Without the line a tree's app may not know
# --version: it would start as the real app (and close the running one) when verify() asks it, so such a
# tree is never built. Changing any of that means a new number, which older upgraders refuse to build.
CONTRACT = 1
LSREGISTER = ("/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework"
              "/Support/lsregister")
INSTALL_NOTE = "local.oomph.upgrade.install"   # the distributed notification `upgrade install` posts
FINAL = ("launched", "failed", "up_to_date", "cancelled")


class UpgradeError(Exception):
    pass


def _run(cmd, cwd=None, timeout=120, check=True):
    try:
        r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout,
                           env=dict(os.environ, GIT_TERMINAL_PROMPT="0"))
    except subprocess.TimeoutExpired:
        raise UpgradeError("%s timed out" % cmd[0])
    if check and r.returncode != 0:
        raise UpgradeError((r.stderr or r.stdout).strip().splitlines()[-1] if (r.stderr or r.stdout).strip()
                           else "%s failed (%d)" % (" ".join(cmd[:3]), r.returncode))
    return r.stdout.strip()


def _read_json(path):
    try:
        with open(path) as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_json(path, d):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".tmp-", suffix=".json")
    with os.fdopen(fd, "w") as f:
        json.dump(d, f)
    os.replace(tmp, path)


# ------------------------------------------------------------------ the folder
def unregister(app):
    """Take a bundle out of LaunchServices: a staged or replaced copy must not be what Open With or
    `open -b local.oomph.menubar` find."""
    if app and os.path.exists(LSREGISTER):
        try:
            subprocess.run([LSREGISTER, "-u", app], capture_output=True, timeout=30)
        except (OSError, subprocess.SubprocessError):
            pass


def migrate(old=None, base=None):
    """Once: 1.5–1.16.6's folders beside the app's other state (src, staging, previous.app) move into
    upgrade.noindex, and the bundles in them leave LaunchServices. Returns what it moved."""
    old = old or oomph.STATE_DIR
    base = base or BASE
    moved = []
    src, prev = os.path.join(old, "src"), os.path.join(old, "previous.app")
    if os.path.isdir(os.path.join(src, ".git")):
        dest = os.path.join(base, "src")
        if os.path.lexists(dest):
            shutil.rmtree(src, ignore_errors=True)
        else:
            os.makedirs(base, exist_ok=True)
            os.rename(src, dest)
            moved.append(dest)
    if os.path.isdir(prev):
        unregister(prev)
        dest = os.path.join(base, "previous", oomph.CMD + ".app")
        if os.path.lexists(dest):
            shutil.rmtree(prev, ignore_errors=True)
        else:
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            os.rename(prev, dest)
            unregister(dest)
            moved.append(dest)
    st = os.path.join(old, "staging")
    if os.path.isdir(st):
        for name in os.listdir(st):
            if name.endswith(".app"):
                unregister(os.path.join(st, name))
        shutil.rmtree(st, ignore_errors=True)
    return moved


# ------------------------------------------------------------------ tools
def tools():
    """What a build needs. Checked through xcode-select/xcrun first: running /usr/bin/git or
    swiftc without the Command Line Tools would pop Apple's install dialog."""
    found, missing = {}, []
    devdir = _run(["/usr/bin/xcode-select", "-p"], check=False, timeout=10)
    if not devdir or not os.path.isdir(devdir):
        return {"ok": False, "missing": ["Xcode Command Line Tools"], "hint": "xcode-select --install"}
    for name in ("git", "swiftc"):
        p = _run(["/usr/bin/xcrun", "--find", name], check=False, timeout=20)
        (found.__setitem__(name, p) if p and os.path.exists(p) else missing.append(name))
    sdk = _run(["/usr/bin/xcrun", "--show-sdk-path"], check=False, timeout=20)
    if sdk and os.path.isdir(os.path.join(sdk, "System/Library/Frameworks/SwiftUI.framework")):
        found["sdk"] = sdk
    else:
        missing.append("macOS SDK with SwiftUI")
    for name, path in (("codesign", "/usr/bin/codesign"), ("plutil", "/usr/bin/plutil")):
        (found.__setitem__(name, path) if os.path.exists(path) else missing.append(name))
    return {"ok": not missing, "found": found, "missing": missing,
            "hint": "" if not missing else "xcode-select --install"}


def git(*args, timeout=120, check=True):
    return _run(["/usr/bin/xcrun", "git", "-C", SRC] + list(args), timeout=timeout, check=check)


# ------------------------------------------------------------------ versions
def parse_version(v):
    """'1.5.0-3-gabc1234-dirty' -> (1, 5, 0, 3); unknown -> (0, 0, 0, 0)."""
    m = re.match(r"(\d+)\.(\d+)\.(\d+)(?:-(\d+)-g[0-9a-f]+)?", v or "")
    return tuple(int(x) for x in m.groups(default="0")) if m else (0, 0, 0, 0)


def describe(rev):
    return oomph.version_of_describe(git("describe", "--tags", "--match", "v*", "--always", "--first-parent", rev,
                                         check=False))


def sync():
    """Clone (full history: versions and changelog need it) or fetch; returns origin/main's commit."""
    os.makedirs(BASE, exist_ok=True)
    if not os.path.isdir(os.path.join(SRC, ".git")):
        shutil.rmtree(SRC, ignore_errors=True)
        _run(["/usr/bin/xcrun", "git", "clone", "--quiet", "--no-checkout", REPO, SRC], timeout=300)
    else:
        git("remote", "set-url", "origin", REPO)
        # --force: history may be rewritten upstream (tags and main alike)
        git("fetch", "--quiet", "--force", "--tags", "--prune", "--prune-tags", "origin",
            "+refs/heads/main:refs/remotes/origin/main", timeout=300)
    return git("rev-parse", "origin/main")


def release(head):
    """The newest release on main: the latest first-parent commit of `head` with a `v*` tag, so that a
    commit after it (docs go straight onto main) is never offered; `head` itself where main has no tag."""
    tag = git("describe", "--tags", "--match", "v*", "--abbrev=0", "--first-parent", head, check=False)
    return git("rev-parse", tag + "^{commit}") if tag else head


def _releases_between(a, b):
    """How many releases (tagged first-parent commits) lie after `a` up to `b`."""
    out = git("log", "--first-parent", "--decorate-refs=refs/tags/v*", "--format=%D", "%s..%s" % (a, b), check=False)
    return sum(1 for ln in out.splitlines() if "tag: v" in ln)


def _known(commit):
    """Is this commit in the clone (it isn't after a rewrite of main, or for a foreign build)?"""
    return bool(commit) and subprocess.run(["/usr/bin/xcrun", "git", "-C", SRC, "cat-file", "-e", commit + "^{commit}"],
                                           capture_output=True).returncode == 0


def _is_ancestor(a, b):
    return subprocess.run(["/usr/bin/xcrun", "git", "-C", SRC, "merge-base", "--is-ancestor", a, b],
                          capture_output=True).returncode == 0


def check(current=None, commit=None):
    current = current or oomph.VERSION
    commit = commit if commit is not None else oomph.COMMIT
    head = release(sync())
    available = describe(head)
    if commit and head.startswith(commit[:12]):
        newer, behind = False, 0
    elif commit and _known(commit) and _is_ancestor(commit, head):
        newer, behind = True, _releases_between(commit, head)
    elif commit and _known(commit) and _is_ancestor(head, commit):
        newer, behind = False, 0  # this build is ahead of main (a local build)
    else:  # unknown or rewritten history: compare the version numbers
        newer, behind = parse_version(available) > parse_version(current), None
    return {"current": current, "current_commit": commit, "available": available, "commit": head,
            "newer": newer, "behind": behind, "checked": time.time()}


def log(limit=60, commit=None):
    """The releases on main (its first-parent commits with a `v*` tag), newest first, with their versions."""
    commit = commit if commit is not None else oomph.COMMIT
    main = git("rev-parse", "origin/main")
    head = release(main)
    tagged = head != main or bool(git("tag", "--points-at", head, "--list", "v*", check=False))
    by_commit = bool(commit) and _known(commit) and _is_ancestor(commit, head)
    new = set(git("rev-list", "--first-parent", "%s..%s" % (commit, head)).split()) if by_commit else set()
    cur = parse_version(oomph.VERSION)
    raw = git("log", "--first-parent", "-n", str(limit), "--format=%H%x1f%aI%x1f%s%x1f%b%x1e", head)
    recs = [(r.strip("\n").split("\x1f") + ["", "", "", ""])[:4] for r in raw.split("\x1e") if r.strip("\n")]
    # one describe for every entry (it prints a line per revision, in order): one per entry was 60 children
    # behind the changelog's spinner (AI-UPGRADE-4)
    how = ("describe", "--tags", "--match", "v*", "--always", "--first-parent")
    vs = git(*how, *[x[0] for x in recs], check=False).splitlines() if recs else []
    if len(vs) != len(recs):    # (one failed: each on its own, as before)
        vs = [git(*how, x[0], check=False) for x in recs]
    out = []
    for (sha, date, subject, body), d in zip(recs, vs):
        v = oomph.version_of_describe(d.strip())
        if tagged and not re.fullmatch(r"\d+\.\d+\.\d+", v):
            continue  # a commit between releases (docs): not a release of its own
        if by_commit:
            status = "new" if sha in new else ("installed" if sha == commit else "older")
        else:
            status = "new" if parse_version(v) > cur else "older"
        body = "\n".join(ln for ln in body.strip().splitlines() if not ln.startswith("Co-Authored-By:")).strip()
        out.append({"commit": sha, "version": v, "date": date, "subject": subject, "body": body, "status": status})
    return out


def emit(**kw):
    print(json.dumps(kw), flush=True)


# ------------------------------------------------------------------ build and check
def contract(script):
    """The OOMPH_UPGRADE_CONTRACT a build-app.sh declares; 0 when it declares none."""
    try:
        with open(script) as f:
            m = re.search(r"^OOMPH_UPGRADE_CONTRACT=(\d+)", f.read(), re.M)
    except OSError:
        return 0
    return int(m.group(1)) if m else 0


def check_contract(script):
    c = contract(script)
    if c == CONTRACT:
        return
    if c < CONTRACT:
        raise UpgradeError("this version can't be built by the upgrader: its build-app.sh doesn't say how. "
                           "Build it by hand: git pull, then ./build-app.sh")
    raise UpgradeError("this version needs a newer upgrader than this %s has. Build it by hand: git pull, "
                       "then ./build-app.sh" % oomph.BRAND)


def _plist(app, key):
    return _run(["/usr/bin/plutil", "-extract", key, "raw", "-o", "-", os.path.join(app, "Contents", "Info.plist")],
                check=False, timeout=20)


def verify(app, commit):
    """The staged app is whole before anything is replaced: its signature verifies, it was built
    from `commit`, and its executable starts far enough to say so (`--version --json`, 10 s)."""
    exe = os.path.join(app, "Contents", "MacOS", oomph.CMD)
    if not os.path.isfile(exe):
        raise UpgradeError("the build produced no app")
    r = subprocess.run(["/usr/bin/codesign", "--verify", "--deep", "--strict", app], capture_output=True, text=True,
                       timeout=120)
    if r.returncode != 0:
        raise UpgradeError("the new build's signature doesn't verify: %s"
                           % ((r.stderr.strip().splitlines() or ["codesign failed"])[-1]))
    built = _plist(app, "OOMPHCommit")
    if built != commit:
        raise UpgradeError("the new build says it was built from %s, not %s" % (built[:12] or "nothing", commit[:12]))
    try:
        r = subprocess.run([exe, "--version", "--json"], capture_output=True, text=True, timeout=10,
                           stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        raise UpgradeError("the new build didn't answer --version within 10 s")
    except OSError as e:
        raise UpgradeError("the new build doesn't start: %s" % e)
    try:
        said = json.loads((r.stdout.strip().splitlines() or ["{}"])[-1])
    except ValueError:
        said = {}
    if r.returncode != 0 or not isinstance(said, dict) or said.get("commit") != commit:
        raise UpgradeError("the new build doesn't start properly (--version: exit %d, %s)"
                           % (r.returncode, (r.stderr.strip() or r.stdout.strip() or "no output")[-200:]))
    return said


def build(out=STAGING):
    """Check out the newest release, run its build-app.sh into `out` and check the app it made;
    returns (app, version). CODESIGN_IDENTITY, when the app passes one, reaches build-app.sh."""
    emit(progress="Checking out the newest version")
    target = release(sync())
    git("checkout", "--quiet", "--force", "--detach", target)
    git("clean", "-q", "-f", "-f", "-d", "-x")
    script = os.path.join(SRC, "build-app.sh")
    check_contract(script)
    version = describe("HEAD")
    if os.path.isdir(out):
        for name in os.listdir(out):
            if name.endswith(".app"):
                unregister(os.path.join(out, name))
    shutil.rmtree(out, ignore_errors=True)
    os.makedirs(out, exist_ok=True)
    emit(progress="Building %s %s" % (oomph.BRAND, version), version=version, commit=target)
    p = subprocess.Popen(["/bin/bash", script, out], cwd=SRC,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                         env=dict(os.environ, OOMPH_NO_KILL="1"))
    tail = []
    for line in p.stdout:
        line = line.rstrip("\n")
        tail = (tail + [line])[-20:]
        if line.startswith("==> "):
            emit(progress=line[4:], line=line)
        else:
            emit(line=line)
    if p.wait() != 0:
        raise UpgradeError("the build failed:\n" + "\n".join(tail[-8:]))
    app = os.path.join(out, oomph.CMD + ".app")
    emit(progress="Checking the new build")
    verify(app, target)
    unregister(app)
    return app, version


# ------------------------------------------------------------------ install through the running app
def app_running():
    r = subprocess.run(["/usr/bin/pgrep", "-x", "-u", str(os.getuid()), oomph.CMD], capture_output=True, text=True)
    return [int(x) for x in r.stdout.split()] if r.returncode == 0 else []


def _post(name):
    """A distributed notification, which the app hears at once (osascript's bridge: no PyObjC here).
    Best effort: the app also looks for the request file every 10 s."""
    js = ("ObjC.import('Foundation'); $.NSDistributedNotificationCenter.defaultCenter"
          ".postNotificationNameObjectUserInfoDeliverImmediately($(%s), $(), $(), true)" % json.dumps(name))  # $(): nil
    try:
        subprocess.run(["/usr/bin/osascript", "-l", "JavaScript", "-e", js], capture_output=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        pass


def status():
    return _read_json(STATUS)


def _say(s):
    state = s.get("state", "")
    words = {"checking": "checking for a newer version", "up_to_date": "%s is up to date" % oomph.BRAND,
             "building": "building", "waiting": "waiting", "swapping": "replacing the app",
             "launching": "starting the new version", "launched": "the new version is running",
             "failed": "the upgrade didn't finish", "cancelled": "the upgrade was cancelled"}
    text = words.get(state, state)
    if s.get("progress") and state in ("building", "waiting"):
        text += ": " + s["progress"]
    if s.get("to") and state in ("launching", "launched"):
        text += " (%s)" % s["to"]
    if s.get("error"):
        text += ": " + s["error"]
    return text


def install(wait=False, force=False, timeout=2700, ack_timeout=25):
    """Hand an upgrade to the running app (it signs with its own certificate and swaps itself, which a
    command over ssh can't), and with `wait` follow upgrade.json until it ends. Returns an exit code."""
    if not app_running():
        print("%s isn't running here: open it, then try again." % oomph.BRAND, file=sys.stderr)
        return 1
    rid = secrets.token_hex(4)
    _write_json(REQUEST, {"id": rid, "t": time.time(), "force": bool(force)})
    _post(INSTALL_NOTE)
    if not wait:
        print("asked %s to upgrade itself (oomph upgrade status shows how it goes)" % oomph.BRAND)
        return 0
    start, last = time.time(), None
    while True:
        s = status()
        if s.get("request") == rid:
            line = _say(s)
            if line != last:
                print(line, flush=True)
                last = line
            if s.get("state") in FINAL:
                if s.get("state") == "launched" and s.get("logger_update"):
                    print("the logger update asks for an administrator password on this Mac's screen; "
                          "from here: sudo '%s/Contents/Resources/install.sh'" % s.get("app", "/Applications/oomph.app"))
                return 0 if s["state"] in ("launched", "up_to_date") else 1
        elif time.time() - start > ack_timeout:
            print("%s didn't pick up the request within %d s (one older than 1.16.7 ignores it: "
                  "upgrade from its popup instead)" % (oomph.BRAND, ack_timeout), file=sys.stderr)
            return 1
        if time.time() - start > timeout:
            print("still not done after %d minutes: oomph upgrade status" % (timeout // 60), file=sys.stderr)
            return 1
        time.sleep(0.5)


# ------------------------------------------------------------------ CLI
def cmd_upgrade(args):
    sub = args[0] if args else "check"
    js = "--json" in args
    if sys.platform != "darwin":  # this builds the Mac app; a Linux install is its checkout's (1.9.4)
        print("oomph upgrade builds the Mac app. On Linux, update the checkout you installed from: "
              "git pull, then linux/install.sh again.", file=sys.stderr)
        return 1
    try:
        if not os.environ.get("OOMPH_UPGRADE_DIR"):
            migrate()
        if sub == "tools":
            r = tools()
            print(json.dumps(r) if js else ("build tools: ok" if r["ok"] else "missing: %s — run %s"
                                             % (", ".join(r["missing"]), r["hint"])))
            return 0 if r["ok"] else 1
        if sub == "status":
            st = status()
            print(json.dumps(st) if js else (_say(st) if st else "no upgrade yet"))
            return 0
        if sub == "install":
            return install(wait="--wait" in args, force="--force" in args)
        t = tools()
        if not t["ok"]:
            raise UpgradeError("missing %s — run %s" % (", ".join(t["missing"]), t["hint"]))
        if sub == "check":
            r = check()
            if js:
                print(json.dumps(r))
            elif r["newer"]:
                print("%s %s is available (this is %s) — oomph upgrade log, then oomph upgrade install or the app"
                      % (oomph.BRAND, r["available"], r["current"]))
            else:
                print("%s %s is up to date" % (oomph.BRAND, r["current"]))
            return 0
        if sub == "log":
            entries = log()
            if js:
                print(json.dumps(entries))
            else:
                for e in entries:
                    print("%-22s %s  %s%s" % (e["version"], e["date"][:10], e["subject"],
                                              "  [new]" if e["status"] == "new" else
                                              "  [installed]" if e["status"] == "installed" else ""))
            return 0
        if sub == "build":
            out = args[args.index("--out") + 1] if "--out" in args else STAGING
            app, version = build(out)
            emit(done=app, version=version, commit=_plist(app, "OOMPHCommit"))
            return 0
        print(oomph.usage(__doc__))
        return 2
    except UpgradeError as e:
        if js or sub == "build":
            emit(error=str(e))
        else:
            print("oomph upgrade: %s" % e, file=sys.stderr)
        return 3
    except Exception as e:  # noqa: B902  any other failure reaches the app with its reason (AI-UPGRADE-2)
        if js or sub == "build":
            emit(error="%s: %s" % (type(e).__name__, e))
            return 1
        raise
