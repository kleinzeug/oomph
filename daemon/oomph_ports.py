"""The ports (VIEW-1, 1.16): the functions oomph top shares with the app, each named after its Swift counterpart in
its docstring, and exactly what the vector files hold them to (tools/vectors/chart.json, linux.json; the chart's
maths, the reservations' merge, strip and words, the tiles and the view block, the Linux tab's words), with what they
need. The parity surface in one place: chartvectors and linuxvectors import it; oomph_view draws with it and
re-exports its names. No I/O, no clock. Standard library only."""
import bisect
import math
import re
import time

from oomph_records import (  # noqa: E402,F401
    QUEUE_STALE_S, key as _key, merge_history)
from oomph_term import (  # noqa: E402,F401
    GLYPHS, RES_ROLES)


MIN_AGE = 300.0          # ages below this share the right edge of the log axis (TimeAxis.minAge)


GAP_S = 300.0            # longer than this without a sample is a gap (Store.gapSeconds)


KEEP_DAYS = 14           # reservations and samples shown (the log keeps 14 days)


STRIP_TOPS = (2.0, 4, 6, 8, 12, 16, 24, 32, 48, 64, 96, 128, 192, 256)


SPANS = {"inf": None, "24h": 86400.0, "6h": 21600.0, "1h": 3600.0}


DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")   # built in: frames are the same in every locale


# Keep these in step with app/*.swift; tools/vectors/chart.json holds both to the same numbers.
def mapper(now, first, span_s):
    """TimeAxis.mapper with blend 0 (linear: the last span_s seconds) or, span_s None, blend 1 (log
    in age over all history, ages under MIN_AGE at the right edge). Time → x in 0…1 (1 = now), and
    its inverse."""
    if span_s is None:
        sp = math.log10(max(now - first, 3600.0) / MIN_AGE)
        return (lambda t: 1 - math.log10(max(now - t, MIN_AGE) / MIN_AGE) / sp,
                lambda x: now - MIN_AGE * 10 ** ((1 - x) * sp))
    return (lambda t: 1 - max(now - t, 0) / span_s), (lambda x: now - (1 - x) * span_s)


def find_gaps(pts, now):
    """Store.findGaps: more than GAP_S between samples as logged (before thinning), and from the last
    sample to now."""
    gaps = [(a["t"], b["t"]) for a, b in zip(pts, pts[1:]) if b["t"] - a["t"] > GAP_S]
    if pts and now - pts[-1]["t"] > GAP_S:
        gaps.append((pts[-1]["t"], now))
    return gaps


def worst(bucket):
    """Store.worst: the point with the most app + compressed + swap, away if any was, kills summed;
    the other resources, where the points carry them, aggregated (res_agg)."""
    w = max(bucket, key=lambda p: p["app"] + p["comp"] + p["swap"])
    if len(bucket) == 1:
        return w
    out = dict(w, away=any(p["away"] for p in bucket), kills=sum(p["kills"] for p in bucket))
    if "cpu" in w:
        out.update(res_agg(bucket))
    return out


NET_MIXED = 255         # a bucket's `nk` when its samples were on more than one network (net_key)


def res_agg(rows):
    """Point.aggregate: the mean of the rates, the GPU's of the newest kind only (a bucket never averages
    busy time with the figure at full speed, 02 §3.4.11), the most GPU memory, the least free disk."""
    def mean(xs):
        return sum(xs) / len(xs) if xs else None
    full = next((r["gfull"] for r in reversed(rows) if r.get("gpu") is not None), False)
    gm, dk = [r["gmem"] for r in rows if r.get("gmem") is not None], [r["disk"] for r in rows if r.get("disk") is not None]
    nd, nu = [r for r in rows if r.get("nd") is not None], [r for r in rows if r.get("nu") is not None]
    return {"nd": mean([r["nd"] for r in nd]), "nu": mean([r["nu"] for r in nu]),     # the network: mean and peak
            "ndp": max([r.get("ndp", r["nd"]) for r in nd]) if nd else None,
            "nup": max([r.get("nup", r["nu"]) for r in nu]) if nu else None,
            "nf": all(r.get("nf") is True for r in rows),
            "nk": rows[0].get("nk", 0) if all(r.get("nk", 0) == rows[0].get("nk", 0) for r in rows) else NET_MIXED,
            "cpu": mean([r["cpu"] for r in rows if r.get("cpu") is not None]),
            "sys": mean([r["sys"] for r in rows if r.get("sys") is not None]),
            "gpu": mean([r["gpu"] for r in rows if r.get("gpu") is not None and r["gfull"] == full]), "gfull": full,
            "gmem": max(gm) if gm else None, "disk": min(dk) if dk else None}


def multires(pts, now):
    """Store.multires: buckets max(30 s, age/720) wide, each its worst point, never across a gap."""
    out, j = [], len(pts) - 1
    while j >= 0:
        width = max(30.0, (now - pts[j]["t"]) / 720)
        i = j
        while i > 0 and pts[i - 1]["t"] > pts[j]["t"] - width and pts[i]["t"] - pts[i - 1]["t"] <= GAP_S:
            i -= 1
        out.append(worst(pts[i:j + 1]))
        j = i - 1
    out.reverse()
    return out


def calm_bands(away, gaps, tolerance):
    """TimeAxis.calmBands: spans closer than `tolerance` merge. Grey: away spans, bridged by the
    no-data stretches that touch them. Returns (grey spans, hatched spans). The app calls it with
    pixels and 2 px; the terminal with columns and 0."""
    def merge(spans):
        out = []
        for a, b, flag in sorted(spans, key=lambda s: s[0]):
            if out and a - out[-1][1] <= tolerance:
                out[-1] = (out[-1][0], max(out[-1][1], b), out[-1][2] or flag)
            else:
                out.append((a, b, flag))
        return out
    grey = [(a, b) for a, b, flag in merge([(a, b, True) for a, b in away] + [(a, b, False) for a, b in gaps]) if flag]
    return grey, [(a, b) for a, b, _ in merge([(a, b, True) for a, b in gaps])]


def strip_top(tallest):
    """MemoryChart.stripTop: the strip's scale, the first round figure at or above the tallest stack."""
    return next((s for s in STRIP_TOPS if s >= tallest), tallest)


def res_color_index(purpose):
    """Reservation.colorIndex: the same purpose always gets the same colour, by a stable hash over its
    Unicode scalars."""
    h = 5381
    for ch in purpose:
        h = ((h * 33) & 0xFFFFFFFF) ^ ord(ch)
    return h % len(RES_ROLES)


def res_color(purpose):
    return RES_ROLES[res_color_index(purpose)]


def gb_at(r, t):
    """Reservation.gb(at:): its size at time t."""
    return ([g for s, g in r["segments"] if s <= t] or [r["segments"][0][1]])[-1]


def amount_at(r, k, t):
    """Reservation.amount(_:at:): its amount of resource k at time t."""
    if k == "memory":
        return gb_at(r, t)
    segs = amount_segs(r, k)
    return ([x for s, x in segs if s <= t] or [segs[0][1]])[-1]


def stack_reservations(rs, now, kind="memory"):
    """ResBlock.stack: lanes first-fit by request time; steps [a, b) with the stacked GB below (lo) and
    at the top (hi) of each block. An unchanged step is extended instead of repeated, except at the
    moment of the grant. `kind`: the band's resource (its amounts over time, amount_segs); the caller passes
    the reservations that hold it."""
    blocks = [dict(res=r, end=max(r["ended"] if r.get("ended") is not None else now, r["requested"] + 1), lane=0,
                   steps=[]) for r in sorted(rs, key=lambda r: r["requested"])]
    lane_end = []
    for b in blocks:
        for k, e in enumerate(lane_end):
            if e <= b["res"]["requested"]:
                b["lane"], lane_end[k] = k, b["end"]
                break
        else:
            b["lane"] = len(lane_end)
            lane_end.append(b["end"])
    bps = set()
    for b in blocks:
        r = b["res"]
        bps.update((r["requested"], b["end"]))
        if r.get("granted") is not None and r["requested"] < r["granted"] < b["end"]:
            bps.add(r["granted"])
        bps.update(t for t, _ in amount_segs(r, kind) if r["requested"] < t < b["end"])
    ts = sorted(bps)
    active, nxt = [], 0
    for a, bb in zip(ts, ts[1:]):
        while nxt < len(blocks) and blocks[nxt]["res"]["requested"] <= a:
            active.append(nxt)
            nxt += 1
        active = [j for j in active if blocks[j]["end"] > a]
        acc = 0.0
        for j in sorted(active, key=lambda j: blocks[j]["lane"]):
            r = blocks[j]["res"]
            steps, hi = blocks[j]["steps"], acc + amount_at(r, kind, a)
            if steps and steps[-1][1] == a and steps[-1][2] == acc and steps[-1][3] == hi and r.get("granted") != a:
                steps[-1] = (steps[-1][0], bb, acc, hi)
            else:
                steps.append((a, bb, acc, hi))
            acc = hi
    return blocks


