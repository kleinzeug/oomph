"""`oomph top`'s data (TOP-8, 1.16): what it reads of the logger's files (bounded, never following a link), the
days, the history and the Feed the full-screen program keeps, load_model and the model as of a moment (at), and a
mirror's reservations. It imports no terminal code: oomph top's other modules build on it, and its names are
oomph_top's too."""
import array
import collections
import json
import math
import os
import re
import socket
import struct
import sys
import time
import zlib

import oomph
import oomph_view as view

DAY_CAP = 128 << 20         # bytes of one day's samples, inflated (a day at a 5 s interval is about 60 MB)
LINE_MAX = oomph.LIMITS["log_line"]   # a sample line (a real one: under 10 KB); a longer one is skipped
CURRENT_CAP = 256 << 10
INCIDENT_CAP = 256 << 10
EVENTS_CAP = 1 << 20        # the newest MB of events.jsonl is plenty for one frame
CHART_EVENTS = 5000         # the inspector keeps the newest this many (the budget: about 1 MB)
INCIDENTS_SHOWN = 30
INCIDENT_ID = re.compile(r"\d{8}-\d{6}$")
LIVE_S, LIVE_KEEP = 30, 720  # no logger: measure every 30 s as the logger would (about 60 ms each), keep 6 h
ROOT_LEDGER_S = 30          # under sudo the reservations lag by up to this (04 §4.10)


# ------------------------------------------------------------------ reading
def _read(path, cap, tail=False):
    """A regular file of the log directory (readable by all; on Linux the logger's account's, whose
    files root does not trust), at most `cap` bytes, never through a link; None for
    anything else. With `tail` a bigger file gives its newest whole lines within `cap`."""
    d = oomph.read_bounded(path, cap, tail=tail)
    if d is None:
        return None
    try:
        return d.decode("utf-8", "replace")
    except Exception:
        return None


def _tail_lines(path, cap):
    """The newest whole lines of a log file within `cap` bytes, as _read reads it, one at a time:
    neither the whole as text nor a list of its lines is ever held (a MB of events made 3 MB more of
    peak resident that way, past the dashboard's 40 MB)."""
    d = oomph.read_bounded(path, cap, tail=True) or b""
    i = 0
    while i < len(d):
        j = d.find(b"\n", i)
        j = len(d) if j < 0 else j
        yield d[i:j].decode("utf-8", "replace")
        i = j + 1


def _no_constant(c):
    raise ValueError("%s is not a finite number" % c)


def _loads(line):
    """A line of the log (written by the logger, untrusted): json.loads without NaN and Infinity."""
    return json.loads(line, parse_constant=_no_constant)


def num_or(x, default=0.0):
    """A finite number, else `default` (1e999 parses as infinity; an int too big for a float is none)."""
    if isinstance(x, bool) or not isinstance(x, (int, float)):
        return default
    try:
        return x if math.isfinite(x) else default
    except OverflowError:
        return default


def _day_files(log_dir):
    """{day: path} of the samples files; the plain file wins while both exist (the logger writes
    the .gz beside it, then removes the plain one)."""
    out = {}
    try:
        names = os.listdir(log_dir)
    except OSError:
        return out
    for n in sorted(names):
        if n.startswith("samples-") and (n.endswith(".jsonl") or n.endswith(".jsonl.gz")):
            day = n[len("samples-"):len("samples-") + 10]
            if n.endswith(".jsonl") or day not in out:
                out[day] = os.path.join(log_dir, n)
    return out


def _pieces(f, left, skip=False):
    """What a day's file holds from where `f` stands, read at most LINE_MAX + 1 bytes at a time and at
    most `left` bytes in all (inflated, for a .gz: so one that unpacks to a single endless line costs
    a reader nothing but the time): (bytes, usable) pairs. Not usable is every piece of a line longer
    than LINE_MAX, which is skipped whole, and with `skip` the rest of the line `f` stands in. The
    log folder is the logger's account's on Linux (oomphd), which a root reader must not trust."""
    while left > 0:
        b = f.readline(min(LINE_MAX + 1, left))
        if not b:
            return
        left -= len(b)
        bad = skip or len(b) > LINE_MAX
        skip = bad and not b.endswith(b"\n")
        yield b, not bad


def _open_day(path):
    """A day's file opened as oomph.open_log opens the logger's files (a regular file only, never
    through a link, never blocking on a FIFO; a .gz unpacked) and its os.fstat; None for anything else."""
    try:
        f = oomph.open_log(path, binary=True)
    except OSError:
        return None, None
    try:
        return f, os.fstat(f.fileno())
    except OSError:
        f.close()
        return None, None


def _lines(path):
    """The lines of a day's file (_open_day): of a plain file (today's) bigger than DAY_CAP its newest
    DAY_CAP bytes, of a .gz at most DAY_CAP bytes inflated; a line over LINE_MAX is skipped."""
    f, st = _open_day(path)
    if f is None:
        return
    try:
        with f:
            skip = False
            if not path.endswith(".gz") and st.st_size > DAY_CAP:
                f.seek(st.st_size - DAY_CAP)
                skip = True                     # a piece of a line
            for b, ok in _pieces(f, DAY_CAP, skip):
                if ok:
                    yield b
    except (OSError, EOFError, ValueError, zlib.error):
        return


def _point(s, res=False):
    """The seven keys the chart needs, from one sample; with `res` (the resources on) also the other
    resources (view.RES_POINT: None where the sample has no reading)."""
    t = num_or(s.get("t"), None)
    if t is None:
        return None
    p = dict(t=float(t), wired=num_or(s.get("wired_gb")), app=num_or(s.get("app_gb")), comp=num_or(s.get("compressed_gb")),
             swap=num_or(s.get("swap_used_gb")), away=oomph.is_away(s) if isinstance(s.get("away"), dict) else False,
             kills=int(num_or(s.get("jetsam_kills"), 0)))
    if res:
        p.update(res_point(s))
    return p


def res_point(s):
    """A sample's cores busy (and of them the system's), the GPU (and whether at full speed), its memory,
    the free space of the Disk tile's pool (02 §5.1; Point.take in the app), and the internet line's download and
    upload in Mbit/s with whether they told the LAN from the internet and its network's mark (NET 12.5: `nd`, `nu`,
    `nf`, `nk`: view.net_key)."""
    c = s.get("cpu") if isinstance(s.get("cpu"), dict) else {}
    gl = s.get("gpu") if isinstance(s.get("gpu"), list) else []
    g = gl[0] if gl and isinstance(gl[0], dict) else {}
    d, _ = view.tile_pool(s)
    nb = s.get("net") if isinstance(s.get("net"), dict) else None
    return {"cpu": num_or(c.get("busy"), None), "sys": num_or(c.get("sys"), None), "gpu": num_or(g.get("util"), None),
            "gfull": g.get("src") == "ioreport", "gmem": num_or(g.get("mem_gb"), None),
            "disk": num_or(d.get("free_gb"), None) if d else num_or(s.get("disk_free_gb"), None),
            "nd": _f32(view.net_rate(nb, "down_mbps")), "nu": _f32(view.net_rate(nb, "up_mbps")),
            "nf": bool(nb) and nb.get("src") == "flows", "nk": view.net_key(nb)}


