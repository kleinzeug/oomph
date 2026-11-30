"""What oomph measures, apart from the logger (LOGGER-4, 1.16): the rates of the cores, the GPU and the disks (Meter),
the GPU's figure at full speed (FullSpeed), the disks (Volumes), the summaries of the processes and the per-resource
lists (summarize_procs, summarize_procs_rates, rate_lists, cpu_names), one live measurement (measure) and the
logger's cores pool (cpu_pool_block). The CLI (oomph ps, status --live, check --measure, volumes, the MCP answers)
imports this module, not the logger: backends, then this, then oomph, then oomphd, with no cycle. oomphd imports
these names from here (and re-exports them for the tests and older callers). Standard library only."""
import json
import os
import select
import stat
import subprocess
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import oomph  # noqa: E402  (the paths, the backends, loads_untrusted)

LOG_DIR = oomph.LOG_DIR
TOP_N = 25
GROUPS_N = 15
GPU_REGISTRY_IDLE_S = 60  # s between reads of the GPU registry while the GPU idles (LOGGER-11); every sample else
GPU_IDLE_PCT = 2.0        # ... "idles": its last figure under this
MB = 1024 * 1024
GB = 1024 * MB
# ---------------------------------------------------------------- CPU, GPU, I/O and disks (roadmap 02 §4, §5.1)
TOP_RATES = {"top_cpu": ("cpu", 8), "top_gpu": ("gpu", 5), "top_io": ("w", 5)}
CPU_NAMES_N = 5           # rows of the sample's cpu_names (the cores by process name)
# ---------------------------------------------------------------- the GPU at full speed (roadmap 02 §4.2, §10.6)
IOREPORT_TOL = 0.02     # the residencies add up to the helper's interval within this share
IOREPORT_BAD_OFF = 60   # unusable readings in a row that switch the figure off until the next boot
IOREPORT_MAX = 1 << 62  # bound of an interval or a residency (Mach units): a bigger number is a bad reading


# ---------------------------------------------------------------- processes
def summarize_procs(procs):
    """The top processes, the biggest groups and the agent sessions of a process table, as a
    sample carries them. The backend says what a group and a session root are."""
    return summarize_procs_rates(procs)[:3]


def _rates(e, x, keys=("cpu", "gpu", "w")):
    """A process's, group's or session's rates (cores, % of the GPU, MB/s written), each only when
    it is not zero."""
    for k in keys:
        v = round(x.get(k) or 0.0, 2)
        if v > 0:
            e[k] = v
    return e


def summarize_procs_rates(procs, use=None):
    """summarize_procs, and with `use` (the Meter's rates per pid) the same lists with their rates,
    plus session_of (pid -> the agent session it runs in)."""
    P = oomph.plat()
    is_claude = P.is_agent
    group_of = P.group_of  # Linux: by cgroup
    use = use or {}
    groups = {}
    for p in procs.values():
        g = groups.setdefault(group_of(p), [0, 0, 0.0, 0.0])
        g[0] += p["fp"]
        g[1] += 1
        u = use.get(p["pid"])
        if u:
            g[2] += u.get("cpu") or 0.0
            g[3] += u.get("gpu") or 0.0
    grp = [_rates({"name": k, "mb": round(v[0] / MB), "n": v[1]}, {"cpu": v[2], "gpu": v[3]})
           for k, v in sorted(groups.items(), key=lambda kv: kv[1][0], reverse=True)[:GROUPS_N]]

    children = {}
    for p in procs.values():
        children.setdefault(p["ppid"], []).append(p["pid"])

    sessions, session_of = [], {}
    for p in procs.values():
        if not is_claude(p):
            continue
        anc, q, nested = p["ppid"], 0, False
        while anc in procs and q < 64:
            if is_claude(procs[anc]):
                nested = True
                break
            anc, q = procs[anc]["ppid"], q + 1
        if nested:
            continue
        stack, members = [p["pid"]], []
        while stack:
            cur = stack.pop()
            members.append(cur)
            stack.extend(children.get(cur, []))
        for m in members:
            session_of[m] = p["pid"]
        desc = [procs[m] for m in members if m != p["pid"] and m in procs]
        big = max(desc, key=lambda d: d["fp"]) if desc else None
        tot = {k: sum((use.get(m) or {}).get(k) or 0.0 for m in members) for k in ("cpu", "gpu", "w")} if use else {}
        sessions.append(_rates({
            "pid": p["pid"], "cwd": P.proc_cwd(p["pid"]),
            "mb": round(sum(procs[m]["fp"] for m in members if m in procs) / MB),
            "own_mb": round(p["fp"] / MB), "n": len(members),
            "biggest": {"name": big["name"], "pid": big["pid"], "mb": round(big["fp"] / MB)} if big else None,
        }, tot))
    sessions.sort(key=lambda s: s["mb"], reverse=True)

    # g: app group, pn: parent's name, s: Claude session it runs under (for the report's tree)
    by_fp = sorted(procs.values(), key=lambda p: p["fp"], reverse=True)
    top = []
    for p in by_fp[:TOP_N]:
        e = {"pid": p["pid"], "ppid": p["ppid"], "name": p["name"], "uid": p["uid"],
             "mb": round(p["fp"] / MB), "rss_mb": round(p["rss"] / MB), "g": group_of(p)}
        if p["ppid"] in procs:
            e["pn"] = procs[p["ppid"]]["name"]
        if p["pid"] in session_of:
            e["s"] = session_of[p["pid"]]
        top.append(_rates(e, use.get(p["pid"]) or {}))
    return top, grp, sessions, session_of