def _s(x, default=None):
    """A string of the shared ledger, cut to LIMITS["str"] (any user can plant a file of megabytes
    there; a frame looks at its strings every second). oomph writes at most 80 characters."""
    return x[:200] if isinstance(x, str) else default


def _norm(o):
    """Reservation(_:): a lease, a ledger history entry or a history log record, in one shape. The
    strings are cut to 200 characters; the key stays whole (it is matched, not drawn)."""
    segs = [(s["t"], s["gb"]) for s in (o.get("segments") or [])
            if isinstance(s, dict) and isinstance(s.get("t"), (int, float)) and isinstance(s.get("gb"), (int, float))]
    h = o.get("holder")
    r = dict(key=_key(o), id=_s(o["id"]), purpose=_s(o.get("purpose"), "?"),
             project=_s(o.get("project")), holder=_s(h.get("kind") if isinstance(h, dict) else h),
             pid=h.get("pid") if isinstance(h, dict) and isinstance(h.get("pid"), int) else None,
             requested=o["requested"], granted=o.get("granted"), ended=o.get("ended"), outcome=_s(o.get("outcome")),
             peak=o.get("peak_gb") or 0, used=o.get("used_gb"), expires=o.get("expires"),
             segments=segs or [(o["requested"], o["gb"])], agent=agent_index(o.get("agent")))
    r.update(res_vector(o))
    return r


RES_WORD = {"memory": "memory", "cpu": "CPU", "gpu": "GPU", "disk": "disk",   # in "waiting for CPU", "over on disk"
            "net": "the network"}


NET_PARTS = ("net", "net_up")            # a lease's rate parts on the line, download and upload (NET 12.9)


def _amt(x):
    """An amount of the shared ledger: a finite number 0 … 1e6, else None (any user can write the ledger)."""
    return x if isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) and 0 <= x <= 1e6 else None


def _since(x):
    return x if isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) and 0 < x < 1e11 else None


def res_vector(o):
    """Reservation(_:)'s resources (Reservation.vector): what a lease (`res` of parts) or a record (`res` of amounts,
    02 §6.2) holds besides its gb mirror. `mem`: does it hold memory (a vector without `ram` whose gb is the 0.01
    mirror does not); `cpu` cores and `disk` GB (granted, or asked while queued; None: not held), `pool` and
    `pool_name` of the disk; `cpu_used`, `disk_w` (written since the grant); `flags` {resource: [over|idle, since]}
    (a grant's advice, 02 §6.3); `waiting` the resources a queued lease waits for, in tile order; `rsegs` the
    amounts over time {cpu: [(t, cores)], disk: [...]} from its segments. Only what differs from "memory alone,
    nothing else" is returned (readers use .get with those defaults): 14 days of records stay small in oomph top.
    The network (NET 12.9, 1.15): `net`, `net_up` the rate in Mbit/s (granted, else asked; none for an unmanaged part),
    `net_gb`, `net_up_gb` the volume, `net_moved`, `net_up_moved` what it moved, `net_used` the download it uses,
    `net_eta` when it should be done, `net_unmanaged` (a network without a figure); its advice is flags["net"]."""
    res = o.get("res") if isinstance(o.get("res"), dict) else None
    out = {}
    if res is None:
        queued = o.get("granted") is None and o.get("ended") is None
        # another machine's queued lease as its mirror carries it (no `res`, no `waiting_on`) without memory: it waits
        # for what the mirror does not say (the network's parts): "waiting", never "0G … for memory" (N4-4). A
        # granted one stays as 1.14.2 had it (a 0.0G row): a CPU-, disk- or GPU-only grant carries gb 0.01 too.
        if queued and (_amt(o.get("gb")) or 0.0) <= 0.015 and o.get("waiting_on") is None:
            return {"mem": False}
        if queued:
            w = [k for k in RESOURCES if k in {waited_resource(i) for i in _waiting_ids(o, ["ram"])}]
            if w:
                out["waiting"] = w
        return out
    lease = any(isinstance(x, dict) for x in res.values())
    mem = "ram" in res or (_amt(o.get("gb")) or 0.0) > 0.015
    if not mem:
        out["mem"] = False
    granted = o.get("granted") is not None
    if lease:
        flags = {}
        for k in ("cpu", "disk"):
            part = res.get(k) if isinstance(res.get(k), dict) else {}
            amt = _part_amount(part, granted)
            if amt is None:
                continue
            out[k] = amt
            if _part_flag(part, granted):
                flags[k] = _part_flag(part, granted)
        # the GPU (1.15.4): a card's memory, unless it is a Mac's unified memory (charged as memory: its ram part), and
        # the percentage of the GPU's time
        v = res.get("vram") if isinstance(res.get("vram"), dict) else {}
        g = res.get("gpu") if isinstance(res.get("gpu"), dict) else {}
        for k, part in (("vram", v if v.get("unified") is not True else {}), ("gpu", g)):
            amt = _part_amount(part, granted)
            if amt is None:
                continue
            out[k] = amt
            if _part_flag(part, granted) and "gpu" not in flags:   # the first part's flag wins
                flags["gpu"] = _part_flag(part, granted)
        if "vram" in out:
            dev = v.get("dev")
            dev = _s(dev) if isinstance(dev, str) else ("gpu%d" % dev if isinstance(dev, int) and not isinstance(dev, bool) else None)
            if dev is not None:
                out["vram_dev"] = dev
            if _amt(v.get("used")) is not None:
                out["vram_used"] = _amt(v["used"])
        d = res.get("disk") if isinstance(res.get("disk"), dict) else {}
        if "disk" in out:
            for f, x in (("pool", _s(d.get("pool"))), ("pool_name", _s(d.get("name")))):
                if x is not None:
                    out[f] = x
        x = _amt((res.get("cpu") or {}).get("used")) if isinstance(res.get("cpu"), dict) else None
        if x is not None:
            out["cpu_used"] = x
        x = _amt(d.get("w"))
        if x is not None:
            out["disk_w"] = x
        for k in NET_PARTS:
            part = res.get(k) if isinstance(res.get(k), dict) else None
            if part is None:
                continue
            unmanaged = part.get("unmanaged") is True     # no rate: its `ask` is kept for a later network's figure
            rate = _part_amount(part, granted, unmanaged)
            for f, x in ((k, rate), (k + "_gb", _amt(part.get("gb"))), (k + "_moved", _amt(part.get("moved")))):
                if x is not None:
                    out[f] = x
            if k == "net" and _amt(part.get("used")) is not None:
                out["net_used"] = _amt(part.get("used"))
            if _since(part.get("eta")) is not None and "net_eta" not in out:
                out["net_eta"] = _since(part["eta"])
            if unmanaged:
                out["net_unmanaged"] = True
            if _part_flag(part, granted) and "net" not in flags:   # the first direction's flag wins
                flags["net"] = _part_flag(part, granted)
        if flags:
            out["flags"] = flags
    else:
        for k in ("cpu", "disk", "net", "net_up", "net_gb", "net_up_gb"):
            x = _amt(res.get(k))
            if x is not None:
                out[k] = x
        x = _s(res.get("disk_pool")) if "disk" in out else None
        if x is not None:
            out["pool"] = x
        x = _amt(res.get("gpu"))
        if x is not None:
            out["gpu"] = x
        dev = _s(res.get("gpu_dev"))
        x = _amt(res.get("vram")) if dev is not None else None  # a card's (a Mac's record names none)
        if x is not None:
            out["vram"] = x
            if not dev.startswith(("GPU-", "MIG-")):  # a record names its card by UUID: too long for a row
                out["vram_dev"] = dev
    rsegs = {}
    for k in ("cpu", "disk", "net"):
        if k not in out:
            continue
        seq = [(sg["t"], _amt(sg["res"].get(k))) for sg in (o.get("segments") or [])
               if isinstance(sg, dict) and isinstance(sg.get("t"), (int, float)) and isinstance(sg.get("res"), dict)]
        seq = [(t, x) for t, x in seq if x is not None]
        if seq:
            rsegs[k] = seq
    if rsegs:
        out["rsegs"] = rsegs
    if not granted and o.get("ended") is None:
        got = {waited_resource(i) for i in _waiting_ids(o, (["ram"] if mem else []) +
                                                        [k for k in ("cpu", "disk") if k in out] +
                                                        (["vram"] if "vram" in out else []) +
                                                        (["gpu"] if "gpu" in out else []) +
                                                        (["net.down"] if holds(out, "net", band=True) else
                                                         ["net.up"] if holds(out, "net") else []))}
        w = [k for k in RESOURCES if k in got]
        if w:
            out["waiting"] = w
    return out


