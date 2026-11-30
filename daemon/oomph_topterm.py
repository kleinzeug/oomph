"""`oomph top`'s terminal (TOP-8, 1.16): what the terminal can do (colour, theme, glyphs), the input decoder (bytes to
keys), raw mode and the writer (Term), the probes, and `--ssh` (run it there and stay to restore this terminal).
Its names are oomph_top's too."""
import errno
import fcntl
import os
import re
import select
import signal
import subprocess
import sys
import time

import oomph
import oomph_view as view

CELLS_TERMINALS = ()        # TERM_PROGRAM values that seam at their default profile (04 §8): none so far


# ------------------------------------------------------------------ the terminal
def detect_color(opt, tty, env):
    if opt in ("truecolor", "256", "16"):
        return opt
    if opt == "never" or not tty or "NO_COLOR" in env or env.get("TERM", "") in ("dumb", "vt100", "vt220", ""):
        return "none"
    if env.get("COLORTERM", "").lower() in ("truecolor", "24bit") or env.get("TERM", "").endswith("-direct"):
        return "truecolor"
    if "256" in env.get("TERM", ""):
        return "256"
    return "16"


def detect_theme(opt, env):
    if opt in ("dark", "light"):
        return opt
    bg = env.get("COLORFGBG", "").split(";")[-1]
    return "light" if bg in ("7", "15") else "dark"


def detect_glyphs(opt, env):
    if opt in ("unicode", "cells", "ascii", "cp437"):
        return opt
    loc = env.get("LC_ALL") or env.get("LC_CTYPE") or env.get("LANG") or ""
    if loc and "UTF-8" not in loc.upper().replace("UTF8", "UTF-8"):
        return "ascii"
    if env.get("TERM") == "linux":      # the Linux console: its font has no eighth blocks (04 §3.11, T3)
        return "cp437"
    if env.get("TERM_PROGRAM") in CELLS_TERMINALS:
        return "cells"
    return "unicode"


def far_glyphs(opt, env, typed=None):
    """The glyph set --ssh asks the far side for. cp437 only when typed on this command line (`typed`): an
    oomph older than 1.13.4 refuses it (exit 2), so a detected Linux console, or cp437 remembered in
    top.json, asks for unicode, as 1.13.3 did."""
    g = detect_glyphs(opt, env)
    return "unicode" if g == "cp437" and typed != "cp437" else g


# ------------------------------------------------------------------ input: bytes → keys
ESC = "\x1b"
CSI_KEYS = {"A": "up", "B": "down", "C": "right", "D": "left", "H": "home", "F": "end", "Z": "shift-tab"}
TILDE = {"1": "home", "7": "home", "4": "end", "8": "end", "5": "pgup", "6": "pgdn", "3": "delete", "2": "insert",
         "11": "f1", "12": "f2", "13": "f3", "14": "f4", "15": "f5"}
SS3_KEYS = {"A": "up", "B": "down", "C": "right", "D": "left", "H": "home", "F": "end",
            "P": "f1", "Q": "f2", "R": "f3", "S": "f4"}
MODS = {"2": "shift-", "3": "alt-", "5": "ctrl-", "6": "ctrl-shift-"}
PASTE_WAIT = 2.0            # seconds without a byte that end a paste whose ESC [201~ never came
CTRL = {"\r": "enter", "\n": "enter", "\t": "tab", "\x7f": "backspace", "\x08": "backspace"}