def _f32(x):
    """x as the typed arrays keep it (RES_CODE: 32-bit, as the app's Point), so that every path reads the same figure."""
    return None if x is None else struct.unpack("f", struct.pack("f", x))[0]


RES_CODE = {"nd": "f", "nu": "f"}   # the network's Mbit/s as 32-bit floats, as the app's Point keeps them: 1 MB less
RES_DEFAULT = {"sel": ["memory"], "focus": "memory"}   # the resources view's selection where nothing chose one


def res_view(settings):
    """model["rv"] from top.json (02 §3.7.12): {"sel", "focus"}, always (1.16.0: the view without the resources and
    its `"resourcesUI": false` are gone, VIEW-6). The selection is `oomph top`'s own (`"selection": ["memory"]`,
    `"focus"`), apart from the app's."""
    want = settings.get("selection") if isinstance(settings.get("selection"), list) else []
    sel = [r for r in view.RESOURCES if r in want] or ["memory"]
    return {"sel": sel, "focus": settings.get("focus") if settings.get("focus") in sel else sel[0]}


def resource_facts(model, s):
    """The capsule (oomph's verdict in two words) and the tiles of a sample, into the model. A tile counts
    the requests that wait for its resource (`waiting_on`, 02 §6.4; a request of 1.11 or older waits for memory)."""
    try:
        cap = oomph.capsule(s)
    except (KeyError, TypeError, ValueError):
        return
    waiting = {}
    for r in model.get("res") or ():
        if r.get("granted") is None and r.get("ended") is None:
            for k in r.get("waiting") or ["memory"]:
                waiting[k] = waiting.get(k, 0) + 1
    c = s.get("cpu") if isinstance(s.get("cpu"), dict) else {}
    gl = s.get("gpu") if isinstance(s.get("gpu"), list) else []
    g = gl[0] if gl and isinstance(gl[0], dict) else {}
    d, _ = view.tile_pool(s)
    busy, sys_ = num_or(c.get("busy"), None), num_or(c.get("sys"), None)
    nd, nu, _ = view.net_pools(s)
    nb = s.get("net") if isinstance(s.get("net"), dict) else None
    rf = {"n": num_or(c.get("n"), None), "sys": sys_, "user": busy - (sys_ or 0.0) if busy is not None else None,
          "util": num_or(g.get("util"), None), "full": g.get("src") == "ioreport", "gmem": num_or(g.get("mem_gb"), None),
          "free": num_or(d.get("free_gb"), None) if d else num_or(s.get("disk_free_gb"), None),
          "pool": str(d.get("name") or d.get("id") or "") if d else None,
          "pool_id": d.get("id") if d and isinstance(d.get("id"), str) else None,
          # the network (NET 12.15): its figures each way, what of the download agents can share, the rates now
          "net_cap_d": nd["cap"] if nd else None, "net_cap_u": nu["cap"] if nu else None,
          "net_line": nd["cap"] - nd["margin"] if nd else None,
          "net_d": view.net_rate(nb, "down_mbps"), "net_u": view.net_rate(nb, "up_mbps")}
    # the stale hint reads the last three samples (the newest points; a bucket of several is their mean)
    recent = [(p.get("nd"), p.get("nu"), p.get("nf"), p.get("nk", 0)) for p in (model.get("pts") or [])[-3:]] \
        if model.get("pts") and "nd" in model["pts"][-1] else None
    model.update(capsule=cap, tiles=view.tiles(s, cap, waiting, recent), avail=view.available(s), rfacts=rf)


def load_points(log_dir, now, since, res=False):
    """Samples from `since` to now, as chart points, oldest first; and whether older ones exist. Since TOP-1 (1.16.x) no
    program reads its history this way (load_model is the live Feed's): kept one release as toptest's oracle for
    History.series, then to go."""
    files = _day_files(log_dir)
    first_day = time.strftime("%Y-%m-%d", time.localtime(since - 86400))   # the day before: the gap into the window
    pts, older = [], False
    for day, path in sorted(files.items()):
        if day < first_day:
            older = True
            continue
        for line in _lines(path):
            try:
                s = _loads(line)
            except ValueError:
                continue
            p = _point(s, res) if isinstance(s, dict) else None
            if p and p["t"] <= now + 60:
                pts.append(p)
    pts.sort(key=lambda p: p["t"])
    return pts, older


def _current(log_dir):
    c = oomph.loads_untrusted(_read(os.path.join(log_dir, "current.json"), CURRENT_CAP))
    return c if isinstance(c, dict) and oomph._t(c.get("t")) else None


def _list(x):
    return x if isinstance(x, list) else []


def readings(s):
    """What the frame shows of a sample."""
    pressure = _pressure(s)
    groups = [(str(x.get("name") or "?"), num_or(x.get("mb")) / 1024.0, int(num_or(x.get("n"), 1)))
              for x in _list(s.get("groups")) if isinstance(x, dict)]
    claude = []
    for x in _list(s.get("claude")):
        if isinstance(x, dict):
            big = x.get("biggest") if isinstance(x.get("biggest"), dict) else {}
            home = os.path.expanduser("~")
            cwd = str(x.get("cwd") or "?")
            cwd = "~" + cwd[len(home):] if home != "/" and cwd.startswith(home + "/") else cwd
            claude.append((x.get("pid"), cwd, num_or(x.get("mb")) / 1024.0, int(num_or(x.get("n"), 1)),
                           "%s %.1fG" % (big.get("name"), num_or(big.get("mb")) / 1024.0) if big.get("name") else ""))
    top = [(int(num_or(x.get("pid"), 0)), str(x.get("name") or "?"), num_or(x.get("mb")) / 1024.0, str(x.get("g") or ""),
            int(num_or(x.get("s"), 0)) if x.get("s") is not None else None)
           for x in _list(s.get("top"))[:25] if isinstance(x, dict)]
    a = s.get("away") if isinstance(s.get("away"), dict) else {}
    ram, app, wired, comp = (num_or(s.get(k)) for k in ("ram_gb", "app_gb", "wired_gb", "compressed_gb"))
    out = dict(app=app, comp=comp, wired=wired, swap=num_or(s.get("swap_used_gb")), swap_total=num_or(s.get("swap_total_gb")),
               ram=ram, disk=num_or(s.get("disk_free_gb")),
               idle=None if num_or(a.get("idle_s"), None) is None else int(a["idle_s"]),  # None: not known (Linux)
               display_on=a.get("display_on") if isinstance(a.get("display_on"), bool) else None,
               pressure=pressure, free=max(0.0, ram - app - wired - comp),
               unowned=s.get("unowned_gb") if isinstance(s.get("unowned_gb"), (int, float)) else None,
               procs=int(num_or(s.get("procs"), 0)) or None, groups=groups, claude=claude, top=top)
    # the busiest names on the internet line and its processes (NET 12.16: the `a` panel with the network shown)
    # a name's process count 1 … 9999 as the app clamps it (another machine's value may be anything: 1e300, N4-3)
    nn = [(str(x.get("name") or "?"), num_or(view.net_rate(x, "down")), num_or(view.net_rate(x, "up")),
           int(min(max(num_or(x.get("n"), 1), 1), 9999))) for x in _list(s.get("net_names"))[:5] if isinstance(x, dict)]
    if nn:
        out["net_names"] = [(n, d + u, k, d, u) for n, d, u, k in sorted(nn, key=lambda x: -(x[1] + x[2]))]
        out["top_net"] = [(int(num_or(x.get("pid"), 0)), str(x.get("name") or "?"), num_or(view.net_rate(x, "down")),
                           num_or(view.net_rate(x, "up")), str(x.get("g") or ""))
                          for x in _list(s.get("top_net"))[:8] if isinstance(x, dict)]
    if s.get("os") == "linux":
        out["linux"] = linux_facts(s)
    return out


