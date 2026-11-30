"""oomph's reports (CLI-A-4, 1.16): the summary of a window (summarize, _Summary, _Risers), the HTML report and its
chart, CSS and script (render_html, incident_html, report_views, _View), the events' words in it, and the report and
html commands. Kept apart from oomph.py so that the hook, check, the MCP server and the ledger child, which never
draw a report, neither compile nor hold it: oomph.py forwards these names here on first use. oomph's own names are
read as oomph.name, at the time of use (a remote report rebinds the log folder and the clock). Standard library only."""
import datetime
import html
import json
import os
import pwd
import shutil
import subprocess
import sys
import time

import oomph  # (loaded already: this module is oomph's sibling, imported from it)


# ---------------------------------------------------------------- summarize
class _Risers:
    """First, peak (and when) and last size per app group or process, folded one sample at
    a time: the state grows with the names seen, not with the samples."""

    def __init__(self, key):
        self.key, self.rows = key, {}

    def add(self, s):
        groups = self.key == "groups"
        for p in s.get(self.key) or []:
            k = p["name"] if groups else "%s [%s]" % (p["name"], p["pid"])
            r = self.rows.get(k)
            if r is None:   # first, peak, peak t, last, process, peak cores, peak % of the GPU
                r = self.rows[k] = [p["mb"], -1, None, None, None, None, None]
            r[3] = p["mb"]
            if not groups:
                r[4] = (p["pid"], p["name"], p.get("ppid"), p.get("uid"))
            if p["mb"] > r[1]:
                r[1], r[2] = p["mb"], s["t"]
            if s.get("cpu") is not None:        # a sample of 1.9.1 or newer: a rate it omits is zero
                r[5] = _more(r[5], p["cpu"] if oomph._finite(p.get("cpu")) else 0.0)
            if s.get("gpu"):
                r[6] = _more(r[6], p["gpu"] if oomph._finite(p.get("gpu")) else 0.0)

    def result(self, limit=10):
        rows = []
        for k, (first, peak, peak_t, last, proc, cpu, gpu) in self.rows.items():
            if peak_t is None:
                continue
            r = {"name": k, "first_mb": first, "peak_mb": peak, "last_mb": last,
                 "rise_mb": peak - first, "peak_iso": oomph._hm(peak_t)}
            if proc:
                r.update(pid=proc[0], proc=proc[1], ppid=proc[2], uid=proc[3])
            if cpu is not None:
                r["cpu_peak"] = round(cpu, 2)
            if gpu is not None:
                r["gpu_peak"] = round(gpu, 1)
            rows.append(r)
        rows.sort(key=lambda r: (r["rise_mb"], r["peak_mb"]), reverse=True)
        return rows[:limit] if limit else rows


def _risers(samples, key, limit=10):
    f = _Risers(key)
    for s in samples:
        f.add(s)
    return f.result(limit)


def _more(a, b):
    """max() as a fold: the first of equal values wins, as with max() over a list."""
    return b if a is None or b > a else a


def _less(a, b):
    return b if a is None or b < a else a


def _peak_key(s):
    return (s.get("pressure", 0), s.get("swap_used_gb", 0), s.get("app_gb", 0) + s.get("compressed_gb", 0))


def _rows(x, n, keep):
    """The first n rows of a top_cpu / top_gpu / top_io list, with the named fields only."""
    return [{k: r[k] for k in keep if k in r} for r in (x if isinstance(x, list) else [])[:n] if isinstance(r, dict)]


def by_names(rows, field, n=5):
    """A top_cpu / top_gpu list as [{"name", field, "n"}]: a name's processes added up and counted,
    the biggest first (a sample older than `cpu_names`, or the GPU's few rows)."""
    out = {}
    for r in rows if isinstance(rows, list) else ():
        if isinstance(r, dict) and oomph._finite(r.get(field)):
            a = out.setdefault(str(r.get("name") or "?")[:64], [0.0, 0])
            a[0] += r[field]
            a[1] += 1
    return [{"name": k, field: round(v[0], 2), "n": v[1]} for k, v in sorted(out.items(), key=lambda kv: -kv[1][0])[:n]]


def names_text(rows, field, fmt):
    """`yes ×14 11.8, cc1plus ×3 2.4`: grouped rows in words, a count only where a name has several."""
    return ", ".join("%s%s %s" % (r.get("name", "?"), " ×%d" % r["n"] if oomph._finite(r.get("n")) and r["n"] > 1 else "",
                                  fmt % (r.get(field) or 0)) for r in rows if isinstance(r, dict))


class _Summary:
    """summarize() as a fold over samples: one pass, holding a few numbers, the peak sample
    and the risers, so a long incident is summarised in bounded memory."""

    def __init__(self):
        self.n = self.kills = self.away = 0
        self.cg_kills = None  # Linux: victims at a cgroup's own limit (03 §6.3)
        self.avail = self.psi = None  # Linux: the least available, the most stall time (03 §3.9, L3)
        self.first = self.last = self.peak = self.onset = None
        self.swap = self.swap_total = self.disk = self.used = self.unowned = self.stall = None
        self.groups, self.top = _Risers("groups"), _Risers("top")
        self.cpu = self.gpu_util = self.gpu_busy = None   # (value, sample) of each peak
        self.cpu_n = self.gpu_mem = None
        self.free = {}       # pool id -> lowest free GB
        self.writers = {}    # process name -> [peak MB/s written, when]
        self.net = {}        # "down" / "up" -> (peak Mbit/s of internet traffic, sample) (NET, 1.15); "if_down" /
        #                      "if_up": the same from totals-only samples (src "if"), whose figure holds the LAN too

    def add(self, s):
        self.n += 1
        if self.first is None:
            self.first = s
        self.last = s
        if self.peak is None or _peak_key(s) > _peak_key(self.peak):
            self.peak = s
        if self.onset is None and (s.get("pressure", 0) >= 2 or s.get("jetsam_kills")):
            self.onset = s
        self.kills += s.get("jetsam_kills", 0)
        if isinstance(s.get("cgroup_kills"), int):
            self.cg_kills = (self.cg_kills or 0) + s["cgroup_kills"]
        if s.get("os") == "linux":
            av = oomph.available_gb(s)
            if av is not None:
                self.avail = _less(self.avail, av)
            p = s.get("psi") if isinstance(s.get("psi"), dict) else {}
            if oomph._finite(p.get("mem_some")):
                self.psi = _more(self.psi, p["mem_some"])
        self.away += oomph.is_away(s)
        self.swap = _more(self.swap, s.get("swap_used_gb", 0))
        self.swap_total = _more(self.swap_total, s.get("swap_total_gb", 0))
        self.disk = _less(self.disk, s.get("disk_free_gb", 0))
        self.used = _more(self.used, s.get("app_gb", 0) + s.get("compressed_gb", 0))
        u = oomph.unowned_gb(s)
        if u is not None:
            self.unowned = _more(self.unowned, u)
        self.stall = _more(self.stall, s.get("stall", 0))
        self.groups.add(s)
        self.top.add(s)
        c = oomph.cpu_busy(s)
        if c:
            if self.cpu is None or c[0] > self.cpu[0]:
                self.cpu = (c[0], s)
            self.cpu_n = c[1] or self.cpu_n
        g = oomph.gpu_reading(s)
        if g:
            if g[0] == "util" and (self.gpu_util is None or g[1] > self.gpu_util[0]):
                self.gpu_util = (g[1], s)
            elif g[0] == "busy" and (self.gpu_busy is None or g[1] > self.gpu_busy[0]):
                self.gpu_busy = (g[1], s)
            if g[2] is not None:
                self.gpu_mem = _more(self.gpu_mem, g[2])
        for p in oomph.disk_pools_of(s):
            if p["id"] in self.free or len(self.free) < 32:      # (bounded: a mirror's odd ids add no more)
                self.free[p["id"]] = _less(self.free.get(p["id"]), p["free_gb"])
        nb = s.get("net") if isinstance(s.get("net"), dict) else None
        for d in ("down", "up") if nb else ():
            v, k = nb.get(d + "_mbps"), d if nb.get("src") == "flows" else "if_" + d
            if oomph._finite(v) and v >= 0 and (k not in self.net or v > self.net[k][0]):
                self.net[k] = (v, s)
        for w in s.get("top_io") or () if isinstance(s.get("top_io"), list) else ():
            if isinstance(w, dict) and oomph._finite(w.get("w")) and isinstance(w.get("name"), str):
                k = w["name"][:64]
                if k in self.writers or len(self.writers) < 500:
                    r = self.writers.setdefault(k, [0.0, s["t"]])
                    if w["w"] > r[0]:
                        r[0], r[1] = w["w"], s["t"]

    def result(self, events):
        if not self.n:
            return {"samples": 0}
        peak, onset, stall = self.peak, self.onset, self.stall
        reasons = {}
        killed = {}
        victims = []
        for e in events:
            if e.get("kind") == "jetsam":
                for r, n in (e.get("reasons") or {}).items():
                    reasons[r] = reasons.get(r, 0) + n
                for k, n in (e.get("top") or {}).items():
                    killed[k] = killed.get(k, 0) + n
            elif e.get("kind") == "oom_kill":  # Linux (03 §5.5): who the kernel or a killer took, by name
                for k, n in (e.get("top") or {}).items() if isinstance(e.get("top"), dict) else ():
                    if isinstance(n, int):
                        killed[str(k)[:64]] = killed.get(str(k)[:64], 0) + n
                for v in e.get("victims") or () if isinstance(e.get("victims"), list) else ():
                    if isinstance(v, dict) and len(victims) < 10:
                        victims.append({k: v[k] for k in ("name", "pid", "mb", "by") if k in v})
            elif e.get("kind") == "stall":
                stall = _more(stall, e.get("seconds", 0))
        return {
            "samples": self.n,
            "from": self.first["iso"], "to": self.last["iso"],
            "peak_pressure": oomph.PRESSURE.get(peak.get("pressure", 0), peak.get("pressure")),
            "peak_at": peak["iso"],
            "max_swap_used_gb": self.swap,
            "max_swap_total_gb": self.swap_total,
            "min_disk_free_gb": self.disk,
            "max_app_plus_compressed_gb": round(self.used, 1),
            "ram_gb": self.last.get("ram_gb"),
            "jetsam_kills": self.kills,
            "max_unowned_gb": self.unowned,
            "max_stall_s": stall,
            "jetsam_reasons": reasons,
            "most_killed": dict(sorted(killed.items(), key=lambda kv: -kv[1])[:10]),
            "away_fraction": round(self.away / self.n, 2),
            "onset": None if not onset else self._onset(onset),
            "top_at_peak": (peak.get("top") or [])[:10],
            "groups_at_peak": (peak.get("groups") or [])[:10],
            "claude_at_peak": peak.get("claude") or [],
            "group_risers": self.groups.result(),
            "process_risers": self.top.result(),
            **({"cgroup_kills": self.cg_kills, "oom_victims": victims} if self.cg_kills is not None else {}),
            **({"min_available_gb": round(self.avail, 1)} if self.avail is not None else {}),
            **({"max_stall_pct": self.psi} if self.psi is not None else {}),
            **self._resources()
        }

    @staticmethod
    def _onset(onset):
        o = {"at": onset["iso"], "pressure": oomph.PRESSURE.get(onset.get("pressure", 0)),
             "idle_s": (onset.get("away") or {}).get("idle_s"),
             "display_on": (onset.get("away") or {}).get("display_on"),
             "locked": (onset.get("away") or {}).get("locked"),
             "swap_used_gb": onset.get("swap_used_gb"), "disk_free_gb": onset.get("disk_free_gb")}
        c, g = oomph.cpu_busy(onset), oomph.gpu_reading(onset)
        if c:
            o["cpu_busy"] = c[0]
        if g and g[0]:
            o["gpu_" + g[0]] = g[1]
        if g and g[2] is not None:
            o["gpu_mem_gb"] = g[2]
        return o

    def _resources(self):
        """The other resources (roadmap 02 §5.3), each only where the samples have it: absent, never
        zero, for "not recorded". The GPU's two kinds of figure stay apart."""
        out = {}
        if self.cpu:
            out.update(max_cpu_busy=self.cpu[0], max_cpu_at=self.cpu[1]["iso"],
                       top_cpu_at_peak=_rows(self.cpu[1].get("top_cpu"), 8, ("pid", "name", "g", "cpu")),
                       names_cpu_at_peak=_rows(self.cpu[1].get("cpu_names"), 5, ("name", "cpu", "n"))
                       or by_names(self.cpu[1].get("top_cpu"), "cpu"))
            if self.cpu_n:
                out["cpu_n"] = self.cpu_n
        for kind, pk in (("util", self.gpu_util), ("busy", self.gpu_busy)):
            if pk:
                out["max_gpu_" + kind] = pk[0]
                out["max_gpu_%s_at" % kind] = pk[1]["iso"]
        pk = self.gpu_util or self.gpu_busy
        if pk:
            out["top_gpu_at_peak"] = _rows(pk[1].get("top_gpu"), 5, ("pid", "name", "g", "gpu"))
        if self.gpu_mem is not None:
            out["max_gpu_mem_gb"] = self.gpu_mem
        if self.free:
            out["min_free_gb"] = dict(sorted(self.free.items()))
        if self.writers:
            out["writers"] = [{"name": k, "peak_mb_s": v[0], "at": oomph._hm(v[1])}
                              for k, v in sorted(self.writers.items(), key=lambda kv: -kv[1][0])[:8]]
        for k, (v, x) in self.net.items():  # internet traffic: the peaks per direction, and who moved most then
            out["max_net_%s_mbps" % k], out["max_net_%s_at" % k] = v, x["iso"]
            if not k.startswith("if_"):
                out["names_net_%s_at_peak" % k] = _rows(x.get("net_names"), 3, ("name", "down", "up", "n"))
        return out


