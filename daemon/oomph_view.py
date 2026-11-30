"""The dashboard of `oomph top`, drawn into a grid of cells (roadmap 04-tui, step T0).

Pure: no I/O, no clock, no terminal. `render(model, width, height, caps, ui)` returns a Frame;
the Frame prints itself as plain text, as ANSI escape sequences, or in the golden format the
self-test compares. oomph_top.py reads the files and builds the model.

Three layers (VIEW-1): oomph_term, the terminal (themes, capabilities, safe text, the Frame, the writer);
oomph_ports, what the app has too (the chart maths, the reservations' rules and words, the tiles and the view
block), held to the app's numbers by the vector files (tools/chartvectors.py, linuxvectors.py); and this module, the
drawing, the overlays and the keys, tested by the golden frames. The other two's names are this module's too.

Standard library only, Python 3.9.
"""
import bisect
import collections
import math
import re
import time
import unicodedata
import zlib

from oomph_term import (  # noqa: E402,F401  (VIEW-1: the terminal layer; its names are this module's too)
    AGENT16_DIM, AGENT256, ASCII_WORDS, BOLD, CP437_WORDS, Caps, DIM, FULL, Frame, GLYPHS, HOLES, KEEP, MOD_CODE,
    ON_PAINT, PICK256, PLACEHOLDER, RES_ROLES, REV, ROLE16, ROLE_CODE, SERIES, THEMES, UL, VARIATION, WIDE2, _CLASS,
    _CUBE, _INDEX, _PAINT, _blend, _classify, _hex, _in, _muted, _rgb, _xterm, cells_of, diff_ansi, fit,
    lint_pairing, nearest256, paint, resolve, tw)
from oomph_ports import (  # noqa: E402,F401  (VIEW-1: the ports, the parity surface)
    AGENT_ROLES, AGENT_SLOTS, DAYS, GAP_S, HOVER_SERIES, KEEP_DAYS, MIN_AGE, NET_MIXED, NET_PARTS, NET_QUOTA_X,
    NET_STALE_X, RESOURCES, RES_WORD, SERIES_WORDS, SPANS, STALL_WARN, STRIP_TOPS, VIEW_TILE, _amt, _and, _between,
    _busiest, _fig, _gb, _lt, _merged, _norm, _queue_key, _s, _since, _totals, _waiting_ids, agent_index, amount_at,
    amount_segs, amounts_text, amt_g, axis_start, band_top, calm_bands, caption_text, cores_words, day_label,
    duration, find_gaps, flag_text, gb_at, gpu_amounts, hhmm, holds, hover_info, linux_group, linux_memory,
    linux_tiles, mapper, mbps, merge_reservations, mid_fit, mirror_gaps, multires, net_amounts, net_names_top,
    net_num, net_pools, net_rate, net_scale, net_stale, net_tile, net_top, num_or_none, ordered_res, other_text,
    res_agg, res_color, res_color_index, res_vector, rv_split, selection_apply, selection_shown, series_words,
    short_duration, stack_reservations, stall_pct, status_text, strip_top, tile_pool, tiles, time_at, use_figure,
    view_block, waited_resource, worst)
from oomph_records import QUEUE_STALE_S, MERGE_KEEP, merge_history, key as _key  # noqa: F401  (VIEW-7: oomph's own)

LEVELS = (604800, 86400, 21600, 3600, 900, 300, 60)   # grid levels, coarse first (TimeAxis.levels)
Y_TOPS = (4, 5, 6, 8, 10, 12, 14, 16, 20, 24, 28, 32, 36, 40, 48, 56, 64, 72, 80, 96, 112, 128, 144, 160, 192, 224,
          256, 320, 384, 448, 512, 640, 768, 1024, 1536, 2048)
SPAN_ORDER = ("inf", "24h", "6h", "1h")
RIGHT_W = 48             # the second column of the wide layout


# ------------------------------------------------------------------ themes and the colour rule
for _t in PICK256.values():
    _t.update(AGENT256)


# ------------------------------------------------------------------ text that cannot hurt


# ------------------------------------------------------------------ the frame


# ------------------------------------------------------------------ chart maths: ports of the app's


RES_POINT = ("cpu", "sys", "gpu", "gmem", "disk", "nd", "nu")   # a point's other resources (oomph_top.res_point)


def net_key(nb):
    """A sample's network as a 7-bit mark, 1-127 (0: none named; Point.netKey): enough to tell that the last samples
    were not all on one network (the stale hint, 12.8), at the cost of a byte per sample. Two networks share a mark
    one time in 127: the hint may then read a sample of the network before, as it did without the mark."""
    k = nb.get("network") if isinstance(nb, dict) else None
    return 1 + zlib.crc32(k[:200].encode("utf-8", "replace")) % 127 if isinstance(k, str) and k else 0


def net_point(s):
    """(down, up, from flows, network mark) of a sample, as oomph top's points carry them: one of the `recent` that
    view_block's stale hint reads (the logger keeps its last three). None without a net block."""
    nb = s.get("net") if isinstance(s, dict) and isinstance(s.get("net"), dict) else None
    if nb is None:
        return None
    return (net_rate(nb, "down_mbps"), net_rate(nb, "up_mbps"), nb.get("src") == "flows", net_key(nb))


def res_role(model, r):
    """A reservation's colour: its agent's (D11, 02 §3.8)."""
    i = r.get("agent", -1)
    return AGENT_ROLES[i] if isinstance(i, int) and 0 <= i < len(AGENT_ROLES) else "gx"


# ------------------------------------------------------------------ a reservation's resources (B3, T4b: 02 §3.4.5, §3.4.6)
BAND_RES = ("memory", "cpu", "disk", "net")     # what agents reserve, in tile order (the GPU from 1.14; the network 1.15)


def bands(res, shown, focus, pool=None):
    """The strip's bands (02 §3.4.5, §3.7.6; Reservation.bands): of the resources shown, those with a reservation in
    the 14 days kept (a slow fact: the strip changes height when a resource is reserved for the first time, and 14
    days after the last), the focus's first (the tall one), then the others in tile order. The Disk band is the
    tile's pool's."""
    have = [k for k in BAND_RES if k in shown and any(holds(r, k, pool, band=True) for r in res)]
    return ([focus] if focus in have else []) + [k for k in have if k != focus]


# ------------------------------------------------------------------ chart maths: the terminal's own
def view_cache(model, name, default=None):
    """The model's frame-to-frame cache `name` (VIEW-1: module state before; the module draws and keeps nothing):
    oomph top's Feed hands one dict in its models (`view_cache`), so a machine's frames share it; a model without
    one (a test, --once) draws everything afresh into a cache of its own."""
    c = model.get("view_cache")
    if not isinstance(c, dict):
        return default() if default else {}
    if name not in c:
        c[name] = default() if default else {}
    return c[name]




def time_geometry(model, span, W):
    """The mapper and the columns of a plot `W` columns wide over the span (VIEW-3: the plot, the resource and network
    plots and the sparks each worked them out again, columns() walking every point): (f, finv, cols). Kept for the
    model's own lists (the very objects, at the same points version and clock), so a frame's plots share one pass and
    a reload or a later frame never meets a stale one. A model without a points version is not kept."""
    now = model["now"]
    first = model.get("first") or (model["pts"][0]["t"] if model["pts"] else now)
    pts, gaps, missing = model["pts"], model["gaps"], model.get("missing") or ()
    key = (W, now, first, span, model.get("pts_v"))
    geo = view_cache(model, "geo")   # (W, now, first, span, pts_v) -> (pts, gaps, missing, (f, finv, cols))
    hit = geo.get(key) if model.get("pts_v") is not None else None
    if hit and hit[0] is pts and hit[1] is gaps and hit[2] is missing:
        return hit[3]
    f, finv = mapper(now, first, SPANS[span])
    out = (f, finv, columns(pts, gaps, f, finv, W, now, first, missing))
    if model.get("pts_v") is not None:
        if len(geo) >= 16:
            geo.clear()
        geo[key] = (pts, gaps, missing, out)
    return out


def columns(pts, gaps, f, finv, W, now, first=None, missing=()):
    """One entry per screen column: ('data', point) | ('gap', None) | ('miss', kind) (another
    machine's stretch not received, 01's coverage) | ('none', None) (before history). A column
    between two samples less than a gap apart repeats its nearer neighbour."""
    buckets = [[] for _ in range(W)]
    for p in pts:
        x = f(p["t"])
        if x < 0:
            continue
        buckets[min(W - 1, int(x * W))].append(p)
    cols = []
    if first is None:
        first = pts[0]["t"] if pts else now
    for c in range(W):
        if buckets[c]:
            cols.append(("data", worst(buckets[c])))
            continue
        ta, tb = finv(c / float(W)), finv((c + 1) / float(W))
        if c == W - 1:
            tb = now
        miss = [k for m0, m1, k in missing if m0 < tb and m1 > ta]
        if tb <= first:
            cols.append(("none", None))
        elif miss:
            cols.append(("miss", miss[-1]))
        elif any(g0 < tb and g1 > ta for g0, g1 in gaps):
            cols.append(("gap", None))
        else:
            cols.append(("hold", None))
    for c in range(W):
        if cols[c][0] == "hold":
            near = None
            for d in range(1, W):
                for k in (c - d, c + d):
                    if 0 <= k < W and cols[k][0] == "data":
                        near = cols[k][1]
                        break
                if near:
                    break
            cols[c] = ("data", near) if near else ("none", None)
    return cols


def day_hhmm(t):
    return "%s %s" % (day_label(t), hhmm(t))


def axis_labels(f, W, now, log=False):
    """Labels on clock-aligned grid lines, coarsest level first, none closer than 7 cells. On the log
    axis the right edge is always labelled 'now'."""
    tz = _lt(now).tm_gmtoff
    min_gap, min_spacing = max(7.0, 0.102 * W), 0.044 * W
    out = [(1.0, "now")] if log else []
    for unit in LEVELS:
        off = 4 * 86400 if unit == 604800 else 0   # weeks start on Monday
        t = math.floor((now + tz - off) / unit) * unit - tz + off
        for _ in range(400):
            x = f(t)
            if x < 0 or (x - f(t - unit)) * W < min_spacing:
                break
            if 0.03 <= x <= (1.0 if log else 0.95) and all(abs(o[0] - x) * W >= min_gap for o in out):
                out.append((x, day_label(t) if unit >= 86400 else hhmm(t)))
            t -= unit
    return sorted(out)


def nice_top(v, steps=Y_TOPS):
    """The y axis tops out at the first of these that holds v: at most a fifth of the height is
    headroom (16 GB → 20, 36 → 40, 64 → 72)."""
    return next((s for s in steps if s >= v), v)


def y_top(ram, cols, hold=None, left=None, now=0):
    """The first round value that holds 1.1 x RAM and 1.02 x the highest stack in view. It steps up at
    once and down only when the peak that raised it has left the view: `hold` is (top, time of that
    peak), kept by the caller between frames (--once has none). Returns (top, new hold)."""
    best_t, peak = None, 0.0
    for st, p in cols:
        if st == "data":
            v = p["wired"] + p["app"] + p["comp"] + p["swap"]
            if v > peak:
                peak, best_t = v, p["t"]
    top = nice_top(max((ram or 0) * 1.1, peak * 1.02, 1.0))
    if hold and hold[0] > top and (left is None or hold[1] >= left):
        return hold[0], hold
    return top, (top, best_t if best_t is not None else now)


def stack_cells(segs, H, eighths, empty_bg=None):
    """segs: [(lo, hi, role)] in levels (8 per row), bottom to top, contiguous from 0. Returns H cells
    bottom-up as (char, fg, bg): at most two colours per cell, the lower part the glyph's foreground,
    the part above it the cell's background."""
    out = []
    for r in range(H):
        a, b = 8 * r, 8 * r + 8
        occ = []
        for lo, hi, col in segs:
            lo_, hi_ = max(lo, a), min(hi, b)
            if hi_ > lo_:
                occ.append([hi_ - lo_, lo_, col])
        filled = sum(o[0] for o in occ)
        if not occ:
            out.append((" ", None, empty_bg))
            continue
        if filled < 8:
            occ.append([8 - filled, a + filled, None])
        if len(occ) == 1:
            out.append((eighths[8], occ[0][2], None))
            continue
        lower, upper = sorted(sorted(occ, key=lambda o: -o[0])[:2], key=lambda o: o[1])
        if lower[2] is None:
            out.append((" ", None, empty_bg))
            continue
        n = max(1, min(7, int(round(8.0 * lower[0] / (lower[0] + upper[0])))))
        out.append((eighths[n], lower[2], upper[2] if upper[2] is not None else empty_bg))
    return out


def stack_cells_whole(segs, H):
    """--glyphs cells (and no colour): no partial block anywhere. A cell at least half full takes the
    series that owns most of it, the others stay empty: half-row accuracy, nothing for a font to get
    wrong. Returns (char FULL or ' ', owner role or None) per row, bottom-up."""
    out = []
    for r in range(H):
        a, b = 8 * r, 8 * r + 8
        best, col, filled = 0, None, 0
        for lo, hi, c in segs:
            n = min(hi, b) - max(lo, a)
            if n > 0:
                filled += n
                if n > best:
                    best, col = n, c
        out.append((FULL, col) if filled >= 4 else (" ", None))
    return out


# ------------------------------------------------------------------ the row plan
def plan(W, H, has_res=True, has_inc=True, mline=False, spark=0):
    """Where everything goes: a function of the terminal's size and of two slow facts (a reservation
    in the last 14 days; an incident on record), never of how many there are right now, so the plot
    keeps its rectangle when an agent is granted memory or an incident opens. With several machines
    (`mline`) row 1 is the machine line (04 §3.7). With the resources on, `spark` other shown resources
    get a row each under the plot, taken from it, from 30 rows of height (04 §3.14); never below."""
    sp = spark if H >= 30 else 0
    y0 = 2 if mline else 1
    wide = W >= 120                                   # two columns from 120 columns, whatever the height
    lw = W - RIGHT_W if wide else W
    stats = 0 if wide else (2 if H >= 16 else 1)
    S = R = Inc = 0
    bh = H - 1 - y0 - stats
    tier = (2, 4, 2) if bh < 30 else (3, 6, 4) if bh < 36 else (3, 8, 6) if bh < 44 else (4, 8, 6)
    if has_res:
        S, R = tier[0], tier[1]
    if has_inc:
        Inc = tier[2]

    def plot_h():
        return (H - 1 - y0 - stats) - 3 - ((1 + S + R) if (S or R) else 0) - ((1 + Inc) if Inc else 0) - sp
    while plot_h() < 5 and Inc:
        Inc -= 1
    while plot_h() < 5 and R:
        R -= 1
    if plot_h() < 5 and S > 1:
        S = 1
    if plot_h() < 4 and S:
        S = 0
    if plot_h() < 4 and stats == 2:
        stats = 1
    if plot_h() < 4 and stats == 1 and mline:          # 40 x 10 with the machine line: the readings go
        stats = 0
    p = dict(W=W, H=H, wide=wide, lw=lw, stats_y=y0, stats=stats, S=S, R=R, I=Inc, mline=mline)
    y = y0 + stats
    p["box_y"] = y
    p["plot_x"], p["plot_y"], p["plot_w"], p["plot_h"] = 1, y + 1, lw - 7, plot_h()
    y += 1 + plot_h()
    p["spark_y"], p["spark_n"] = y, sp
    y += sp
    p["axis_y"] = y
    y += 1
    p["cap_y"] = p["strip_y"] = p["list_y"] = p["inc_cap_y"] = p["inc_y"] = None
    if S or R:
        p["cap_y"], p["strip_y"], p["list_y"] = y, y + 1, y + 1 + S
        y += 1 + S + R
    if Inc:
        p["inc_cap_y"], p["inc_y"] = y, y + 1
        y += 1 + Inc
    p["bottom_y"] = y
    p["right"] = (lw, y0, RIGHT_W, H - 1 - y0) if wide else None
    return p