class Meter:
    """Rates between two readings: busy cores (system-wide, by cluster and per process), the GPU
    from the IO registry (with `full`, a FullSpeed, also at full speed: then `util` is the share of
    the GPU's capacity, `active` its busy time and `src` "ioreport", and a process's GPU is its share
    of the busy time × util), bytes read and written. The first reading, and the first after a gap,
    has no rates: those blocks then carry only what one reading tells (core count, load, thermal
    level; the GPU's instantaneous figure and memory).

    A process's CPU is its own time plus what its reaped children added to its child time, less
    what was already counted for those children while a sample could see them: a child that ends
    leaves a debt with its parent, paid out of the parent's next growth in child time, for as long
    as the child's pid is still listed (a zombie) and one reading after that (02 §4.1, A.14, A.25).
    No process reads above the core count, and the per-process figures never add up to more than
    the machine was busy plus half a core. The backend's readings are optional; one that fails
    costs its block, and is noted in `errors` for the logger to report."""

    def __init__(self, P, full=None):
        self.P = P
        self.full = full     # the full-speed rung (FullSpeed), when it is switched on
        self.prev = None     # {t, up, ticks, procs {(pid, start): (cpu_s, child_s, ppid, rd, wr)}, gpu [{id: (pid, ns)}]}
        self.debts = {}      # parent pid -> [[seconds still owed, the child's pid, readings since its pid left]]
        self.errors = []     # (where, error) since the caller last looked
        self.scaled = 0.0    # cores the last clamp took off the per-process sum
        self.gpu_apart = {}  # device index -> uptime since when the clients rung and `now` disagree
        self.gpu_off = set() # devices whose clients rung was given up for this run (rung 3 instead)
        self.gpu_busy = None # the GPU's last figure (% busy), which decides whether the registry is read (LOGGER-11)
        self.gpu_last = None # the last registry reading's block, held while the registry is not read

    def _get(self, name, *a):
        fn = getattr(self.P, name, None)
        if fn is None:
            return None
        try:
            return fn(*a)
        except Exception as e:
            self.errors.append((name, repr(e)[:300]))
            return None

    def read(self, procs, ram_gb=None, gap=False, up=None):
        """(blocks for the sample, {pid: {"cpu", "gpu", "w"}}) for this process table; `up`: the uptime
        taken right after the table was, so that the per-process deltas and the interval match."""
        t, up = time.time(), self.P.uptime_s() if up is None else up
        prev = None if gap else self.prev
        dt = up - prev["up"] if prev else 0.0
        if dt <= 0.05:
            prev = None
        out, use = {}, {}
        topo = self._get("cpu_topology") or {}
        ticks = self._get("cpu_ticks")
        n = len(ticks) if ticks else topo.get("n") or os.cpu_count() or 1
        if hasattr(self.P, "cpu_ticks"):
            cpu = out["cpu"] = {"n": n}
            if topo.get("e"):
                cpu["p"], cpu["e"] = topo["p"], topo["e"]
            try:
                cpu["load"] = [round(x, 2) for x in os.getloadavg()]
            except OSError:
                pass
            th = self._get("thermal_level")
            if th is not None:
                cpu["therm"] = th
            if prev and ticks and prev["ticks"] and len(prev["ticks"]) == len(ticks):
                cpu.update(self._busy(prev["ticks"], ticks, topo.get("e_ids")))

        disk = self._get("disk_bytes") if hasattr(self.P, "disk_bytes") else None
        cur = {(p["pid"], p["start"]): (p["cpu_s"], p["child_s"], p["ppid"], p.get("rd", 0), p.get("wr", 0),
                                        p.get("t0", p["start"]))  # Linux: start is ticks since boot, t0 the date
               for p in procs.values() if "cpu_s" in p}
        if prev:
            for k, v in prev["procs"].items():  # gone since the last reading: what was counted becomes a debt
                if k not in cur and (k[0] not in procs or procs[k[0]]["start"] != k[1]):
                    self.debts.setdefault(v[2], []).append([v[0] + v[1], k[0], 0])
            r_sum = w_sum = 0.0
            for k, (c, ch, _pp, rd, wr, t0) in cur.items():
                last = prev["procs"].get(k)
                if last is None:
                    if t0 < prev["t"] - 1:
                        continue  # seen for the first time, but older: no basis to say what it did
                    last = (0.0, 0.0, 0, 0, 0, t0)
                own, reaped = max(0.0, c - last[0]), max(0.0, ch - last[1])
                for d in self.debts.get(k[0], ()):
                    pay = min(reaped, d[0])
                    reaped, d[0] = reaped - pay, d[0] - pay
                if k[0] == 1:
                    reaped = 0.0  # launchd reaps every orphan
                x = use.setdefault(k[0], {})
                x["cpu"] = min((own + reaped) / dt, float(n))
                rb, wb = max(0, rd - last[3]) / dt / MB, max(0, wr - last[4]) / dt / MB
                r_sum, w_sum = r_sum + rb, w_sum + wb
                x["w"] = wb
            out["io"] = {"r_mb_s": round(r_sum, 2), "w_mb_s": round(w_sum, 2)}
            if disk and prev.get("disk"):  # Linux: every disk's bytes (other users' processes' io cannot be read)
                out["io"] = {"r_mb_s": round(max(0, disk[0] - prev["disk"][0]) / dt / MB, 2),
                             "w_mb_s": round(max(0, disk[1] - prev["disk"][1]) / dt / MB, 2)}
            busy = out.get("cpu", {}).get("busy")
            total = sum(x["cpu"] for x in use.values())
            self.scaled = 0.0
            if busy is not None and total > busy + 0.5:
                f = (busy + 0.5) / total
                self.scaled = total - busy - 0.5
                for x in use.values():
                    x["cpu"] *= f
        self._prune(procs)

        if not prev:
            self.gpu_apart = {}
        if hasattr(self.P, "gpu_cards"):  # Linux: NVIDIA cards through nvidia-smi
            self._cards(out, use, procs)
            self.prev = {"t": t, "up": up, "ticks": ticks, "procs": cur, "gpu": [], "disk": disk}
            return out, use
        fig = None
        if self.full is not None:
            try:
                fig = self.full.figure(dt if prev else None)
            except Exception as e:  # costs the full-speed figure, never the block
                self.errors.append(("ioreport", repr(e)[:300]))
        # LOGGER-11: the registry (a 175 KB dump, a child and a parse) every sample only while the GPU works, judged
        # by IOReport's figure where it runs, else by the registry's last reading; while it idles at most every
        # GPU_REGISTRY_IDLE_S, its figures held meanwhile. The clients' times are cumulative, so a longer interval
        # between two reads gives the same shares: busy divides by the registry's own interval, not the sample's.
        busy_now = fig[0] if fig else self.gpu_busy
        if prev and self.gpu_last is not None and prev.get("gpu_up") is not None and \
                up - prev["gpu_up"] < GPU_REGISTRY_IDLE_S and busy_now is not None and busy_now < GPU_IDLE_PCT:
            out["gpu"] = [dict(g) for g in self.gpu_last]
            if fig and out["gpu"] and out["gpu"][0].get("unified"):
                out["gpu"][0].update(util=round(fig[0], 1), active=round(fig[1], 1), src="ioreport")
            self.prev = {"t": t, "up": up, "ticks": ticks, "procs": cur, "gpu": prev["gpu"], "gpu_up": prev["gpu_up"],
                         "disk": disk}
            return out, use
        devs = self._get("gpu_registry")
        rdt = up - prev["gpu_up"] if prev and prev.get("gpu_up") is not None else dt   # (dt is the uptime's too)
        gstate = [{cid: c for cid, c in d["clients"].items()} for d in devs] if devs else []
        self.gpu_busy = None
        if devs:
            lim = self._get("gpu_mem_limit_gb", ram_gb) if ram_gb else None
            out["gpu"] = []
            for i, d in enumerate(devs):
                g = {"id": "gpu%d" % i, "name": d["name"], "unified": os.uname().machine == "arm64"}
                if d["now"] is not None:
                    g["now"] = d["now"]
                if d["mem"] is not None:
                    g["mem_gb"] = round(d["mem"] / GB, 2)
                if d["alloc"] is not None:
                    g["mem_alloc_gb"] = round(d["alloc"] / GB, 2)
                if lim and i == 0:
                    g["mem_limit_gb"] = lim[0]
                    if lim[1]:
                        g["mem_limit_est"] = True
                pg = prev["gpu"][i] if prev and i < len(prev["gpu"]) else None
                full = fig if i == 0 and g["unified"] else None  # IOReport's channel is the built-in GPU's
                if pg is not None and d.get("usage", True) and i not in self.gpu_off:
                    per = {}
                    for cid, (pid, ns) in d["clients"].items():
                        old = pg.get(cid)
                        delta = ns - old[1] if old and old[0] == pid else ns
                        if delta > 0:
                            per[pid] = per.get(pid, 0) + delta
                    busy = min(100.0, sum(per.values()) / (rdt * 1e9) * 100)
                    g.update(util=round(busy, 1), active=round(busy, 1), src="clients")
                    self._gpu_check(i, busy, g.get("now"), up)
                    tot = sum(per.values())
                    for pid, ns in per.items():  # at full speed: its share of the busy time × util (02 §5.1)
                        x = use.setdefault(pid, {})
                        x["gpu"] = min(100.0, x.get("gpu", 0.0) + (ns / tot * full[0] if full else ns / (rdt * 1e9) * 100))
                elif g.get("now") is not None:
                    g.update(util=float(g["now"]), src="ioreg")
                if full:
                    g.update(util=round(full[0], 1), active=round(full[1], 1), src="ioreport")
                out["gpu"].append(g)
        elif devs == []:
            out["gpu"] = []
        self.gpu_last = [dict(g) for g in out["gpu"]] if devs is not None and "gpu" in out else None
        # idle is judged by a measured figure only (the clients' busy time or IOReport's), never by the driver's
        # instantaneous one, which the safety net above may be distrusting: then the registry is read every sample
        utils = [g["util"] for g in out.get("gpu") or () if g.get("src") in ("clients", "ioreport")
                 and isinstance(g.get("util"), (int, float))]
        self.gpu_busy = max(utils) if utils and len(utils) == len(out.get("gpu") or ()) else \
            (0.0 if devs == [] else None)
        self.prev = {"t": t, "up": up, "ticks": ticks, "procs": cur, "gpu": gstate, "gpu_up": up if devs is not None else None,
                     "disk": disk}
        return out, use

    def _cards(self, out, use, procs):
        """The `gpu` block of a machine with NVIDIA cards (roadmap §11): per card its busy time (the share of
        the last sample period the driver saw a kernel run: the GPU's `util` here as the Mac's busy time is),
        the memory in use, free and on the card, and the processes on it biggest first (`procs`, names from
        this table, never from the driver: oomph_linux.card_sample); per process its SM share on all cards
        (`gpu`). Only a list nvidia-smi answered is written: a block is every card (1.14's GPU pools)."""
        cards = self._get("gpu_cards")
        if cards is None:
            return
        out["gpu"] = []
        for c in cards:
            out["gpu"].append(self.P.card_sample(c, procs))
            for pid, x in (c.get("procs") or {}).items():
                if x.get("sm") is not None:
                    u = use.setdefault(pid, {})
                    u["gpu"] = min(100.0, u.get("gpu", 0.0) + x["sm"])

    GPU_APART, GPU_APART_S = 25.0, 300.0

    def _gpu_check(self, i, busy, now, up):
        """The safety net of the clients rung (02 §12): its busy time is compared with the driver's
        own figure every sample; more than GPU_APART points apart for GPU_APART_S and the device
        reads rung 3 (ioreg) for the rest of the run, which is reported once."""
        if now is None or abs(busy - now) <= self.GPU_APART:
            self.gpu_apart.pop(i, None)
            return
        since = self.gpu_apart.setdefault(i, up)
        if up - since >= self.GPU_APART_S:
            self.gpu_off.add(i)
            self.errors.append(("gpu", "gpu%d: the clients' GPU time and the driver's figure disagree by more than "
                                       "%.0f points for %.0f s; reading the driver's figure from now on"
                                % (i, self.GPU_APART, up - since)))

    @staticmethod
    def _busy(a, b, e_ids):
        user = sys_ = pb = eb = 0.0
        e = set(e_ids or ())
        for i, (x, y) in enumerate(zip(a, b)):
            d = [(q - p) % (1 << 32) for p, q in zip(x, y)]
            tot = sum(d)
            if tot <= 0:
                continue
            u, s = (d[0] + d[3]) / tot, d[1] / tot
            user, sys_ = user + u, sys_ + s
            if i in e:
                eb += u + s
            else:
                pb += u + s
        r = {"busy": round(user + sys_, 2), "user": round(user, 2), "sys": round(sys_, 2)}
        if e_ids:
            r["p_busy"], r["e_busy"] = round(pb, 2), round(eb, 2)
        return r

    def _prune(self, procs):
        """A debt lives while its child's pid is listed and one reading after; it goes when paid or
        when its parent is gone (then nobody would be credited with the child's time)."""
        if not self.debts:
            return
        raw = self._get("list_pids")
        raw = set(raw) if raw else set(procs)
        for ppid in list(self.debts):
            keep = []
            for d in self.debts[ppid] if ppid in procs else ():
                d[2] = 0 if d[1] in raw else d[2] + 1
                if d[0] > 1e-6 and d[2] <= 1:
                    keep.append(d)
            if keep:
                self.debts[ppid] = keep
            else:
                del self.debts[ppid]