def summarize(samples, events):
    """The numbers of a window. `samples` may be any iterable in time order (a list, or
    iter_samples for a long window); it is read once and not held."""
    f = _Summary()
    for s in samples:
        f.add(s)
    return f.result(events)


# --------------------------------------------------------------------- HTML
CSS = """
:root{--bg:#fbfbfa;--fg:#1d1d1f;--muted:#6e6e73;--grid:#e3e3e0;--card:#fff;--line:#d9d9d6;
--c-wired:#8e8e93;--c-app:#3b82c4;--c-comp:#e0a030;--c-swap:#d0503c;--c-ram:#1d1d1f;--away:rgba(110,110,115,.12);
--k1:#3b82c4;--k2:#d0503c;--k3:#2f9e6e;--k4:#9b59b6;--k5:#e0a030;--k6:#a1a1a6;--bad:#d0503c;--crit:rgba(208,80,60,.10);
--hl:rgba(59,130,196,.22);--hov:rgba(59,130,196,.09);--seg:#ececea;--seg-on:#fff;--input:#fff}
@media (prefers-color-scheme:dark){:root:not([data-theme=light]){--bg:#161618;--fg:#ececee;--muted:#9a9aa0;--grid:#2c2c30;--card:#1e1e21;--line:#34343a;
--c-wired:#6e6e74;--c-app:#5b9fe0;--c-comp:#e8b450;--c-swap:#ef6b56;--c-ram:#ececee;--away:rgba(160,160,170,.12);
--k1:#5b9fe0;--k2:#ef6b56;--k3:#45c08b;--k4:#b57edc;--k5:#e8b450;--k6:#6e6e74;--bad:#ef6b56;--crit:rgba(239,107,86,.13);
--hl:rgba(91,159,224,.28);--hov:rgba(91,159,224,.11);--seg:#2a2a2e;--seg-on:#3a3a40;--input:#1a1a1d}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:14px/1.45 -apple-system,BlinkMacSystemFont,"SF Pro Text",system-ui,sans-serif}
main{max-width:1040px;margin:0 auto;padding:24px 16px 48px}h1{font-size:22px;margin:0 0 4px}h2{font-size:15px;margin:28px 0 8px}
.sub{color:var(--muted);margin:0 0 16px}.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:12px 14px;margin:10px 0}
.kpis{display:grid;grid-auto-flow:column;grid-auto-columns:minmax(0,1fr);gap:8px}.kpis .card{margin:0;padding:10px 12px;min-width:0}
.kpi .v{font-size:18px;font-weight:600;font-variant-numeric:tabular-nums;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}.kpi .l{color:var(--muted);font-size:11.5px;line-height:1.3}
@media (max-width:760px){.kpis{grid-auto-flow:row;grid-template-columns:repeat(2,minmax(0,1fr))}.kpis .kpi:last-child:nth-child(odd){grid-column:span 2}}
.hrow.top{margin:0 0 2px}.hrow h1{margin:0;flex:1 1 auto}.seg.big button{font-size:13px;padding:3px 14px}
.bad{color:var(--bad)}table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}th,td{text-align:left;padding:4px 8px;border-bottom:1px solid var(--grid);vertical-align:top}
th{color:var(--muted);font-weight:500;font-size:12px;white-space:nowrap}td.n,th.n{text-align:right}.scroll{overflow-x:auto}svg{width:100%;height:auto;display:block}
th.pid,td.pid{width:96px;min-width:96px;max-width:96px;white-space:nowrap;text-align:right;padding-right:14px}
td.pid .more{color:var(--muted);font-size:11px}
.legend{display:flex;flex-wrap:wrap;gap:12px;font-size:12px;color:var(--muted);margin-top:6px}.sw{display:inline-block;width:10px;height:10px;border-radius:2px;margin-right:4px;vertical-align:-1px}
code{font:12px ui-monospace,SFMono-Regular,Menlo,monospace}
.hrow{display:flex;align-items:baseline;flex-wrap:wrap;gap:6px 12px;margin:28px 0 8px}.hrow h2{margin:0;flex:1 1 auto}
.ctl{display:flex;align-items:baseline;flex-wrap:wrap;justify-content:flex-end;gap:6px 10px;font-size:12px;color:var(--muted)}
.seg{display:inline-flex;background:var(--seg);border-radius:999px;padding:2px}
.seg button{font:inherit;font-size:12px;border:0;background:none;color:var(--muted);padding:2px 12px;border-radius:999px;cursor:pointer}
.seg button.on{background:var(--seg-on);color:var(--fg);box-shadow:0 1px 2px rgba(0,0,0,.12)}
tr[data-k]{cursor:pointer}tr.hov>td{background:var(--hov)}tr.hl>td{background:var(--hl)}
.caret{display:inline-block;width:14px;color:var(--muted);cursor:pointer;user-select:none}
.node{color:var(--muted)}.agg{color:var(--muted);font-style:italic}
.morebar{margin-top:8px;font-size:12px}.linkbtn,.morebar a,.morebar button{color:var(--k1);background:none;border:0;padding:0;font:inherit;cursor:pointer;text-decoration:none}
.cnt{color:var(--muted);font-weight:400;font-size:12px;margin-left:6px}
.search{position:relative;display:inline-block}
.search input{font:inherit;font-size:12px;width:170px;padding:3px 22px 3px 8px;border:1px solid var(--line);border-radius:999px;background:var(--input);color:var(--fg)}
.search button{position:absolute;right:4px;top:50%;transform:translateY(-50%);border:0;background:var(--muted);color:var(--card);width:14px;height:14px;border-radius:50%;font-size:10px;line-height:14px;padding:0;cursor:pointer;display:none}
.search.has button{display:block}
input[type=datetime-local]{font:inherit;font-size:12px;padding:2px 6px;border:1px solid var(--line);border-radius:6px;background:var(--input);color:var(--fg)}
input[type=datetime-local]:disabled{opacity:.45}
.toggle{display:inline-flex;align-items:center;gap:6px;cursor:pointer}.toggle input{display:none}
.toggle .tr{width:26px;height:15px;border-radius:999px;background:var(--line);position:relative;transition:background .15s;align-self:center}
.toggle .tr:after{content:"";position:absolute;left:2px;top:2px;width:11px;height:11px;border-radius:50%;background:#fff;transition:left .15s;box-shadow:0 1px 1px rgba(0,0,0,.2)}
.toggle input:checked+.tr{background:var(--k3)}.toggle input:checked+.tr:after{left:13px}
td.kind{white-space:nowrap}td.time{white-space:nowrap;color:var(--muted)}
"""


def _e(x):
    import html
    return html.escape(str(x))


def _scale(v, lo, hi, a, b):
    return a if hi == lo else a + (v - lo) * (b - a) / (hi - lo)


NO_DATA_S = 300


_chart_n = 0