def _part_amount(part, granted, unmanaged=False):
    """What a lease's part holds (VIEW-8: three near-copies in res_vector): granted, its `got`, else (or without one)
    what it asks; an unmanaged network part holds no rate."""
    if unmanaged:
        return None
    amt = _amt(part.get("got")) if granted else None
    return amt if amt is not None else _amt(part.get("ask"))


def _part_flag(part, granted):
    """A granted part's advice, [over|idle, since], or None (`elsewhere` is advice for the holder only, not a flag
    of the row; 02 §6.5.1)."""
    if not granted or part.get("flag") not in ("over", "idle"):
        return None
    return [part["flag"], _since(part.get("over_t" if part["flag"] == "over" else "low_t"))]


def _waiting_ids(o, default):
    """A queued lease's `waiting_on` (pool ids, 02 §6.4); `default` where it has none (written by older code, or not
    evaluated yet: what it asks for)."""
    w = o.get("waiting_on")
    return [x for x in w[:16] if isinstance(x, str)] if isinstance(w, list) and w else default


def waited_resource(pool_id):
    """The resource of a pool id in `waiting_on` (02 §6.4): ram and mem, and "critical" (memory is critical), are
    memory; cpu; gpu and vram; net.down, net.up and net.quota the network (NET 1.15, the Network tile's band);
    disk:<id> is disk."""
    i = str(pool_id)
    return "memory" if i in ("ram", "mem", "critical") else "cpu" if i == "cpu" else \
        "gpu" if i.startswith(("gpu", "vram")) else "net" if i.startswith("net.") else "disk"


def holds(r, k, pool=None, band=False):
    """Does reservation r hold resource k (for disk: on `pool`, when one is named)? `band`: in k's band, which for the
    network is the download's (NET 12.15): a lease with an upload part alone has a row but no block there."""
    if k == "memory":
        return r.get("mem", True)
    if k == "disk":
        return r.get("disk") is not None and (pool is None or r.get("pool") == pool)
    if k == "net":              # a rate or a volume, either way (an unmanaged part has a volume only)
        return any(r.get(f) is not None for f in (("net", "net_gb") if band else ("net", "net_up", "net_gb", "net_up_gb")))
    if k == "gpu":              # a card's memory or a share of the GPU's time (1.15.4)
        return r.get("gpu") is not None or r.get("vram") is not None
    return r.get(k) is not None


def amount_segs(r, k):
    """r's amount of k over time: [(t, amount)], the first from its request."""
    if k == "memory":
        return r["segments"]
    return (r.get("rsegs") or {}).get(k) or [(r["requested"], r.get(k) or 0.0)]


def merge_reservations(records, ledger, now, holder_alive=None, own_ns=None):
    """Store.mergeReservations: the records of the history log merged per key (a later record
    overrides the fields it has, a null not those of MERGE_KEEP; an "end" is never undone by a
    later record of another kind, an "edit" or a newer writer's "grant"; oomph.merge_history), then
    the ledger's own short history, then the live leases. As in the app, a grant past its expiry
    ends as "expired", a queue place not polled for QUEUE_STALE_S as "lapsed", a lease whose holder
    is gone as "holder_gone" (only when holder_alive is given: the local machine; and only for a
    holder without `ns` or with own_ns, the viewer's pid namespace, None on a Mac: another's pid
    means something else here; oomph._holder_gone), and a
    reservation whose records end in no "end" and whose lease is no longer in the ledger as
    "unknown" (the ledger was reset under it). Returns what ended in the last KEEP_DAYS or is
    live, by request time."""
    def ok(o):
        return (isinstance(o, dict) and isinstance(o.get("id"), str) and isinstance(o.get("requested"), (int, float))
                and isinstance(o.get("gb"), (int, float)))
    merged = merge_history(o for o in records if ok(o))   # (oomph_records: the rules oomph merges by, VIEW-7)
    events = {_key(o): o["event"] for o in merged}
    by = {_key(o): _norm(o) for o in merged}
    ledger = ledger if isinstance(ledger, dict) else {}
    for h in ledger.get("history") or []:
        if ok(h):
            by.setdefault(_key(h), _norm(h))
    live = set()
    for pos, lease in enumerate(ledger.get("leases") or []):
        if not ok(lease):
            continue
        r, k = _norm(lease), _key(lease)
        r["queue"] = pos                    # the ledger's order is the queue's (a grown request moves back)
        live.add(k)
        seen = lease.get("seen") if isinstance(lease.get("seen"), (int, float)) else r["requested"]
        h = lease.get("holder")
        pid = h.get("pid") if isinstance(h, dict) and isinstance(h.get("pid"), int) \
            and h.get("ns") in (None, own_ns) else 0
        if r["expires"] is not None and r["granted"] is not None and r["expires"] < now:
            r.update(ended=r["expires"], outcome="expired")
        elif r["granted"] is None and now - seen > QUEUE_STALE_S:
            r.update(ended=seen + QUEUE_STALE_S, outcome="lapsed")
        elif holder_alive is not None and pid > 0 and not holder_alive(pid):
            r.update(ended=max(seen, r["granted"] if r["granted"] is not None else r["requested"]), outcome="holder_gone")
        by[k] = r
    for k, ev in events.items():
        if ev != "end" and by[k]["ended"] is None and k not in live:
            by[k].update(ended=by[k]["segments"][-1][0], outcome="unknown")
    keep = now - KEEP_DAYS * 86400
    return sorted((r for r in by.values() if (r["ended"] if r["ended"] is not None else now) >= keep),
                  key=lambda r: (r["requested"], r["key"]))


def _lt(t):
    return time.localtime(t)


def day_label(t):
    lt = _lt(t)
    return "%s %d" % (DAYS[lt.tm_wday], lt.tm_mday)


def hhmm(t):
    lt = _lt(t)
    return "%02d:%02d" % (lt.tm_hour, lt.tm_min)


def _gb(x):
    return x if isinstance(x, (int, float)) else 0.0


# Behind the resources switch (`"resourcesUI": true` in top.json; the app's resourcesUI): model["rv"] is then
# {"sel": [...], "focus": ...}, the resources shown and the one with the plot. The selection, the tiles' words and
# the agent's colour are the app's too, held together by tools/vectors/chart.json.
RESOURCES = ("memory", "cpu", "gpu", "disk", "net")     # tile order; the network from 1.15 (NET D-N17)


AGENT_ROLES = ("g0", "g1", "g2", "g3", "g4", "g5")


AGENT_SLOTS = len(AGENT_ROLES)


def agent_index(agent):
    """Reservation.agentIndex: the palette slot a lease or record carries (02 §3.8.2), or -1 for "agent
    not known" (gray): a key of 8 hex digits and a slot 0–5, or nothing."""
    if not isinstance(agent, dict) or not isinstance(agent.get("key"), str) or len(agent["key"]) != 8 \
            or any(c not in "0123456789abcdef" for c in agent["key"]):
        return -1
    sl = agent.get("slot")
    return sl if isinstance(sl, int) and not isinstance(sl, bool) and 0 <= sl < AGENT_SLOTS else -1


def selection_shown(sel, focus, avail):
    """(the resources drawn, in tile order; the focus) for a remembered selection: one that is not
    available is skipped, not forgotten; an unavailable focus gives way to the first shown, and an
    empty selection is Memory alone (02 §3.7.9)."""
    shown = [r for r in RESOURCES if r in sel and r in avail]
    if not shown:
        shown = ["memory"]
    return shown, focus if focus in shown else shown[0]


