"""oomph's wire protocol and its serving side (roadmap 01 §4.2, §5, §7). Sharing this machine (the share folders,
TLS, the peer gate, the TCP front ends, `oomph share`) is oomph_share since 1.16 (MACHINES-5); its names are this
module's too.

    oomph serve --stdio [--now T]          the protocol on stdin and stdout (what ssh runs)
    oomph serve --inetd [--now T]          one TLS connection on fd 0, as launchd hands it over
    oomph serve --listen HOST:PORT [--now T]   accept, start one --inetd per connection (tests;
                                           loopback unless sharing is on)
    oomph share on|off|pair|status|revoke|networks|allow|ai|reload|purge

answers for this machine, read only, from its two directories: the log directory (LOG_DIR, written
by the root logger) and the shared ledger directory (LEDGER_DIR, writable by everyone). Over a pipe
the transport is the authentication, so `hello` opens the session. Over TCP the connection first
passes the peer gate (nothing a refused peer sends is read), then TLS with the machine's
self-signed key, then `pair` (a one-time code shown here, proved without sending it) or `auth`
(the proof of a token issued at pairing). `--now` fixes the clock the server reports (tests).

The protocol: JSON-RPC 2.0, one compact JSON object per line, line lengths capped in both
directions. Everything that can grow travels zlib-compressed and base64-encoded inside a result,
in pages with a positional cursor [t, k] (the k-th row of time t, in file order), so no reply is
unbounded and every reply either moves the cursor or says `more: false`. Nothing either directory
holds is passed on whole: samples are slimmed (oomph.slim_sample), the current sample is rebuilt
from named fields (oomph.full_sample), ledger and history records from theirs, strings cut and
lists capped. One item too big for a page is skipped, counted and stepped over.

Sharing (macOS only: Linux machines are watched over SSH) is a second, optional LaunchDaemon,
local.oomph.share, that runs `serve --inetd` per connection as the role account _oomph, which has
a group of its own. Its state is split by owner: /Library/Application Support/oomph/share holds
root's config.json, cert.pem and key.pem (root:_oomph 640); run/ below it is the service's
(pairings, the active code, the summary). Two rules hold for every privileged step: root never
opens a path inside run/ (the `share` commands fork, become _oomph, and only then touch it), and
root never interprets a string the service or a viewer wrote, except an id matching ^c-[0-9a-f]{8}$.

A server run as root first becomes the user who ran sudo, else nobody, for good: no process running
as root opens anything in the shared ledger directory (H0), and a server needs no privilege at all.
Standard library only; Python 3.9.
"""
import base64
import contextlib
import fcntl
import gzip
import hashlib
import hmac
import ipaddress
import json
import math
import os
import pwd
import re
import secrets
import select
import signal
import socket
import stat
import subprocess
import sys
import time
import zlib

import oomph
from oomph_machines import PORT, CLIENT_ID, CODE_ALPHABET, _UNSAFE, clean, norm_code  # noqa: F401  (MACHINES-5)


def _ssl():
    """ssl, imported at the first TLS use, never by `oomph top`, which loads this module for its tabs (its memory
    budget, 1.14.2); None in a Python built without it (--stdio still works)."""
    try:
        import ssl
    except ImportError:
        return None
    return ssl


PROTO = (2, 2)                       # the protocol versions this code speaks: 2 from 1.16.0, whose ledger, day
                                     # files and history differ (a minor is a format line); a 1.15 peer is told
                                     # which side to upgrade
CAPS = ("samples", "events", "incidents", "ledger", "full", "files")   # what this server offers (`broker`: later)
FULL_S = 86400                       # `samples` with `full` (R2): a window of at most a day
INCIDENT_FILES = ("syslog.txt",)     # what `incident_file` serves of an incident's folder (R2), by name
FILE_CHUNK = 192 << 10               # ... in chunks of this many bytes
FILE_CAP = 8 << 20                   # ... of at most this many
AI_CAP = "ai"                        # in caps only when this machine allows AI analysis of its data (D7; off by default)
ROLE = "_oomph"                      # the share service's account and its group of its own (macOS)
LABEL = "local.oomph.share"
SHARE_PLIST = "/Library/LaunchDaemons/%s.plist" % LABEL
HANDSHAKE_S = 10                     # gate, TLS, hello and pair or auth: all within this
WARM_S = 90                          # share on waits this long at most for the service's first start
PAIR_S = 600                         # a pairing code lives this long ...
PAIR_TRIES = 5                       # ... and survives this many wrong proofs
PAUSE_S = 1.0                        # every failed pair or auth waits this long before it answers
PBKDF2_ROUNDS = 200000
MAX_HANDSHAKES = 4                   # connections still before authentication, at once ...
MAX_PER_ADDR = 3                     # ... from one address ...
MAX_VIEWERS = 8                      # ... and authenticated viewers
ALLOW_MIN = {4: 8, 6: 32}            # `share allow`: the widest range, by IP version (1.14.1)
ALLOW_V4_IN_V6 = (("2001::/32", "Teredo"), ("2002::/16", "6to4"), ("64:ff9b::/96", "NAT64"),
                  ("64:ff9b:1::/48", "NAT64"), ("::ffff:0:0/96", "IPv4-mapped"))  # IPv6 ranges that stand for IPv4 hosts
WRITE_S = 30                         # a peer that does not read for this long is dropped
CIPHERS = "ECDHE-ECDSA-AES256-GCM-SHA384:ECDHE-ECDSA-CHACHA20-POLY1305:ECDHE-ECDSA-AES128-GCM-SHA256"
LINE_PRE = 4 << 10                   # a client's line before the session is open ...
LINE_IN = 64 << 10                   # ... and after
LINE_OUT = 1 << 20                   # a server's line
PAGE = 256 << 10                     # compressed bytes of a page at most (max_bytes)
INFLATE = 16 << 20                   # what a page may inflate to
ITEM = {"sample_raw": 512 << 10,     # a sample line as logged; a longer one is skipped
        "sample": 64 << 10,          # ... once slimmed
        "full": 128 << 10,           # ... or rebuilt whole for a report (report_sample)
        "record": 16 << 10,          # an event or a reservation record
        "incident": 256 << 10,       # an incident.json
        "current": 512 << 10}        # current.json
SNAPSHOT = 256 << 10                 # the ledger snapshot, compressed
IDLE_S = 120                         # a server closes after this long without a frame
CPU_S = (120, 6 * 3600)              # a TCP connection's CPU seconds: until authenticated, and in all
RSS_CAP = 96 << 20                   # ... and leaves after a request that made it grow by more than this
RETENTION_DAYS = 14
STREAMS = ("samples", "events", "ledger", "incidents")
ERR = {"parse": -32700, "invalid": -32600, "method": -32601, "params": -32602, "busy": -32000,
       "unauth": -32001, "auth": -32010, "pair": -32011, "proto": -32020, "large": -32030, "retention": -32040}
INCIDENT_ID = re.compile(r"\d{8}-\d{6}")
DAY_FILE = re.compile(r"samples-(\d{4}-\d{2}-\d{2})\.jsonl(\.gz)?")
# Characters that never reach a file or a screen from the wire: C0 and C1 controls, the
# bidirectional controls and the line and paragraph separators (roadmap 01 §4.3).


class Closed(Exception):
    """The other end closed the stream, or sent a line longer than the limit."""


class RPCError(Exception):
    def __init__(self, code, message, data=None):
        Exception.__init__(self, message)
        self.code, self.message, self.data = code, message, data