def res_columns(w):
    """(width of the purpose, column of the project) of a reservation row, from the width alone: a
    reservation that comes or goes never pushes the projects sideways."""
    pw = max(10, min(28, (w - 34) // 2))
    return pw, 11 + pw + 2


# ------------------------------------------------------------------ small words
def left_of(sec):
    sec = int(max(sec, 0))
    if sec >= 3600:
        return "%dh%02d" % (sec // 3600, sec % 3600 // 60)
    return "%dm" % round(sec / 60.0) if sec >= 60 else "%ds" % sec


def ago(sec):
    sec = int(max(sec, 0))
    if sec < 90:
        return "%d s" % sec
    if sec < 5400:
        return "%d min" % round(sec / 60.0)
    return "%d h %02d min" % (sec // 3600, sec % 3600 // 60)


def gfmt(v):
    """Gigabytes in a label: whole when within 0.05 of a whole number, rounded to it (VIEW-9: 5.97 read "5G")."""
    return "%dG" % int(round(v)) if abs(v - round(v)) < 0.05 else "%.1fG" % v


# ------------------------------------------------------------------ row 0 and the readings
def capsule(model):
    """(text, role): the verdict's words (capsule_rv)."""
    return capsule_rv(model)


# ------------------------------------------------------------------ four resources (M6–M8 and T4a: 02 §3.7, §3.8)
RES_WORDS = {"memory": "Memory", "cpu": "CPU", "gpu": "GPU", "disk": "Disk", "net": "Network"}
RES_SHORT = {"memory": "Mem", "cpu": "CPU", "gpu": "GPU", "disk": "Disk", "net": "Net"}   # a small row's gutter
# w for the network: n is the next machine (04 §3.10; NET 12.16)
RES_KEYS = {"m": "memory", "c": "cpu", "g": "gpu", "d": "disk", "w": "net"}
# blue, teal, violet, magenta (02 §3.4); the network navy (light) and steel blue (dark), chosen with the dataviz
# validator in N4 against the four, the six agent colours, red, amber and the memory chart's grey and orange
RES_HUE = {"memory": "app", "cpu": "r0", "gpu": "r1", "disk": "r2", "net": "r7"}


def available(s):
    """The resources a sample's machine shows tiles for: every one, except a GPU the logger looked for
    and found none of (`gpu: []`, a VM), and the network where the logger reports none (before 1.15: four tiles,
    NET 12.15). A logger older than 1.9.1 has no `cpu` or `gpu`: those tiles stay and say "–" (02 §3.7.10)."""
    net = isinstance(s, dict) and isinstance(s.get("net"), dict)
    return [r for r in RESOURCES if not (r == "gpu" and isinstance(s, dict) and s.get("gpu") == []) and
            (r != "net" or net)]


def fit_mid(text, n, g=None):
    """fit() that keeps the start and the end and gives way in the middle (02 §3.4.6: purposes of one project
    differ at the end, "harbor playwright…mium) shard 12"); never splits a two-cell character. Under 8 cells, or
    for a text longer than the 200 characters a purpose is cut to, it is fit()."""
    cells = cells_of(text[:400])
    if len(cells) <= n or n < 8 or len(text) > 400:
        return fit(text, n, g)
    a = n // 2
    head, tail = cells[:a], cells[len(cells) - (n - 1 - a):]
    if head and len(cells) > a and cells[a] == "":         # the cut fell inside a pair
        head[-1] = " "
    if tail and tail[0] == "":
        tail[0] = " "
    return "".join(head) + (g or GLYPHS["unicode"])["ell"][:1] + "".join(tail)


# ------------------------------------------------------------------ the network (NET N4, 1.15: 12.15, 12.16)


def capsule_rv(model):
    """(text, role) of the capsule with the resources on: oomph's verdict in two words (02 §3.4.9,
    §15.13: "Memory tight", "Disk critical"), "No readings" while the logger says nothing."""
    cap = model.get("capsule")
    if not model.get("cur") or model.get("logger") == "silent" or not cap:
        return "No readings", "faint"
    return cap["text"], ("ok", "warn", "crit")[max(0, min(2, cap.get("level", 0)))]


def tab_bar(fr, model, caps, g):
    """Row 0 for one machine: the name, this machine's host name, free memory, the capsule, the clock.
    What gives way when columns are short: the name, then the clock, then the free memory. A long
    host name is cut first, to no less than 12 cells, so it never pushes the others out of a wide row."""
    W, mono = fr.w, caps.color == "none"
    fr.fill(0, 0, W, 1, " ", None, "bar")
    cap_text, cap_role = capsule(model)
    cap_w = len(cap_text) + 2
    cur = model.get("cur")
    free = "%.1fG %s" % (cur["free"], free_word(cur)) if cur and model.get("logger") != "silent" else None
    host = model.get("host") or "this Mac"
    room = W - 1 - 1 - cap_w - 1 - 3
    rest = (len(model.get("brand") or "") + 1) + 6 + (len(free) + 2 if free else 0)
    label = fit(host, max(4, min(room, max(12, room - rest))), g)
    left = [(" " + label + " ", "selfg", "sel", BOLD | (REV if mono else 0))]
    used = 1 + 1 + cap_w + 1 + sum(tw(s[0]) for s in left)
    fre = bool(free) and used + len(free) + 2 <= W
    used += len(free) + 2 if fre else 0
    clk = used + 6 <= W
    used += 6 if clk else 0
    brand = model.get("brand") or ""      # oomph.BRAND, from the loader
    wm = bool(brand) and used + len(brand) + 1 <= W
    x = 1
    if wm:
        x = fr.put(x, 0, brand, "fg", "bar", BOLD) + 1
    for text, fg, bg, fl in left:
        x = fr.put(x, 0, text, fg, bg, fl)
    xr = W - 2
    if clk:
        clock = hhmm(model["now"])
        fr.rput(xr, 0, clock, "dim", "bar")
        xr -= len(clock) + 1
    if mono:
        fr.rput(xr, 0, "[" + cap_text + "]", "fg", "bar", BOLD)
    elif caps.color == "16" and cap_role == "faint":    # no grey among the eight base colours: brackets
        fr.rput(xr, 0, "[" + cap_text + "]", "dim", "bar", BOLD)
    elif cap_role == "faint":                           # a grey fill, the words in the primary colour
        fr.rput(xr, 0, " " + cap_text + " ", "selfg", "sel", BOLD)
    else:
        fr.rput(xr, 0, " " + cap_text + " ", "onblock", cap_role, BOLD)
    xr -= cap_w + 1
    if fre:
        fr.rput(xr, 0, free, "dim", "bar")


# ------------------------------------------------------------------ machines (04 §3.7: 01 revision 3, in cells)
# A tab (model["tabs"], built by oomph_top from machines.json and each mirror's files): mid ("local" for this
# machine), local, label, addr, transport, status (the mirror's status.json), pid_alive (its engine exists),
# cur (pressure, t, silent, incident, free of its current.json), known (where its coverage ends, the machine's
# clock), synced (sync.json's), opened (when this run opened it, and whether its link was live then), version,
# system. model["wall"] is this computer's clock (status.json's times are), model["now"] the selected machine's.
BRAND = None                # oomph.BRAND, set by oomph_top (this module reads no settings of its own)
MAX_TABS = 12               # other machines as tabs, after this one (01's limit, the engine's MAX_MACHINES)
MARK_ROLE = {"ok": "ok", "warn": "warn", "crit": "crit", "silent": "faint", "busy": "accent", "off": "faint",
             "att": "warntx"}
ATTENTION_WORDS = {"identity_changed": ("Key changed", "Its key changed"), "revoked": ("Access revoked", "Access revoked"),
                   "incompatible": ("Too old", "Its version can't talk to this one"),
                   "ssh": ("SSH can't sign in", "SSH can't sign in"),
                   "refused": ("Sharing is off there", None), "turned_away": ("Sharing is off there", None)}
MISSING_WORDS = {"not_connected": "not connected", "not_received": "not received", "gone": "no longer available",
                 "fetching": "fetching history"}
LIVE_FRESH_S = 10.0         # a status.json older than this is not live, whatever it says (01 §4.4)


def _f(x):
    """A finite number or None (an int too big for a float is none)."""
    if isinstance(x, bool) or not isinstance(x, (int, float)):
        return None
    try:
        return x if math.isfinite(x) else None
    except OverflowError:
        return None


def _t(x):
    """A moment from a file (status.json, a mirror) or None: oomph's range, so that localtime can tell it."""
    x = _f(x)
    return x if x is not None and 0 <= x <= 1e11 else None


def when(t, now):
    """A moment in the words of the machine line: 10:15, yesterday 18:40, Mon 9 Nov 17:02."""
    a, b = _lt(t), _lt(now)
    if a[:3] == b[:3]:
        return hhmm(t)
    if _lt(now - 86400)[:3] == a[:3]:
        return "yesterday " + hhmm(t)
    return "%s %d %s %s" % (DAYS[a.tm_wday], a.tm_mday, MONTHS[a.tm_mon - 1], hhmm(t))


MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def link_view(t, wall, engine="on"):
    """One tab's link as 04 §3.7's tables tell it (01 §3.2–§3.6). A dict: live (what claims to be
    now is now), stale (it is greyed), phase (the opening: grace, connecting or None), mark (a key
    of the glyphs' marks), dim (the last mark, during a grace), badge (an incident open there, the
    link up), capsule (text, role), cause (the table's row), retry (r can help), attention (enter
    explains). Pure: `wall` is this computer's clock, `engine` "on", or why nobody syncs."""
    cur = t.get("cur") or None
    p = (cur or {}).get("pressure") or "Normal"
    pmark = {"Warning": "warn", "Critical": "crit"}.get(p, "ok")
    pcap = (p, {"Warning": "warn", "Critical": "crit"}.get(p, "ok"))
    silent = cur is None or bool(cur.get("silent"))
    v = dict(live=False, stale=True, phase=None, mark="off", dim=False, badge=False, retry=False, attention=False,
             capsule=("Not connected", "faint"), cause="offline")
    if t.get("local"):
        v.update(live=True, stale=False, mark="silent" if silent else pmark, badge=bool(cur and cur.get("incident")),
                 capsule=("No readings", "faint") if silent else pcap, cause="local")
        return v
    st = t.get("status") if isinstance(t.get("status"), dict) else {}
    state, err = (x if isinstance(x, str) else None for x in (st.get("state"), st.get("error")))
    upd = _t(st.get("updated"))
    if state in ("live", "catching_up") and upd is not None and wall - upd < LIVE_FRESH_S and t.get("pid_alive"):
        v.update(live=True, stale=False, badge=bool(cur and cur.get("incident")))
        if state == "catching_up":
            v.update(mark="busy", capsule=pcap, cause="catching_up")
        elif silent:
            v.update(mark="silent", capsule=("No readings", "faint"), cause="silent")
        else:
            v.update(mark=pmark, capsule=pcap, cause="live")
        return v
    if engine != "on":
        v.update(capsule=("Not syncing", "faint"), cause="not_syncing")
        return v
    if state == "needs_attention" or (state == "offline" and err in ("refused", "turned_away")):
        v.update(mark="att", capsule=(ATTENTION_WORDS.get(err, ("Needs attention",))[0], "warntx"),
                 cause=err if err in ATTENTION_WORDS else "attention", attention=True,
                 retry=err in ("ssh", "refused", "turned_away"))
        return v
    if state == "offline" and err == "local_network_denied":
        v.update(capsule=("Blocked by macOS", "faint"), cause="blocked", attention=True, retry=True)
        return v
    if state == "pairing":
        v.update(mark="busy", capsule=("Pairing…", "faint"), cause="pairing")
        return v
    at, was_live = t.get("opened") or (None, False)
    if was_live and at is not None and state != "offline":
        ssh = (st.get("transport") or t.get("transport")) == "ssh"
        lo, hi = (1.5, 6.0) if ssh else (0.8, 3.0)
        age = wall - at
        if age < min(hi, max(lo, 2 * (_f(st.get("connect_ms")) or 0) / 1000.0)):
            v.update(phase="grace", stale=False, dim=True, mark="silent" if silent else pmark,
                     capsule=("No readings", "faint") if silent else pcap, cause="grace")
            return v
        if age < (20.0 if ssh else 8.0):
            v.update(phase="connecting", mark="busy", capsule=("Connecting…", "faint"), cause="connecting")
            return v
    if state == "connecting":
        v.update(mark="busy", capsule=("Connecting…", "faint"), cause="connecting")
        return v
    v["retry"] = True               # offline (no answer, not found, not oomph, busy), or idle: not connected
    return v


def machine_sentence(t, v, model):
    """The machine line's sentence (01 §3.5's words, 04 §3.7's table)."""
    now, wall = model["now"], model.get("wall", model["now"])
    st = t.get("status") if isinstance(t.get("status"), dict) else {}
    cur = t.get("cur") or {}
    last = "last data " + (when(t["known"], now) if _t(t.get("known")) else "never")
    c = v["cause"]
    if c == "local":
        lg = model.get("logger") if model.get("tab_mid", "local") == "local" else None
        words = ("Logging every %d s" % (cur.get("interval") or 30)) if not cur.get("silent") else \
            "Logger not reporting since %s" % hhmm(cur["t"]) if _t(cur.get("t")) else "Logging is off"
        if lg == "off":
            words = "Logging is off"
        return "this machine %s %s" % (MIDDOT, words)
    if c in ("live", "grace"):
        s = "Logging every %d s" % (cur.get("interval") or 30)
        off = _f((t.get("sync") or {}).get("offset_s"))
        if off is not None and abs(off) > 30:
            s += " %s clock %s %s" % (MIDDOT, ago(abs(off)), "ahead" if off > 0 else "behind")
        return s
    if c == "catching_up":
        synced = (t.get("sync") or {}).get("synced")
        if isinstance(synced, dict) and not all(synced.get(k) for k in ("ledger", "incidents")):
            return "Fetching history…"
        return "Catching up: fetching missed history…"
    if c == "silent":
        return "Connected, but its logger stopped at %s" % (when(cur["t"], now) if _t(cur.get("t")) else "?")
    if c == "pairing":
        return "Pairing…"
    if c == "connecting":
        s = last[0].upper() + last[1:]
    elif c == "not_syncing":
        s = "Not syncing (%s) %s %s" % ("running as root" if model.get("engine") == "root" else "--no-connect", MIDDOT, last)
    elif c == "blocked":
        s = last[0].upper() + last[1:]
    elif v["attention"] and ATTENTION_WORDS.get(c, (None, None))[1]:
        s = "%s %s %s" % (ATTENTION_WORDS[c][1], MIDDOT, last)
    elif v["attention"]:
        s = last[0].upper() + last[1:]
    else:
        lc = _t(st.get("last_contact")) or _t(t.get("known"))
        s = "No answer since %s" % when(lc, wall) if lc else "No answer yet"
        nt = _t(st.get("next_try"))
        if st.get("state") == "offline" and nt is not None and nt - wall >= 0.5:
            s += " %s next try in %d s" % (MIDDOT, round(nt - wall))
    p = cur.get("pressure")
    if p in ("Warning", "Critical"):
        s += " %s pressure was %s" % (MIDDOT, p.lower())
    return s


MIDDOT = "·"


def state_words(t, v):
    """The machine list's last column: the state in words."""
    c = v["cause"]
    if c == "local" and v["mark"] == "silent":
        return "no readings"
    if c in ("live", "grace", "local"):
        p = (t.get("cur") or {}).get("pressure")
        w = "memory %s" % p.lower() if p in ("Warning", "Critical") else "connected"
        return w + (" %s incident" % MIDDOT if v["badge"] else "")
    return {"silent": "connected, no readings", "catching_up": "catching up", "connecting": "connecting",
            "pairing": "pairing", "not_syncing": "not syncing", "blocked": "blocked by macOS",
            "refused": "sharing is off there", "turned_away": "sharing is off there"}.get(c) or \
        ("needs attention: %s" % ATTENTION_WORDS[c][0].lower() if c in ATTENTION_WORDS else
         "needs attention" if v["attention"] else "not connected")


def tab_views(model):
    """link_view of every tab, once per frame."""
    if "views" not in model:
        model["views"] = [link_view(t, model.get("wall", model["now"]), model.get("engine", "on"))
                          for t in model["tabs"]]
    return model["views"]


def several(model):
    return len(model.get("tabs") or ()) > 1


def _urgent(hidden, g):
    """What a counter shows of the machines it hides, in the order of the app's » (01 §3.2)."""
    if any(v["mark"] == "att" for v in hidden):
        return g["marks"]["att"], "warntx"
    if any(v["badge"] or (v["live"] and v["mark"] == "crit") for v in hidden):
        return "!", "crit"
    if any(v["mark"] == "off" for v in hidden):
        return g["marks"]["off"], "faint"
    return "", None


def tab_plan(model, W, g):
    """The tab bar's ladder (04 §3.7, "When columns are short"): which tabs show how, and what of the
    name, the clock and the free memory fits. Returns (items, extras): items are ("tab", i, label
    width or None for number and mark) and ("more", side, count, glyph, role); extras a subset of
    {"free", "clock", "brand"}. The selected tab with its label and ×, the + and the capsule are
    always there, down to 40 columns."""
    tabs, sel = model["tabs"], model.get("sel", 0)
    views = tab_views(model)
    n = len(tabs)
    plus_w = 3
    cap_w = len(views[sel]["capsule"][0]) + 2 if not tabs[sel].get("local") else len(capsule(model)[0]) + 2
    fixed = 1 + plus_w + 2 + cap_w + 1

    def tab_w(i, lw):
        t, v = tabs[i], views[i]
        num = len(str(i + 1))
        badge = 1 if v["badge"] and i != sel else 0
        close = 2 if i == sel and not t.get("local") else 0
        if lw is None:
            return num + 1 + badge
        return num + 1 + tw(fit(t.get("label") or "?", lw, g)) + (2 + badge if n > 1 else 0) + close

    def width(items):
        w = 0
        for it in items:
            if it[0] == "tab":
                w += tab_w(it[1], it[2])
            else:
                w += 2 + len(str(it[2])) + len(it[3])
        return w + 2 * (len(items) - 1)
    chosen = None
    for lw in (16, 6, 5, 4):
        items = [("tab", i, lw) for i in range(n)]
        if fixed + width(items) <= W:
            chosen = items
            break
    if chosen is None:
        for lw in (6, 5, 4):
            items = [("tab", i, lw if i == sel else None) for i in range(n)]
            if fixed + width(items) <= W:
                chosen = items
                break
    if chosen is None:
        for slw in (6, 5, 4, 3, 2):
            lo = hi = sel
            while True:
                grew = False
                for side in ("r", "l"):
                    a, b = (lo, hi + 1) if side == "r" else (lo - 1, hi)
                    if a < 0 or b >= n:
                        continue
                    if fixed + width(_window(views, a, b, sel, slw, n, g)) <= W:
                        lo, hi, grew = a, b, True
                if not grew:
                    break
            items = _window(views, lo, hi, sel, slw, n, g)
            if fixed + width(items) <= W or slw == 2:
                chosen = items
                break
    room = W - fixed - width(chosen)
    extras = set()
    cur = model.get("cur")
    free = "%.1fG %s" % (cur["free"], free_word(cur)) if cur and model.get("logger") != "silent" and not model.get("stale") else None
    for name, need in (("free", len(free) + 2 if free else None), ("clock", 6), ("brand", len(model.get("brand") or "") + 2)):
        if need is not None and need <= room and (name != "brand" or model.get("brand")):
            extras.add(name)
            room -= need
    return chosen, extras, free


def _window(views, lo, hi, sel, slw, n, g):
    items = []
    if lo > 0:
        items.append(("more", "l", lo) + _urgent(views[:lo], g))
    items += [("tab", i, slw if i == sel else None) for i in range(lo, hi + 1)]
    if hi < n - 1:
        items.append(("more", "r", n - 1 - hi) + _urgent(views[hi + 1:], g))
    return items


def draw_capsule(fr, xr, text, role, caps, dim=False):
    """The capsule at row 0, right-aligned at xr; returns the column left of it."""
    if caps.color == "none":
        fr.rput(xr, 0, "[" + text + "]", "fg", "bar", BOLD)
    elif caps.color == "16" and role == "faint":        # no grey among the eight base colours: brackets
        fr.rput(xr, 0, "[" + text + "]", "dim", "bar", BOLD)
    elif role == "faint":                               # a grey fill, the words in the primary colour
        fr.rput(xr, 0, " " + text + " ", "selfg", "sel", BOLD)
    else:
        fr.rput(xr, 0, " " + text + " ", "onblock", role, BOLD)
    if dim:
        fr.restyle(xr - tw(text) - 1, 0, tw(text) + 2, 1, "off")
    return xr - tw(text) - 2


def machine_tabs(fr, model, caps, g):
    """Row 0 with machines (04 §3.7): the name, a tab per machine (number, label, mark, badge; the
    selected one bold on the selection colour, with × on another machine's), the +, the selected
    machine's capsule, the clock."""
    W, mono = fr.w, caps.color == "none"
    tabs, sel = model["tabs"], model.get("sel", 0)
    views = tab_views(model)
    fr.fill(0, 0, W, 1, " ", None, "bar")
    items, extras, free = tab_plan(model, W, g)
    x = 1
    if "brand" in extras:
        x = fr.put(x, 0, model["brand"], "fg", "bar", BOLD) + 2
    hits = []
    for k, it in enumerate(items):
        if k:
            x += 2
        if it[0] == "more":
            _, side, count, glyph, role = it
            x0 = x
            if side == "l":
                x = fr.put(x, 0, "%s+%d" % (g["more_l"], count), "dim", "bar")
                x = fr.put(x, 0, glyph, None if mono else role, "bar", BOLD)
            else:
                x = fr.put(x, 0, glyph, None if mono else role, "bar", BOLD)
                x = fr.put(x, 0, "+%d%s" % (count, g["more_r"]), "dim", "bar")
            hits.append((x0, x, "more", side))
            continue
        i, lw = it[1], it[2]
        t, v = tabs[i], views[i]
        on = i == sel
        bg, fl = ("sel", BOLD | (REV if mono else 0)) if on else ("bar", 0)
        quiet = not on and not v["live"] and v["phase"] != "grace"
        red = not on and v["live"] and v["mark"] == "crit"
        name_role = "selfg" if on else "crit" if red else "dim" if quiet else "fg"
        x0 = x
        x = fr.put(x, 0, str(i + 1), name_role, bg, fl | (BOLD if red else 0))
        if lw is not None:
            x = fr.put(x + 1, 0, fit(t.get("label") or "?", lw, g), name_role, bg, fl | (BOLD if red else 0))
        if len(tabs) == 1:              # one machine: its name and the +; the capsule tells its pressure
            hits.append((x0, x, "tab", i))
            continue
        if lw is not None:
            if on:
                fr.put(x, 0, " ", None, bg)
            x += 1
        mark = g["marks"][v["mark"]]
        x = fr.put(x, 0, mark, None if mono else MARK_ROLE[v["mark"]], bg, (fl if on else 0) | (DIM if v["dim"] else 0))
        if v["badge"] and not on:
            x = fr.put(x, 0, "!", None if mono else "crit", bg, BOLD)
        if on and not t.get("local"):
            fr.put(x, 0, " ", None, bg)
            x = fr.put(x + 1, 0, g["close"], "selfg", bg, fl)
        hits.append((x0, x, "tab", i))
    x += 2
    hits.append((x, x + 1, "plus", None))
    fr.put(x, 0, "+", "fg", "bar", BOLD)
    xr = W - 2
    if "clock" in extras:
        clock = hhmm(model.get("wall", model["now"]))
        fr.rput(xr, 0, clock, "dim", "bar")
        xr -= len(clock) + 1
    v = views[sel]
    text, role = capsule(model) if tabs[sel].get("local") else v["capsule"]
    xr = draw_capsule(fr, xr, text, role, caps, v["dim"]) - 1
    if "free" in extras:
        fr.rput(xr, 0, free, "dim", "bar")
    fr.tab_hits = hits


def machine_line(fr, y, model, caps, g):
    """Row 1 with several machines: the selected one's mark, name and sentence; at the right its
    oomph and system ("oomph 1.10.0 · macOS 27.2"), the system giving way first, then all of it,
    never the sentence."""
    W, mono = fr.w, caps.color == "none"
    t = model["tabs"][model.get("sel", 0)]
    v = tab_views(model)[model.get("sel", 0)]
    sentence = machine_sentence(t, v, model)
    x = fr.put(1, y, g["marks"][v["mark"]], None if mono else MARK_ROLE[v["mark"]], None, DIM if v["dim"] else 0)
    x = fr.put(x + 1, y, fit(t.get("label") or "?", 24, g), "fg", None, BOLD)
    left = "%s %s" % (g["mid"], sentence)
    right_parts = [p for p in ("%s %s" % (model.get("brand") or "", t["version"]) if t.get("version") else None,
                               t.get("system")) if p]
    for k in (len(right_parts), 1, 0):
        right = (" %s " % g["mid"]).join(right_parts[:k])
        if not right or x + 1 + tw(left) + 2 + tw(right) <= W - 1:
            break
    else:
        right = ""
    fr.put(x + 1, y, fit(left, max(0, W - x - 2 - (tw(right) + 2 if right else 0)), g), "dim")
    if right:
        fr.rput(W - 2, y, right, "faint")


def free_word(cur):
    """What the header calls the memory left: "free" on a Mac, "avail" on Linux (03 §5.2: MemAvailable)."""
    return "avail" if (cur or {}).get("linux") is not None else "free"


# ------------------------------------------------------------------ the chart
LEGEND_ORDER = ("away", "no data", "incident")       # as drawn, left to right
LEGEND_YIELD = ("away", "incident", "no data")       # what gives way, first to last
LEGEND_ORDER_MISS = ("away", "no data", "not received", "incident")
LEGEND_YIELD_MISS = ("away", "incident", "no data", "not received")


def legend_items(g, caps, short, initials=False, words=SERIES_WORDS):
    mono = caps.color == "none"
    shade = dict(zip(SERIES, g["shades"]))
    names = [("Compr." if short and n == "Compressed" else n, role, shade[role] if mono else g["legend_sw"])
             for n, role in words]
    if initials:
        names = [(n[0], role, s) for n, role, s in names]
    plain_band = mono or caps.color == "16"
    extra = {"no data": ("no data", "hatch", g["hatch"]), "incident": ("incident", "incident", g["inc"]),
             "not received": ("not received", "faint", g["miss"]),
             "away": ("away", "dim" if not mono else "fg", g["awaydot"] if plain_band else g["legend_away"])}
    return names, extra


def draw_chart_head(fr, x, y, w, ui, caps, g, title=None, miss=False, values=None, words=SERIES_WORDS, away=True):
    """The top edge of the chart box: the span selector on the left (it never gives way; below room
    for all four only the selected one stays), the legend on the right (it shortens, then goes).
    `miss`: a stretch not received is in view, and the legend explains its dots (04 §3.3). `values`
    (the resources on): the focus's series with their live values instead (04 §3.14)."""
    mono = caps.color == "none"
    fr.hline(x, y, w, g, "line", g["tl"], g["tr"])
    cx = x + 2
    if title and w >= 100:
        cx = fr.put(cx, y, " %s " % title, "fg", None, BOLD) + 1
    labels = [(k, " %s " % (g["inf"] if k == "inf" else k)) for k in SPAN_ORDER]
    if cx + sum(len(lab) for _, lab in labels) > x + w - 2:
        labels = [(k, "%s%s%s" % (g["more_l"], lab.strip(), g["more_r"])) for k, lab in labels if k == ui["span"]]
    for key, lab in labels:
        if key == ui["span"]:
            cx = fr.put(cx, y, lab, "selfg", "sel", BOLD | (REV if mono else 0))
        else:
            cx = fr.put(cx, y, lab, "dim", None if mono else "trough")
    room = x + w - 2 - cx
    if values is not None:
        draw_values(fr, x + w - 2, y, room, values, caps, g)
        return
    chosen = None
    for short, drop, initials in ((False, 0, False), (True, 0, False), (True, 1, False), (True, 2, False),
                                  (True, 3, False), (True, 3, True)) + (((True, 4, True),) if miss else ()):
        names, extra = legend_items(g, caps, short, initials, words)
        order, yld = (LEGEND_ORDER_MISS, LEGEND_YIELD_MISS) if miss else (LEGEND_ORDER, LEGEND_YIELD)
        items = names + [extra[k] for k in order if k not in yld[:drop] and (away or k != "away")]
        need = sum(len(n) + 2 for n, _, _ in items) + 1
        if need <= room:
            chosen = (items, need)
            break
    if chosen is None:
        return
    items, need = chosen
    lx = x + w - 2 - need
    for name, role, sw in items:
        lx = fr.put(lx, y, " ", None, None)
        lx = fr.put(lx, y, sw, role if not mono else "fg", None)
        lx = fr.put(lx, y, name, "dim", None)
    fr.put(lx, y, " ", None, None)


def legend_values(model, focus):
    """The focus's series and their live values (02 §3.4.2, 04 §3.14): [(name, value, role)] and a unit."""
    cur, tiles = model.get("cur") or {}, model.get("tiles") or {}
    if focus == "memory":
        sw = "%.1f/%.0f" % (cur.get("swap", 0), cur.get("swap_total", 0)) if cur.get("swap") else "%.1f" % cur.get("swap", 0)
        vals = {"wired": "%.1f" % cur.get("wired", 0), "app": "%.1f" % cur.get("app", 0), "comp": "%.1f" % cur.get("comp", 0),
                "swap": sw}
        return [(n, vals[role], role) for n, role in series_words(cur)] + [("GB", None, None)]
    rf = model.get("rfacts") or {}
    if focus == "cpu":
        return [("System", _g1(rf.get("sys")), "wired"), ("User", _g1(rf.get("user")), "r0"), ("cores", None, None)]
    if focus == "gpu":
        util = "%.0f" % rf["util"] if isinstance(rf.get("util"), (int, float)) else "–"
        return [("Full speed" if rf.get("full") else "Busy", util + " %", "r1"), ("Memory", _g1(rf.get("gmem")) + " GB", "wired")]
    if focus == "net":
        d, u = rf.get("net_d"), rf.get("net_u")
        return [("Down", "–" if d is None else mbps(d), "r7"), ("Up", "–" if u is None else mbps(u), "r7"),
                ("Mbit/s", None, None)]
    free = "%.0f" % rf["free"] if isinstance(rf.get("free"), (int, float)) else "–"
    return [("Free on " + mid_fit(rf.get("pool") or "disk", 12), free, "r2"), ("GB", None, None)]


def _g1(x):
    return "%.1f" % x if isinstance(x, (int, float)) else "–"


def draw_values(fr, xr, y, room, values, caps, g):
    """The legend with values, right-aligned at xr: "Compressed" gives way to "Compr.", then the names
    go; the values stay (02 §3.4.2's overflow rule)."""
    mono = caps.color == "none"
    for short in (0, 1, 2):
        items = []
        for name, val, role in values:
            if role is None:
                items.append((" " + name, None, None))
                continue
            nm = "Compr." if short >= 1 and name == "Compressed" else name
            items.append((g["legend_sw"], role, (" " if short < 2 else "") + (nm if short < 2 else "") + " " + val))
        need = sum(tw(a) + (tw(c) if c else 0) for a, _, c in items) + len(items) + 1
        if need <= room:
            break
    else:
        return
    x = xr - need + 1
    for sw, role, text in items:
        x = fr.put(x, y, " ", None, None)
        if role is None:
            x = fr.put(x, y, sw.strip(), "dim", None)
            continue
        x = fr.put(x, y, sw, role if not mono else "fg", None)
        x = fr.put(x, y, text, "dim", None)
    fr.put(x, y, " ", None, None)


def draw_tiles(fr, x, y, w, model, g, caps, rows=2):
    """The resource tiles in the place of the readings (T4a, 04 §3.14, 02 §3.7.12): name and flag over the
    reading. The focus is in reverse video, the other shown resources bold; a flag is a word (red for
    critical, amber for tight or low), so nothing depends on colour alone. One row: names and readings."""
    tiles = model.get("tiles")
    if not tiles:
        fr.put(x, y, "No readings yet", "dim")
        return
    shown, focus = rv_shown(model)
    avail = model.get("avail") or available(None)
    mono = caps.color == "none"
    n = len(avail)
    cw = (w - (n - 1)) // n
    for i, r in enumerate(avail):
        t, tx = tiles[r], x + i * (cw + 1)
        name, flag = RES_WORDS[r], flag_text(t, g)
        role = "crit" if t["level"] >= 2 else "warntx" if t["level"] == 1 else "dim"
        if r == focus:
            nx = fr.put(tx, y, " %s " % name, "selfg", "sel", BOLD | (REV if mono else 0))
        else:
            nx = fr.put(tx, y, name, "fg" if r in shown else "dim", None, BOLD if r in shown else 0)
        reading = t["reading"]
        if tw(reading) > cw and t.get("short"):     # five tiles leave 14 cells at 80 columns (NET 12.16)
            reading = t["short"]
        if rows == 1:
            fr.put(nx + 1, y, fit(reading, max(cw - (nx - tx) - 1, 0), g), "fg")
            continue
        room = cw - (nx - tx) - 1
        if flag and tw(flag) > room:
            flag = flag_text(t, g, short=True)
        flag = flag if flag else flag
        if flag and room >= 2:
            fr.rput(tx + cw - 1, y, fit(flag, room, g), role, None, BOLD if t["level"] else 0)
        fr.put(tx, y + 1, fit(reading, cw, g), "fg", None, BOLD)


def _rvalue(p, r):
    """A point's value of resource r, or None (the small rows and the resource plot)."""
    if r == "memory":
        return p["wired"] + p["app"] + p["comp"]
    return p.get({"cpu": "cpu", "gpu": "gpu", "disk": "disk", "net": "nd"}[r])


def r_scale(model, r, pts=None):
    """A resource's scale (02 §3.4.3): RAM, the cores, 100 %, free disk on 1, 2, 4, 8 × 10ⁿ steps."""
    if r == "memory":
        return max(model.get("ram") or 0, 1.0)
    if r == "cpu":
        return float((model.get("rfacts") or {}).get("n") or 1)
    if r == "gpu":
        return 100.0
    if r == "net":              # the Network chart's scale (net_top)
        rf = model.get("rfacts") or {}
        return net_top(pts or model["pts"], (rf.get("net_cap_d"), rf.get("net_cap_u")))
    vals = [v for v in (_rvalue(p, r) for p in (pts or model["pts"])) if v is not None]
    top = max(vals + [1.0])
    e = 10 ** math.floor(math.log10(top))
    return next(m * e for m in (1, 2, 4, 8, 10) if m * e >= top - 1e-9)


def draw_rplot(fr, x0, y0, W, H, model, ui, caps, g, r):
    """The plot of the focus when it is not memory (T4a): the cores busy (the system's part grey under the
    apps' teal), the GPU (violet) or the free space of the Disk tile's pool (magenta), each column the mean
    of what it holds (the least free for disk), with the grid, no-data hatching, incident rules and the
    time axis of the memory plot. Returns the grid columns (the strip continues them)."""
    mono = caps.color == "none"
    whole = mono or caps.glyphs in ("cells", "ascii")
    now = model["now"]
    first = model.get("first") or (model["pts"][0]["t"] if model["pts"] else now)
    f, finv, cols = time_geometry(model, ui["span"], W)
    top = r_scale(model, r, [p for st, p in cols if st == "data"])
    labels = axis_labels(f, W, now, log=SPANS[ui["span"]] is None)
    gridcols = set(min(W - 1, int(round(x * W))) for x, text in labels if text != "now")
    inc = set(min(W - 1, int(f(i["start"]) * W)) for i in model["incidents"] if 0 <= f(i["start"]) <= 1)
    L = 8 * H
    hue = RES_HUE[r]
    for c in range(W):
        st, p = cols[c]
        cells = [(" ", None, None)] * H
        if st == "data":
            v = _rvalue(p, r)
            if v is not None:
                parts = [(min(p.get("sys") or 0.0, v), "wired"), (max(v - (p.get("sys") or 0.0), 0.0), hue)] if r == "cpu" \
                    else [(v, hue)]
                segs, lo, cum = [], 0, 0.0
                for amount, role in parts:
                    cum += amount
                    hi = min(L, int(round(cum / top * L)))
                    if hi > lo:
                        segs.append((lo, hi, role))
                        lo = hi
                if whole:
                    shaded = mono or caps.glyphs == "ascii"        # a shade per part, as the memory plot has
                    cells = [((g["shades"][0 if own == hue else 2] if shaded else FULL), None if mono else own, None)
                             if own else (" ", None, None) for _, own in stack_cells_whole(segs, H)]
                else:
                    cells = stack_cells(segs, H, g["eighths"])
        for row in range(H):
            ch, fg, bg = cells[row]
            if ch == " ":
                if st == "gap":
                    ch, fg = g["hatch"], "hatch"
                elif st == "miss":
                    ch, fg = g["miss"], "faint"
                elif c in gridcols:
                    ch, fg = g["grid"], "grid"
            if c in inc:
                ch, fg, bg = g["inc"], "incident", None
            fr.put(x0 + c, y0 + H - 1 - row, ch, fg, bg)
    unit = {"cpu": "", "gpu": "%", "disk": "G"}[r]
    for v in (top, top / 2.0):
        row = max(0, min(H - 1, int(v / top * H - 1e-9)))
        fr.rput(x0 + W + 4, y0 + H - 1 - row, ("%d" % v if v == int(v) else "%.1f" % v) + unit, "dim")
    for x, text in labels:
        cx = min(max(int(round(x * W)) - len(text) // 2, 0), W - len(text))
        fr.put(x0 + cx, y0 + H, text, "dim")
    return gridcols


def net_gutter(v, arrow):
    """A network scale in the plot's gutter, at most five cells: "↓500", "↓1000", "↓20k", "↓1G" (a million Mbit/s,
    the most net_rate lets through)."""
    return arrow + ("%d" % v if v < 10000 else "%dk" % (v // 1000) if v < 1e6 else "1G")


def draw_netplot(fr, x0, y0, W, H, model, ui, caps, g):
    """The Network plot (NET 12.16): the upper half the download, eighth blocks rising from the middle; the lower half
    the upload, falling from it (half a row at a time: a terminal has no upper eighths); one Mbit/s scale for both
    (net_scale over the line's figures and the busiest moment in view); each figure a dashed row on its side; the
    grid, no-data hatching, incident rules and the time axis of the other plots. Returns the grid columns."""
    mono = caps.color == "none"
    whole = mono or caps.glyphs in ("cells", "ascii")
    now = model["now"]
    first = model.get("first") or (model["pts"][0]["t"] if model["pts"] else now)
    f, finv, cols = time_geometry(model, ui["span"], W)
    rf = model.get("rfacts") or {}
    capd, capu = rf.get("net_cap_d"), rf.get("net_cap_u")
    top = net_top([p for st, p in cols if st == "data"], (capd, capu))
    Hd = (H + 1) // 2
    Hu = H - Hd
    labels = axis_labels(f, W, now, log=SPANS[ui["span"]] is None)
    gridcols = set(min(W - 1, int(round(x * W))) for x, text in labels if text != "now")
    inc = set(min(W - 1, int(f(i["start"]) * W)) for i in model["incidents"] if 0 <= f(i["start"]) <= 1)
    hue = None if mono else RES_HUE["net"]
    shaded = mono or caps.glyphs == "ascii"

    def cap_row(cap, h):        # the row (from the axis out) the figure falls in, or -1
        return min(h - 1, int(cap / top * h - 1e-9)) if cap and h else -1
    rd, ru = cap_row(capd, Hd), cap_row(capu, Hu)

    def cells(v, h, falling):   # h cells from the axis out: (character, fg)
        if v is None or h == 0:
            return [(" ", None)] * h
        L = min(8 * h, int(round(v / top * 8 * h)))
        if v > 0 and L == 0 and v >= top / 200.0:
            L = 1                   # something moved: a sliver
        out = []
        for r in range(h):
            n = max(0, min(8, L - 8 * r))
            if whole:
                full = n >= 4 or (r == 0 and n > 0)
                out.append(((g["shades"][0] if shaded else FULL) if full else " ", hue if full else None))
            elif falling:
                ch = FULL if n >= 6 else g["upper"] if n >= 2 or (r == 0 and n > 0) else " "
                out.append((ch, hue if ch != " " else None))
            else:
                out.append((g["eighths"][n], hue if n else None))
        return out
    for c in range(W):
        st, p = cols[c]
        down = cells(p.get("nd") if st == "data" else None, Hd, False)
        up = cells(p.get("nu") if st == "data" else None, Hu, True)
        for r, (ch, fg), y, capr in [(r, down[r], y0 + Hd - 1 - r, rd) for r in range(Hd)] + \
                                    [(r, up[r], y0 + Hd + r, ru) for r in range(Hu)]:
            if ch == " ":
                if st == "gap":
                    ch, fg = g["hatch"], "hatch"
                elif st == "miss":
                    ch, fg = g["miss"], "faint"
                elif c in gridcols:
                    ch, fg = g["grid"], "grid"
                elif r == capr and c % 2 == 0:
                    ch, fg = g["ram"][1], "dim"
            if c in inc:
                ch, fg = g["inc"], "incident"
            fr.put(x0 + c, y, ch, fg, None)
    fr.rput(x0 + W + 4, y0, net_gutter(top, "↓"), "dim")
    if Hu:
        fr.rput(x0 + W + 4, y0 + H - 1, net_gutter(top, "↑"), "dim")
    for x, text in labels:
        cx = min(max(int(round(x * W)) - len(text) // 2, 0), W - len(text))
        fr.put(x0 + cx, y0 + H, text, "dim")
    return gridcols


def draw_spark(fr, x0, y, W, model, ui, caps, g, r):
    """One row of eighth blocks for another shown resource, on the plot's time axis, its name in the
    gutter (02 §3.7.12: from 30 rows of height)."""
    now = model["now"]
    first = model.get("first") or (model["pts"][0]["t"] if model["pts"] else now)
    f, finv, cols = time_geometry(model, ui["span"], W)
    top = r_scale(model, r)
    eighths = g["eighths"]
    for c in range(W):
        st, p = cols[c]
        v = _rvalue(p, r) if st == "data" else None
        if st == "gap":
            fr.put(x0 + c, y, g["hatch"], "hatch")
        elif v is None:
            fr.put(x0 + c, y, " ", None)
        else:
            n = max(1 if v > 0 else 0, min(8, int(round(v / top * 8))))
            fr.put(x0 + c, y, eighths[n], None if caps.color == "none" else RES_HUE[r])
    fr.rput(x0 + W + 4, y, RES_SHORT[r], "dim")


def _runs(flags):
    out, c, W = [], 0, len(flags)
    while c < W:
        if flags[c]:
            c1 = c
            while c1 < W and flags[c1]:
                c1 += 1
            out.append((c, c1))
            c = c1
        else:
            c += 1
    return out


def _owner(segs, r):
    best, col = 0, None
    for lo, hi, s in segs:
        n = min(hi, 8 * r + 8) - max(lo, 8 * r)
        if n > best:
            best, col = n, s
    return col


def plot_geometry(model, span, W, hold=None):
    """The mapper, the columns and the y top of the plot; with the hold the loop kept from the frame
    before (see y_top), and the hold for the next one."""
    now = model["now"]
    first = model.get("first") or (model["pts"][0]["t"] if model["pts"] else now)
    f, finv, cols = time_geometry(model, span, W)
    top, new = y_top(model.get("ram"), cols, hold, finv(0.0), now)
    return f, finv, cols, top, new


def draw_plot(fr, x0, y0, W, H, model, ui, caps, g):
    """The plot, from the raster of the frame before when nothing it draws has changed: the same
    points, gaps, incidents, span, size, y hold and style, and "now" in the same column (a minute on
    the log axis). The clock alone moving costs no plot."""
    held = ui.get("yhold")
    held = held[1] if held and held[0] == ui["span"] else None
    sp = SPANS[ui["span"]]
    epoch = int(model["now"] // (sp / float(W) if sp else 60.0))
    pv = model.get("pts_v") or hash(tuple((p["t"], p["wired"], p["app"], p["comp"], p["swap"], p["away"])
                                         for p in model["pts"]))
    key = (pv, len(model["pts"]), tuple(model["gaps"]), tuple(model.get("missing") or ()), model.get("first"), model.get("ram"),
           tuple((i["start"], i["open"]) for i in model["incidents"]), ui["span"], W, H, x0, y0, held, epoch,
           caps.color, caps.glyphs, caps.theme, fr.ascii_only)
    plot = view_cache(model, "plot")   # the last plot drawn: its key and its cells (04 §4.8: "rasters are cached")
    hit = plot.get("key") == key
    if hit:
        for dy, row in enumerate(plot["cells"]):
            fr.c[y0 + dy][x0:x0 + len(row)] = [list(c) for c in row]
        fr.yhold = plot["yhold"]
        return plot["gridcols"]
    gridcols = _draw_plot(fr, x0, y0, W, H, model, ui, caps, g)
    plot.update(key=key, gridcols=gridcols, yhold=fr.yhold,
                 cells=[[tuple(c) for c in fr.c[y0 + dy][x0:min(x0 + W + 5, fr.w)]] for dy in range(H + 1)])
    return gridcols


def _draw_plot(fr, x0, y0, W, H, model, ui, caps, g):
    """The stacked areas, the away band, the no-data hatch, grid, the RAM line, incident rules, the
    y labels in the gutter and the time axis under it. Returns the grid columns (the strip
    continues them)."""
    mono = caps.color == "none"
    plain_band = mono or caps.color == "16"       # no background colour to spare: the away band is dots
    whole = mono or caps.glyphs in ("cells", "ascii")
    now = model["now"]
    held = ui.get("yhold")
    f, finv, cols, ymax, fr.yhold = plot_geometry(model, ui["span"], W, held[1] if held and held[0] == ui["span"] else None)
    L = 8 * H
    # TimeAxis.calmBands with columns as the unit: a no-data stretch that touches an away band is part of it
    grey, _ = calm_bands(_runs([st == "data" and p["away"] for st, p in cols]), _runs([st == "gap" for st, p in cols]), 0)
    band = [False] * W
    for a, b in grey:
        band[int(a):int(b)] = [True] * (int(b) - int(a))
    labels = axis_labels(f, W, now, log=SPANS[ui["span"]] is None)
    gridcols = set(min(W - 1, int(round(x * W))) for x, text in labels if text != "now")
    inc = set(min(W - 1, int(f(i["start"]) * W)) for i in model["incidents"] if 0 <= f(i["start"]) <= 1)
    ram = model.get("ram") or 0
    rl = ram / float(ymax) * H
    ram_row = min(H - 1, int(rl - 1e-9)) if ram else -1
    ram_glyph = g["ram"][min(2, int((rl - ram_row) * 3 - 1e-9))] if ram else " "
    shade = dict(zip(SERIES, g["shades"]))
    for c in range(W):
        st, p = cols[c]
        bgc = "away" if band[c] and not plain_band else None
        if st == "data":
            segs, lo, cum = [], 0, 0.0
            for s in SERIES:
                cum += p[s]
                hi = min(L, int(round(cum / ymax * L)))
                if p[s] > 0.08 and hi == lo and lo < L:
                    hi = lo + 1                          # a sliver of swap must not vanish
                if hi > lo:
                    segs.append((lo, hi, s))
                    lo = hi
            if whole:
                cells = []
                for ch, own in stack_cells_whole(segs, H):
                    if own is None:
                        cells.append((" ", None, None))
                    elif mono or caps.glyphs == "ascii":     # a shade per series; colour, if any, tells them apart too
                        cells.append((shade[own], None if mono else own, None))
                    else:
                        cells.append((FULL, own, None))
            else:
                cells = stack_cells(segs, H, g["eighths"], bgc)
        else:
            cells = [(" ", None, bgc)] * H
        for r in range(H):
            ch, fg, bg = cells[r]
            if ch == " ":
                bg = bgc
                if st == "gap":
                    ch, fg = g["hatch"], "hatch"
                elif st == "miss":
                    ch, fg = g["miss"], "faint"
                elif c in gridcols:
                    ch, fg = g["grid"], "grid"
                elif r == ram_row and c % 2 == 0:
                    ch, fg = ram_glyph, "dim"
                elif plain_band and band[c]:
                    ch, fg = g["awaydot"], None if mono else "faint"
            fl = 0
            if c in inc:
                if mono:
                    bg, fl = None, BOLD
                elif ch in (g["hatch"], g["grid"], ram_glyph, g["awaydot"], " ") or st == "miss":
                    bg = bgc
                elif ch == FULL or ch in g["eighths"][4:8]:
                    bg = fg                              # the area goes on behind the rule
                ch, fg = g["inc"], "incident"
            fr.put(x0 + c, y0 + H - 1 - r, ch, fg, bg, fl)
    if H >= 3:                  # a stretch wide enough names itself (not connected, not received, …)
        c = 0
        while c < W:
            if cols[c][0] != "miss":
                c += 1
                continue
            k, e = cols[c][1], c
            while e < W and cols[e] == ("miss", k):
                e += 1
            word = MISSING_WORDS.get(k, "")
            if word and e - c >= len(word) + 2:
                fr.put(x0 + c + (e - c - len(word)) // 2, y0 + H // 2, word, "dim")
            c = e
    # y labels: the RAM line names itself; round values where a row is free; the top if it has a row
    ticks = {ram_row: (gfmt(ram), "fg")} if ram else {}
    for v in ([ymax / 2.0] if H < 12 else [ymax * 0.75, ymax / 2.0, ymax * 0.25]):
        row = max(0, min(H - 1, int(v / float(ymax) * H - 1e-9)))
        ticks.setdefault(row, (gfmt(v), "dim"))
    ticks.setdefault(H - 1, (gfmt(ymax), "dim"))
    for row, (text, role) in ticks.items():
        fr.rput(x0 + W + 4, y0 + H - 1 - row, text, role)
    for x, text in labels:      # centred on their grid lines ('now' ends at the right edge)
        cx = min(max(int(round(x * W)) - len(text) // 2, 0), W - len(text))
        fr.put(x0 + cx, y0 + H, text, "dim")
    return gridcols


def band_blocks(model, k):
    """The blocks of band k (stack_reservations over what holds k; the Disk band: the tile's pool), kept while the
    model's reservations are the same list (they are reloaded as a new one) and for at most 10 s of its clock,
    as the memory blocks are kept between reloads. The cache holds the list itself and compares by identity: a
    reloaded list can never be taken for the one before it (an id alone can be reused once that one is freed)."""
    res, pool = model["res"], rv_pool(model) if k == "disk" else None
    c = view_cache(model, "rblocks", lambda: {"res": None, "bands": {}})   # the reservations the blocks are of,
    # and (resource, pool, 10 s) → blocks
    if c["res"] is not res or len(c["bands"]) > 16:
        c["res"], c["bands"] = res, {}
    key = (k, pool, int(model["now"] // 10))
    if key not in c["bands"]:
        c["bands"][key] = stack_reservations([r for r in res if holds(r, k, pool, band=True)], model["now"], k)
    return c["bands"][key]


def band_scale(top, k):
    """The scale of a tall band in the gutter: "24G", "12c", "320G", "145M" (Mbit/s)."""
    return ("%dc" if k == "cpu" else "%dM" if k == "net" else "%dG") % top


def strip_plan(model, S):
    """[(resource, first row, rows)] of a strip of S rows with the resources on (02 §3.7.6; 04 §3.14): a band per
    shown resource that has one, the first (the focus's) takes what the others leave, each other one a row; with
    more bands than rows the last ones are left out (the list still has them)."""
    shown, focus = rv_shown(model)
    bs = bands(model["res"], shown, focus, rv_pool(model))[:max(S, 0)]
    if not bs:
        return []
    out, y = [(bs[0], 0, S - (len(bs) - 1))], S - (len(bs) - 1)
    for k in bs[1:]:
        out.append((k, y, 1))
        y += 1
    return out


def draw_bands(fr, x0, y0, W, H, model, ui, caps, g, gridcols=()):
    """The strip with the resources on: a band per reserved resource shown (strip_plan), each on its own scale, the
    first tall with its scale in the gutter, the others a row with their name there. The memory alone is today's
    strip."""
    plan_ = strip_plan(model, H)
    for k, dy, h in plan_:
        draw_strip(fr, x0, y0 + dy, W, h, model, ui, caps, g, gridcols, kind=k, label=None if dy == 0 else
                   RES_SHORT[k])


def draw_strip(fr, x0, y0, W, H, model, ui, caps, g, gridcols=(), kind=None, label=None):
    """The reservation blocks on the plot's time axis: height ∝ GB, stacked in lanes; queued
    stretches in a shade. A column shows the instant inside it with the tallest stack. `kind`: one band of
    the resources (draw_bands), with its own scale or, a row high, its `label` in the gutter."""
    mono = caps.color == "none"
    now = model["now"]
    first = model.get("first") or (model["pts"][0]["t"] if model["pts"] else now)
    f, finv = mapper(now, first, SPANS[ui["span"]])
    blocks = [b for b in (model["blocks"] if kind is None else band_blocks(model, kind)) if f(b["end"]) >= 0]
    top = band_top(max([st[3] for b in blocks for st in b["steps"] if f(st[1]) >= 0] or [0]), kind or "memory",
                   (model.get("rfacts") or {}).get("net_line"))
    L = 8 * H
    for c in range(W):
        ta, tb = finv(c / float(W)), finv((c + 1) / float(W))
        if c == W - 1:
            tb = now + 1
        cand = [(st, k) for k, b in enumerate(blocks) if b["res"]["requested"] < tb and b["end"] > ta
                for st in b["steps"] if st[0] < tb and st[1] > ta]
        best, best_total = [], 0
        for ti in sorted(set(max(st[0], ta) for st, _ in cand)):   # the instant with the tallest stack
            stack = [(st[2], st[3], k) for st, k in cand if st[0] <= ti < st[1]]
            total = max([s[1] for s in stack] or [0])
            if total > best_total:
                best, best_total = stack, total
        segs, lo = [], 0
        for a, b_, k in sorted(best):
            r = blocks[k]["res"]
            queued = r.get("granted") is None or f(r["granted"]) * W >= c + 1
            hi = min(L, max(lo + 1, int(round(b_ / float(top) * L))))
            if hi > lo:
                segs.append((lo, hi, (res_role(model, r), queued, k)))
            lo = hi
        cells = []
        if mono or caps.glyphs in ("ascii", "cells"):
            for r_ in range(H):
                own = _owner(segs, r_)
                filled = sum(min(hi, 8 * r_ + 8) - max(lo_, 8 * r_) for lo_, hi, _ in segs
                             if hi > 8 * r_ and lo_ < 8 * r_ + 8)
                if not own or (filled < 4 and not (r_ == 0 and segs)):   # whatever is reserved keeps one cell
                    cells.append((" ", None, None))
                elif own[1]:
                    cells.append((g["queued"], None if mono else own[0], None))
                elif caps.glyphs == "cells" and not mono:
                    cells.append((FULL, own[0], None))
                else:
                    cells.append((g["eighths"][8] if filled >= 8 or g["eighths"][8] != FULL else g["eighths"][filled],
                                  None if mono else own[0], None))
        else:
            for ch, fg, bg in stack_cells(segs, H, g["eighths"], None):
                if fg and fg[1]:                    # queued: hatched in the app, a shade here
                    ch, bg = g["queued"], None
                cells.append((ch, fg[0] if fg else None, bg[0] if bg else None))
        for r_ in range(H):
            ch, fg, bg = cells[r_]
            if ch == " " and c in gridcols:
                ch, fg = g["grid"], "grid"
            fr.put(x0 + c, y0 + H - 1 - r_, ch, fg, bg)
    if label:
        fr.rput(x0 + W + 4, y0, label, "faint")
    elif kind is None or kind == "memory":
        fr.rput(x0 + W + 4, y0, "%dG" % top, "faint")
    else:
        fr.rput(x0 + W + 4, y0, band_scale(top, kind), "faint")


# ------------------------------------------------------------------ the lists


def res_seq(model):
    """The reservation list as one sequence: waiting, granted, then the finished ones of the last 24 h.
    With the resources on, only what holds a shown resource, flagged grants first (02 §3.7.7; the rest is
    counted by rv_other). Returns (sequence, live count, waiting count)."""
    shown = rv_shown(model)[0]
    res = [r for r in model["res"] if any(holds(r, k) for k in shown)]
    waiting, granted, done = ordered_res(res, flags_first=True)
    n_wait = sum(1 for r in waiting if r.get("granted") is None)
    return waiting + granted + [r for r in done if r["ended"] >= model["now"] - 86400], len(waiting) + len(granted), \
        n_wait


def rv_other(model, short=False):
    """The line for the live reservations that hold no shown resource (other_text)."""
    live = [r for r in model["res"] if r.get("ended") is None]
    return other_text(rv_split(live, rv_shown(model)[0])[1], short)


def res_room(model, R):
    """How many of the list's R rows are for reservations: one less while the "other" line needs one."""
    return R - 1 if R >= 2 and rv_other(model) else R


def res_visible(R, n_live, off):
    """How many reservations R rows show: all R, or R - 1 above a position line when live ones are
    hidden or the list has been scrolled. A list of one row has no position line while it is
    focused: it shows the selected reservation (unfocused it counts, 04 §3.2)."""
    return R if (R < 2 or (n_live <= R and off == 0)) else R - 1


def list_rows(model, R, ui=None):
    """The R rows of the reservation list: ('res', r, index) … and, when live reservations are hidden
    or the list has been scrolled, a last row ('more', above, below_live, below_waiting, below_all).
    A single row counts ("3 granted · 1 waiting") until the list has the focus; then it is the
    selected reservation (the caption counts instead)."""
    seq, n_live, n_wait = res_seq(model)
    off = min((ui or {}).get("res_off", 0), max(len(seq) - 1, 0))
    if R <= 0:
        return [], n_live, n_wait
    other = [("other",)] if res_room(model, R) < R else []     # the resources on: "On other resources: …"
    R = res_room(model, R)
    if (R < 2 and (ui or {}).get("focus") == "res") or (n_live <= R and off == 0):
        return [("res", r, off + i) for i, r in enumerate(seq[off:off + R])] + other, n_live, n_wait
    shown = seq[off:off + R - 1]
    below = [r for r in seq[off + R - 1:] if r.get("ended") is None]
    rows = [("res", r, off + i) for i, r in enumerate(shown)]
    rows.append(("more", off, len(below), sum(1 for r in below if r.get("granted") is None),
                 len(seq) - off - len(shown)))
    return rows + other, n_live, n_wait


def panel_area(P):
    """Where a panel (a s e) goes: in the place of the two lists, below the strip ("lists"); or, in a
    pane whose list area has fewer than 4 rows, the whole chart box ("chart"). (y of its caption,
    rows below the caption, where `esc` leads)."""
    if P["R"] or P["I"]:
        y0 = P["list_y"] if P["R"] else P["inc_cap_y"]
        if P["bottom_y"] - y0 >= 4:
            return y0, P["bottom_y"] - y0 - 1, "lists"
    return P["box_y"], P["bottom_y"] - P["box_y"] - 1, "chart"


def net_focus(model):
    """Does the network have the plot (the resources on)? Then `a` lists the busiest names on the line."""
    return rv_shown(model)[1] == "net"


def panel_items(model, panel):
    """The rows of a panel: apps (name, GB, processes), sessions (pid, cwd, GB, processes, biggest),
    events (t, text, alarming)."""
    cur = model.get("cur") or {}
    if panel == "a" and net_focus(model):     # the network has the plot: its busiest names (NET 12.16)
        return cur.get("net_names") or []
    if panel == "a":
        return cur.get("groups") or []
    if panel == "s":
        return cur.get("claude") or []
    return model.get("events") or []


def press(ui, key, model, P):
    """What a key does to the selection (04 §3.4, "Selecting and scrolling"): the two lists are two
    focus stops. Nothing selected: down enters Reservations at its first row, up enters Incidents at
    the newest (where the plan has no incident rows, up opens the newest incident's card). Inside a
    list up and down move by a row and stop at its ends; pgup / pgdn move by a page, home / end
    jump; space moves the focus to the other list. Each list keeps its own row and its own scroll
    offset until esc, which lets go of both. An offset moves as little as keeps the row on screen.
    With a panel open (a s e) the panel is the one focus stop. Changes `ui`; returns it."""
    if ui.get("panel"):
        return _press_panel(ui, key, model, P)
    R, I = res_room(model, P["R"]), P["I"]
    seq, n_live, _ = res_seq(model)
    incs = model["incidents"]
    has = {"res": bool(R and seq), "inc": bool(I and incs)}
    f = ui.get("focus")
    if key == "esc":
        for k in ("focus", "res_sel", "res_off", "inc_sel", "inc_off"):
            ui.pop(k, None)
        return ui
    if f is None:
        if key == "up" and incs and not I:
            ui["overlay"] = {"kind": "inc", "id": incs[0]["id"]}
        elif key in ("down", "up"):
            want = "res" if key == "down" else "inc"
            if not has[want]:
                want = "inc" if want == "res" else "res"
            if has[want]:
                ui["focus"] = want
                ui.setdefault(want + "_sel", 0)
        return ui
    if key == "space":
        other = "inc" if f == "res" else "res"
        if has[other]:
            ui["focus"] = other
            ui.setdefault(other + "_sel", 0)
        return ui
    n = len(seq) if f == "res" else len(incs)
    if n == 0:
        return ui
    page = max(1, (res_visible(R, n_live, ui.get("res_off", 0)) if f == "res" else I) - 1)
    sel = ui.get(f + "_sel", 0)
    sel = {"down": sel + 1, "up": sel - 1, "pgdn": sel + page, "pgup": sel - page, "home": 0, "end": n - 1}.get(key, sel)
    sel = max(0, min(n - 1, sel))
    off = ui.get(f + "_off", 0)
    if f == "res":
        off = min(off, sel)
        while sel > off + res_visible(R, n_live, off) - 1:
            off += 1
    else:
        off = max(min(off, sel), sel - I + 1, 0)
        off = min(off, max(len(incs) - I, 0))
    ui[f + "_sel"], ui[f + "_off"] = sel, off
    return ui


def panel_page(P, model, panel):
    """(rows per column, columns, rows shown) of a panel: Top apps in two columns from 72 cells when
    one does not hold them all; a last row says what is above and below when not all fit."""
    _, rows, _ = panel_area(P)
    n = len(panel_items(model, panel))
    if panel == "e":
        return rows, 1, max(1, rows)
    ncol = 2 if panel == "a" and P["lw"] - 2 >= 72 and rows < n else 1
    body = rows - 1 if n > rows * ncol else rows
    return body, ncol, max(1, body * ncol)


def _press_panel(ui, key, model, P):
    items = panel_items(model, ui["panel"])
    _, _, per = panel_page(P, model, ui["panel"])
    if key == "esc":
        for k in ("panel", "focus", "panel_sel", "panel_off"):
            ui.pop(k, None)
        return ui
    n = len(items)
    if ui["panel"] == "e":                          # events scroll; nothing is selected
        off = ui.get("panel_off", 0)
        off = {"down": off + 1, "up": off - 1, "pgdn": off + per - 1, "pgup": off - per + 1, "home": 0,
               "end": n}.get(key, off)
        ui["panel_off"] = max(0, min(off, max(n - per, 0)))
        return ui
    if not n or key not in ("down", "up", "pgdn", "pgup", "home", "end"):
        return ui
    if ui.get("focus") != "panel":
        ui["focus"], ui["panel_sel"], ui["panel_off"] = "panel", 0, 0
        return ui
    sel = ui.get("panel_sel", 0)
    sel = {"down": sel + 1, "up": sel - 1, "pgdn": sel + per - 1, "pgup": sel - per + 1, "home": 0,
           "end": n - 1}.get(key, sel)
    sel = max(0, min(n - 1, sel))
    off = ui.get("panel_off", 0)
    off = max(min(off, sel), sel - per + 1, 0)
    ui["panel_sel"], ui["panel_off"] = sel, off
    return ui


def highlight(fr, x, y, w, caps, g, focus):
    """The selected row: a painted row with an accent mark while its list has the focus; a faint mark
    only (where `space` leads back to) while it has not."""
    if focus:
        if caps.color == "none":
            fr.flag(x, y, w, 1, REV)
        else:
            for xx in range(max(x, 0), min(x + w, fr.w)):
                cell = fr.c[y][xx]
                if cell[2] is None:
                    cell[2] = "rowsel"
        fr.put(x, y, g["sel"], "accent", KEEP, BOLD | (REV if caps.color == "none" else 0))
    else:
        fr.put(x, y, g["sel"], "faint", KEEP)


def amounts_width(model):
    """The amounts column of the list with the resources on: as wide as the widest row of the 14 days (a slow
    fact, so rows that come and go do not push the purposes sideways), 6 to 20 cells."""
    pool = rv_pool(model)
    return max(6, min(20, max([tw(amounts_text(r, pool)) + 1 for r in model["res"]] or [6])))


def rv_pool(model):
    """The id of the disk pool the Disk tile shows (its band's), None where the sample names none."""
    return (model.get("rfacts") or {}).get("pool_id")


def draw_res_rows(fr, x, y, w, rows, model, caps, g, ui=None):
    ui = ui or {}
    mono = caps.color == "none"
    now = model["now"]
    aw = max(6, min(amounts_width(model), w // 3))
    pw, px = res_columns(w - (aw - 6))
    px += aw - 6
    focus, sel = ui.get("focus") == "res", ui.get("res_sel")
    shown, rfocus = rv_shown(model)
    pool = rv_pool(model)
    for i, row in enumerate(rows):
        yy = y + i
        if row[0] == "other":
            text = rv_other(model, short=w < 64) or ""
            fr.put(x + 2, yy, fit(text, w - 4, g), "dim")
            continue
        if row[0] == "more":
            _, above, below, waiting, rest = row
            parts = []
            if above:
                parts.append(("%s %d above" % (g["up"], above), "dim"))
            if below and not above and len(rows) == 1:      # the only row: it counts, in words that add up
                if below - waiting:
                    parts.append(("%d granted" % (below - waiting), "fg"))
                if waiting:
                    parts.append(("%d waiting" % waiting, "warntx"))
            elif below and not above:    # the app's words (02 §3.4.6): "▾ 3 more: 2 granted, 1 waiting"
                parts.append(("%s %d more" % (g["down"], below), "dim"))
                if below - waiting:
                    parts.append(("%d granted" % (below - waiting), "dim"))
                if waiting:
                    parts.append(("%d waiting" % waiting, "warntx"))
            elif below:
                parts.append(("%s %d more" % (g["down"], below), "dim"))
                if waiting:
                    parts.append(("%d waiting" % waiting, "warntx"))
            elif rest:
                parts.append(("%s %d finished" % (g["down"], rest), "dim"))
            xx = x + 2
            listed = below and not above and len(parts) > 1 and parts[0][0].startswith(g["down"])
            for k, (text, role) in enumerate(parts):
                if k:
                    xx = fr.put(xx, yy, (": " if k == 1 else ", ") if listed else " %s " % g["mid"], "faint")
                xx = fr.put(xx, yy, text, role)
            if not focus and w >= 44 and len(rows) > 1 and (below or rest):
                fr.rput(x + w - 2, yy, "%s scrolls" % g["updown"][1], "faint")
            continue
        r, idx = row[1], row[2]
        live = r.get("ended") is None
        granted = r.get("granted") is not None
        fr.put(x + 2, yy, g["sw"] if granted else g["swq"], None if mono else res_role(model, r), KEEP)
        raw = aw                  # this row's amounts column: wider than the list's where its amounts need it
        amounts = amounts_text(r, pool)   # (02 §3.4.6: the amounts and the status are never cut; the project goes
        raw = max(aw, min(tw(amounts) + 1, w - 2 - 5 - 4))      # first, then the purpose is shortened in its middle)
        fr.put(x + 4, yy, fit(amounts, raw - 1, g), "fg" if live else "dim", KEEP, BOLD if live else 0)
        if not live:
            tail = "peak %.1fG %s %s %s" % (_gb(r.get("peak")), g["mid"], (r.get("outcome") or "ended").replace("_", " "),
                                            hhmm(r["ended"]))
            trole = "faint"
        elif granted and model.get("stale"):
            tail, trole = "was using %.1fG" % _gb(r.get("used")), "dim"
        else:
            tail = status_text(r, shown, rfocus, now)
            trole = "warntx" if not granted else "fg" if r.get("flags") else "dim"
        if w < 44 or tw(tail) > w - 4 - raw - 14:     # a narrow pane keeps the state, shortened
            tail = tail.replace("using ", "").replace(" left", "").replace("waiting ", "wait ").replace(" cores", "c")
        parts = tail.split(" · ")   # still too long beside a 4-cell purpose: the middle gives way, then all but the first
        room = w - 2 - (5 + raw) - 5
        while tw(" · ".join(parts)) > room and len(parts) > 1:
            parts.pop(1 if len(parts) > 2 else -1)
        tail = " · ".join(parts)
        fr.rput(x + w - 2, yy, tail, trole, KEEP, BOLD if r.get("flags") and live else 0)
        end = w - 2 - tw(tail) - 1
        pwid = max(4, min(pw - (raw - aw), end - 5 - raw))
        fr.put(x + 5 + raw, yy, fit_mid(r["purpose"], pwid, g), "fg" if live else "dim", KEEP)
        project = r.get("project")
        if isinstance(project, str) and project and end - px >= 3 and px > 5 + raw + pwid:
            fr.put(x + px, yy, fit(project.rstrip("/").rsplit("/", 1)[-1], end - px, g), "dim", KEEP)
        if live and model.get("stale"):      # what claims to be now, of a machine not connected: grey
            fr.restyle(x, yy, w, 1, "off")
        if idx == sel:
            highlight(fr, x, yy, w, caps, g, focus)


def draw_incident_rows(fr, x, y, w, rows, model, caps, g, ui=None, first=0):
    ui = ui or {}
    focus, sel = ui.get("focus") == "inc", ui.get("inc_sel")
    for i, inc in enumerate(rows):
        yy = y + i
        fr.put(x + 2, yy, g["dot"] if inc["open"] else g["odot"], "incident" if inc["open"] else "faint", KEEP)
        fr.put(x + 4, yy, day_hhmm(inc["start"]), "fg", KEEP)
        end = model["now"] if inc["open"] or inc.get("end") is None else inc["end"]
        dur = ago(end - inc["start"])
        tail = "open %s" % dur if inc["open"] else dur
        fr.rput(x + w - 2, yy, tail, "incident" if inc["open"] else "dim", KEEP)
        xr = x + w - 2 - len(tail)
        if inc.get("kills") and w >= 60:
            k = "%d kill%s %s " % (inc["kills"], "" if inc["kills"] == 1 else "s", g["mid"])
            fr.rput(xr, yy, k, "incident", KEEP)
            xr -= len(k)
        fr.put(x + 18, yy, fit(inc.get("desc") or "", xr - (x + 18) - 1, g), "dim", KEEP)
        if first + i == sel:
            highlight(fr, x, yy, w, caps, g, focus)


def section(fr, x, y, w, g, title, right=None, top=False, right_role="dim"):
    """A titled rule across a box: ├─ title ──── right ─┤ (or the box's own top edge)."""
    fr.hline(x, y, w, g, "line", g["tl"] if top else g["lt"], g["tr"] if top else g["rt"])
    x1 = fr.put(x + 2, y, " %s " % title, "fg", None, BOLD)
    if right and tw(right) + 4 <= x + w - 2 - x1:
        fr.rput(x + w - 3, y, " %s " % right, right_role, None)


# ------------------------------------------------------------------ the panels: a s e, in the place of the lists
PANELS = {"a": "Top apps", "s": "Claude sessions", "e": "Events"}


def session_reservations(model, pid):
    """The live reservations a Claude session holds (its holder is the session's root process)."""
    return [r for r in model["res"] if r.get("ended") is None and r.get("pid") == pid]


def draw_panel(fr, model, ui, P, caps, g):
    """The panel that a, s or e opened, with the rows the lists had: nothing above it moves."""
    panel = ui["panel"]
    y0, rows, where = panel_area(P)
    lw = P["lw"]
    fr.fill(1, y0 + 1, lw - 2, rows, " ", None, None)
    for yy in range(y0 + 1, y0 + 1 + rows):         # the sides, where a section's ├ ┤ was
        fr.put(0, yy, g["v"], "line")
        fr.put(lw - 1, yy, g["v"], "line")
    cur = model.get("cur") or {}
    items = panel_items(model, panel)
    right = None
    if panel == "a":
        bits = []
        if cur.get("procs"):
            bits.append("%d processes" % cur["procs"])
        if cur.get("unowned") is not None:
            bits.append("%.1f GB not owned%s" % (cur["unowned"], " by a process" if lw >= 72 else ""))
        right = (" %s " % g["mid"]).join(bits) or None
    elif panel == "s":
        right = "%.1f GB in %d session%s" % (sum(s[2] for s in items), len(items), "" if len(items) == 1 else "s") \
            if items else None
    else:
        right = "newest first"
    if panel == "a" and net_focus(model):
        right = "Mbit/s " + "↓ ↑"
    title = "Top network" if panel == "a" and net_focus(model) else \
        "Top groups" if panel == "a" and cur.get("linux") is not None else PANELS[panel]
    section(fr, 0, y0, lw, g, title, right, top=(where == "chart"))
    x, w = 1, lw - 2
    focus = ui.get("focus") == "panel"
    sel, off = ui.get("panel_sel", 0), ui.get("panel_off", 0)
    if not items:
        fr.put(x + 2, y0 + 1, {"a": "No readings yet", "s": "No Claude sessions running",
                               "e": "No events yet"}[panel], "dim")
        return
    if panel == "e":
        shown = items[off:off + rows]
        last_day = None
        for i, (t, text, alarm) in enumerate(shown):
            ry = y0 + 1 + i
            day = DAYS[_lt(t).tm_wday]
            fr.put(x + 1, ry, day if day != last_day else "   ", "faint")
            last_day = day
            fr.put(x + 5, ry, hhmm(t), "dim")
            fr.put(x + 11, ry, fit(text.replace("→", g["arrow"]), w - 13, g), "incident" if alarm else "fg")
        return
    body, ncol, per = panel_page(P, model, panel)
    shown = items[off:off + per]
    cw = w // ncol
    if panel == "a" and net_focus(model):     # name, processes, a bar of down + up, "↓212 ↑8.1"
        top = max((x[1] for x in items), default=0) or 1
        for i, (name, tot, n, d, u) in enumerate(shown):
            cx, ry = x + (i // body) * cw, y0 + 1 + i % body
            fr.put(cx + 2, ry, "%2d" % (off + i + 1), "faint", KEEP)
            nw = max(8, min(18, cw - 28))
            fr.put(cx + 5, ry, fit(name, nw, g), "fg", KEEP)
            fr.put(cx + 5 + nw + 1, ry, "%3d" % n, "faint", KEEP)
            rate = "↓%s ↑%s" % (mbps(d), mbps(u))
            bw = cw - (5 + nw + 5) - tw(rate) - 3
            if bw >= 3:
                bar = min(bw, max(1, int(round(tot / top * bw))))
                fr.put(cx + 5 + nw + 5, ry, (g["eighths"][5] if g["eighths"][8] == FULL else g["meter"]) * bar,
                       RES_HUE["net"] if caps.color != "none" else None, KEEP)
            fr.rput(cx + cw - 2, ry, rate, "fg", KEEP)
            if off + i == sel and focus:
                highlight(fr, cx, ry, cw, caps, g, True)
    elif panel == "a":
        top = max((gb for _, gb, _ in items), default=0) or 1
        for i, (name, gb, n) in enumerate(shown):
            cx, ry = x + (i // body) * cw, y0 + 1 + i % body
            fr.put(cx + 2, ry, "%2d" % (off + i + 1), "faint", KEEP)
            nw = max(8, min(18, cw - 24))
            fr.put(cx + 5, ry, fit(name, nw, g), "fg", KEEP)
            fr.put(cx + 5 + nw + 1, ry, "%3d" % n, "faint", KEEP)
            bw = cw - (5 + nw + 5) - 7
            if bw >= 3:
                bar = min(bw, max(1, int(round(gb / top * bw))))
                fr.put(cx + 5 + nw + 5, ry, (g["eighths"][5] if g["eighths"][8] == FULL else g["meter"]) * bar,
                       "app" if caps.color != "none" else None, KEEP)
            fr.rput(cx + cw - 2, ry, "%.1fG" % gb, "fg", KEEP)
            if off + i == sel and focus:
                highlight(fr, cx, ry, cw, caps, g, True)
    else:
        for i, (pid, cwd, gb, n, big) in enumerate(shown):
            ry = y0 + 1 + i
            fr.put(x + 2, ry, "%5.1fG" % gb, "fg", KEEP, BOLD)
            fr.put(x + 9, ry, fit(cwd, 18 if w >= 70 else 12, g), "fg", KEEP)
            xr = fr.put(x + (28 if w >= 70 else 22), ry, "%2d procs" % n, "faint", KEEP) + 2
            held = session_reservations(model, pid)
            tail = x + w - 2
            if held:
                text = "%.1fG %s" % (sum(r["segments"][-1][1] for r in held), held[0]["purpose"])
                if len(held) > 1:
                    text += " +%d" % (len(held) - 1)
                text = fit(text, max(8, min(30, w - (xr - x) - 12)), g)
                fr.rput(tail, ry, text, "dim", KEEP)
                tail -= tw(text) + 1
                fr.put(tail - 1, ry, g["sw"], None if caps.color == "none" else res_role(model, held[0]), KEEP)
                tail -= 3
            if big and tail - xr >= 6:
                fr.put(xr, ry, fit(big, tail - xr, g), "dim", KEEP)
            if off + i == sel and focus:
                highlight(fr, x, ry, w, caps, g, True)
    if len(items) > per or off:
        below = max(0, len(items) - off - per)
        text = ("%s %d above" % (g["up"], off) if off else "") + (" %s " % g["mid"] if off and below else "") + \
               ("%s %d more" % (g["down"], below) if below else "")
        if text:
            fr.put(x + 2, y0 + rows, text, "dim")


# ------------------------------------------------------------------ the second column (from 120 columns)
def draw_apps(fr, x, y, w, rows, model, caps, g):
    """The biggest apps of the current sample, two columns when there is room."""
    groups = (model.get("cur") or {}).get("groups") or []
    if not groups or rows <= 0:
        return
    ncol = 2 if w >= 72 and rows < len(groups) else 1
    cw = w // ncol
    top = max((gb for _, gb, _ in groups), default=0) or 1
    for i, (name, gb, n) in enumerate(groups[:rows * ncol]):
        cx, ry = x + (i // rows) * cw, y + i % rows
        fr.put(cx + 2, ry, "%2d" % (i + 1), "faint", KEEP)
        nw = max(8, min(18, cw - 24))
        fr.put(cx + 5, ry, fit(name, nw, g), "fg", KEEP)
        fr.put(cx + 5 + nw + 1, ry, "%3d" % n, "faint", KEEP)
        bw = cw - (5 + nw + 5) - 7
        if bw >= 3:
            bar = min(bw, max(1, int(round(gb / top * bw))))
            fr.put(cx + 5 + nw + 5, ry, (g["eighths"][5] if g["eighths"][8] == FULL else g["meter"]) * bar,
                   "app" if caps.color != "none" else None, KEEP)
        fr.rput(cx + cw - 2, ry, "%.1fG" % gb, "fg", KEEP)


def draw_sessions(fr, x, y, w, rows, model, caps, g):
    for i, (pid, cwd, gb, n, big) in enumerate(((model.get("cur") or {}).get("claude") or [])[:rows]):
        ry = y + i
        fr.put(x + 1, ry, "%5.1fG" % gb, "fg", KEEP, BOLD)
        fr.put(x + 8, ry, fit(cwd, 16, g), "fg")
        fr.put(x + 25, ry, "%2d procs" % n, "faint")
        if big:
            fr.rput(x + w - 2, ry, fit(big, max(w - 37, 4), g), "dim")


def draw_events(fr, x, y, w, rows, model, caps, g):
    last_day = None
    for i, (t, text, alarm) in enumerate(model.get("events", [])[:rows]):
        ry = y + i
        day = DAYS[_lt(t).tm_wday]
        fr.put(x + 1, ry, day if day != last_day else "   ", "faint")
        last_day = day
        fr.put(x + 5, ry, hhmm(t), "dim")
        fr.put(x + 11, ry, fit(text.replace("→", g["arrow"]), w - 13, g), "incident" if alarm else "fg")


def meter(fr, x, y, w, parts, total, g, caps):
    """One stacked bar: [(value, role)] of `total`."""
    mono = caps.color == "none"
    filled = 0
    for i, (v, role) in enumerate(parts):
        n = max(0, min(int(round(v / float(total) * w)), w - filled)) if total else 0
        fr.put(x + filled, y, (g["shades"][i % 4] if mono else g["meter"]) * n, None if mono else role)
        filled += n
    fr.put(x + filled, y, g["meterbg"] * max(w - filled, 0), "grid" if not mono else None)


def draw_right(fr, P, model, caps, g):
    """Now, Top apps, Claude sessions and Events in one box. What fits depends on the height alone:
    Events give way first, then Sessions, then Top apps shorten."""
    x, y, w, h = P["right"]
    c = model.get("cur")
    fr.box(x, y, w, h, g)
    fr.put(x + 2, y, " Now ", "fg", None, BOLD)
    if model.get("os"):
        fr.rput(x + w - 3, y, " %s " % fit(model["os"], w - 12, g), "dim")
    inner = h - 2
    if not c:
        fr.put(x + 2, y + 1, "No readings yet", "dim")
        return
    idle = c.get("idle")
    lin = c.get("linux")
    if lin is not None:  # 03 §3.9 (T3): Kernel, what is available, zram, the stall time on a server
        t = {lab: v for v, lab, _, _, _, _ in linux_tiles(c, g)}
        rows = [("App memory", "%.1f GB" % c["app"], "app")] + \
            ([("Compressed", "%.1f GB" % c["comp"], "comp")] if lin["comp"] else []) + \
            [("Kernel", "%.1f GB" % c["wired"], "wired"), ("Available", "%.1f of %.1f GB" % (c["free"], c["ram"]), None)]
        rows += [(lab, t[lab], "swap" if lab == "Swap / size" else None) for lab in ("zram / size", "Swap / size") if lab in t]
        rows.append(("Free disk", "%.0f GB" % c["disk"], None))
        rows += [("Stalled on memory" if lab == "Stalled" else lab, t[lab], None) for lab in ("Stalled", "of RAM available")
                 if lab in t]
    else:
        rows = [("App memory", "%.1f GB" % c["app"], "app"), ("Compressed", "%.1f GB" % c["comp"], "comp"),
                ("Wired", "%.1f GB" % c["wired"], "wired"), ("Free", "%.1f of %.0f GB" % (c["free"], c["ram"]), None),
                ("Swap used / size", "%.1f / %.0f GB" % (c["swap"], c["swap_total"]), "swap"),
                ("Free disk", "%.0f GB" % c["disk"], None)]
        if c.get("unowned") is not None:
            rows.append(("Not owned by a process", "%.1f GB" % c["unowned"], None))
    if lin is None or lin["desktop"]:
        rows.append(("Idle", (g["dash"] if idle is None else "%d min" % (idle // 60) if idle >= 120 else "%d s" % idle) +
                     ("" if c.get("display_on") is None else " %s display %s" % (g["mid"], "on" if c["display_on"] else "off")), None))
    meter(fr, x + 2, y + 1, w - 4, [(c["wired"], "wired"), (c["app"], "app"), (c["comp"], "comp"), (c["swap"], "swap")],
          c["ram"] + c["swap"], g, caps)
    shown = rows[:max(inner - 1, 0)]
    for i, (lab, val, role) in enumerate(shown):
        ry = y + 2 + i
        if role:
            fr.put(x + 2, ry, g["sw"], role if caps.color != "none" else None)
        fr.put(x + 4, ry, lab, "dim")
        fr.rput(x + w - 3, ry, val, "fg", KEEP, BOLD)
    rem = inner - 1 - len(shown)
    apps = sess = ev = 0
    if rem >= 21:
        apps, sess = 13, (6 if rem >= 32 else 4)
        ev = rem - apps - sess
    elif rem >= 17:
        apps, sess = rem - 4, 4
    elif rem >= 4:
        apps = rem
    yy = y + 2 + len(shown)
    if apps:
        section(fr, x, yy, w, g, "Top groups" if c.get("linux") is not None else "Top apps",
                "%d processes" % c["procs"] if c.get("procs") else None)
        draw_apps(fr, x + 1, yy + 1, w - 2, apps - 1, model, caps, g)
        yy += apps
    if sess:
        cl = c.get("claude") or []
        section(fr, x, yy, w, g, "Claude sessions", "%.1f GB in %d" % (sum(s[2] for s in cl), len(cl)) if cl else None)
        draw_sessions(fr, x + 1, yy + 1, w - 2, sess - 1, model, caps, g)
        yy += sess
    if ev:
        section(fr, x, yy, w, g, "Events")
        draw_events(fr, x + 1, yy + 1, w - 2, ev - 1, model, caps, g)
    if model.get("logger") == "silent" or model.get("stale"):   # not live: grey. Events are history.
        fr.restyle(x + 1, y + 1, w - 2, h - 2 - ev, "off")


# ------------------------------------------------------------------ dialogs: help and the cards
def _wrap(text, w):
    """Words into lines of at most w cells (never splits a word that fits a line)."""
    out, line = [], ""
    for word in text.split():
        if line and tw(line) + 1 + tw(word) > w:
            out.append(line)
            line = word
        else:
            line = (line + " " + word) if line else word
    if line:
        out.append(line)
    return out or [""]


def dialog(fr, g, caps, title, bw, bh, lines, hints):
    """One mechanism for every dialog (04 §3.8). Where the box fits with a margin under row 0 it is a
    box, centred, over the dimmed pane. Anywhere smaller it takes everything below row 0: no border,
    the title a rule in row 1, the hints on the key line, and its lines give way by priority (the
    highest number first; a paragraph as a whole). lines: [(priority, draw(fr, x, y, w, bg) or None,
    group)]. Works down to 40 x 10. Returns whether it was boxed."""
    W, H = fr.w, fr.h
    boxed = W >= bw + 2 and H >= bh + 3
    if boxed:
        x, y = (W - bw) // 2, max(1, (H - bh) // 2)
        fr.restyle(0, 1, W, H - 1, "off")
        fr.fill(x, y, bw, bh, " ", None, "bar")
        fr.box(x, y, bw, bh, g, "dim")
        fr.bg(x, y, bw, bh, "bar")
        fr.put(x + 2, y, " %s " % fit(title, bw - 6, g), "fg", "bar", BOLD)
        cx, cy, cw, n, bg, hy, hx, hend = x + 3, y + 1, bw - 6, bh - 3, "bar", y + bh - 2, x + 3, x + bw - 3
    else:
        fr.fill(0, 1, W, H - 1, " ", None, None)
        fr.hline(0, 1, W, g, "line")
        fr.put(1, 1, " %s " % fit(title, W - 6, g), "fg", None, BOLD)
        cx, cy, cw, n, bg, hy, hx, hend = 1, 2, W - 2, H - 3, None, H - 1, 1, W - 1
    lines = [tuple(l) + (None,) * (3 - len(l)) for l in lines]
    while len(lines) > n:
        worst = max(range(len(lines)), key=lambda i: (lines[i][0], i))
        if lines[worst][0] == 0:
            break
        group = lines[worst][2]
        lines = [l for i, l in enumerate(lines) if i != worst and (group is None or l[2] is not group)]
    for i, (_, fn, _) in enumerate(lines[:n]):
        if fn:
            fn(fr, cx, cy + i, cw, bg)
    for k, d in hints:
        if hx + tw(k) + tw(d) + 1 > hend:
            break
        if k:
            hx = fr.put(hx, hy, k, "fg", bg, BOLD) + 1
        hx = fr.put(hx, hy, d, "dim", bg) + 2
    return boxed


# ------------------------------------------------------------------ dialogs of the machines (04 §3.8)
CONNECT_WORDS = {
    "refused": "{h} answered, but sharing is off there. On {n}: sudo oomph share on (or the app's + › Share this Mac).",
    "turned_away": "{h} closed the connection right away. Sharing there is limited to the networks it was turned on "
                   "for: if {n} moved, run sudo oomph share on there.",
    "local_network_denied": "This terminal may not reach the local network: allow it in System Settings › Privacy & "
                            "Security › Local Network.",
    "timeout": "No answer from {h}. Is it awake and on this network?",
    "dns": "Can't find “{h}”.",
    "pair_failed": "That code wasn't accepted. Codes work once, for 10 minutes, and five wrong tries void them. Get a "
                   "new one there.",
    "too_many": "Twelve machines are connected. Disconnect one to add another.",
    "busy": "{n} has as many viewers as it serves at once. Try again in a minute.",
    "ssh": "ssh could not sign in to {h} without asking for something, and {b} never types a password. Try it in a "
           "terminal: ssh {t}",
    "identity_changed": "{h} answered with another key than the one shown: nothing was sent. Try again, and compare "
                        "the key with oomph share status there.",
    "revoked": "{n} no longer knows this computer: its access was revoked, or sharing was reset there. Pair again with "
               "a new code.",
    "bad_address": "That isn't an address. Type a host name, host:port or user@host, or paste a pairing link.",
    "ask": "Nothing was added. The pairing made just now was given back there and its code is used up: get a new one "
           "there to try again.",
}


def connect_message(code, target, detail="", side=None):
    """The connect dialog's words for what `oomph remote add --json` answered: the app's (01 §3.7's
    table), with "this Mac" read as "this computer"."""
    host = target[6:] if target.startswith("ssh://") else target
    host = host.rpartition("@")[2]
    # the app's ConnectInput.host and shortName (PARITY-3): brackets and port off, and only ".local" dropped, so
    # 10.0.4.23 stays itself and atlas.example.com is not cut to "atlas"
    v6 = re.match(r"^\[([^\]]+)\](?::\d{1,5})?$", host)
    h = v6.group(1) if v6 else host.split(":", 1)[0] if host.count(":") == 1 else host
    n = h[:-6] if h.endswith(".local") and len(h) > 6 else h
    b = BRAND or "?"
    if code == "not_oomph":
        if "@" in target or target.startswith("ssh://"):
            return ("{b} is not installed on {h}. Install it there, then try again." if "not installed" in detail
                    else "The {b} on {h} is too old for remote access. Update it there.").format(b=b, h=h)
        return "Something answers there, but it isn't %s." % b
    if code == "incompatible":
        return {"old": "{n}'s {b} is too old for remote access. Update it there.",
                "new": "{n}'s {b} is newer than this dashboard understands. Upgrade {b} here."}.get(
            side, "{n}'s {b} and this one can't talk to each other. Update the older one.").format(n=n, b=b)
    w = CONNECT_WORDS.get(code)
    if w:
        return w.format(h=h, n=n, t=target, b=b)
    return detail or "Connecting to %s failed." % h


def is_address(text):
    """A complete address by itself (04 §3.8): then nothing is completed and "as typed" is the
    highlighted row. An IPv4 or bracketed IPv6 literal, a name with a dot, user@host, a link."""
    t = text.strip()
    if t.startswith(("oomph://", "ssh://", "[")) or "@" in t:
        return True
    host = t.rsplit(":", 1)[0] if t.count(":") == 1 else t
    return "." in host.strip(".") or t.count(":") >= 2


def known_names(e):
    return [n for n in [e.get("label"), e.get("name"), e.get("host")] + list(e.get("addrs") or []) if isinstance(n, str) and n]


def connect_rows(text, known):
    """The rows under the address (04 §3.8): with nothing typed the Recents, else the machines of
    which a name, the host name or a remembered address starts with the text, then "as typed".
    Returns (rows, the row the highlight starts on): rows are ("known", entry, what matched) and
    ("typed", text)."""
    t = text.strip()
    if not t:
        rec = sorted((e for e in known if not e.get("pinned")), key=lambda e: -(_f(e.get("last_connected")) or 0))
        rows = [("known", e, label_of(e)) for e in rec[:5]]
        return rows, (0 if rows else None)
    low = t.lower()
    rows = []
    for e in known:
        hit = next((n for n in known_names(e) if n.lower().startswith(low)), None)
        if hit is not None:
            rows.append(("known", e, hit))
    rows = rows[:5] + [("typed", t)]
    return rows, (0 if len(rows) > 1 and not is_address(t) else len(rows) - 1)


def label_of(e):
    return e.get("label") or e.get("name") or e.get("host") or e.get("mid") or "?"


def _field(label, text, kw=10, fresh=False, cursor=True):
    """A text field: its label, the text (its tail, when longer), the cursor; a prefilled text
    that typing replaces is drawn selected."""
    def fn(fr, x, y, w, bg):
        fr.put(x, y, label, "dim", bg)
        room = max(1, w - kw - 1)
        g = GLYPHS["ascii" if fr.ascii_only else "unicode"]
        cells = cells_of(text, fr.ascii_only)
        shown = text if len(cells) <= room else g["ell"] + "".join(cells[-(room - 1):])
        if fresh and text:
            xx = fr.put(x + kw, y, shown, "fg", bg, REV)
        else:
            xx = fr.put(x + kw, y, shown, "fg", bg, BOLD)
        if cursor:
            fr.put(xx, y, " ", "fg", bg, REV if not (fresh and text) else 0)
    return fn


def _row(text, on, right=None, role="fg"):
    def fn(fr, x, y, w, bg):
        g = GLYPHS["ascii" if fr.ascii_only else "unicode"]
        text_, right_ = text, right
        if on:
            fr.put(x, y, g["sel"], "accent", bg, BOLD)
        r = tw(right_) + 2 if right_ else 0
        fr.put(x + 2, y, fit(text_, max(1, w - 2 - r), g), role, bg, BOLD if on else 0)
        if right_ and w - 2 - r > 8:
            fr.rput(x + w - 1, y, right_, "dim", bg)
    return fn


def _line(text, role="dim"):
    return lambda fr, x, y, w, bg: fr.put(x, y, fit(text, w, GLYPHS["ascii" if fr.ascii_only else "unicode"]),
                                          role, bg)


def _mpara(text, w, pri, role="dim"):
    """A paragraph of a machines' dialog: _para with the ASCII punctuation where it is needed."""
    group = object()
    return [(pri, _line(line, role), group) for line in _wrap(text, w)]


def _cw(fr, bw, bh):
    """The width a dialog's lines have: inside the box, or the whole pane where the box does not fit."""
    return bw - 6 if fr.w >= bw + 2 and fr.h >= bh + 3 else fr.w - 2


def _err(ov, cw=62):
    """The dialog's error line (warning colour), or what it is doing (busy)."""
    if ov.get("busy"):
        return [(0, _line(ov["busy"], "dim"))]
    if ov.get("error"):
        return [(0, _line(l, "warntx")) for l in _wrap(ov["error"], cw)[:3]]
    return []


def overlay_connect(fr, caps, g, model, ov):
    """+: Connect to a machine (01 §3.7, mockups 07 and 08)."""
    cw = _cw(fr, 68, 16)
    text = ov.get("text", "")
    rows, start = connect_rows(text, model.get("book") or [])
    sel = ov.get("sel") if ov.get("sel") is not None else start
    lines = [(9, None), (0, _field("Address", text, fresh=ov.get("fresh", False), cursor=not ov.get("busy"))), (9, None)]
    if rows:
        head = "Recents" if not text.strip() else "Matches"
        hint = "enter connects" if not text.strip() else \
            "tab completes %s enter connects as typed" % g["mid"] if rows[-1][0] == "typed" and sel == len(rows) - 1 \
            else "tab completes %s enter connects" % g["mid"]
        lines.append((0, lambda fr, x, y, w, bg: (fr.put(x, y, head, "dim", bg),
                                                  fr.rput(x + w - 1, y, hint, "faint", bg) if w > 40 else None)))
        for i, r in enumerate(rows):
            if r[0] == "typed":
                lines.append((0, _row("+ connect to “%s” as typed" % r[1], i == sel)))
                continue
            e = r[1]
            about = (" %s " % g["mid"]).join(x for x in (
                (e.get("addrs") or [None])[0] if (e.get("addrs") or [None])[0] != label_of(e) else None,
                e.get("os_version") or (e.get("os") == "linux" and "Linux") or None,
                "%.0f GB" % e["ram_gb"] if _f(e.get("ram_gb")) else None) if x)
            last = _f(e.get("last_connected"))
            right = when(last, model.get("wall", model["now"])) if last else None
            lines.append((0, _row("%-10s %s" % (label_of(e), about), i == sel, right)))
    lines += _err(ov, cw)
    if not (len(rows) > 1 and text.strip() and is_address(text)) and rows and rows[-1][0] == "typed" and not ov.get("error"):
        lines.append((6, _line("    a new machine asks for a pairing code once", "faint")))
    lines.append((8, None))
    lines += _mpara("Encrypted direct connection, TCP port 6674. Nothing is sent until you press enter. For SSH "
                   "instead, type ssh://user@host or user@host.", cw, 5)
    return dialog(fr, g, caps, "Connect to a machine", 68, 16, lines,
                  [("esc", "cancel"), ("enter", "connect"), ("tab", "complete"), (g["updown"], "choose"),
                   ("^D", "forget")])


def show_code(code):
    groups = [code[i:i + 4] for i in range(0, len(code), 4)] or [""]
    return "  -  ".join(groups)


def overlay_pair(fr, caps, g, model, ov):
    """The pairing code (01 mockup 09): the command to run there, three groups of four, the key."""
    cw = _cw(fr, 68, 16)
    target = ov.get("target", "")
    h = target.rpartition("@")[2]
    lines = [(9, None)]
    if ov.get("revoked"):
        lines += _mpara("%s no longer knows this computer: its access was revoked, or sharing was reset there. Ask it "
                       "for a new one-time code:" % h, cw, 3)
    else:
        lines += _mpara("First connection to this machine. Sharing must be on there; then ask it for a one-time code:",
                       cw, 3)
    lines += [(9, None), (0, lambda fr, x, y, w, bg: (fr.put(x + 2, y, "sudo oomph share pair", "fg", bg, BOLD),
                                                      fr.rput(x + w - 1, y, "^Y copies", "faint", bg) if w > 40 else None)),
              (9, None), (0, _field("Code", show_code(ov.get("code", "")), kw=8, cursor=not ov.get("busy")))]
    lines += _err(ov, cw)
    lines += [(8, None)]
    lines += _mpara("Works once, for 10 minutes. The code also proves that nobody sits in between: a wrong machine "
                   "cannot answer it.", cw, 4)
    if ov.get("fp_short"):
        lines += [(8, None), (2, _line("Key %s  same as oomph share status there" % ov["fp_short"], "dim"))]
    return dialog(fr, g, caps, "Pair with %s" % h, 68, 16, lines,
                  [("esc", "back"), ("enter", "pair"), ("^Y", "copy the command")])


def overlay_ssh(fr, caps, g, model, ov):
    """Through SSH the dialog carries the consent (01's mockup 37): the command that will run."""
    cw = _cw(fr, 68, 12)
    t = ov.get("target", "")
    user, _, host = t[6:].rpartition("@") if t.startswith("ssh://") else t.rpartition("@")
    who = user or "you"
    cmd = "ssh %s-- %s oomph serve --stdio" % ("-l %s " % user if user else "", host)
    lines = [(9, None), (0, _line("    " + cmd, "fg")), (9, None)]
    lines += _mpara("Whoever can sign in to %s as %s can read what %s logs there; no pairing code is asked."
                   % (host, who, BRAND or "?"), cw, 2)
    lines += [(9, None)] + _err(ov, cw)
    return dialog(fr, g, caps, "Connect to %s over SSH" % host, 68, 12, lines,
                  [("esc", "back"), ("enter", "connect")])


def overlay_ask(fr, caps, g, model, ov):
    """A known machine id with another key is a question, never a merge (01 §4.5, mockup 29)."""
    cw = _cw(fr, 68, 12)
    lab = ov.get("label") or "?"
    lines = [(9, None)]
    lines += _mpara("It reports the same machine id as %s, but has a different key or address. That is normal after "
                   "reinstalling %s or resetting sharing there, and for cloned systems." % (lab, BRAND or "?"), cw, 3)
    lines += [(9, None), (0, _row("Add separately", ov.get("sel", 0) == 0, "keeps both, in two tabs")),
              (0, _row("Replace %s" % lab, ov.get("sel", 0) == 1, "keeps its history, trusts the new key")), (9, None)]
    return dialog(fr, g, caps, "Same machine as %s?" % lab, 68, 12, lines,
                  [("esc", "cancel"), ("enter", "confirm"), (g["updown"], "choose")])


def overlay_name(fr, caps, g, model, ov):
    """After a pairing: the tab's name, prefilled with the host name (selected: typing replaces)."""
    cw = _cw(fr, 68, 10)
    lines = [(9, None)]
    if ov.get("about"):
        lines.append((3, _line(ov["about"], "dim")))
        lines.append((9, None))
    lines += [(0, _field("Tab name", ov.get("text", ""), fresh=ov.get("fresh", False))), (9, None)]
    if ov.get("other"):
        lines += _mpara("It is not a Mac: the app gives it a tab once it knows that system's words; here it is a tab "
                       "now.", cw, 4)
    title = ("Paired with %s" if ov.get("kind") == "name" else "Rename %s") % (ov.get("name") or "?")
    return dialog(fr, g, caps, title, 68, 10, lines,
                  [("esc", "keep the name" if ov.get("kind") == "name" else "cancel"),
                   ("enter", "add" if ov.get("kind") == "name" else "rename")])


def overlay_forget(fr, caps, g, model, ov):
    """X: forgetting deletes the token needed to tell the other side later, so it says what is true
    for this link (04 §3.7)."""
    cw = _cw(fr, 66, 12)
    lab = ov.get("label") or "?"
    me = (model.get("tabs") or [{}])[0].get("label") or "this computer"
    lines = [(9, None), (0, _line("Forget %s?" % lab, "fg")), (9, None)]
    lines += _mpara("Its history on this computer is deleted, and connecting again needs a new pairing code.", cw, 4)
    if ov.get("ssh"):
        lines += _mpara("It was reached over SSH: nothing is kept there.", cw, 3)
    elif ov.get("connected"):
        lines += _mpara("%s is told to forget this computer." % lab, cw, 3)
    else:
        lines += _mpara("%s cannot be reached now, so it is not told: this computer stays in its list of paired machines "
                       "until `sudo oomph share revoke %s` is run there." % (lab, me), cw, 3)
    lines.append((9, None))
    return dialog(fr, g, caps, "Forget this machine", 66, 12, lines, [("esc", "keep"), ("n", "keep"), ("y", "forget")])


ATTENTION_TEXT = {
    "identity_changed": ("Its key changed.", "{n} answers with a different key than the one pinned when it was paired. "
                         "That is normal after reinstalling {b} or resetting sharing there. It is also what another "
                         "machine in its place would look like. Nothing is sent to it until you decide."),
    "revoked": ("Its access was revoked.", "{n} no longer knows this computer: its access was revoked, or sharing was "
                "reset there. Pair again with a new code from {n}."),
    "incompatible": ("Its {b} can't talk to this one.", "{n}'s {b} and this one don't speak the same version of the "
                     "protocol. Update the older one."),
    "ssh": ("SSH can't sign in.", "ssh could not sign in to {h} without asking for something, and {b} never types a "
            "password. Try it in a terminal: ssh {t}"),
    "refused": ("Sharing is off there.", "{n} answered, but sharing is off there. On {n}: sudo oomph share on."),
    "turned_away": ("Sharing is off there.", "{n} closed the connection right away. Sharing there is limited to the "
                    "networks it was turned on for: if {n} moved, run sudo oomph share on there."),
    "blocked": ("Blocked by macOS.", "If this terminal app is not allowed on the local network (System Settings › "
                "Privacy & Security › Local Network), that is the cause."),
}


def attention_keys(cause, ssh=False):
    """The ways out of a "what happened" card, each a key of its own."""
    k = []
    if cause in ("identity_changed", "revoked") and not ssh:
        k.append(("p", "pair again"))
    if cause in ("ssh", "refused", "turned_away", "blocked", "incompatible", "attention"):
        k.append(("r", "try again"))
    return k + [("X", "forget")]


def overlay_attention(fr, caps, g, model, ov):
    """enter on a tab with an orange capsule: 01's callout as a card (04 §3.7, mockup)."""
    cw = _cw(fr, 68, 16)
    sel = model.get("sel", 0)
    t, v = model["tabs"][sel], tab_views(model)[sel]
    lab = t.get("label") or "?"
    head, body = ATTENTION_TEXT.get(v["cause"], ("It needs attention.", "{n} can't be reached the usual way."))
    target = t.get("addr") or lab
    body = body.format(n=lab, h=target.rpartition("@")[2], t=target, b=BRAND or "?")
    head = head.format(b=BRAND or "?")
    lines = [(9, None), (0, _line(head, "fg")), (9, None)] + _mpara(body, cw, 3) + [(9, None)]
    known = _f(t.get("known"))
    lines.append((4, _line("Last data %s; what was received stays here." % (when(known, model["now"]) if known else "never"),
                           "dim")))
    keys = attention_keys(v["cause"], t.get("transport") == "ssh")
    return dialog(fr, g, caps, "%s needs attention" % lab, 68, 16, lines + [(9, None)], [("esc", "close")] + keys)


def list_rows_machines(model, filt):
    """The machine list's rows: (index, tab) of the tabs whose name or address contains the filter."""
    f = filt.strip().lower()
    return [(i, t) for i, t in enumerate(model["tabs"])
            if not f or f in (t.get("label") or "").lower() or f in (t.get("addr") or "").lower()]


def overlay_list(fr, caps, g, model, ov):
    """0: every machine in one list, with its address and state in words (04 §3.7)."""
    views = tab_views(model)
    rows = list_rows_machines(model, ov.get("filter", ""))
    sel = max(0, min(ov.get("sel", 0), len(rows) - 1))
    n = max(1, (fr.h - 8) if fr.w >= 74 and fr.h >= 24 else fr.h - 6)
    off = max(0, min(sel - n + 1, len(rows) - n)) if sel >= n else 0
    lines = [(9, None), (0, _field("Filter", ov.get("filter", ""), kw=8)), (9, None)]
    mono = caps.color == "none"
    for k, (i, t) in enumerate(rows[off:off + n]):
        v = views[i]

        def fn(fr, x, y, w, bg, i=i, t=t, v=v, on=(off + k == sel)):
            if on:
                fr.put(x, y, g["sel"], "accent", bg, BOLD)
            fr.rput(x + 4, y, str(i + 1), "fg", bg)
            xx = fr.put(x + 6, y, g["marks"][v["mark"]], None if mono else MARK_ROLE[v["mark"]], bg)
            if v["badge"]:
                fr.put(xx, y, "!", None if mono else "crit", bg, BOLD)
            words = state_words(t, v)
            fr.put(x + 9, y, fit(t.get("label") or "?", 14, g), "fg", bg, BOLD if on else 0)
            if w > 44:
                fr.put(x + 24, y, fit(t.get("addr") or "", max(4, w - 26 - tw(words) - 2), g), "dim", bg)
            fr.rput(x + w - 1, y, fit(words, max(4, w - 26), g), "dim" if v["live"] else "warntx" if v["attention"]
                    else "dim", bg)
        lines.append((0, fn))
    if not rows:
        lines.append((0, _line("  no machine matches", "faint")))
    return dialog(fr, g, caps, "Machines", 74, min(24, max(10, len(rows) + 8)), lines,
                  [("esc", "close"), ("enter", "show"), (g["updown"], "choose"), ("", "type to filter")])


def machine_help(g):
    """The help's third page: the machines' keys and marks."""
    m = g["marks"]
    keys = [("Machines", None), ("1%s9  0" % g["dash"], "a tab %s every machine" % g["mid"]),
            ("tab  n p", "next %s previous tab" % g["mid"]), ("+", "connect to a machine"),
            ("x  u", "disconnect %s undo" % g["mid"]), ("X", "forget it"), ("r", "retry now"), ("R", "rename the tab"),
            ("enter", "what happened there")]
    marks = [("Marks", None), ([(m["ok"], "ok"), (m["warn"], "warn"), (m["crit"], "crit")], "normal, warning, critical"),
             ([(m["silent"], "faint")], "its logger is silent"), ([(m["busy"], "accent")], "connecting, catching up"),
             ([(m["off"], "faint")], "not connected"), ([(m["att"], "warntx")], "needs attention"),
             ([("!", "crit")], "an incident is open there"), ([(g["miss"] * 2, "faint")], "not received")]
    return keys, marks


def _text(text, role="fg", fl=0):
    return lambda fr, x, y, w, bg: fr.put(x, y, fit(text, w, GLYPHS["ascii" if fr.ascii_only else "unicode"]), role, bg, fl)


def _para(text, w, pri, role="dim"):
    group = object()
    return [(pri, _text(line, role), group) for line in _wrap(text, w)]


def _kv(k, v, role="fg", kw=11):
    def fn(fr, x, y, w, bg):
        fr.put(x, y, k, "dim", bg)
        fr.put(x + kw, y, fit(v, w - kw), role, bg)
    return fn


def help_pages(g, model):
    """The help (04 §3.10), built from what this build has: the keys of T1, inspect and the mouse
    (T1b), no machines. Returns (left column, right column, 'what you see' rows)."""
    A, U = g["arrows"], g["updown"]
    left = [("Chart", None), ("%s %s" % (A[0], A[1]), "longer %s shorter" % g["mid"]),
            ("t  T", "cycle spans %s back" % g["mid"]), ("i", "inspect a moment"), ("", ""),
            ("Panels", None), ("a", "top apps"), ("s", "Claude sessions"), ("e", "events"),
            ("enter", "its processes"), ("", ""),
            ("General", None), ("?  F1", "help %s next page" % g["mid"]), ("esc", "close %s back" % g["mid"]),
            ("q  ctrl-c", "quit")]
    right = [("Lists", None), (U[1], "into Reservations"), (U[0], "into Incidents"),
             ("%s %s  j k" % (U[0], U[1]), "move in the list"), ("space", "the other list"),
             ("pgup pgdn", "a page"), ("home end", "first %s last row" % g["mid"]), ("enter", "details"),
             ("o", "open the report"), ("y", "copy its path"),
             ("Terminal", None), ("ctrl-o", "mouse on %s off" % g["mid"]), ("ctrl-l", "redraw"), ("ctrl-z", "suspend")]
    w = "net" in (model.get("avail") or ())     # the four resources (02 §3.7.12): the tiles' keys open the left
    left = [("Resources", None), ("m c g d" + (" w" if w else ""), "one alone, with the plot"),   # column; w: the
            ("M C G D" + (" W" if w else ""), "add %s remove" % g["mid"]), ("", "")] + left   # network (NET 12.16)
    away = model.get("os", "").startswith("macOS") or "os" not in model
    see = [("Chart", None),
           ([(g["sw"], role) for _, role in series_words(model.get("cur"))], "%s, stacked; %s is the RAM" % (
               ", ".join(n for n, _ in series_words(model.get("cur"))), g["ram"][1]))]
    if away:
        see.append(([(g["legend_away"], "dim")], "away: idle for 5 min, screen locked or display off"))
    see += [([(g["hatch"], "hatch")], "no data: asleep or off, or the logger was not running"),
            ([(g["inc"], "incident")], "an incident began here"),
            ("Reserved by agents", None),
            ([(g["eighths"][5] * 2, "r0"), (" ", None), (g["queued"] * 2, "r3")],
             "a block per reservation; height is GB; %s is waiting" % g["queued"]),
            ([(g["swq"], "r3"), (" ", None), (g["sw"], "r0")], "waiting %s granted; a dimmed row has ended" % g["mid"]),
            ("Incidents", None),
            ([(g["dot"], "incident"), (" ", None), (g["odot"], "faint")], "still open %s closed" % g["mid"])]
    return left, right, see


def help_entries(g, model):
    """Both pages (three with machines) as one column, for the full-pane form that scrolls."""
    left, right, see = help_pages(g, model)
    more = []
    if model.get("tabs"):
        keys, marks = machine_help(g)
        more = [("", "")] + keys + marks
    return [e for e in left + right if e != ("", "")] + [("", ""), ("What you see", None)] + see + more


def help_count(model):
    """How many pages the boxed help has: keys, what you see, and with machines their keys and marks."""
    return 3 if model.get("tabs") else 2


def overlay_help(fr, caps, g, model, ui, ov):
    """? opens the keys; ? again turns to "What you see". Where the box does not fit, both pages are
    one column that scrolls."""
    left, right, see = help_pages(g, model)
    mono = caps.color == "none"

    def entry(k, d, kw):
        def fn(fr, x, y, w, bg):
            if d is None:
                fr.put(x, y, k, "accent" if not mono else None, bg, BOLD)
            elif isinstance(k, list):
                xx = x
                for text, role in k:
                    xx = fr.put(xx, y, text, None if mono else role, bg)
                fr.put(x + kw, y, fit(d, w - kw, g), "fg", bg)
            elif k or d:
                fr.put(x, y, k, "fg", bg, BOLD)
                fr.put(x + kw, y, fit(d, w - kw, g), "dim", bg)
        return fn

    if fr.w >= 76 and fr.h >= 24:
        page, npages = ov.get("page", 1), help_count(model)
        if page == 3:
            keys, marks = machine_help(g)

            def row3(i):
                def fn(fr, x, y, w, bg):
                    if i < len(keys):
                        entry(keys[i][0], keys[i][1], 11)(fr, x, y, 34, bg)
                    if i < len(marks):
                        entry(marks[i][0], marks[i][1], 4)(fr, x + 36, y, w - 36, bg)
                return fn
            rows = [(1, row3(i)) for i in range(15)]
        elif page == 1:
            def row(i):
                def fn(fr, x, y, w, bg):
                    if i < len(left):
                        entry(left[i][0], left[i][1], 11)(fr, x, y, 34, bg)
                    if i < len(right):
                        entry(right[i][0], right[i][1], 11)(fr, x + 36, y, w - 36, bg)
                return fn
            rows = [(1, row(i)) for i in range(15)]
        else:
            rows = [(1, entry(k, d, 8)) for k, d in see] + [(1, None)] * (15 - len(see))
        lines = [(9, None)] + rows + [(8, None), (5, _text(ui.get("detected") or "", "faint"))]
        nxt = page % npages + 1
        return dialog(fr, g, caps, ("Keys", "What you see", "Machines")[page - 1], 74, 21, lines,
                      [("esc", "close"), ("?", ("keys", "what you see", "machines")[nxt - 1]),
                       ("", "page %d of %d" % (page, npages))])
    entries = help_entries(g, model)
    n = fr.h - 3
    off = max(0, min(ov.get("off", 0), len(entries) - n))
    lines = [(1, entry(k, d, 12 if not isinstance(k, list) else 6)) for k, d in entries[off:off + n]]
    pos = "%d%s%d of %d" % (off + 1, g["dash"], min(off + n, len(entries)), len(entries))
    return dialog(fr, g, caps, "Help", 74, 21, lines, [("esc", "close"), (g["updown"], "scroll"), ("", pos)])


def help_rows(fr_w, fr_h, g, model):
    """How many entries the scrolling help has, and how many fit (the loop clamps its offset)."""
    return len(help_entries(g, model)), fr_h - 3


def selected(model, ui):
    """The reservation or incident the selection is on, by list: (kind, item) or (None, None)."""
    f = ui.get("focus")
    if f == "res":
        seq = res_seq(model)[0]
        i = ui.get("res_sel", 0)
        return ("res", seq[i]) if 0 <= i < len(seq) else (None, None)
    if f == "inc":
        incs = model["incidents"]
        i = ui.get("inc_sel", 0)
        return ("inc", incs[i]) if 0 <= i < len(incs) else (None, None)
    if f == "panel" and ui.get("panel") in ("a", "s"):
        items = panel_items(model, ui["panel"])
        i = ui.get("panel_sel", 0)
        return (ui["panel"], items[i]) if 0 <= i < len(items) else (None, None)
    return None, None


def _holder_text(r):
    kind = {"session": "Claude session", "run": "oomph run", "process": "process"}.get(r.get("holder") or "", r.get("holder"))
    if not kind:
        return "unknown"
    return "%s (pid %d)" % (kind, r["pid"]) if r.get("pid") else str(kind)


def card_res(fr, caps, g, model, r):
    """enter on a reservation: the app's ReservationCard. For a waiting one: what it waits for."""
    now = model["now"]
    waiting, granted, _ = ordered_res(model["res"])
    mono = caps.color == "none"
    gb = r["segments"][-1][1]

    amounts = amounts_text(r, rv_pool(model))
    mem = r.get("mem", True)      # memory facts only where it holds memory

    def head(fr, x, y, w, bg):
        fr.put(x, y, g["sw"] if r.get("granted") is not None else g["swq"], None if mono else res_role(model, r), bg)
        fr.put(x + 2, y, fit("%s  %s" % (amounts, r["purpose"]), w - 2, g), "fg", bg, BOLD)
    project = r.get("project") if isinstance(r.get("project"), str) else None
    lines = [(9, None), (0, head), (8, None)]
    if project:
        lines.append((1, _kv("Project", project)))
    lines.append((2, _kv("Holder", _holder_text(r))))
    lines += res_card_lines(r, now, fr, g)   # the vector card (02 §3.4.5): each resource besides memory, its advice
    if len(r["segments"]) > 1:
        lines.append((3, _kv("Sizes", (" %s " % g["arrow"]).join(
            "%s %s" % (gfmt(s_gb), hhmm(t)) for t, s_gb in r["segments"][-4:]))))
    if r.get("ended") is not None:
        lines.append((0, _kv("Ended", "%s at %s" % ((r.get("outcome") or "ended").replace("_", " "), hhmm(r["ended"])))))
        if mem:
            lines.append((1, _kv("Peak", "%.1f GB" % _gb(r.get("peak")))))
        if r.get("granted") is not None:
            lines.append((2, _kv("Ran", "%s, after waiting %s" % (ago(r["ended"] - r["granted"]),
                                                                     ago(r["granted"] - r["requested"])))))
    elif r.get("granted") is None:
        ahead = [w_ for w_ in waiting if _queue_key(w_) < _queue_key(r)]
        # ahead of it: those that wait for a resource it asks for too (02 §6.4)
        ahead = [w_ for w_ in ahead if any(holds(w_, k) and holds(r, k) for k in BAND_RES)]
        st = model.get("ledger_state") or {}
        owed = sum(max(0.0, x_["segments"][-1][1] - _gb(x_.get("used"))) for x_ in granted)
        lines.append((0, _kv("Waiting", "%s, %s" % (ago(now - r["requested"]), "first in the queue" if not ahead else
                                                    "behind %d in the queue" % len(ahead)), "warntx")))
        if r.get("waiting"):     # what it waits for (02 §3.4.6): "Waits for  CPU and disk"
            lines.append((0, _kv("Waits for", _and([RES_WORD[k] for k in r["waiting"]]), "warntx")))
        if mem and isinstance(st.get("free_gb"), (int, float)) and isinstance(st.get("margin_gb"), (int, float)):
            avail = st["free_gb"] - owed - st["margin_gb"]
            lines += [(1, _kv("Needs", "%.1f GB; %.1f GB can be granted now" % (gb, max(0.0, avail)))),
                      (2, _kv("", "%.1f GB free, %.1f GB still owed to grants, %.1f GB margin"
                              % (st["free_gb"], owed, st["margin_gb"]), "dim"))]
        elif mem:
            lines.append((1, _kv("Needs", "%.1f GB" % gb)))
        lines.append((3, _kv("Ahead", "nobody: it is granted as soon as it fits" if not ahead else
                             ", ".join("%s %s" % (a["purpose"], amounts_text(a)) for a in ahead[:3]) +
                             (" %s" % g["ell"] if len(ahead) > 3 else ""))))
        if granted and mem:
            big = sorted(granted, key=lambda x_: -x_["segments"][-1][1])
            lines.append((2, _kv("Holding", ", ".join("%s %s" % (x_["purpose"], gfmt(x_["segments"][-1][1]))
                                                      for x_ in big[:3]) + (" %s" % g["ell"] if len(big) > 3 else ""))))
    else:
        if mem:
            lines.append((0, _kv("Using", "%.1f GB now %s peak %.1f GB" % (_gb(r.get("used")), g["mid"],
                                                                         _gb(r.get("peak"))))))
        lines.append((1, _kv("Granted", "%s, after waiting %s" % (hhmm(r["granted"]), ago(r["granted"] - r["requested"])))))
        if r.get("expires") is not None:
            lines.append((1, _kv("Expires", "in %s, unless its holder renews it" % left_of(r["expires"] - now))))
    lines += [(4, _kv("Requested", "%s as %s" % (time.strftime("%H:%M:%S", _lt(r["requested"])), r.get("id") or "?"))),
              (9, None)]
    return dialog(fr, g, caps, "Reservation", 76, len(lines) + 3, lines,
                  [("esc", "close"), (g["updown"], "previous %s next" % g["mid"])])


def res_card_lines(r, now, fr, g):
    """A reservation card's lines for its cores, its disk space and its advice (the app's ReservationCard)."""
    out = []
    live = r.get("ended") is None and r.get("granted") is not None
    if r.get("cpu") is not None:
        out.append((1, _kv("Cores", cores_words(r["cpu"]) + (" %s using %s" % (g["mid"], cores_words(r["cpu_used"]))
                                                            if live and r.get("cpu_used") is not None else ""))))
    if r.get("disk") is not None:
        out.append((1, _kv("Disk", "%s on %s" % (amt_g(r["disk"]), mid_fit(r.get("pool_name") or r.get("pool") or "?",
                                                                          24)) +
                           (" %s wrote %s" % (g["mid"], amt_g(r["disk_w"])) if live and r.get("disk_w") is not None else ""))))
    if holds(r, "net"):         # NET 12.15: its rate and volume, what it moved and when it should be done
        fig = use_figure(r, "net", now) if live else None
        out.append((1, _kv("Network", " · ".join(net_amounts(r)) +
                           (" %s %s" % (g["mid"], fig) if fig else "") +
                           (" %s unmanaged: the line has no figure" % g["mid"] if r.get("net_unmanaged") else ""))))
    for k, (f, since) in sorted((r.get("flags") or {}).items()) if live else ():
        out.append((0, _kv("Advice", advice_words(k, f, since, now), "warntx")))
    return out


def advice_words(k, f, since, now):
    """Reservation.adviceWords: "over on CPU since 13:26: its processes use more than it got", "idle on CPU for
    12 min: it could be released"."""
    if f == "idle":
        return "idle on %s%s: it could be released or made smaller" % (RES_WORD[k], " for " + duration(now - since)
                                                                      if since is not None else "")
    return "over on %s%s: %s" % (RES_WORD[k], " since " + hhmm(since) if since is not None else "",
                                 "it wrote more than it reserved" if k == "disk" else "it uses more than it got")


def card_inc(fr, caps, g, model, inc):
    """enter on an incident: the summary of its incident.json, in place."""
    now = model["now"]
    end = now if inc["open"] or inc.get("end") is None else inc["end"]
    head = "%s %s %s%s" % (day_hhmm(inc["start"]), g["mid"], "open " if inc["open"] else "", ago(end - inc["start"]))
    lines = [(9, None), (0, _text(head, "incident" if inc["open"] else "fg", BOLD)), (8, None)]
    reasons = inc.get("reasons") or ([inc["desc"]] if inc.get("desc") else [])
    for i, d in enumerate(reasons[:3]):
        lines.append((0 if i == 0 else 1, _kv("Triggers" if i == 0 else "", d, "incident")))
    s = inc.get("summary") or {}
    peak = []
    if s.get("peak_pressure"):
        peak.append("%s%s" % (s["peak_pressure"], " at %s" % s["peak_at"][11:16] if isinstance(s.get("peak_at"), str)
                              and len(s["peak_at"]) >= 16 else ""))
    if isinstance(s.get("max_swap_used_gb"), (int, float)):
        peak.append("swap %.1f of %.1f GB" % (s["max_swap_used_gb"], _gb(s.get("max_swap_total_gb"))))
    if peak:
        lines.append((1, _kv("Peak", (" %s " % g["mid"]).join(peak))))
    if inc.get("kills"):
        mk = s.get("most_killed") or []
        lines.append((1, _kv("Killed", "%d%s" % (inc["kills"], (": " + ", ".join("%s %d" % kv for kv in mk[:3])) if mk else
                                                 ""))))
    if s.get("risers"):
        lines.append((2, _kv("Grew most", (" %s " % g["mid"]).join("%s +%.1fG" % kv for kv in s["risers"][:3]))))
    if s.get("on_top"):
        lines.append((2, _kv("On top", (" %s " % g["mid"]).join("%s %.1fG" % kv for kv in s["on_top"][:4]))))
    if s.get("sessions"):
        lines.append((3, _kv("Sessions", (" %s " % g["mid"]).join("%s %.1fG" % kv for kv in s["sessions"][:2]))))
    res = []                                    # the other resources' peaks (1.9.5): only where recorded
    if s.get("cpu") is not None:
        res.append("cores %.1f%s" % (s["cpu"], " of %d" % s["cpu_n"] if s.get("cpu_n") else ""))
    if s.get("gpu_util") is not None:
        res.append("GPU %.0f %% of full speed" % s["gpu_util"])
    elif s.get("gpu_busy") is not None:
        res.append("GPU busy %.0f %%" % s["gpu_busy"])
    if s.get("data_free") is not None:
        res.append("Data %.1f GB free" % s["data_free"])
    if res:
        lines.append((3, _kv("Resources", (" %s " % g["mid"]).join(res))))
    if isinstance(s.get("away_fraction"), (int, float)):
        lines.append((4, _kv("Away", "%d %% of the time" % round(100 * s["away_fraction"]))))
    if inc.get("report"):
        lines.append((5, _kv("Report", inc["report"], "dim")))
    elif inc["open"]:
        lines.append((5, _kv("Report", "written when it closes", "dim")))
    lines.append((9, None))
    return dialog(fr, g, caps, "Incident %s" % inc["id"], 76, len(lines) + 3, lines,
                  [("esc", "close"), ("o", "open the report"), ("y", "copy its path")])


def card_procs(fr, caps, g, model, kind, item):
    """enter on an app or a Claude session: its processes among the 25 biggest of the sample, and
    for a session what it holds reserved."""
    procs = (model.get("cur") or {}).get("top") or []
    if kind == "a" and len(item) == 5:          # a name on the internet line: its processes there (NET 12.16)
        name, _, n, d, u = item
        mine = [p for p in (model.get("cur") or {}).get("top_net") or [] if p[1] == name or p[4] == name]
        lines = [(9, None), (0, _text("↓%s ↑%s Mbit/s in %d process%s" % (mbps(d), mbps(u), n, "" if n == 1 else "es"), "fg", BOLD)), (8, None)]
        for p in mine[:8]:
            lines.append((1, _kv("↓%s ↑%s" % (mbps(p[2]), mbps(p[3])), "%s  (pid %d)" % (p[1], p[0]), "fg", 14)))
        if not mine:
            lines.append((1, _text("none among the busiest processes of the last sample", "dim")))
        lines.append((9, None))
        return dialog(fr, g, caps, fit(name, 60, g), 76, len(lines) + 3, lines,
                      [("esc", "close"), (g["updown"], "previous %s next" % g["mid"])])
    if kind == "a":
        name, gb, n = item
        title, mine = name, [p for p in procs if p[3] == name]
        head = "%.1f GB in %d process%s" % (gb, n, "" if n == 1 else "es")
    else:
        pid, cwd, gb, n, _ = item
        title, mine = cwd, [p for p in procs if p[4] == pid]
        head = "%.1f GB in %d process%s %s session pid %d" % (gb, n, "" if n == 1 else "es", g["mid"], pid)
    lines = [(9, None), (0, _text(head, "fg", BOLD)), (8, None)]
    for p in mine[:12]:
        lines.append((1, _kv("%6.2fG" % p[2], "%s  (pid %d)" % (p[1], p[0]), "fg", 9)))
    if not mine:
        lines.append((1, _text("none among the 25 biggest processes of the last sample", "dim")))
    elif len(mine) > 12:
        lines.append((2, _text("%d more among the 25 biggest" % (len(mine) - 12), "dim")))
    if kind == "s":
        held = session_reservations(model, pid)
        if held:
            lines.append((3, None))
            for r in held[:4]:
                lines.append((3, _kv("Reserved", "%s %s" % (gfmt(r["segments"][-1][1]), r["purpose"]), "fg")))
    lines.append((9, None))
    return dialog(fr, g, caps, fit(title, 60, g), 76, len(lines) + 3, lines,
                  [("esc", "close"), (g["updown"], "previous %s next" % g["mid"])])


# ------------------------------------------------------------------ inspect: the keyboard's hover card (04 §3.9)


ChartEv = collections.namedtuple("ChartEv", "t kind text alarming kills top seconds")
ChartEv.__doc__ = """One line of events.jsonl as the app's ChartEvent has it (a tuple: the inspector keeps thousands)."""


def hover_series(cur):
    """The hover's and the readout's series, top to bottom, (name, point key): on Linux in its words, only
    those the machine has (series_words)."""
    if (cur or {}).get("linux") is None:
        return HOVER_SERIES
    have = dict((role, n) for n, role in series_words(cur))
    return tuple((have[k], k) for k in ("app", "comp", "wired", "swap") if k in have)


def inspect_geometry(model, ui, P):
    """(mapper, its inverse, first, plot width, the cursor's column) while inspecting."""
    now = model["now"]
    first = model.get("first") or (model["pts"][0]["t"] if model["pts"] else now)
    f, finv = mapper(now, first, SPANS[ui["span"]])
    W = P["plot_w"]
    t = (ui.get("inspect") or {}).get("t", now)
    col = max(0, min(W - 1, int(f(t) * W))) if f(t) < 1 else W - 1
    return f, finv, first, W, col


def inspect_info(model, ui, P, max_res=6):
    f, finv, first, W, col = inspect_geometry(model, ui, P)
    cur = model.get("cur")
    lin = (cur or {}).get("linux") is not None
    return hover_info(model["pts"], model["gaps"], model["incidents"], model.get("cevents") or [], model.get("blocks") or [],
                      model["now"], first, f, (col + 0.5) / W, 1.0 / W, max_res=max_res, series=hover_series(cur),
                      avail_of=model.get("ram") if lin else None), col


def inspect_at(ui, model, P, col):
    """The cursor to column `col` (clamped); it remembers the time in the middle of that column, so it
    stays on that time when the span changes."""
    f, finv, first, W, _ = inspect_geometry(model, ui, P)
    col = max(0, min(W - 1, col))
    ui["inspect"] = {"t": model["now"] if col == W - 1 else finv((col + 0.5) / W)}
    return ui


def inspect_key(ui, key, model, P):
    """A key while inspecting (04 §3.9): ← → by a column, shift-← → (or < >) by ten, home / end the oldest
    column and now, enter selects the incident or reservation under the cursor and leaves, esc (or i)
    leaves. Returns True when the key was the inspector's."""
    col = inspect_geometry(model, ui, P)[4]
    step = {"left": -1, "right": 1, "shift-left": -10, "shift-right": 10, "<": -10, ">": 10}
    if key in step:
        inspect_at(ui, model, P, col + step[key])
    elif key in ("home", "end"):
        inspect_at(ui, model, P, 0 if key == "home" else P["plot_w"] - 1)
    elif key in ("esc", "i"):
        ui.pop("inspect", None)
    elif key == "enter":
        info, _ = inspect_info(model, ui, P)
        ui.pop("inspect", None)
        return inspect_select(ui, model, P, info)
    else:
        return False
    return True


def inspect_select(ui, model, P, info):
    """enter: the incident under the cursor (the newest), else the reservation, selected in its list."""
    e0, e1 = info["t0"], info["t1"]
    for i, inc in enumerate(model["incidents"]):
        if inc["start"] <= e1 and (inc["end"] if inc.get("end") is not None else model["now"]) >= e0 and P["I"]:
            ui.update(focus="inc", inc_sel=i)
            press(ui, "noop", model, P)
            return True
    seq = res_seq(model)[0]
    for i, r in enumerate(seq):
        end = r["ended"] if r.get("ended") is not None else model["now"]
        if r["requested"] <= e1 and end >= e0 and P["R"]:
            ui.update(focus="res", res_sel=i)
            press(ui, "noop", model, P)
            return True
    ui["note"] = ("nothing to select there", "dim")
    return True


def _readout_lines(info, model, g, caps, nw=11):
    """The readout as two groups of (priority, [(text, role)] parts), the lower the number the longer a
    line stays: the readings (one series a line, the peak against the RAM, away, no data), and what
    happened (incidents, reservations, events). nw: the width of the series' names."""
    mono = caps.color == "none"
    left, right = [], []
    for k, (name, lo, hi) in enumerate(info["readings"]):
        role = {"App": "app", "Compressed": "comp", "Wired": "wired", "Kernel": "wired", "Swap": "swap"}[name]
        a, b = "%.1f" % lo, "%.1f" % hi
        left.append((1 + k + (3 if name == "Swap" and hi == 0 else 0),
                     [(g["sw"] + " ", None if mono else role), (name.ljust(nw), "fg"),
                      ("%s GB" % (b if a == b else "%s to %s" % (a, b)), "fg")]))
    if info["readings"] and info.get("avail"):   # Linux (03 §3.9): what was available, in place of the peak
        a, b = "%.1f" % info["avail"][0], "%.1f" % info["avail"][1]
        left.append((5, [("available %s GB" % (b if a == b else "%s to %s" % (a, b)), "dim")] +
                     ([(" %s away" % g["mid"], "dim")] if info["away"] else [])))
    elif info["readings"]:
        ram = model.get("ram") or 0
        left.append((5, [("%s %.1f%s GB" % ("peak" if info["samples"] > 1 else "all four", info["peak"],
                                            " of %.0f" % ram if ram else ""),
                          "crit" if ram and info["peak"] > ram else "dim")] +
                     ([(" %s away" % g["mid"], "dim")] if info["away"] else [])))
    if info["no_data"]:
        left.append((2, [(info["no_data"], "dim")]))
    if not info["readings"] and not info["no_data"]:
        left.append((2, [("no readings here", "dim")]))
    for t in info["incidents"][:2]:
        right.append((1, [(g["dot"] + " ", "incident"), (t, "incident")]))
    for i, (r, color) in enumerate(info["reserved"]):
        right.append((3 + i, [(g["sw"] + " ", None if mono else color), (r, "fg")]))
    if info["more_reserved"]:
        right.append((9, [("+ %d more reserved" % info["more_reserved"], "faint")]))
    for i, (t, alarm) in enumerate(info["events"]):
        right.append((4 + i, [(g["mid"] + " ", "faint"), (t, "incident" if alarm else "fg")]))
    if info["more_events"]:
        right.append((10, [("+ %d more kinds of events" % info["more_events"], "faint")]))
    return left, right


def _fit_lines(lines, n):
    """At most n lines, the highest priorities giving way first (the last of equals first); the order kept."""
    lines = list(lines)
    while len(lines) > max(n, 0):
        worst = max(range(len(lines)), key=lambda i: (lines[i][0], i))
        del lines[worst]
    return [parts for _, parts in lines]


def _draw_parts(fr, x, y, w, parts, g, bg=KEEP):
    end = x + w
    for text, role in parts:
        if x >= end:
            break
        x = fr.put(x, y, fit(text, end - x, g), role, bg)
    return x


def _readings_count(info):
    return "%d readings in this column" % info["samples"] if info["samples"] > 1 else \
        "1 reading" if info["samples"] == 1 else "no reading"


def draw_inspect(fr, model, ui, P, caps, g):
    """The cursor on the plot and the strip, and the readout: docked where the lists are, so the chart,
    its time axis and the strip stay in view (from 72 columns in two columns: the readings, and what
    happened); a floating card on the side away from the cursor where the pane has no list area. The
    readout is hover_info's, the app's hover card."""
    info, col = inspect_info(model, ui, P)
    x0 = P["plot_x"]
    fr.flag(x0 + col, P["plot_y"], 1, P["plot_h"], REV)
    if P["S"]:
        fr.flag(x0 + col, P["strip_y"], 1, P["S"], REV)
    fr.put(x0 + col, P["axis_y"], g["up"], "accent", KEEP, BOLD)
    y0, rows, where = panel_area(P)
    lw = P["lw"]
    if where == "lists":
        fr.fill(1, y0 + 1, lw - 2, rows, " ", None, None)
        for yy in range(y0 + 1, y0 + 1 + rows):
            fr.put(0, yy, g["v"], "line")
            fr.put(lw - 1, yy, g["v"], "line")
        right = "%s %s %s" % (info["ago"], g["mid"], _readings_count(info))
        if tw(right) + tw(info["when"]) + 20 > lw:
            right = info["ago"]
        section(fr, 0, y0, lw, g, "Inspect %s %s" % (g["mid"], info["when"]) if lw >= 64 else info["when"], right)
        left, rest = _readout_lines(info, model, g, caps)
        if lw >= 72:
            lw_ = min(36, (lw - 4) // 2)
            for i, parts in enumerate(_fit_lines(left, rows)):
                _draw_parts(fr, 2, y0 + 1 + i, lw_, parts, g)
            for i, parts in enumerate(_fit_lines(rest, rows)):
                _draw_parts(fr, 2 + lw_ + 2, y0 + 1 + i, lw - 6 - lw_, parts, g)
        else:
            for i, parts in enumerate(_fit_lines(left + [(p + 0.5, x) for p, x in rest], rows)):
                _draw_parts(fr, 2, y0 + 1 + i, lw - 4, parts, g)
        return info
    left, rest = _readout_lines(info, model, g, caps, nw=11)
    right_side = col < P["plot_w"] // 2                 # the app's card changes sides at the middle
    side = (lw - 1) - (x0 + col + 2) if right_side else (x0 + col - 1) - 1
    cw = max(20, min(40, side))
    room = P["axis_y"] - P["plot_y"] + 1                # from the plot's top to the time axis: the strip stays
    body = _fit_lines([(0, [(_readings_count(info) + " %s " % g["mid"] + info["ago"], "dim")])] + left +
                      [(p + 0.5, x) for p, x in rest], room - 2)
    ch = len(body) + 2
    cx = x0 + col + 2 if right_side else x0 + col - 1 - cw
    cx, cy = max(1, min(cx, lw - 1 - cw)), P["plot_y"]
    fr.fill(cx, cy, cw, ch, " ", None, "bar")
    fr.box(cx, cy, cw, ch, g, "dim")
    fr.bg(cx, cy, cw, ch, "bar")
    fr.put(cx + 2, cy, " %s " % fit(info["when"], cw - 6, g), "fg", "bar", BOLD)
    for i, parts in enumerate(body):
        _draw_parts(fr, cx + 2, cy + 1 + i, cw - 4, parts, g, "bar")
    return info


# ------------------------------------------------------------------ the mouse (04 §3.10): buttons and the wheel, no motion
def chart_title(model):
    """The title draw_body puts in the chart's top edge: the focused resource's word, else Memory."""
    return RES_WORDS[rv_shown(model)[1]]


def span_hits(P, ui, g, w=None, title="Memory"):
    """[(span key, first column, last column)] of the span selector in the chart's top edge, after `title` as
    draw_chart_head draws it (VIEW-4: " CPU " is 3 cells narrower than " Memory ")."""
    x, w = 0, P["lw"] if w is None else w
    cx = x + 2
    if title and w >= 100:
        cx += tw(" %s " % title) + 1
    labels = [(k, " %s " % (g["inf"] if k == "inf" else k)) for k in SPAN_ORDER]
    if cx + sum(len(lab) for _, lab in labels) > x + w - 2:
        labels = [(k, "%s%s%s" % (g["more_l"], lab.strip(), g["more_r"])) for k, lab in labels if k == ui["span"]]
    out = []
    for key, lab in labels:
        out.append((key, cx, cx + tw(lab) - 1))
        cx += tw(lab)
    return out


def mouse(ui, model, P, g, button, x, y):
    """A button pressed at cell (x, y), 0-based. Returns what the program must do beyond `ui`:
    ("span", key), ("card",) or None. Left button: a span in the chart's edge chooses it; the plot, the
    strip or the time axis inspects that column; a row of a list or a panel selects it, and a click
    on the selected row opens it; a list's caption moves into it. The wheel over the chart changes the
    span (up: shorter), over a list or a panel scrolls it."""
    wheel = button & 64
    if button & 32:                                  # motion: never asked for
        return None
    px, pw = P["plot_x"], P["plot_w"]
    in_chart_cols = px <= x < px + pw
    chart_rows = [P["box_y"], P["axis_y"]] + list(range(P["plot_y"], P["plot_y"] + P["plot_h"])) + \
        (list(range(P["strip_y"], P["strip_y"] + P["S"])) if P["S"] else [])
    if x >= P["lw"]:
        return None
    if wheel:
        up = button & 1 == 0
        if y in chart_rows or (y == P["cap_y"] and P["S"]):
            i = SPAN_ORDER.index(ui["span"]) + (1 if up else -1)
            if 0 <= i < len(SPAN_ORDER):
                return ("span", SPAN_ORDER[i])
            return None
        key = "up" if up else "down"
        if ui.get("panel"):
            press(ui, key, model, P)
        elif P["R"] and P["list_y"] <= y < P["list_y"] + P["R"]:
            ui["focus"] = "res"
            ui.setdefault("res_sel", 0)
            press(ui, key, model, P)
        elif P["I"] and P["inc_y"] <= y < P["inc_y"] + P["I"]:
            ui["focus"] = "inc"
            ui.setdefault("inc_sel", 0)
            press(ui, key, model, P)
        return None
    if button & 3 != 0:                              # the middle and right buttons do nothing
        return None
    if y == P["box_y"]:
        for key, a, b in span_hits(P, ui, g, title=chart_title(model)):
            if a <= x <= b:
                return ("span", key)
        return None
    if y in chart_rows and in_chart_cols:
        if ui.get("panel"):                          # the readout takes the panel's place
            press(ui, "esc", model, P)
        inspect_at(ui, model, P, x - px)
        return None
    ui.pop("inspect", None)
    if ui.get("panel"):
        y0, rows, _ = panel_area(P)
        if ui["panel"] in ("a", "s") and y0 < y <= y0 + rows:
            items = panel_items(model, ui["panel"])
            body, ncol, per = panel_page(P, model, ui["panel"])
            cw = (P["lw"] - 2) // ncol
            i = ui.get("panel_off", 0) + (y - y0 - 1) + body * min(ncol - 1, max(0, (x - 1) // max(cw, 1)))
            if (y - y0 - 1) < body and 0 <= i < len(items):
                again = ui.get("focus") == "panel" and ui.get("panel_sel") == i
                ui.update(focus="panel", panel_sel=i)
                return ("card",) if again else None
        return None
    if P["R"] and P["list_y"] <= y < P["list_y"] + P["R"]:
        rows = list_rows(model, P["R"], ui)[0]
        k = y - P["list_y"]
        if k < len(rows):
            row = rows[k]
            if row[0] == "res":
                again = ui.get("focus") == "res" and ui.get("res_sel") == row[2]
                ui.update(focus="res", res_sel=row[2])
                return ("card",) if again else None
            if row[0] == "other":                     # "On other resources": its words are all there is
                return None
            ui["focus"] = "res"                       # "n more": into the list, at the first not shown
            ui["res_sel"] = row[1] + k
            press(ui, "noop", model, P)
        return None
    if P["I"] and P["inc_y"] <= y < P["inc_y"] + P["I"]:
        off = min(ui.get("inc_off", 0), max(len(model["incidents"]) - P["I"], 0))
        i = off + y - P["inc_y"]
        if i < len(model["incidents"]):
            again = ui.get("focus") == "inc" and ui.get("inc_sel") == i
            ui.update(focus="inc", inc_sel=i, inc_off=off)
            return ("card",) if again else None
        return None
    for cap, want in ((P["cap_y"], "res"), (P["inc_cap_y"], "inc")):
        if cap is not None and y == cap:
            press(ui, "esc", model, P)
            press(ui, "down" if want == "res" else "up", model, P)
            if ui.get("focus") != want:
                press(ui, "space", model, P)
            return None
    return None


# ------------------------------------------------------------------ the frame
def keys_main(g, model):
    """The hints of the key line, most useful first. While pressure is not normal or an incident is
    open, `s sessions` moves up: "what is using the memory?" is the question then."""
    cur = model.get("cur") or {}
    hot = cur.get("pressure") not in (None, "Normal") or any(i["open"] for i in model["incidents"])
    apps = "groups" if (model.get("cur") or {}).get("linux") is not None else "apps"
    k = [("q", "quit"), ("?", "help"), ("a", apps)]
    if hot:
        k.append(("s", "sessions"))
    k += [(g["arrows"], "span"), (g["updown"], "select")]
    if not hot:
        k.append(("s", "sessions"))
    k += [("e", "events"), ("i", "inspect")]
    if not model.get("tabs"):
        return k
    sel = model.get("sel", 0)
    t, v = model["tabs"][sel], tab_views(model)[sel]
    on = model.get("engine") == "on"
    if several(model):
        k.insert(k.index((g["updown"], "select")) + 1, ("tab", "machine"))
    if t.get("local") or v["live"] or v["phase"] == "grace":
        return k + ([("+", "add")] if on else [])
    lead = [("q", "quit"), ("?", "help")]
    if v["attention"]:
        lead.append(("enter", "what happened"))
    elif v["retry"] and on:
        lead.append(("r", "retry now"))
    lead += [("x", "disconnect"), ("X", "forget")] if on else []
    rest = [x for x in k if x[0] not in ("q", "?")]
    return lead + [x for x in rest if x[0] == "tab"] + ([("+", "add")] if on else []) + [x for x in rest if x[0] != "tab"]


def keys_of(g, model, ui, P):
    """The key line of the mode the dashboard is in; every mode but the plain view starts with esc
    and where it leads."""
    if ui.get("inspect"):
        A = g["arrows"]
        return [("esc", "back"), (A, "move"), ("shift-" + A, "by 10"), ("home end", "oldest %s now" % g["mid"]),
                ("t", "span"), ("enter", "select"), ("q", "quit")]
    if ui.get("panel"):
        where = panel_area(P)[2]
        k = [("esc", where)]
        apps = "groups" if (model.get("cur") or {}).get("linux") is not None else "apps"
        k += [(p, {"a": apps, "s": "sessions", "e": "events"}[p]) for p in "ase" if p != ui["panel"]]
        if ui["panel"] == "e":
            k.append((g["updown"], "scroll"))
        else:
            k += [(g["updown"], "select"), ("enter", "its processes")]
        return k + [("q", "quit"), ("?", "help")]
    f = ui.get("focus")
    if f in ("res", "inc"):
        k = [("esc", "deselect"), (g["updown"], "move")]
        other = "inc" if f == "res" else "res"
        if (P["I"] if other == "inc" else P["R"]) and (model["incidents"] if other == "inc" else model["res"]):
            k.append(("space", "incidents" if other == "inc" else "reservations"))
        k.append(("enter", "details"))
        if f == "inc":
            k += [("o", "report"), ("y", "copy path")]
        return k
    return keys_main(g, model)


def status_of(model, g, ui=None):
    """(text, role) at the right of the key line, in the app's words."""
    ui = ui or {}
    if ui.get("note"):
        return ui["note"][0], ui["note"][1]
    if model.get("status"):
        return model["status"], model.get("status_role", "faint")
    for i in model["incidents"]:
        if i["open"]:
            return "Incident open %s %s" % (g["mid"], ago(model["now"] - i["start"])), "crit"
    if model.get("remote"):              # another machine: the machine line says how it is
        return None, "faint"
    if ui.get("readonly"):
        return ui["readonly"], "warntx"
    lg = model.get("logger")
    if lg == "off":
        return model.get("off_text") or "Logging is off", "warntx"
    if lg == "silent":
        return "Logger not reporting since %s" % hhmm(model.get("logger_t") or model["now"]), "warntx"
    if several(model):                   # the machine line says it
        return None, "faint"
    return "Logging every %d s" % (model.get("interval") or 30), "faint"


def draw_footer(fr, y, g, status, keys, status_role="faint", must=("a",)):
    """The key line. The status sits at its right; hints give way from the right. The status never
    displaces a hint named in `must`: where both do not fit, the status goes."""
    def shown(limit):
        out, x = [], 1
        for k, d in keys:
            if x + tw(k) + len(d) + 1 > limit:
                break
            out.append((k, d))
            x += tw(k) + len(d) + 3
        return out
    want = [k for k, _ in keys if k in must]
    # a status that would displace a must-hint gives way, first to its head ("Logging is off: sudo …" says
    # "Logging is off": a long install path dropped the whole note at 80 columns), then entirely
    for st in ((status, status.split(":", 1)[0]) if status and ":" in status else (status,)):
        limit = fr.w - (tw(st) + 3 if st else 1)
        if not st or not any(k not in [s[0] for s in shown(limit)] for k in want):
            status = st
            break
    else:
        status, limit = None, fr.w - 1
    x = 1
    for k, d in shown(limit):
        x = fr.put(x, y, k, "fg", None, BOLD)
        x = fr.put(x + 1, y, d, "dim") + 2
    if status:
        fr.rput(fr.w - 2, y, fit(status, fr.w - 2, g), status_role)


def too_small(W, H, caps):
    fr = Frame(W, H, caps.glyphs == "ascii", caps.glyphs == "cp437")
    lines = ["oomph top", "needs 40 x 10", "this is %d x %d" % (W, H)]
    for i, text in enumerate(lines):
        fr.put(max((W - len(text)) // 2, 0), max(H // 2 - 1, 0) + i, text, "fg" if i == 0 else "dim", None,
               BOLD if i == 0 else 0)
    return fr


def layout(model, W, H):
    """The row plan for this model at this size (its slow facts: reservations and incidents on record;
    with the resources on, how many small rows the selection asks for)."""
    return plan(W, H, has_res=bool(model["res"]), has_inc=bool(model["incidents"]), mline=several(model),
                spark=len(rv_others(model)))


def rv_shown(model):
    """(the resources shown, the focus) with the resources on, over the tiles this machine has."""
    rv = model.get("rv") or {}
    return selection_shown(rv.get("sel") or ["memory"], rv.get("focus"), model.get("avail") or available(None))


def rv_others(model):
    """The shown resources other than the focus, in tile order: the small rows under the plot."""
    shown, focus = rv_shown(model)
    return [r for r in shown if r != focus]


def render(model, W, H, caps, ui):
    """The whole frame: a pure function of the model, the size, the terminal's capabilities and the
    ui state ({"span": "24h"} and, while running, the selection, the panel, the dialog, a note).
    model: see oomph_top.load_model. The frame's `yhold` is what the loop keeps for the next one."""
    g = GLYPHS[caps.glyphs]
    if W < 40 or H < 10:
        return too_small(W, H, caps)
    fr = Frame(W, H, caps.glyphs == "ascii", caps.glyphs == "cp437")
    P = layout(model, W, H)
    if model.get("tabs"):
        machine_tabs(fr, model, caps, g)
        if P["mline"]:
            machine_line(fr, 1, model, caps, g)
    else:
        tab_bar(fr, model, caps, g)
    if P["stats"]:
        draw_tiles(fr, 1, P["stats_y"], W - 2, model, g, caps, P["stats"])
        if model.get("logger") == "silent" or model.get("stale"):   # readings that are not live: greyed
            fr.restyle(0, P["stats_y"], W, P["stats"], "off")
    draw_body(fr, P, model, ui, caps, g)
    if ui.get("inspect"):
        draw_inspect(fr, model, ui, P, caps, g)
    if P["wide"]:
        draw_right(fr, P, model, caps, g)
    status, srole = status_of(model, g, ui)
    keys = keys_of(g, model, ui, P)
    ov = ui.get("overlay")
    if ov:
        boxed = draw_overlay(fr, model, ui, ov, caps, g)
        if not boxed:
            return fr                           # its hints are on the key line
        fr.fill(0, H - 1, W, 1, " ", None, None)
        keys = [("esc", "close")]
    draw_footer(fr, H - 1, g, status, keys, srole,          # (a note just asked for is shown even so)
                must=("esc",) if keys[0][0] == "esc" else () if ui.get("note") else ("a",))
    if ov:
        fr.restyle(0, H - 1, W, 1, "off")
    return fr


def draw_overlay(fr, model, ui, ov, caps, g):
    kind = ov.get("kind")
    if kind == "help":
        return overlay_help(fr, caps, g, model, ui, ov)
    machine_dialogs = {"connect": overlay_connect, "pair": overlay_pair, "ssh": overlay_ssh, "ask": overlay_ask,
                       "name": overlay_name, "rename": overlay_name, "forget": overlay_forget,
                       "attention": overlay_attention, "list": overlay_list}
    if kind in machine_dialogs and (model.get("tabs") or kind == "connect"):
        return machine_dialogs[kind](fr, caps, g, model, ov)
    if kind == "inc":
        inc = next((i for i in model["incidents"] if i["id"] == ov.get("id")), None)
        if inc:
            return card_inc(fr, caps, g, model, inc)
    elif kind == "res":
        r = next((r for r in model["res"] if r["key"] == ov.get("key")), None)
        if r:
            return card_res(fr, caps, g, model, r)
    elif kind in ("a", "s"):
        items = panel_items(model, kind)
        item = next((x for x in items if (x[0] == ov.get("id"))), None)
        if item:
            return card_procs(fr, caps, g, model, kind, item)
    return dialog(fr, g, caps, "Gone", 60, 6, [(9, None), (0, _text("This is no longer in the data.", "dim")), (9, None)],
                  [("esc", "close")])


def draw_body(fr, P, model, ui, caps, g):
    """The chart box: span selector and legend, plot, time axis, the reservation strip, the lists (or
    the panel that took their place)."""
    lw = P["lw"]
    x0, pw, ph = P["plot_x"], P["plot_w"], P["plot_h"]
    for yy in range(P["box_y"] + 1, P["bottom_y"]):
        fr.put(0, yy, g["v"], "line")
        fr.put(lw - 1, yy, g["v"], "line")
    fr.hline(0, P["bottom_y"], lw, g, "line", g["bl"], g["br"])
    miss = False
    if model.get("missing"):
        f, _ = mapper(model["now"], model.get("first") or model["now"], SPANS[ui["span"]])
        miss = any(f(b) > 0 for a, b, k in model["missing"])
    focus = rv_shown(model)[1]
    draw_chart_head(fr, 0, P["box_y"], lw, ui, caps, g, RES_WORDS[focus], miss, values=legend_values(model, focus))
    if focus == "memory":
        gridcols = draw_plot(fr, x0, P["plot_y"], pw, ph, model, ui, caps, g)
    elif focus == "net":
        gridcols = draw_netplot(fr, x0, P["plot_y"], pw, ph, model, ui, caps, g)
    else:
        gridcols = draw_rplot(fr, x0, P["plot_y"], pw, ph, model, ui, caps, g, focus)
    for i, r in enumerate(rv_others(model)[:P["spark_n"]]):
        draw_spark(fr, x0, P["spark_y"] + i, pw, model, ui, caps, g, r)
    if P["spark_n"]:            # the time axis goes under the small rows, which took the plot's label row
        now_, first = model["now"], model.get("first") or (model["pts"][0]["t"] if model["pts"] else model["now"])
        f_, _ = mapper(now_, first, SPANS[ui["span"]])
        for x, text in axis_labels(f_, pw, now_, log=SPANS[ui["span"]] is None):
            cx = min(max(int(round(x * pw)) - len(text) // 2, 0), pw - len(text))
            fr.put(x0 + cx, P["axis_y"], text, "dim")
    now = model["now"]
    rows, n_live, n_wait = list_rows(model, P["R"], ui)
    if P["cap_y"] is not None:
        live = [r for r in model["res"] if r.get("ended") is None]
        reserved = sum(r["segments"][-1][1] for r in live if r.get("granted") is not None)
        n24 = sum(1 for r in model["res"] if (r["ended"] if r.get("ended") is not None else now) >= now - 86400)
        shown = rv_shown(model)[0]          # the shown resources' grants, summed (02 §3.7.7)
        summary = caption_text(rv_split(live, shown)[0], shown, n24)
        if model.get("stale"):           # another machine's, not connected: said once, as of when (01 §3.5)
            summary = "as of %s: %.1f GB reserved" % (hhmm(model.get("known") or now), reserved)
        room = lw - 2 - (24 if lw >= 64 else 14)
        if not model.get("stale"):     # too long beside the title: the last parts give way
            parts = summary.split(" %s " % g["mid"])
            while len(parts) > 1 and tw((" %s " % g["mid"]).join(parts)) + 4 > room:
                parts.pop()
            summary = (" %s " % g["mid"]).join(parts)
        elif tw(summary) + 4 > room:      # too long beside the title: the count gives way
            summary = summary.split(" %s " % g["mid"])[0]
        hidden = n_live - sum(1 for r in rows if r[0] == "res" and r[1].get("ended") is None)
        if hidden and not any(r[0] == "more" for r in rows):         # no list at all: the caption counts
            summary = "%d granted%s %s %s" % (n_live - n_wait, " %s %d waiting" % (g["mid"], n_wait) if n_wait else "",
                                             g["mid"], summary.split(" %s " % g["mid"])[0])
        section(fr, 0, P["cap_y"], lw, g, "Reserved by agents" if lw >= 64 else "Reserved", summary)
        if P["S"]:
            draw_bands(fr, x0, P["strip_y"], pw, P["S"], model, ui, caps, g, gridcols)
    if P["R"]:
        draw_res_rows(fr, 1, P["list_y"], lw - 2, rows, model, caps, g, ui)
    if P["I"]:
        incs = model["incidents"]
        n = model.get("incidents_90d", len(incs))
        off = min(ui.get("inc_off", 0), max(len(incs) - P["I"], 0))
        right = "%d in 90 days" % n
        if n > P["I"] or off:
            last = min(off + P["I"], len(incs))
            right = "%d%s%d of %s %s" % (off + 1, g["dash"], last, right, g["down"] if last < n else g["up"])
        section(fr, 0, P["inc_cap_y"], lw, g, "Incidents", right)
        draw_incident_rows(fr, 1, P["inc_y"], lw - 2, incs[off:off + P["I"]], model, caps, g, ui, off)
    if ui.get("panel") and not ui.get("inspect"):
        draw_panel(fr, model, ui, P, caps, g)


# ------------------------------------------------------------------ the writer: two frames → bytes
