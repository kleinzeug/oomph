#!/usr/bin/python3 -I
"""oomphd — continuous memory papertrail. See ../DESIGN.md.

Runs as a root LaunchDaemon. For unprivileged testing set OOMPH_DIR to a
writable directory (only your own processes will report a footprint then).

The logger itself is portable and imports on any system: it measures only through
oomph.plat(), the backend for this system (oomph_darwin on a Mac), loaded at the first sample.
"""
import collections
import datetime
import glob
import gzip
import json
import os
import re
import select
import shutil
import signal
import stat
import subprocess
import sys
import threading
import time

# The real directory, not /usr/local/libexec/oomph: that is a link that the next install
# swaps, and this process keeps importing from the version it started from.
sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import oomph  # noqa: E402  (shared paths + HTML/summary rendering)
from oomph_measure import (  # noqa: E402,F401  (LOGGER-4: the measuring half, its own module; re-exported here)
    CPU_NAMES_N, GB, GPU_IDLE_PCT, GPU_REGISTRY_IDLE_S, GROUPS_N, IOREPORT_BAD_OFF, IOREPORT_MAX, IOREPORT_TOL, MB,
    TOP_N, TOP_RATES, FullSpeed, Meter, Volumes, _by_name, _rates, summarize_procs_rates, cpu_names, cpu_pool_block, dvfs_usable,
    full_speed, full_speed_rung, measure, rate_lists, summarize_procs, write_atomic)

VERSION = oomph.VERSION
LOG_DIR = oomph.LOG_DIR
# The logger's own state (the journal cursor and the kill counter on Linux, 03 §8.1): /var/lib/oomph/daemon
# beside the system's log folder, else (a test, a logger run by hand) the log folder itself.
STATE_DIR = os.environ.get("OOMPH_DAEMON_DIR") or (
    oomph.PATHS_HERE.get("daemon_state") if LOG_DIR == oomph.PATHS_HERE["log"] and oomph.PATHS_HERE.get("daemon_state")
    else LOG_DIR)

# Names that measured here until 1.8.7 and now live in the backend. oomph.py 1.6.2 to 1.8.7 calls
# them on this module, and an MCP server of those versions started from a real
# /usr/local/libexec/oomph imports this file at its first tool call, after an install has swapped
# that path for a link to this version. Forwarded on use (PEP 562), so importing this module
# still loads no native code.
_MOVED = frozenset(("system_memory", "away_state", "collect_procs", "proc_cwd", "ownership", "uptime_s",
                    "group_key", "list_pids", "proc_rusage", "proc_bsdinfo", "proc_path", "sysctl_raw",
                    "sysctl_int"))


def __getattr__(name):
    if name in _MOVED:
        return getattr(oomph.plat(), name)
    raise AttributeError("module %r has no attribute %r" % (__name__, name))

INTERVAL = 30
HOT_INTERVAL = 5
GONE_MIN_MB = 300
RETAIN_DAYS = 14
INCIDENT_RETAIN_DAYS = 90
NOTIFY_COOLDOWN = 15 * 60
DISK_LOW_GB = 20
DISK_COOLDOWN = 6 * 3600
INCIDENT_CLOSE_AFTER = 180
INCIDENT_MAX_S = 2 * 3600  # a longer incident is closed and, while triggers last, continued in a new one
INCIDENT_LOOKBACK = 15 * 60
KERNEL_LINES_PER_MIN = 60
JETSAM_POLL = 60          # s between `log show` queries for launchd's jetsam exits
JETSAM_POLL_HOT = 10      # ... while memory is critical, or the stream saw a jetsam kill in the last minute
STALL_TRIGGER_S = 60      # the daemon not running this long while the Mac is awake = starved
UNOWNED_SUSTAIN_S = 60    # unowned memory must stay above the limit this long to count
FLAP_WINDOW = 60          # pressure changes closer than this are batched into one event
FLAP_REPORT_EVERY = 15 * 60
QUIET_RETAIN_DAYS = 14    # quiet incidents (containers at their own limit, 03 §5.6) are kept like samples
ALERT_KEEP_S = 86400      # alert records for /etc/oomph/alert.d are pruned after a day ...
ALERT_BEAT_S = 600        # ... and while one is younger than this, every sample rewrites alerts/.beat (03 App. A)
# events of the other resources (roadmap 02 §5.3)
CPU_SAT = 0.9             # busy on this share of the cores ...
CPU_SAT_S = 600           # ... for this long is saturated
CPU_SAT_CLEAR = 0.75      # and below this share it is over (a margin, so that it does not flap)
CPU_SAT_COOLDOWN = 3600
CPU_SAT_GAP = 3 * INTERVAL  # a longer gap between two samples (a sleep) starts the clock again
DISK_FILL_GB = 2.0        # a watched disk whose free space fell this much ...
DISK_FILL_S = 120         # ... within this long ...
DISK_FILL_ETA_MIN = 30    # ... and that reaches its critical floor within this, at that rate, is filling
DISK_FILL_NOTIFY_MIN = 10 # a notification when that is this close
DISK_FILL_COOLDOWN = 1800
VOLUME_SETTLE_S = 120     # the disks the first minutes after a start find are what was there, not news
VOLUME_QUIET_S = 300      # a disk's changes within this long of its last event are told once, after it (a flapping mount)


def run(cmd, timeout=10):
    try:
        return subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout).stdout
    except Exception:
        return ""


def log_time(j, default):
    try:
        return datetime.datetime.strptime(j["timestamp"], "%Y-%m-%d %H:%M:%S.%f%z").timestamp()
    except Exception:
        return default


# ------------------------------------------------------------------ helpers
def now_iso(t=None):
    return datetime.datetime.fromtimestamp(t or time.time()).astimezone().isoformat(timespec="seconds")


def append_json(path, obj):
    with open(path, "a") as f:
        f.write(json.dumps(obj, separators=(",", ":")) + "\n")


_VIEW = []


def _view():
    """oomph_view, imported once: its tiles and capsule words make current.json's view block (PARITY-1)."""
    if not _VIEW:
        import oomph_view
        _VIEW.append(oomph_view)
    return _VIEW[0]


def ledger_signature():
    """What lstat — which opens nothing — says about the shared ledger.json: it changes whenever a
    writer renames a new one in."""
    try:
        if not stat.S_ISDIR(os.lstat(oomph.LEDGER_DIR).st_mode):
            return ("not a directory",)
        st = os.lstat(os.path.join(oomph.LEDGER_DIR, "ledger.json"))
        return (st.st_ino, st.st_size, st.st_mtime_ns)
    except OSError as e:
        return (e.errno,)