class Decoder:
    """Bytes from the terminal → events, one at a time through `emit`: ("key", name), ("text", ch),
    ("paste", text), ("paste-too-long",), ("mouse", b, x, y, down), ("reply", kind, data). 04 §4.3.

    Mode-aware: in command mode a printable character is a key, in text mode (a field has the focus;
    `in_text()` is asked at every character) it is text. Works on bytes; UTF-8 is decoded only
    outside sequences and inside a paste. Sequences are consumed whole whatever their length: a CSI
    longer than any known one, an OSC or DCS string, a paste over 64 KB are swallowed to their end,
    never replayed as keys; a paste whose end does not come within PASTE_WAIT of its last byte is
    dropped (`paste-too-long`), so a torn one cannot swallow q and ctrl-c. A lone ESC is the Escape key once nothing follows it for `esc_wait`; the
    tail of a sequence that a slow link tore apart is recognised in command mode only, within a
    second after that ESC was reported. Time is an argument: tests never sleep."""

    def __init__(self, emit, in_text=lambda: False, esc_wait=0.05, tail_window=1.0, mouse=lambda: False):
        import codecs
        self.emit, self.in_text, self.mouse = emit, in_text, mouse
        self.esc_wait, self.tail_window = esc_wait, tail_window
        self.reads = 0
        self.utf8 = codecs.getincrementaldecoder("utf-8")("replace")
        self.state, self.seq, self.esc_at, self.tail_until = "ground", "", None, -1.0
        self.paste, self.overflow, self.prev_esc, self.skip = None, False, False, 0

    def tick(self, now):
        if self.state == "esc" and now - self.esc_at >= self.esc_wait:
            self.state = "ground"
            self.tail_until = now + self.tail_window
            self.emit(("key", "esc"))
        if self.state in ("csi", "ss3", "osc", "dcs", "x10") and now - self.esc_at >= 1.0:
            self.state, self.seq, self.overflow = "ground", "", False
        if self.state == "paste" and now - self.esc_at >= PASTE_WAIT:     # its end never came: dropped whole
            self.state, self.paste, self.overflow = "ground", None, False
            self.utf8.reset()
            self.emit(("paste-too-long",))

    def next_timeout(self):
        """When tick() has something to do (None: nothing pending)."""
        if self.state == "esc":
            return self.esc_at + self.esc_wait
        if self.state in ("csi", "ss3", "osc", "dcs", "x10"):
            return self.esc_at + 1.0
        if self.state == "paste":
            return self.esc_at + PASTE_WAIT
        return None

    def feed(self, data, now):
        self.tick(now)
        self.reads += 1
        for b in data:
            self._byte(b, now)

    def _byte(self, b, now):
        st = self.state
        if st == "x10":
            self.esc_at = now
            self.skip -= 1
            if self.skip <= 0:
                self.state = "ground"
            return
        if st in ("ground", "paste") and b >= 0x80:
            for ch in self.utf8.decode(bytes((b,))):
                self._char(ch, now)
            return
        if st not in ("ground", "paste"):
            self.utf8.reset()
        self._char(chr(b), now)

    def _char(self, ch, now):
        st = self.state
        if st in ("csi", "ss3", "osc", "dcs", "paste"):
            self.esc_at = now
        if st == "paste":
            self.paste += ch
            if self.paste.endswith(ESC + "[201~"):
                text = self.paste[:-6]
                if not self.overflow:
                    self.emit(("paste", "".join(c for c in text if c >= " " and c != "\x7f" and not "\x80" <= c <= "\x9f")))
                else:
                    self.emit(("paste-too-long",))
                self.state, self.paste, self.overflow = "ground", None, False
            elif len(self.paste) > 65536:
                self.paste, self.overflow = self.paste[-8:], True
            return
        if st == "ground":
            if ch == ESC:
                self.state, self.esc_at = "esc", now
            elif ch == "\x9b":
                self.state, self.seq, self.esc_at = "csi", "", now
            elif not self.in_text() and now < self.tail_until and ch in "[O]":
                self.state, self.seq, self.esc_at = {"[": "csi", "O": "ss3", "]": "osc"}[ch], "", now
                self.tail_until = -1.0
            elif ch in CTRL:
                self.emit(("key", CTRL[ch]))
            elif ch < " ":
                self.emit(("key", "ctrl-" + chr(ord(ch) + 96)))
            elif "\x80" <= ch <= "\x9f":
                pass
            else:
                self.emit(("text", ch) if self.in_text() else ("key", ch))
            return
        if st == "esc":
            self.seq = ""
            if ch == "[":
                self.state = "csi"
            elif ch == "O":
                self.state = "ss3"
            elif ch == "]":
                self.state = "osc"
            elif ch == "P":
                self.state = "dcs"
            elif ch == ESC:
                self.emit(("key", "esc"))
                self.esc_at = now
            else:
                self.state = "ground"
                if ch >= " ":
                    self.emit(("key", "alt-" + ch))
            return
        if st == "ss3":
            self.state = "ground"
            if ch in SS3_KEYS:
                self.emit(("key", SS3_KEYS[ch]))
            return
        if st == "csi":
            if "\x20" <= ch <= "\x3f":
                if len(self.seq) < 64:
                    self.seq += ch
                else:
                    self.overflow = True
            elif "\x40" <= ch <= "\x7e":
                self.state, over, self.overflow = "ground", self.overflow, False
                if not over:
                    self._csi(self.seq, ch)
            else:
                self.state, self.overflow = "ground", False
                self._byte(ord(ch), now)
            return
        if st in ("osc", "dcs"):
            if ch == "\x07" or (ch == "\\" and self.prev_esc):
                if not self.overflow:
                    self.emit(("reply", st, self.seq.rstrip(ESC)))
                self.state, self.overflow, self.prev_esc = "ground", False, False
                return
            self.prev_esc = ch == ESC
            if len(self.seq) < 256:
                self.seq += ch
            else:
                self.overflow = True

    def _csi(self, params, final):
        if final == "~":
            p = params.split(";")
            if p[0] == "200":
                self.state, self.paste = "paste", ""      # (esc_at: this sequence's last byte, just now)
            elif p[0] in TILDE:
                self.emit(("key", MODS.get(p[1], "") + TILDE[p[0]] if len(p) > 1 else TILDE[p[0]]))
            return
        if final == "M" and params == "":
            if self.mouse():
                self.state, self.skip = "x10", 3
            return
        if params.startswith("<") and final in "Mm":
            try:
                b, x, y = (int(v) for v in params[1:].split(";"))
            except ValueError:
                return
            self.emit(("mouse", b, x, y, final == "M"))
            return
        if params.startswith("?") and final == "c":
            self.emit(("reply", "da", params[1:]))
            return
        if final == "R" and ";" in params and not params.startswith("1;"):
            self.emit(("reply", "cpr", params))     # asked from row 2: "CSI 1;4R" is also a modified F3
            return
        if final in CSI_KEYS and not params.startswith("?"):
            p = params.split(";")
            mod = MODS.get(p[1], "") if len(p) > 1 else ""
            name = CSI_KEYS[final]
            self.emit(("key", name if not mod else (mod + name if name != "shift-tab" else name)))


