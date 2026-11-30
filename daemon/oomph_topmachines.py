"""`oomph top`'s machines (TOP-8, 1.16; 04 §3.7, §4.7): machines.json and the mirrors as the dashboard reads them,
the sync engine as its child (SyncChild), `remote add` as a run of its own (AddRun), and the worker thread that reads
every tab's files (Source). Its names are oomph_top's too."""
import collections
import json
import math
import os
import re
import subprocess
import threading
import time
import traceback

import oomph
import oomph_view as view
from oomph_topdata import (  # noqa: E402,F401  (TOP-8: what this part reads of it)
    CURRENT_CAP, Feed, _alive, _current, _pressure, file_sig, host_name, logger_silent, num_or, os_name)

# ------------------------------------------------------------------ machines (04 §3.7, §4.7)
FILE_CAPS = {"status.json": 64 << 10, "sync.json": 1 << 20, "machine.json": 64 << 10, "current.json": CURRENT_CAP}
BOOK_CAP = 4 << 20
FEED_KEEP_S = 60.0          # another machine's feed (its history) is kept this long after its tab was left
UNDO_S = 6.0
HIDE_S = 30.0               # a forget machines.json never shows (an event lost, the sync child gone): its tab back


def machines_module():
    """oomph_machines, the machines' pure helpers (MACHINES-5: this program reads the mirrors and never loads the sync
    engine or the wire), when it is installed beside this program: machine tabs exist only then."""
    try:
        import oomph_machines
        return oomph_machines
    except Exception:
        return None


