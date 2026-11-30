"""`oomph top`: the dashboard in a terminal (roadmap 04-tui, step T1). Full screen and keyboard
driven: spans, the two lists and their cards, the panels a s e, help, themes, glyph sets, the size
ladder; `--once` prints one frame and exits; `--ssh host` runs it on another machine and stays
to restore this terminal when the link ends.

This half reads (the logger's files; the ledger through oomph.py's bounded readers, as nobody or
the sudo user when run as root) and talks to the terminal: raw mode, the input decoder, the
writer, signals, a worker thread for everything that can take long. Everything it draws comes
from the pure oomph_view.render. It reads only, and writes one settings file (top.json) in the
user's own state folder, never as root.

Since 1.16 (TOP-8) it is four modules, whose names are all this one's: oomph_topdata (the reading and
the model), oomph_topmachines (the machines, the sync child, the worker thread), oomph_topterm (the
terminal and --ssh) and this one (the keys, the dialogs, the loop, settings, the programs). A test that
replaces a name replaces it in the module that reads it.
"""
import base64
import collections
import errno
import fcntl
import json
import os
import queue
import re
import select
import signal
import subprocess
import sys
import time
import traceback

import oomph
import oomph_view as view

view.BRAND = oomph.BRAND

from oomph_topdata import (  # noqa: E402,F401  (TOP-8: its names are this module's too)
    ALARMING, CHART_EVENTS, CURRENT_CAP, DAY_CAP, Day, EVENTS_CAP, Feed, History, INCIDENTS_SHOWN, INCIDENT_CAP,
    INCIDENT_ID, LINE_MAX, LIVE_KEEP, LIVE_S, PRESSURE_WORD, RES_CODE, RES_DEFAULT, ROOT_LEDGER_S, VOLUME_WORD, _LIVE_MACHINE,
    _RES_IX, _alive, _card_summary, _count, _current, _day_files, _f32, _incident, _lines, _list, _loads,
    _no_constant, _open_day, _pick, _pieces, _point, _pressure, _read, _read_day, _tail_lines, _vol_name, _word, at,
    chart_event, event_text, file_sig, gaps_cols, host_name, incident_of, install_hint, kill_text, ledger_figures,
    linux_facts, live_machine, load_events, load_incidents, load_model, load_points, load_reservations,
    logger_silent, logger_state, mirror_reservations, multires_cols, num_or, os_name, readings, res_agg_cols,
    res_point, res_row, res_view, resource_facts)
from oomph_topmachines import (  # noqa: E402,F401  (TOP-8: its names are this module's too)
    AddRun, BOOK_CAP, FEED_KEEP_S, FILE_CAPS, HIDE_S, Machines, Source, SyncChild, UNDO_S, _json_in, cur_summary,
    local_tab, machines_module, net_clean, read_book, with_tabs)
from oomph_topterm import (  # noqa: E402,F401  (TOP-8: its names are this module's too)
    CELLS_TERMINALS, CSI_KEYS, CTRL, Decoder, ENTER, ESC, Gone, LEAVE, Leave, MODS, NEEDS, NOT_INSTALLED,
    PASTE_WAIT, PROBE_GLYPH, PROBE_REST, SS3_KEYS, SSH_LEAVE, SSH_TARGET, TILDE, TOO_OLD, Term, detect_color,
    detect_glyphs, detect_theme, far_glyphs, not_installed_text, probe_quick, run_ssh, ssh_command, ssh_target_ok)
CHOICES = {"--color": ("auto", "truecolor", "256", "16", "never"), "--theme": ("auto", "dark", "light"),
           "--glyphs": ("auto", "unicode", "cells", "ascii", "cp437")}
USAGE = ("usage: oomph top [--span inf|24h|6h|1h] [--color auto|truecolor|256|16|never] [--theme auto|dark|light]\n"
         "                 [--glyphs auto|unicode|cells|ascii|cp437] [--bell | --no-bell] [--mouse | --no-mouse] [--no-probe]\n"
         "                 [--machine NAME] [--no-connect] [--ssh [USER@]HOST [--ssh-port N]]\n"
         "                 [--once [--size COLSxROWS] [--format text|ansi|golden] [--now UNIXTIME]]")


# ------------------------------------------------------------------ settings and who we are
def state_dir(euid=None):
    """The per-user state folder, from the password database (never $HOME: `sudo -u other` keeps
    HOME on macOS). OOMPH_STATE_DIR wins, as everywhere in oomph."""
    if os.environ.get("OOMPH_STATE_DIR"):
        return os.environ["OOMPH_STATE_DIR"]
    import pwd
    try:
        home = pwd.getpwuid(os.geteuid() if euid is None else euid).pw_dir
    except KeyError:
        return None
    if sys.platform == "darwin":
        return os.path.join(home, "Library", "Application Support", oomph.CMD)
    x = os.environ.get("XDG_STATE_HOME") or ""
    return os.path.join(x if os.path.isabs(x) else os.path.join(home, ".local", "state"), oomph.CMD)


def readonly_reason(sdir, euid=None, home=None):
    """Why this run is a pure viewer, or None (04 §4.10): run as root, or the settings folder (or,
    while it does not exist, its nearest existing ancestor up to the home folder: a fresh Linux
    account has no ~/.local/state, and save_settings creates it) belongs to someone else."""
    euid = os.geteuid() if euid is None else euid
    if euid == 0:
        return "Running as root: read-only, settings not saved"
    if not sdir:
        return "Read-only: no settings folder for this user"
    if home is None:
        import pwd
        try:
            home = pwd.getpwuid(euid).pw_dir
        except KeyError:
            home = None
    d = os.path.abspath(sdir)
    while True:
        try:
            st = os.stat(d)
        except FileNotFoundError:
            up = os.path.dirname(d)
            if up == d or (home and d == os.path.abspath(home)):
                return "Read-only: no settings folder for this user"
            d = up
            continue
        except OSError:
            return "Read-only: can't look at the settings folder"
        return None if st.st_uid == euid else "Read-only: the settings folder is not this user's"


def config_path(sdir):
    return os.environ.get("OOMPH_TOP_CONFIG") or (os.path.join(sdir, "top.json") if sdir else None)


def load_settings(path):
    """top.json: where the last run left off and what was chosen; damaged or missing → defaults."""
    if not path:
        return {}
    d = oomph.read_bounded(path, 64 << 10)
    v = oomph.loads_untrusted(d) if d else None
    return v if isinstance(v, dict) else {}


def save_settings(path, settings):
    """Into the user's own state folder (created 700 if missing) by a new file and a rename; 600."""
    import tempfile
    d = os.path.dirname(path)
    os.makedirs(d, mode=0o700, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".top-", suffix=".json")
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(settings, f, sort_keys=True)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def write_crash(sdir, text):
    """The last crash's traceback beside top.json (never in a shared temp folder, never as root)."""
    if not sdir:
        return
    p = os.path.join(sdir, "top-crash.log")
    try:
        os.makedirs(sdir, mode=0o700, exist_ok=True)
        try:
            os.unlink(p)
        except FileNotFoundError:
            pass
        fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(text)
    except OSError:
        pass


# ------------------------------------------------------------------ the loop
NAV = ("up", "down", "pgup", "pgdn", "home", "end")
KEY_ALIASES = {"j": "down", "k": "up", "f1": "?", " ": "space"}   # the decoder gives a printable key as itself
SPAN_WORDS = {"inf": "14 days", "24h": "24 h", "6h": "6 h", "1h": "1 h"}
MACHINE_DIALOGS = ("connect", "pair", "ssh", "ask", "name", "rename", "forget", "attention", "list")
TEXT_DIALOGS = ("connect", "pair", "name", "rename", "list")
REPORT_LAST = {"inf": "14d", "24h": "24h", "6h": "6h", "1h": "1h"}


def _clip_tool():
    """A clipboard tool where the user sits (an argument vector), or None: then OSC 52."""
    import shutil
    if sys.platform == "darwin":
        return ["/usr/bin/pbcopy"] if os.path.exists("/usr/bin/pbcopy") else None
    if os.environ.get("WAYLAND_DISPLAY") and shutil.which("wl-copy"):
        return [shutil.which("wl-copy")]
    if os.environ.get("DISPLAY"):
        for tool, a in (("xclip", ["-selection", "clipboard"]), ("xsel", ["-ib"])):
            if shutil.which(tool):
                return [shutil.which(tool)] + a
    return None


def detected_text(c, auto, size):
    """The help's last line: what is in use (04 §5.2: where to find the option for a glyph set)."""
    dot = "·" if c.glyphs != "ascii" else "-"
    return "detected: %s %s %s glyphs %s %s%s %s %dx%d" % (
        {"truecolor": "24-bit colour", "256": "256 colours", "16": "16 colours", "none": "no colour"}[c.color],
        dot, c.glyphs, dot, c.theme, " (auto)" if auto.get("theme") else "", dot, size[0], size[1])


# a child the dashboard started and still reads (copy, the connect and the remote's commands): its process, what it
# is, what it carries, and when a copy is given up (TOP-9: it was an anonymous 4-tuple)
Child = collections.namedtuple("Child", "p kind data deadline")