def linux_facts(s):
    """What a Linux machine's frame says in its own words (03 §3.9, T3), from its sample and the machine block
    the logger puts in it: the facts the tiles follow (its kind, whether stall time is measured, whether memory
    is compressed there, zram as the only swap, a container's limit, whether the logger sees every process) and
    the figures they show (as LinuxTab in the app; tools/linuxvectors.py holds the two together)."""
    d = s.get("daemon") if isinstance(s.get("daemon"), dict) else {}
    m = d.get("machine") if isinstance(d.get("machine"), dict) else {}
    if not m and s.get("source") == "live":     # no logger: this machine's own block, as the logger would put it
        m = live_machine() or {}
    ms = m.get("measures") if isinstance(m.get("measures"), dict) else {}
    p = s.get("psi") if isinstance(s.get("psi"), dict) else {}
    lim = p.get("limit") if isinstance(p.get("limit"), dict) else {}
    sc = s.get("scope") if isinstance(s.get("scope"), dict) else {}
    lx = s.get("linux") if isinstance(s.get("linux"), dict) else {}
    zram, zswap = ms.get("zram") is True, ms.get("zswap") is True

    def pct(x, default=None):       # a share in %: a mirror's file is another machine's, so bounded here
        v = num_or(x, None)
        return default if v is None else min(max(v, 0.0), 100.0)
    some = pct(p.get("mem_some"))
    f = dict(desktop=m.get("kind") in ("desktop", "laptop"), psi=ms.get("psi") is not False and some is not None,
             some=some, full=pct(p.get("mem_full"), 0.0), comp=zram or zswap,
             limit=pct(lim.get("some"), 0.0), limit_who=next((str(c)[:64] for c in _list(lim.get("cgroups"))), None),
             cgroup=sc.get("kind") == "cgroup", host=num_or(sc.get("host_ram_gb"), None),
             all_procs=d.get("all_procs") is not False and ms.get("all_procs") is not False,
             free_pct=pct(s.get("free_pct")), kills=ms.get("kills") if isinstance(ms.get("kills"), str) else None)
    f["swapfiles"] = int(min(max(num_or(s.get("swapfiles"), 0), 0), 999))   # (the legend's Swap: as LinuxTab.Facts)
    f["zram_only"] = zram and not zswap and not f["swapfiles"] and num_or(s.get("swap_total_gb")) < 0.05
    if f["zram_only"] and all(num_or(lx.get(k), None) is not None for k in ("zram_disk_gb", "kswap_total_gb", "kswap_free_gb")):
        f["zram"] = (max(0.0, lx["kswap_total_gb"] - lx["kswap_free_gb"] - num_or(s.get("swap_used_gb"))), lx["zram_disk_gb"])
    return f


_LIVE_MACHINE = []


def live_machine():
    """This Linux machine's `machine` block (oomph_linux.machine: its kind, what it measures), for a live sample
    when no logger runs: read once per run (it does not change while oomph top runs). None elsewhere."""
    if not _LIVE_MACHINE:
        m = None
        if sys.platform.startswith("linux"):
            try:
                m = oomph.plat().machine()
            except Exception:
                m = None
        _LIVE_MACHINE.append(m if isinstance(m, dict) else None)
    return _LIVE_MACHINE[0]


def _card_summary(summ):
    """What an incident's card shows of its summary: a few typed, capped fields, not the whole thing."""
    def pairs(rows, name, val, n):
        out = []
        for x in _list(rows)[:n]:
            if isinstance(x, dict) and val(x) is not None:
                out.append((str(x.get(name) or "?")[:40], val(x)))
        return out
    mk = summ.get("most_killed") if isinstance(summ.get("most_killed"), dict) else {}
    return {"peak_pressure": str(summ["peak_pressure"])[:20] if isinstance(summ.get("peak_pressure"), str) else None,
            "peak_at": str(summ["peak_at"])[:32] if isinstance(summ.get("peak_at"), str) else None,
            "max_swap_used_gb": num_or(summ.get("max_swap_used_gb"), None),
            "max_swap_total_gb": num_or(summ.get("max_swap_total_gb"), None),
            "most_killed": [(str(k)[:40], int(num_or(v, 0))) for k, v in list(mk.items())[:4]],
            "risers": pairs(summ.get("group_risers"), "name",
                            lambda x: num_or(x.get("rise_mb"), None) and num_or(x.get("rise_mb")) / 1024.0, 3),
            "on_top": pairs(summ.get("groups_at_peak"), "name", lambda x: num_or(x.get("mb")) / 1024.0, 4),
            "sessions": pairs(summ.get("claude_at_peak"), "cwd", lambda x: num_or(x.get("mb")) / 1024.0, 2),
            "away_fraction": num_or(summ.get("away_fraction"), None),
            "cpu": num_or(summ.get("max_cpu_busy"), None), "cpu_n": num_or(summ.get("cpu_n"), None),
            "gpu_util": num_or(summ.get("max_gpu_util"), None), "gpu_busy": num_or(summ.get("max_gpu_busy"), None),
            "data_free": num_or((summ.get("min_free_gb") if isinstance(summ.get("min_free_gb"), dict) else {}).get("data"),
                              None)}