def _json_in(d, name, cap, own=False):
    """A JSON file of a directory of this user's, read without following a link in the last step and
    bounded; None for anything else (with `own`, also when the directory is someone else's)."""
    try:
        fd = os.open(d, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except OSError:
        return None
    try:
        if own and os.fstat(fd).st_uid != os.geteuid():
            return None
        return oomph.loads_untrusted(oomph.read_bounded(name, cap, fd))
    except (OSError, ValueError):
        return None
    finally:
        os.close(fd)


def read_book(base, S):
    """machines.json as the dashboard reads it: only read, never written or created (04 §4.7: every
    change goes to the sync child). The entries oomph_sync trusts, each once."""
    v = _json_in(base, "machines.json", BOOK_CAP, own=True)
    out, seen = [], set()
    for e in (v.get("machines") if isinstance(v, dict) and isinstance(v.get("machines"), list) else []):
        ok = S.valid_entry(e)
        if ok and ok["mid"] not in seen:
            seen.add(ok["mid"])
            ok["forgetting"] = isinstance(e, dict) and e.get("state") == "forgetting"
            out.append(ok)
    return out


def cur_summary(c, now):
    """What a tab shows of a machine's current.json: pressure, when, its interval, whether its logger
    went silent, an open incident, free memory."""
    if not isinstance(c, dict) or not oomph._t(c.get("t")):
        return None
    d = c.get("daemon") if isinstance(c.get("daemon"), dict) else {}
    interval = num_or(d.get("interval"), 30) or 30
    inc = d.get("incident")
    return dict(pressure=_pressure(c), t=float(c["t"]), interval=interval, silent=logger_silent(c["t"], interval, now),
                incident=inc if isinstance(inc, str) and inc else None)


class Machines:
    """The tabs' facts, for the worker: machines.json (its pinned entries are tabs, after this machine,
    at most twelve; the rest are Recents) and each tab's status.json, sync.json, machine.json and
    current.json, each read again only when its identity changed."""

    def __init__(self, base, S):
        self.base, self.S = base, S
        self.entries, self.sigs, self.files = [], {}, {}
        self.opened = {}            # mid → (when this run opened it, whether its link was live then)
        self.hidden = {}            # mid → when forgotten here: no tab while machines.json still lists it (and no longer)
        self.hidden_lock = threading.Lock()     # the loop hides and unhides, the worker reads and expires
        self.alive = {}

    def _sig(self, path):
        return file_sig(path)

    def hide(self, mid, at=None):
        """A forget sent from here: no tab for it until machines.json says so or HIDE_S passed without it."""
        with self.hidden_lock:
            self.hidden[mid] = time.monotonic() if at is None else at

    def unhide(self, mid):
        """The forget failed: its tab again (it is still in machines.json)."""
        with self.hidden_lock:
            self.hidden.pop(mid, None)

    def is_hidden(self, mid):
        with self.hidden_lock:
            return mid in self.hidden

    def tabs(self):
        """The pinned entries in their order, without the ones being forgotten."""
        with self.hidden_lock:
            hidden = set(self.hidden)
        pinned = [e for e in self.entries if e["pinned"] and not e.get("forgetting") and e["mid"] not in hidden]
        return sorted(pinned, key=lambda e: (num_or(e.get("order"), 0), num_or(e.get("added"), 0)))[:view.MAX_TABS]

    def refresh(self, wall):
        changed = False
        sig = self._sig(os.path.join(self.base, "machines.json"))
        if sig != self.sigs.get("book", 0):
            self.sigs["book"] = sig
            self.entries = read_book(self.base, self.S) if sig else []
            ids = {e["mid"] for e in self.entries}
            with self.hidden_lock:
                for k in [k for k in self.hidden if k not in ids]:
                    del self.hidden[k]      # gone: added again, it is a tab again
            changed = True
        with self.hidden_lock:
            late = [e["mid"] for e in self.entries if not e.get("forgetting") and
                    time.monotonic() - self.hidden.get(e["mid"], math.inf) > HIDE_S]
            for mid in late:            # the forget never showed in machines.json: it was not done
                self.hidden.pop(mid, None)
                changed = True
        mids = {e["mid"] for e in self.tabs()}
        for k in [k for k in self.files if k[0] not in mids]:
            del self.files[k]
            self.sigs.pop(k, None)
        for mid in mids:
            d = os.path.join(self.base, mid)
            for name, sub in (("status.json", ""), ("sync.json", ""), ("machine.json", ""), ("current.json", "log")):
                path = os.path.join(d, sub, name)
                sig = self._sig(path)
                if sig != self.sigs.get((mid, name), 0):
                    self.sigs[(mid, name)] = sig
                    self.files[(mid, name)] = _json_in(os.path.dirname(path), name, FILE_CAPS[name]) if sig else None
                    changed = True
            st = self.files.get((mid, "status.json"))
            pid = st.get("pid") if isinstance(st, dict) else None
            alive = isinstance(pid, int) and not isinstance(pid, bool) and 0 < pid < 1 << 31 and _alive(pid)
            if self.alive.get(mid) != alive:
                self.alive[mid] = alive
                changed = True
            if mid not in self.opened:
                self.opened[mid] = (wall, self.was_live(mid, wall))
        return changed

    def cli_name(self, e):
        """What a hint tells `oomph --machine` for this machine: its label where that is a plain word the
        command finds this machine by (Book.find's order), else its mirror id."""
        lab = self.S.label(e)
        ok = isinstance(lab, str) and len(lab) <= 32 and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", lab) and \
            not self.S.MID.fullmatch(lab)
        hit = next((x for keys in (("mid", "id"), ("label",), ("name",), ("host",)) for x in self.entries
                    if any(x.get(k) == lab for k in keys)), None) if ok else None
        return lab if hit is not None and hit["mid"] == e["mid"] else e["mid"]

    def was_live(self, mid, wall):
        """01 §3.6: what status.json says the link was when this opening began."""
        st = self.files.get((mid, "status.json"))
        if not isinstance(st, dict):
            return False
        if st.get("state") == "idle":
            return st.get("was") == "live"
        upd = num_or(st.get("updated"), None)
        return st.get("state") in ("live", "catching_up") and upd is not None and wall - upd < view.LIVE_FRESH_S

    def reopen(self, wall):
        """A new opening of every tab (the sync child started again: at start, after a resume)."""
        self.opened = {e["mid"]: (wall, self.was_live(e["mid"], wall)) for e in self.tabs()}

    def tab(self, e, wall):
        S, mid = self.S, e["mid"]
        f = lambda n: self.files.get((mid, n)) if isinstance(self.files.get((mid, n)), dict) else {}
        st, sy, mj = f("status.json"), f("sync.json"), f("machine.json")
        off = num_or(sy.get("offset_s"), 0.0)
        off = off if abs(off) < 366 * 86400 else 0.0
        have = [s_ for s_ in (sy.get("have") or []) if S.span(s_)] if isinstance(sy.get("have"), list) else []
        gone = [s_ for s_ in (sy.get("gone") or []) if S.span(s_)] if isinstance(sy.get("gone"), list) else []
        system = mj.get("os_version") if isinstance(mj.get("os_version"), str) else e.get("os_version")
        if not system and (mj.get("os") or e.get("os")) == "linux":
            system = "Linux"
        version = mj.get("version") if isinstance(mj.get("version"), str) else e.get("version")
        return dict(mid=mid, local=False, label=S.label(e), cli=self.cli_name(e), addr=S.show_target(e),
                    transport=e["transport"],
                    status=st, pid_alive=self.alive.get(mid, False), cur=cur_summary(f("current.json"), wall + off),
                    sync=dict(offset_s=off, synced=sy.get("synced") if isinstance(sy.get("synced"), dict) else {},
                              have=[tuple(x) for x in have], gone=[tuple(x) for x in gone],
                              oldest=num_or(sy.get("oldest") if sy.get("oldest") is not None else mj.get("oldest"), None)),
                    known=have[-1][1] if have else None, opened=self.opened.get(mid),
                    version=net_clean(version, 24), system=net_clean(system, 24), os=e.get("os"))


def net_clean(x, n):
    return view.fit(x, n) if isinstance(x, str) and x else None


class SyncChild:
    """This dashboard's one child for remote machines: `oomph remote sync --json` (04 §4.7, 01 §4.3).
    It is the engine or a follower, by 01's engine.lock; the dashboard does not need to know which.
    Commands go down its stdin, one JSON object a line; its events come back on stdout and only
    wake the worker (what is drawn comes from the files). Its own session: a ctrl-z here never
    reaches it, so a suspend closes its stdin first (quit), and a resume starts a new one."""

    def __init__(self, argv, wake=None):
        self.argv, self.p, self.attempt, self.next_at = argv, None, 0, 0.0
        self.started = None
        self.backoff = machines_module().BACKOFF   # (oomph remote sync's own: one schedule, MACHINES-5)
        self.wake = wake or (lambda failed: None)
        self.failed = collections.deque(maxlen=8)

    def running(self):
        return self.p is not None and self.p.poll() is None

    def start(self, nowm):
        try:
            self.p = subprocess.Popen(self.argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                      stderr=subprocess.DEVNULL, start_new_session=True, close_fds=True)
        except OSError:
            self.p = None
            self.attempt += 1
            self.next_at = nowm + self.backoff[min(self.attempt, len(self.backoff) - 1)]
            return False
        threading.Thread(target=self._read, args=(self.p.stdout,), daemon=True).start()
        self.started = nowm
        return True

    def _read(self, f):
        """The child's events, on a thread of their own and never on the terminal's: that loop waits
        on a terminal that stopped reading, and a child that is the engine must not be left on a full
        pipe while it holds engine.lock (every viewer would see its machines go stale). Every event
        wakes the worker; a `failed` one is kept for a note (the last 8). At most 1 MB is kept
        between lines. The thread owns the pipe: it closes it at the end of the child's output."""
        buf = b""
        try:
            fd = f.fileno()
            while True:
                b = os.read(fd, 65536)
                if not b:
                    break
                buf += b
                if len(buf) > 1 << 20:
                    buf = b""
                failed = False
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    ev = oomph.loads_untrusted(line) if len(line) < 64 << 10 else None
                    if isinstance(ev, dict) and ev.get("ev") == "failed":
                        self.failed.append(ev)
                        failed = True
                self.wake(failed)
        except (OSError, ValueError):
            pass
        finally:
            try:
                f.close()
            except (OSError, ValueError):
                pass

    def send(self, obj):
        if not self.running():
            return False
        try:
            self.p.stdin.write((json.dumps(obj) + "\n").encode())
            self.p.stdin.flush()
            return True
        except (OSError, ValueError):
            return False

    def events(self):
        """The `failed` events the reader kept since the last call."""
        out = []
        while self.failed:
            try:
                out.append(self.failed.popleft())
            except IndexError:
                break
        return out

    def reap(self, nowm):
        """True when the child ended (then it is started again after a backoff: 1, 2, 4 … 60 s)."""
        if self.p is None or self.p.poll() is None:
            return False
        lasted = self.started is not None and nowm - self.started >= 30
        self.close()
        self.attempt = 0 if lasted else self.attempt + 1
        self.next_at = nowm + self.backoff[min(max(self.attempt - 1, 0), len(self.backoff) - 1)]
        return True

    def quit(self):
        """01's quit: the end of its input. It closes its connections, writes their status as idle and
        exits by itself; nothing waits for that here."""
        if self.p is not None:
            try:
                self.p.stdin.close()
            except (OSError, ValueError):
                pass
        self.close(wait=False)

    def close(self, wait=True):
        """Its input closed (its output is the reader's, which ends with it)."""
        p, self.p = self.p, None
        if p is None:
            return
        try:
            p.stdin.close()
        except (OSError, ValueError):
            pass
        if wait:
            try:
                p.wait(0.2)
            except subprocess.TimeoutExpired:
                pass


class AddRun:
    """One `oomph remote add TARGET --json --no-mirror --ask`, as the app runs it: it reaches the
    machine and pairs with the code (on stdin, never in an argument other users could read) bound to
    the key the code step showed (--fp). The identity question comes as a line and is answered on
    stdin. Its own session, no terminal."""

    def __init__(self, argv, code=None):
        self.p = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                  start_new_session=True, close_fds=True)
        os.set_blocking(self.p.stdout.fileno(), False)
        self.buf, self.result, self.ask, self.eof = b"", None, None, False
        if code is not None:
            self.answer(code)

    def fileno(self):
        return self.p.stdout.fileno() if not self.eof else None

    def answer(self, line):
        try:
            self.p.stdin.write((line + "\n").encode())
            self.p.stdin.flush()
        except (OSError, ValueError):
            pass

    def pump(self):
        """Read what came; True when something changed (an ask, the answer, the end)."""
        got = False
        try:
            while True:
                b = self.p.stdout.read(65536)
                if b is None:
                    break
                if not b:
                    self.eof = got = True
                    break
                self.buf += b
                if len(self.buf) > 1 << 20:
                    self.buf = b""
        except (OSError, ValueError, TypeError):
            self.eof = got = True
        while b"\n" in self.buf:
            line, self.buf = self.buf.split(b"\n", 1)
            o = oomph.loads_untrusted(line) if len(line) < 64 << 10 else None
            if isinstance(o, dict) and o.get("ev") == "ask":
                self.ask, got = o, True
            elif isinstance(o, dict):
                self.result, got = o, True
        return got

    def done(self):
        return self.eof and self.p.poll() is not None

    def cancel(self):
        try:
            self.p.kill()
        except OSError:
            pass
        for s in (self.p.stdin, self.p.stdout):
            try:
                s.close()
            except (OSError, ValueError):
                pass
        try:
            self.p.wait(1)
        except subprocess.TimeoutExpired:
            pass