# ------------------------------------------------------------------ framing
def dumps(obj):
    """One line of the protocol (and of a mirror): compact, ASCII, no NaN, no newline inside."""
    return json.dumps(obj, separators=(",", ":"), allow_nan=False).encode()


def pack(lines):
    """Rows (bytes, one JSON object each) as a page's `data`: zlib, then base64."""
    return base64.b64encode(zlib.compress(b"\n".join(lines), 6)).decode()


def unpack(data, cap=INFLATE):
    """A page's rows, inflated to at most `cap` bytes; ValueError for anything else."""
    if not isinstance(data, str) or len(data) > LINE_OUT:
        raise ValueError("not a page")
    raw = base64.b64decode(data.encode(), validate=True)
    d = zlib.decompressobj()
    out = d.decompress(raw, cap)
    if d.unconsumed_tail or not d.eof:
        raise ValueError("a page inflates past %d bytes" % cap)
    return out.split(b"\n") if out else []


class FdStream:
    """A pipe or a terminal's descriptor, as Lines reads it and serve() writes it."""

    def __init__(self, fd):
        self.fd = fd

    def fileno(self):
        return self.fd

    def recv(self, timeout):
        """Bytes; b"" at the end of the stream; None when nothing came within `timeout` (None:
        wait for ever)."""
        if not select.select([self.fd], [], [], timeout)[0]:
            return None
        return os.read(self.fd, 1 << 16)

    def send(self, data):
        write_all(self.fd, data)

    def pending(self):
        return False


class SockStream:
    """A socket, plain or TLS. A TLS socket can hold decrypted bytes that select() does not see
    (pending()), and a record that has begun may take a moment to arrive whole: recv() then says
    None and the caller looks again. A peer that does not take what is sent within WRITE_S is
    dropped (Closed)."""

    def __init__(self, sock):
        self.sock = sock

    def fileno(self):
        return self.sock.fileno()

    def pending(self):
        p = getattr(self.sock, "pending", None)
        try:
            return bool(p and p())
        except (OSError, ValueError):
            return False

    def recv(self, timeout):
        if not self.pending():
            if not select.select([self.sock], [], [], timeout)[0]:
                return None
        self.sock.settimeout(1.0)
        try:
            return self.sock.recv(1 << 16)
        except socket.timeout:
            return None
        except OSError as e:  # the TLS layer's want-read is an OSError too
            tls = sys.modules.get("ssl")  # a want-read comes only from a TLS socket: ssl is loaded then
            if tls is not None and isinstance(e, tls.SSLWantReadError):
                return None
            return b""

    def send(self, data):
        self.sock.settimeout(WRITE_S)
        try:
            self.sock.sendall(data)
        except socket.timeout:
            raise Closed("the other end does not read")


def _stream(x):
    return x if hasattr(x, "recv") else FdStream(x)


class Lines:
    """Lines from a stream (a descriptor, or a SockStream), each at most `cap` bytes, read without
    blocking past a deadline. read() returns a line without its newline, None when `timeout`
    passed first, and raises Closed at the end of the stream or for a line longer than `cap`."""

    def __init__(self, src, cap):
        self.src, self.cap, self.buf, self.eof = _stream(src), cap, b"", False

    @property
    def fd(self):
        return self.src.fileno()

    def buffered(self):
        """Whether a whole line is already waiting (select() on the descriptor would not say)."""
        return b"\n" in self.buf

    def read(self, timeout=None):
        deadline = None if timeout is None else time.monotonic() + timeout
        tried = False  # a timeout of 0 still reads what is there once
        while True:
            i = self.buf.find(b"\n")
            if i >= 0:
                line, self.buf = self.buf[:i], self.buf[i + 1:]
                if len(line) > self.cap:
                    raise Closed("a line longer than %d bytes" % self.cap)
                return line
            if len(self.buf) > self.cap:
                raise Closed("a line longer than %d bytes" % self.cap)
            if self.eof:
                raise Closed("end of stream")
            left = None if deadline is None else deadline - time.monotonic()
            if left is not None and left <= 0 and tried and not self.src.pending():
                return None
            tried = True
            b = self.src.recv(None if left is None else max(0.0, left))
            if b is None:
                continue
            if not b:
                self.eof = True
                if self.buf:  # a last line without its newline is not a frame
                    raise Closed("end of stream inside a line")
            self.buf += b


def write_all(fd, data):
    view = memoryview(data)
    while view:
        view = view[os.write(fd, view):]


# ------------------------------------------------------------------ what leaves the machine
def scrub(v, cut=200, depth=4, n=64):
    """Any JSON value reduced to what may travel: objects with string keys (at most n of them),
    lists of at most n items, finite numbers, bools, None and strings cut to `cut` characters,
    nothing nested deeper than `depth`. Used where a record's shape is the logger's own
    (events, an incident's summary); named fields are used everywhere else."""
    if isinstance(v, dict):
        if depth <= 0:
            return None
        return {k[:64]: scrub(x, cut, depth - 1, n) for k, x in list(v.items())[:n] if isinstance(k, str)}
    if isinstance(v, list):
        return [scrub(x, cut, depth - 1, n) for x in v[:n]] if depth > 0 else None
    if isinstance(v, str):
        return v[:cut]
    if isinstance(v, bool) or v is None:
        return v
    if isinstance(v, (int, float)) and oomph._num(v, -1e18, 1e18):
        return v
    return None


# `user`: the account that asked, which a Linux tab shows once several accounts hold reservations (03 §3.9; 1.13.3)
LEASE_FIELDS = ("key", "id", "state", "gb", "purpose", "project", "ttl", "requested", "seen", "granted", "expires",
                "used_gb", "peak_gb", "baseline_gb", "note", "user")
FINISHED_FIELDS = ("key", "id", "purpose", "project", "gb", "holder", "peak_gb", "outcome", "requested", "granted",
                   "ended", "waited_s", "held_s", "user")
RECORD_FIELDS = ("event", "t", "key", "id", "purpose", "project", "holder", "gb", "requested", "granted", "ended",
                 "outcome", "peak_gb", "used_gb", "expires", "change", "backfilled", "waited_s", "held_s", "user")
INCIDENT_FIELDS = ("id", "start", "start_iso", "last_trigger", "open", "end", "end_iso", "opened_by", "continues",
                   "quiet", "repeats", "more")


# A lease's and a record's resources besides memory (1.15.4): until 1.15.3 only gb travelled, and another machine's
# GPU, core, disk and network grants read as "0.0G" or "waiting" in its tab. Each is the ledger's own validator
# (oomph.V2_LEASE, V2_RECORD): what a reader here would keep of the file, nothing else.
LEASE_V2 = ("v", "res", "res_granted", "waiting_on", "hold", "agent")
RECORD_V2 = ("v", "res", "peak", "agent")


def _hashed(x):
    """A network's key as it may leave the machine (oomph_traffic.public_id: a router's MAC never travels), else
    None; any other value unchanged."""
    return oomph._T().public_id(x)


def _private_out(res):
    """A `res` with every network key replaced by its public id (dropped where there is none): a lease's parts
    (net, net_up: `network`) and a record's amounts (`net_network`)."""
    if not isinstance(res, dict):
        return res
    out = {}
    for k, v in res.items():
        if isinstance(v, dict) and "network" in v:
            v = {f: x for f, x in v.items() if f != "network"}
            h = _hashed(res[k]["network"])
            if h:
                v["network"] = h
        elif k == "net_network":
            v = _hashed(v)
            if not v:
                continue
        out[k] = v
    return out