def incident_of(inc, iid, d=None):
    """An incident.json's object as the list, its card and the inspector show it (None: not one)."""
    if not (isinstance(inc, dict) and isinstance(inc.get("start"), (int, float)) and not isinstance(inc["start"], bool)
            and math.isfinite(inc["start"])):
        return None
    reasons = [str(r.get("desc") or "")[:200] for r in inc.get("reasons") or [] if isinstance(r, dict)] \
        if isinstance(inc.get("reasons"), list) else []
    summ = inc.get("summary") if isinstance(inc.get("summary"), dict) else {}
    rid = str(inc.get("id") or iid)
    report = os.path.join(d, iid, "report.html") if d else None
    return dict(id=rid if INCIDENT_ID.match(rid) else iid, start=float(inc["start"]),
                end=num_or(inc.get("end"), None) if isinstance(inc.get("end"), (int, float)) else None,
                open=inc.get("open") is True, kills=int(num_or(summ.get("jetsam_kills"), 0)),
                desc=reasons[0] if reasons else "", reasons=[r for r in reasons if r][:3], nreasons=len(reasons),
                summary=_card_summary(summ), dir=os.path.join(d, iid) if d else None,
                report=report if report and os.path.isfile(report) else None, quiet=inc.get("quiet") is True)


def _incident(d, iid, cache=None, dfd=None):
    """One incident as the list and its card show it (None: not an incident). `cache` keeps the
    parsed ones by file identity, so a dashboard that runs all day reads each once. The incident's
    folder is opened without following a link and its incident.json read through it (`dfd`: the
    descriptor of `d`, incidents/): on Linux the log folder is the logger's account's, which could
    put a link to anywhere there for `sudo oomph top` to read (03 §12.3; 1.14.1)."""
    try:
        ifd = oomph.open_log_dir(iid if dfd is not None else os.path.join(d, iid), dfd)
    except OSError:
        return None
    try:
        key = None
        if cache is not None:
            try:
                st = os.stat("incident.json", dir_fd=ifd, follow_symlinks=False)
                key = (st.st_ino, st.st_size, st.st_mtime)
            except OSError:
                return None
            hit = cache.get(iid)
            if hit and hit[0] == key:
                return hit[1]
        data = oomph.read_bounded("incident.json", INCIDENT_CAP, ifd)
    finally:
        os.close(ifd)
    try:
        text = data.decode("utf-8", "replace") if data is not None else None
    except Exception:
        text = None
    out = incident_of(oomph.loads_untrusted(text), iid, d)
    if cache is not None:
        cache[iid] = (key, out)
    return out


def load_incidents(log_dir, now, cache=None):
    """The newest incidents (an open one first) and how many started in the last 90 days. incidents/
    only as a real folder (not through a link), read through its descriptor."""
    d = os.path.join(log_dir, "incidents")
    try:
        dfd = oomph.open_log_dir(d)
    except OSError:
        return [], 0
    try:
        ids = sorted((n for n in os.listdir(dfd) if not n.startswith(".")), reverse=True)
        out, n90 = [], 0
        for iid in ids[:INCIDENTS_SHOWN]:
            inc = _incident(d, iid, cache, dfd)
            if inc is None or inc.get("quiet"):  # Linux: containers at their own limit are never news (03 §5.6)
                continue
            out.append(inc)
            if inc["start"] >= now - 90 * 86400:
                n90 += 1
    except OSError:
        return [], 0
    finally:
        os.close(dfd)
    if cache is not None:
        for k in [k for k in cache if k not in ids[:INCIDENTS_SHOWN]]:
            del cache[k]
    try:                        # the rest are counted by name: the logger names them by local start time
        cut = time.strftime("%Y%m%d-%H%M%S", time.localtime(now - 90 * 86400))
    except (OverflowError, ValueError, OSError):
        cut = None
    n90 += sum(1 for iid in ids[INCIDENTS_SHOWN:] if cut and INCIDENT_ID.match(iid) and iid >= cut)
    out.sort(key=lambda i: (not i["open"], -i["start"]))
    return out, n90


PRESSURE_WORD = {1: "normal", 2: "warning", 4: "critical"}
ALARMING = ("jetsam", "oom_kill", "stall", "unowned_memory", "disk_low", "disk_filling", "pressure_flapping", "daemon_error")
VOLUME_WORD = {"mounted": "mounted", "unmounted": "unmounted", "watched": "watched", "unwatched": "no longer watched"}


def _vol_name(e):
    for k in ("name", "mount", "pool"):
        if isinstance(e.get(k), str) and e[k]:
            return e[k]
    return "?"


def _word(words, v, default):
    return words.get(v, default) if isinstance(v, (str, int, float)) else default   # (a list is no key)


def _count(x):
    """A count as the app's killText takes it: a whole number from 0 to a million, anything else 0."""
    return max(0, min(int(x), 1000000)) if isinstance(x, (int, float)) and not isinstance(x, bool) and x == x and \
        abs(x) != float("inf") else 0


def kill_text(e):
    """The app's LinuxTab.killText for an oom_kill event (03 §3.9, PARITY-4): (words, calm, kills, top). The machine's
    kills (`kills`) and those at a cgroup's own limit (`cgroup`) are told apart, never summed into the machine's
    count; the killer is named when it was one; the three most killed names, then "…"."""
    machine, at_limit = _count(e.get("kills")), _count(e.get("cgroup"))
    top = {}
    for k, v in list((e.get("top") if isinstance(e.get("top"), dict) else {}).items())[:64]:
        if _count(v) > 0:
            top[str(k)[:64]] = _count(v)
    by = [k for k, v in (e.get("by") if isinstance(e.get("by"), dict) else {}).items() if k != "cgroup" and _count(v) > 0]
    killer = by[0] if len(by) == 1 and by[0] in ("systemd-oomd", "earlyoom") else "the OOM killer"
    head = ("%d killed at their cgroup's limit" % at_limit if machine == 0 and at_limit > 0 else
            "%d killed by %s" % (max(machine, 1), killer) + (" (+%d at their limit)" % at_limit if at_limit > 0 else ""))
    calm = e.get("cgroup") is not None and machine == 0
    names = sorted(top.items(), key=lambda x: (-x[1], x[0]))
    if not names:
        return head + " (names not known)", calm, machine + at_limit, top
    lst = ", ".join("%s ×%d" % (k, v) if v > 1 else k for k, v in names[:3])
    return head + ": " + lst + (", …" if len(names) > 3 else ""), calm, machine + at_limit, top