def local_tab(model=None, cur=None):
    """This machine's tab: from its model while it is the one shown, else from the worker's summary of
    its current.json."""
    if model is not None and model.get("cur"):
        cur = dict(pressure=model["cur"]["pressure"], t=model["now"], interval=model.get("interval") or 30,
                   silent=model.get("logger") != "ok", incident=any(i["open"] for i in model["incidents"]) or None)
    return dict(mid="local", local=True, label=host_name(), addr="this machine", transport=None, cur=cur,
                version=oomph.VERSION, system=os_name(), known=None)


def with_tabs(model, wall=None):
    """A model of this machine as the dashboard draws it when no other machine is a tab: its own tab
    and the + (what tests compare the program's frame with)."""
    return dict(model, tabs=[local_tab(model)], sel=0, tab_mid="local", wall=model["now"] if wall is None else wall,
                engine="on", book=[])


class Source(threading.Thread):
    """The worker: every read and parse, the thinning, the reservation merge, the live measurement
    when no logger runs. It never touches the terminal; it hands finished models to the loop
    (`post`). Once a second it steps the selected machine's Feed and, with machines, reads the tabs'
    facts; another tab's feed keeps what it read for a minute after that tab was left, then goes
    with its history (04 §4.6)."""

    def __init__(self, log_dir, post, clock=time.time, root=False, machines=None, res=False):
        threading.Thread.__init__(self, daemon=True)
        self.log_dir, self.post, self.clock, self.root, self.res = log_dir, post, clock, root, res
        self.span = "24h"
        self.wake, self.stop = threading.Event(), threading.Event()
        self.feeds = {"local": Feed(log_dir, root=root, res=res)}
        self.machines = machines
        self.mid = "local"
        self.engine = "on"
        self.local_sig, self.local_cur = 0, None
        self.posted = None
        self.error = None
        self.left = {}              # mid → when its tab was left (its feed is dropped FEED_KEEP_S later)

    def set_span(self, span):
        self.span = span
        self.wake.set()

    def select(self, mid):
        self.mid = mid
        self.wake.set()

    def run(self):
        while not self.stop.is_set():
            try:
                self.step()
                self.error = None
            except Exception:
                self.error = traceback.format_exc()
            self.wake.wait(1.0)
            self.wake.clear()

    def step(self):
        wall = self.clock()
        tabs_changed = False
        M = self.machines
        if M is not None:
            tabs_changed = M.refresh(wall)
            p = os.path.join(self.log_dir, "current.json")
            sig = file_sig(p)
            if sig != self.local_sig or (self.local_cur and not self.local_cur["silent"] and
                                         logger_silent(self.local_cur["t"], self.local_cur["interval"], wall)):
                self.local_sig, self.local_cur = sig, cur_summary(_current(self.log_dir), wall)
                tabs_changed = True
        tabs = M.tabs() if M is not None else []
        entry = next((e for e in tabs if e["mid"] == self.mid), None)
        mid = entry["mid"] if entry is not None else "local"
        if M is not None:           # another tab's history goes a minute after it was left (04 §4.6)
            nowm = time.monotonic()
            live = {e["mid"] for e in tabs}
            for m_ in [m_ for m_ in self.feeds if m_ != "local" and m_ != mid]:
                if m_ not in live or nowm - self.left.setdefault(m_, nowm) > FEED_KEEP_S:
                    del self.feeds[m_]
                    self.left.pop(m_, None)
            self.left.pop(mid, None)
        feed = self.feeds.get(mid)
        if feed is None:
            d = os.path.join(M.base, mid)
            feed = self.feeds[mid] = Feed(os.path.join(d, "log"), os.path.join(d, "ledger"), res=self.res)
        now = wall + (M.tab(entry, wall)["sync"]["offset_s"] if entry is not None else 0.0)
        changed = feed.step(now, self.span)
        if changed or tabs_changed or self.posted != mid:
            self.posted = mid
            self.post(self.model(now, wall, mid, tabs))

    def model(self, now, wall=None, mid="local", entries=None):
        """The selected machine's model, with the tabs when there are machines: those of `entries`, the
        step's own reading of M.tabs(), so the selected one is among them although the loop hid it
        (a forget) while this step read its history."""
        m = self.feeds[mid].model(now)
        M = self.machines
        if M is None:
            return m
        wall = now if wall is None else wall
        local = local_tab(m if mid == "local" else None, self.local_cur)
        tabs = [local] + [M.tab(e, wall) for e in (M.tabs() if entries is None else entries)]
        sel = next((i for i, t in enumerate(tabs) if t["mid"] == mid), 0)
        m.update(tabs=tabs, sel=sel, tab_mid=mid, wall=wall, engine=self.engine,
                 book=[dict(e) for e in M.entries if not e.get("forgetting") and not M.is_hidden(e["mid"])])
        if mid != "local":
            t = tabs[sel]
            m.update(remote=True, host=t["label"], os=t.get("system") or "", off_text=None,
                     incidents=[dict(i, report=None) for i in m["incidents"]])
            if m.get("logger") == "off":
                m["logger"] = "ok"
        return m