def selection_apply(sel, focus, gesture, res, avail):
    """Selection.apply (02 §3.7.2): a gesture on a tile. gesture: "click" (m c g d), "cmd" (M C G D, a
    ⌘-click), "shift" (a ⇧-click). Returns (selection, focus, outcome): "changed", "callout" (a click
    on the focus shown alone), "refused" (the last resource shown can't be removed) or "none". The
    focus moves only by a plain click, or to the next shown resource (wrapping) when it is removed."""
    shown, focus = selection_shown(sel, focus, avail)
    if res not in avail:
        return shown, focus, "none"
    if gesture == "click":
        if res != focus:
            return [res], res, "changed"
        return ([focus], focus, "changed") if len(shown) > 1 else (shown, focus, "callout")
    if gesture == "cmd":
        if res not in shown:
            return [r for r in RESOURCES if r in shown or r == res], focus, "changed"
        if res != focus:
            return [r for r in shown if r != res], focus, "changed"
        if len(shown) == 1:
            return shown, focus, "refused"
        i = shown.index(res)
        return [r for r in shown if r != res], shown[(i + 1) % len(shown)], "changed"
    if gesture == "shift":
        if res == focus:
            return shown, focus, "none"
        order = [r for r in RESOURCES if r in avail]
        a, b = sorted((order.index(focus), order.index(res)))
        out = [r for r in RESOURCES if r in shown or r in order[a:b + 1]]
        return out, focus, "changed" if out != shown else "none"
    return shown, focus, "none"


def num_or_none(x):
    return x if isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) else None


def mid_fit(text, n):
    """A name shortened in its middle to n characters, keeping its start and its end (02 §3.4.2)."""
    text = str(text)
    if len(text) <= n:
        return text
    a = (n - 1 + 1) // 2
    return text[:a] + "…" + text[len(text) - (n - 1 - a):]


def tile_pool(s):
    """The pool the Disk tile shows: the one that holds the home folder or the temp directory, else the
    first watched one, else the first; None for a sample without `disks` (the tile reads disk_free_gb)."""
    pools = [d for d in (s.get("disks") if isinstance(s.get("disks"), list) else []) if isinstance(d, dict)
             and num_or_none(d.get("free_gb")) is not None]
    for want in (lambda d: any(r in ("home", "tmp") for r in (d.get("roles") if isinstance(d.get("roles"), list) else [])),
                 lambda d: d.get("watch") is True, lambda d: True):
        for d in pools:
            if want(d):
                return d, pools
    return None, pools


def _busiest(rows, key):
    """The biggest consumer by name: rows grouped by app (`g`, else the name), summed."""
    tot, order = {}, []
    for x in rows if isinstance(rows, list) else []:
        if isinstance(x, dict) and num_or_none(x.get(key)) is not None:
            name = str(x.get("g") or x.get("name") or "")
            if name and name not in tot:
                order.append(name)
            tot[name] = tot.get(name, 0.0) + x[key]
    best = max(order, key=lambda k: tot[k], default=None)
    return best


VIEW_TILE = ("reading", "short", "flag", "level", "top", "meter", "note", "full")


def view_block(s, recent=None):
    """current.json's `view` (PARITY-1, 1.16.0): the capsule and every tile's words for a sample, computed once by the
    logger (and by a mirror's sync for another machine) instead of by each program: {"v": 1, "capsule": {text, level,
    memory, disk, network}, "tiles": {resource: VIEW_TILE's fields}}. What only a viewer knows stays the viewer's: the
    queue counts (the ledger's waiting_on) and the "metered?" hint for the network."""
    import oomph
    cap = oomph.capsule(s)
    t = tiles(s, cap, {}, recent, False)
    return {"v": 1, "capsule": cap, "tiles": {r: {k: x[k] for k in VIEW_TILE if k in x} for r, x in t.items()}}


STALL_WARN = (10, 5)   # a Linux machine's stall that warns: some, full (% of 10 s); oomph_linux.P's, held by linuxvectors


def linux_memory(s, t, used, ram, groups):
    """A Linux machine's Memory tile (gap G3, 1.13.3; in the view block since PARITY-6, 1.16.0): the eight tiles'
    words move into it. The RAM (or the cgroup's limit) with its decimal, the biggest group by its Linux name (none
    where the logger sees only its own processes), and "stalled" in the flag slot where tasks wait for memory as the
    stall tile turns red (linux_tiles) and no graver flag is there."""
    d = s.get("daemon") if isinstance(s.get("daemon"), dict) else {}
    m = d.get("machine") if isinstance(d.get("machine"), dict) else {}
    ms = m.get("measures") if isinstance(m.get("measures"), dict) else {}
    t["reading"] = "%.1f / %.1f GB" % (used, ram)
    seen = d.get("all_procs") is not False and ms.get("all_procs") is not False
    name = next((str(x.get("name")) for x in groups if isinstance(x, dict) and x.get("name")), None)
    t["top"] = linux_group(name) if seen and name else None
    p = s.get("psi") if isinstance(s.get("psi"), dict) else {}
    some, full = num_or_none(p.get("mem_some")), num_or_none(p.get("mem_full")) or 0.0
    if t["flag"] is None and m.get("kind") not in ("desktop", "laptop") and ms.get("psi") is not False \
            and some is not None and (some >= STALL_WARN[0] or full >= STALL_WARN[1]):
        t["flag"] = "stalled"


def tiles(s, cap, waiting=None, recent=None, hint=False):
    """Tile.facts (02 §3.4.1): what each tile says for a sample. `cap`: oomph.capsule of it (the
    memory and disk levels); `waiting`: waiting_on of the ledger; `recent` and `hint`: the network's (net_tile).
    {resource: {"reading", "short" (where five tiles leave too little room, NET 12.15), "flag" (the one
    flag slot: "critical", "tight", "low", "+1 critical", "+1 low", "throttled", "busy", the network's metered
    words, or None), "level" (2 red, 1 amber, 0 quiet), "queue" (requests waiting for it), "top" (the biggest
    consumer), "note" (the network's line 4 in place of it), "meter" (0…1, a tank for Disk), "full" (the GPU figure
    is at full speed)}}. The word "waiting" is the renderer's: a queue shows as "n waiting" alone, or after a flag
    of rank 1 to 6."""
    waiting = waiting or {}
    out = {}
    ram = num_or_none(s.get("ram_gb")) or 0.0
    used = sum(num_or_none(s.get(k)) or 0.0 for k in ("app_gb", "wired_gb", "compressed_gb"))
    lv = cap.get("memory", 0)
    groups = s.get("groups") if isinstance(s.get("groups"), list) else []
    out["memory"] = {"reading": "%.1f / %.0f GB" % (used, ram), "short": "%.1f/%.0f GB" % (used, ram),
                     "meter": used / ram if ram else 0.0,
                     "flag": "critical" if lv == 2 else "tight" if lv == 1 else None, "level": lv,
                     "top": next((str(x.get("name")) for x in groups if isinstance(x, dict) and x.get("name")), None)}
    if s.get("os") == "linux":
        linux_memory(s, out["memory"], used, ram, groups)
    c = s.get("cpu") if isinstance(s.get("cpu"), dict) else {}
    n, busy = num_or_none(c.get("n")), num_or_none(c.get("busy"))
    flag = "throttled" if (num_or_none(c.get("therm")) or 0) >= 2 else "busy" if n and busy is not None and busy >= 0.9 * n \
        else None
    out["cpu"] = {"reading": "%.1f / %d cores" % (busy, n) if n and busy is not None else "–",
                  "short": "%.1f/%d" % (busy, n) if n and busy is not None else None,
                  "meter": busy / n if n and busy is not None else 0.0, "flag": flag, "level": 0,
                  "top": _busiest(s.get("top_cpu"), "cpu")}
    gl = s.get("gpu") if isinstance(s.get("gpu"), list) else []
    g = gl[0] if gl and isinstance(gl[0], dict) else {}
    util, mem, full = num_or_none(g.get("util")), num_or_none(g.get("mem_gb")), g.get("src") == "ioreport"
    reading = "–"
    if util is not None:
        reading = "%.0f %%%s" % (util, "" if full else " busy") + (" · %.1f GB" % mem if mem is not None else "")
    out["gpu"] = {"reading": reading, "short": "%.0f %%" % util if util is not None else None,
                  "meter": util / 100.0 if util is not None else 0.0, "full": full,
                  "flag": "busy" if full and util is not None and util >= 90 else None, "level": 0,
                  "top": _busiest(s.get("top_gpu"), "gpu")}
    d, pools = tile_pool(s)
    free = num_or_none(d.get("free_gb")) if d else num_or_none(s.get("disk_free_gb"))
    dl = cap.get("disk", 0)
    flag = "critical" if dl == 2 else "low" if dl == 1 else None
    if flag is None:
        others = [p.get("level") for p in pools if p is not d and p.get("watch") is True]
        k = sum(1 for x in others if x == "critical")
        if k:
            flag, dl = "+%d critical" % k, 2
        elif any(x == "low" for x in others):
            flag, dl = "+%d low" % sum(1 for x in others if x == "low"), 1
    reading = "–" if free is None else "%.0f GB free" % free
    if d is not None and len(pools) > 1:
        reading += " · " + mid_fit(d.get("name") or d.get("id") or "?", 12)
    total = num_or_none(d.get("total_gb")) if d else None
    out["disk"] = {"reading": reading, "short": "–" if free is None else "%.0f GB" % free,
                   "meter": min(1.0, free / total) if free is not None and total else 0.0,
                   "flag": flag, "level": dl, "top": _busiest(s.get("top_io"), "w")}
    out["net"] = net_tile(s, recent, hint)
    for r in RESOURCES:
        out[r]["queue"] = int(waiting.get(r, 0))
    return out