def event_text(e):
    """ChartEvent's words for a line of events.jsonl (None: not shown)."""
    k = e.get("kind")

    def num(key):
        return num_or(e.get(key))
    if k == "pressure_change":
        return "pressure %s → %s" % (_word(PRESSURE_WORD, e.get("old"), e.get("old")), _word(PRESSURE_WORD, e.get("new"), e.get("new")))
    if k == "pressure_flapping":
        return "pressure flapping, %d flips" % num("flips")
    if k == "jetsam":
        return "%d killed by jetsam" % num("kills") if num("kills") > 0 else "jetsam report"
    if k == "oom_kill":  # Linux (03 §5.5): the victims of the kernel's OOM killer, systemd-oomd or earlyoom
        return kill_text(e)[0]
    if k == "sleep_gap":
        return "asleep " + view.duration(num("seconds"))
    if k == "stall":
        return "system stalled " + view.duration(num("seconds"))
    if k == "unowned_memory":
        return "%.0f GB unowned memory (leak?)" % num("gb")
    if k == "unowned_memory_cleared":
        return "unowned memory cleared"
    if k == "disk_low":
        if isinstance(e.get("name"), str) and num_or(e.get("free_gb"), None) is not None:
            return "disk low: %s %.1f GB free" % (e["name"], num("free_gb"))
        return "disk low: %.1f GB free" % num("disk_free_gb")
    if k == "disk_filling":
        return "disk filling: %s, full in %.0f min at %.1f GB/min" % (_vol_name(e), num("eta_min"), num("rate_gb_min"))
    if k == "volume":
        return "disk %s: %s" % (_word(VOLUME_WORD, e.get("what"), "changed"), _vol_name(e))
    if k == "thermal":
        return "thermal %s → %s" % tuple(oomph.THERMAL.get(int(num_or(e.get(x), -1)), "?") for x in ("old", "new"))
    if k == "cpu_saturated":
        return "cores saturated: %.1f of %.0f busy for %.0f min" % (num("busy"), num("n"), num("minutes"))
    if k == "cpu_saturated_cleared":
        return "cores no longer saturated, after %.0f min" % num("minutes")
    if k == "daemon_start":
        return "logger started" + (" (v%s)" % e["version"] if isinstance(e.get("version"), str) else "")
    if k == "daemon_stop":
        return "logger stopped"
    if k == "daemon_error":
        return "logger error (%s)" % e.get("where", "?")
    if k == "notified":
        return "notified: %s" % e.get("title", "")
    if k == "log":
        return "system log: " + str(e.get("msg") or "")[:60]
    if k in ("incident_open", "incident_close") or not isinstance(k, str):
        return None
    return k.replace("_", " ")


def chart_event(e, memo=None):
    """One line of events.jsonl as the app's ChartEvent has it (None: not shown): a view.ChartEv of t,
    kind, text, alarming, and what the hover card adds up (kills, top, seconds). `memo` shares the
    strings that repeat (kinds and words) between the events of one load."""
    if not isinstance(e, dict) or num_or(e.get("t"), None) is None:
        return None
    try:
        text = event_text(e)
    except (TypeError, ValueError, OverflowError):  # (one odd line costs only itself)
        return None
    if not text:
        return None
    kind = e["kind"][:64]
    if memo is not None:
        kind, text = memo.setdefault(kind, kind), memo.setdefault(text, text)
    if kind == "oom_kill":  # the app's counts: the machine's kills and those at a limit, the names (PARITY-4)
        _, _, kills, top = kill_text(e)
    else:
        top = e.get("top") if kind == "jetsam" and isinstance(e.get("top"), dict) else {}   # (jetsam's is added up)
        top = {str(k)[:64]: v for k, v in list(top.items())[:32] if isinstance(v, int) and not isinstance(v, bool)}
        kills = int(num_or(e.get("kills")))
    return view.ChartEv(float(e["t"]), kind, text, kind in ALARMING and not oomph.calm_event(e), kills, top or None,
                        num_or(e.get("seconds")) or 0)


def load_events(log_dir, n=40, chart=False):
    """The newest events in words, newest first. With `chart` also the newest CHART_EVENTS read, oldest
    first, as the inspector aggregates them (view.ChartEv, the app's ChartEvent)."""
    every, memo = collections.deque(maxlen=CHART_EVENTS), {}
    for name in ("events.jsonl.1", "events.jsonl"):
        for line in _tail_lines(os.path.join(log_dir, name), EVENTS_CAP):
            try:
                c = chart_event(_loads(line), memo)
            except ValueError:
                continue
            if c:
                every.append(c)     # (the files are in time order, near enough: sorted below)
    out = [(c.t, c.text, c.alarming) for c in sorted(every, key=lambda e: -e.t)[:n]]
    every = sorted(every, key=lambda e: e.t)
    return (out, every) if chart else out


def _alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True
    return True


def load_reservations(now, with_state=False):
    """The reservations of the last 14 days and the live ones, merged as the app merges them. Read
    through oomph.ledger_view: bounded, never as root (a root caller reads in a child). With
    `with_state` also what the ledger last said about free memory and its margin."""
    try:
        v = oomph.ledger_view(since=now - view.KEEP_DAYS * 86400)   # the frame's clock, not the wall's
    except oomph.LedgerError as e:
        return ([], "can't read the ledger: %s" % e) + (({},) if with_state else ())
    res = view.merge_reservations(v.get("records") or [], v.get("ledger") or {}, now, _alive,
                                  own_ns=oomph._own_ns())
    if not with_state:
        return res, None
    st = (v.get("ledger") or {}).get("state")
    st = {k: num_or(st.get(k), None) for k in ("free_gb", "margin_gb")} if isinstance(st, dict) else {}
    return res, None, st


def ledger_figures(st, s):
    """free_gb and margin_gb for a waiting reservation's card: the ledger's (an oomph before 1.16 stored them there),
    else the current sample's (1.16.0: the logger's sample carries margin_gb, the ledger no state)."""
    st = dict(st or {})
    try:
        if s and not isinstance(st.get("free_gb"), (int, float)):
            st["free_gb"] = oomph.free_physical_gb(s)
        if s and not isinstance(st.get("margin_gb"), (int, float)):
            st["margin_gb"] = s["margin_gb"] if num_or(s.get("margin_gb"), None) is not None else oomph.margin_for(s)
    except (KeyError, TypeError, ValueError):
        pass
    return st


def host_name():
    n = socket.gethostname().split(".")[0]
    return n or "this Mac"


def os_name():
    """"macOS 27.1", else the kernel's name. The version is read from SystemVersion.plist by its one key, as
    platform.mac_ver does but without plistlib and its XML parser: 3 MB of the dashboard's peak (1.14.2)."""
    v = ""
    if sys.platform == "darwin":
        try:
            with open("/System/Library/CoreServices/SystemVersion.plist", "rb") as f:
                m = re.search(rb"<key>ProductVersion</key>\s*<string>([0-9.]{1,16})</string>", f.read(1 << 16))
            v = m.group(1).decode() if m else ""
        except OSError:
            pass
    return "macOS %s" % v if v else os.uname().sysname


def file_sig(path):
    """(inode, size, mtime_ns) of `path`, never through a link in its last step; None when it is not there (TOP-6:
    three copies, one of them following links)."""
    try:
        st = os.stat(path, follow_symlinks=False)
        return (st.st_ino, st.st_size, st.st_mtime_ns)
    except OSError:
        return None


def logger_silent(t, interval, now):
    """Has a logger whose last sample is from `t` gone silent: more than three intervals and 15 s (TOP-6)?"""
    return now - t > 3 * interval + 15