# ------------------------------------------------------------------ the terminal
ENTER = "\x1b[?1049h\x1b[?25l\x1b[?7l\x1b[?2004h"
LEAVE = "\x1b[?2026l\x1b[?2004l\x1b[?1000l\x1b[?1006l\x1b[0m\x1b[?7h\x1b[?25h\x1b[?1049l"
SSH_LEAVE = LEAVE.replace("\x1b[?1049l", "\x1b[?1047l")     # back to the main screen, the cursor left alone
PROBE_GLYPH = "\x1b[2;1H∞─█\x1b[6n"          # "∞─█" from row 2, then where the cursor is
PROBE_REST = "\x1b]11;?\x1b\\\x1b[48;2;1;2;3m\x1bP$qm\x1b\\\x1b[0m\x1b[c"


class Leave(Exception):
    """SIGTERM or SIGHUP: unwinds even a write that is blocked on a stalled terminal."""


class Gone(Exception):
    """The terminal went away (end of input, EIO): leave without writing."""


class Term:
    """Raw mode, the alternate screen, and leaving them again on every way out, without waiting on a
    terminal that has stopped reading (04 §4.3)."""

    def __init__(self, fd_in, fd_out):
        import termios
        self.termios = termios
        self.fd_in, self.fd_out = fd_in, fd_out
        self.saved = termios.tcgetattr(fd_in)
        self.entered = False
        self.shown = None

    def enter(self, extra=""):
        import tty
        tty.setraw(self.fd_in, self.termios.TCSANOW)
        self.entered = True
        self.shown = None
        self.write(ENTER + extra)

    def restore(self):
        """Back to how the terminal was: pending output discarded, modes restored at once (never
        waiting for output to drain), the leave sequences written for at most 200 ms."""
        if not self.entered:
            return
        self.entered = False
        tc = self.termios
        try:
            tc.tcflush(self.fd_out, tc.TCOFLUSH)
        except (OSError, tc.error):
            pass
        try:
            tc.tcsetattr(self.fd_in, tc.TCSANOW, self.saved)
        except (OSError, tc.error):
            pass
        data, deadline = LEAVE.encode(), time.monotonic() + 0.2
        try:
            fl = fcntl.fcntl(self.fd_out, fcntl.F_GETFL)
            fcntl.fcntl(self.fd_out, fcntl.F_SETFL, fl | os.O_NONBLOCK)
        except OSError:
            return
        try:
            while data and time.monotonic() < deadline:
                try:
                    data = data[os.write(self.fd_out, data):]
                except BlockingIOError:
                    time.sleep(0.01)
                except OSError:
                    break
        finally:
            try:
                fcntl.fcntl(self.fd_out, fcntl.F_SETFL, fl)
            except OSError:
                pass

    def size(self):
        try:
            w, h = os.get_terminal_size(self.fd_out)
        except OSError:
            return 80, 24
        return (w or 80), (h or 24)

    def write(self, text):
        data = text.encode("utf-8", "replace")
        while data:
            try:
                data = data[os.write(self.fd_out, data):]
            except OSError as e:
                if e.errno in (errno.EIO, errno.EPIPE, errno.ENXIO, errno.EBADF):
                    self.entered = False            # nothing more can reach it
                    raise Gone()
                if e.errno == errno.EAGAIN:
                    select.select([], [self.fd_out], [], 1.0)
                    continue
                raise

    def present(self, frame, caps, extra=""):
        """Show `frame`: the difference to what is on screen (everything after forget())."""
        out = view.diff_ansi(self.shown, frame, caps)
        if out or extra:
            self.write(extra + out)
        self.shown = frame

    def forget(self):
        self.shown = None