def flag_text(t, g=None, short=False):
    """The flag slot's words (02 §3.4.1): a flag of rank 1 to 6 keeps the queue after it ("critical ◻2");
    a queue alone is "n waiting" (it outranks busy), or `short` "◻n" where a tile is narrow, where the network's
    metered words also drop "metered · " (NET 12.15)."""
    box = (g or GLYPHS["unicode"]).get("queue", "◻")
    f, q = t.get("flag"), t.get("queue") or 0
    if short and f and f.startswith("metered · "):
        f = f[len("metered · "):]
    if q and (f is None or f == "busy"):
        return "%s%d" % (box, q) if short else "%d waiting" % q
    if f and q:
        return "%s %s%d" % (f, box, q)
    return f or ""


NET_STALE_X = 1.1       # this machine alone above its line's figure by this much: the figure is stale (oomph_traffic)


NET_QUOTA_X = 0.1       # under this share of a metered cap left the network warns (oomph_traffic.QUOTA_X)


def mbps(x):
    """Mbit/s as the tiles say them (oomph_traffic._mb): 212, 41, 8.1, 0.4."""
    return "%.0f" % x if x >= 10 else "%.1f" % x


def _fig(x, lo, hi):
    x = num_or_none(x)
    return x if x is not None and lo <= x <= hi else None


def net_rate(nb, k):
    """A net block's rate `k` (down_mbps, up_mbps): a finite Mbit/s 0 … 1e6 or None (another logger's figures)."""
    return _fig(nb.get(k), 0, 1e6) if isinstance(nb, dict) else None


def net_pools(s):
    """(down, up, quota): what a sample's pools say about its network (current.json; a mirror's from 1.15), each a
    dict of checked numbers or None. down and up exist while the line has a figure (D-N3): {"cap", "margin",
    "reserved", "busy" (its level is busy)}; quota while the network is metered: {"cap", "used"} in GB."""
    pools = s.get("pools") if isinstance(s, dict) and isinstance(s.get("pools"), dict) else {}
    out = []
    for k in ("net.down", "net.up"):
        P = pools.get(k) if isinstance(pools.get(k), dict) else {}
        cap = _fig(P.get("cap"), 0.5, 1e5)
        out.append(None if cap is None else {"cap": cap, "margin": _fig(P.get("margin"), 0, cap) or 0.0,
                                             "reserved": _fig(P.get("reserved"), 0, 1e6) or 0.0,
                                             "busy": P.get("level") == "busy"})
    q = pools.get("net.quota") if isinstance(pools.get("net.quota"), dict) else {}
    cap, used = _fig(q.get("cap"), 0.1, 1e5), _fig(q.get("used"), 0, 1e6)
    out.append({"cap": cap, "used": used} if cap is not None and used is not None else None)
    return tuple(out)


def net_stale(down, up, recent):
    """The stale-figure hint (D-N8, 12.8; oomph_traffic.stale): (direction, seen, figure) when the mean of the last three
    samples is above NET_STALE_X × the line's figure, else None. `recent`: [(down_mbps, up_mbps, flows, key)] oldest
    first; all three must have told the LAN from the internet (`flows`): a total alone holds the LAN's traffic too; and
    all three must be on one network (`key`, net_key; a bucket over a change is NET_MIXED): after a move from a fast
    line to a slower one the fast line's samples say nothing about the slow one's figure (oomph_traffic.stale). A
    remote tab's samples name no network (its key stays home, oomph.FULL_BLOCKS): there every mark is 0, and for three
    samples after a move the hint may still read the network before."""
    rows = list(recent or [])[-3:]
    if len(rows) < 3 or not all(r[2] is True for r in rows):
        return None
    keys = {r[3] if len(r) > 3 else 0 for r in rows}
    if len(keys) > 1 or NET_MIXED in keys:
        return None
    for i, P in ((0, down), (1, up)):
        v = [r[i] for r in rows if _fig(r[i], 0, 1e6) is not None]
        if P and len(v) == 3 and sum(v) / 3 > NET_STALE_X * P["cap"]:
            return ("down" if i == 0 else "up", round(sum(v) / 3, 1), P["cap"])
    return None


def net_names_top(rows):
    """The busiest name of net_names (by down + up; a tie keeps the earlier row)."""
    best, most = None, -1.0
    for x in rows if isinstance(rows, list) else []:
        if not isinstance(x, dict) or not isinstance(x.get("name"), str) or not x["name"]:
            continue
        v = (_fig(x.get("down"), 0, 1e6) or 0.0) + (_fig(x.get("up"), 0, 1e6) or 0.0)
        if v > most:
            best, most = x["name"][:200], v
    return best


def net_tile(s, recent=None, hint=False):
    """The Network tile (12.15): ↓ and ↑ now in Mbit/s (the unit is the tooltip's and the legend's), "offline" without
    an interface; the meter the download against the line's figure (no fill without one); the flag slot "metered ·
    12/20 GB", "1.8 GB left" (amber, under 10 % of the cap), "busy" (the logger's level); line 4 (`note`, in place of
    the busiest name): the stale hint "seen 940 > 500", "metered?" (`hint`: the app's, from the system), or "line not
    tested". `recent`: as net_stale."""
    nb = s.get("net") if isinstance(s, dict) and isinstance(s.get("net"), dict) else None
    down, up, quota = net_pools(s)
    d, u = net_rate(nb, "down_mbps"), net_rate(nb, "up_mbps")
    if nb is None:
        reading = "–"
    elif not (isinstance(nb.get("if"), str) and nb["if"]):
        reading = "offline"
    else:
        reading = "↓%s ↑%s" % ("–" if d is None else mbps(d), "–" if u is None else mbps(u))
    t = {"reading": reading, "short": reading, "meter": min(1.0, d / down["cap"]) if down and d is not None else 0.0,
         "flag": None, "level": 0, "top": net_names_top(s.get("net_names")) if isinstance(s, dict) else None,
         "note": None, "full": False}
    if quota:
        left = quota["cap"] - quota["used"]
        if left < NET_QUOTA_X * quota["cap"]:
            t["flag"], t["level"] = "%.1f GB left" % max(0.0, left), 1
        else:
            t["flag"] = "metered · %s/%s GB" % (mbps(quota["used"]), mbps(quota["cap"]))
    elif (down and down["busy"]) or (up and up["busy"]):
        t["flag"] = "busy"
    st = net_stale(down, up, recent)
    if st:
        t["note"] = "seen %s%s > %s" % ("" if st[0] == "down" else "↑", mbps(st[1]), mbps(st[2]))
    elif hint and not quota:
        t["note"] = "metered?"
    elif nb is not None and isinstance(nb.get("if"), str) and nb["if"] and not down and not up:
        t["note"] = "line not tested"
    return t


def net_top(points, caps=()):
    """The Network chart's Mbit/s scale (the app's): net_scale over the line's figures and the busiest moment of
    `points` in either direction, the busiest of each point where it has one (PARITY-8: three derivations before)."""
    peak = max([max(p.get("ndp") or p.get("nd") or 0.0, p.get("nup") or p.get("nu") or 0.0) for p in points] + [0.0])
    return net_scale(max([c or 0.0 for c in caps] + [peak]))