def logger_state(s, now):
    """(logger, logger_t, interval) of a current sample: "off" without one, "silent" (since logger_t) once it is more
    than three intervals and 15 s old, else "ok" (TOP-1: the rule was written out in each pipeline)."""
    if s is None:
        return "off", None, 30
    d = s.get("daemon") if isinstance(s.get("daemon"), dict) else {}
    interval = num_or(d.get("interval"), 30) or 30
    return ("silent", s["t"], interval) if logger_silent(s["t"], interval, now) else ("ok", None, interval)


def load_model(span="24h", now=None, log_dir=None, live=True, rv=None):
    """Everything one frame shows of this machine, as the live dashboard's Feed builds it (TOP-1: --once, the goldens
    and the tests had a pipeline of their own): one step that reads every day of the span, the model as of `now`.
    `now` fixed: a reproducible frame (tests), never measured live. `rv`: the resources' selection (res_view; memory
    alone where none is given)."""
    fixed = now is not None
    now = float(now if fixed else time.time())
    feed = Feed(log_dir or oomph.LOG_DIR, res=True, measure=live and not fixed)
    feed.step(now, span, full=True)
    model = at(feed.model(now), now)
    model["rv"] = rv or dict(RES_DEFAULT)
    return model


# ------------------------------------------------------------------ the full-screen program's data
class Day:
    """One day of samples as the chart needs them: seven typed arrays (14 days are about 2 MB this
    way, against 20 MB as a dict per sample). A plain file (today's) is read on from where the last
    read stopped; a .gz once."""
    __slots__ = ("sig", "path", "ino", "off", "skip", "t", "w", "a", "c", "s", "away", "kills", "ordered", "tmax", "res")

    def __init__(self, path, ino, res=False):
        self.path, self.ino, self.off, self.sig = path, ino, 0, None
        self.skip = False   # `off` stands inside a line being skipped (too long): its rest is skipped next time too
        self.ordered, self.tmax = True, float("-inf")      # so that series() need not look at every sample
        self.t, self.w, self.a, self.c, self.s = (array.array("d") for _ in range(5))
        self.away, self.kills = bytearray(), array.array("l")
        # with the resources on: view.RES_POINT (NaN where none), the GPU's kind (1 at full speed) and whether the
        # network's figures told the LAN from the internet (bit 0) with its network's mark (the bits above, view.net_key)
        self.res = ([array.array(RES_CODE.get(k, "d")) for k in view.RES_POINT] + [bytearray(), bytearray()]) \
            if res else None

    def add(self, line):
        try:
            s = _loads(line)
        except ValueError:
            return
        if not isinstance(s, dict):
            return
        p = _point(s, self.res is not None)
        if p is None:
            return
        if p["t"] < self.tmax:
            self.ordered = False
        if self.res is not None:
            nan = float("nan")
            for a, k in zip(self.res, view.RES_POINT):
                a.append(nan if p[k] is None else p[k])
            self.res[len(view.RES_POINT)].append(1 if p["gfull"] else 0)
            self.res[len(view.RES_POINT) + 1].append((1 if p["nf"] else 0) | p["nk"] << 1)
        self.tmax = max(self.tmax, p["t"])
        self.t.append(p["t"])
        self.w.append(p["wired"])
        self.a.append(p["app"])
        self.c.append(p["comp"])
        self.s.append(p["swap"])
        self.away.append(1 if p["away"] else 0)
        self.kills.append(max(-(1 << 31), min(p["kills"], (1 << 31) - 1)))


def _read_day(path, old, res=False):
    """A day's file (_open_day) into a Day: on from `old`'s offset when it is the same plain file
    grown, else whole. A .gz that ends early is not kept (the logger may be writing it: tried again
    later). At most DAY_CAP bytes (inflated) are read per call; a line over LINE_MAX is skipped."""
    f, st = _open_day(path)
    if f is None:
        return None
    with f:
        sig = (path, st.st_ino, st.st_size, st.st_mtime)
        if old is not None and old.sig == sig:
            return old
        if path.endswith(".gz"):
            d = Day(path, st.st_ino, res)
            try:
                for b, ok in _pieces(f, DAY_CAP):
                    if ok:
                        d.add(b)
            except (OSError, EOFError, ValueError, zlib.error):
                return None
            d.sig = sig
            return d
        d = old if old is not None and old.path == path and old.ino == st.st_ino and st.st_size >= old.off else None
        if d is None:
            d = Day(path, st.st_ino, res)
        try:
            if d.off == 0 and st.st_size > DAY_CAP:
                d.off, d.skip = st.st_size - DAY_CAP, True      # a piece of a line first
            f.seek(d.off)
            for b, ok in _pieces(f, DAY_CAP, d.skip):
                if ok and not b.endswith(b"\n"):
                    break                       # a line still being written: read it whole next time
                d.off += len(b)
                # a piece of a skipped line that ends where the file ends (the logger, or the account that owns
                # the folder, is still writing it): its rest is no line of its own on the next call (1.14.1)
                d.skip = not ok and not b.endswith(b"\n")
                if ok:
                    d.add(b)
        except (OSError, ValueError):
            return old
    d.sig = sig
    return d


class History:
    """Every day of samples on file, kept current by refresh() (only what changed is read)."""

    def __init__(self, log_dir, res=False):
        self.log_dir, self.days, self.res = log_dir, {}, res

    def refresh(self, newest=None):
        """Re-read what changed; with `newest` only that many of the newest days (the first frame
        needs today and yesterday, the rest follows). True when anything changed."""
        files = _day_files(self.log_dir)
        changed = False
        for day in [d for d in self.days if d not in files]:
            del self.days[day]
            changed = True
        for k, day in enumerate(sorted(files, reverse=True)):
            if newest is not None and k >= newest:
                break
            old = self.days.get(day)
            old_sig = old.sig if old is not None else None
            d = _read_day(files[day], old, self.res)
            if d is None:
                if old is not None:
                    del self.days[day]
                    changed = True
                continue
            if d is not old or d.sig != old_sig:
                changed = True
            self.days[day] = d
        return changed

    def series(self, now, since):
        """The samples from the day before `since` to now + 60 s, as seven arrays in time order, and
        whether older days exist (the same window load_points reads). Each array is made at its
        full size and filled: grown day by day, every refresh left its outgrown buffers in the
        allocator, a megabyte or two more resident each time a sample came (1.11.1)."""
        first_day = time.strftime("%Y-%m-%d", time.localtime(since - 86400))
        days = [self.days[day] for day in sorted(self.days) if day >= first_day]
        older, n = len(days) < len(self.days), sum(len(d.t) for d in days)
        cols = [array.array("d", [0.0]) * n for _ in range(5)] + [bytearray(n), array.array("l", [0]) * n]
        if self.res:
            cols += [array.array(RES_CODE.get(k, "d"), [0.0]) * n for k in view.RES_POINT] + [bytearray(n), bytearray(n)]
        ordered, future, prev, at = True, False, float("-inf"), 0
        for d in days:
            k = len(d.t)
            if k:
                ordered = ordered and d.ordered and d.t[0] >= prev
                prev, future = d.tmax, future or d.tmax > now + 60
            for dst, src in zip(cols, (d.t, d.w, d.a, d.c, d.s, d.away, d.kills) + tuple(d.res or ())):
                dst[at:at + k] = src
            at += k
        T = cols[0]
        if ordered and not future:          # the usual case: each day in order, the days in order
            return cols, older
        keep = [i for i in range(len(T)) if T[i] <= now + 60] if future else None
        if keep is not None:
            cols = [_pick(c, keep) for c in cols]
            T = cols[0]
        if any(T[i] < T[i - 1] for i in range(1, len(T))):
            order = sorted(range(len(T)), key=T.__getitem__)
            cols = [_pick(c, order) for c in cols]
        return cols, older