class LedgerWorker:
    """The daemon's ledger work (oomph.ledger_tick: retire dead and expired reservations, take
    the snapshot of live ones) on a thread of its own, so the sampler never waits on the shared
    directory or on a child that does: sample() drops its newest sample and process list into a
    one-slot mailbox (the latest wins) and goes on; this thread runs the child with them and
    keeps the snapshot it answers with. Errors become a daemon_error event (where "ledger", at
    most one per ERROR_EVERY), never an exception in the sampler. While nothing is reserved the
    child is skipped as long as ledger.json's lstat is unchanged, at most for FORCE_EVERY."""
    FORCE_EVERY = 300
    ERROR_EVERY = 900

    def __init__(self, event, tick=None):
        self.event = event
        self.tick = tick or oomph.ledger_tick
        self.cond = threading.Condition()
        self.slot = None
        self.answer = {}  # what else the child said: "network", this network's entry of networks.json (NET, 1.15)
        self.leases, self.at = [], 0.0  # the last snapshot, and when it arrived
        self.sig, self.last_run, self.runs = None, 0.0, 0  # runs: children run so far, answered or not
        self.last_err, self.suppressed = 0.0, 0

    def start(self):
        threading.Thread(target=self.loop, name="ledger", daemon=True).start()
        return self

    def offer(self, s, procs, rates=None, writes=None, gpus=None, nets=None, net=None):
        """The newest sample and process table, and the cores each process kept busy ({pid: cores}, when the
        Meter had an interval), the MB/s it wrote to disk ({pid: MB/s}) and its share of the GPU ({pid: %}): the
        child charges every grant's cores, disk writes and a Mac's GPU share from them (02 §6.3). `nets`: the
        internet bytes each process moved this interval ({pid: [in, out]}); `net`: the network the logger is on
        ({network, gw, subnet, dt, complete}), whose entry of networks.json the child answers with (12.7)."""
        with self.cond:
            self.slot = (s, procs, rates, writes, gpus, nets, net)
            self.cond.notify()

    def network(self, max_age):
        """The child's last answer about the network it was asked about ({asked, key, entry} or None), unless older
        than `max_age` s."""
        with self.cond:
            return self.answer.get("network") if time.time() - self.at <= max_age else None

    def latest(self, max_age):
        """The last snapshot, unless it is older than `max_age` seconds."""
        with self.cond:
            return list(self.leases) if time.time() - self.at <= max_age else []

    def loop(self):
        while True:
            with self.cond:
                while self.slot is None:
                    self.cond.wait()
                (s, procs, rates, writes, gpus, nets, net), self.slot = self.slot, None
            try:
                self.run_once(s, procs, rates, writes, gpus, nets, net)
            except Exception as e:
                self.sig = None
                self.error(str(e) if isinstance(e, oomph.LedgerError) else repr(e))
                with self.cond:
                    self.runs += 1
                    self.answer = {}  # an answer about the network before a move must not outlive a failed run

    def run_once(self, s, procs, rates=None, writes=None, gpus=None, nets=None, net=None):
        sig, now = (ledger_signature(),) + ((oomph._T().networks_signature(), net.get("network")) if net else ()), time.time()
        if not self.leases and sig == self.sig and now - self.last_run < self.FORCE_EVERY:
            with self.cond:
                self.at = now  # still nothing reserved, the same networks.json and network
            return
        self.sig, self.last_run = sig, now
        more = dict({"nets": nets} if nets else {}, **({"net": net, "answer": {}} if net else {}))
        leases, err = self.tick(s, procs, rates=rates, **dict({"writes": writes} if writes else {},
                                                              **({"gpus": gpus} if gpus else {}), **more)) \
            if rates is not None else self.tick(s, procs, **more)
        if err:  # e.g. busy: the snapshot still counts
            self.sig = None
            self.error(err)
        with self.cond:
            self.leases, self.at = leases, time.time()
            self.answer = more.get("answer") or {}
            self.runs += 1

    def error(self, msg):
        now = time.time()
        if now - self.last_err < self.ERROR_EVERY:
            self.suppressed += 1
            return
        extra = {"suppressed": self.suppressed} if self.suppressed else {}
        self.last_err, self.suppressed = now, 0
        self.event("daemon_error", where="ledger", error=str(msg)[:300], **extra)


def ledger_kept_to_group():
    """Linux: the machine's ledger kept to a group (doctor's way: no access for others). Its purposes and
    projects then stay out of the samples, which every local account can read."""
    if not sys.platform.startswith("linux"):
        return False
    try:
        return not os.stat(oomph.LEDGER_DIR).st_mode & 0o007
    except OSError:
        return False