class App:
    """The full-screen dashboard (04 §4.9): one thread that answers keys and draws, and the worker
    (Source) that reads. A key redraws at once; data at most twice a second; the clock and the ages
    once a second while something on screen counts seconds, else every 10 s. No change writes
    nothing."""

    def __init__(self, term, caps, auto, span, log_dir, readonly=None, bell=False, fixed_now=None, probe=True,
                 note=None, mouse=False, machines=None, no_connect=False, start_mid="local", rv=None):
        self.term, self.caps, self.auto = term, caps, auto
        self.mouse = mouse
        self.rv = rv or dict(RES_DEFAULT)    # the resources' selection (res_view)
        self.ui = {"span": span}
        if readonly:
            self.ui["readonly"] = readonly
        self.readonly, self.bell, self.fixed_now = readonly, bell, fixed_now
        self.model, self.models = None, queue.Queue(maxsize=1)
        self.wake_r, self.wake_w = os.pipe()
        for fd in (self.wake_r, self.wake_w):
            fcntl.fcntl(fd, fcntl.F_SETFL, fcntl.fcntl(fd, fcntl.F_GETFL) | os.O_NONBLOCK)
        self.me = oomph.self_argv()
        self.src = Source(log_dir, self.post, clock=self.now, root=os.geteuid() == 0, machines=machines, res=True)
        self.src.span = span
        self.M = machines                    # None: no machine tabs (oomph_sync missing, root, read-only)
        self.S = machines.S if machines is not None else None
        self.src.engine = "off" if no_connect else "on"
        self.sync = SyncChild(self.remote_argv() + ["sync", "--json"], self.sync_woke) \
            if machines is not None and not no_connect else None
        self.add, self.add_from, self.undo, self.pending_select, self.watching = None, None, None, None, None
        self.queued = []                     # commands for the sync child while it is not running
        self.mid = start_mid if machines is not None else "local"
        self.src.mid = self.mid
        ssh = bool(os.environ.get("SSH_CONNECTION"))
        self.decoder = Decoder(self.on_event, esc_wait=0.15 if ssh else 0.05, mouse=lambda: self.mouse,
                               in_text=self.in_text)
        self.probe_until = (time.monotonic() + (0.5 if ssh else 0.15)) if probe else 0.0
        self.probe = probe
        self.full = self.dirty = True
        self.quit = False
        self.flags = set()
        self.resize_at = 0.0
        self.next_tick = 0.0
        self.note_until = 0.0
        self.pending = ""
        self.children = []
        self.open_ids, self.pressure, self.bell_at, self.first_model = set(), None, -1e9, True
        self.data_at = 0.0
        self.size = (80, 24)
        self.starting, self.pending_leave = False, None
        if note:
            self.note(note, "warntx", 10.0)

    # ---- time and the worker
    def now(self):
        return self.fixed_now if self.fixed_now is not None else time.time()

    def sync_woke(self, failed):
        """From the sync child's reader: the worker reads the files again; a failure wakes the loop
        too, for its note."""
        self.src.wake.set()
        if failed:
            try:
                os.write(self.wake_w, b"f")
            except OSError:
                pass

    def post(self, model):
        """From the worker: a finished model. Only the newest is kept: while the loop is held up (a
        terminal that stopped reading) models must not pile up."""
        try:
            self.models.get_nowait()
        except queue.Empty:
            pass
        try:
            self.models.put_nowait(model)
        except queue.Full:                  # (only the worker puts: cannot happen)
            pass
        try:
            os.write(self.wake_w, b"m")
        except OSError:
            pass

    def note(self, text, role="dim", secs=4.0):
        self.ui["note"] = (text, role)
        self.note_until = time.monotonic() + secs
        self.dirty = True

    # ---- signals
    def _flag(self, name):
        def h(signum, frame):
            self.flags.add(name)
        return h

    def install_signals(self):
        signal.signal(signal.SIGWINCH, self._flag("winch"))
        signal.signal(signal.SIGCONT, self._flag("cont"))
        signal.signal(signal.SIGTSTP, self._flag("tstp"))
        signal.signal(signal.SIGTERM, self._leave)
        signal.signal(signal.SIGHUP, self._leave)
        signal.set_wakeup_fd(self.wake_w)

    def _leave(self, signum, frame):
        """SIGTERM, SIGHUP: raise (even a blocked write unwinds), except while the worker thread is being
        started, which must not be torn in half: then right after."""
        signal.signal(signum, signal.SIG_DFL)       # a second one kills outright
        if self.starting:
            self.pending_leave = signum
            return
        raise Leave(signum)

    @staticmethod
    def _late(signum, frame):
        """SIGTERM, SIGHUP while leaving: no Leave, so the terminal's restore runs to its end (a blocked
        write is resumed), but a second one kills outright, as in _leave. A handler, not SIG_IGN: an
        ignored signal would stay ignored in any child started meanwhile, a handler resets at exec."""
        signal.signal(signum, signal.SIG_DFL)

    # ---- running
    def run(self):
        tb = None
        rc = 0
        try:
            self.install_signals()
            self.size = self.term.size()
            try:
                self.src.step()                      # the first frame needs today, the ledger, nothing else
            except (Leave, Gone):
                raise
            except Exception:
                if not self.readonly:                # the worker tries again; the frame says "reading…"
                    write_crash(state_dir(), traceback.format_exc())
            probe = ""
            if self.probe:
                probe = (PROBE_GLYPH if self.auto.get("glyphs") and self.caps.glyphs != "ascii" else "") + PROBE_REST
            self.term.enter(probe + self.mouse_modes())
            self.take_models()
            self.paint()
            self.starting = True
            self.src.start()
            self.starting = False
            if self.pending_leave:
                raise Leave(self.pending_leave)
            self.loop()
        except (Leave, Gone, KeyboardInterrupt):
            rc = 0
        except Exception:
            tb, rc = traceback.format_exc(), 1
        finally:
            for s in (signal.SIGTERM, signal.SIGHUP):         # leaving anyway: a first one doesn't interrupt the restore
                signal.signal(s, self._late)
            self.src.stop.set()
            self.src.wake.set()
            if self.sync is not None:            # quitting settles an undo, as closing the popup does
                self.sync.quit()
            if self.add is not None:
                self.add.cancel()
            try:
                self.term.restore()
            finally:
                try:
                    signal.set_wakeup_fd(-1)
                except (ValueError, OSError):
                    pass
                self.leave_children()
                for s in (signal.SIGTERM, signal.SIGHUP):     # no Leave outside this method
                    signal.signal(s, signal.SIG_DFL)
        if tb:
            sys.stderr.write(tb)
            if not self.readonly:
                write_crash(state_dir(), tb)
        return rc

    def loop(self):
        fd = self.term.fd_in
        while not self.quit:
            nowm = time.monotonic()
            due = [self.next_tick, self.resize_at if "resize" in self.flags else None,
                   self.note_until if self.ui.get("note") else None, self.decoder.next_timeout(),
                   nowm + (0.1 if any(c.deadline for c in self.children) else 0.5) if self.children else None,
                   self.data_at + 0.5 if not self.models.empty() else None]
            wait = max(0.0, min([d for d in due if d is not None]) - nowm)
            kids = [self.add.fileno()] if self.add is not None and self.add.fileno() is not None else []
            if self.sync is not None and not self.sync.running() and self.wants_sync():
                wait = min(wait, max(0.0, self.sync.next_at - nowm))
            try:
                r, _, _ = select.select([fd, self.wake_r] + kids, [], [],
                                        min(wait, 1.0 if self.add is not None or self.sync is not None and self.wants_sync()
                                            else 10.0))
            except InterruptedError:
                r = []
            nowm = time.monotonic()
            if self.wake_r in r:
                try:
                    while os.read(self.wake_r, 512):
                        pass
                except OSError:
                    pass
            if fd in r:
                try:
                    data = os.read(fd, 65536)
                except OSError as e:
                    if e.errno in (errno.EAGAIN, errno.EINTR):
                        data = None
                    else:
                        raise Gone()
                if data == b"":
                    raise Gone()                     # the terminal is gone: leave, writing nothing
                if data:
                    self.decoder.feed(data, nowm)
            self.decoder.tick(nowm)
            self.handle_flags(nowm)
            if self.M is not None:
                self.machines_tick(nowm)
            if not self.models.empty() and nowm >= self.data_at + 0.5:
                self.take_models()
                self.data_at = nowm
            self.reap(nowm)
            if self.ui.get("note") and nowm >= self.note_until:
                del self.ui["note"]
                self.dirty = True
            if nowm >= self.next_tick:
                self.dirty = True
            if self.dirty and not ("resize" in self.flags and nowm < self.resize_at) and not self.quit:
                if "resize" in self.flags:
                    self.flags.discard("resize")
                    self.size, self.full = self.term.size(), True
                self.paint()

    def handle_flags(self, nowm):
        f = self.flags
        if "winch" in f:
            f.discard("winch")
            f.add("resize")
            self.resize_at, self.dirty = nowm + 0.03, True
        if "tstp" in f:
            f.discard("tstp")
            self.suspend()
        if "cont" in f:
            f.discard("cont")
            if self.sync is not None and self.sync.running() is False and self.M is not None:
                self.M.reopen(self.now())
            self.term.enter(self.mouse_modes())      # a shell may have changed the modes while we were stopped
            self.size, self.full, self.dirty = self.term.size(), True, True

    def suspend(self):
        """ctrl-z: the terminal restored, then stopped the way a shell expects; `fg` repaints. Where no
        shell does job control the kernel discards the stop: the session's leader (what sshd starts for
        `ssh -t host oomph top` and for --ssh) is told so up front, without leaving the screen; any other
        stop that did not happen (no SIGCONT came) is told so after."""
        if os.getpgrp() == os.getsid(0):
            self.no_stop()
            return
        if self.sync is not None:       # suspended is not watching (04 §4.7): the lock is free for the app at once
            self.sync.quit()
            self.sync.next_at = 0.0
            self.watching = None
        self.term.restore()
        signal.signal(signal.SIGTSTP, signal.SIG_DFL)
        self.flags.discard("cont")
        os.kill(os.getpid(), signal.SIGTSTP)
        time.sleep(0.01)                            # (the SIGCONT handler of a stop that happened runs here)
        signal.signal(signal.SIGTSTP, self._flag("tstp"))
        stopped = "cont" in self.flags
        self.flags.discard("cont")
        if self.M is not None:
            self.M.reopen(self.now())
        self.term.enter(self.mouse_modes())
        self.size, self.full, self.dirty = self.term.size(), True, True
        if not stopped:
            self.no_stop()

    def no_stop(self):
        self.note("can't suspend; ssh's own: enter ~ ctrl-z" if os.environ.get("SSH_CONNECTION") else
                  "can't suspend here: no job control", "dim", 6.0)

    def take_models(self):
        m = None
        while True:
            try:
                m = self.models.get_nowait()
            except queue.Empty:
                break
        if m is None:
            return
        self.attention(m)
        self.model, self.dirty = m, True
        self.clamp()

    def clamp(self):
        """Selections stay inside lists that may have shrunk."""
        if not self.model:
            return
        seq = view.res_seq(self.at(self.now()))[0]
        for key, n in (("res_sel", len(seq)), ("inc_sel", len(self.model["incidents"]))):
            if key in self.ui:
                self.ui[key] = max(0, min(self.ui[key], n - 1))
        if self.ui.get("panel"):
            n = len(view.panel_items(self.model, self.ui["panel"]))
            self.ui["panel_sel"] = max(0, min(self.ui.get("panel_sel", 0), n - 1))

    def attention(self, m):
        """--bell: one BEL when an incident opens or pressure turns critical; at most once in 15 min."""
        open_ids = {i["id"] for i in m["incidents"] if i["open"]}
        pressure = (m.get("cur") or {}).get("pressure")
        if self.bell and not self.first_model and time.monotonic() - self.bell_at >= 900 and (
                open_ids - self.open_ids or (pressure == "Critical" and self.pressure != "Critical")):
            self.pending += "\x07"
            self.bell_at = time.monotonic()
        self.open_ids, self.pressure, self.first_model = open_ids, pressure, False

    def seconds_on_screen(self, m):
        """Does anything on screen count seconds ("waiting 40 s", an incident open for 20 s, a grant
        with 45 s left)? Then the frame is drawn every second; otherwise every 10 s (minutes and the
        clock are at most that late)."""
        now = m["now"]
        if self.undo is not None or any(not t.get("local") for t in m.get("tabs") or ()):
            return True                 # marks, countdowns and the opening's steps change by the second
        for r in m["res"]:
            if r.get("ended") is None:
                if r.get("granted") is None and now - r["requested"] < 90:
                    return True
                if r.get("expires") is not None and r["expires"] - now < 60:
                    return True
        return any(i["open"] and now - i["start"] < 90 for i in m["incidents"])

    def detected(self):
        return detected_text(self.caps, self.auto, self.size)

    def paint(self):
        W, H = self.size
        now = self.now()
        self.ui["detected"] = self.detected()
        if self.model is None:
            fr = view.Frame(W, H, self.caps.glyphs == "ascii", self.caps.glyphs == "cp437")
            fr.put(1, 0, "%s top: reading…" % oomph.CMD, "dim")
        else:
            m = self.at(now)
            try:
                fr = view.render(m, W, H, self.caps, self.ui)
            except (Leave, Gone):
                raise
            except Exception:
                tb = traceback.format_exc()
                if not self.readonly:
                    write_crash(state_dir(), tb)
                fr = view.Frame(W, H, self.caps.glyphs == "ascii", self.caps.glyphs == "cp437")
                fr.put(1, 0, "%s top" % oomph.CMD, "fg", None, view.BOLD)
                fr.put(1, 2, "can't draw this frame (%s); the details are in top-crash.log" % tb.strip().splitlines()[-1][:80],
                       "warntx")
                fr.put(1, H - 1, "q quit  esc back", "dim")
            if fr.yhold:
                self.ui["yhold"] = (self.ui["span"], fr.yhold)
            self.next_tick = time.monotonic() + (1.0 if self.seconds_on_screen(m) else 10.0)
        if self.full:
            self.term.forget()
            self.full = False
        extra, self.pending = self.pending, ""
        self.term.present(fr, self.caps, extra)
        self.dirty = False

    # ---- input
    def mouse_modes(self):
        """What turns mouse reporting on: buttons and the wheel in SGR coordinates, no motion (04 §3.10)."""
        return "\x1b[?1000h\x1b[?1006h" if self.mouse else ""

    def toggle_mouse(self):
        """ctrl-o (04 §3.10, the owner's key): mouse on or off. Off by default, since reporting takes the
        terminal's own text selection away (it then needs shift or option)."""
        self.mouse = not self.mouse
        self.pending += "\x1b[?1000h\x1b[?1006h" if self.mouse else "\x1b[?1000l\x1b[?1006l"
        self.note("mouse on · shift-drag selects text" if self.mouse else "mouse off", "dim", 6.0 if self.mouse else 3.0)

    def on_event(self, ev):
        kind = ev[0]
        if kind == "reply":
            self.on_reply(ev[1], ev[2])
            return
        if kind in ("text", "paste") and self.in_text():
            self.dirty = True
            try:
                self.type_text(ev[1])
            except (Leave, Gone):
                raise
            except Exception:
                if not self.readonly:
                    write_crash(state_dir(), traceback.format_exc())
                self.note("that key failed; the details are in top-crash.log", "warntx")
            return
        if kind in ("paste", "paste-too-long"):
            self.note("pasted text ignored")
            return
        if kind == "mouse":
            if self.mouse and ev[4]:
                self.dirty = True
                try:
                    self.click(ev[1], ev[2] - 1, ev[3] - 1)
                except (Leave, Gone):
                    raise
                except Exception:
                    if not self.readonly:
                        write_crash(state_dir(), traceback.format_exc())
                    self.note("that click failed; the details are in top-crash.log", "warntx")
            return
        if kind != "key":
            return
        self.dirty = True
        try:
            self.key(ev[1])
        except (Leave, Gone):
            raise
        except Exception:
            if not self.readonly:
                write_crash(state_dir(), traceback.format_exc())
            self.note("that key failed; the details are in top-crash.log", "warntx")

    def on_reply(self, kind, data):
        if time.monotonic() > self.probe_until:
            return
        c, changed = self.caps, False
        if kind == "cpr" and self.auto.get("glyphs"):
            parts = data.split(";")
            if len(parts) == 2 and parts[0] == "2" and parts[1] != "4" and c.glyphs != "ascii":
                c.glyphs, changed = "ascii", True        # ambiguous characters are wide, or no UTF-8
        elif kind == "osc" and data.startswith("11;") and self.auto.get("theme"):
            mm = re.search(r"rgb:([0-9a-fA-F]{1,4})/([0-9a-fA-F]{1,4})/([0-9a-fA-F]{1,4})", data)
            if mm:
                r, g, b = (int(x, 16) / float(16 ** len(x) - 1) for x in mm.groups())
                theme = "light" if 0.2126 * r + 0.7152 * g + 0.0722 * b > 0.5 else "dark"
                if theme != c.theme:
                    c.theme, changed = theme, True
        elif kind == "dcs" and self.auto.get("color") and c.color == "256":
            if re.search(r"(^|[;:])2[;:]+1[;:]2[;:]3m", data):
                c.color, changed = "truecolor", True
        elif kind == "da":
            self.probe_until = 0.0
        if changed:
            self.full = self.dirty = True

    def at(self, now):
        """The model as of now (at()), with the resources' selection while they are on."""
        m = at(self.model, now)
        m["rv"] = self.rv
        return m

    def model_now(self):
        return self.at(self.now()) if self.model else None

    def res_key(self, k, m):
        """m c g d: that resource alone, with the plot (on the one already alone: its biggest apps); M C G D:
        add or remove it, the last one refused (02 §3.7.3, §3.7.12)."""
        res = view.RES_KEYS[k.lower()]
        sel, focus, out = view.selection_apply(self.rv["sel"], self.rv["focus"], "click" if k.islower() else "cmd", res,
                                               m.get("avail") or view.available(None))
        if out == "refused":
            self.note("the last resource shown can't be removed", "dim", 3.0)
        elif out == "callout":                    # as the `a` key: a fresh apps panel, or closing it
            self.panel_key("a", m)
        elif out == "changed":
            keep = [r for r in self.rv["sel"] if r not in (m.get("avail") or view.available(None))] if k.isupper() else []
            self.rv = {"sel": [r for r in view.RESOURCES if r in sel or r in keep], "focus": focus}
            self.full = True
        elif res not in (m.get("avail") or view.available(None)):
            self.note("no %s reading on this machine" % view.RES_WORDS[res], "dim", 3.0)

    def panel_key(self, k, m, P=None):
        """a s e (and a click on the focus shown alone, for `a`): that panel in the readout's place, fresh
        (no selection, offset or focus left from another), or closing it when it is the one open."""
        ui = self.ui
        if ui.get("panel") == k:
            view.press(ui, "esc", m, P if P is not None else view.layout(m, *self.size))
            return
        ui.pop("inspect", None)
        for x in ("panel_sel", "panel_off"):
            ui.pop(x, None)
        if ui.get("focus") in ("res", "inc", "panel"):
            ui.pop("focus")
        ui["panel"] = k

    def keep_note(self):
        """A note the view left in `ui` ("nothing to select there") stays its few seconds."""
        n = self.ui.get("note")
        if n and time.monotonic() >= self.note_until:
            self.note(*n)

    def click(self, button, x, y):
        """A mouse button pressed at the 0-based cell (x, y)."""
        m, ui = self.model_now(), self.ui
        if m is None or self.size[0] < 40 or self.size[1] < 10:
            return
        if ui.get("overlay"):                        # a click closes a dialog, as esc does
            if not button & 64:
                ui.pop("overlay")
            return
        if y == 0 and m.get("tabs") and not button & 64:      # row 0: a tab, a counter, the +
            fr = view.Frame(self.size[0], 1, self.caps.glyphs == "ascii", self.caps.glyphs == "cp437")
            view.machine_tabs(fr, m, self.caps, view.GLYPHS[self.caps.glyphs])
            for x0, x1, kind, which in fr.tab_hits:
                if x0 <= x < x1:
                    tabs = m["tabs"]
                    if kind == "tab":
                        self.select_mid(tabs[which]["mid"])
                    elif kind == "plus":
                        self.key_machines("+", m)
                    else:                            # a counter: the nearest machine it hides
                        shown = [h[3] for h in fr.tab_hits if h[2] == "tab"]
                        i = min(shown) - 1 if which == "l" else max(shown) + 1
                        self.select_mid(tabs[max(0, min(i, len(tabs) - 1))]["mid"])
            return
        P = view.layout(m, *self.size)
        act = view.mouse(ui, m, P, view.GLYPHS[self.caps.glyphs], button, x, y)
        self.keep_note()
        if act and act[0] == "span":
            self.set_span(act[1])
        elif act and act[0] == "card":
            self.open_card(m)

    def key(self, k):
        ui, m = self.ui, self.model_now()
        k = KEY_ALIASES.get(k, k)
        if k == "ctrl-c":
            self.quit = True
            return
        if k == "ctrl-l":
            self.full = True
            return
        if k == "ctrl-z":
            self.suspend()
            return
        if k == "ctrl-o":
            self.toggle_mouse()
            return
        if m is None:
            if k == "q":
                self.quit = True
            return
        W, H = self.size
        P = view.layout(m, W, H)
        ov = ui.get("overlay")
        if ov and ov.get("kind") in MACHINE_DIALOGS:
            self.key_machine_dialog(k, ov, m)
            return
        if ov:
            self.key_overlay(k, ov, m, P)
            return
        if self.M is not None and not ui.get("inspect") and self.key_machines(k, m):
            return
        if len(k) == 1 and k.lower() in view.RES_KEYS:   # m c g d w, and with shift
            self.res_key(k, m)
            return
        if ui.get("inspect") and W >= 40 and H >= 10:
            if k in ("t", "T"):                      # the span changes; the cursor keeps its time
                i = (view.SPAN_ORDER.index(ui["span"]) + (1 if k == "t" else -1)) % len(view.SPAN_ORDER)
                self.set_span(view.SPAN_ORDER[i])
                return
            if k in ("q", "?") or not view.inspect_key(ui, k, m, P):
                if k in ("a", "s", "e"):             # a panel takes the readout's place
                    ui.pop("inspect", None)
                elif k not in ("q", "?"):
                    return
            else:
                self.keep_note()
                return
        if k == "i" and W >= 40 and H >= 10:
            if ui.get("panel"):
                view.press(ui, "esc", m, P)
            view.inspect_at(ui, m, P, P["plot_w"] - 1)
            return
        if k == "q":
            self.quit = True
        elif k == "?":
            ui["overlay"] = {"kind": "help", "page": 1, "off": 0}
        elif k in ("left", "right", "t", "T"):
            i = view.SPAN_ORDER.index(ui["span"])
            if k in ("left", "right"):
                i = max(0, min(len(view.SPAN_ORDER) - 1, i + (-1 if k == "left" else 1)))
            else:
                i = (i + (1 if k == "t" else -1)) % len(view.SPAN_ORDER)
            self.set_span(view.SPAN_ORDER[i])
        elif k in ("a", "s", "e"):
            self.panel_key(k, m, P)
        elif k == "enter":
            self.open_card(m)
        elif k in ("o", "y") and m.get("tab_mid", "local") != self.mid:
            pass                        # the frame is still the last tab's: its incidents are not this one's
        elif k == "o":
            kind, item = view.selected(m, ui)
            self.report(item if kind == "inc" else None)
        elif k == "y":
            kind, item = view.selected(m, ui)
            if kind == "inc":
                self.copy(item)
        elif k in NAV + ("esc", "space"):
            view.press(ui, k, m, P)

    def set_span(self, span):
        if span != self.ui["span"]:
            self.ui["span"] = span
            self.src.set_span(span)

    def open_card(self, m):
        kind, item = view.selected(m, self.ui)
        if kind == "res":
            self.ui["overlay"] = {"kind": "res", "key": item["key"]}
        elif kind == "inc":
            self.ui["overlay"] = {"kind": "inc", "id": item["id"]}
        elif kind in ("a", "s"):
            self.ui["overlay"] = {"kind": kind, "id": item[0]}

    def key_overlay(self, k, ov, m, P):
        ui = self.ui
        boxed_help = self.size[0] >= 76 and self.size[1] >= 24
        if k in ("esc", "q"):
            ui.pop("overlay")
        elif k == "?":
            if ov["kind"] == "help" and boxed_help:
                ov["page"] = ov.get("page", 1) % view.help_count(m) + 1
            elif ov["kind"] == "help":
                ui.pop("overlay")
            else:
                ui["overlay"] = {"kind": "help", "page": 1, "off": 0}
        elif ov["kind"] == "help":
            if not boxed_help and k in NAV:
                n, rows = view.help_rows(self.size[0], self.size[1], view.GLYPHS[self.caps.glyphs], m)
                off = ov.get("off", 0)
                off = {"down": off + 1, "up": off - 1, "pgdn": off + rows - 1, "pgup": off - rows + 1, "home": 0,
                       "end": n}.get(k, off)
                ov["off"] = max(0, min(off, max(n - rows, 0)))
            elif boxed_help and k in ("left", "right", "tab"):
                n = view.help_count(m)
                ov["page"] = (ov.get("page", 1) - 1 + (-1 if k == "left" else 1)) % n + 1
        elif k in NAV:
            same = {"res": "res", "inc": "inc", "a": "panel", "s": "panel"}.get(ov["kind"])
            if ui.get("focus") == same:              # the card follows the selection of its list
                view.press(ui, k, m, P)
                kind, item = view.selected(m, ui)
                if kind == "res":
                    ov["key"] = item["key"]
                elif kind == "inc":
                    ov["id"] = item["id"]
                elif kind in ("a", "s"):
                    ov["id"] = item[0]
        elif ov["kind"] == "inc" and k in ("o", "y") and m.get("tab_mid", "local") == self.mid:
            inc = next((i for i in m["incidents"] if i["id"] == ov.get("id")), None)
            if inc:
                (self.report if k == "o" else self.copy)(inc)

    # ---- machines (04 §3.7, §3.8, §4.7)
    def remote_argv(self):
        """How `oomph remote …` is run: this program's own CLI (OOMPH_TOP_REMOTE, a JSON argument
        vector, puts a stand-in there for the tests)."""
        v = os.environ.get("OOMPH_TOP_REMOTE")
        if v:
            try:
                a = json.loads(v)
                if isinstance(a, list) and a and all(isinstance(x, str) for x in a):
                    return a
            except ValueError:
                pass
        return self.me + ["remote"]

    def in_text(self):
        """A text field has the keyboard: letters are letters (q too), until esc."""
        ov = self.ui.get("overlay")
        return bool(ov and ov.get("kind") in TEXT_DIALOGS and not ov.get("busy"))

    def tabs(self):
        return (self.model or {}).get("tabs") or []

    def wants_sync(self):
        """The child runs while another machine is a tab, or a command waits for it."""
        return bool(self.queued) or len(self.tabs()) > 1 or (self.M is not None and bool(self.M.tabs()))

    def command(self, c):
        """A command for the sync child (01 §5.8's pipe commands); queued while it is not running."""
        if self.sync is None:
            return False
        if not self.sync.send(c):
            self.queued.append(c)
        return True

    def machines_tick(self, nowm):
        """The sync child: its events wake the worker; it is started while wanted (again after a
        backoff when it ended) and told which machines to keep live, the selected one first."""
        sc = self.sync
        if self.pending_select and any(t["mid"] == self.pending_select for t in self.tabs()):
            self.select_mid(self.pending_select)
            self.pending_select = None
        elif self.model is not None and self.model.get("tabs") and self.mid != "local" and \
                not any(t["mid"] == self.mid for t in self.tabs()):
            self.select_mid("local")            # its tab went (disconnected or forgotten in the app)
        if self.add is not None:
            if self.add.pump() or self.add.done():
                self.add_progress()
        if sc is None:
            return
        for ev in sc.events():
            self.note("%s failed: %s" % (ev.get("cmd") or "that", view.fit(str(ev.get("detail") or ev.get("reason")), 60)),
                      "warntx", 8.0)
            if ev.get("cmd") == "forget" and self.M is not None:
                self.M.unhide(ev.get("id"))                 # still in machines.json: its tab again
                self.src.wake.set()
        if sc.p is not None and sc.reap(nowm):
            self.watching = None
        if not sc.running() and self.wants_sync() and nowm >= sc.next_at:
            if sc.start(nowm):
                self.watching = None
                if self.M is not None and sc.attempt:
                    self.M.reopen(self.now())
        if sc.running():
            mids = [t["mid"] for t in self.tabs() if not t.get("local")]
            want = (tuple(mids), self.mid if self.mid != "local" else None)
            if want != self.watching:
                if sc.send({"cmd": "watch", "ids": mids, "focus": want[1]}):
                    self.watching = want
            q, self.queued = self.queued, []
            for c in q:
                self.command(c)
        if self.undo and nowm >= self.undo[2]:
            self.undo = None

    def select_mid(self, mid):
        """Show another tab: its lists start unselected; the span is shared by all (04 §3.7)."""
        if mid == self.mid:
            return
        self.mid = mid
        self.src.select(mid)
        for k in ("focus", "res_sel", "inc_sel", "res_off", "inc_off", "panel", "panel_sel", "panel_off", "inspect",
                  "yhold"):
            self.ui.pop(k, None)
        self.dirty = True

    def sel_tab(self):
        tabs = self.tabs()
        i = next((i for i, t in enumerate(tabs) if t["mid"] == self.mid), 0)
        return i, (tabs[i] if tabs else None)

    def key_machines(self, k, m):
        """The keys of the tabs; True when one was used."""
        tabs = m.get("tabs") or []
        if not tabs:
            return False
        i, t = self.sel_tab()
        v = view.tab_views(m)[min(i, len(tabs) - 1)]
        remote = t is not None and not t.get("local")
        on = self.sync is not None
        if k in "123456789" and len(k) == 1:
            if int(k) <= len(tabs):
                self.select_mid(tabs[int(k) - 1]["mid"])
            return True
        if k == "0":
            self.ui["overlay"] = {"kind": "list", "filter": "", "sel": i}
            return True
        if k in ("tab", "n", "shift-tab", "p"):
            if len(tabs) > 1:
                self.select_mid(tabs[(i + (1 if k in ("tab", "n") else -1)) % len(tabs)]["mid"])
            return True
        if k == "+":
            if not on:
                self.note("--no-connect: nothing is added", "dim", 6.0)
            elif len(tabs) - 1 >= view.MAX_TABS:
                self.note("Twelve machines are connected. Disconnect one to add another.", "warntx", 8.0)
            else:
                self.ui["overlay"] = {"kind": "connect", "text": "", "sel": None}
            return True
        if not remote or k not in ("x", "X", "r", "R", "u", "enter"):
            if k == "u" and self.undo:
                return self.undo_unpin()
            return False
        if k == "u":
            return self.undo_unpin()
        if not on:
            self.note("not syncing (--no-connect)", "dim", 4.0)
            return k != "enter"
        if k == "x":
            self.command({"cmd": "unpin", "id": t["mid"]})
            self.undo = (t["mid"], t["label"], time.monotonic() + UNDO_S)
            self.note("%s disconnected %s u undo" % (view.fit(t["label"], 24), view.MIDDOT), "dim", UNDO_S)
            self.select_mid(tabs[i - 1]["mid"] if i > 0 else "local")
        elif k == "X":
            self.ui["overlay"] = {"kind": "forget", "mid": t["mid"], "label": t["label"], "connected": v["live"],
                                  "ssh": t.get("transport") == "ssh"}
        elif k == "r":
            if v["retry"]:
                self.command({"cmd": "retry", "id": t["mid"]})
                self.note("trying %s now" % view.fit(t["label"], 24), "dim")
            elif v["attention"]:
                self.note("r can't help: enter says why", "dim")
        elif k == "R":
            self.ui["overlay"] = {"kind": "rename", "mid": t["mid"], "name": t["label"], "text": t["label"], "fresh": True}
        elif k == "enter":
            if not v["attention"] or view.selected(m, self.ui)[0] is not None:
                return False
            self.ui["overlay"] = {"kind": "attention", "mid": t["mid"]}
        return True

    def undo_unpin(self):
        u = self.undo
        if not u or time.monotonic() >= u[2]:
            return False
        self.command({"cmd": "pin", "id": u[0]})
        self.pending_select, self.undo = u[0], None
        self.note("%s is a tab again" % view.fit(u[1], 24), "dim")
        return True

    def entry(self, mid):
        return next((e for e in (self.model or {}).get("book") or [] if e["mid"] == mid), None)

    def type_text(self, text):
        """Typed or pasted into the dialog's field."""
        ov = self.ui["overlay"]
        kind = ov["kind"]
        if kind == "pair":
            c = ov.get("code", "")
            for ch in text.upper().translate(str.maketrans("OIL", "011")):
                if ch in self.S.CODE_ALPHABET and len(c) < 12:
                    c += ch
            ov["code"], ov["error"] = c, None
            return
        key = "filter" if kind == "list" else "text"
        old = "" if ov.get("fresh") else ov.get(key, "")
        ov[key] = (old + "".join(ch for ch in text if ch >= " " and ch != "\x7f"))[:300]
        ov["fresh"], ov["error"] = False, None
        if kind == "connect":
            ov["sel"] = None
        if kind == "list":
            ov["sel"] = 0

    def key_machine_dialog(self, k, ov, m):
        """The keys of the machines' dialogs (04 §3.8). Every one leaves with esc; q quits nothing
        here (in a field it is a letter, elsewhere it closes like esc)."""
        kind = ov["kind"]
        ui = self.ui
        if ov.get("busy"):
            if k == "esc":
                if self.add is not None:
                    self.add.cancel()
                    self.add = None
                ov.pop("busy", None)
            return
        if k in ("backspace", "ctrl-u") and kind in TEXT_DIALOGS:
            if kind == "pair":
                ov["code"] = "" if k == "ctrl-u" else ov.get("code", "")[:-1]
            else:
                key = "filter" if kind == "list" else "text"
                ov[key] = "" if k == "ctrl-u" or ov.get("fresh") else ov.get(key, "")[:-1]
                ov["fresh"] = False
                if kind == "connect":
                    ov["sel"] = None
            ov["error"] = None
            return
        handler = {"connect": self._dlg_connect, "pair": self._dlg_pair, "ssh": self._dlg_ssh, "ask": self._dlg_ask, "name": self._dlg_name_rename, "rename": self._dlg_name_rename, "forget": self._dlg_forget, "attention": self._dlg_attention, "list": self._dlg_list}.get(kind)
        if handler is not None:   # (TOP-8: one method per dialog; one function of eight blocks before)
            handler(k, ov, m)


    def _dlg_connect(self, k, ov, m):
        """key_machine_dialog's connect dialog."""
        ui = self.ui
        kind = ov["kind"]
        rows, start = view.connect_rows(ov.get("text", ""), m.get("book") or [])
        sel = ov.get("sel") if ov.get("sel") is not None else start
        if sel is not None and not 0 <= sel < len(rows):     # the Recents shrank meanwhile (the app forgot one)
            sel = ov["sel"] = None if not rows else len(rows) - 1
        if k == "esc":
            ui.pop("overlay")
        elif k in ("up", "down") and rows:
            ov["sel"] = max(0, min(len(rows) - 1, (sel if sel is not None else -1) + (1 if k == "down" else -1)))
        elif k == "tab" and sel is not None and rows[sel][0] == "known":
            ov["text"], ov["sel"], ov["fresh"] = rows[sel][2], None, False
        elif k == "ctrl-d" and sel is not None and rows[sel][0] == "known":
            e = rows[sel][1]
            ui["overlay"] = {"kind": "forget", "mid": e["mid"], "label": view.label_of(e), "connected": False,
                             "ssh": e.get("transport") == "ssh", "back": dict(ov)}
        elif k == "enter" and sel is not None:
            row = rows[sel]
            if row[0] == "known":
                self.use_known(row[1])
            else:
                self.connect_typed(row[1], ov)
        return

    def _dlg_pair(self, k, ov, m):
        """key_machine_dialog's pair dialog."""
        ui = self.ui
        kind = ov["kind"]
        if k == "esc":
            ui["overlay"] = {"kind": "connect", "text": ov.get("target", ""), "sel": None}
        elif k == "ctrl-y":
            self.clip("sudo %s share pair" % oomph.CMD)
        elif k == "enter":
            if len(ov.get("code", "")) != 12:
                ov["error"] = "A code has twelve characters, as `sudo oomph share pair` shows them there."
            else:
                c = ov["code"]
                self.run_add(ov["target"], "-".join((c[:4], c[4:8], c[8:])), ov.get("fp"))
        return

    def _dlg_ssh(self, k, ov, m):
        """key_machine_dialog's ssh dialog."""
        ui = self.ui
        kind = ov["kind"]
        if k in ("esc", "q"):
            ui["overlay"] = {"kind": "connect", "text": ov.get("target", ""), "sel": None}
        elif k == "enter":
            self.run_add(ov["target"], None)
        return

    def _dlg_ask(self, k, ov, m):
        """key_machine_dialog's ask dialog."""
        ui = self.ui
        kind = ov["kind"]
        if k in ("up", "down"):
            ov["sel"] = 1 - ov.get("sel", 0)
        elif k == "enter" and self.add is not None:
            back = ov.get("back") or {"kind": "connect", "text": ""}
            self.add.answer("new" if ov.get("sel", 0) == 0 else "replace:" + ov["mid"])
            ui["overlay"] = dict(back, busy="Adding %s…" % view.fit(ov.get("label") or "it", 24), error=None)
            self.add.ask = None
        elif k in ("esc", "q"):
            if self.add is not None:
                self.add.answer("")
                back = ov.get("back") or {"kind": "connect", "text": ""}
                ui["overlay"] = dict(back, busy="Giving the pairing back…", error=None)
                self.add.ask = None
            else:
                ui.pop("overlay")
        return

    def _dlg_name_rename(self, k, ov, m):
        """key_machine_dialog's name and rename dialog."""
        ui = self.ui
        kind = ov["kind"]
        if k == "esc":
            ui.pop("overlay")
        elif k == "enter":
            label = ov.get("text", "").strip()
            if kind == "rename" or (label and label != ov.get("text0")):
                self.command({"cmd": "rename", "id": ov["mid"], "label": label})
            ui.pop("overlay")
        return

    def _dlg_forget(self, k, ov, m):
        """key_machine_dialog's forget dialog."""
        ui = self.ui
        if k in ("esc", "q", "n"):
            if ov.get("back"):
                ui["overlay"] = ov["back"]
            else:
                ui.pop("overlay")
        elif k == "y":
            if not self.command({"cmd": "forget", "id": ov["mid"]}):
                self.note("not syncing (--no-connect): nothing is forgotten", "dim", 6.0)
                ui.pop("overlay")
                return
            if self.M is not None:
                self.M.hide(ov["mid"])
                self.src.wake.set()
            if self.mid == ov["mid"]:
                i, _ = self.sel_tab()
                tabs = self.tabs()
                self.select_mid(tabs[i - 1]["mid"] if i > 0 else "local")
            self.note("forgetting %s" % view.fit(ov.get("label") or "it", 24), "dim")
            ui.pop("overlay")
        return

    def _dlg_attention(self, k, ov, m):
        """key_machine_dialog's attention dialog."""
        ui = self.ui
        kind = ov["kind"]
        _, t = self.sel_tab()
        if k in ("esc", "q") or t is None or t["mid"] != ov.get("mid"):
            ui.pop("overlay")
            return
        keys = [x[0] for x in view.attention_keys(view.tab_views(m)[self.sel_tab()[0]]["cause"],
                                                  t.get("transport") == "ssh")]
        if k == "p" and "p" in keys:
            e = self.entry(t["mid"])
            target = self.S.show_target(e) if e else t.get("addr")
            ui["overlay"] = {"kind": "pair", "target": target, "code": "", "fp": None, "fp_short": ""}
            self.run_add(target, None)
        elif k == "r" and "r" in keys:
            self.command({"cmd": "retry", "id": t["mid"]})
            self.note("trying %s now" % view.fit(t["label"], 24), "dim")
            ui.pop("overlay")
        elif k == "X":
            ui["overlay"] = {"kind": "forget", "mid": t["mid"], "label": t["label"], "connected": False,
                             "ssh": t.get("transport") == "ssh"}
        return

    def _dlg_list(self, k, ov, m):
        """key_machine_dialog's list dialog."""
        ui = self.ui
        rows = view.list_rows_machines(m, ov.get("filter", ""))
        if k == "esc":
            ui.pop("overlay")
        elif k in NAV and rows:
            n = len(rows)
            ov["sel"] = max(0, min(n - 1, ov.get("sel", 0) + {"up": -1, "down": 1, "pgup": -10, "pgdn": 10,
                                                               "home": -n, "end": n}[k]))
        elif k == "enter" and rows:
            self.select_mid(rows[max(0, min(ov.get("sel", 0), len(rows) - 1))][1]["mid"])
            ui.pop("overlay")


    def use_known(self, e):
        """A remembered machine always becomes a tab, reachable or not (01 §3.7); a tab is just shown."""
        self.ui.pop("overlay", None)
        if e.get("pinned"):
            self.select_mid(e["mid"])
            return
        if len(self.tabs()) - 1 >= view.MAX_TABS:
            self.note("Twelve machines are connected. Disconnect one to add another.", "warntx", 8.0)
            return
        self.command({"cmd": "pin", "id": e["mid"]})
        self.pending_select = e["mid"]

    def connect_typed(self, text, ov):
        """enter on "as typed": a link fills the code step (nothing is sent until enter there); an ssh
        address asks for consent first; anything else is tried, and a new machine asks for its code."""
        S = self.S
        try:
            if text.startswith("oomph://"):
                target, code = S.parse_link(text)
                self.ui["overlay"] = {"kind": "pair", "target": target, "code": code, "fp": None, "fp_short": ""}
                return
            t = S.parse_target(text)
        except ValueError:
            ov["error"] = view.connect_message("bad_address", text)
            return
        if t["transport"] == "ssh" or text.startswith("ssh://"):
            self.ui["overlay"] = {"kind": "ssh", "target": text}
        else:
            self.run_add(text, None)

    def run_add(self, target, code, fp=None):
        """`oomph remote add`, the dialog showing that it works (esc lets it go)."""
        ov = self.ui.get("overlay") or {"kind": "connect", "text": target}
        argv = self.remote_argv() + ["add", target, "--json", "--no-mirror", "--ask"]
        if code is not None:
            argv += ["--code", "-"] + (["--fp", fp] if fp else [])
        if self.add is not None:
            self.add.cancel()
        try:
            self.add = AddRun(argv, code)
        except OSError:
            ov["error"] = "can't start the %s command" % oomph.CMD
            return
        self.add_from = dict(ov, busy=None, error=None)
        ov["busy"] = "Connecting to %s…" % view.fit(target.rpartition("@")[2], 40)
        ov["error"] = None
        self.ui["overlay"] = ov

    def add_progress(self):
        """What `remote add` said: the identity question, then its answer (01 §3.7's errors stay in
        the dialog; a new machine asks for the tab's name)."""
        a = self.add
        if a.ask is not None and (self.ui.get("overlay") or {}).get("kind") != "ask":
            k = a.ask.get("known") if isinstance(a.ask.get("known"), dict) else {}
            if isinstance(k.get("mid"), str) and self.S.MID.fullmatch(k["mid"]):
                self.ui["overlay"] = {"kind": "ask", "mid": k["mid"], "label": view.fit(str(k.get("label") or k["mid"]), 32),
                                      "sel": 0, "back": dict(self.add_from)}
            else:
                a.answer("")
                a.ask = None
            self.dirty = True
            return
        if not a.done():
            return
        self.add = None
        o = a.result or {}
        back = dict(self.add_from or {"kind": "connect", "text": ""})
        self.dirty = True
        if o.get("ok") is True and isinstance(o.get("machine"), dict) and self.S.MID.fullmatch(str(o["machine"].get("mid"))):
            mm = o["machine"]
            self.pending_select = mm["mid"]
            if o.get("new") is True:
                name = mm.get("name") if isinstance(mm.get("name"), str) else back.get("target") or "?"
                short = view.fit(name.split(".")[0] if not self.S.is_ip(name) else name, 32)
                about = (" %s " % view.MIDDOT).join(x for x in (
                    mm.get("os_version") if isinstance(mm.get("os_version"), str) else None,
                    "%.0f GB" % mm["ram_gb"] if num_or(mm.get("ram_gb"), None) else None,
                    "%s %s" % (oomph.CMD, mm["version"]) if isinstance(mm.get("version"), str) else None) if x)
                self.ui["overlay"] = {"kind": "name", "mid": mm["mid"], "name": view.fit(name, 32), "text": short,
                                      "text0": short, "fresh": True, "about": view.fit(about, 60)}
            else:
                self.ui.pop("overlay", None)
            return
        code, detail = str(o.get("error") or ""), str(o.get("detail") or "")
        target = back.get("target") or back.get("text") or ""
        if code in ("needs_code", "revoked"):
            self.ui["overlay"] = {"kind": "pair", "target": target, "code": back.get("code", "") if back.get("kind") == "pair" else "",
                                  "fp": o.get("fp") if isinstance(o.get("fp"), str) else None,
                                  "fp_short": view.fit(str(o.get("fp_short") or ""), 24),
                                  "revoked": code == "revoked" or o.get("revoked") is True}
            return
        if code == "identity_changed" and back.get("kind") == "pair" and isinstance(o.get("fp"), str):
            back.update(fp=o["fp"], fp_short=view.fit(str(o.get("fp_short") or ""), 24))
        back["error"] = view.connect_message(code, target, view.fit(detail, 200), o.get("side")) if (code or detail) \
            else "%s remote add ended without an answer" % oomph.CMD
        self.ui["overlay"] = back

    def clip(self, text):
        tool = _clip_tool() if not self.readonly and not os.environ.get("SSH_CONNECTION") else None
        if not (tool and self.spawn(tool, "copy", text)):
            self.osc52(text)

    # ---- o and y: the report, the clipboard
    def local_desktop(self):
        return not self.readonly and not os.environ.get("SSH_CONNECTION") and (
            sys.platform == "darwin" or bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")))

    def spawn(self, argv, kind="open", data=None):
        """A child that never sees the terminal: its own session, /dev/null or a pipe for its streams.
        Only a clipboard tool (`copy`) has a deadline (3 s, then OSC 52 instead); a report writer
        (`report`: 14 days take seconds and hundreds of MB) and an opener run to their end, even
        after the dashboard has left (leave_children)."""
        try:
            p = subprocess.Popen(argv, stdin=subprocess.PIPE if kind == "copy" else subprocess.DEVNULL,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
                                 close_fds=True)
        except OSError:
            return False
        if kind == "copy":              # (`data`: the text; for a report, what to call it in a note)
            try:
                p.stdin.write(data.encode("utf-8"))
                p.stdin.close()
            except OSError:
                pass
        self.children.append(Child(p, kind, data, time.monotonic() + 3.0 if kind == "copy" else None))
        return True

    def reap(self, nowm):
        keep = []
        for p, kind, data, deadline in self.children:
            rc = p.poll()
            if rc is None and (deadline is None or nowm < deadline):
                keep.append(Child(p, kind, data, deadline))
                continue
            if rc is None:
                try:
                    p.kill()
                    p.wait(1)
                except (OSError, subprocess.TimeoutExpired):
                    pass
            if kind == "copy":
                if rc == 0:
                    self.note("copied")
                else:
                    self.osc52(data)
            elif rc:
                self.note("report failed (%s: exit %d)" % (data, rc) if data else "couldn't open the report (exit %d)" % rc,
                          "warntx", 8.0)
        self.children = keep

    def leave_children(self):
        """On the way out: a clipboard tool is stopped; a report writer and an opener are left to
        finish (their own session, no terminal); the init process reaps them."""
        for p, kind, _, _ in self.children:
            if kind == "copy":
                try:
                    p.kill()
                except OSError:
                    pass
        self.children = []

    def osc52(self, text):
        self.pending += "\x1b]52;c;%s\x07" % base64.b64encode(text.encode("utf-8")).decode("ascii")
        self.note("sent to the terminal's clipboard, if it allows it")

    def copy(self, inc):
        """y: the path of the incident's report (of its folder while it is open)."""
        text = inc.get("report") or inc.get("dir")
        if text:
            self.clip(text)

    def report(self, inc):
        """o: the incident's report, or with nothing selected the report for the span on screen; where
        no browser can open (over SSH, as root) the dashboard says where it is instead."""
        me = self.me
        mid = getattr(self, "mid", "local")
        if mid != "local":  # another machine's report is drawn here from its data (01 §4.8, R2): --machine
            me = me + ["--machine", mid]
            if not (self.local_desktop() and sys.platform == "darwin"):
                name = next((t.get("cli") for t in self.tabs() if t.get("mid") == mid), None) or mid
                self.note("for a report: %s --machine %s %s" % (oomph.CMD, name, "incident %s --html" % inc["id"]
                          if inc else "html --last %s -o report.html" % REPORT_LAST[self.ui["span"]]), "dim", 8.0)
                return
            if any(k == "report" for _, k, _, _ in self.children):
                self.note("a report is still being written…")
            elif self.spawn(me + (["incident", inc["id"], "--html"] if inc else
                                  ["html", "--last", REPORT_LAST[self.ui["span"]], "--open"]), "report",
                            "%s --machine" % oomph.CMD):
                self.note("fetching %s's data for the report…" % view.fit(self.model.get("host") or mid, 16))
            return
        local = self.local_desktop()
        if local and any(k == "report" for _, k, _, _ in self.children):
            self.note("a report is still being written…")
            return
        opener = "/usr/bin/open" if sys.platform == "darwin" else "xdg-open"
        if inc:
            if inc.get("report") and local:
                self.spawn([opener, inc["report"]])
                self.note("opening the report of %s" % inc["id"])
            elif local and sys.platform == "darwin":
                if self.spawn(me + ["incident", inc["id"], "--html"], "report", "%s incident" % oomph.CMD):
                    self.note("writing the report of %s…" % inc["id"])
            elif inc.get("report"):
                self.note("the report: %s (y copies the path)" % inc["report"], "dim", 8.0)
            else:
                self.note("no report yet: %s incident %s --html writes one" % (oomph.CMD, inc["id"]), "dim", 8.0)
            return
        last = REPORT_LAST[self.ui["span"]]
        if local and sys.platform == "darwin":
            if self.spawn(me + ["html", "--last", last, "--open"], "report", "%s html" % oomph.CMD):
                self.note("writing the report of the last %s…" % SPAN_WORDS[self.ui["span"]])
        else:
            self.note("for a report: %s html --last %s -o report.html" % (oomph.CMD, last), "dim", 8.0)


def once_main(opts, span, now, w, h, styles, tty, env, ignored, out):
    """oomph top --once (TOP-8: a branch of cmd_top before): one frame of this machine, or of --machine NAME, on
    `out` as text, ANSI or the golden format."""
    color, glyphs, theme = styles
    caps = view.Caps(detect_color(color, tty, env), detect_glyphs(glyphs, env), detect_theme(theme, env))
    fmt = opts.get("--format") or ("ansi" if caps.color != "none" else "text")
    if fmt not in ("text", "ansi", "golden"):
        print("oomph top: --format takes text, ansi or golden", file=sys.stderr)
        return 2
    if "--machine" in opts:
        model = once_machine(opts["--machine"], span, now)
        if isinstance(model, str):
            sys.stderr.write("oomph top: %s\n" % model)
            return 64 if model.startswith("no machine named") else 2   # 64 as every --machine command (R2)
    else:
        model = load_model(span, now)
    if ignored:
        model.update(status="ignored: %s" % " ".join(ignored)[:60], status_role="warntx")
    fr = view.render(model, w, h, caps, {"span": span})
    if fmt == "golden":
        text = fr.golden("oomph top golden frame v2 · %dx%d · glyphs=%s theme=%s color=%s"
                         % (w, h, caps.glyphs, caps.theme, caps.color))
    elif fmt == "ansi":
        text = fr.ansi(caps)
    else:
        text = fr.text()
    out.write(text)
    out.flush()
    return 0


def ssh_main(opts, span, styles, bell, mouse, env, remember):
    """oomph top --ssh HOST (TOP-8: a branch of cmd_top before): the dashboard of another machine over ssh, drawn
    there with this terminal's colours, theme and glyphs; `remember` keeps the settings once the target is good."""
    color, glyphs, theme = styles
    target = opts["--ssh"]
    if os.geteuid() == 0:
        sys.stderr.write("oomph top --ssh: run it without sudo\n")
        return 2
    port = opts.get("--ssh-port")
    if not ssh_target_ok(target) or (port is not None and not re.fullmatch(r"[0-9]{1,5}", port)):
        sys.stderr.write("oomph top --ssh: give a host, user@host or an address (and --ssh-port N)\n")
        return 2
    found = {} if "--no-probe" in opts else probe_quick(sys.stdin.fileno(),
                                                         0.5 if env.get("SSH_CONNECTION") else 0.15)
    remote = ["--span", span,
              "--color", detect_color(color if color != "auto" else found.get("color", "auto"), True, env),
              "--theme", detect_theme(theme if theme != "auto" else found.get("theme", "auto"), env),
              "--glyphs", far_glyphs(glyphs, env, opts.get("--glyphs")), "--no-probe", "--from-ssh", "--bell" if bell else "--no-bell"]
    if mouse:                                    # (a far side older than 1.9.5 names it as ignored)
        remote.append("--mouse")
    remember()
    return run_ssh(target, port, [x if x != "none" else "never" for x in remote], sys.stdin.fileno())


def cmd_top(args, out=None, env=None):
    """oomph top …: the full-screen dashboard; --once: one frame of it on stdout; --ssh: on another
    machine."""
    out = out or sys.stdout
    env = os.environ if env is None else env
    opts, ignored = {}, []
    takes = ("--span", "--size", "--color", "--theme", "--glyphs", "--format", "--now", "--ssh", "--ssh-port", "--machine")
    i = 0
    while i < len(args):
        a = args[i]
        name, eq, val = a.partition("=")
        if name in takes:
            if not eq:
                if i + 1 >= len(args):
                    print(USAGE, file=sys.stderr)
                    return 2
                val, i = args[i + 1], i + 1
            opts[name] = val
        elif a in ("--once", "--no-probe", "--no-connect", "--bell", "--no-bell", "--from-ssh", "--mouse", "--no-mouse"):
            opts[a] = True
        elif a == "--ascii":
            opts["--glyphs"] = "ascii"
        elif a in ("-h", "--help"):
            print(USAGE, file=out)
            return 0
        else:
            ignored.append(a)       # options of a newer oomph top are ignored, and named (04 §5.2)
        i += 1
    once = "--once" in opts
    if once and "--ssh" in opts:
        sys.stderr.write("oomph top: --once draws this machine; on another: ssh HOST oomph top --once\n")
        return 2
    sdir = None if once else state_dir()
    readonly = None if once else readonly_reason(sdir)
    cfg = config_path(sdir) if not once else None
    settings = load_settings(cfg) if cfg else {}
    span = opts.get("--span") or (settings.get("span") if settings.get("span") in view.SPANS else None) or "24h"
    if span in ("∞", "all"):
        span = "inf"
    if span not in view.SPANS:
        print("oomph top: --span takes inf, 24h, 6h or 1h", file=sys.stderr)
        return 2
    for o, allowed in CHOICES.items():
        if opts.get(o, "auto") not in allowed:
            if "--from-ssh" in opts:            # a newer viewer's value: auto, and named (as an option is)
                ignored.append("%s %s" % (o, opts.pop(o)))
                continue
            print("oomph top: %s takes %s" % (o, ", ".join(allowed)), file=sys.stderr)
            return 2
    tty = out.isatty() if hasattr(out, "isatty") else False
    if "--size" in opts:
        try:
            w, h = (int(x) for x in opts["--size"].lower().split("x"))
            assert 1 <= w <= 1000 and 1 <= h <= 1000
        except (ValueError, AssertionError):
            print("oomph top: --size takes COLSxROWS, e.g. 80x24", file=sys.stderr)
            return 2
    else:
        w, h = 80, 24
        if tty:
            try:
                w, h = (a or b for a, b in zip(os.get_terminal_size(out.fileno()), (w, h)))  # a pty may say 0 x 0
            except (OSError, ValueError):
                pass
    now = None
    if "--now" in opts:
        try:
            now = float(opts["--now"])
            if not 0 <= now <= 1e11:                    # also NaN: time.localtime refuses these
                raise ValueError
        except ValueError:
            print("oomph top: --now takes a unix time", file=sys.stderr)
            return 2

    def chosen(o, key):         # the option (`auto` too), else what top.json remembers, else detection
        v = opts.get(o)
        if v is None and not once and settings.get(key) in CHOICES[o]:
            v = settings[key]
        return v or "auto"
    color, theme, glyphs = chosen("--color", "color"), chosen("--theme", "theme"), chosen("--glyphs", "glyphs")
    if once:
        return once_main(opts, span, now, w, h, (color, glyphs, theme), tty, env, ignored, out)
    term_name = env.get("TERM", "")
    if term_name in ("", "dumb") or not (sys.stdin.isatty() and tty):
        sys.stderr.write("oomph top: %s; `oomph top --once` prints one frame, `oomph status` the readings\n"
                         % ("this terminal cannot draw a dashboard (TERM=%s)" % (term_name or "unset")
                            if term_name in ("", "dumb") else "the dashboard needs a terminal"))
        return 2
    bell = settings.get("bell") is True
    if "--bell" in opts or "--no-bell" in opts:
        bell = "--bell" in opts
    mouse = settings.get("mouse") is True and "--from-ssh" not in opts    # (over --ssh: the near side's choice)
    if "--mouse" in opts or "--no-mouse" in opts:
        mouse = "--mouse" in opts

    def remember(**more):
        """top.json (04 §5.1): where this run left off, --bell, and a --color, --theme or --glyphs given
        by hand (`auto` forgets it), --mouse or --no-mouse (and ctrl-o's last word, in `more`). Choices that --ssh passed from the other side (the bell too) are
        not hand-given: the far side keeps its own."""
        if not cfg or readonly:
            return
        want = dict(settings, v=1, **more)
        if "--from-ssh" not in opts:
            want["bell"] = bell
            if ("--mouse" in opts or "--no-mouse" in opts) and "mouse" not in more:
                want["mouse"] = mouse
            for o in ("--color", "--theme", "--glyphs"):
                if o in opts:
                    if opts[o] == "auto":
                        want.pop(o[2:], None)
                    else:
                        want[o[2:]] = opts[o]
        if want != settings:
            try:
                save_settings(cfg, want)
            except OSError:
                pass
    if "--ssh" in opts:
        return ssh_main(opts, span, (color, glyphs, theme), bell, mouse, env, remember)
    probe = "--no-probe" not in opts and term_name not in ("linux", "vt100", "vt220", "ansi")
    caps = view.Caps(detect_color(color, True, env), detect_glyphs(glyphs, env), detect_theme(theme, env))
    auto = {"color": color == "auto", "theme": theme == "auto", "glyphs": glyphs == "auto"}
    machines, start, kept, note = None, "local", False, "ignored: %s" % " ".join(ignored)[:60] if ignored else None
    why = no_tabs_reason(readonly)
    S = machines_module() if why is None else None
    if S is not None:
        machines = Machines(S.machines_dir(), S)
        machines.refresh(now if now is not None else time.time())
        start, kept = start_tab(machines, settings.get("machine"), opts.get("--machine"))
        if start is None:  # before the screen is taken: exit 64, as every --machine command (R2)
            sys.stderr.write("oomph top: no machine named %s: oomph remote list\n" % view.fit(opts["--machine"], 32))
            return 64
    elif "--machine" in opts:
        note = "--machine: no other machines in this run (%s)" % (why or "oomph remote is not installed")
    app = App(Term(sys.stdin.fileno(), out.fileno()), caps, auto, span, oomph.LOG_DIR, readonly, bell, now, probe,
              note=note, mouse=mouse, machines=machines, start_mid=start,
              no_connect="--no-connect" in opts or "--from-ssh" in opts,   # over --ssh: that account's mirrors, no dialling
              rv=res_view(settings))
    rc = app.run()
    more = {} if "--from-ssh" in opts else {"mouse": app.mouse}
    if app.rv:                                  # the selection, the terminal's own (02 §3.7.12)
        more.update(selection=app.rv["sel"], focus=app.rv["focus"])
    if machines is not None and "--machine" not in opts and not (kept and app.mid == "local"):
        more["machine"] = app.mid               # (a start on this machine for what it had to say keeps the tab)
    remember(span=app.ui["span"], **more)
    return rc


def no_tabs_reason(readonly):
    """Why this run has no machine tabs, or None: they need the state folder writable and not root
    (04 §4.10). On Linux too since 1.13.4 (T3): the engine's files are in the XDG state folder there."""
    if readonly:
        return "read-only"
    if os.geteuid() == 0:
        return "running as root"
    return None


def start_tab(M, remembered, asked):
    """Which tab a run starts on (01 §3.3 rule 4, 04 §3.7), and whether the remembered one was passed
    over: the one named by --machine (None when no machine has that name); else the tab of the last
    run, unless this machine has something to say (D9, as the app's localHasSay): its pressure is
    critical, an incident is open, or its logger is installed but not reporting. Warning is not
    enough. That does not change the remembered tab."""
    tabs = M.tabs()
    if asked is not None:
        if asked in ("local", "this", host_name()):
            return "local", False
        e = next((e for keys in (("mid", "id"), ("label",), ("name",), ("host",)) for e in tabs
                  if any(e.get(k) == asked for k in keys)), None)
        return (e["mid"] if e else None), False
    if not (isinstance(remembered, str) and any(e["mid"] == remembered for e in tabs)):
        return "local", False
    c = _current(oomph.LOG_DIR)
    if c is not None:
        cs = cur_summary(c, time.time())
        if cs["pressure"] == "Critical" or cs["incident"] or cs["silent"]:
            return "local", True
    return remembered, False


def once_machine(asked, span, now=None):
    """--once --machine NAME: that tab's frame, read as the dashboard's worker reads it (its mirror,
    never measured here); this machine's own frame for its own name. A string says why not."""
    why = no_tabs_reason(None)
    S = machines_module() if why is None else None
    if S is None:
        return "--machine: no other machines here (%s)" % (why or "oomph remote is not installed")
    wall = float(now) if now is not None else time.time()
    M = Machines(S.machines_dir(), S)
    M.refresh(wall - 30)
    mid, _ = start_tab(M, None, asked)
    if mid is None:
        return "no machine named %s: oomph remote list" % view.fit(asked, 32)
    if mid == "local":
        return load_model(span, now)
    got = []
    src = Source(oomph.LOG_DIR, got.append, clock=lambda: wall, machines=M, res=True)
    src.span, src.mid = span, mid
    src.step()      # a feed's first step reads the two newest days (the live first frame), its second the rest:
    src.step()      # one step drew only two days at --span inf (TOP-1)
    return at(got[-1], wall)