def dvfs_usable(table):
    """A DVFS table the residencies can be weighed with: a list of at most 64 frequencies, at least
    two of them above zero."""
    return isinstance(table, list) and len(table) <= 64 and \
        all(isinstance(f, (int, float)) and not isinstance(f, bool) and 0 <= f < 1e5 for f in table) and \
        sum(1 for f in table if f > 0) >= 2


def full_speed(states, table, dt):
    """One helper reading as (util, active): util the share of the GPU's capacity used at full
    speed, Σ residency(Pi) × table[i] ÷ (Σ residencies × the table's maximum, which is not its last
    entry: the table is not monotonic), active the share of the time it was busy at any speed, both
    in percent. Or (None, why) when the reading does not fit this Mac: the states are not OFF, P1 …
    Pn in that order; the table has fewer than two non-zero entries; a state with residency has no
    entry in the table or a zero one (P14 and P15 have none on an M3 Max); a residency is negative
    or beyond IOREPORT_MAX; or the residencies do not add up to the interval `dt` (Mach time units) within IOREPORT_TOL."""
    if not dvfs_usable(table):
        return None, "no usable DVFS table"
    if not isinstance(states, list) or not 2 <= len(states) <= 64 or not all(
            isinstance(s, list) and len(s) == 2 and isinstance(s[0], str) and type(s[1]) is int for s in states):
        return None, "malformed states"
    if [s[0] for s in states] != ["OFF"] + ["P%d" % i for i in range(1, len(states))]:
        return None, "states are not OFF, P1 … P%d: %s" % (len(states) - 1, ", ".join(s[0][:8] for s in states[:4]))
    if any(s[1] < 0 for s in states):
        return None, "a negative residency"
    if any(s[1] >= IOREPORT_MAX for s in states):
        return None, "a residency beyond 2^62"
    for i, (name, r) in enumerate(states[1:], 1):
        if r and (i >= len(table) or table[i] <= 0):
            return None, "%s has residency but no frequency in the table" % name
    if type(dt) is not int or not 0 < dt < IOREPORT_MAX:
        return None, "an interval out of range"
    tot = sum(s[1] for s in states)
    if tot <= 0 or abs(tot - dt) > IOREPORT_TOL * dt:
        return None, "the residencies (%s) do not add up to the interval (%s)" % (tot, dt)
    fmax = max(table)
    util = sum(r * table[i] for i, (_n, r) in enumerate(states) if 0 < i < len(table)) / (tot * fmax) * 100
    return min(100.0, util), (tot - states[0][1]) / tot * 100