def _pick(c, idx):
    """The elements of a typed array (or bytearray) at `idx`, as the same type (array.array wants its
    typecode first: given only a generator it raised, up to 1.11.0, on every day out of order)."""
    if isinstance(c, bytearray):
        return bytearray(c[i] for i in idx)
    return array.array(c.typecode, (c[i] for i in idx))


def multires_cols(cols, now):
    """view.multires over the typed arrays, point for point the same (the self-test compares them),
    without a dict per sample: only the thinned points become dicts. Thirteen arrays: also the other
    resources (Day.res), aggregated as view.res_agg does."""
    T, W, A, C, S, AW, K = cols[:7]
    R = cols[7:]
    out, j, gap = [], len(T) - 1, view.GAP_S
    while j >= 0:
        tj = T[j]
        lo = tj - max(30.0, (now - tj) / 720)
        i = j
        while i > 0 and T[i - 1] > lo and T[i] - T[i - 1] <= gap:
            i -= 1
        best, bv = i, A[i] + C[i] + S[i]
        for k in range(i + 1, j + 1):
            v = A[k] + C[k] + S[k]
            if v > bv:
                best, bv = k, v
        p = dict(t=T[best], wired=W[best], app=A[best], comp=C[best], swap=S[best], away=bool(AW[best]), kills=K[best])
        if R:
            p.update(res_row(R, best) if j == i else res_agg_cols(R, i, j))
        if j > i:
            p["away"] = any(AW[i:j + 1])
            p["kills"] = sum(K[i:j + 1])
        out.append(p)
        j = i - 1
    out.reverse()
    return out


_RES_IX = {key: n for n, key in enumerate(view.RES_POINT)}


def res_agg_cols(R, i, j):
    """view.res_agg over samples i..j of the typed arrays, without a dict per sample (TOP-3): the same figures in
    the same order of summation, so the same floats (toptest holds multires_cols to view.multires)."""
    rng = range(i, j + 1)

    def vals(key, ks=rng):
        c = R[_RES_IX[key]]
        return [c[k] for k in ks if c[k] == c[k]]          # NaN is None in a point: left out

    def mean(xs):
        return sum(xs) / len(xs) if xs else None
    G, F, NB = R[_RES_IX["gpu"]], R[len(view.RES_POINT)], R[len(view.RES_POINT) + 1]
    full = next((bool(F[k]) for k in reversed(rng) if G[k] == G[k]), False)
    gm, dk, nd, nu = vals("gmem"), vals("disk"), vals("nd"), vals("nu")
    nk0 = NB[i] >> 1
    return {"nd": mean(nd), "nu": mean(nu), "ndp": max(nd) if nd else None, "nup": max(nu) if nu else None,
            "nf": all(NB[k] & 1 for k in rng),
            "nk": nk0 if all(NB[k] >> 1 == nk0 for k in rng) else view.NET_MIXED,
            "cpu": mean(vals("cpu")), "sys": mean(vals("sys")),
            "gpu": mean([G[k] for k in rng if G[k] == G[k] and bool(F[k]) == full]), "gfull": full,
            "gmem": max(gm) if gm else None, "disk": min(dk) if dk else None}


def res_row(R, k):
    """The other resources of sample k of the typed arrays, as a point carries them (None for NaN)."""
    out = {key: (None if R[n][k] != R[n][k] else R[n][k]) for n, key in enumerate(view.RES_POINT)}
    out["gfull"] = bool(R[len(view.RES_POINT)][k])
    x = R[len(view.RES_POINT) + 1][k]
    out["nf"], out["nk"] = bool(x & 1), x >> 1
    return out


def gaps_cols(T):
    """view.find_gaps between the samples (the stretch from the last one to now is added per frame)."""
    return [(T[k - 1], T[k]) for k in range(1, len(T)) if T[k] - T[k - 1] > view.GAP_S]


def install_hint():
    """How to start the logger, in words for the machine this runs on (04 §3.15): the real path of
    the install script that came with this CLI, or the app's button."""
    here = os.path.dirname(os.path.realpath(oomph.__file__))
    if "/Contents/Resources" in here:
        return "Logging is off: click Activate in the app"
    if sys.platform.startswith("linux"):  # the Linux logger is installed from a checkout (1.13.0): doctor says how
        return "Logging is off: see oomph doctor"  # short: at 80 columns a longer status would give way to the keys
    for cand in (os.path.join(here, "install.sh"), os.path.join(os.path.dirname(here), "install.sh")):
        if os.path.isfile(cand):
            home = os.path.expanduser("~")
            shown = "~" + cand[len(home):] if home != "/" and cand.startswith(home + "/") else cand
            return "Logging is off: sudo %s" % (shown if re.fullmatch(r"[A-Za-z0-9_./~+-]+", shown) else
                                               "'%s'" % shown.replace("'", "'\\''"))
    return "Logging is off"