class Daemon:
    def __init__(self):
        os.umask(0o022)
        os.makedirs(os.path.join(LOG_DIR, "incidents"), exist_ok=True)
        if getattr(oomph.plat(), "ALERTS", False):  # made by the logger, not by the installer: root touches nothing in
            os.makedirs(os.path.join(LOG_DIR, "alerts"), exist_ok=True)  # a folder of the logger's (oomph-alert.path watches it)
        self.lock = threading.Lock()
        self.wake = threading.Event()
        self.pending_triggers = []
        self.kernel_budget = [time.time(), 0]
        self.jet = {"kills": 0, "names": {}, "reasons": {}}
        self.kill_times = []
        self.storm = False
        self.report_trig = False
        self.pressure_now, self.report_kill_t = 0, 0.0    # what jetsam_hot weighs
        self.net_ring = collections.deque(maxlen=3)      # the last samples' network points: the view's stale hint
        self.prev_big = {}
        self.prev_t = None
        self.prev_pressure = None
        self.prev_up = None
        self.seen_exits = {}
        self.flap = None
        self.last_pr_event = 0
        self.unowned_since = None
        self.unowned_flagged = False
        self.swap_hist = []
        self.incident = None
        self.rolled = None  # (id, t, top rank, escalated, it if the hooks heard of it) of an incident just closed at INCIDENT_MAX_S
        self.last_notify = 0
        self.last_disk_notify = 0
        self.last_maint = 0
        self.started = time.time()
        self.console = {"uid": None, "user": None}
        self.stopping = False
        self.stream_proc = None
        self.ledger = LedgerWorker(self.event)  # started by run()
        self.machine = None  # the `machine` block of current.json, made at the first sample
        self.meter = self.volumes = None  # rates and disks, made at the first sample
        self.full = None  # the GPU's full-speed figure (FullSpeed), when it is switched on
        self.full_off = None  # why it is missing although switched on: "missing" (no helper), "failed"
        self.soft_at = {}  # where -> when a failed reading was last reported
        self.clamp_told = False
        self.prev_therm = self.therm_batch = None
        self.last_therm_event = 0
        self.sat_since, self.sat_on, self.last_sat = None, False, -1e18
        self.sat_last, self.sat_n = 0.0, 0  # the last sample with a busy figure, while the cores are busy
        self.disk_low_at = {}      # pool id -> when its disk_low was last told
        self.free_hist = {}        # pool id -> [(t, free GB)] of the last minutes
        self.filling = {}          # pool id -> when its disk_filling was last told (while it fills)
        self.fill_at, self.fill_told = {}, {}
        self.prev_pools = None     # pool id -> (watched, mount, name), for the volume events
        self.cpu_others = None     # the smoothed load on the cores that holds no reservation (pools.cpu.others)
        self.vol_at, self.vol_held = {}, {}   # pool id -> its last volume event; -> [state told, changes held]
        self.kills = None          # Linux: the kill watcher (oomph_linux.KillWatcher), started by run()
        self.storms = []           # cgroups whose OOMs repeat (name, ooms, cgroup), from the watcher's thread
        self.quiet = None          # the open quiet incident (03 §5.6): containers at their own limit
        self.alert_t = 0.0         # when the newest alert record was written
        self.net = None            # internet traffic (NET, 1.15): oomph_traffic.Sampler, made at the first sample
        self.net_prev = {}         # the line's pools as the last sample smoothed them (others, busy samples)
        self.net_pools_said = False  # making them failed: said once per start
        self.net_err = False       # the network's reading failed: said once per start
        self.net_days = None       # the day counters per network (NET 12.8, oomph_traffic.NetDays): netdays.json here

    # -- events
    def event(self, kind, **kw):
        ev = {"t": round(time.time(), 1), "iso": now_iso(), "kind": kind}
        ev.update(kw)
        with self.lock:
            append_json(os.path.join(LOG_DIR, "events.jsonl"), ev)
        return ev

    def trigger(self, kind, msg):
        """An incident trigger from another thread (the kill watcher): the next evaluation takes it, now."""
        with self.lock:
            self.pending_triggers.append({"kind": kind, "msg": msg[:300], "t": time.time()})
        self.wake.set()

    def cgroup_storm(self, name, ooms, cg):
        """A cgroup that hit its own limit `ooms` times in ten minutes (from the kill watcher's thread)."""
        with self.lock:
            self.storms.append((oomph.notify_text(name, 64), ooms, cg[:200], time.time()))
            del self.storms[:-64]

    # -- log stream (jetsam kills are logged by launchd and ReportSystemMemory,
    #    not by the kernel; a low-swap storm is ~1000 lines/min -> aggregate)
    JETSAM_EXIT_RE = oomph.JETSAM_EXIT_RE
    REPORT_RE = re.compile(r"Process (.+?) \[(\d+)\] killed by jetsam reason (\S+)")
    TRIGGER_REASONS = {"low-swap", "vm-pageshortage", "vm-thrashing", "vm-compressor-thrashing",
                       "vm-compressor-space-shortage", "fc-thrashing", "zone-map-exhaustion"}
    STORM_KILLS_PER_MIN = 10

    def stream_loop(self):
        while not self.stopping:
            try:
                p = self.stream_proc = subprocess.Popen(["/usr/bin/log", "stream", "--style", "ndjson", "--level", "info",
                                      "--predicate", oomph.STREAM_PREDICATE],
                                     stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
                for line in p.stdout:
                    if line.startswith("{"):
                        try:
                            self.handle_log(json.loads(line))
                        except ValueError:
                            pass
            except Exception as e:  # pragma: no cover
                self.event("daemon_error", where="stream", error=str(e))
            time.sleep(5)

    def jetsam_hot(self, now=None):
        """Whether launchd's jetsam exits are polled every 10 s, not every 60 s: while memory is critical, or the
        stream saw a ReportSystemMemory kill in the last minute (LOGGER-3: each `log show` costs about 1.5 s of CPU,
        and "hot" alone made it 15 % of a core whenever memory was merely tight)."""
        now = time.time() if now is None else now
        return self.pressure_now >= 4 or now - self.report_kill_t < 60

    def poll_loop(self):
        since = polled = time.time()
        while not self.stopping:
            time.sleep(JETSAM_POLL_HOT)
            now = time.time()
            if now - polled < JETSAM_POLL and not self.jetsam_hot(now):
                continue
            polled = now
            try:
                since = self.poll_jetsam(since)
            except Exception as e:  # pragma: no cover
                self.event("daemon_error", where="jetsam_poll", error=repr(e))

    def poll_jetsam(self, since):
        """Count launchd's jetsam exits since `since` with `log show`; returns the next cursor.
        Windows overlap by a few seconds; handle_log drops lines it has already counted."""
        now = time.time()
        start = datetime.datetime.fromtimestamp(since - 3).strftime("%Y-%m-%d %H:%M:%S")
        out = run(["/usr/bin/log", "show", "--style", "ndjson", "--start", start,
                   "--predicate", oomph.JETSAM_EXIT_PREDICATE], timeout=120)
        if '"finished"' not in out:
            return since  # timed out or failed: retry the same window next time
        for line in out.splitlines():
            if line.startswith("{") and "eventMessage" in line:
                try:
                    self.handle_log(json.loads(line))
                except ValueError:
                    pass
        return now

    def handle_log(self, j):
        msg = (j.get("eventMessage") or "").strip()
        proc = os.path.basename(j.get("processImagePath") or "")
        now = time.time()
        m = self.JETSAM_EXIT_RE.search(msg)
        r = None if m else self.REPORT_RE.search(msg)
        with self.lock:
            jet = self.jet
            if m:
                key = (j.get("machTimestamp") or j.get("timestamp"), msg)
                if key in self.seen_exits:
                    return
                if len(self.seen_exits) > 20000:
                    self.seen_exits = {k: v for k, v in self.seen_exits.items() if now - v < 600}
                self.seen_exits[key] = now
                ts = log_time(j, now)
                jet["kills"] += 1
                jet["names"][m.group(1)] = jet["names"].get(m.group(1), 0) + 1
                self.kill_times = sorted([x for x in self.kill_times if ts - x <= 60] + [ts])
                recent = [x for x in self.kill_times if ts - x <= 60]
                if len(recent) >= self.STORM_KILLS_PER_MIN and not self.storm:
                    self.storm = True
                    self.pending_triggers.append({"kind": "jetsam_storm", "t": now,
                        "msg": "macOS is killing processes for memory (%d jetsam kills in 60 s)" % len(recent)})
                    self.wake.set()
                return
            if r:
                self.report_kill_t = now
                reason = r.group(3)
                jet["reasons"][reason] = jet["reasons"].get(reason, 0) + 1
                if reason in self.TRIGGER_REASONS and not self.report_trig:
                    self.report_trig = True
                    self.pending_triggers.append({"kind": "jetsam_report", "t": now,
                        "msg": "Processes killed by jetsam, reason %s" % reason})
                    self.wake.set()
                return
        # anything else matched by the predicate (dialog text, kernel low-swap) is rare -> log verbatim
        if now - self.kernel_budget[0] > 60:
            self.kernel_budget = [now, 0]
        self.kernel_budget[1] += 1
        if self.kernel_budget[1] > KERNEL_LINES_PER_MIN:
            return
        low = msg.lower()
        trig = "application memory" in low or "low swap" in low
        self.event("log", process=proc, pid=j.get("processID"), msg=msg[:500], trigger=trig)
        if trig:
            with self.lock:
                self.pending_triggers.append({"kind": "dialog" if "application memory" in low else "lowmem",
                                              "msg": msg[:300], "t": now})
            self.wake.set()

    def flush_jetsam(self):
        """Called once per sample: turn the aggregated counters into one event."""
        with self.lock:
            jet = self.jet
            self.jet = {"kills": 0, "names": {}, "reasons": {}}
            if not self.kill_times or time.time() - max(self.kill_times) > 120:
                self.storm = False
            self.report_trig = False
        if jet["kills"] or jet["reasons"]:
            names = sorted(jet["names"].items(), key=lambda kv: -kv[1])[:15]
            self.event("jetsam", kills=jet["kills"], reasons=jet["reasons"], top=dict(names))
        return jet["kills"]

    def soft_error(self, where, err):
        """A reading that failed costs its block of the sample; it is reported at most hourly."""
        if time.time() - self.soft_at.get(where, 0) >= 3600:
            self.soft_at[where] = time.time()
            self.event("daemon_error", where=where, error=str(err)[:300])

    def resources(self, P, procs, ram_gb, gap, up=None):
        """The sample's cpu, gpu, io and disks blocks and the rates per pid; a failure costs its block."""
        if self.meter is None:
            try:
                self.full = full_speed_rung(P)
                if self.full is None and oomph.ioreport_wanted() and hasattr(P, "ioreport_helper"):
                    self.full_off = "missing"  # switched on, but the helper is not installed next to the logger
                    self.event("daemon_error", where="ioreport", error="switched on, but the IOReport helper "
                               "(oomph_ioreport.py) is missing: the GPU reads busy time")
            except Exception as e:  # the GPU then reads busy time
                self.full_off = "failed"
                self.event("daemon_error", where="ioreport", error=repr(e)[:300])
            self.meter, self.volumes = Meter(P, self.full), Volumes(P)
        try:
            blocks, use = self.meter.read(procs, ram_gb, gap=gap, up=up)
        except Exception as e:
            blocks, use = {}, {}
            self.meter.prev = None
            self.soft_error("meter", repr(e))
        errs, self.meter.errors = self.meter.errors, []
        if self.full is not None:  # a handful per boot at most: each is reported
            for e in self.full.errors:
                self.event("daemon_error", where="ioreport", error=str(e)[:300])
            for e in self.full.notes:  # a Mac that cannot have the figure: designed, so no alarm
                sys.stderr.write("%s oomphd: %s\n" % (now_iso(), e))
                sys.stderr.flush()
            del self.full.errors[:], self.full.notes[:]
        for where, e in errs:
            self.soft_error(where, e)
        if self.meter.scaled > 1 and not self.clamp_told:  # once per start, to daemon.err: a diagnostic, no alarm
            self.clamp_told = True
            sys.stderr.write("%s oomphd: per-process CPU scaled down by %.1f cores to what the machine was busy\n"
                             % (now_iso(), self.meter.scaled))
            sys.stderr.flush()
        try:
            pools = self.volumes.read()[0]
            if pools is not None:
                blocks["disks"] = pools
                if self.volumes.unsure:  # a disk diskutil has not answered for: a pool missing here is not gone
                    blocks["disks_partial"] = True
        except Exception as e:
            self.soft_error("disks", repr(e))
        return blocks, use

    def network(self, P, procs, gap):
        """The sample's net block, the internet bytes per pid this interval and the interval (12.4, 12.5); a
        failure costs the block, never the sample. The key networks.json keeps this network under (the child's last
        answer about this identity: the rmac entry of a gw: identity's gateway and subnet) is taken over."""
        try:
            if self.net is None:
                self.net = oomph._T().Sampler(P)
            if self.net_days is None:
                # the day counters go on where the last start left them: the metered quota's `used` (12.8); a file
                # that cannot be read begins them anew, so counting always starts
                path = os.path.join(LOG_DIR, "netdays.json")
                try:
                    self.net_days = oomph._T().NetDays(path).load()
                except Exception as e:  # noqa: B902
                    self.net_days = oomph._T().NetDays(path)
                    self.soft_error("netdays", repr(e))
            self.net.traffic.book = self.net_days
            ans = self.ledger.network(4 * INTERVAL)
            if ans:  # only an answer about the identity it holds now (after a move it asks about another)
                self.net.adopt(ans.get("key"), ans.get("asked"), ans.get("entry"))
            out = self.net.read(procs, gap=bool(gap))
            self.save_net_days()
            return out
        except Exception as e:  # noqa: B902
            if self.net is not None:
                self.net.traffic.reset()
            if not self.net_err:
                self.net_err = True
                self.event("daemon_error", where="net", error=repr(e)[:300])
            return None, {}, None

    def save_net_days(self, force=False):
        """netdays.json in the logger's own folder, at most once a minute (and at the stop): a failure is said at most
        hourly and costs the counters nothing (they are written again the next minute)."""
        b = self.net_days
        if b is None or not b.due(time.monotonic(), force):
            return
        try:
            write_atomic(os.path.join(LOG_DIR, "netdays.json"), b.dumps())
            b.written(time.monotonic())
        except Exception as e:  # noqa: B902
            b.written(time.monotonic())   # tried: the next try in a minute
            b.dirty = True
            self.soft_error("netdays", repr(e))

    # -- notifications
    def notify(self, title, msg, **kw):
        title, msg = oomph.notify_text(title, 80), oomph.notify_text(msg, 300)
        try:
            if oomph.plat().notify(title, msg, self.console):
                self.event("notified", title=title, msg=msg, **kw)
        except Exception as e:
            self.event("daemon_error", where="notify", error=str(e))

    # -- incidents
    def open_incident(self, t, reasons):
        """Open an incident headlined by its most severe reason. Right after an incident was
        closed for its length, the new one continues it: no notification, and the kill it
        announced stays announced. Only a kill (dialog, low swap) the continued incident had
        not reached is announced, once, as it would have been there."""
        reasons = oomph.sort_reasons(reasons)
        iid = datetime.datetime.fromtimestamp(t).strftime("%Y%m%d-%H%M%S")
        while self.quiet_id(iid):  # Linux: a quiet incident opened in this second keeps its folder
            iid = datetime.datetime.fromtimestamp(datetime.datetime.strptime(iid, "%Y%m%d-%H%M%S").timestamp() + 1).strftime(
                "%Y%m%d-%H%M%S")
        d = os.path.join(LOG_DIR, "incidents", iid)
        os.makedirs(d, exist_ok=True)
        rolled, self.rolled = self.rolled, None
        cont = rolled if rolled and t - rolled[1] <= INCIDENT_CLOSE_AFTER else None
        self.incident = {"id": iid, "start": t, "start_iso": now_iso(t), "last_trigger": t,
                         "reasons": reasons, "opened_by": reasons[0]["kind"], "open": True}
        rank, escalate = oomph.reason_rank(reasons[0]), False
        if cont:
            self.incident["continues"] = cont[0]
            escalate = rank >= oomph.ESCALATE_RANK and rank > cont[2] and not cont[3]
            if cont[3] or escalate:
                self.incident["escalated"] = t if escalate else cont[3]
        write_atomic(os.path.join(d, "incident.json"), json.dumps(self.incident, indent=1))
        self.event("incident_open", id=iid, reasons=reasons, **({"continues": cont[0]} if cont else {}))
        threading.Thread(target=self.dump_syslog, args=(d,), daemon=True).start()
        if escalate:
            self.last_notify = time.time()
            self.notify("Memory incident", "%s — papertrail: oomph incident %s" % (reasons[0]["desc"], iid), event="kill")
            self.alert("kill", self.incident, reasons[0]["desc"])
        elif not cont and time.time() - self.last_notify > NOTIFY_COOLDOWN:
            self.last_notify = time.time()
            self.notify("Memory incident", "%s — papertrail: oomph incident %s" % (reasons[0]["desc"], iid))
            self.alert("open", self.incident, reasons[0]["desc"])
        elif not cont:  # within the cool-down: no notification, no hook, but the journal line at critical, always
            self.journal(2, "Memory incident: %s — papertrail: oomph incident %s"
                         % (oomph.notify_text(reasons[0]["desc"], 300), iid))
        if cont and len(cont) > 4 and cont[4]:
            self.incident["alerted"] = True  # the hooks heard of the incident it continues: they hear of its close

    def join_incident(self, t, reasons):
        """Add the reasons the open incident doesn't have yet, keeping the most severe first.
        One that takes over the headline and is a kill, the dialog or low swap is announced
        once more, past the cool-down: the notification of an incident opened by pressure
        would otherwise be the only one, and name the lesser cause."""
        inc = self.incident
        inc["last_trigger"] = t
        known = {r["kind"] for r in inc["reasons"]}
        top = max([oomph.reason_rank(r) for r in inc["reasons"]] + [0])
        changed = False
        for r in reasons:
            if r["kind"] in known or len(inc["reasons"]) >= 20:
                continue
            known.add(r["kind"])
            inc["reasons"] = oomph.sort_reasons(inc["reasons"] + [r])
            changed = True
            rank = oomph.reason_rank(r)
            if rank > top and rank >= oomph.ESCALATE_RANK and not inc.get("escalated"):
                inc["escalated"] = t
                self.last_notify = time.time()
                self.notify("Memory incident", "%s — papertrail: oomph incident %s" % (r["desc"], inc["id"]),
                            event="kill")
                self.alert("kill", inc, r["desc"])
            elif r["kind"] in ("dialog", "lowmem", "jetsam_storm", "jetsam_report", "unowned", "stall") and \
                    time.time() - self.last_notify > NOTIFY_COOLDOWN:
                self.last_notify = time.time()
                self.notify("Memory incident", r["desc"])
            top = max(top, rank)
        if changed:  # readers see the new headline while it is still open
            try:
                write_atomic(os.path.join(LOG_DIR, "incidents", inc["id"], "incident.json"), json.dumps(inc, indent=1))
            except OSError as e:
                self.event("daemon_error", where="join_incident", error=str(e))

    def dump_syslog(self, d):
        oomph.plat().dump_syslog(d, oomph.SYSLOG_PREDICATE)

    def close_incident(self, t, rolled=False):
        """Close, summarise and write the report. Both read the samples one at a time: the
        report spans the day before, and the logger must not hold that in memory."""
        inc = self.incident
        self.incident = None
        inc["end"] = t
        inc["end_iso"] = now_iso(t)
        inc["open"] = False
        if rolled:
            inc["rolled"] = True
        d = os.path.join(LOG_DIR, "incidents", inc["id"])
        try:
            samples = oomph.iter_samples(inc["start"] - INCIDENT_LOOKBACK, t)
            events = oomph.load_events(inc["start"] - INCIDENT_LOOKBACK, t)
            inc["summary"] = oomph.summarize(samples, events)
            write_atomic(os.path.join(d, "incident.json"), json.dumps(inc, indent=1))
            html = oomph.incident_html(inc)
            write_atomic(os.path.join(d, "report.html"), html)
        except Exception as e:
            write_atomic(os.path.join(d, "incident.json"), json.dumps(inc, indent=1))
            self.event("daemon_error", where="close_incident", error=repr(e))
        self.event("incident_close", id=inc["id"], duration_s=round(t - inc["start"]), **({"rolled": True} if rolled else {}))
        if not rolled and inc.get("alerted"):
            self.close_alert(t, inc)

    def close_alert(self, t, inc):
        """The close record and journal line of an incident the hooks heard of (or of the one it continued)."""
        self.alert("close", inc, (inc.get("reasons") or [{}])[0].get("desc", ""))
        self.journal(5, "memory incident %s closed after %d min" % (inc["id"], round((t - inc["start"]) / 60)))

    # -- alert records and journal lines (Linux, 03 §5.13)
    def journal(self, level, text):
        P = oomph.plat()
        if hasattr(P, "journal"):
            P.journal(level, text)

    def alert(self, ev, inc, desc):
        """An alert record alerts/<incident>.<event>.json (open, kill, close) for the scripts in
        /etc/oomph/alert.d, which oomph-alert.service runs; the logger itself runs nothing. Only where the
        backend says so (Linux), never for a quiet incident or a roll-over (03 §5.13)."""
        if not getattr(oomph.plat(), "ALERTS", False) or inc.get("quiet"):
            return
        try:
            d = os.path.join(LOG_DIR, "alerts")
            os.makedirs(d, exist_ok=True)
            host = oomph.notify_text(((self.machine or {}).get("name") or os.uname()[1]), 64)
            rec = {"v": 1, "event": ev, "incident": inc["id"], "t": round(time.time(), 3), "iso": now_iso(), "host": host,
                   "level": "notice" if ev == "close" else "critical", "title": "Memory incident on %s" % host,
                   "message": oomph.notify_text(desc, 300),
                   "report": os.path.join(LOG_DIR, "incidents", inc["id"], "report.html" if ev == "close" else "")}
            if inc.get("continues"):  # a roll-over's next part: its close ends what the first part opened
                rec["continues"] = inc["continues"]
            write_atomic(os.path.join(d, "%s.%s.json" % (inc["id"], ev)), json.dumps(rec))
            inc["alerted"] = True
            self.alert_t = time.time()
            self.beat()
        except OSError as e:
            self.event("daemon_error", where="alert", error=str(e)[:300])

    def beat(self):
        """alerts/.beat rewritten while an alert record is young: each rewrite starts oomph-alert.path again, so
        a record written while the runner was finishing is not left until the next one (03 Appendix A)."""
        if self.alert_t and time.time() - self.alert_t < ALERT_BEAT_S:
            try:
                write_atomic(os.path.join(LOG_DIR, "alerts", ".beat"), "%.1f\n" % time.time())
            except OSError:
                pass

    # -- quiet incidents (Linux, 03 §5.6): containers at their own limit
    def quiet_storms(self, t):
        """Cgroups that hit their own limit five times in ten minutes share one quiet incident per machine and
        day: no notification, no alert, a journal line at notice. While it is open each further cgroup joins
        it; after it closed, the day's later storms are folded into it (`repeats`) and it is written again at
        its next close."""
        with self.lock:
            storms, self.storms = self.storms, []
        q = self.quiet
        if storms:
            if q is None:
                day = datetime.date.fromtimestamp(t).strftime("%Y%m%d")
                q = self.quiet_of_day(day)
                if q is None:
                    iid = datetime.datetime.fromtimestamp(t).strftime("%Y%m%d-%H%M%S")
                    while os.path.exists(os.path.join(LOG_DIR, "incidents", iid)) or \
                            (self.incident and self.incident["id"] == iid):
                        t += 1
                        iid = datetime.datetime.fromtimestamp(t).strftime("%Y%m%d-%H%M%S")
                    q = {"id": iid, "start": t, "start_iso": now_iso(t), "quiet": True, "open": True, "cgroups": [],
                         "opened_by": "cgroup_oom_storm", "reasons": []}
                    self.event("incident_open", id=iid, quiet=True, reasons=[{"kind": "cgroup_oom_storm", "t": t}])
                else:
                    q.update(open=True, repeats=q.get("repeats", 0) + 1)
                    q.pop("end", None)
                    q.pop("end_iso", None)
                self.quiet = q
            for name, ooms, cg, at in storms:
                row = next((c for c in q["cgroups"] if c["name"] == name), None)
                if row is None:
                    row = {"name": name, "ooms": 0, "first": round(at, 1)}
                    q["cgroups"].append(row)
                row.update(ooms=max(row["ooms"], ooms), last=round(at, 1))
            q["cgroups"].sort(key=lambda c: -c["ooms"])
            q["more"] = max(0, len(q["cgroups"]) - 20)
            del q["cgroups"][20:]
            q["last_trigger"] = t
            top = q["cgroups"][0]
            desc = oomph.notify_text("%s: %d OOMs at its limit" % (top["name"], top["ooms"]), 44) \
                if len(q["cgroups"]) == 1 else "%d containers hit their limit repeatedly" % (len(q["cgroups"]) + q["more"])
            new = not q["reasons"]
            q["reasons"] = [{"kind": "cgroup_oom_storm", "t": q["start"], "desc": desc}]
            try:
                d = os.path.join(LOG_DIR, "incidents", q["id"])
                os.makedirs(d, exist_ok=True)
                write_atomic(os.path.join(d, "incident.json"), json.dumps(q, indent=1))
            except OSError as e:
                self.event("daemon_error", where="quiet_incident", error=str(e)[:300])
            if new:
                self.journal(5, "containers at their own memory limit: %s (quiet incident %s)" % (desc, q["id"]))
        elif q is not None and t - q.get("last_trigger", t) > INCIDENT_CLOSE_AFTER:
            self.quiet = None
            q.update(open=False, end=t, end_iso=now_iso(t))
            d = os.path.join(LOG_DIR, "incidents", q["id"])
            try:
                q["summary"] = oomph.summarize(oomph.iter_samples(q["start"] - INCIDENT_LOOKBACK, t),
                                               oomph.load_events(q["start"] - INCIDENT_LOOKBACK, t))
                write_atomic(os.path.join(d, "incident.json"), json.dumps(q, indent=1))
                write_atomic(os.path.join(d, "report.html"), oomph.incident_html(q))
            except Exception as e:
                write_atomic(os.path.join(d, "incident.json"), json.dumps(q, indent=1))
                self.event("daemon_error", where="close_incident", error=repr(e)[:300])
            self.event("incident_close", id=q["id"], quiet=True, duration_s=round(t - q["start"]))

    def quiet_id(self, iid):
        """Is `iid` the folder of a quiet incident (open, or written today)?"""
        if self.quiet and self.quiet["id"] == iid:
            return True
        try:
            with open(os.path.join(LOG_DIR, "incidents", iid, "incident.json")) as f:
                return json.load(f).get("quiet") is True
        except (OSError, ValueError, AttributeError):
            return False

    def quiet_of_day(self, day):
        """Today's quiet incident, closed, to fold a later storm into; None if there is none."""
        for f in sorted(glob.glob(os.path.join(LOG_DIR, "incidents", day + "-*", "incident.json")), reverse=True):
            try:
                with open(f) as h:
                    inc = json.load(h)
            except (OSError, ValueError):
                continue
            if isinstance(inc, dict) and inc.get("quiet") and isinstance(inc.get("cgroups"), list):
                return inc
        return None

    # -- maintenance
    def maintenance(self):
        today = datetime.date.today()
        for f in glob.glob(os.path.join(LOG_DIR, "samples-*.jsonl*")) + glob.glob(os.path.join(LOG_DIR, "procs-*.jsonl*")):
            m = re.search(r"(?:samples|procs)-(\d{4}-\d{2}-\d{2})\.jsonl(\.gz)?$", f)
            if not m:
                continue
            day = datetime.date.fromisoformat(m.group(1))
            if (today - day).days > RETAIN_DAYS:
                os.remove(f)
            elif day < today and not m.group(2):
                with open(f, "rb") as src, gzip.open(f + ".gz", "wb") as dst:
                    shutil.copyfileobj(src, dst)
                os.chmod(f + ".gz", 0o644)
                os.remove(f)
        ev = os.path.join(LOG_DIR, "events.jsonl")
        if os.path.exists(ev) and os.path.getsize(ev) > 20 * MB:
            os.replace(ev, ev + ".1")
        cutoff = time.time() - INCIDENT_RETAIN_DAYS * 86400
        quiet = time.time() - QUIET_RETAIN_DAYS * 86400
        for d in glob.glob(os.path.join(LOG_DIR, "incidents", "*")):
            m = os.path.getmtime(d)
            if m < cutoff:
                shutil.rmtree(d, ignore_errors=True)
            elif m < quiet and (not self.quiet or self.quiet["id"] != os.path.basename(d)):
                try:
                    with open(os.path.join(d, "incident.json")) as f:
                        if json.load(f).get("quiet"):
                            shutil.rmtree(d, ignore_errors=True)
                except (OSError, ValueError, AttributeError):
                    pass
        for f in glob.glob(os.path.join(LOG_DIR, "alerts", "*.json")):
            try:
                if os.path.getmtime(f) < time.time() - ALERT_KEEP_S:
                    os.remove(f)
            except OSError:
                pass

    # -- main loop
    def sample(self):
        P = oomph.plat()
        t = time.time()
        sysm = P.system_memory()
        away = P.away_state()
        if away.get("uid") is not None:
            self.console = {"uid": away["uid"], "user": away["user"]}
        procs = P.collect_procs()
        up = P.uptime_s()  # here, not later: the Meter's interval must be the process table's
        killed = None
        if self.kills is not None:  # Linux: from the journal (or the kernel's counter), one event per sample
            killed = self.kills.flush(max(self.prev_pressure or 1, sysm.get("pressure") or 1), procs)
            jetsam_kills = killed["kills"]
            if killed["victims"] or killed["by"]:
                self.event("oom_kill", kills=killed["kills"], cgroup=killed["cgroup"], ooms=killed["ooms"],
                           by=killed["by"], top=killed["top"], victims=killed["victims"])  # (machine-wide, at a limit)
        else:
            jetsam_kills = self.flush_jetsam()

        big = {(p["pid"], p["start"]): (p["name"], round(p["fp"] / MB)) for p in procs.values()
               if p["fp"] >= GONE_MIN_MB * MB}
        gone = [{"pid": k[0], "name": v[0], "mb": v[1]} for k, v in self.prev_big.items() if k not in big
                and k[0] not in procs]
        # a pid that is still present with the same start time is not gone
        self.prev_big = big

        gap = stall = None
        if self.prev_t and t - self.prev_t > 3 * (HOT_INTERVAL if self.hot else INTERVAL) + 5:
            gap = round(t - self.prev_t)
            asleep = max(0.0, (t - self.prev_t) - (up - self.prev_up)) if self.prev_up is not None else gap
            if asleep >= gap / 2:
                self.event("sleep_gap", seconds=gap, asleep_s=round(asleep))
            else:
                # awake, yet the daemon didn't get to run: the system is starved
                stall = gap
                self.event("stall", seconds=gap, pressure=sysm["pressure"], swap_used_gb=sysm["swap_used_gb"])
                if gap >= STALL_TRIGGER_S:
                    with self.lock:
                        self.pending_triggers.append({"kind": "stall", "t": t,
                            "msg": "oomph couldn't run for %d s while the %s was awake — the system is starved for memory"
                            % (gap, "Mac" if P.OS == "macos" else "machine")})
        self.prev_t, self.prev_up = t, up
        blocks, use = self.resources(P, procs, sysm.get("ram_gb"), bool(gap), up)
        top, groups, sessions, session_of = summarize_procs_rates(procs, use)
        net, nets, net_dt = self.network(P, procs, gap) if hasattr(P, "net_route") else (None, {}, None)

        s = {"t": round(t, 1), "iso": now_iso(t), "hot": self.hot, "os": P.OS}
        if gap:
            s["gap"] = gap
        if stall:
            s["stall"] = stall
        s.update(sysm)
        s.update(P.ownership(sysm, procs))
        s["jetsam_kills"] = jetsam_kills
        if killed is not None:
            s["cgroup_kills"] = killed["cgroup"]
            big = [{"name": v["name"], "mb": v.get("mb"), "by": v["by"]} for v in killed["victims"] if v["by"] != "cgroup"]
            if big:
                s["killed"] = big[:3]
        s.update(blocks)  # cpu, gpu, disks, io (02 §5.1): each where it could be read
        s["away"] = {k: away[k] for k in ("idle_s", "display_on", "locked", "sleep_preventers")}
        s["top"] = top
        s["groups"] = groups
        s["claude"] = sessions
        s.update(rate_lists(procs, use, session_of, P.group_key, group_of=P.group_of))
        names = cpu_names(procs, use)
        if names:
            s["cpu_names"] = names
        T = oomph._T() if net is not None else None
        if net is not None:  # internet traffic (NET, 1.15): measured on every logger that can, the remote addresses dropped
            s["net"] = net
            names = T.by_name(nets, procs, net_dt) if net_dt else []
            if names:
                s["net_names"] = names
        # Retire reservations of sessions that died or expired, close to when it happened, and
        # copy the live ones into the sample. The shared ledger directory is world-writable, so
        # the daemon never opens anything in it: its thread hands the work to an unprivileged
        # child and the sample carries the last snapshot that child answered with (none if it
        # is older than two intervals).
        leases = self.ledger.latest(2 * (HOT_INTERVAL if self.hot else INTERVAL))
        pools = None
        cp = cpu_pool_block(s.get("cpu"), leases, self.cpu_others)
        if cp is not None:  # what only the logger knows well, for admission (02 §5.2): current.json only
            self.cpu_others = cp.get("others", self.cpu_others)
            pools = {"t": s["t"], "cpu": cp}
        if net is not None:  # the line each way (NET 12.8), while this network has a figure: what admission needs
            try:
                npools = T.pool_blocks(net, self.ledger.network(4 * INTERVAL), leases, self.net_prev, self.net_days, t)
            except Exception as e:  # costs the pools, never the sample; said once per start
                npools = None
                self.net_prev.clear()
                if not self.net_pools_said:
                    self.event("daemon_error", where="net pools", error=repr(e)[:300])
                self.net_pools_said = True
            if npools:
                pools = dict(pools or {"t": s["t"]}, **npools)
        rates = {pid: u["cpu"] for pid, u in use.items() if "cpu" in u} if use else None
        writes = {pid: u["w"] for pid, u in use.items() if u.get("w")} if use else None
        gpus = {pid: u["gpu"] for pid, u in use.items() if u.get("gpu")} if use else None
        net_in = {"network": net["network"], "gw": self.net.ident.tup[1], "subnet": self.net.ident.tup[2],
                  "dt": round(net_dt, 2) if net_dt else None, "complete": net.get("src") == "flows"} \
            if net and net.get("network") and self.net else None
        self.ledger.offer(dict({k: v for k, v in s.items() if k not in ("top", "groups", "claude", "cpu_names", "net_names")
                                and k not in TOP_RATES}, **({"pools": pools} if pools else {})),
                          procs, rates or None, writes or None, gpus or None, nets or None, net_in)
        if leases:  # memory sessions have reserved through oomph's ledger (purposes left out where it is a group's)
            s["leases"] = [dict(x, purpose="?", project=None) for x in leases] if ledger_kept_to_group() else leases
        if gone:
            s["gone"] = gone
        if self.incident:
            s["incident"] = self.incident["id"]

        day = datetime.date.fromtimestamp(t).isoformat()
        row, procs = oomph.split_sample(s)    # the day split (ARCH-10, 1.16.0)
        with self.lock:
            append_json(os.path.join(LOG_DIR, "samples-%s.jsonl" % day), row)
            if procs:
                append_json(os.path.join(LOG_DIR, "procs-%s.jsonl" % day), procs)
        cur = dict(s, fmt=oomph.FMT)
        if pools:
            cur["pools"] = pools
        try:   # the capsule and the tiles' words, once, for every program that shows them (PARITY-1, 1.16.0)
            self.net_ring.append(_view().net_point(s))
            cur["view"] = _view().view_block(cur, [x for x in self.net_ring if x])
        except Exception as e:  # noqa: B902  the view is a convenience: never a reason to miss a sample
            self.soft_error("view", e)
        # what admission keeps free and what grants still hold (1.16.0: the ledger stores no state; its readers,
        # here and on another machine, take these from the logger's current sample)
        try:
            cur["margin_gb"] = round(oomph.margin_for(s), 1)
            cur["reserved_gb"] = round(sum(max(0.0, (x.get("gb") or 0) - (x.get("used_gb") or 0))
                                           for x in s.get("leases") or () if x.get("state") == "granted"), 1)
        except (KeyError, TypeError, ValueError):
            pass
        if net_dt and nets:  # who moves the most now (`oomph ps --net`): current.json only, like pools
            tn = T.top_net(nets, procs, net_dt, session_of, P.group_key, group_of=P.group_of)
            if tn:
                cur["top_net"] = tn
        if self.machine is None:
            try:
                self.machine = P.machine()
            except Exception as e:  # who this machine is matters less than the sample
                self.machine = {"os": P.OS}
                self.event("daemon_error", where="machine", error=repr(e)[:300])
        if self.kills is not None and isinstance(self.machine.get("measures"), dict):
            self.machine["measures"]["kills"] = self.kills.mode  # journal, or count where it cannot be read
        cur["daemon"] = {"pid": os.getpid(), "version": VERSION, "started": self.started,
                         "interval": HOT_INTERVAL if self.hot else INTERVAL,
                         "incident": self.incident["id"] if self.incident else None,
                         "root": os.geteuid() == 0, "machine": self.machine}
        if getattr(self, "sample_ms", None) is not None:   # the last sample's own wall time (the refactor's gates)
            cur["daemon"]["sample_ms"] = self.sample_ms
        if P.OS != "macos":
            cur["daemon"].update(user=oomph._whoami(), all_procs=bool((self.machine.get("measures") or {}).get("all_procs")))
            if self.quiet:
                cur["daemon"]["quiet"] = self.quiet["id"]
        self.beat()
        if self.full is not None or self.full_off:
            cur["daemon"]["ioreport"] = self.full.status() if self.full is not None else self.full_off
        if self.net is not None and self.net.status:  # nettop took too long or listed too much: totals only for now
            cur["daemon"]["net"] = self.net.status
        write_atomic(os.path.join(LOG_DIR, "current.json"), json.dumps(cur))
        return s

    hot = False

    def evaluate(self, s):
        t = s["t"]
        pr = s["pressure"]
        self.pressure_now = pr if isinstance(pr, int) else 0
        if self.prev_pressure is not None and pr != self.prev_pressure:
            if self.flap is None and t - self.last_pr_event > FLAP_WINDOW:
                self.event("pressure_change", old=self.prev_pressure, new=pr,
                           swap_used_gb=s["swap_used_gb"], disk_free_gb=s["disk_free_gb"],
                           idle_s=s["away"]["idle_s"])
                self.last_pr_event = t
            else:  # flapping: count it, report once it settles (or every 15 min)
                f = self.flap = self.flap or {"since": t, "flips": 0, "levels": {self.prev_pressure}}
                f["flips"] += 1
                f["levels"].add(pr)
                f["last"] = t
        self.prev_pressure = pr
        if self.flap and (t - self.flap["last"] > FLAP_WINDOW or t - self.flap["since"] >= FLAP_REPORT_EVERY):
            f, self.flap = self.flap, None
            self.event("pressure_flapping", since=now_iso(f["since"]), flips=f["flips"],
                       levels=[oomph.PRESSURE.get(x, x) for x in sorted(f["levels"])],
                       now=oomph.PRESSURE.get(pr, pr), swap_used_gb=s["swap_used_gb"])
            self.last_pr_event = t

        self.swap_hist = [(tt, v) for tt, v in self.swap_hist if t - tt <= 60] + [(t, s["swap_used_gb"])]
        swap_jump = s["swap_used_gb"] - min(v for _, v in self.swap_hist) > 0.5

        with self.lock:
            trig = self.pending_triggers
            self.pending_triggers = []
        reasons = [{"kind": x["kind"], "desc": x["msg"][:120], "t": x["t"]} for x in trig]
        u, lim = s.get("unowned_gb"), oomph.unowned_limit_gb(s["ram_gb"])
        if u is not None and u >= lim:
            self.unowned_since = self.unowned_since or t
            if t - self.unowned_since >= UNOWNED_SUSTAIN_S:
                if not self.unowned_flagged:
                    self.unowned_flagged = True
                    gpu = [g.get("mem_alloc_gb") for g in s.get("gpu") or () if isinstance(g, dict)]
                    gpu = [x for x in gpu if isinstance(x, (int, float))]
                    self.event("unowned_memory", gb=u, procs_gb=s.get("procs_gb"),
                               compressor_logical_gb=s["compressor_logical_gb"],
                               **({"gpu_alloc_gb": round(sum(gpu), 2)} if gpu else {}))
                reasons.append({"kind": "unowned", "t": t, "desc": "%.0f GB of memory belongs to no process — likely a GPU "
                                "or driver leak; save your work and restart before the Mac freezes" % u})
        else:
            self.unowned_since = None
            if self.unowned_flagged and (u is None or u < 0.75 * lim):
                self.unowned_flagged = False
                self.event("unowned_memory_cleared", gb=u)
        if pr >= 4 and s.get("os") == "linux":
            psi = s.get("psi") if isinstance(s.get("psi"), dict) else {}
            reasons.append({"kind": "pressure", "t": t, "desc": "pressure CRITICAL (stalled %d%%, fully %d%%)" % (
                round(psi.get("mem_some") or 0), round(psi.get("mem_full") or 0)) if psi else
                "pressure CRITICAL (%.1f GB available)" % ((s.get("linux") or {}).get("avail_gb") or 0)})
        elif pr >= 4:
            reasons.append({"kind": "pressure", "desc": "Memory pressure CRITICAL (swap %.1f GB, disk %.0f GB free)"
                            % (s["swap_used_gb"], s["disk_free_gb"]), "t": t})
        if self.kills is not None:
            try:
                self.quiet_storms(t)
            except Exception as e:  # a quiet incident lost costs no sample
                self.soft_error("quiet_incident", repr(e))
        inc = self.incident
        if inc and t - inc.get("start", t) >= INCIDENT_MAX_S:
            if t - inc.get("last_trigger", t) <= INCIDENT_CLOSE_AFTER:  # still going: continued below
                top = max([oomph.reason_rank(r) for r in inc.get("reasons", [])] + [0])
                # a kill it opened with was announced then: the continuation doesn't announce it again
                done = inc.get("escalated") or (inc.get("start") if top >= oomph.ESCALATE_RANK else None)
                self.rolled = (inc["id"], t, top, done, inc if inc.get("alerted") else None)
                self.close_incident(t, rolled=True)
            else:  # left open across a sleep or a restart: it ended, a trigger now opens a new one
                self.close_incident(t)
        r = self.rolled
        if r and t - r[1] > INCIDENT_CLOSE_AFTER:  # rolled over, then nothing went on: it ended
            self.rolled = None
            if r[4]:
                self.close_alert(t, r[4])
        if reasons:
            if self.incident:
                self.join_incident(t, reasons)
            else:
                self.open_incident(t, reasons)
        elif self.incident and t - self.incident["last_trigger"] > INCIDENT_CLOSE_AFTER:
            self.close_incident(t)

        # swap grows on the startup disk of a Mac: there a full disk is a memory problem (roadmap 03 §5.4)
        mac = s.get("os", "macos") == "macos"
        pools = [p for p in s.get("disks") or () if isinstance(p, dict) and isinstance(p.get("id"), str)] \
            if isinstance(s.get("disks"), list) else None
        if not any(p["id"] == "data" and p.get("watch") for p in pools or ()) and mac and \
                s["disk_free_gb"] < DISK_LOW_GB and time.time() - self.last_disk_notify > DISK_COOLDOWN:
            self.last_disk_notify = time.time()     # a logger without the disks block: the startup disk as before
            self.disk_low_at["data"] = t            # (one cooldown for both ways, whichever told it)
            self.event("disk_low", disk_free_gb=s["disk_free_gb"])
            self.notify("Disk space low", "Only %.0f GB free — swap can't grow, risk of memory kills."
                        % s["disk_free_gb"])
        try:
            self.resource_events(s, t, pools, mac)
        except Exception as e:  # an event lost costs no sample
            self.soft_error("resource_events", repr(e))

        self.hot = bool(pr >= 2 or swap_jump or s.get("jetsam_kills") or (mac and s["disk_free_gb"] < 5) or self.incident
                        or self.filling)

    def resource_events(self, s, t, pools, mac):
        """The events of the other resources (roadmap 02 §5.3): the thermal level changed (batched like
        pressure flips), the cores saturated for ten minutes and when that is over, a watched disk low
        (per disk) or filling fast, a disk that came or went. Times are the sample's."""
        cpu = s.get("cpu") if isinstance(s.get("cpu"), dict) else {}
        busy, n = cpu.get("busy"), cpu.get("n")
        th = cpu.get("therm")
        if isinstance(th, int) and not isinstance(th, bool):
            if self.prev_therm is not None and th != self.prev_therm:
                if self.therm_batch is None and t - self.last_therm_event > FLAP_WINDOW:
                    self.event("thermal", old=self.prev_therm, new=th, busy=busy)
                    self.last_therm_event = t
                else:
                    b = self.therm_batch = self.therm_batch or {"old": self.prev_therm, "flips": 0, "since": t}
                    b["flips"], b["last"] = b["flips"] + 1, t
            self.prev_therm = th
            b = self.therm_batch
            if b and (t - b["last"] > FLAP_WINDOW or t - b["since"] >= FLAP_REPORT_EVERY):
                self.therm_batch = None
                self.event("thermal", old=b["old"], new=th, busy=busy, flips=b["flips"])
                self.last_therm_event = t
        ok = isinstance(busy, (int, float)) and not isinstance(busy, bool) and isinstance(n, int) and n > 0
        if self.sat_since is not None and (not ok or t - self.sat_last > CPU_SAT_GAP):
            if self.sat_on:     # a sleep or a logger gap (no rates after one) ends the episode where it was last seen
                self.event("cpu_saturated_cleared", n=self.sat_n, minutes=round((self.sat_last - self.sat_since) / 60),
                           gap=round(t - self.sat_last))
            self.sat_since, self.sat_on = None, False
        if ok:
            if busy >= CPU_SAT * n:
                self.sat_since = self.sat_since or t
                if not self.sat_on and t - self.sat_since >= CPU_SAT_S and t - self.last_sat >= CPU_SAT_COOLDOWN:
                    self.sat_on, self.last_sat = True, t
                    names = [x for x in s.get("cpu_names") or () if isinstance(x, dict)][:5]
                    self.event("cpu_saturated", busy=busy, n=n, minutes=round((t - self.sat_since) / 60),
                               **({"top": {x["name"]: x["cpu"] for x in names}, "top_n": {x["name"]: x["n"] for x in names}}
                                  if names else {"top": _by_name(s.get("top_cpu"), "cpu")}))
            elif busy < CPU_SAT_CLEAR * n or not self.sat_on:   # once saturated, over only below the lower mark
                if self.sat_on:
                    self.event("cpu_saturated_cleared", busy=busy, n=n, minutes=round((t - self.sat_since) / 60))
                self.sat_since, self.sat_on = None, False
            self.sat_last, self.sat_n = t, n
        if pools is None:
            return
        for p in pools:
            if not p.get("watch") or not isinstance(p.get("free_gb"), (int, float)):
                continue
            pid, free = p["id"], p["free_gb"]
            what = dict(pool=pid, mount=p.get("mount"), name=p.get("name"), free_gb=free)
            crit = p["crit_gb"] if isinstance(p.get("crit_gb"), (int, float)) else 5
            if p.get("level") in ("low", "critical") and t - self.disk_low_at.get(pid, -1e18) > DISK_COOLDOWN:
                self.disk_low_at[pid] = t
                if pid == "data" and not mac:           # Linux: no swap on it, so no memory wording (03 §5.4)
                    self.event("disk_low", disk_free_gb=free, level=p["level"], **what)
                    self.notify("Disk space low", "Only %.0f GB free on %s." % (
                        free, oomph.notify_text(p.get("mount") or "/", 40)))
                elif pid == "data":
                    self.last_disk_notify = time.time()
                    self.event("disk_low", disk_free_gb=s.get("disk_free_gb", free), level=p["level"], **what)
                    self.notify("Disk space low", "Only %.0f GB free — swap can't grow, risk of memory kills." % free)
                else:
                    self.event("disk_low", level=p["level"], **what)
                    self.notify("Disk space low", "Only %.0f GB free on %s." % (free, oomph.notify_text(p.get("name"), 40)))
            hist = [x for x in self.free_hist.get(pid, ()) if t - 600 <= x[0] < t] + [(t, free)]
            self.free_hist[pid] = hist
            back = [x for x in hist if t - x[0] >= DISK_FILL_S]
            filling = None
            if back and t - back[-1][0] <= 2.5 * DISK_FILL_S:
                t0, f0 = back[-1]
                rate = (f0 - free) / ((t - t0) / 60.0)
                if f0 - free >= DISK_FILL_GB and rate > 0:
                    eta = max(0.0, (free - crit) / rate)
                    if eta <= DISK_FILL_ETA_MIN:
                        filling = (round(rate, 2), round(eta, 1))
            if filling is None:
                self.filling.pop(pid, None)
                continue
            self.filling[pid] = t
            if t - self.fill_at.get(pid, -1e18) > DISK_FILL_COOLDOWN:
                self.fill_at[pid] = t
                self.event("disk_filling", rate_gb_min=filling[0], eta_min=filling[1], top=_by_name(s.get("top_io"), "w"),
                           **what)
            if filling[1] < DISK_FILL_NOTIFY_MIN and t - self.fill_told.get(pid, -1e18) > DISK_FILL_COOLDOWN:
                self.fill_told[pid] = t
                self.notify("Disk filling up", "%s: %.0f GB free, full in about %d min at %.1f GB a minute." % (
                    oomph.notify_text(p.get("name") or pid, 40), free, max(1, round(filling[1])), filling[0]),
                    event="disk_filling")
        cur = {p["id"]: (bool(p.get("watch")), p.get("mount"), p.get("name")) for p in pools}
        for d in (self.filling, self.free_hist):        # a disk that went is neither filling nor remembered
            for pid in [k for k in d if k not in cur or not cur[k][0]]:
                del d[pid]
        prev, self.prev_pools = self.prev_pools, cur
        if prev is None or t - self.started < VOLUME_SETTLE_S:
            return
        def what(a, b):
            return None if a is None and b is None else "mounted" if a is None else "unmounted" if b is None else \
                ("watched" if b[0] else "unwatched") if a[0] != b[0] else None

        for pid in [k for k, w in self.vol_at.items() if t - w > VOLUME_QUIET_S and k not in self.vol_held]:
            del self.vol_at[pid]                        # (only the recent ones are kept)
        for pid in sorted(set(cur) | set(prev) | set(self.vol_held)):
            a, b, held = prev.get(pid), cur.get(pid), self.vol_held.get(pid)
            if what(a, b):
                if held is None and t - self.vol_at.get(pid, -1e18) > VOLUME_QUIET_S:
                    x = b or a
                    self.event("volume", pool=pid, mount=x[1], name=x[2], what=what(a, b))
                    self.vol_at[pid] = t
                    continue
                held = self.vol_held.setdefault(pid, [a, 0, None])
                held[1], held[2] = held[1] + 1, b or a
            if held and t - self.vol_at.get(pid, -1e18) > VOLUME_QUIET_S:
                del self.vol_held[pid]                  # the quiet time is over: how it is now against what was told
                if what(held[0], b):
                    x = b or held[2]
                    self.event("volume", pool=pid, mount=x[1], name=x[2], what=what(held[0], b), changes=held[1])
                    self.vol_at[pid] = t

    def run(self):
        cfg = getattr(oomph.plat(), "configure", None)
        if cfg is not None:
            cfg(logger=True)  # Linux: its service's own memory limit is not the machine's (1.15.3)
        signal.signal(signal.SIGTERM, self.stop)
        signal.signal(signal.SIGINT, self.stop)
        self.event("daemon_start", version=VERSION, pid=os.getpid(), root=os.geteuid() == 0,
                   **({"os": oomph.plat().OS, "user": oomph._whoami()} if oomph.plat().OS != "macos" else {}))
        # resume a still-open incident after restart
        for f in sorted(glob.glob(os.path.join(LOG_DIR, "incidents", "*", "incident.json")))[-3:]:
            try:
                inc = json.load(open(f))
                if inc.get("open") and inc.get("quiet"):
                    self.quiet = inc
                elif inc.get("open"):
                    self.incident = inc
            except Exception:
                pass
        P = oomph.plat()
        if P.OS == "macos":  # kills are read from the unified log
            threading.Thread(target=self.stream_loop, daemon=True).start()
            threading.Thread(target=self.poll_loop, daemon=True).start()
        if hasattr(P, "KillWatcher"):  # Linux: from the journal, or the kernel's counter (03 §5.5)
            try:
                os.makedirs(STATE_DIR, exist_ok=True)
            except OSError:
                pass
            self.kills = P.KillWatcher(STATE_DIR, trigger=self.trigger, storm=self.cgroup_storm, event=self.event).start()
        if hasattr(P, "PressureWatch"):
            P.PressureWatch(self.wake.set, lambda: self.hot).start()
        self.ledger.start()
        while not self.stopping:
            t0 = time.time()
            try:
                if t0 - self.last_maint > 3600:
                    self.last_maint = t0
                    self.maintenance()
                c0 = time.perf_counter()
                s = self.sample()
                self.sample_ms = round((time.perf_counter() - c0) * 1000, 1)   # current.json's next daemon block
                self.evaluate(s)
            except Exception as e:
                self.event("daemon_error", where="loop", error=repr(e))
            delay = (HOT_INTERVAL if self.hot else INTERVAL) - (time.time() - t0)
            self.wake.wait(max(delay, 1))
            self.wake.clear()

    def stop(self, *_):
        self.stopping = True
        if self.kills is not None:
            self.kills.stop()
        if self.full is not None:  # a reading this signal interrupts is not a crash of the helper
            self.full.close(final=True)
        self.save_net_days(force=True)   # the day counters of the last minute (NET 12.8)
        if self.stream_proc:
            try:
                self.stream_proc.terminate()
            except Exception:
                pass
        self.event("daemon_stop")
        sys.exit(0)


if __name__ == "__main__":
    Daemon().run()