def axis_start(oldest, first_point, now):
    """TimeAxis.start: the oldest of another machine's reported oldest sample and the first point loaded; the first
    point alone for this Mac (no oldest), now without either. `oomph top` gets the same start for a mirror from the
    not-received stretches, which begin at that oldest sample (mirror_gaps)."""
    if oldest is None:
        return now if first_point is None else first_point
    return oldest if first_point is None else min(oldest, first_point)


def net_scale(top):
    """The network chart's scale (12.15): 0 to the first 1, 2, 5 × 10ⁿ Mbit/s at or above `top`, at least 1."""
    top = max(num_or_none(top) or 0.0, 1.0)
    e = 10 ** math.floor(math.log10(top))
    return next(m * e for m in (1, 2, 5, 10) if m * e >= top - 1e-9)


def mirror_gaps(no_data, have, gone, oldest, now, down):
    """MachineStore.mirrorGaps (01 §3.5, §5.7): (the no-data stretches inside the coverage map,
    the stretches not received with their kind). Outside the map, from the remote's oldest sample
    (or the first covered moment) to now, a stretch the remote no longer keeps is `gone`, the one
    that reaches now while the link is down `not_connected`, every other `not_received`. While the
    link is up the youngest stretch counts only once it is longer than a chart's gap. Every list is
    sorted and merged first and then walked once (sync.json may hold a megabyte of spans)."""
    no_data, have, gone = _merged(no_data), _merged(have), _merged(gone)
    nd, i, j = [], 0, 0
    while i < len(no_data) and j < len(have):
        a, b = max(no_data[i][0], have[j][0]), min(no_data[i][1], have[j][1])
        if b > a:
            nd.append((a, b))
        if no_data[i][1] < have[j][1]:
            i += 1
        else:
            j += 1
    if not have:
        return nd, [(oldest if oldest is not None else now - KEEP_DAYS * 86400, now,
                     "not_connected" if down else "not_received")]
    first = min(have[0][0], gone[0][0] if gone else have[0][0], oldest if oldest is not None else have[0][0])
    at, holes, out = first, [], []
    for a, b in have:
        if a > at:
            holes.append((at, a))
        at = max(at, b)
    if now - at > (0 if down else GAP_S):
        holes.append((at, now))
    k = 0
    for a, b in holes:
        x = a
        while k < len(gone) and gone[k][1] <= x:
            k += 1
        while k < len(gone) and gone[k][0] < b:
            ga, gb = gone[k]
            if ga > x:
                out.append((x, ga, "not_received"))
            out.append((max(ga, x), min(gb, b), "gone"))
            x = min(gb, b)
            if gb > b:              # it reaches into the next hole
                break
            k += 1
        if b > x:
            out.append((x, b, "not_connected" if down and b >= now - 1 else "not_received"))
    return nd, out


def _merged(spans):
    """Spans sorted by start, overlapping and touching ones joined."""
    out = []
    for a, b in sorted(spans):
        if out and a <= out[-1][1]:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return [(a, b) for a, b in out]


def stall_pct(x):
    """A stall figure as the app's LinuxTab.pct writes it: one decimal under 10 %, whole numbers above."""
    return "%.1f %%" % x if x < 9.95 else "%.0f %%" % x


def linux_group(name):
    """A Linux group's name as a tile shows it (03 §3.9 state 7, LinuxTab.groupName): a container's program
    first and its runtime after it ("nginx · docker"), cut in the middle beyond 22 characters."""
    m = re.match(r"^(docker|podman|pod):[^ ]+ \((.+)\)$", name)
    return mid_fit("%s · %s" % (m.group(2), m.group(1)) if m else name, 22)