def _svg_chart(samples, series, stacked, marks=(), bands=(), ymax=None, unit="GB", refline=None,
               height=220, bars=None, t0=None, t1=None, refs=(), reflabel="RAM"):
    """An SVG chart of `series` (label, value of a point, colour) over the points. A line (not
    stacked) breaks where its value is None: a sample without that reading. `refline`: the dashed line
    named `reflabel` (the RAM); `refs`: more dashed lines, (value, label)."""
    W, H, L, R, T, B = 960, height, 48, 10, 10, 26
    if not samples:
        return "<p class=sub>No samples.</p>"
    if not series:  # e.g. no app groups: another machine's summary samples hold none (R2)
        return "<p class=sub>Not in these samples.</p>"
    t0 = samples[0]["t"] if t0 is None else min(t0, samples[0]["t"])
    t1 = samples[-1]["t"] if t1 is None else max(t1, samples[-1]["t"])
    if t1 == t0:
        t1 = t0 + 1
    xs = [_scale(s["t"], t0, t1, L, W - R) for s in samples]
    vals = [[f(s) for s in samples] for _, f, _ in series]
    vals = [[x or 0 for x in v] if stacked else [x if x is None else float(x) for x in v] for v in vals]
    if stacked:
        cum = [0.0] * len(samples)
        tops = []
        for v in vals:
            cum = [c + x for c, x in zip(cum, v)]
            tops.append(cum[:])
        top_max = max(max(t) for t in tops)
    else:
        top_max = max((x for v in vals for x in v if x is not None), default=1)
    ymax = ymax or max([top_max, refline or 0] + [r[0] for r in refs]) * 1.08 or 1
    y = lambda v: _scale(v, 0, ymax, H - B, T)  # noqa: E731
    X = lambda t: _scale(t, t0, t1, L, W - R)  # noqa: E731
    # runs of samples without a hole (asleep, frozen, logger down) longer than NO_DATA_S
    segs, a = [], 0
    for i in range(1, len(samples) + 1):
        if i == len(samples) or samples[i]["t"] - samples[i - 1]["t"] > NO_DATA_S:
            segs.append((a, i))
            a = i
    global _chart_n
    _chart_n += 1
    pat = "nd%d" % _chart_n
    out = ['<svg viewBox="0 0 %d %d" role="img"><defs><pattern id="%s" width="6" height="6" patternUnits="userSpaceOnUse" '
           'patternTransform="rotate(45)"><line x1="0" y1="0" x2="0" y2="6" stroke="var(--grid)" stroke-width="2"/></pattern></defs>'
           % (W, H, pat)]
    holes = [(samples[e1 - 1]["t"], samples[b0]["t"]) for (_, e1), (b0, _) in zip(segs, segs[1:])]
    if samples[0]["t"] - t0 > NO_DATA_S:
        holes.insert(0, (t0, samples[0]["t"]))
    if t1 - samples[-1]["t"] > NO_DATA_S:
        holes.append((samples[-1]["t"], t1))
    for ha, hb in holes:
        xa, xb = X(ha), X(hb)
        out.append('<rect x="%.1f" y="%d" width="%.1f" height="%d" fill="url(#%s)"><title>no data %s–%s</title></rect>'
                   % (xa, T, xb - xa, H - B - T, pat, oomph._hm(ha), oomph._hm(hb)))
        if xb - xa > 70:
            out.append('<text x="%.1f" y="%d" font-size="11" fill="var(--muted)" text-anchor="middle">no data</text>'
                       % ((xa + xb) / 2, T + 16))
    # background layer: away shading, critical-pressure bands, incident marks, grid
    i = 0
    while i < len(samples):
        if oomph.is_away(samples[i]):
            j = i
            while j + 1 < len(samples) and oomph.is_away(samples[j + 1]):
                j += 1
            x0, x1 = xs[i], xs[j] if j > i else xs[i] + 2
            out.append('<rect x="%.1f" y="%d" width="%.1f" height="%d" fill="var(--away)"/>' % (x0, T, max(x1 - x0, 2), H - B - T))
            i = j + 1
        else:
            i += 1
    for a, b in bands:
        if b >= t0 and a <= t1:
            xa, xb = X(max(a, t0)), X(min(b, t1))
            out.append('<rect x="%.1f" y="%d" width="%.1f" height="%d" fill="var(--crit)"><title>CRITICAL pressure %s–%s</title></rect>'
                       % (xa, T, max(xb - xa, 2), H - B - T, oomph._hm(a), oomph._hm(b)))
    step = _nice_step(ymax)
    v = 0
    while v <= ymax:
        yy = y(v)
        out.append('<line x1="%d" x2="%d" y1="%.1f" y2="%.1f" stroke="var(--grid)"/>' % (L, W - R, yy, yy))
        out.append('<text x="%d" y="%.1f" font-size="11" fill="var(--muted)" text-anchor="end">%s</text>' % (L - 6, yy + 4, _fmt(v)))
        v += step
    for m in marks:
        if t0 <= m["t"] <= t1:
            xx = X(m["t"])
            out.append('<line x1="%.1f" x2="%.1f" y1="%d" y2="%d" stroke="var(--bad)" stroke-width="1" stroke-dasharray="3 3" opacity=".7"><title>%s</title></line>'
                       % (xx, xx, T, H - B, _e(m["label"])))
    n = 6
    for k in range(n + 1):
        tt = t0 + (t1 - t0) * k / n
        out.append('<text x="%.1f" y="%d" font-size="11" fill="var(--muted)" text-anchor="%s">%s</text>'
                   % (X(tt), H - 8, "start" if k == 0 else ("end" if k == n else "middle"), datetime.datetime.fromtimestamp(tt).strftime("%H:%M:%S" if t1 - t0 < 900 else ("%H:%M" if t1 - t0 < 86400 else "%a %H:%M"))))
    # data layer
    if stacked:
        prev = [H - B] * len(samples)
        for (label, _, color), tp in zip(series, tops):
            for a, b in segs:
                pts = " ".join("%.1f,%.1f" % (x, y(v)) for x, v in zip(xs[a:b], tp[a:b]))
                back = " ".join("%.1f,%.1f" % (x, p) for x, p in reversed(list(zip(xs[a:b], prev[a:b]))))
                out.append('<polygon points="%s %s" fill="%s" fill-opacity=".75" stroke="%s" stroke-width="1"><title>%s</title></polygon>'
                           % (pts, back, color, color, _e(label)))
            prev = [y(v) for v in tp]
    else:
        for (label, _, color), v in zip(series, vals):
            for a, b in segs:
                run = []
                for x, vv in list(zip(xs[a:b], v[a:b])) + [(None, None)]:
                    if vv is not None:
                        run.append("%.1f,%.1f" % (x, y(vv)))
                        continue
                    if len(run) > 1:
                        out.append('<polyline points="%s" fill="none" stroke="%s" stroke-width="1.8"><title>%s</title>'
                                   '</polyline>' % (" ".join(run), color, _e(label)))
                    elif run:
                        xx, yy = run[0].split(",")
                        out.append('<circle cx="%s" cy="%s" r="1.6" fill="%s"/>' % (xx, yy, color))
                    run = []
    if bars:
        f, color = bars
        bmax = max((f(s) or 0) for s in samples) or 1
        for s, xx in zip(samples, xs):
            bv = f(s) or 0
            if bv:
                h = max(2, 30 * bv / bmax)
                out.append('<rect x="%.1f" y="%.1f" width="2" height="%.1f" fill="%s" opacity=".8"/>' % (xx - 1, H - B - h, h, color))
    if refline:
        out.append('<line x1="%d" x2="%d" y1="%.1f" y2="%.1f" stroke="var(--c-ram)" stroke-dasharray="5 4"/>' % (L, W - R, y(refline), y(refline)))
        out.append('<text x="%d" y="%.1f" font-size="11" fill="var(--fg)" text-anchor="end">%s %s %s</text>'
                   % (W - R - 4, y(refline) - 4, _e(reflabel), _fmt(refline), unit))
    for v, label in refs:
        out.append('<line x1="%d" x2="%d" y1="%.1f" y2="%.1f" stroke="var(--muted)" stroke-dasharray="2 4"/>' % (L, W - R, y(v), y(v)))
        out.append('<text x="%d" y="%.1f" font-size="11" fill="var(--muted)" text-anchor="start">%s %s %s</text>'
                   % (L + 4, y(v) - 4, _e(label), _fmt(v), unit))
    out.append("</svg>")
    leg = "".join('<span><i class=sw style="background:%s"></i>%s</span>' % (c, _e(l)) for l, _, c in series)
    leg += '<span><i class=sw style="background:var(--away)"></i>away (idle ≥5 min / locked / display off)</span>'
    if any(b >= t0 and a <= t1 for a, b in bands):
        leg += '<span><i class=sw style="background:var(--crit);outline:1px solid var(--bad)"></i>critical pressure</span>'
    if any(t0 <= m["t"] <= t1 for m in marks):
        leg += '<span><i class=sw style="background:none;border-left:1px dashed var(--bad);border-radius:0"></i>incident start / end</span>'
    return "".join(out) + '<div class=legend>%s</div>' % leg


def _nice_step(m):
    for s in (0.5, 1, 2, 4, 5, 8, 10, 20, 25, 50, 100, 200, 500, 1000, 2000, 5000):
        if m / s <= 6:
            return s
    return m / 5


def _fmt(v):
    return ("%.1f" % v).rstrip("0").rstrip(".") if isinstance(v, float) else str(v)


def _table(rows, cols, attrs=None):
    """cols: (title, value_fn, numeric[, css_class]); attrs(row) -> extra <tr> attributes."""
    if not rows:
        return "<p class=sub>none</p>"

    def cls(c):
        return " ".join(x for x in (("n" if c[2] else ""), (c[3] if len(c) > 3 else "")) if x)
    h = "".join('<th class="%s">%s</th>' % (cls(c), _e(c[0])) for c in cols)
    body = ""
    for r in rows:
        a = attrs(r) if attrs else ""
        body += "<tr%s>" % a + "".join('<td class="%s">%s</td>' % (cls(c), _e(c[1](r))) for c in cols) + "</tr>"
    return '<div class=scroll><table><tr>%s</tr>%s</table></div>' % (h, body)


def _row_attrs(key, pids=(), app=None):
    a = ' data-k="%s" data-pids="%s"' % (_e(key), " ".join(str(p) for p in pids if p))
    if app:
        a += ' data-app="%s"' % _e(app)
    return a


def _guess_group(name, groups):
    """The app group a process belongs to, for samples recorded before processes carried it."""
    if name in groups:
        return name
    for g in groups:
        if name.startswith(g + " "):
            return g
    return None


VIEW_SPANS = (("24h", 86400), ("6h", 6 * 3600), ("1h", 3600))


def _dur_label(sec):
    if sec >= 2 * 86400:
        return "%dd" % round(sec / 86400)
    if sec >= 3600:
        return "%dh" % round(sec / 3600)
    return "%dm" % max(1, round(sec / 60))


def report_views(since, until):
    """The report's time views (key, label, from, to): the whole window when it isn't one of
    24h / 6h / 1h, then each of those that fits, all ending at `until`."""
    full = until - since
    views = [(k, k, until - sec, until) for k, sec in VIEW_SPANS if sec <= full + 60]
    if not any(abs(full - sec) <= 60 for _, sec in VIEW_SPANS):
        views.insert(0 if full > 86400 else len(views), ("all", _dur_label(full), since, until))
    return views


DRAW_POINTS = 1200


_DRAW_KEYS = ("t", "wired_gb", "app_gb", "compressed_gb", "swap_used_gb", "disk_free_gb", "swap_total_gb",
              "jetsam_kills", "away")


def _load(s):
    return s.get("app_gb", 0) + s.get("compressed_gb", 0) + s.get("swap_used_gb", 0)