def _v2(src, out, keys, checks):
    got = oomph._checked(src, {}, {k: checks[k] for k in keys})
    if "res" in got:
        got["res"] = _private_out(got["res"])
    if "peak" in got:
        got["peak"] = _private_out(got["peak"])
    out.update(got)
    return out


def _segments(x):
    out = []
    for s in (oomph._segments(x) or [])[:64]:
        out.append({"t": s["t"], "gb": s["gb"]})
        if s.get("res"):
            r = _private_out(s["res"])
            if r:
                out[-1]["res"] = r
    return out


def _named(src, keys, cut=200):
    out = oomph._fields(src, keys, cut)
    if "segments" in src:
        segs = _segments(src["segments"])
        if segs:
            out["segments"] = segs
    return out


def lease_out(r):
    """A live lease (checked by oomph._valid_lease) as it may leave the machine."""
    out = _v2(r, _named(r, LEASE_FIELDS), LEASE_V2, oomph.V2_LEASE)
    h = r.get("holder") or {}
    out["holder"] = oomph._fields(h, ("pid", "start", "kind"), 64)
    return out


def finished_out(h):
    return _v2(h, _named(h, FINISHED_FIELDS), RECORD_V2, oomph.V2_RECORD)


def record_out(rec):
    return _v2(rec, _named(rec, RECORD_FIELDS), RECORD_V2, oomph.V2_RECORD)


def incident_out(inc):
    """An incident.json as it may leave the machine: its named fields, reasons as kind, desc and
    t, a quiet incident's cgroups (Linux, 03 §5.6: `quiet` keeps it out of every viewer's news), the
    summary scrubbed."""
    out = oomph._fields(inc, INCIDENT_FIELDS, 200)
    if isinstance(inc.get("cgroups"), list):
        out["cgroups"] = [oomph._fields(c, ("name", "ooms", "first", "last"), 200) for c in inc["cgroups"][:20]
                          if isinstance(c, dict)]
    out["reasons"] = [oomph._fields(r, ("kind", "desc", "t"), 200)
                      for r in (inc.get("reasons") if isinstance(inc.get("reasons"), list) else [])[:64]
                      if isinstance(r, dict)]
    if isinstance(inc.get("summary"), dict):
        out["summary"] = scrub(inc["summary"], 200, 4, 64)
    return out


# The full samples of a report window another machine asks for (R2, roadmap 01 §4.8): oomph.FULL_LISTS' named
# fields, and the disks with what a report's panels draw: names and sizes, never mount paths
REPORT_DISKS = (16, ("id", "name", "kind", "total_gb", "free_gb", "low_gb", "crit_gb", "watch", "roles"))


def report_sample(s):
    """A logged sample as it may leave the machine for a report rendered elsewhere (`samples` with
    `full`, R2): the full sample's named fields, plus the disks (REPORT_DISKS)."""
    out = oomph.full_sample(s)
    cap, keys = REPORT_DISKS
    v = oomph._block(s.get("disks"), cap, keys, oomph.LIMITS["str"])
    if v is not oomph._NOT:
        out["disks"] = v
    return out