# ------------------------------------------------------------------ --ssh: run it there, and stay
SSH_TARGET = re.compile(r"[A-Za-z0-9._:\[\]@%-]{1,255}")
NOT_INSTALLED = {121: "Darwin", 122: "Linux", 123: None}
TOO_OLD = 124               # the far side's oomph is older than the first full-screen one
NEEDS = (1, 9)


def ssh_command(target, port, remote_args):
    """The argument vector of `oomph top --ssh` (04 §5.2, with fixed options that keep the user's
    multiplexing, agent, forwardings and a RemoteCommand of ~/.ssh/config out of it and notice a
    dead link within about 15 s). The far side looks for oomph on its PATH, then where install.sh
    puts it, and otherwise exits with a code that says which system it is; an oomph whose `top`
    has no --ssh in its help is older than the full-screen one: exit TOO_OLD (no output: this
    terminal belongs to ssh until it exits). The remote words are this program's own
    enumerations: nothing to quote inside the single quotes."""
    a, c = " ".join(remote_args), oomph.CMD
    remote = ("exec /bin/sh -c 'if command -v %s >/dev/null 2>&1; then o=%s; "
              "elif [ -x /usr/local/bin/%s ]; then o=/usr/local/bin/%s; "
              "elif [ -x \"$HOME/.local/bin/%s\" ]; then o=\"$HOME/.local/bin/%s\"; "
              "else case $(uname -s) in Darwin) exit 121;; Linux) exit 122;; esac; exit 123; fi; "
              "case $(\"$o\" top --help 2>/dev/null) in *--ssh*) exec \"$o\" top %s;; esac; exit %d'"
              % (c, c, c, c, c, c, a, TOO_OLD))
    return (["ssh", "-t", "-o", "RequestTTY=force", "-o", "RemoteCommand=none", "-o", "ClearAllForwardings=yes",
             "-o", "ForwardAgent=no", "-o", "ControlMaster=no", "-o", "ControlPath=none",
             "-o", "ServerAliveInterval=5", "-o", "ServerAliveCountMax=2"] + (["-p", str(port)] if port else []) +
            ["--", target, remote])


def ssh_target_ok(target):
    if not SSH_TARGET.fullmatch(target or ""):
        return False
    user, _, host = target.rpartition("@")
    return bool(host) and not host.startswith("-") and not user.startswith("-")


def not_installed_text(target, rc):
    host = target.rpartition("@")[2]
    if rc == TOO_OLD:
        return ("%s on %s is older than %d.%d.0, the first with this dashboard.\n"
                "Update it there: Upgrade in the app, or git pull and ./build-app.sh in its clone."
                % (oomph.CMD, host, NEEDS[0], NEEDS[1]))
    system = NOT_INSTALLED[rc]
    head = "%s is not installed on %s." % (oomph.CMD, host)
    repo = "https://github.com/kleinzeug/oomph.git"
    if system == "Darwin":
        return head + ("\nInstall it there: git clone %s && cd %s && ./build-app.sh, then Activate in the app "
                       "(or sudo ./install.sh)." % (repo, oomph.CMD))
    if system == "Linux":
        return head + ("\nInstall it there: git clone %s && %s/linux/install.sh (no root; it puts %s in "
                       "~/.local/bin)." % (repo, oomph.CMD, oomph.CMD))
    return head + "\n%s does not run on that system yet." % oomph.BRAND