class Feed:
    """One machine's data as the frames need it: this machine's log and ledger, or another machine's
    mirror (roadmap 01 §5.6, in the logs' own layout). It looks at a few files' identities and reads
    only what changed. A mirror is never measured here and its reservations are never ended by
    looking at pids: they are another machine's (04 §4.7)."""

    def __init__(self, log_dir, ledger_dir=None, root=False, res=False, measure=True):
        self.log_dir, self.ledger_dir, self.root, self.measure = log_dir, ledger_dir, root, measure
        self.remote, self.res_on = ledger_dir is not None, res
        self.history = History(log_dir, res)
        self.incident_cache = {}
        self.sigs = {}
        self.cur = None
        self.pts = self.gaps = None
        self.first, self.points_at, self.points_span = None, 0.0, None
        self.res, self.res_note, self.lstate, self.res_at = [], None, {}, -1e9
        self.blocks = []
        self.incidents, self.n90, self.inc_at = [], 0, -1e9
        self.events, self.cevents = [], []
        self.live, self.live_pts, self.live_at = None, [], -1e9
        self.loaded_all = False
        self.pts_v, self.last_t = 0, None   # the points' version (a frame's cache key), the newest sample's time
        self.view_cache = {}                # oomph_view's frame-to-frame caches for this machine (VIEW-1)

    def _sig(self, path):
        return file_sig(path)

    def _changed(self, key, path):
        sig = self._sig(path)
        if self.sigs.get(key, 0) != sig:
            self.sigs[key] = sig
            return True
        return False

    def step(self, now, span, full=False):
        """Read what changed; True when the model did. `full`: the first read takes every day at once (a one-shot
        model), not today and yesterday first."""
        changed = False
        if self._changed("current", os.path.join(self.log_dir, "current.json")):
            self.cur = _current(self.log_dir)
            changed = True
        hist = False
        if not self.loaded_all:
            hist = self.history.refresh(newest=2) if self.pts is None and not full else self.history.refresh()
            self.loaded_all = self.pts is not None or full
        elif changed or now - self.points_at > 60:
            hist = self.history.refresh()
        if hist or span != self.points_span or now - self.points_at > 300 or self.pts is None:
            sp = view.SPANS.get(span)
            cols, older = self.history.series(now, now - (sp or 400 * 86400))
            self.pts, self.gaps = multires_cols(cols, now), gaps_cols(cols[0])
            self.pts_v += 1
            T = cols[0]
            self.first = T[0] if len(T) else None
            if older and len(T):
                self.first = min(self.first, now - (sp or 0) - 86400)
            self.last_t = T[-1] if len(T) else None
            self.points_at, self.points_span, changed = now, span, True
        if self.cur is None and not self.remote and self.measure and now - self.live_at >= LIVE_S:   # no logger: measure
            self.live_at = now
            try:
                s = oomph.live_sample(with_procs=False)
            except Exception:
                s = None
            if isinstance(s, dict):
                s.setdefault("t", now)
                p = _point(s, self.res_on)
                self.live = s                                   # the newest whole sample: the readings
                self.live_pts = (self.live_pts + [p])[-LIVE_KEEP:] if p else self.live_pts
                changed = True
        if self.remote:
            due = (self._changed("ledger", os.path.join(self.ledger_dir, "ledger.json")) |
                   self._changed("history", os.path.join(self.ledger_dir, "reservations.jsonl"))) or now - self.res_at >= 60
        elif self.root:     # each read starts an unprivileged child (about 0.1 s of CPU): every 30 s
            due = now - self.res_at >= ROOT_LEDGER_S
        else:
            led = oomph.LEDGER_DIR
            due = (self._changed("ledger", os.path.join(led, "ledger.json")) |
                   self._changed("history", os.path.join(led, "reservations.jsonl"))) or now - self.res_at >= 10
        if due:
            if self.remote:
                self.res, self.res_note, self.lstate = mirror_reservations(self.ledger_dir, now)
            else:
                self.res, self.res_note, self.lstate = load_reservations(now, with_state=True)
            self.blocks = view.stack_reservations(self.res, now)
            self.res_at, changed = now, True
        incident_now = ((self.cur or {}).get("daemon") or {}).get("incident") if isinstance(
            (self.cur or {}).get("daemon"), dict) else None
        if now - self.inc_at >= 10 or self.sigs.get("incident_now") != incident_now:
            self.sigs["incident_now"] = incident_now
            self.incidents, self.n90 = load_incidents(self.log_dir, now, self.incident_cache)
            self.inc_at, changed = now, True
        if self._changed("events", os.path.join(self.log_dir, "events.jsonl")):
            self.events, self.cevents = load_events(self.log_dir, chart=True)
            changed = True
        return changed

    def model(self, now):
        """The model for render(), as load_model builds it for --once."""
        s = self.cur
        logger, logger_t, interval = logger_state(s, now) if s is not None or not self.remote else ("ok", None, 30)
        pts, gaps, first, pv = self.pts or [], list(self.gaps or []), self.first, self.pts_v
        if s is None and not self.remote:
            s = self.live
            if self.live_pts and not pts:
                live = self.live_pts
                pts = view.multires(live, now)
                gaps = view.find_gaps(live, now)
                first, pv = (live[0]["t"] if live else None), None
        cur = readings(s) if s else None
        m = dict(now=now, brand=oomph.BRAND, host=host_name(), os=os_name(), ram=cur["ram"] if cur else None, pts=pts,
                 first=first, gaps=gaps, last_t=self.last_t, res=self.res,
                 blocks=self.blocks, incidents=self.incidents, incidents_90d=self.n90, cur=cur,
                 events=self.events, cevents=self.cevents, logger=logger, logger_t=logger_t, interval=interval,
                 ledger_state=ledger_figures(self.lstate, self.cur), log_dir=self.log_dir,
                 off_text=install_hint() if logger == "off" else None, pts_v=pv, view_cache=self.view_cache)
        if self.res_note:
            m.update(status=self.res_note, status_role="warntx")
        if self.res_on and s:
            resource_facts(m, s)
        return m


def mirror_reservations(ledger_dir, now):
    """Another machine's reservations from its mirror (read as the user, never as root): the
    ledger and the history log's records of the last 14 days, merged without asking whether a
    holder lives (its pids are another machine's; its logger retires them, 01 §4.4)."""
    try:
        fd = os.open(ledger_dir, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except OSError:
        return [], None, {}
    try:
        v = oomph.read_view_at(fd, now - view.KEEP_DAYS * 86400)
        L, recs = v["ledger"], v["records"]
    except (oomph.LedgerError, OSError, ValueError):
        return [], None, {}
    finally:
        os.close(fd)
    return view.merge_reservations(recs, L or {}, now, None), None, {}


def _pressure(s):
    """A sample's pressure as the frame names it (TOP-6: the map was written twice); PRESSURE_WORD is the events'."""
    p = s.get("pressure")
    return {1: "Normal", 2: "Warning", 4: "Critical"}.get(p, "Normal") if isinstance(p, int) else "Normal"


def at(model, now):
    """The model as of `now` (a frame drawn between two of the worker's models): the clock, and the
    stretch without samples from the last one to now. For another machine its clock (01 §4.6), what
    claims to be now greyed when the link is not live, and the stretches not received (01 §3.5)."""
    m = dict(model, now=now)
    m.pop("views", None)
    t = None
    if "tabs" in model:
        m["wall"] = now
        if model.get("remote"):
            t = model["tabs"][model.get("sel", 0)]
            m["now"] = now = now + t["sync"]["offset_s"]
    last = model.get("last_t")
    if last is not None and now - last > view.GAP_S:
        m["gaps"] = list(model["gaps"]) + [(last, now)]
    if t is not None:
        v = view.link_view(t, m["wall"], model.get("engine", "on"))
        sy = t["sync"]
        m["stale"], m["known"] = v["stale"], t.get("known")
        m["gaps"], m["missing"] = view.mirror_gaps(m["gaps"], sy["have"], sy["gone"], sy["oldest"], now, v["stale"])
        if m["missing"]:
            m["first"] = min(m["first"], m["missing"][0][0]) if m.get("first") is not None else m["missing"][0][0]
    return m