class FullSpeed:
    """Rung 1 of the GPU reading (02 §4.2): the IOReport helper (oomph_ioreport.py), the only source
    of how fast the GPU ran. The private library it loads is never loaded here: the helper is a
    process of its own, as nobody when the logger is root, asked for one line per sample: a newline
    in, at most ANSWER_CAP bytes of JSON out within DEADLINE seconds.

    A crash, a hang or garbage costs that sample's full-speed figure (the GPU then reads busy time,
    labelled so) and counts in `ioreport.json` in the log folder, so a crash loop cannot hide behind
    restarts of the logger. The helper is started again right away, at most MAX_CRASHES times per
    boot; the next crash switches the figure off until the Mac restarts or macOS changes. So do
    IOREPORT_BAD_OFF readings in a row that do not fit this Mac's table (full_speed). A Mac without
    the channel (Intel, most VMs) or without a usable table has the figure off for the run. `errors`:
    what went wrong, which the logger reports (daemon_error, where "ioreport"), each one once;
    `notes`: why the figure is off on a Mac that cannot have it, a designed state that the logger
    only writes to daemon.err (current.json's daemon.ioreport says it too)."""
    ANSWER_CAP = 64 << 10
    DEADLINE = 1.0
    MAX_CRASHES = 3

    def __init__(self, cmd, table, state_path, ident):
        self.cmd, self.table, self.path, self.ident = cmd, table, state_path, ident
        self.proc, self.buf = None, b""
        self.bad, self.why = 0, None   # unusable readings in a row, and the last reason
        self.errors, self.notes = [], []
        self.closed = False  # by the logger's stop: nothing more is asked or counted
        st = self._load()
        if st.get("boot") != ident[0] or st.get("macos") != ident[1]:
            st = {"boot": ident[0], "macos": ident[1], "crashes": 0, "off": False}
        self.state = st
        self.off = st["off"] or None   # why the figure is off: crashes, shape (persisted), unavailable, table
        if not self.off and not dvfs_usable(table):
            self.off = "table"
            self.notes.append("no usable GPU frequency table in the device tree: the GPU reads busy time")

    def _load(self):
        try:
            fd = os.open(self.path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
        except OSError:
            return {}
        try:
            st = os.fstat(fd)
            data = os.read(fd, 4096) if stat.S_ISREG(st.st_mode) and st.st_size <= 4096 else b""
        except OSError:
            data = b""
        finally:
            os.close(fd)
        d = oomph.loads_untrusted(data) or {}
        if not isinstance(d, dict) or type(d.get("crashes")) is not int or d.get("off") not in (False, "crashes", "shape"):
            return {}
        return d

    def _save(self):
        try:
            write_atomic(self.path, json.dumps(self.state, allow_nan=False))
        except OSError as e:
            self.errors.append("ioreport.json not written: %s" % e)

    def status(self):
        """For current.json: "on", or why the figure is off."""
        return self.off or "on"

    def _start(self):
        self.buf = b""
        self.proc = subprocess.Popen(self.cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                     cwd="/", env={"PATH": "/usr/bin:/bin"}, close_fds=True,
                                     **oomph._drop_to("nobody", "nobody"))

    def close(self, final=False):
        """Ends the helper; `final` (the logger stops) also ends the asking: a reading the stop
        interrupts is not counted as a crash."""
        self.closed = self.closed or final
        p, self.proc = self.proc, None
        if p is None:
            return
        try:
            if p.poll() is None:
                p.kill()
            p.wait(2)
        except Exception:
            pass
        for f in (p.stdin, p.stdout):
            try:
                f.close()
            except Exception:
                pass

    def _crash(self, what):
        if self.closed:
            return
        self.close()
        self.state["crashes"] += 1
        n = self.state["crashes"]
        if n > self.MAX_CRASHES:
            self.off = self.state["off"] = "crashes"
        self._save()
        self.errors.append("the IOReport helper %s (crash %d since the Mac started); %s" % (
            what, n, "the GPU reads busy time until the next restart of the Mac or macOS update" if self.off
            else "started again"))
        if not self.off:
            try:  # now, so that the next sample has its reading: a crash costs one sample's figure
                self._start()
            except (OSError, subprocess.SubprocessError):
                self.proc = None  # tried again, and counted, at the next sample

    def _line(self):
        """One answer, or raises RuntimeError with what went wrong."""
        p = self.proc
        try:
            p.stdin.write(b"\n")
            p.stdin.flush()
        except (OSError, ValueError):
            raise RuntimeError("ended (exit status %s)" % p.poll())
        fd, deadline = p.stdout.fileno(), time.monotonic() + self.DEADLINE
        while b"\n" not in self.buf:
            left = deadline - time.monotonic()
            if left <= 0 or not select.select([fd], [], [], left)[0]:
                raise RuntimeError("did not answer within %g s" % self.DEADLINE)
            b = os.read(fd, 1 << 16)
            if not b:
                raise RuntimeError("ended (exit status %s)" % p.poll())
            self.buf += b
            if len(self.buf) > self.ANSWER_CAP:
                raise RuntimeError("said more than %d KB" % (self.ANSWER_CAP >> 10))
        line, _, self.buf = self.buf.partition(b"\n")
        if self.buf:
            raise RuntimeError("said more than one line")
        return line

    def figure(self, dt_s):
        """(util, active) for a sample whose interval was `dt_s` seconds, or None. Asked every sample
        while the figure is on, also when the sample has no interval (dt_s None: the first one, or
        after a gap), so that the helper's next reading starts where the sample's interval does. A
        reading whose own interval is far from the sample's is dropped without counting against
        the helper."""
        if self.off or self.closed:
            return None
        try:
            if self.proc is None:
                self._start()
                return None  # its first reading would be measured from its start
            d = oomph.loads_untrusted(self._line())
            if not isinstance(d, dict):
                raise RuntimeError("answered something that is not JSON")
        except (RuntimeError, OSError, subprocess.SubprocessError) as e:
            self._crash(str(e) if isinstance(e, RuntimeError) else "could not be started: %s" % e)
            return None
        if d.get("error") == "no channel":
            self.close()
            self.off = "unavailable"
            self.notes.append("this Mac reports no GPU performance states: the GPU reads busy time")
            return None
        dt, hz = d.get("dt"), d.get("hz")
        ok = type(dt) is int and 0 < dt < IOREPORT_MAX and isinstance(hz, (int, float)) and not isinstance(hz, bool) and 1e3 < hz < 1e12
        if dt_s is None or (ok and abs(dt / hz - dt_s) > max(0.5, 0.1 * dt_s)):
            return None
        r = full_speed(d.get("states"), self.table, dt) if ok else (None, str(d.get("error") or "no interval")[:100])
        if r[0] is None:
            self.bad, self.why = self.bad + 1, r[1]
            if self.bad >= IOREPORT_BAD_OFF:
                self.off = self.state["off"] = "shape"
                self._save()
                self.close()
                self.errors.append("%d GPU readings in a row did not fit this Mac (%s): the GPU reads busy time until "
                                   "the next restart of the Mac or macOS update" % (self.bad, self.why))
            return None
        self.bad = 0
        return r


def full_speed_rung(P, log_dir=None):
    """The full-speed rung when it is switched on (oomph.ioreport_wanted) and this backend has it,
    else None."""
    if not oomph.ioreport_wanted() or not all(hasattr(P, f) for f in ("ioreport_helper", "gpu_dvfs_mhz", "boot_id")):
        return None
    cmd = P.ioreport_helper()
    return FullSpeed(cmd, P.gpu_dvfs_mhz(), os.path.join(log_dir or LOG_DIR, "ioreport.json"), P.boot_id()) \
        if cmd else None


def _by_name(rows, field, n=5):
    """{name: amount} of the first n of a top_cpu / top_io list, a name's processes added up."""
    out = {}
    for x in (rows if isinstance(rows, list) else [])[:8]:
        if isinstance(x, dict) and isinstance(x.get(field), (int, float)):
            k = str(x.get("name") or "?")[:64]
            out[k] = round(out.get(k, 0) + x[field], 2)
    return dict(sorted(out.items(), key=lambda kv: -kv[1])[:n])


def cpu_names(procs, use, n=CPU_NAMES_N):
    """The sample's `cpu_names`: the busiest names over the whole process table, each name's cores
    added up, with how many processes carry it (fourteen `yes` at 0.9 are one row of 12.6, which the
    eight rows of top_cpu cannot say)."""
    out = {}
    for pid, u in use.items():
        c = u.get("cpu") or 0.0
        if c > 0 and pid in procs:
            a = out.setdefault(str(procs[pid]["name"] or "?")[:64], [0.0, 0])
            a[0] += c
            a[1] += 1
    rows = sorted(((v[0], k, v[1]) for k, v in out.items()), reverse=True)[:n]
    return [{"name": k, "cpu": round(c, 2), "n": m} for c, k, m in rows if round(c, 2) > 0]


def rate_lists(procs, use, session_of, group_key, n=None, *, group_of=None):
    """top_cpu (8), top_gpu (5), top_io (5): the biggest consumers of each, in cores, percent of the
    GPU and MB/s written (`n` of each instead, for `oomph ps`). `group_of(p)`, when given, labels each row as the
    memory lists do (Linux: the container or unit, LINUX-3); `group_key(path, name)` stays for older callers."""
    out = {}
    for key, (field, cap) in TOP_RATES.items():
        cap = n or cap
        rows = sorted(((x.get(field) or 0.0, pid) for pid, x in use.items() if pid in procs), reverse=True)
        lst = []
        for v, pid in rows[:cap]:
            if round(v, 2) <= 0:
                break
            p = procs[pid]
            e = {"pid": pid, "name": p["name"], "g": group_of(p) if group_of else group_key(p["path"], p["name"]),
                 field: round(v, 2)}
            if pid in session_of:
                e["s"] = session_of[pid]
            lst.append(e)
        if lst:
            out[key] = lst
    return out


class Volumes:
    """The sample's `disks` block: the system's pool and every listed pool (02 §4.4). getfsstat
    runs with every sample (0.1 ms, from the kernel's cache); what diskutil says about a device takes
    up to half a second, so it is asked once per newly seen mount, on a thread of its own, and until
    it has answered the volume is not listed. `wait`: ask in the caller's thread instead (the CLI).
    A failed answer is asked again after RETRY_S. `unsure` after a read: a disk is mounted that
    diskutil has not answered for (yet, or it failed), so the pools listed may not be every pool and
    one missing from them is not gone (the sample's `disks_partial`)."""
    RETRY_S = 600

    def __init__(self, P, wait=False):
        self.P, self.wait, self.unsure = P, wait, False
        self.facts = {}      # mount_key -> facts ({} when diskutil failed)
        self.failed = {}     # mount_key -> when it failed
        self.todo = []       # (mount_key, device) to ask about
        self.cond = threading.Condition()
        self.thread = None

    def read(self):
        """(pools, rows), or (None, None) where this backend cannot list mounts."""
        P = self.P
        if not hasattr(P, "mounts"):
            return None, None
        recs = P.mounts()
        if recs is None:
            return None, None
        live = {P.mount_key(r): r for r in recs}
        with self.cond:
            for k in [k for k in self.facts if k not in live]:
                del self.facts[k]
                self.failed.pop(k, None)
            self.todo = [x for x in self.todo if x[0] in live]   # gone before diskutil was asked: not asked
            for k, t in list(self.failed.items()):
                if time.time() - t > self.RETRY_S:
                    del self.failed[k]
                    self.facts.pop(k, None)
            facts = dict(self.facts)
        pools, rows = P.disk_pools(recs, facts)
        ask = [(P.mount_key(r), r["from"]) for r in rows if r["cls"] == "pending"]
        if ask and self.wait:
            for k, dev in ask:
                self._answer(k, dev)
            with self.cond:
                facts = dict(self.facts)
            pools, rows = P.disk_pools(recs, facts)
            ask = []
        with self.cond:
            self.unsure = bool(ask) or any(k in self.failed for k in live)
        if ask:
            with self.cond:
                queued = {k for k, _ in self.todo}
                self.todo += [x for x in ask if x[0] not in queued]
                self.cond.notify()
            if self.thread is None:
                self.thread = threading.Thread(target=self._loop, name="volumes", daemon=True)
                self.thread.start()
        return pools, rows

    def _answer(self, k, dev):
        try:
            f = self.P.volume_facts(dev)
        except Exception:
            f = None
        with self.cond:
            self.facts[k] = f or {}
            if not f:
                self.failed[k] = time.time()

    def _loop(self):
        while True:
            with self.cond:
                while not self.todo:
                    self.cond.wait()
                k, dev = self.todo.pop(0)
                if k in self.facts:
                    continue
            self._answer(k, dev)


def measure(window=0.25, procs=None):
    """A live reading of the rates, for the CLI when no logger runs: two readings `window` seconds
    apart ("window_s" in the result). Returns (blocks, use, procs)."""
    P = oomph.plat()
    m = Meter(P)
    m.read(procs or P.collect_procs())
    time.sleep(window)
    procs = P.collect_procs()
    out, use = m.read(procs, ram_gb=P.system_memory().get("ram_gb"))
    out["window_s"] = window
    return out, use, procs


def write_atomic(path, text):
    """`text` into `path`, 0644, by oomph.replace_path (MACHINES-7: a fixed `.tmp` name before, opened through any
    link, and left behind by a crash so that it could block the next write)."""
    oomph.replace_path(path, text.encode("utf-8"), mode=0o644)


def cpu_pool_block(cpu, leases, prev_others=None):
    """current.json's `pools.cpu` (02 §5.2): what admission needs that only the logger knows well. `cap` logical
    cores, `margin`, `reserved` (Σ granted cores, from the last ledger snapshot), and with a reading `busy` and
    `others`: the load that holds no reservation, busy less what each grant is charged (its measured use, at
    most what it got), smoothed as new = ½ old + ½ measured (about a minute). None without a core count."""
    n = cpu.get("n") if isinstance(cpu, dict) else None
    if not (isinstance(n, int) and n > 0):
        return None
    clamp = lambda x: min(max(float(x), 0.0), float(n)) if isinstance(x, (int, float)) else 0.0  # noqa: E731
    got = [(clamp(l["cpu"]), clamp(l.get("cpu_used"))) for l in leases or () if l.get("state") == "granted"
           and isinstance(l.get("cpu"), (int, float))]  # from the ledger, which anyone writes: within the machine
    out = {"cap": n, "margin": oomph.cpu_margin(n), "reserved": round(sum(g for g, _ in got), 1)}
    busy = cpu.get("busy")
    if isinstance(busy, (int, float)):
        measured = max(0.0, busy - sum(min(u, g) for g, u in got))
        others = measured if prev_others is None else 0.5 * prev_others + 0.5 * measured
        out.update(busy=round(busy, 2), others=round(others, 2))
    return out