def linux_tiles(c, g):
    """A Linux machine's eight tiles (03 §3.9's matrix, as LinuxTab.tiles in the app): App, Available (or
    Compressed where memory is compressed), Kernel, the RAM with its decimal (or the container's limit),
    swap (or zram where it is the only swap), free disk, stall time on a server (Idle on a desktop, what
    is available where PSI is off), the biggest group. Each (value, label, one-row label, width, priority,
    role of the value)."""
    f = c["linux"]
    avail = c["free"]
    out = [("%.1f GB" % c["app"], "App memory", "App", 12, 0, "fg")]
    out.append(("%.1f GB" % c["comp"], "Compressed", "Compressed", 12, 1, "fg") if f["comp"] else
               ("%.1f GB" % avail, "Available", "avail", 12, 1, "fg"))
    out.append(("%.1f GB" % c["wired"], "Kernel", "Kernel", 9, 2, "fg"))
    out.append(("%.1f GB" % c["ram"], "Memory limit" if f["cgroup"] else "RAM total", "limit" if f["cgroup"] else "RAM", 12, 4,
                "fg"))
    if f["zram_only"]:
        z = f.get("zram")
        out.append(("%.1f / %.1f GB" % z if z else g["dash"], "zram / size", "zram", 13, 3, "fg"))
    else:
        out.append(("%.1f / %.0f GB" % (c["swap"], c["swap_total"]), "Swap / size", "swap", 13, 3, "fg"))
    out.append(("%.0f GB" % c["disk"], "Free disk", "disk free", 11, 5, "fg"))
    if f["desktop"]:
        idle = c.get("idle")
        out.append((g["dash"] if idle is None else "%d min" % (idle // 60) if idle >= 120 else "%d s" % idle,
                    "Idle", "idle", 7, 6, "fg"))
    elif f["psi"]:
        v = stall_pct(f["some"]) + (" +" + stall_pct(f["limit"]) if f["limit"] >= 0.05 else "")
        out.append((v, "Stalled", "stalled", 9 if f["limit"] < 0.05 else 16, 6,
                    "crit" if f["some"] >= STALL_WARN[0] or f["full"] >= STALL_WARN[1] else "fg"))
    else:
        share = f["free_pct"] if f["free_pct"] is not None else (100 * avail / c["ram"] if c["ram"] else 0)
        out.append(("%.0f %%" % share, "of RAM available", "of RAM avail", 12, 6, "fg"))
    if not f["all_procs"]:
        out.append((g["dash"], "#1 not visible", "", 18, 7, "fg"))
    elif c.get("groups"):
        name, gb, _ = c["groups"][0]
        out.append(("%.1f GB" % gb, "#1 " + linux_group(name), "", 18, 7, "fg"))
    return out


def series_words(cur):
    """The memory series as this machine has them, bottom to top, (name, role): a Mac's four; on Linux Kernel
    for Wired (the same field), and only the series the machine has (03 §3.9: no Compressed without zram or
    zswap, no Swap without swap: a swap total, swap in use or a swap file, as LinuxTab.Facts in the app)."""
    f = (cur or {}).get("linux")
    if f is None:
        return SERIES_WORDS
    sw = (cur.get("swap_total") or 0) > 0 or (cur.get("swap") or 0) > 0 or (f.get("swapfiles") or 0) > 0
    return tuple(x for x in (("Kernel", "wired"), ("App", "app"), ("Compressed", "comp"), ("Swap", "swap"))
                 if (x[1] != "comp" or f["comp"]) and (x[1] != "swap" or sw))


SERIES_WORDS = (("Wired", "wired"), ("App", "app"), ("Compressed", "comp"), ("Swap", "swap"))


def band_top(tallest, k, line=None):
    """Reservation.bandTop: a band's scale, the first round figure at or above its tallest stack in view; GB of
    disk go on in steps up to 64 TB; the network's what the line has to share (`line`: its figure less the margin,
    NET 12.15: a block's height is got / (cap − margin)), else net_scale's steps."""
    if k == "net":
        return line if num_or_none(line) is not None and line >= max(tallest, 1.0) else net_scale(tallest)
    if k == "disk" and tallest > 256:
        return next((t for t in (384, 512, 768, 1024, 1536, 2048, 3072, 4096, 8192, 16384, 32768, 65536)
                     if t >= tallest), tallest)
    return strip_top(tallest)


def _queue_key(r):
    """Where a waiting reservation stands: its place in the ledger's list of leases (a queued request
    that grows moves to the back), the request time where that is not known."""
    q = r.get("queue")
    return (q is None, q if isinstance(q, int) else 0, r["requested"], r["key"])


def ordered_res(res, flags_first=False):
    """Waiting first (the queue, head on top), then grants by time left, soonest first (a grant
    without a ttl last), then finished ones newest first: whatever a short list cuts off is never
    the reservation that explains why an agent waits. With `flags_first` (the resources on, 02 §3.4.6)
    a grant with an `over` or `idle` flag comes before them all. The live part is the app's order too
    (Reservation.listOrder; roadmap C13), held to it by tools/vectors/chart.json."""
    live = [r for r in res if r.get("ended") is None]
    waiting = sorted([r for r in live if r.get("granted") is None], key=_queue_key)
    granted = sorted([r for r in live if r.get("granted") is not None],
                     key=lambda r: (r.get("expires") is None, r.get("expires") or 0, r["requested"], r["key"]))
    if flags_first:
        flagged = [r for r in granted if r.get("flags")]
        waiting = flagged + waiting
        granted = [r for r in granted if not r.get("flags")]
    done = sorted([r for r in res if r.get("ended") is not None], key=lambda r: (-r["ended"], r["key"]))
    return waiting, granted, done


def short_duration(sec):
    """MemoryChart.shortDuration: '17m', '1h05', '2h' (a time left, in the strip and the list)."""
    m = max(int(math.floor(sec / 60.0 + 0.5)), 0)
    return "%dm" % m if m < 60 else "%dh" % (m // 60) if m % 60 == 0 or m >= 600 else "%dh%02d" % (m // 60, m % 60)


def amt_g(x):
    """'6G', '2.5G': GB in a row (no ".0")."""
    return "%dG" % int(round(x)) if abs(x - round(x)) < 0.05 else "%.1fG" % x


def cores_words(x):
    """'1 core', '6 cores', '2.5 cores' (one decimal, as printf rounds it; no ".0")."""
    t = "%.1f" % x
    t = t[:-2] if t.endswith(".0") else t
    return t + (" core" if t == "1" else " cores")


def amounts_text(r, pool=None):
    """Reservation.amountsText (02 §3.8.5): every amount of a row as text, "5G · 6 cores · 20G disk"; disk space on
    another pool than the tile's is named ("300G Scratch")."""
    parts = []
    if r.get("mem", True):
        parts.append(amt_g(r["segments"][-1][1]))
    if r.get("cpu") is not None:
        parts.append(cores_words(r["cpu"]))
    if r.get("disk") is not None:
        other = pool is not None and r.get("pool") not in (None, pool)
        parts.append(amt_g(r["disk"]) + " " + (mid_fit(r.get("pool_name") or r.get("pool"), 12) if other else "disk"))
    return " · ".join(parts + gpu_amounts(r) + net_amounts(r)) or "–"


def gpu_amounts(r):
    """The GPU's amounts of a row (1.15.4): "18G VRAM gpu1" (a card's memory, the card it was granted on), "GPU 60 %"."""
    out = []
    if r.get("vram") is not None:
        out.append(amt_g(r["vram"]) + " VRAM" + (" " + mid_fit(r["vram_dev"], 8) if r.get("vram_dev") else ""))
    if r.get("gpu") is not None:
        out.append("GPU %d %%" % round(r["gpu"]))
    return out


def net_num(x):
    """A rate or a volume of the network as people write it: 150, 18.5, 0.5."""
    return "%d" % round(x) if abs(x - round(x)) < 0.05 else "%.1f" % x


def net_amounts(r):
    """The network's amounts of a row (NET 12.15): "150 Mbit/s · 40 GB" down, "↑20 Mbit/s · ↑5 GB" up; a volume
    without a rate (unmanaged, a network without a figure) "↓40 GB"."""
    out = []
    if r.get("net") is not None:
        out.append(net_num(r["net"]) + " Mbit/s")
    if r.get("net_gb") is not None:
        out.append(("" if r.get("net") is not None else "↓") + net_num(r["net_gb"]) + " GB")
    if r.get("net_up") is not None:
        out.append("↑" + net_num(r["net_up"]) + " Mbit/s")
    if r.get("net_up_gb") is not None:
        out.append("↑" + net_num(r["net_up_gb"]) + " GB")
    return out


def _and(words):
    return words[0] if len(words) == 1 else ", ".join(words[:-1]) + " and " + words[-1]


def use_figure(r, k, now=None):
    """One use figure of a grant (02 §3.4.6): "using 2.1G", "using 5.2 cores", "wrote 11G of 20G"; the network's
    "12.3 of 40 GB · ≈ 24 min left" (12.15) or "using 143 Mbit/s"; None unmeasured."""
    if k == "net":
        if r.get("net_gb") is not None and r.get("net_moved") is not None:
            eta = r.get("net_eta")
            return "%.1f of %s GB" % (r["net_moved"], net_num(r["net_gb"])) + \
                (" · ≈ %s left" % duration(eta - now) if eta is not None and now is not None and eta > now else "")
        return "using %s Mbit/s" % mbps(r["net_used"]) if r.get("net_used") is not None else None
    if k == "memory":
        return "using %.1fG" % _gb(r.get("used"))
    if k == "cpu" and r.get("cpu_used") is not None:
        return "using " + cores_words(r["cpu_used"])
    if k == "disk" and r.get("disk_w") is not None and r.get("disk") is not None:
        return "wrote %s of %s" % (amt_g(r["disk_w"]), amt_g(r["disk"]))
    if k == "gpu" and r.get("vram_used") is not None:
        return "using %.1fG VRAM" % r["vram_used"]
    return None


def status_text(r, shown, focus, now):
    """Reservation.statusText (02 §3.4.6, §3.7.7): a waiting row says for how long and what it waits for ("waiting
    40 s · for CPU"); a grant its flag ("over", "idle 12 min", "over on CPU" when it is not about the focus), one use
    figure (of the focus if it holds it, else of the first shown resource it holds; none after `idle`), then the
    time left."""
    if r.get("granted") is None:
        w = [RES_WORD[k] for k in r.get("waiting") or []]
        return "waiting " + duration(now - r["requested"]) + (" · for " + _and(w) if w else "")
    parts, idle = [], False
    fl = r.get("flags") or {}
    fk = next((k for k in [focus] + list(RESOURCES) if k in fl), None)
    if fk:
        f, since = fl[fk][0], fl[fk][1]
        parts.append(f + ("" if fk == focus else " on " + RES_WORD[fk]) +
                     (" " + duration(now - since) if f == "idle" and since is not None else ""))
        idle = f == "idle"
    held = [k for k in RESOURCES if holds(r, k)]
    if not idle and held:
        fig = use_figure(r, focus if focus in held else next((k for k in held if k in shown), held[0]), now)
        if fig:
            parts.append(fig)
    if r.get("expires") is not None:
        parts.append(short_duration(r["expires"] - now) + " left")
    return " · ".join(parts)


def rv_split(live, shown):
    """(the live reservations that hold a shown resource, the rest) (02 §3.7.7)."""
    rows = [r for r in live if any(holds(r, k) for k in shown)]
    return rows, [r for r in live if not any(holds(r, k) for k in shown)]


def _totals(rs, which):
    """The granted totals of `which` over rs, as words: "14.0 GB", "6 cores", "20 GB disk"."""
    out = []
    g = [r for r in rs if r.get("granted") is not None]
    if "memory" in which and any(r.get("mem", True) for r in g):
        out.append("%.1f GB" % sum(r["segments"][-1][1] for r in g if r.get("mem", True)))
    if "cpu" in which and any(r.get("cpu") is not None for r in g):
        out.append(cores_words(sum(r["cpu"] for r in g if r.get("cpu") is not None)))
    if "disk" in which and any(r.get("disk") is not None for r in g):
        out.append("%s GB disk" % amt_g(sum(r["disk"] for r in g if r.get("disk") is not None))[:-1])
    if "gpu" in which and any(r.get("vram") is not None for r in g):
        out.append("%s GB VRAM" % amt_g(sum(r["vram"] for r in g if r.get("vram") is not None))[:-1])
    if "gpu" in which and any(r.get("gpu") is not None for r in g):
        out.append("%d %% GPU" % round(sum(r["gpu"] for r in g if r.get("gpu") is not None)))
    if "net" in which and any(r.get("net") is not None for r in g):
        out.append("%s Mbit/s" % net_num(sum(r["net"] for r in g if r.get("net") is not None)))
    if "net" in which and any(r.get("net_up") is not None for r in g):
        out.append("↑%s Mbit/s" % net_num(sum(r["net_up"] for r in g if r.get("net_up") is not None)))
    return out


def caption_text(live, shown, n24):
    """Reservation.captionText (02 §3.7.7): the live grants of the shown resources summed, as text, and how many
    reservations the last 24 h saw: "14.0 GB · 6 cores · 46 in the last 24 h"."""
    return " · ".join(_totals(live, shown) + ["%d in the last 24 h" % n24])


def other_text(rest, short=False):
    """Reservation.otherText (02 §3.7.7): the line for what holds no shown resource: its granted totals and how many
    of it wait, for what. "On other resources: 6 cores and 20 GB disk reserved · 1 waiting for CPU"; short "Other: 6
    cores, 20 GB disk · 1 waiting". None when there is nothing."""
    if not rest:
        return None
    tot = _totals(rest, RESOURCES)
    waiting = [r for r in rest if r.get("granted") is None]
    what = [RES_WORD[k] for k in RESOURCES if any(k in (r.get("waiting") or ()) for r in waiting)]
    if short:
        return "Other: " + ", ".join(tot) + (" · " if tot and waiting else "") + \
            ("%d waiting" % len(waiting) if waiting else "")
    return "On other resources: " + (_and(tot) + " reserved" if tot else "") + (" · " if tot and waiting else "") + \
        ("%d waiting%s" % (len(waiting), " for " + _and(what) if what else "") if waiting else "")


# The readout is the app's hover card (MemoryChart.hoverInfo), held to it by the "hover" group of
# tools/vectors/chart.json: the same column of time, the same readings, words and caps.
def duration(sec):
    """MemoryChart.duration: '45 s', '12 min', '3 h 20 min', '11 h', '2 d 4 h'."""
    s_ = int(math.floor(sec + 0.5)) if sec >= 0 else -int(math.floor(-sec + 0.5))   # Swift's rounded(): half away from 0
    if s_ < 90:
        return "%d s" % s_
    if s_ < 3600:
        return "%d min" % (s_ // 60)
    if s_ < 86400:
        return "%d h" % (s_ // 3600) if s_ % 3600 // 60 == 0 or s_ >= 36000 else "%d h %d min" % (s_ // 3600, s_ % 3600 // 60)
    d, h = s_ // 86400, s_ % 86400 // 3600
    return "%d d" % d if h == 0 else "%d d %d h" % (d, h)


def time_at(u, f, first, now):
    """TimeAxis.time(at:): the time at x = u, by bisection over [first - 1, now] (the mapper is
    monotonic), clamped to that range."""
    lo, hi = first - 1, now
    if u >= f(hi):
        return hi
    if u <= f(lo):
        return lo
    for _ in range(50):
        mid = (lo + hi) / 2
        if f(mid) < u:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def _between(a, lo, hi, key):
    """The elements of a sorted list with key in lo...hi (MemoryChart.slice)."""
    i = bisect.bisect_left([key(x) for x in a], lo) if a else 0
    out = []
    for x in a[i:]:
        if key(x) > hi:
            break
        out.append(x)
    return out


HOVER_SERIES = (("App", "app"), ("Compressed", "comp"), ("Wired", "wired"), ("Swap", "swap"))


def hover_info(pts, gaps, incidents, events, blocks, now, first, f, u, du, max_res=4, max_ev=6, series=HOVER_SERIES,
               avail_of=None):
    """MemoryChart.hoverInfo: everything under one column of the plot (u: its middle, du: its width,
    both in 0…1), aggregated, since on the log axis one column can hold hours. pts: the thinned points;
    gaps: (from, to); incidents: as load_incidents gives them; events: ChartEv, oldest first; blocks: stack_reservations' output.
    `series` and `avail_of` (a Linux machine's RAM: what is available in place of the peak, 03 §3.9) its words."""
    t0, t1 = time_at(max(u - du / 2, 0), f, first, now), time_at(min(u + du / 2, 1), f, first, now)
    tc = (t0 + t1) / 2
    info = {"t0": t0, "t1": t1, "tc": tc}
    if t1 - t0 < 90:
        info["when"] = "%s %s" % (day_label(tc), hhmm(tc))
    elif _lt(t0)[:3] == _lt(t1)[:3]:
        info["when"] = "%s %s–%s" % (day_label(t0), hhmm(t0), hhmm(t1))
    else:
        info["when"] = "%s %s – %s %s" % (day_label(t0), hhmm(t0), day_label(t1), hhmm(t1))
    info["ago"] = "now" if now - tc < 90 else duration(now - tc) + " ago"
    gap_here = next((g for g in gaps if g[0] < tc < g[1]), None)
    here = _between(pts, t0, t1, lambda p: p["t"])
    if not here and gap_here is None and pts:
        i = bisect.bisect_left([p["t"] for p in pts], tc)
        cand = [pts[k] for k in (i - 1, i) if 0 <= k < len(pts)]
        if cand:
            before = [p for p in cand if p["t"] < tc]
            after = [p for p in cand if p["t"] >= tc]
            near = (before[-1] if before and (not after or tc - before[-1]["t"] <= after[0]["t"] - tc)
                    else after[0] if after else before[-1])
            if abs(near["t"] - tc) <= 60:
                here = [near]
    info["samples"] = len(here)
    info["readings"], info["away"], info["peak"] = [], False, 0.0
    if here:
        info["readings"] = [(name, min(p[k] for p in here), max(p[k] for p in here)) for name, k in series]
        if avail_of:
            av = [max(0.0, avail_of - p["wired"] - p["app"] - p["comp"]) for p in here]
            info["avail"] = (min(av), max(av))
        info["away"] = any(p["away"] for p in here)
        info["peak"] = max(p["wired"] + p["app"] + p["comp"] + p["swap"] for p in here)
    over = [g for g in gaps if g[0] < t1 and g[1] > t0]
    info["no_data"] = None
    if len(over) == 1:
        info["no_data"] = "no data %s–%s (%s)" % (hhmm(over[0][0]), hhmm(over[0][1]), duration(over[0][1] - over[0][0]))
    elif len(over) > 1:
        info["no_data"] = "%d stretches without data, %s in all" % (len(over), duration(sum(b - a for a, b in over)))
    e0, e1 = time_at(max(u - 3 * du, 0), f, first, now), time_at(min(u + 3 * du, 1), f, first, now)
    info["incidents"] = ["incident " + hhmm(i["start"]) + (": " + i.get("desc", "") if i.get("nreasons", 1 if i.get("desc")
                                                                                              else 0) else "")
                         for i in incidents if i["start"] <= e1 and (i["end"] if i.get("end") is not None else now) >= e0]
    lines, order, by = [], [], {}
    for e in _between(events, e0, e1, lambda e: e.t):
        if e.kind not in by:
            order.append(e.kind)
        by.setdefault(e.kind, []).append(e)
    for k in order:
        es = by[k]
        if len(es) == 1:
            lines.append((es[0].text, es[0].alarming))
        elif k == "jetsam":
            kills, top = sum(e.kills for e in es), {}
            for e in es:
                for name, n in (e.top or {}).items():
                    top[name] = top.get(name, 0) + n
            names = ", ".join("%s ×%d" % kv for kv in sorted(top.items(), key=lambda kv: -kv[1])[:2])
            lines.append(("%d killed by jetsam" % kills + (" · " + names if names else "") if kills > 0 else
                          "%d jetsam reports" % len(es), True))
        elif k == "pressure_change":
            lines.append(("pressure changed %d× · last: " % len(es) + es[-1].text.replace("pressure ", ""), False))
        elif k in ("sleep_gap", "stall"):
            lines.append(("%s %d×, %s in all" % ("system stalled" if k == "stall" else "asleep", len(es),
                                                duration(sum(e.seconds for e in es))), es[0].alarming))
        else:
            lines.append(("%s ×%d" % (es[-1].text, len(es)), es[0].alarming))
    info["events"], info["more_events"] = lines[:max_ev], max(len(lines) - max_ev, 0)
    res = [b for b in blocks if b["res"]["requested"] <= t1 and b["end"] >= t0]
    info["reserved"] = []
    for b in res[:max_res]:
        r = b["res"]
        queued = (r["granted"] if r.get("granted") is not None else float("inf")) > tc
        info["reserved"].append(("%.1f GB " % gb_at(r, min(max(tc, r["requested"]), b["end"])) + r["purpose"] +
                                 (" (queued)" if queued else ""), res_color(r["purpose"])))
    info["more_reserved"] = max(len(res) - max_res, 0)
    return info