def run_ssh(target, port, remote_args, fd=0, out=None):
    """Runs `ssh -t` with this terminal and stays (04's review, major): it watches the link (ssh's
    keep-alive ends a dead one within about 15 s), puts this terminal back when ssh exits (a far side
    that died cannot), follows ssh into the background and out again, and passes SIGTERM and SIGHUP
    on. The far side leaves when its terminal hangs up (it unwinds even a blocked write)."""
    import termios
    out = out or sys.stdout
    try:
        saved = termios.tcgetattr(fd)
    except termios.error:
        saved = None
    got = []

    def on_signal(signum, frame):
        got.append(signum)
        try:
            p.send_signal(signum)
        except OSError:
            pass
    try:
        p = subprocess.Popen(ssh_command(target, port, remote_args))
    except OSError as e:
        sys.stderr.write("%s top --ssh: can't run ssh: %s\n" % (oomph.CMD, e.strerror or e))
        return 2
    old = {s: signal.signal(s, h) for s, h in ((signal.SIGINT, signal.SIG_IGN), (signal.SIGQUIT, signal.SIG_IGN),
                                                (signal.SIGTERM, on_signal), (signal.SIGHUP, on_signal))}
    rc = 255
    try:
        while True:
            try:
                pid, status = os.waitpid(p.pid, os.WUNTRACED)
            except InterruptedError:
                continue
            except ChildProcessError:
                break
            if os.WIFSTOPPED(status):           # ssh's ~^Z: go into the background with it
                os.kill(os.getpid(), signal.SIGSTOP)
                p.send_signal(signal.SIGCONT)
                continue
            rc = os.WEXITSTATUS(status) if os.WIFEXITED(status) else 128 + os.WTERMSIG(status)
            break
    finally:
        for s, h in old.items():
            signal.signal(s, h)
        if saved is not None:
            try:
                termios.tcsetattr(fd, termios.TCSANOW, saved)
            except termios.error:
                pass
    if (rc not in (0, 1, 2, TOO_OLD) and rc not in NOT_INSTALLED) or got:
        # the far side could not put the screen back (the link died under it): we do. ?1047l leaves the
        # alternate screen without restoring a cursor that, after a connection that never came up, nobody saved
        try:
            os.write(fd if os.isatty(fd) else 1, SSH_LEAVE.encode())
        except OSError:
            pass
    if rc in NOT_INSTALLED or rc == TOO_OLD:
        sys.stderr.write(not_installed_text(target, rc) + "\n")
        return 127
    if rc == 255 and not got:
        sys.stderr.write("%s top --ssh: the connection to %s ended (ssh exit 255)\n" % (oomph.CMD, target))
    return rc


def probe_quick(fd, wait=0.15):
    """Before handing the terminal to ssh: the background colour and 24-bit colour, asked and
    answered within `wait` (nothing is drawn: no glyph probe here). {theme?, color?}."""
    import termios
    import tty
    found = {}
    try:
        saved = termios.tcgetattr(fd)
    except termios.error:
        return found

    def emit(ev):
        if ev[0] != "reply":
            return
        kind, data = ev[1], ev[2]
        if kind == "osc" and data.startswith("11;"):
            mm = re.search(r"rgb:([0-9a-fA-F]{1,4})/([0-9a-fA-F]{1,4})/([0-9a-fA-F]{1,4})", data)
            if mm:
                r, g, b = (int(x, 16) / float(16 ** len(x) - 1) for x in mm.groups())
                found["theme"] = "light" if 0.2126 * r + 0.7152 * g + 0.0722 * b > 0.5 else "dark"
        elif kind == "dcs" and re.search(r"(^|[;:])2[;:]+1[;:]2[;:]3m", data):
            found["color"] = "truecolor"
        elif kind == "da":
            found["done"] = True
    dec = Decoder(emit)
    try:
        tty.setraw(fd, termios.TCSANOW)
        os.write(fd, PROBE_REST.encode())
        t0, heard = time.monotonic(), False
        while "done" not in found:
            # the answers within `wait`; a terminal that has begun to answer gets up to 0.5 s more for
            # the DA reply, which comes last: a late answer must not reach ssh's terminal while it echoes
            left = t0 + wait + (0.5 if heard else 0.0) - time.monotonic()
            if left <= 0:
                break
            r, _, _ = select.select([fd], [], [], left)
            if fd in r:
                data = os.read(fd, 4096)
                if not data:
                    break
                heard = True
                dec.feed(data, time.monotonic())
    except OSError:
        pass
    finally:
        try:
            termios.tcflush(fd, termios.TCIFLUSH)       # whatever arrived late, or half
        except termios.error:
            pass
        termios.tcsetattr(fd, termios.TCSANOW, saved)
    found.pop("done", None)
    return found