# ------------------------------------------------------------------ reading the directories
def _open_regular(path):
    """A file object for a regular file at `path`, never through a link, never blocking; None
    otherwise."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except OSError:
        return None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            os.close(fd)
            return None
    except OSError:
        os.close(fd)
        return None
    return os.fdopen(fd, "rb")


def _open_in_incident(log_dir, iid, name):
    """_open_regular of `name` in log_dir/incidents/iid, reached through the descriptors of incidents/ and of
    the incident's folder, none of them a link (the logger's account could have put one there, or swap one in
    since the folder was listed: 03 §12.3, as oomph.open_incident_file). None otherwise."""
    fds = []
    try:
        fl = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK
        fds.append(os.open(os.path.join(log_dir, "incidents"), fl))
        fds.append(os.open(iid, fl, dir_fd=fds[-1]))
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=fds[-1])
    except OSError:
        return None
    finally:
        for x in fds:
            os.close(x)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            os.close(fd)
            return None
    except OSError:
        os.close(fd)
        return None
    return os.fdopen(fd, "rb")


def file_lines(path, cap):
    """The lines of a log file (plain or gzipped), each without its newline, or None for a line
    longer than `cap` (skipped whole, never held). A last line without a newline is still being
    written and is left for the next look."""
    f = _open_regular(path)
    if f is None:
        return
    try:
        src = gzip.GzipFile(fileobj=f) if path.endswith(".gz") else f
        while True:
            try:
                line = src.readline(cap + 1)
            except (OSError, EOFError, zlib.error):
                return
            if not line:
                return
            if line.endswith(b"\n"):
                yield line[:-1]
                continue
            if len(line) <= cap:
                return  # the partial last line
            while line and not line.endswith(b"\n"):  # too long: skip to its end
                try:
                    line = src.readline(1 << 16)
                except (OSError, EOFError, zlib.error):
                    return
            yield None
    finally:
        f.close()


def _untrusted(line):
    return None if line is None else oomph.loads_untrusted(line)


def _day(t):
    return time.strftime("%Y-%m-%d", time.localtime(t))


def _day_before(day):
    return time.strftime("%Y-%m-%d", time.localtime(time.mktime(time.strptime(day, "%Y-%m-%d")) - 43200))


def _day_after(day):
    return time.strftime("%Y-%m-%d", time.localtime(time.mktime(time.strptime(day, "%Y-%m-%d")) + 129600))


class Server:
    """One session's answers, from a log directory and a ledger directory. handle() takes a
    request and returns its response (None for a notification); poll() returns the notifications
    a subscription has due. It keeps no file open between calls."""

    def __init__(self, log_dir=None, ledger_dir=None, now=None, session=None, ai=None, ai_watch=None):
        self.log_dir = log_dir or oomph.LOG_DIR
        self.ledger_dir = ledger_dir or oomph.LEDGER_DIR
        self.fixed_now = now
        self.open = False
        self.subscribed = set()
        self.tail = {}
        self.ledger_sent, self.ledger_due, self.ledger_hist = (None, -1e9), False, False   # MACHINES-4
        self.session = session          # a Session over TLS (pair or auth needed); None over a pipe
        self.ai = ai_allowed() if ai is None else ai
        self.ai_watch = ai_watch        # over a pipe (SSH): an AiWatch, so `share ai off` reaches the session
        self.cn = self.sn = None        # the nonces of this connection's hello (TLS)

    def now(self):
        return self.fixed_now if self.fixed_now is not None else time.time()

    def path(self, name):
        return os.path.join(self.log_dir, name)

    # -- requests
    def handle(self, req):
        if not isinstance(req, dict) or req.get("jsonrpc") != "2.0" or not isinstance(req.get("method"), str):
            return _error(None, ERR["invalid"], "invalid request")
        rid = req.get("id")
        if not (rid is None or isinstance(rid, (int, str)) and not isinstance(rid, bool)):
            return _error(None, ERR["invalid"], "invalid id")
        params = req.get("params", {})
        if not isinstance(params, dict):
            return _error(rid, ERR["params"], "params must be an object")
        fn = getattr(self, "rpc_" + req["method"], None) if re.fullmatch(r"[a-z_]{1,32}", req["method"]) else None
        try:
            if fn is None or req["method"] in ("pair", "auth", "unpair") and self.session is None:
                raise RPCError(ERR["method"], "method not found")
            if not self.open and req["method"] not in ("hello", "pair", "auth"):
                raise RPCError(ERR["unauth"], "say hello first" if self.session is None else "not authenticated")
            result = fn(params)
        except RPCError as e:
            return _error(rid, e.code, e.message, e.data)
        except (OSError, ValueError, TypeError, KeyError, RecursionError, MemoryError) as e:
            return _error(rid, -32603, "internal error: %s" % type(e).__name__)
        if rid is None:
            return None
        return {"jsonrpc": "2.0", "id": rid, "result": result}

    def rpc_hello(self, p):
        pr = p.get("proto")
        if not (isinstance(pr, list) and len(pr) == 2 and all(isinstance(x, int) and not isinstance(x, bool) for x in pr)):
            raise RPCError(ERR["params"], "proto: [min, max]")
        v = min(pr[1], PROTO[1])
        if v < max(pr[0], PROTO[0]):
            raise RPCError(ERR["proto"], "protocol not supported", {"min": PROTO[0], "max": PROTO[1]})
        if self.session is None:
            self.open = True
            return {"proto": v, "nonce": base64.b64encode(os.urandom(16)).decode(), "auth": ["transport"],
                    "machine": self.machine()}
        # Over TLS nothing about the machine before authentication, and the same answer whether
        # or not a code is active (roadmap 01 §5.3).
        cn = _b64(p.get("nonce"), 16)
        if cn is None:
            raise RPCError(ERR["params"], "nonce: 16 bytes, base64")
        self.open, self.cn, self.sn = False, cn, os.urandom(16)
        return {"proto": v, "nonce": base64.b64encode(self.sn).decode(), "auth": ["token", "pair"]}

    def rpc_pair(self, p):
        """First contact: the client proves it knows the code shown here, bound to the certificate
        it saw; a server that knows the code too and holds that certificate proves it back. One
        failure for everything (-32011, after the same pause)."""
        cn, self.cn = self.cn, None  # one proof per hello, right or wrong
        if cn is None:
            raise RPCError(ERR["unauth"], "say hello first")
        # a full house is told only to a proof that holds (Session.pair), and costs it no try
        r = self.session.pair(_b64(p.get("mac"), 32), cn, self.sn, viewer_name(p.get("name")))
        if r == "busy":
            raise RPCError(ERR["busy"], "too many viewers")
        if r is None:
            raise RPCError(ERR["pair"], "pairing failed")
        kp, client, token = r
        mac = proof(kp, b"server", cn, self.sn, self.session.fp)
        self.open = True
        return {"mac": base64.b64encode(mac).decode(), "client": client, "token": base64.b64encode(token).decode(),
                "machine": self.machine()}

    def rpc_auth(self, p):
        """Every later connection: the client proves it holds the token issued at pairing,
        without sending it. Unknown client and wrong proof are one answer (-32010)."""
        cn, self.cn = self.cn, None  # one proof per hello, right or wrong
        if cn is None:
            raise RPCError(ERR["unauth"], "say hello first")
        cid = p.get("client")
        cid = cid if isinstance(cid, str) and CLIENT_ID.fullmatch(cid) else None
        ok = self.session.auth(cid, _b64(p.get("mac"), 32), cn, self.sn)
        if ok == "busy":
            raise RPCError(ERR["busy"], "too many viewers")
        if ok is not True:
            raise RPCError(ERR["auth"], "authentication failed")
        self.open = True
        return {"machine": self.machine()}

    def rpc_unpair(self, p):
        """The one method that changes anything here, and only the caller's own pairing."""
        self.session.unpair()
        self.open = False
        return {}

    def rpc_ping(self, p):
        return {"now": self.now(), "last": self.newest()[0]}

    def rpc_samples(self, p):
        """A page of samples after the cursor, up to `to`: slimmed, or with `full` (R2: a window of at
        most FULL_S, for a report drawn on the viewer) rebuilt from the named fields of a full sample."""
        after, to, cap = _cursor(p.get("after", [0, 0])), _time(p.get("to")), _max_bytes(p.get("max_bytes"))
        if after is None or to is None:
            raise RPCError(ERR["params"], "samples: after [t, k], to t")
        full = p.get("full", False)
        if not isinstance(full, bool) or full and not (0 < after[0] and to - after[0] <= FULL_S):
            raise RPCError(ERR["params"], "samples: full is true or false, and a full window at most %d s" % FULL_S)
        make, item = (report_sample, ITEM["full"]) if full else (oomph.slim_sample, ITEM["sample"])
        oldest = self.oldest()
        if oldest is not None and to < oldest - 1:
            raise RPCError(ERR["retention"], "older than retention", {"oldest": oldest})
        files = self.day_files()
        first = _day_before(_day(after[0])) if after[0] > 0 else ""
        last = _day_after(_day(to))
        files = [(d, f) for d, f in files if first <= d <= last]

        def row_payload(s):
            b = dumps(make(s))
            return b if len(b) <= item else None

        def full_payload(path):
            """A full row's payload with its process lists from the day's process file (ARCH-10, 1.16.0), read for
            the page's window (at most FULL_S) when the page first takes a row of this day."""
            by_t = []

            def pay(s):
                if not by_t:
                    by_t.append(_procs_by_t(path, after[0] - 1, to + 1))
                p = by_t[0].get(s.get("t")) or {}
                return row_payload(dict(s, **{k: v for k, v in p.items() if k in oomph.PROC_LISTS and k not in s}))
            return pay

        def rows():
            # MACHINES-3: a row's time from its first bytes (the logger writes `{"t":NUMBER,` first); the whole row is
            # parsed and slimmed only when the page takes it (a payload thunk). A row without that strict prefix is
            # parsed at once, as before; one that the full parse then refuses is dropped from the page
            for d, path in files:
                payload = full_payload(path) if full else row_payload
                for line in file_lines(path, ITEM["sample_raw"]):
                    if line is None:
                        yield None, d, None  # too long to look at: not a row anyone can name
                        continue
                    m = _T_PREFIX.match(line, 0, 48)
                    if m:
                        t = float(m.group(1))
                        if oomph._t(t):
                            yield t, d, (lambda line=line, t=t, pay=payload: _full_row(line, t, pay))
                        continue
                    s = _untrusted(line)
                    if not isinstance(s, dict) or not oomph._t(s.get("t")):
                        continue
                    yield s["t"], d, payload(s)
        page = _page(rows, after, to, cap, day_counted=True)
        vouch = self.vouch()
        page["to"] = page.pop("last_t") if page["more"] else min(to, vouch)
        return page

    def rpc_events(self, p):
        after, cap = _cursor(p.get("after", [0, 0])), _max_bytes(p.get("max_bytes"))
        if after is None:
            raise RPCError(ERR["params"], "events: after [t, k]")

        def rows():
            for name in ("events.jsonl.1", "events.jsonl"):
                for line in file_lines(self.path(name), ITEM["record"]):
                    e = _untrusted(line)
                    if line is None:
                        yield None, None, None
                    elif isinstance(e, dict) and oomph._t(e.get("t")):
                        b = dumps(scrub(e))
                        yield e["t"], None, (b if len(b) <= ITEM["record"] else None)
        page = _page(rows, after, None, cap)
        page["to"] = page.pop("last_t")
        return page

    def rpc_reservations(self, p):
        after, cap = _cursor(p.get("after", [0, 0])), _max_bytes(p.get("max_bytes"))
        if after is None:
            raise RPCError(ERR["params"], "reservations: after [t, k]")
        data = self.ledger_file(oomph.HISTORY_FILE, oomph.LIMITS["history"], tail=True)

        def rows():
            for line in (data or b"").split(b"\n"):
                if len(line) > ITEM["record"]:
                    yield None, None, None
                    continue
                rec = oomph._valid_finished(oomph.loads_untrusted(line), log=True) if line else None
                if rec:
                    t = rec.get("t") if oomph._t(rec.get("t")) else oomph._rec_time(rec)
                    b = dumps(record_out(rec))
                    yield t, None, (b if len(b) <= ITEM["record"] else None)
        page = _page(rows, after, None, cap)
        page["to"] = page.pop("last_t")
        return page

    def _snapshot(self):
        """The ledger as it travels: leases, state and its short history (MACHINES-4: the live note builds it
        once, not packed, unpacked and parsed again)."""
        L = oomph._valid_ledger(oomph.loads_untrusted(self.ledger_file("ledger.json", oomph.LIMITS["ledger"])))
        if L is None:
            return {"leases": [], "state": {}, "history": []}
        return {"leases": [lease_out(r) for r in L["leases"]][:oomph.LIMITS["leases_n"] * 4],
                "state": {k: v for k, v in L["state"].items() if isinstance(k, str)},
                "history": [finished_out(h) for h in L["history"]]}

    def rpc_ledger(self, p):
        snap = self._snapshot()
        truncated = 0
        while True:
            data = pack([dumps(snap)])
            if len(data) * 3 // 4 <= SNAPSHOT or not snap["history"]:
                break
            cut = max(1, len(snap["history"]) // 4)
            snap["history"], truncated = snap["history"][cut:], truncated + cut
        if len(data) * 3 // 4 > SNAPSHOT:
            raise RPCError(ERR["large"], "the ledger is too large to send")
        return {"enc": "zlib+b64", "data": data, "to": self.now(), "truncated": truncated}

    def rpc_incidents(self, p):
        after, cap = p.get("after", ""), _max_bytes(p.get("max_bytes"))
        if not (after == "" or isinstance(after, str) and INCIDENT_ID.fullmatch(after)):
            raise RPCError(ERR["params"], "incidents: after is an incident id")
        ids = self.incident_ids()
        lines, skipped, nxt, more, size = [], 0, after, False, 0
        for iid in [i for i in ids if i > after]:
            inc = self.incident(iid)
            b = dumps(incident_out(inc)) if isinstance(inc, dict) else None
            if b is None or len(b) > ITEM["incident"]:
                skipped += 1
                nxt = iid
                continue
            if lines and size + len(b) > cap * 4:
                more = True
                break
            lines.append(b)
            size += len(b) + 1
            nxt = iid
        open_now = [i for i in ids[-30:] if (self.incident(i) or {}).get("open") is True]  # quiet ones too: a mirror
        # fetches an open incident again until it closes, and a quiet one grows (viewers leave it out by its flag)
        return {"enc": "zlib+b64", "data": pack(lines), "n": len(lines), "next": nxt, "more": more,
                "skipped": skipped, "open": open_now}

    def rpc_incident_file(self, p):
        """A chunk of a file of an incident's folder (R2): `id` an incident id, `name` one of
        INCIDENT_FILES, `after` a byte offset. Read as a regular file, never through a link, at most
        FILE_CAP bytes of it; {"enc", "data", "next", "more", "size"}."""
        iid, name, after = p.get("id"), p.get("name"), p.get("after", 0)
        if not (isinstance(iid, str) and INCIDENT_ID.fullmatch(iid) and name in INCIDENT_FILES and
                isinstance(after, int) and not isinstance(after, bool) and 0 <= after <= FILE_CAP):
            raise RPCError(ERR["params"], "incident_file: id, name (%s), after a byte offset" % ", ".join(INCIDENT_FILES))
        if iid not in self.incident_ids():
            raise RPCError(ERR["params"], "no such incident")
        f = _open_in_incident(self.log_dir, iid, name)
        if f is None:
            return {"enc": "zlib+b64", "data": pack([]), "next": 0, "more": False, "size": None}
        with f:
            size = os.fstat(f.fileno()).st_size
            f.seek(after)
            chunk = f.read(max(0, min(FILE_CHUNK, FILE_CAP - after)))
        nxt = after + len(chunk)
        return {"enc": "zlib+b64", "data": base64.b64encode(zlib.compress(chunk, 6)).decode(), "next": nxt,
                "more": nxt < min(size, FILE_CAP), "size": size}

    def rpc_subscribe(self, p):
        streams = p.get("streams", list(STREAMS))
        if not (isinstance(streams, list) and all(s in STREAMS for s in streams)):
            raise RPCError(ERR["params"], "streams: any of %s" % ", ".join(STREAMS))
        self.subscribed = set(streams)
        self.tail = self.marks()
        cur, skipped = self.current()
        return {"current": cur, "current_skipped": skipped, "last": [self.newest()[0], 1]}

    # -- the machine
    def current(self):
        """(the full current sample or None, whether it was skipped as too large)"""
        f = _open_regular(self.path("current.json"))
        if f is None:
            return None, False
        with f:
            data = f.read(ITEM["current"] + 1)
        if len(data) > ITEM["current"]:
            return None, True
        s = oomph.loads_untrusted(data)
        return (oomph.full_sample(s), False) if isinstance(s, dict) and oomph._t(s.get("t")) else (None, False)

    def machine(self):
        """What this machine says about itself (roadmap 01 §5.3): from the logger's machine block
        in current.json, this code's version, the clock and the history it keeps."""
        cur, _ = self.current()
        d = (cur or {}).get("daemon") or {}
        m = dict(d.get("machine") or {})
        m.pop("virt", None)
        host = clean(socket.gethostname(), 64)
        out = {"id": m.get("id"), "name": m.get("name") or host.split(".")[0] or None, "host": host,
               "os": m.get("os") or ("macos" if sys.platform == "darwin" else "linux")}
        for k in ("os_version", "arch", "kind", "kernel", "cpus", "measures"):
            if k in m:
                out[k] = m[k]
        off = time.localtime(self.now()).tm_gmtoff
        out["logs"] = self.logs(cur)
        out.update(ram_gb=(cur or {}).get("ram_gb"), version=oomph.VERSION, logger=d.get("version"),
                   interval=d.get("interval") if oomph._num(d.get("interval"), 1, 3600) else 30,
                   tz="%s%02d:%02d" % ("-" if off < 0 else "+", abs(off) // 3600, abs(off) % 3600 // 60),
                   retention_days=RETENTION_DAYS, oldest=self.oldest(), now=self.now(),
                   caps=self.caps())
        return out

    def logs(self, cur):
        """Whether this machine's logs can be served (roadmap §4.3, from 03): `ok` (a logger's current
        sample), `denied` (its folder is there, but this account may not read it), `absent` (no logger has
        written here: a Linux machine with oomph for agents only)."""
        if cur is not None:
            return "ok"
        try:
            os.listdir(self.log_dir)
        except PermissionError:
            return "denied"
        except OSError:
            return "absent"
        return "denied" if os.path.exists(self.path("current.json")) and not os.access(self.path("current.json"), os.R_OK) \
            else "absent"

    def caps(self):
        return list(CAPS) + ([AI_CAP] if self.ai else [])

    def day_files(self):
        """(day, path) of every samples file, oldest first; a day's plain file wins over its .gz,
        which the logger is still writing until the plain one is gone."""
        try:
            names = os.listdir(self.log_dir)
        except OSError:
            return []
        days = {}
        for n in names:
            m = DAY_FILE.fullmatch(n)
            if m and (m.group(1) not in days or not m.group(2)):
                days[m.group(1)] = os.path.join(self.log_dir, n)
        return sorted(days.items())

    def oldest(self):
        for _, path in self.day_files():
            for line in file_lines(path, ITEM["sample_raw"]):
                s = _untrusted(line)
                if isinstance(s, dict) and oomph._t(s.get("t")):
                    return s["t"]
        return None

    def newest(self):
        """(t, interval) of the newest sample on disk, (None, 30) when there is none. Kept while the two newest
        files are unchanged (MACHINES-2: every ping, page and subscribe parsed 2 MB of samples again)."""
        files = self.day_files()
        cur, _ = self.current()
        iv = ((cur or {}).get("daemon") or {}).get("interval")
        iv = iv if oomph._num(iv, 1, 3600) else 30
        key = (iv, tuple((path, _stamp(path)) for _, path in files[-2:]))
        if getattr(self, "_newest", None) and self._newest[0] == key:
            return self._newest[1]
        got = self._newest_read(files, iv)
        self._newest = (key, got)
        return got

    def _newest_read(self, files, iv):
        for _, path in reversed(files[-2:]):
            t = None
            if path.endswith(".gz"):
                for line in file_lines(path, ITEM["sample_raw"]):
                    s = _untrusted(line)
                    if isinstance(s, dict) and oomph._t(s.get("t")):
                        t = s["t"] if t is None else max(t, s["t"])
            else:
                for line in _last_lines(path, 4 * ITEM["sample_raw"]):
                    s = _untrusted(line)
                    if isinstance(s, dict) and oomph._t(s.get("t")):
                        t = s["t"] if t is None else max(t, s["t"])
            if t is not None:
                return t, iv
        return None, iv

    def vouch(self):
        """How far the log can vouch (roadmap 01 §5.4): the newest sample on disk, and only once the
        logger has been silent for 3 intervals and 15 s, now minus that."""
        t, iv = self.newest()
        quiet = 3 * iv + 15
        now = self.now()
        if t is None or now - t > quiet:
            return now - quiet
        return t

    def ledger_file(self, name, cap, tail=False):
        """A file of the shared ledger directory, read the careful way (oomph.read_bounded, shared)."""
        try:
            dfd = os.open(self.ledger_dir, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
        except OSError:
            return None
        try:
            return oomph.read_bounded(name, cap, dfd, tail=tail, shared=True)
        finally:
            os.close(dfd)

    def incident_ids(self):
        try:
            return sorted(i for i in os.listdir(self.path("incidents")) if INCIDENT_ID.fullmatch(i))
        except OSError:
            return []

    def incident(self, iid):
        d = os.path.join(self.log_dir, "incidents", iid)
        try:  # a real folder only: the logger's account could have put a link there (03 §12.3)
            if not stat.S_ISDIR(os.lstat(d).st_mode):
                return None
        except OSError:
            return None
        f = _open_regular(os.path.join(d, "incident.json"))
        if f is None:
            return None
        with f:
            data = f.read(ITEM["incident"] + 1)
        return oomph.loads_untrusted(data) if len(data) <= ITEM["incident"] else None

    # -- the live stream
    def marks(self):
        """What the subscription compares against: the newest day file's identity, length and the
        time of its last complete line; the other files' identity and length."""
        out = {}
        files = self.day_files()
        if files and not files[-1][1].endswith(".gz"):
            m = self._samples_mark(files[-1][1])
            if m is not None:
                out["samples"] = m
        for name in ("events.jsonl", "incidents"):
            out[name] = _stamp(self.path(name))
        out["ledger"] = (_stamp(os.path.join(self.ledger_dir, "ledger.json")),
                         _stamp(os.path.join(self.ledger_dir, oomph.HISTORY_FILE)))
        return out

    def _samples_mark(self, path):
        """(path, inode, the length up to its last complete line, that line's t) of the newest day file, gated on
        stat (MACHINES-2): the same file at the same size is not read again, a grown one only from where the
        last mark ended; a new file, a shorter one or the first call reads its last 2 MB."""
        try:
            st = os.lstat(path)
        except OSError:
            return None
        if not stat.S_ISREG(st.st_mode):
            return None
        c = getattr(self, "_mark", None)   # (path, inode, size seen, mark)
        if c and c[0] == path and c[1] == st.st_ino and c[2] == st.st_size:
            return c[3]
        grown = c and c[0] == path and c[1] == st.st_ino and st.st_size > c[3][2]
        start = c[3][2] if grown else max(0, st.st_size - 4 * ITEM["sample_raw"])
        f = _open_regular(path)
        if f is None:
            return None
        try:
            with f:
                fst = os.fstat(f.fileno())
                if fst.st_ino != st.st_ino:      # replaced between the stat and the open: read it next second
                    return None
                f.seek(start)
                chunk = f.read(min(fst.st_size - start, 4 * ITEM["sample_raw"]) if grown else 4 * ITEM["sample_raw"])
                size = start + len(chunk)
        except OSError:
            return None
        if grown and size - start > 4 * ITEM["sample_raw"] - 1:
            self._mark = None              # (more appended than one read holds: start over from the tail)
            return self._samples_mark(path)
        end = chunk.rfind(b"\n") + 1
        last = c[3][3] if grown else None
        for line in chunk[:end].split(b"\n"):
            s = _untrusted(line) if line else None
            if isinstance(s, dict) and oomph._t(s.get("t")):
                last = s["t"]
        mark = (path, st.st_ino, start + end if end else (c[3][2] if grown else start), last)
        self._mark = (path, st.st_ino, size, mark)
        return mark

    def poll(self):
        """The notifications a subscription has due now (roadmap 01 §5.4): complete lines
        appended to the day file (`tick`, with `prev` read from the file), lines appended to
        events.jsonl, a changed ledger, an incident that opened or changed."""
        out = []
        if not self.subscribed:
            return out
        old, new = self.tail, self.marks()
        if "samples" in self.subscribed and new.get("samples"):
            o, n = old.get("samples"), new["samples"]
            start, prev = 0, None
            if o and o[0] == n[0] and o[1] == n[1]:
                start, prev = o[2], o[3]
            elif o:  # a new day file: the previous file's last line comes before it
                prev = o[3]
            if start < n[2]:
                rows, chunk = [], b""
                f = _open_regular(n[0])
                if f is not None:
                    with f:
                        f.seek(start)
                        chunk = f.read(min(n[2] - start, 8 * ITEM["sample_raw"]))
                for line in chunk.split(b"\n"):
                    s = _untrusted(line) if line and len(line) <= ITEM["sample_raw"] else None
                    if isinstance(s, dict) and oomph._t(s.get("t")):
                        b = dumps(oomph.slim_sample(s))
                        if len(b) <= ITEM["sample"]:
                            rows.append(json.loads(b))
                cur, _ = self.current()
                if rows:
                    out.append(_note("tick", {"samples": rows, "prev": prev, "current": cur}))
        if "events" in self.subscribed and new["events.jsonl"] != old.get("events.jsonl"):
            o = old.get("events.jsonl")
            if o and n_same(o, new["events.jsonl"]):
                rows, size = [], 0
                f = _open_regular(self.path("events.jsonl"))
                if f is not None:
                    with f:
                        f.seek(o[2])
                        chunk = f.read(min(new["events.jsonl"][2] - o[2], PAGE))
                    for line in chunk[:chunk.rfind(b"\n") + 1].split(b"\n"):
                        e = _untrusted(line) if line and len(line) <= ITEM["record"] else None
                        if isinstance(e, dict) and oomph._t(e.get("t")):
                            rows.append(scrub(e))
                if rows:
                    out.append(_note("events", {"events": rows}))
        if "ledger" in self.subscribed and (new["ledger"] != old.get("ledger") or self.ledger_due):
            # MACHINES-4: a note when the leases or the history changed; a change of `state` alone (every evaluation)
            # at most once per LEDGER_STATE_S, as the tick's current sample carries the fresh figures anyway.
            # `history` says whether the client must fetch the reservations again (older clients ignore it)
            hist = (old.get("ledger") or (None, None))[1] != new["ledger"][1] or self.ledger_hist
            snap = self._snapshot()
            key = dumps(snap["leases"])
            nowm = time.monotonic()
            if hist or key != self.ledger_sent[0] or nowm - self.ledger_sent[1] >= LEDGER_STATE_S:
                out.append(_note("ledger", {"leases": snap["leases"], "state": snap["state"], "history": hist}))
                self.ledger_sent, self.ledger_due, self.ledger_hist = (key, nowm), False, False
            else:
                self.ledger_due, self.ledger_hist = True, hist
        if "incidents" in self.subscribed and new["incidents"] != old.get("incidents"):
            ids = self.incident_ids()
            if ids:
                inc = self.incident(ids[-1])
                if isinstance(inc, dict):
                    out.append(_note("incident", {"incident": incident_out(inc)}))
        self.tail = new
        return out


def n_same(a, b):
    """Two stamps of one file that only grew."""
    return a[0] == b[0] and b[2] >= a[2]


def _stamp(path):
    try:
        st = os.stat(path)
    except OSError:
        return None
    return (st.st_ino, st.st_mtime, st.st_size)


def _last_lines(path, cap):
    f = _open_regular(path)
    if f is None:
        return []
    with f:
        size = os.fstat(f.fileno()).st_size
        f.seek(max(0, size - cap))
        chunk = f.read(cap)
    end = chunk.rfind(b"\n")
    if end < 0:
        return []
    lines = chunk[:end].split(b"\n")
    return lines[1:] if size > cap else lines


def _note(method, params):
    return {"jsonrpc": "2.0", "method": method, "params": params}


def _error(rid, code, message, data=None):
    e = {"code": code, "message": message}
    if data is not None:
        e["data"] = data
    return {"jsonrpc": "2.0", "id": rid, "error": e}


def _cursor(x):
    """A cursor as the server accepts it (roadmap 01 §5.5): a finite time and a small count."""
    if (isinstance(x, list) and len(x) == 2 and oomph._num(x[0], 0, 1e11) and isinstance(x[1], int)
            and not isinstance(x[1], bool) and 0 <= x[1] < 2 ** 31):
        return float(x[0]), x[1]
    return None


def _time(x):
    return float(x) if oomph._num(x, 0, 1e11) else None


def _max_bytes(x):
    return min(max(x, 4096), PAGE) if isinstance(x, int) and not isinstance(x, bool) else PAGE


LEDGER_STATE_S = 5.0   # a ledger note for a change of its state alone, at most this often (MACHINES-4)
_T_PREFIX = re.compile(rb'\{"t": ?(-?[0-9]{1,12}(?:\.[0-9]{1,6})?),')
_DROP = object()


def _procs_by_t(path, since, until):
    """{t: line} of the process file beside the day file `path` (oomph.procs_path), for the window."""
    pp, out = oomph.procs_path(path), {}
    for line in file_lines(pp, ITEM["sample_raw"]) if pp else ():
        r = _untrusted(line) if line is not None else None
        if isinstance(r, dict) and oomph._t(r.get("t")) and since <= r["t"] <= until:
            out[r["t"]] = r
    return out


def _full_row(line, t, payload):
    """A probed row's payload, parsed now: _DROP when the full parse refuses it or reads another time."""
    s = _untrusted(line)
    if not isinstance(s, dict) or s.get("t") != t:
        return _DROP
    return payload(s)


def _page(make_rows, after, to, max_bytes, day_counted=False):
    """One page of rows after the cursor `after` = (t, k): the rows that follow the k-th row of time
    t in file order, whatever their times (k = 0: from the first row whose time is t or later).
    When that row no longer exists the page starts at the first row later than t and says
    `anchored: false`. `make_rows()` yields (t, day, payload) in file order; a payload of None is
    an item too big to send, skipped and counted with the cursor past it (t None: not even its
    time could be read). With `day_counted`, rows count towards k only within their own day file
    and the one before, so a cursor names the same row whichever file a scan starts at. Rows
    later than `to` are left out. At most `max_bytes` compressed."""
    t0, k = after

    def counted(it):
        seen = {}
        for t, day, p in it:
            if t is None:
                yield t, 0, p
                continue
            if day_counted and day < _day_before(_day(t)):
                yield t, 0, p
                continue
            n = seen[t] = seen.get(t, 0) + 1
            yield t, n, p

    anchored = True
    it = counted(make_rows())
    if k:
        for t, n, _ in it:
            if t == t0 and n == k:
                break
        else:
            anchored, it = False, counted(make_rows())
    started = bool(k) and anchored or not k and t0 <= 0
    taken, raw = [], 0
    more = False
    for t, n, p in it:
        if not started:
            if t is None or (t < t0 if not k else t <= t0):
                continue
            started = True
        if t is not None and to is not None and t > to:
            continue
        if callable(p):   # a row whose payload is made only now that it is taken (MACHINES-3)
            p = p()
            if p is _DROP:
                continue
        if p is not None and taken and raw + len(p) > 4 * max_bytes:
            more = True
            break
        taken.append((t, n, p))
        raw += len(p) + 1 if p is not None else 0
    while True:
        lines = [p for _, _, p in taken if p is not None]
        data = pack(lines)
        if len(data) * 3 // 4 <= max_bytes or len(lines) <= 1:
            break
        keep = max(1, len(lines) // 2)  # rows to keep: cut after the keep-th one that is sent
        idx = [i for i, (_, _, p) in enumerate(taken) if p is not None][keep - 1]
        taken, more = taken[:idx + 1], True
    last = next(((t, n) for t, n, _ in reversed(taken) if t is not None), None)
    return {"enc": "zlib+b64", "data": data, "n": len(lines), "next": [last[0], last[1]] if last else [t0, k],
            "more": more, "skipped": sum(1 for _, _, p in taken if p is None), "anchored": anchored,
            "last_t": last[0] if last else None}


# ------------------------------------------------------------------ oomph serve --stdio
def drop_root():
    """As root, become the user who ran sudo (else nobody) for the rest of this process: a server
    needs no privilege, and no process running as root opens anything in the shared ledger
    directory."""
    if os.geteuid() != 0:
        return
    try:
        uid, gid = oomph._uid_gid(*oomph._child_user())  # nobody's group may be named nogroup (Debian)
    except oomph.LedgerError as e:
        raise SystemExit("oomph: serve: could not give up root: %s" % e)
    os.setgroups([])
    os.setgid(gid)
    os.setuid(uid)
    if os.geteuid() == 0 or os.getuid() == 0:
        raise SystemExit("oomph: serve: could not give up root")


def _rss():
    """Bytes resident: now where /proc says (Linux), else at the most (ru_maxrss). Measured
    against the value at the start, as a high-water mark may be the parent's: Linux keeps it
    across exec, so a server started by a large process would otherwise start out past the cap."""
    try:
        with open("/proc/self/statm", "rb") as f:
            return int(f.read(200).split()[1]) * os.sysconf("SC_PAGE_SIZE")
    except (OSError, ValueError, IndexError):
        import resource
        return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * (1 if sys.platform == "darwin" else 1024)


def serve(inp, out, server, idle=IDLE_S, pre_auth=None):
    """The session loop: frames in, answers out, notifications while subscribed (the files are
    looked at once a second). Ends at the end of input, on a line over the limit, after `idle`
    seconds without a frame, when the process grew by more than RSS_CAP or nears its CPU limit,
    when it is still not authenticated after `pre_auth` seconds, when its pairing was revoked, or
    when sharing was turned off (both looked at once a second, read when clients.json or
    config.json changed; a change of `ai` is told as a `machine` notification, over SSH too). `inp`
    and `out` are descriptors or streams."""
    lines = Lines(inp, LINE_PRE)
    out = _stream(out)
    base = _rss()
    quiet_since = started = time.monotonic()
    looked = started  # when revocation and the files were last looked at: once a second, busy or not

    def send(msg):
        b = dumps(msg)
        if len(b) > LINE_OUT:
            b = dumps(_error(msg.get("id"), ERR["large"], "the answer is too large"))
        out.send(b + b"\n")

    while True:
        now = time.monotonic()
        if pre_auth is not None and not server.open and now - started > pre_auth:
            return 0
        if now - looked >= 1.0:
            # On a timer, not only after a quiet second: a viewer that sends a frame more often
            # than once a second must still meet its revocation, and its subscription its ticks.
            looked = now
            if server.session is not None:
                if server.session.revoked():
                    send(_note("bye", {"reason": "revoked"}))
                    return 0
                cfg = server.session.share_changed()
                if cfg is not None:  # `share off`, Deactivate, `share ai on|off`: within a second
                    if cfg.get("on") is not True:
                        send(_note("bye", {"reason": "off"}))
                        return 0
                    ai = oomph.switched_on(cfg.get("ai"))
                    if ai != server.ai:
                        server.ai = ai
                        if server.open:
                            send(_note("machine", {"caps": server.caps()}))
            elif server.ai_watch is not None:  # over SSH: `share ai on|off` alone (sharing is TCP's)
                ai = server.ai_watch.changed()
                if ai is not None and ai != server.ai:
                    server.ai = ai
                    if server.open:
                        send(_note("machine", {"caps": server.caps()}))
            if cpu_spent():
                send(_note("bye", {"reason": "busy"}))
                return 0
            try:
                notes = server.poll()
            except (OSError, ValueError, TypeError, KeyError, RecursionError) as e:
                notes = []
                sys.stderr.write("oomph serve: %s while watching the files\n" % type(e).__name__)
            for note in notes:
                send(note)
        wait = max(0.1, idle - (now - quiet_since))
        if server.subscribed or server.session is not None or server.ai_watch is not None:
            wait = max(0.05, min(wait, 1.0 - (now - looked)))
        if pre_auth is not None and not server.open:
            wait = max(0.05, min(wait, pre_auth - (now - started)))
        try:
            line = lines.read(wait)
        except Closed as e:
            if "longer" in str(e):
                send(_note("bye", {"reason": "too_large"}))
            return 0
        if line is None:
            if time.monotonic() - quiet_since > idle:
                send(_note("bye", {"reason": "idle"}))
                return 0
            continue
        quiet_since = time.monotonic()
        if not line.strip():
            continue
        try:
            req = json.loads(line, parse_constant=oomph._no_constant, parse_int=oomph._parse_int)
        except (ValueError, RecursionError):
            send(_error(None, ERR["parse"], "parse error"))
            continue
        res = server.handle(req)
        if server.open:
            lines.cap = LINE_IN
        if res is not None:
            send(res)
        if _rss() - base > RSS_CAP:
            send(_note("bye", {"reason": "busy"}))
            return 0


# ------------------------------------------------------------------ pairing and tokens (roadmap 01 §5.3)
def _b64(x, n):
    """Exactly n bytes from a base64 string, or None."""
    if not isinstance(x, str) or len(x) > 4 * n + 4:
        return None
    try:
        b = base64.b64decode(x.encode("ascii"), validate=True)
    except (ValueError, TypeError, UnicodeEncodeError):
        return None
    return b if len(b) == n else None


def new_code():
    return "".join(secrets.choice(CODE_ALPHABET) for _ in range(12))


def show_code(c):
    return "-".join((c[:4], c[4:8], c[8:]))


def pair_key(code, sn, cn):
    return hashlib.pbkdf2_hmac("sha256", code.encode(), b"oomph-pair-v1" + sn + cn, PBKDF2_ROUNDS, 32)


def proof(key, label, cn, sn, fp):
    """HMAC-SHA256(key, label ‖ client nonce ‖ server nonce ‖ certificate digest)."""
    return hmac.new(key, label + cn + sn + fp, hashlib.sha256).digest()


def token_key(token):
    """What the server keeps of a token: SHA-256("oomph-token-v1" ‖ token), the key of `auth`."""
    return hashlib.sha256(b"oomph-token-v1" + token).digest()


COUNTS = {"derive": 0, "pause": 0}   # every pairing attempt derives once, every failure pauses once (tests)


def check_pairing(code, cn, sn, fp, mac):
    """The one derive-and-compare every pairing attempt goes through, with the active code or a
    random dummy alike: no code, an expired one and a wrong proof cost the same (roadmap 01 §5.3)."""
    COUNTS["derive"] += 1
    kp = pair_key(code, sn, cn)
    return kp, mac is not None and hmac.compare_digest(proof(kp, b"client", cn, sn, fp), mac)


def pause():
    COUNTS["pause"] += 1
    time.sleep(PAUSE_S)


def viewer_name(x):
    """The viewer's name as the server keeps it (roadmap 01 §5.5): spaces as '-', nothing outside
    [A-Za-z0-9._-], starting with a letter or digit, at most 63 characters; 'viewer' if nothing is
    left. Quotes, $, ;, backticks, newlines and escape sequences never reach a file."""
    s = x[:1000] if isinstance(x, str) else ""
    s = re.sub(r"[^A-Za-z0-9._-]", "", s.replace(" ", "-"))
    return re.sub(r"^[^A-Za-z0-9]+", "", s)[:63] or "viewer"


def fingerprint(der):
    return "sha256:" + hashlib.sha256(der).hexdigest()


# sharing this machine (MACHINES-5): its own module, its names this one's too
from oomph_share import (  # noqa: E402,F401
    AiWatch, Conn, IFF_LOOPBACK, IFF_POINTOPOINT, IFF_UP, IFNAME, Iface, LINK_IFS, LINUX_NOTE, RunDir, SERVE_USAGE,
    SHARE_DIRS, SHARE_USAGE, Session, ShareDir, ShareError, _close, _cpu_limited, _mint, _net_line, _port,
    _print_too_wide, _public_fp, _revoke, _run, _share, _sockaddr, _summary_read, _too_wide, _when, _wipe,
    _write_root_file, admit, ai_allowed, allow_too_wide, as_service, check_installed, client_context, cmd_serve,
    cmd_share, config_changed, cpu_spent, current_networks, default_gate, ensure_account, ensure_dirs,
    ensure_root_dir, fix_key, gate, install_service, interfaces, lift_cpu, limit_self, local_name, lock_account,
    lookup_network, make_key, network_allowed, network_of, norm_addr, pair_link, print_code, print_status,
    remove_service, role_ids, serve_connection, serve_inetd, serve_listen, server_context, share_plist, share_status,
    warm_service)