class _View:
    """One time view of a report, prepared from two passes over the samples in bounded
    state. The first pass counts and finds the five biggest app groups; the second folds
    the summary, the critical-pressure bands, the risers and the points to draw: at most
    DRAW_POINTS, per time bucket the one using the most memory (spikes survive) with the
    bucket's jetsam kills added up, each holding only what the charts draw."""

    def __init__(self, key, a, b):
        self.key, self.a, self.b = key, a, b
        self.n, self.t0, self.t1, self.peaks = 0, None, None, {}
        # a Linux machine's words (03 §3.9, L3): Kernel, only the series it has shown, no "away" where no one sits
        self.lin = self.comp = self.swap = self.presence = False

    def count(self, s):
        self.n += 1
        if s.get("os") == "linux":
            self.lin = True
            self.comp = self.comp or (s.get("compressed_gb") or 0) > 0
            self.swap = self.swap or any(oomph._finite(s.get(k)) and s[k] > 0       # as LinuxTab.Facts and oomph top
                                         for k in ("swap_total_gb", "swap_used_gb", "swapfiles"))
            a = s.get("away") if isinstance(s.get("away"), dict) else {}
            self.presence = self.presence or a.get("idle_s") is not None or a.get("display_on") is not None
        if self.t0 is None:
            self.t0 = s["t"]
        self.t1 = s["t"]
        for g in s.get("groups") or []:
            self.peaks[g["name"]] = max(self.peaks.get(g["name"], 0), g["mb"])

    def start(self, meta):
        self.meta = meta
        self.top5 = [k for k, _ in sorted(self.peaks.items(), key=lambda kv: -kv[1])[:5]]
        self.summ, self.bands, self.app_pids, self.draw = _Summary(), [], {}, []
        self.w = None if self.n <= DRAW_POINTS else ((self.t1 - self.t0) / DRAW_POINTS or 1)
        self.bucket = self.cur = self.cur_load = None
        self.kills = 0
        self.racc, self.res, self.pools = {}, {}, {}   # this bucket's resources; what the view has; its disks

    def _point(self, s):
        p = {k: s[k] for k in _DRAW_KEYS if k in s}
        groups = s.get("groups") or []
        p["g"] = [next((g["mb"] / 1024 for g in groups if g["name"] == n), 0) for n in self.top5]
        p["rest"] = sum(g["mb"] for g in groups if g["name"] not in self.top5) / 1024
        return p

    def _fold(self, s):
        """The other resources of one sample into the bucket's: peaks, the mean of the cores busy, the
        lowest free space per disk. Each kind of GPU figure apart (02 §3.4.11)."""
        a = self.racc
        c = oomph.cpu_busy(s)
        if c:
            a["cpu"] = _more(a.get("cpu"), c[0])
            a["cpu_sum"], a["cpu_k"] = a.get("cpu_sum", 0.0) + c[0], a.get("cpu_k", 0) + 1
            if c[1]:
                self.res["n"] = _more(self.res.get("n"), c[1])
        g = oomph.gpu_reading(s)
        if g:
            g0 = s["gpu"][0]
            if g[0]:
                a[g[0]] = _more(a.get(g[0]), g[1])
                self.res[g[0]] = True
            if g[0] == "util" and oomph._finite(g0.get("active")):
                a["busy"] = _more(a.get("busy"), g0["active"])
                self.res["busy"] = True
            for k, src in (("gmem", "mem_gb"), ("galloc", "mem_alloc_gb")):
                if oomph._finite(g0.get(src)):
                    a[k] = _more(a.get(k), g0[src])
                    self.res["gmem"] = True
            if oomph._finite(g0.get("mem_limit_gb")):
                self.res["glim"] = _more(self.res.get("glim"), g0["mem_limit_gb"])
        for p in oomph.disk_pools_of(s):
            if p.get("watch") and len(self.pools) < 8 or p["id"] in self.pools:
                f = a.setdefault("free", {})
                f[p["id"]] = _less(f.get(p["id"]), p["free_gb"])
                self.pools[p["id"]] = (str(p.get("name") or p["id"])[:64], p.get("low_gb"), p.get("crit_gb"))

    def _flush_res(self, point):
        a, self.racc = self.racc, {}
        if "cpu_k" in a:
            a["cpu_mean"] = a.pop("cpu_sum") / a.pop("cpu_k")
        point.update(a)
        return point

    def add(self, s):
        self.summ.add(s)
        if s.get("pressure", 0) >= 4:  # critical stretches; flips back within 2 min are bridged
            if self.bands and s["t"] - self.bands[-1][1] <= 120:
                self.bands[-1][1] = s["t"]
            else:
                self.bands.append([s["t"], s["t"]])
        for p in s.get("top") or []:
            g = (self.meta.get(p["pid"]) or {}).get("g")
            if g:
                d = self.app_pids.setdefault(g, {})
                d[p["pid"]] = max(d.get(p["pid"], 0), p["mb"])
        if self.w is None:
            self._fold(s)
            self.draw.append(self._flush_res(self._point(s)))
            return
        b = int((s["t"] - self.t0) / self.w)
        if b != self.bucket:
            self.finish()
            self.bucket, self.cur, self.cur_load, self.kills = b, self._point(s), _load(s), 0
        elif _load(s) > self.cur_load:
            self.cur, self.cur_load = self._point(s), _load(s)
        self._fold(s)
        self.kills += s.get("jetsam_kills", 0)

    def finish(self):
        if self.cur is not None:
            self.cur["jetsam_kills"] = self.kills
            self.draw.append(self._flush_res(self.cur))
            self.cur = None


class _Meta:
    """pid -> name/parent/owner/app/session over the whole report, folded one sample at a time."""

    def __init__(self):
        self.meta, self.sessions = {}, {}

    def add(self, s):
        meta = self.meta
        names = {g["name"] for g in s.get("groups") or []}
        for p in s.get("top") or []:
            meta[p["pid"]] = {"n": p["name"], "pp": p.get("ppid"), "u": p.get("uid"),
                              "g": p.get("g") or _guess_group(p["name"], names), "s": p.get("s"), "pn": p.get("pn")}
        for c in s.get("claude") or []:
            self.sessions[c["pid"]] = c.get("cwd") or ""
            meta.setdefault(c["pid"], {"n": "claude"})
            b = c.get("biggest")
            if b:
                meta.setdefault(b["pid"], {"n": b["name"]})
                meta[b["pid"]].setdefault("s", c["pid"])

    def result(self):
        """(meta, owner names, session projects)."""
        users = {}
        for m in self.meta.values():
            u = m.get("u")
            if u is not None and u not in users:
                try:
                    users[u] = pwd.getpwuid(u).pw_name
                except (KeyError, TypeError):
                    users[u] = "uid %s" % u
        return self.meta, users, self.sessions


def _report_meta(samples):
    """pid -> name/parent/owner/app/session over the whole report, owner names, session projects."""
    f = _Meta()
    for s in samples:
        f.add(s)
    return f.result()


def _risers_data(view):
    def res(d, r):   # CPU and GPU columns of the risers (roadmap 02 §5.3), where the samples have them
        if "cpu_peak" in r:
            d["cpu"] = r["cpu_peak"]
        if "gpu_peak" in r:
            d["gpu"] = r["gpu_peak"]
        return d
    procs = [res({"pid": r["pid"], "name": r["proc"], "first": r["first_mb"], "peak": r["peak_mb"],
                  "rise": r["rise_mb"], "at": r["peak_iso"], "ppid": r.get("ppid"), "uid": r.get("uid")}, r)
             for r in view.summ.top.result(limit=None)]
    apps = []
    for r in view.summ.groups.result(limit=None):
        pids = sorted(view.app_pids.get(r["name"], {}).items(), key=lambda kv: -kv[1])
        apps.append(res({"name": r["name"], "first": r["first_mb"], "peak": r["peak_mb"], "rise": r["rise_mb"],
                         "at": r["peak_iso"], "pids": [[p, mb] for p, mb in pids]}, r))
    return procs, apps


def _when(t):
    return datetime.datetime.fromtimestamp(t).strftime("%Y-%m-%d %H:%M")


def _view_html(view, events, meta, key, t0, t1):
    """One time view (a prepared _View): (sub line + KPIs + charts, sessions + top processes + kills)."""
    cls = "v v-%s" % key
    sub = '<p class="sub %s">%s → %s · %d samples</p>' % (cls, _when(t0), _when(t1), view.n)
    if not view.n:
        return (sub + '<div class="card %s"><p class=sub>No samples in this window.</p></div>' % cls, "")
    summ = view.summ.result(events)
    marks = [{"t": e["t"], "label": "%s %s %s" % (e.get("iso", "")[11:19], e["kind"].replace("_", " "), e.get("id", ""))}
             for e in events if e.get("kind") in ("incident_open", "incident_close") and not e.get("quiet")]
    bands = view.bands
    draw = view.draw
    lin = view.lin
    mem_series = [("kernel" if lin else "wired", lambda s: s.get("wired_gb"), "var(--c-wired)"),
                  ("app memory", lambda s: s.get("app_gb"), "var(--c-app)"),
                  ("compressed", lambda s: s.get("compressed_gb"), "var(--c-comp)"),
                  ("swap used", lambda s: s.get("swap_used_gb"), "var(--c-swap)")]
    if lin:  # only the series this machine has shown (03 §3.9): no Compressed without zram or zswap, no Swap without swap
        mem_series = [x for x in mem_series if (x[0] != "compressed" or view.comp) and (x[0] != "swap used" or view.swap)]
    ram = summ["ram_gb"]
    colors = ["var(--k1)", "var(--k2)", "var(--k3)", "var(--k4)", "var(--k5)"]
    grp_series = [(n, (lambda s, i=i: s["g"][i]), c) for i, (n, c) in enumerate(zip(view.top5, colors))]
    if len(view.peaks) > len(view.top5):
        grp_series.append(("other recorded groups" if lin else "other recorded apps", lambda s: s["rest"], "var(--k6)"))
    disk_series = [("free disk GB", lambda s: s.get("disk_free_gb"), "var(--k3)"),
                   ("swap total GB", lambda s: s.get("swap_total_gb"), "var(--c-swap)")]
    o = summ.get("onset") or {}
    k = [("Peak pressure", summ["peak_pressure"], summ["peak_pressure"] in ("WARN", "CRITICAL")),
         ("Max swap used", "%.1f GB" % summ["max_swap_used_gb"], False),
         ("Min free disk", "%.0f GB" % summ["min_disk_free_gb"], summ["min_disk_free_gb"] < 20),
         ("OOM kills" if "cgroup_kills" in summ else "Jetsam kills", summ["jetsam_kills"], summ["jetsam_kills"] > 0),
         ("Max unowned memory", "%.0f GB" % summ["max_unowned_gb"] if summ.get("max_unowned_gb") is not None else "–",
          (summ.get("max_unowned_gb") or 0) >= oomph.unowned_limit_gb(summ.get("ram_gb"))),
         ("Away during window", "%d%%" % round(100 * summ["away_fraction"]), False),
         ("Idle at onset", ("%d min" % (o["idle_s"] // 60)) if o.get("idle_s") is not None else "–", False)]
    if lin:  # 03 §3.9: what is available and the stall time; away only where someone sits; no unowned memory
        ram_ = summ.get("ram_gb") or 0
        k = [x for x in k if x[0] != "Max unowned memory" and (view.presence or x[0] not in ("Away during window", "Idle at onset"))]
        av = summ.get("min_available_gb")
        k.insert(3, ("Least available", "%.1f GB" % av if av is not None else "–", av is not None and ram_ and av < 0.05 * ram_))
        if summ.get("max_stall_pct") is not None:
            k.insert(4, ("Most stalled on memory", "%.1f %%" % summ["max_stall_pct"], summ["max_stall_pct"] >= 10))
    if summ.get("max_stall_s"):
        k.append(("Longest stall (awake)", "%d s" % summ["max_stall_s"], summ["max_stall_s"] >= 60))
    if summ.get("max_cpu_busy") is not None:
        n = summ.get("cpu_n")
        k.append(("Most cores busy", "%.1f%s" % (summ["max_cpu_busy"], " of %d" % n if n else ""),
                  bool(n) and summ["max_cpu_busy"] >= 0.9 * n))
    if summ.get("max_gpu_util") is not None:
        k.append(("GPU at full speed, peak", "%.0f %%" % summ["max_gpu_util"], False))
    elif summ.get("max_gpu_busy") is not None:
        k.append(("GPU busy, peak (speed not reported)", "%.0f %%" % summ["max_gpu_busy"], False))
    if summ.get("max_gpu_mem_gb") is not None:
        k.append(("GPU memory, peak", "%.1f GB" % summ["max_gpu_mem_gb"], False))
    kpis = "".join('<div class="card kpi"><div class="v %s">%s</div><div class=l>%s</div></div>'
                   % ("bad" if bad else "", _e(v), _e(l)) for l, v, bad in k)
    rng = dict(t0=t0, t1=t1)
    head = "".join([
        sub,
        '<div class="kpis %s">%s</div>' % (cls, kpis),
        '<div class="%s"><h2>System memory (stacked) vs. RAM</h2><div class=card>%s</div>' % (cls, _svg_chart(
            draw, mem_series, True, marks, bands, refline=ram, bars=(lambda s: s.get("jetsam_kills"), "var(--bad)"), **rng)),
        "<h2>%s (GB, stacked)</h2><div class=card>%%s</div>" % ("Top 5 groups" if lin else "Top 5 apps / process groups") % _svg_chart(
            draw, grp_series, True, marks, bands, **rng),
        "<h2>Free disk and swap size (GB)</h2><div class=card>%s</div>" % _svg_chart(
            draw, disk_series, False, marks, bands, height=160, **rng),
        _resource_panels(view, draw, marks, bands, rng),
        "</div>",
    ])

    def sess_pids(c):
        return [c["pid"]] + [p for p, m in meta.items() if m.get("s") == c["pid"]] + \
               ([c["biggest"]["pid"]] if c.get("biggest") else [])
    tail = "".join([
        '<div class="%s"><h2>Claude sessions at peak (%s)</h2><div class=card>%s</div>' % (
            cls, _e(summ.get("peak_at", "")[11:19]), _table(summ.get("claude_at_peak") or [], [
                ("pid", lambda r: r["pid"], True, "pid"), ("project", lambda r: r.get("cwd") or "?", False),
                ("total MB", lambda r: r["mb"], True), ("procs", lambda r: r["n"], True),
                ("biggest child", lambda r: ("%s [%s] (%s MB)" % (r["biggest"]["name"], r["biggest"]["pid"], r["biggest"]["mb"]))
                 if r.get("biggest") else "", False)],
                attrs=lambda r: _row_attrs("s:%s" % r["pid"], sess_pids(r)))),
        "<h2>Top processes at peak</h2><div class=card>%s</div>" % _table(summ.get("top_at_peak", []), [
            ("pid", lambda r: r["pid"], True, "pid"), ("name", lambda r: r["name"], False), ("MB", lambda r: r["mb"], True)],
            attrs=lambda r: _row_attrs("p:%s" % r["pid"], [r["pid"]], (meta.get(r["pid"]) or {}).get("g"))),
        ("<h2>Most-killed by jetsam</h2><div class=card>%s<p class=sub>reasons: %s</p></div>" % (
            _table([{"n": k2, "c": v2} for k2, v2 in (summ.get("most_killed") or {}).items()],
                   [("service", lambda r: r["n"], False), ("kills", lambda r: r["c"], True)]),
            _e(", ".join("%s × %d" % kv for kv in (summ.get("jetsam_reasons") or {}).items()) or "–"))
         if "cgroup_kills" not in summ else  # Linux: the kernel's OOM killer, systemd-oomd, earlyoom (03 §6.3)
         "<h2>Killed for memory</h2><div class=card>%s<p class=sub>%d more at a cgroup's own limit</p></div>" % (
            _table(summ.get("oom_victims") or [], [("process", lambda r: r.get("name", "?"), False),
                                                   ("pid", lambda r: r.get("pid", ""), True),
                                                   ("MB", lambda r: r.get("mb", ""), True),
                                                   ("by", lambda r: r.get("by", ""), False)]),
            summ.get("cgroup_kills") or 0)),
        _busiest_html(summ, meta),
        "</div>",
    ])
    return head, tail


def _resource_panels(view, draw, marks, bands, rng):
    """The charts of the other resources (roadmap 02 §5.3), each only where the view's samples have
    it: cores busy against the core count (the peak and, where points stand for several samples, the
    mean); the GPU at full speed with its busy time, or, without the full-speed figure, its busy time
    under that name; GPU memory in use and allocated against the working-set limit; the free space of
    each watched disk with its floors."""
    res, out = view.res, []
    if any("cpu" in p for p in draw):
        series = [("cores busy, peak" if view.w else "cores busy", lambda p: p.get("cpu"), "var(--k1)")]
        if view.w:
            series.append(("mean", lambda p: p.get("cpu_mean"), "var(--k6)"))
        n = res.get("n")
        out.append("<h2>Cores busy%s</h2><div class=card>%s</div>" % (
            " (of %d)" % n if n else "", _svg_chart(draw, series, False, marks, bands, unit="cores", refline=n,
                                                     reflabel="cores", height=160, **rng)))
    if res.get("util"):
        out.append("<h2>GPU at full speed and busy time (%%)</h2><div class=card>%s<p class=sub>Full speed: the share "
                   "of the GPU's capacity used. Busy: the share of the time it worked, at any speed.</p></div>" % _svg_chart(
                       draw, [("at full speed", lambda p: p.get("util"), "var(--k4)"),
                              ("busy time", lambda p: p.get("busy"), "var(--k6)")], False, marks, bands, ymax=100,
                       unit="%", height=160, **rng))
    elif res.get("busy"):
        out.append("<h2>GPU busy time (%%)</h2><div class=card>%s<p class=sub>The share of the time the GPU was working, "
                   "at any speed. This Mac did not report how fast it ran, so light work reads higher here than it "
                   "weighs.</p></div>" % _svg_chart(draw, [("busy time", lambda p: p.get("busy"), "var(--k6)")], False,
                                                   marks, bands, ymax=100, unit="%", height=160, **rng))
    if res.get("gmem"):
        out.append("<h2>GPU memory (GB)</h2><div class=card>%s</div>" % _svg_chart(
            draw, [("in use", lambda p: p.get("gmem"), "var(--k4)"), ("allocated", lambda p: p.get("galloc"), "var(--k5)")],
            False, marks, bands, refline=res.get("glim"), reflabel="working-set limit", height=160, **rng))
    for pid, (name, low, crit) in list(view.pools.items())[:4]:
        refs = [(v, lab) for v, lab in ((low, "low"), (crit, "critical")) if oomph._finite(v)]
        out.append("<h2>Free space on %s (GB)</h2><div class=card>%s</div>" % (_e(name), _svg_chart(
            draw, [("free", (lambda p, pid=pid: (p.get("free") or {}).get(pid)), "var(--k3)")], False, marks, bands,
            refs=refs, height=140, **rng)))
    return "".join(out)


def _busiest_html(summ, meta):
    """The busiest processes per resource at that resource's peak, and the biggest writers."""
    out = []
    if summ.get("top_cpu_at_peak"):
        out.append("<h2>Busiest on the CPU at its peak (%s)</h2><div class=card>%s</div>" % (
            _e((summ.get("max_cpu_at") or "")[11:19]), _table(summ["top_cpu_at_peak"], [
                ("pid", lambda r: r.get("pid", ""), True, "pid"), ("name", lambda r: r.get("name", "?"), False),
                ("app", lambda r: r.get("g") or "", False), ("cores", lambda r: "%.2f" % r.get("cpu", 0), True)],
                attrs=lambda r: _row_attrs("p:%s" % r.get("pid"), [r.get("pid")], (meta.get(r.get("pid")) or {}).get("g")))))
    if summ.get("top_gpu_at_peak"):
        full = summ.get("max_gpu_util") is not None
        at = summ.get("max_gpu_util_at" if full else "max_gpu_busy_at") or ""
        out.append("<h2>Busiest on the GPU at its peak (%s)</h2><div class=card>%s</div>" % (_e(at[11:19]), _table(
            summ["top_gpu_at_peak"], [
                ("pid", lambda r: r.get("pid", ""), True, "pid"), ("name", lambda r: r.get("name", "?"), False),
                ("app", lambda r: r.get("g") or "", False),
                ("% of full speed" if full else "% busy", lambda r: "%.1f" % r.get("gpu", 0), True)],
            attrs=lambda r: _row_attrs("p:%s" % r.get("pid"), [r.get("pid")], (meta.get(r.get("pid")) or {}).get("g")))))
    if summ.get("writers"):
        out.append("<h2>Writing to disk, peak</h2><div class=card>%s</div>" % _table(summ["writers"], [
            ("name", lambda r: r["name"], False), ("MB/s", lambda r: "%.1f" % r["peak_mb_s"], True),
            ("at", lambda r: r["at"], False)]))
    return "".join(out)


def render_html(samples, events, title, incident=None, views=None, extra_css="", intro_html=""):
    """A self-contained report. `views` are the (key, label, from, to) windows the page can
    switch between (default: 24h / 6h / 1h ending at the last sample); the first is shown.
    `samples` is a list, or anything iterable more than once in time order (SampleWindow):
    it is read in two passes and not held, so a day of samples needs bounded memory."""
    if iter(samples) is samples:  # a one-shot iterator would leave the second pass empty
        samples = list(samples)
    if views is None:
        first = last = None
        for s in samples:
            first = s["t"] if first is None else first
            last = s["t"]
        views = report_views(first, last) if first is not None else [("all", "–", 0, 0)]
    prep, fold = [_View(key, a, b) for key, _, a, b in views], _Meta()
    for s in samples:
        fold.add(s)
        for v in prep:
            if v.a <= s["t"] <= v.b:
                v.count(s)
    meta, users, sessions = fold.result()
    lin = any(v.lin for v in prep)
    for v in prep:
        v.start(meta)
    for s in samples:
        for v in prep:
            if v.a <= s["t"] <= v.b:
                v.add(s)
    heads, tails, vdata = [], [], {}
    for v in prep:
        v.finish()
        ve = [e for e in events if v.a <= e["t"] <= v.b]
        h, t = _view_html(v, ve, meta, v.key, v.a, v.b)
        heads.append(h)
        tails.append(t)
        procs, apps = _risers_data(v)
        vdata[v.key] = {"procs": procs, "apps": apps, "range": [v.a, v.b]}
    evs = [{"t": e["t"], "iso": e.get("iso", ""), "kind": e.get("kind", ""), "d": _event_detail(e),
            "bad": e.get("kind") in oomph.BAD_KINDS and not oomph.calm_event(e)}
           for e in reversed(collapse_pressure_events([e for e in events if e.get("kind") != "notified"
                                                       and not (e.get("quiet") and e.get("kind") in ("incident_open", "incident_close"))]))]
    data = {"meta": meta, "users": users, "sessions": sessions, "events": evs, "views": vdata}
    first = views[0][0]
    view_css = "".join('body:not([data-view="%s"]) .v-%s{display:none!important}' % (k, k) for k, *_ in views)
    pill = ""
    if len(views) > 1:
        pill = '<div class="seg big" data-for=view>%s</div>' % "".join(
            '<button data-view="%s"%s>%s</button>' % (k, " class=on" if k == first else "", _e(lab)) for k, lab, *_ in views)
    reasons_html = ""
    if incident:
        reasons_html = "<h2>Triggers</h2>" + _table(sorted(incident.get("reasons", []), key=lambda r: r.get("t", 0)), [
            ("time", lambda r: oomph._hm(r["t"]), False), ("kind", lambda r: r["kind"], False), ("detail", lambda r: r["desc"], False)])

    def seg(target):
        return ('<div class=seg data-for="%s"><button class=on data-mode=list>List</button>'
                '<button data-mode=tree>Tree</button></div>' % target)
    # no `<` at all in the data block: neither `</script>` nor `<!--<script` (which would run the block on
    # past the page's own script) can come from a name in it, this machine's or another's (R2)
    blob = json.dumps(data, separators=(",", ":")).replace("<", "\\u003c")
    parts = [
        "<!doctype html><html lang=en><head><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>",
        "<title>%s</title><style>%s%s%s</style></head><body data-view=\"%s\"><main>" % (_e(title), CSS, view_css, extra_css, first),
        '<div class="hrow top"><h1>%s</h1><div class=ctl>%s</div></div>' % (_e(title), pill),
        intro_html,
        "".join(heads[:1]) + "".join(heads[1:]),
        reasons_html,
        '<div class=hrow><h2>Biggest risers — %s</h2><div class=ctl>%s</div></div>'
        '<div class=card><div id=r-apps></div></div>' % ("groups" if lin else "apps", seg("r-apps")),
        '<div class=hrow><h2>Biggest risers — processes</h2><div class=ctl>%s</div></div>'
        '<div class=card><div id=r-procs></div></div>' % seg("r-procs"),
        "".join(tails),
        '<div class=hrow><h2>Events<span class=cnt id=ev-cnt></span></h2><div class=ctl>'
        '<label class=toggle title="Filter by time"><input type=checkbox id=ev-time><span class=tr></span>time</label>'
        '<input type=datetime-local step=1 id=ev-from disabled aria-label="from"> – '
        '<input type=datetime-local step=1 id=ev-to disabled aria-label="to">'
        '<span class=search id=ev-search><input type=text id=ev-q placeholder="Filter events" aria-label="Filter events">'
        '<button id=ev-x type=button aria-label="Clear filter">✕</button></span></div></div>'
        '<div class=card><div id=ev></div></div>',
        '<script type="application/json" id=oomph-data>%s</script><script>%s</script>' % (blob, REPORT_JS),
        '<p class=sub style="margin-top:24px">generated %s by %s %s</p>' % (
            datetime.datetime.now().strftime("%Y-%m-%d %H:%M"), oomph.BRAND, oomph.VERSION),
        "</main></body></html>",
    ]
    return "".join(parts)


def incident_html(inc, title=None, intro_html=""):
    """An incident's report: the incident itself (from 15 min before it opened), plus the
    24h / 6h / 1h before it settled (its last trigger, plus the time it takes to close)."""
    start = inc["start"]
    end = inc.get("end") or time.time() + oomph.CLOCK_S
    anchor = end if inc.get("open") else min(end, inc.get("last_trigger", end) + 180)
    lo = min(start - 900, anchor - 86400)
    samples, events = oomph.SampleWindow(lo, end), oomph.load_events(lo, end)
    views = [("incident", "Incident", start - 900, end)] + [(k, k, anchor - sec, anchor) for k, sec in VIEW_SPANS]
    title = title or "Memory incident %s%s" % (inc["id"], " (open)" if inc.get("open") else "")
    return render_html(samples, events, title, inc, views, intro_html=intro_html)


REPORT_JS = r"""
(function(){
const D = JSON.parse(document.getElementById('oomph-data').textContent);
const esc = s => String(s == null ? '' : s).replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const N = 10, PAGE = 50;
const meta = D.meta || {}, users = D.users || {}, sessions = D.sessions || {};
const base = p => (p || '').split('/').filter(Boolean).pop() || p;
const owner = u => u == null ? 'unknown owner' : (users[u] || ('uid ' + u));
const label = (pid, name) => sessions[pid] != null ? 'claude · ' + base(sessions[pid]) : name;
let view = document.body.dataset.view;
const V = () => (D.views || {})[view] || {procs: [], apps: [], range: null};
const onView = [];
let procByPid = new Map(), pidApp = {};
function refreshMaps(){
  procByPid = new Map(V().procs.map(r => [r.pid, r]));
  pidApp = {}; V().apps.forEach(a => a.pids.forEach(p => pidApp[p[0]] = a.name));
}
refreshMaps();
const viewSeg = document.querySelector('.seg[data-for=view]');
if (viewSeg) viewSeg.addEventListener('click', e => {
  const b = e.target.closest('button[data-view]'); if (!b || b.dataset.view === view) return;
  view = document.body.dataset.view = b.dataset.view;
  viewSeg.querySelectorAll('button').forEach(x => x.classList.toggle('on', x === b));
  refreshMaps(); onView.forEach(f => f()); paint();
});

/* ---------- highlighting: click toggles, hover previews ---------- */
const sel = new Set(); let hover = null;
function keyOf(tr){ return {pids: (tr.dataset.pids || '').split(' ').filter(Boolean), app: tr.dataset.app || null, k: tr.dataset.k}; }
function sets(keys){
  const P = new Set(), A = new Set();
  for (const k of keys) {
    const tr = document.querySelector('tr[data-k="' + CSS.escape(k) + '"]');
    if (!tr) continue;
    const o = keyOf(tr);
    o.pids.forEach(p => P.add(p));
    if (k.startsWith('a:')) A.add(k.slice(2));
  }
  return [P, A];
}
function paint(){
  const [SP, SA] = sets(sel), [HP, HA] = hover ? sets([hover]) : [new Set(), new Set()];
  document.querySelectorAll('tr[data-k]').forEach(tr => {
    const o = keyOf(tr);
    const m = (P, A) => o.pids.some(p => P.has(p)) || (!!o.app && A.has(o.app)) ;
    tr.classList.toggle('hl', sel.has(o.k) || m(SP, SA));
    tr.classList.toggle('hov', !!hover && (hover === o.k || m(HP, HA)));
  });
}
document.addEventListener('click', e => {
  if (e.target.closest('.caret')) return;
  const tr = e.target.closest('tr[data-k]'); if (!tr) return;
  const k = tr.dataset.k; sel.has(k) ? sel.delete(k) : sel.add(k); paint();
});
document.addEventListener('mouseover', e => {
  const tr = e.target.closest('tr[data-k]'); const k = tr ? tr.dataset.k : null;
  if (k !== hover) { hover = k; paint(); }
});

/* ---------- risers: list or tree, top 10 or all ---------- */
function attrs(key, pids, app){
  return ' data-k="' + esc(key) + '" data-pids="' + esc((pids || []).join(' ')) + '"' + (app ? ' data-app="' + esc(app) + '"' : '');
}
function pidCell(pids){
  if (!pids || !pids.length) return '<td class=pid></td>';
  const more = pids.length > 1 ? ' <span class=more>+' + (pids.length - 1) + '</span>' : '';
  return '<td class=pid title="' + esc(pids.join(', ')) + '">' + esc(pids[0]) + more + '</td>';
}
// the CPU and GPU columns, where the view's samples have them (1.9.1 and newer): once per view, not per row
const resOf = {};
const RES = () => resOf[view] || (resOf[view] = (() => { const v = V(), x = {cpu: false, gpu: false};
  for (const rows of [v.procs, v.apps]) for (const r of rows) { x.cpu = x.cpu || r.cpu != null; x.gpu = x.gpu || r.gpu != null; if (x.cpu && x.gpu) return x; }
  return x; })());
function resCells(r){ const x = RES(); return (x.cpu ? '<td class=n>' + esc(r && r.cpu != null ? r.cpu : '') + '</td>' : '') + (x.gpu ? '<td class=n>' + esc(r && r.gpu != null ? r.gpu : '') + '</td>' : ''); }
function nums(r, agg){
  if (r) return '<td class=n>' + esc(r.first ?? '') + '</td><td class=n>' + esc(r.peak ?? '') + '</td><td class=n>' + esc(r.rise ?? '') + '</td><td>' + esc(r.at ?? '') + '</td>' + resCells(r);
  if (agg) return '<td class=n></td><td class=n></td><td class="n agg" title="sum of the rises below">Σ ' + esc(agg) + '</td><td></td>' + resCells(null);
  return '<td></td><td></td><td></td><td></td>' + resCells(null);
}
const HEAD = (first) => { const x = RES(); return '<tr><th class="pid">pid</th><th>' + first + '</th><th class=n>first MB</th><th class=n>peak MB</th><th class=n>rise MB</th><th>peak at</th>' + (x.cpu ? '<th class=n title="the most cores it kept busy">peak cores</th>' : '') + (x.gpu ? '<th class=n title="its largest share of the GPU">peak GPU %</th>' : '') + '</tr>'; };
const appPids = a => a.pids.map(p => String(p[0]));

function node(key, o){ return Object.assign({key: key, kids: new Map()}, o || {}); }
function put(root, steps){ let cur = root; for (const st of steps) { if (!cur.kids.has(st.key)) cur.kids.set(st.key, node(st.key, st)); cur = cur.kids.get(st.key); } return cur; }
// agg: what the direct children add up to (a child with its own row counts once, not again via its kids)
function finish(n){ let s = 0, mx = -1e9; for (const c of n.kids.values()) { finish(c); s += c.own; mx = Math.max(mx, c.max); }
  const own = n.row && n.row.rise != null ? n.row.rise : null;
  n.agg = n.kids.size ? s : null; n.own = own != null ? own : s; n.max = Math.max(mx, own == null ? -1e9 : own); }

function procTree(rows){
  const root = node('root'), byPid = new Map(rows.map(r => [r.pid, r]));
  for (const r of rows) {
    const m = meta[r.pid] || {}, chain = [], seen = new Set([r.pid]);
    const pp = r.ppid != null ? r.ppid : m.pp;
    let p = pp, guard = 0;
    while (p && p > 1 && !seen.has(p) && guard++ < 16) {
      seen.add(p);
      const pm = meta[p];
      chain.unshift({pid: p, name: pm ? pm.n : ((p === pp && m.pn) || 'pid ' + p)});
      if (!pm || pm.pp == null) break;
      p = pm.pp;
    }
    if (m.s && m.s !== r.pid && !chain.some(c => c.pid === m.s)) chain.unshift({pid: m.s, name: 'claude'});
    const uid = r.uid != null ? r.uid : m.u;
    const steps = [{key: 'u:' + uid, label: owner(uid), owner: true}]
      .concat(chain.map(c => ({key: 'p:' + c.pid, pid: c.pid, label: label(c.pid, c.name), pids: [String(c.pid)], app: (meta[c.pid] || {}).g})))
      .concat([{key: 'p:' + r.pid, pid: r.pid, label: label(r.pid, r.name), pids: [String(r.pid)], app: m.g || pidApp[r.pid]}]);
    put(root, steps).row = r;
  }
  (function walk(n){ if (!n.row && n.pid && byPid.has(n.pid)) n.row = byPid.get(n.pid); n.kids.forEach(walk); })(root);
  finish(root); return root;
}
function appTree(rows){
  const root = node('root');
  for (const a of rows) {
    const uids = a.pids.map(p => (meta[p[0]] || {}).u).filter(u => u != null);
    const uid = uids.length ? uids.sort((x, y) => uids.filter(v => v === y).length - uids.filter(v => v === x).length)[0] : null;
    const an = put(root, [{key: 'u:' + uid, label: owner(uid), owner: true},
                         {key: 'a:' + a.name, label: a.name, pids: appPids(a), app: a.name}]);
    an.row = a;
    for (const [pid, mb] of a.pids) {
      const pr = procByPid.get(pid);
      const c = put(an, [{key: 'p:' + pid, pid: pid, label: label(pid, (meta[pid] || {}).n || ('pid ' + pid)), pids: [String(pid)], app: a.name}]);
      c.row = pr || {peak: mb};
    }
  }
  finish(root); return root;
}
const KIDS = 10;
function treeRows(root, collapsed, opened, showAll){
  const out = [];
  (function walk(n, depth){
    const all = [...n.kids.values()].sort((a, b) => b.max - a.max);
    const kids = showAll.has(n.key) ? all : all.slice(0, KIDS);
    for (const c of kids) {
      // apps start folded (their processes can number in the hundreds); everything else open
      const has = c.kids.size > 0, closed = c.key.startsWith('a:') ? !opened.has(c.key) : collapsed.has(c.key);
      const caret = has ? '<span class=caret data-key="' + esc(c.key) + '">' + (closed ? '▸' : '▾') + '</span>' : '<span class=caret></span>';
      const name = '<td style="padding-left:' + (8 + depth * 16) + 'px">' + caret + (c.owner ? '<span class=node>' + esc(c.label) + '</span>' : esc(c.label)) + '</td>';
      const a = c.pids ? attrs(c.key, c.pids, c.app) : '';
      out.push('<tr' + a + '>' + (c.pid ? pidCell([c.pid]) : (c.pids ? pidCell(c.pids) : '<td class=pid></td>')) + name + nums(c.row, c.agg) + '</tr>');
      if (has && !closed) walk(c, depth + 1);
    }
    if (all.length > kids.length)
      out.push('<tr><td class=pid></td><td colspan=' + (5 + RES().cpu + RES().gpu) + ' style="padding-left:' + (22 + depth * 16) + 'px"><button type=button class=linkbtn data-all="' +
               esc(n.key) + '">… ' + (all.length - kids.length) + ' more</button></td></tr>');
  })(root, 0);
  return out.join('');
}
function riser(id, kind){
  const el = document.getElementById(id); if (!el) return;
  onView.push(() => { st.all = false; st.showAll.clear(); render(); });
  const st = {mode: 'list', all: false, collapsed: new Set(), opened: new Set(), showAll: new Set()};
  const segEl = document.querySelector('.seg[data-for="' + id + '"]');
  function render(){
    const rows = V()[kind];
    if (!rows.length) { el.innerHTML = '<p class=sub>none</p>'; return; }
    const vis = st.all ? rows : rows.slice(0, N);
    let body;
    if (st.mode === 'tree') body = treeRows(kind === 'apps' ? appTree(vis) : procTree(vis), st.collapsed, st.opened, st.showAll);
    else body = vis.map(r => kind === 'apps'
      ? '<tr' + attrs('a:' + r.name, appPids(r), r.name) + '>' + pidCell(appPids(r)) + '<td>' + esc(r.name) + '</td>' + nums(r) + '</tr>'
      : '<tr' + attrs('p:' + r.pid, [String(r.pid)], (meta[r.pid] || {}).g || pidApp[r.pid]) + '>' + pidCell([r.pid]) + '<td>' + esc(label(r.pid, r.name)) + '</td>' + nums(r) + '</tr>').join('');
    let more = '';
    if (rows.length > N) more = '<div class=morebar><button type=button data-more>' + (st.all ? 'fewer' : 'more — all ' + rows.length + ' entries') + '</button></div>';
    el.innerHTML = '<div class=scroll><table>' + HEAD(kind === 'apps' ? 'app / group' : 'process') + body + '</table></div>' + more;
    paint();
  }
  el.addEventListener('click', e => {
    const c = e.target.closest('.caret[data-key]');
    if (c) { const k = c.dataset.key, set = k.startsWith('a:') ? st.opened : st.collapsed;
             set.has(k) ? set.delete(k) : set.add(k); render(); return; }
    const m = e.target.closest('[data-all]');
    if (m) { st.showAll.add(m.dataset.all); render(); return; }
    if (e.target.closest('[data-more]')) { st.all = !st.all; render(); }
  });
  if (segEl) segEl.addEventListener('click', e => {
    const b = e.target.closest('button[data-mode]'); if (!b) return;
    st.mode = b.dataset.mode;
    segEl.querySelectorAll('button').forEach(x => x.classList.toggle('on', x === b));
    render();
  });
  render();
}
riser('r-apps', 'apps');
riser('r-procs', 'procs');

/* ---------- events: newest first, live text + time filter, paged ---------- */
(function(){
  const el = document.getElementById('ev'); if (!el) return;
  const evs = D.events || [], q = document.getElementById('ev-q'), x = document.getElementById('ev-x'),
        box = document.getElementById('ev-search'), on = document.getElementById('ev-time'),
        from = document.getElementById('ev-from'), to = document.getElementById('ev-to'), cnt = document.getElementById('ev-cnt');
  const pad = n => String(n).padStart(2, '0');
  const local = t => { const d = new Date(t * 1000); return d.getFullYear() + '-' + pad(d.getMonth() + 1) + '-' + pad(d.getDate()) + 'T' + pad(d.getHours()) + ':' + pad(d.getMinutes()) + ':' + pad(d.getSeconds()); };
  let shown = PAGE, multiDay = false, inView = evs;
  function setRange(){
    const r = V().range || [evs.length ? evs[evs.length - 1].t : 0, evs.length ? evs[0].t : 0];
    from.value = local(Math.floor(r[0])); to.value = local(Math.ceil(r[1]));
    multiDay = local(r[0]).slice(0, 10) !== local(r[1]).slice(0, 10);
    inView = evs.filter(e => e.t >= r[0] && e.t <= r[1]);
  }
  setRange();
  onView.push(() => { setRange(); shown = PAGE; render(); });
  function filtered(){
    const terms = q.value.toLowerCase().split(/\s+/).filter(Boolean);
    const a = on.checked && from.value ? new Date(from.value).getTime() / 1000 : -Infinity;
    const b = on.checked && to.value ? new Date(to.value).getTime() / 1000 : Infinity;
    return inView.filter(e => e.t >= a && e.t <= b &&
      terms.every(w => (e.iso + ' ' + e.kind + ' ' + e.d).toLowerCase().includes(w)));
  }
  function render(){
    const f = filtered(), vis = f.slice(0, shown);
    cnt.textContent = f.length === inView.length ? inView.length + ' total' : f.length + ' of ' + inView.length;
    box.classList.toggle('has', !!q.value);
    if (!f.length) { el.innerHTML = '<p class=sub>' + (inView.length ? 'No events match the filter.' : 'none') + '</p>'; return; }
    const rows = vis.map(e => '<tr><td class=time>' + esc(multiDay ? e.iso.slice(5, 10) + ' ' + e.iso.slice(11, 19) : e.iso.slice(11, 19)) +
      '</td><td class="kind' + (e.bad ? ' bad' : '') + '">' + esc(e.kind) + '</td><td>' + esc(e.d) + '</td></tr>').join('');
    const left = f.length - vis.length;
    el.innerHTML = '<div class=scroll><table><tr><th>time</th><th>kind</th><th>detail</th></tr>' + rows + '</table></div>' +
      (left > 0 ? '<div class=morebar><button type=button data-more>more — next ' + Math.min(PAGE, left) + ' of ' + left + ' older</button></div>' : '');
  }
  const reset = () => { shown = PAGE; render(); };
  q.addEventListener('input', reset);
  x.addEventListener('click', () => { q.value = ''; q.focus(); reset(); });
  on.addEventListener('change', () => { from.disabled = to.disabled = !on.checked; reset(); });
  from.addEventListener('input', reset); to.addEventListener('input', reset);
  el.addEventListener('click', e => { if (e.target.closest('[data-more]')) { shown += PAGE; render(); } });
  render();
})();
})();
"""


FLAP_GAP_S = 120


def collapse_pressure_events(events):
    """Merge runs of pressure_change events less than FLAP_GAP_S apart into one
    pressure_flapping row (older logs record every flip; the daemon now batches them)."""
    out, run = [], []

    def flush():
        if len(run) == 1:
            out.append(run[0])
        elif run:
            levels = sorted({run[0]["old"]} | {e["new"] for e in run})
            out.append({"t": run[0]["t"], "iso": run[0]["iso"], "kind": "pressure_flapping",
                        "flips": len(run), "levels": [oomph.PRESSURE.get(x, x) for x in levels],
                        "until": run[-1]["iso"][11:19], "now": oomph.PRESSURE.get(run[-1]["new"], run[-1]["new"]),
                        "swap_used_gb": run[-1].get("swap_used_gb")})
        run.clear()
    for e in events:
        if e.get("kind") == "pressure_change" and "old" in e:
            if run and e["t"] - run[-1]["t"] > FLAP_GAP_S:
                flush()
            run.append(e)
            continue
        flush()
        out.append(e)
    flush()
    return out


VOLUME_WHAT = {"mounted": "mounted", "unmounted": "unmounted", "watched": "watched", "unwatched": "no longer watched"}


def _event_detail(e):
    """An event's fields for a line of `oomph report`; a volume's in words ("Datasets unmounted"),
    the busiest of a saturation by name with a count."""
    if e.get("kind") == "volume":
        name = next((e[k] for k in ("name", "mount", "pool") if isinstance(e.get(k), str) and e[k]), "a disk")
        what = e.get("what")
        return "%s %s%s" % (name, VOLUME_WHAT.get(what, "changed") if isinstance(what, str) else "changed",
                            " (%d changes)" % e["changes"] if oomph._finite(e.get("changes")) and e["changes"] > 1 else "")
    if e.get("kind") == "cpu_saturated" and isinstance(e.get("top"), dict):
        cnt = e.get("top_n") if isinstance(e.get("top_n"), dict) else {}
        rows = [{"name": k, "cpu": v, "n": cnt.get(k)} for k, v in e["top"].items() if oomph._finite(v)]
        e = {k: v for k, v in e.items() if k not in ("top", "top_n")}
        return ", ".join(["%s=%s" % (k, v) for k, v in e.items() if k not in ("t", "iso", "kind")] +
                         (["busiest: " + names_text(rows, "cpu", "%.1f")] if rows else []))[:300]
    if e.get("kind") == "pressure_change" and "old" in e:
        e = dict(e, old=oomph.PRESSURE.get(e["old"], e["old"]), new=oomph.PRESSURE.get(e["new"], e["new"]))
    skip = {"t", "iso", "kind"}
    return ", ".join("%s=%s" % (k, json.dumps(v) if isinstance(v, (dict, list)) else v)
                     for k, v in e.items() if k not in skip)[:300]


def cmd_report(args):
    since, until = oomph.window(args)
    samples = oomph.load_samples(since, until)
    events = oomph.load_events(since, until)
    if not samples:
        print("no samples in window")
        return 1
    span = samples[-1]["t"] - samples[0]["t"]
    bucket = max(60, int(span / 36 // 60 * 60) or 60)
    lin = samples[-1].get("os") == "linux"   # 03 §3.9 (L3): what is available and the stall time, groups
    if lin:
        print("%-8s %-8s %6s %6s %6s %6s %5s %6s  %s" % ("time", "level", "app", "avail", "swap", "disk", "kills", "stall",
                                                       "biggest group"))
    else:
        print("%-8s %-8s %6s %6s %6s %6s %5s %4s  %s" % ("time", "pressure", "app", "compr", "swap", "disk", "kills", "away", "biggest app"))
    cur, rows = None, []
    for s in samples:
        b = int(s["t"] // bucket)
        if b != cur:
            rows.append([])
            cur = b
        rows[-1].append(s)
    w = max(80, oomph.term_width())
    for r in rows:
        worst = max(r, key=lambda s: (s.get("pressure", 0), s.get("swap_used_gb", 0)))
        g = (worst.get("groups") or [{}])[0]
        size = " %.1fG" % (g.get("mb", 0) / 1024)
        if lin:
            st = [x["psi"]["mem_some"] for x in r if isinstance(x.get("psi"), dict) and oomph._finite(x["psi"].get("mem_some"))]
            print("%-8s %-8s %6.1f %6.1f %6.1f %6.0f %5d %6s  %s%s" % (
                datetime.datetime.fromtimestamp(r[0]["t"]).strftime("%H:%M"), oomph.PRESSURE.get(worst.get("pressure", 0)),
                worst["app_gb"], oomph.available_gb(worst) or 0, worst["swap_used_gb"], worst["disk_free_gb"],
                sum(s.get("jetsam_kills", 0) for s in r), "%.1f%%" % max(st) if st else "–",
                oomph.fit_group(oomph.term_text(g.get("name", "")), w - 60 - len(size)), size))
            continue
        print("%-8s %-8s %6.1f %6.1f %6.1f %6.0f %5d %4s  %s%s" % (
            datetime.datetime.fromtimestamp(r[0]["t"]).strftime("%H:%M"), oomph.PRESSURE.get(worst.get("pressure", 0)),
            worst["app_gb"], worst["compressed_gb"], worst["swap_used_gb"], worst["disk_free_gb"],
            sum(s.get("jetsam_kills", 0) for s in r), "yes" if any(oomph.is_away(s) for s in r) else "",
            oomph.fit_group(oomph.term_text(g.get("name", "")), w - 58 - len(size)), size))
    summ = summarize(samples, events)
    for title, key in (("groups" if lin else "apps", "group_risers"), ("processes", "process_risers")):
        print("\nbiggest risers (%s):" % title)
        for x in summ[key][:8]:
            print("  +%6d MB  %-*s peak %d MB at %s" % (x["rise_mb"], w - 56, oomph.fit_group(oomph.term_text(x["name"]), w - 56),
                                                      x["peak_mb"], x["peak_iso"]))
    names = {}
    for x in samples:
        for d in oomph.disk_pools_of(x):
            names[d["id"]] = str(d.get("name") or d["id"])
    res = resource_summary_lines(summ, names)
    if res:
        print("\nother resources:")
        for line in res:
            print("  " + oomph.cut_end(oomph.term_text(line), w - 2))
    notable = [e for e in events if e.get("kind") not in ("jetsam", "oom_kill", "notified")]
    if summ.get("cgroup_kills") is not None:  # Linux: by the kernel's OOM killer and the user-space killers
        if summ["jetsam_kills"] or summ["cgroup_kills"]:
            print("\nOOM kills: %d of the machine, %d at a cgroup's own limit   most: %s" % (
                summ["jetsam_kills"], summ["cgroup_kills"], oomph.term_text(", ".join(
                    "%s ×%d" % kv for kv in list((summ.get("most_killed") or {}).items())[:5]) or "–")))
    elif summ["jetsam_kills"]:
        print("\njetsam kills: %d   reasons: %s" % (summ["jetsam_kills"], summ["jetsam_reasons"]))
    if notable:
        print("\nevents:")
        for e in notable[-30:]:
            print("  %s  %-16s %s" % (oomph.term_text(str(e.get("iso") or "")[11:19]), oomph.term_text(str(e.get("kind")))[:40],
                                      oomph.cut_end(oomph.term_text(_event_detail(e)), w - 29)))
    return 0


def resource_summary_lines(summ, names=None):
    """The summary's other resources in words (roadmap 02 §5.3): the CPU's and the GPU's peaks with
    who was busiest then, GPU memory, the least free space per disk, the biggest writers. Nothing for
    samples before 1.9.1. The GPU's figure is named as what it is (full speed, or busy time)."""
    out = []
    if summ.get("max_cpu_busy") is not None:
        top = names_text((summ.get("names_cpu_at_peak") or by_names(summ.get("top_cpu_at_peak"), "cpu"))[:3], "cpu", "%.1f")
        out.append("cores: at most %.1f%s busy, at %s%s" % (
            summ["max_cpu_busy"], " of %d" % summ["cpu_n"] if summ.get("cpu_n") else "",
            (summ.get("max_cpu_at") or "")[11:16], " (%s)" % top if top else ""))
    top = names_text(by_names(summ.get("top_gpu_at_peak"), "gpu")[:3], "gpu", "%.0f %%")
    if summ.get("max_gpu_util") is not None:
        out.append("gpu: at most %.0f %% of full speed, at %s%s" % (summ["max_gpu_util"],
                                                                    (summ.get("max_gpu_util_at") or "")[11:16],
                                                                    " (%s)" % top if top else ""))
    if summ.get("max_gpu_busy") is not None:
        out.append("gpu: busy at most %.0f %% of the time (speed not reported), at %s%s" % (
            summ["max_gpu_busy"], (summ.get("max_gpu_busy_at") or "")[11:16],
            " (%s)" % top if top and summ.get("max_gpu_util") is None else ""))
    if summ.get("max_gpu_mem_gb") is not None:
        out.append("gpu memory: at most %.1f GB" % summ["max_gpu_mem_gb"])
    if summ.get("min_free_gb"):
        out.append("disks, least free: " + " · ".join("%s %.1f GB" % ((names or {}).get(k, k), v)
                                                      for k, v in summ["min_free_gb"].items()))
    if summ.get("writers"):
        out.append("writing to disk, peak: " + ", ".join("%s %.1f MB/s at %s" % (r["name"], r["peak_mb_s"], r["at"][:5])
                                                          for r in summ["writers"][:3]))
    if any(summ.get("max_net_%s_mbps" % k) is not None for k in ("down", "up", "if_down", "if_up")):
        out.append(oomph._T().report_line(summ))  # internet traffic (NET, 1.15)
    return out


def _report_dir():
    """Where a report goes without -o (03 §12.4): never a shared folder like /tmp, which `sudo oomph html` would
    write into as root. $TMPDIR where it is this account's own (a Mac's per-user one), else $XDG_RUNTIME_DIR/oomph
    (in a runtime folder of this account's), else `reports` in this account's state folder (root's own home, by
    its account, not $HOME, under sudo); each 0700. None if none can be had."""
    uid = os.geteuid()
    t = os.environ.get("TMPDIR") or ""
    if os.path.isabs(t) and oomph._own_dir(t, uid):
        return t
    x = os.environ.get("XDG_RUNTIME_DIR") or ""
    home = pwd.getpwuid(uid).pw_dir if uid == 0 else None
    cands = [os.path.join(x, oomph.CMD)] if os.path.isabs(x) and oomph._own_dir(x, uid) else []
    cands.append(os.path.join(home, ".local", "state", oomph.CMD, "reports") if home else os.path.join(oomph.STATE_DIR, "reports"))
    for d in cands:
        try:
            os.makedirs(d, 0o700, exist_ok=True)
        except OSError:
            continue
        if oomph._own_dir(d, uid):
            return d
    return None


def _report_write(stem, text, out=None):
    """Write a report: to `out` (-o: the caller's choice), else as <stem>-<random>.html, created new (O_EXCL,
    never through a link) in _report_dir(), where those older than a week are removed. Its path, or None."""
    if out:
        with open(out, "w") as f:
            f.write(text)
        return out
    d = _report_dir()
    if d is None:
        print("%s: no folder of your own to write the report into: name one with -o FILE" % oomph.CMD, file=sys.stderr)
        return None
    try:
        for n in os.listdir(d):
            f = os.path.join(d, n)
            if n.startswith(oomph.CMD + "-") and n.endswith(".html") and time.time() - os.lstat(f).st_mtime > 7 * 86400:
                os.unlink(f)
    except OSError:
        pass
    p = os.path.join(d, "%s-%s.html" % (stem, oomph._token_hex(4)))
    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(text)
    return p


def _open_report(p):
    """Show a written report: `open` on a Mac; on Linux xdg-open where there is one and a desktop to show it on
    (never as root); otherwise the printed path is all."""
    import shutil
    if sys.platform == "darwin":
        cmd = ["/usr/bin/open", p]
    else:
        xo = shutil.which("xdg-open")
        if not xo or os.geteuid() == 0 or not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
            return
        cmd = [xo, p]
    try:
        subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        pass


def cmd_html(args):
    since, until = oomph.window(args, "24h")
    out = None
    if "-o" in args:
        out = args[args.index("-o") + 1]
    s = oomph.load_samples(since, until)
    e = oomph.load_events(since, until)
    out = _report_write("%s-report" % oomph.CMD, render_html(s, e, "Memory report"), out)
    if out is None:
        return 1
    print(out)
    if "--open" in args:
        _open_report(out)
    return 0
