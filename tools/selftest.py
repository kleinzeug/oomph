#!/usr/bin/python3 -I
"""Unprivileged smoke test for the daemon and CLI. Used by CI; safe to run locally.

Samples the real system into a temporary log directory, feeds the daemon a synthetic
jetsam storm, checks that an incident opens and closes with a report, and runs every
CLI command against the result. Run: /usr/bin/python3 -I tools/selftest.py
"""
import ast
import datetime
import gzip
import io
import json
import os
import re
import select
import shutil
import subprocess
import sys
import tempfile
import time
from contextlib import redirect_stderr, redirect_stdout

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.environ["OOMPH_DIR"] = tempfile.mkdtemp(prefix="oomph-selftest-")
os.environ["OOMPH_LEDGER_DIR"] = os.path.join(os.environ["OOMPH_DIR"], "ledger")
os.environ["OOMPH_STATE_DIR"] = os.path.join(os.environ["OOMPH_DIR"], "state")  # pins and settings: never the real ones
os.environ["OOMPH_IOREPORT"] = "0"  # the daemon samples below never start the IOReport helper, whatever this Mac's config says
os.environ["OOMPH_CONFIG"] = os.path.join(os.environ["OOMPH_DIR"], "no-config.json")  # no switch of this machine's own
os.environ.pop("OOMPH_NO_IOREPORT", None)
sys.path.insert(0, os.path.join(ROOT, "daemon"))
sys.path.insert(1, os.path.join(ROOT, "tools"))
sys.stdout.reconfigure(line_buffering=True)  # CI's log gets each line as it comes, not ten bursts (TESTS-3)

import oomph  # noqa: E402
import oomphd  # noqa: E402
import oomph_measure  # noqa: E402
import testkit  # noqa: E402  the suite runner: timeouts, streaming, timing

# On a Mac everything runs. Elsewhere (CI's Linux jobs) the portable half runs on a stand-in for a
# Mac's backend (tools/fixtureplat.py), so that its checks keep their macOS meaning, and what needs a
# Mac's tools or a measuring child process is skipped; the Linux backend and the CLI on it are
# tools/linuxtest.py's, which runs at the end. OOMPH_SELFTEST_PORTABLE=1 tries that run on a Mac.
MAC = sys.platform == "darwin" and os.environ.get("OOMPH_SELFTEST_PORTABLE") != "1"
if not MAC:
    import fixtureplat  # noqa: E402
    oomph._plat = fixtureplat
P = oomph.plat()
LOG = os.environ["OOMPH_DIR"]
failures = []


def check(cond, what):
    print(("ok    " if cond else "FAIL  ") + what)
    if not cond:
        failures.append(what)


# ----- the sections (TESTS-5, 1.16). Every top-level "# --- " line below starts one, which runs to the next; each runs
# in this module's namespace, as the code always did, but on its own: an exception ends only its section, as one FAIL
# with its traceback, and every global a section had patched in oomph's modules, subprocess.Popen and os.environ is
# put back before the next one runs (a section that ends normally keeps what it set: later ones may build on it).
#   tools/selftest.py --list              the sections, numbered
#   tools/selftest.py WORD ...            only the sections whose title has one of the words (case does not matter);
#                                         one that needs an earlier section's names fails with a NameError, which
#                                         names that dependency
END = "# === the end of the sections: _run_sections prints the summary and exits"


def _sections():
    """(title, first line, source) of each section of this file, the code before the first one excluded (it ran)."""
    src = open(os.path.abspath(__file__), encoding="utf-8").read()
    lines = src.splitlines(keepends=True)
    tree = ast.parse(src)
    inside = set()      # the lines of a top-level statement's second line on: no section starts there
    for n in tree.body:
        inside.update(range(n.lineno + 1, n.end_lineno + 1))
    here = next(i for i, x in enumerate(lines, 1) if x.startswith("def _sections():"))
    end = next(i for i, x in enumerate(lines, 1) if x.rstrip("\n") == END)
    starts = [i for i, x in enumerate(lines, 1) if here < i < end and x.startswith("# --- ") and i not in inside]
    return [(lines[a - 1][6:].strip(), a, "".join(lines[a - 1:b - 1]))
            for a, b in zip(starts, starts[1:] + [end])]


def _patched():
    """What the sections patch, to put back after one that raised: each oomph module's, Popen's and the environment's."""
    mods = [m for k, m in list(sys.modules.items()) if m is not None and (k.startswith("oomph") or k in (
        "testkit", "fixtureplat"))]
    return ([(vars(m), dict(vars(m))) for m in mods], dict(vars(subprocess.Popen)), dict(os.environ))


def _restore(saved):
    mods, popen, env = saved
    for d, old in mods:
        for k in [k for k in d if k not in old]:
            del d[k]
        d.update(old)
    for k, v in popen.items():
        if vars(subprocess.Popen).get(k) is not v:
            setattr(subprocess.Popen, k, v)
    os.environ.clear()
    os.environ.update(env)


def _run_sections(argv):
    import traceback
    secs = _sections()
    if "--list" in argv:
        for i, (title, a, _) in enumerate(secs, 1):
            print("%2d  %-6d %s" % (i, a, title[:100]))
        return 0
    words = [w.lower() for w in argv if not w.startswith("-")]
    for title, a, code in secs:
        if words and not any(w in title.lower() for w in words):
            continue
        saved = _patched()
        try:
            exec(compile("\n" * (a - 1) + code, os.path.abspath(__file__), "exec"), globals())
        except SystemExit:
            raise
        except BaseException as e:   # noqa: B902  (a KeyboardInterrupt ends the run as before)
            if isinstance(e, KeyboardInterrupt):
                raise
            print(traceback.format_exc().rstrip())
            check(False, "section %r raised %s: %s" % (title[:60], type(e).__name__, str(e)[:200]))
            _restore(saved)
    print("\n%s — logs in %s" % ("FAILED (%d)" % len(failures) if failures else "all checks passed", LOG))
    return 1 if failures else 0


sys.exit(_run_sections(sys.argv[1:]))


# --- raw collectors
s = P.system_memory()
check(s["ram_gb"] > 0, "system_memory: RAM %.0f GB, pressure %s, swap %.1f/%.1f GB, disk %.0f GB free"
      % (s["ram_gb"], s["pressure"], s["swap_used_gb"], s["swap_total_gb"], s["disk_free_gb"]))
a = P.away_state()
check("idle_s" in a, "away_state: idle %ss, display_on=%s" % (a["idle_s"], a["display_on"]))
if MAC:  # LOGGER-1: pmset and the Root plist at most once a minute, and at once when someone is back
    real_slow, real_idle, reads, idles = P._away_slow_read, P._idle_ns, [], iter([500, 510, 3, 4])
    P._away_slow_read = lambda: reads.append(1) or dict(real_slow())
    P._idle_ns = lambda: next(idles) * 10 ** 9
    P._away_slow.clear()
    try:
        got = [P.away_state(now=1000.0)["idle_s"], P.away_state(now=1030.0)["idle_s"], P.away_state(now=1040.0)["idle_s"],
               P.away_state(now=1101.0)["idle_s"]]
    finally:
        P._away_slow_read, P._idle_ns = real_slow, real_idle
        P._away_slow.clear()
    check(got == [500, 510, 3, 4] and len(reads) == 3,
          "away_state: the idle time every sample, the display, lock and preventers once a minute and at once when "
          "the idle time drops (%s, %d reads)" % (got, len(reads)))
    # LOGGER-1 (b): IOKit in-process reads what ioreg and pmset print (both read twice: an assertion may come or go)
    check(P._iokit() is not None, "away_state: IOKit and CoreFoundation load for the in-process reads")
    real_iokit = P._iokit

    def _idle_agree(a, b):   # both None on a machine without HIDIdleTime (a VM may lack it)
        return a is None and b is None or None not in (a, b) and abs(a - b) < 5 * 10 ** 9
    for _try in range(3):
        mine = (P._idle_ns(), P._away_slow_read())
        P._iokit = lambda: None
        try:
            theirs = (P._idle_ns(), P._away_slow_read())
        finally:
            P._iokit = real_iokit
        if mine[1] == theirs[1] and _idle_agree(mine[0], theirs[0]):
            break
    check(mine[1] == theirs[1] and _idle_agree(mine[0], theirs[0]),
          "away_state: IOKit reads what the children print (idle %s/%s s, %s)" % (
              mine[0] and mine[0] // 10 ** 9, theirs[0] and theirs[0] // 10 ** 9,
              "same" if mine[1] == theirs[1] else "%s vs %s" % (mine[1], theirs[1])))

    def _gpu_shape(reg):   # what may not change between two reads: the devices and their clients' pids
        return reg and [(d["name"], d["usage"], {k: v[0] for k, v in d["clients"].items()}) for d in reg]
    for _try in range(3):
        mine = _gpu_shape(P.gpu_registry())
        P._iokit = lambda: None
        try:
            theirs = _gpu_shape(P.gpu_registry())
        finally:
            P._iokit = real_iokit
        if mine == theirs:
            break
    check(mine is not None and mine == theirs, "gpu_registry: IOKit reads the devices and clients ioreg prints (%s)" % (
        "%d devices, %d clients" % (len(mine), sum(len(d[2]) for d in mine)) if mine and mine == theirs
        else "%s vs %s" % (mine, theirs)))
    # a missed CFRelease or IOObjectRelease would leak on every sample, in the root logger: the footprint stays put
    # over a few thousand reads (the away parts are read once a minute, the registry every sample while the GPU works)
    for _ in range(200):
        P._idle_ns(), P._away_slow_read(), P.gpu_registry()
    fp0 = P.proc_rusage(os.getpid())[0]
    for _ in range(2000):
        P._idle_ns(), P._away_slow_read()
    for _ in range(500):
        P.gpu_registry()
    grew = P.proc_rusage(os.getpid())[0] - fp0
    check(grew < 1 << 20, "away_state, gpu_registry: IOKit reads leak nothing (%+d KB over 2000 + 500 reads)" % (grew >> 10))
procs = P.collect_procs()
top, groups, sessions = oomphd.summarize_procs(procs)
# a Mac runs hundreds; a container (CI's Debian and Rocky jobs, as an unprivileged user) only a handful
check(len(procs) > (10 if MAC else 2) and os.getpid() in procs and top and top[0]["mb"] > 0,
      "collect_procs: %d processes, biggest %s (%d MB)"
      % (len(procs), top[0]["name"] if top else "?", top[0]["mb"] if top else 0))

# --- daemon: sample, synthetic storm, incident lifecycle
d = oomphd.Daemon()
d.notify = lambda title, msg, **kw: d.event("notified", title=title, msg=msg, **kw)
d.evaluate(d.sample())
for i in range(12):
    d.handle_log({"eventMessage": "[gui/501/com.apple.example [%d]:] exited with exit reason "
                  "(namespace: 1 code: 0xd) - OS_REASON_JETSAM, ran for 10ms" % (1000 + i),
                  "processImagePath": "/sbin/launchd"})
d.handle_log({"eventMessage": "(CoreDiagnostics) Process exampled [1234] killed by jetsam reason low-swap",
              "processImagePath": "/usr/libexec/ReportSystemMemory"})
s = d.sample()
d.evaluate(s)
check(s["jetsam_kills"] == 12, "jetsam kills aggregated into the sample (%d)" % s["jetsam_kills"])
check(d.incident is not None, "jetsam storm opened an incident")
iid = d.incident["id"] if d.incident else None
kinds = {r["kind"] for r in (d.incident or {}).get("reasons", [])}
check({"jetsam_storm", "jetsam_report"} <= kinds, "incident triggers: %s" % sorted(kinds))
if d.incident:
    d.incident["last_trigger"] -= oomphd.INCIDENT_CLOSE_AFTER + 60
time.sleep(1.1)
d.evaluate(d.sample())
check(d.incident is None, "incident closed after the trigger cleared")
inc_dir = os.path.join(LOG, "incidents", iid or "missing")
check(os.path.exists(os.path.join(inc_dir, "report.html")), "incident report.html written")
inc = json.load(open(os.path.join(inc_dir, "incident.json"))) if iid else {}
check(inc.get("summary", {}).get("jetsam_kills") == 12, "incident.json summary counts the kills")
check(os.path.exists(os.path.join(LOG, "current.json")), "current.json written")
cj = json.load(open(os.path.join(LOG, "current.json")))
check(cj.get("fmt") == oomph.FMT and set((cj.get("view") or {}).get("tiles") or {}) >= {"memory", "cpu", "gpu", "disk"}
      and (cj.get("view") or {}).get("capsule", {}).get("text") and isinstance(cj.get("margin_gb"), (int, float)),
      "current.json (1.16.0): its format, the view block (the capsule and every tile's words, computed once by the "
      "logger: PARITY-1) and the margin admission keeps")
# the day split (ARCH-10, 1.16.0): the day file has every chart figure and no process list; the process file has the
# lists, joined by t, and the readers of whole samples get them back
_today = datetime.date.today().isoformat()
_rows = [json.loads(x) for x in open(os.path.join(LOG, "samples-%s.jsonl" % _today)) if x.strip()]
_pp = os.path.join(LOG, "procs-%s.jsonl" % _today)
_procs = [json.loads(x) for x in open(_pp) if x.strip()] if os.path.exists(_pp) else []
_whole = oomph.load_samples(_rows[0]["t"] - 1, _rows[-1]["t"] + 1) if _rows else []
check(_rows and not any(set(r) & set(oomph.PROC_LISTS) for r in _rows) and all("app_gb" in r for r in _rows)
      and _procs and all(p.get("top") and p["t"] in {r["t"] for r in _rows} for p in _procs)
      and len(_whole) == len(_rows) and all(w.get("top") for w in _whole if w["t"] in {p["t"] for p in _procs})
      and [w["t"] for w in oomph.iter_samples(_rows[0]["t"] - 1, _rows[-1]["t"] + 1)] == [w["t"] for w in _whole],
      "the day split (ARCH-10): samples-DAY without process lists, procs-DAY with them by t (%d of %d samples), "
      "load_samples and iter_samples join them" % (len(_procs), len(_rows)))
_old = (datetime.date.today() - datetime.timedelta(days=2)).isoformat()
_gone = (datetime.date.today() - datetime.timedelta(days=oomphd.RETAIN_DAYS + 2)).isoformat()
for _n in ("samples-%s.jsonl" % _old, "procs-%s.jsonl" % _old, "samples-%s.jsonl" % _gone, "procs-%s.jsonl" % _gone):
    with open(os.path.join(LOG, _n), "w") as _f:
        _f.write('{"t": 1}\n')
d.maintenance()
check(all(os.path.exists(os.path.join(LOG, n + ".gz")) and not os.path.exists(os.path.join(LOG, n))
          for n in ("samples-%s.jsonl" % _old, "procs-%s.jsonl" % _old))
      and not any(os.path.exists(os.path.join(LOG, n)) for n in ("samples-%s.jsonl" % _gone, "procs-%s.jsonl" % _gone)),
      "maintenance compresses a past day's process file with its samples, and drops both past the retention")

# LOGGER-11: the children of one steady sample have a budget (a new reading must raise it in its commit), and the GPU
# registry, a 175 KB dump, is read every sample only while the GPU works
if MAC:
    real_popen, spawned = subprocess.Popen.__init__, []

    def _counting(self, args, *a, **k):
        spawned.append(os.path.basename(str(args[0] if isinstance(args, (list, tuple)) else args)))
        return real_popen(self, args, *a, **k)
    db = oomphd.Daemon()
    _dw, slow_reads = oomph.plat(), []
    real_slow = _dw._away_slow_read
    _dw._away_slow_read = lambda: (slow_reads.append(len(spawned)), real_slow())[1]
    subprocess.Popen.__init__ = _counting
    try:
        for _ in range(3):      # (the first ones also ask diskutil once per disk and read the slow away parts)
            db.sample()
        del spawned[:], slow_reads[:]
        db.sample()
        steady = [x for x in spawned if x != "diskutil"]   # (asked once per disk, one a sample, until each answered)
    finally:
        subprocess.Popen.__init__ = real_popen
        _dw._away_slow_read = real_slow
    # the away state's slow parts are read every AWAY_SLOW_S and at once when someone is back at the keyboard, in-process
    # (LOGGER-1 b); when IOKit failed and they were read in the counted sample through pmset and the console's ioreg,
    # those two children are theirs, not the steady sample's
    if slow_reads:
        for _x in ("pmset", "ioreg"):
            if _x in steady:
                steady.remove(_x)
    FORK_BUDGET = 3   # vm_stat, route, nice (nettop); the idle time and the GPU registry are IOKit's (LOGGER-1 b, 11)
    check(len(steady) <= FORK_BUDGET, "a steady sample forks at most %d children (%s%s)" % (
        FORK_BUDGET, steady, "; the away state's slow parts were read too" if slow_reads else ""))

# --- jetsam exits via `log show` polling: parsed, deduplicated across overlapping windows
real_run = oomphd.run
line = lambda i: json.dumps({"timestamp": "2026-11-19 03:52:57.%06d+0100" % i, "machTimestamp": 1000 + i,
                             "processImagePath": "/sbin/launchd",
                             "eventMessage": "[gui/501/com.apple.svc%d [%d]:] exited with exit reason (namespace: 1 "
                                             "code: 0xd) - OS_REASON_JETSAM, ran for 5ms" % (i % 3, 500 + i)})
fake_out = "\n".join(line(i) for i in range(15)) + '\n{"count":15,"finished":1}\n'
oomphd.run = lambda cmd, timeout=10: fake_out
d2 = oomphd.Daemon()
cur = d2.poll_jetsam(time.time() - 30)
cur = d2.poll_jetsam(cur)  # same lines again (overlapping window)
check(d2.jet["kills"] == 15, "jetsam poll: 15 launchd exits counted once despite overlap (%d)" % d2.jet["kills"])
check(any(x["kind"] == "jetsam_storm" for x in d2.pending_triggers), "jetsam poll: 15 kills in a minute is a storm")
oomphd.run = lambda cmd, timeout=10: ""
check(d2.poll_jetsam(123.0) == 123.0, "jetsam poll: a failed query keeps its window for the retry")
oomphd.run = real_run
d3 = oomphd.Daemon()
hot3 = [d3.jetsam_hot()]
d3.pressure_now = 2
hot3.append(d3.jetsam_hot())
d3.pressure_now = 4
hot3.append(d3.jetsam_hot())
d3.pressure_now = 1
d3.handle_log({"eventMessage": "(CoreDiagnostics) Process exampled [1234] killed by jetsam reason low-swap",
               "processImagePath": "/usr/libexec/ReportSystemMemory"})
hot3 += [d3.jetsam_hot(), d3.jetsam_hot(time.time() + 61)]
check(hot3 == [False, False, True, True, False] and "OS_REASON_JETSAM" not in oomph.STREAM_PREDICATE and
      oomph.JETSAM_EXIT_PREDICATE in oomph.SYSLOG_PREDICATE,
      "jetsam poll: every 10 s only while memory is critical or a minute after a jetsam kill, else every 60 s; the "
      "stream's predicate leaves out the launchd lines it never gets (LOGGER-3) %s" % hot3)
if MAC:  # the real `log show` query needs macOS
    out = oomphd.run(["/usr/bin/log", "show", "--style", "ndjson", "--last", "20s", "--predicate", oomph.JETSAM_EXIT_PREDICATE], timeout=60)
    check('"finished"' in out, "jetsam poll: the real `log show` query runs")
else:
    print("skip  the real `log show` query needs macOS")

# --- stall vs. sleep, unowned memory, pressure flapping
d2.pending_triggers = []
d2.prev_t, d2.prev_up = time.time() - 120, P.uptime_s() - 118  # 2 min apart, awake throughout
st = d2.sample()
check(st.get("stall") and any(x["kind"] == "stall" for x in d2.pending_triggers), "awake 2-min gap reported as a stall")
d2.prev_t, d2.prev_up = time.time() - 600, P.uptime_s() - 5   # 10 min apart, asleep almost all of it
st = d2.sample()
check(not st.get("stall"), "asleep 10-min gap reported as sleep, not a stall")
check(isinstance(st.get("unowned_gb"), float) and st["unowned_gb"] < oomph.unowned_limit_gb(st["ram_gb"]),
      "ownership: %.1f GB unowned now (procs %.1f GB), below the %.0f GB limit"
      % (st.get("unowned_gb") or -1, st.get("procs_gb") or -1, oomph.unowned_limit_gb(st["ram_gb"])))
evs = []
d2.event = lambda kind, **kw: evs.append(dict(kw, kind=kind))
d2.notify = lambda *a, **kw: None
d2.open_incident = lambda t, reasons: setattr(d2, "incident", {"id": "x", "reasons": list(reasons), "last_trigger": t})
base = dict(st, pressure=1, unowned_gb=2.0, swap_used_gb=0.0, disk_free_gb=60.0)
t0 = time.time()
for i, pr in enumerate([1, 2, 4, 2, 4, 2, 4, 2] + [2] * 14):
    d2.evaluate(dict(base, t=t0 + 5 * i, pressure=pr))
kinds = [e["kind"] for e in evs]
flap = [e for e in evs if e["kind"] == "pressure_flapping"]
check(kinds.count("pressure_change") == 1 and len(flap) == 1 and flap[0]["flips"] == 6,
      "pressure flapping batched: %s" % [(e["kind"], e.get("flips")) for e in evs])
d2.incident = None
leak = dict(base, unowned_gb=140.0, procs_gb=15.0)
for i in range(15):
    d2.evaluate(dict(leak, t=t0 + 200 + 5 * i))
check(d2.incident and any(r["kind"] == "unowned" for r in d2.incident["reasons"]) and
      any(e["kind"] == "unowned_memory" for e in evs), "140 GB unowned for a minute opens an incident")
check(oomph.verdict(leak)["level"] == "tight" and "outside any process" in " ".join(oomph.verdict(leak)["reasons"]),
      "verdict: unowned memory makes it tight")
old = [{"t": t0 + i * 10, "iso": "2026-11-19T05:11:%02d+01:00" % i, "kind": "pressure_change", "old": 2 + 2 * (i % 2),
        "new": 4 - 2 * (i % 2)} for i in range(6)]
col = oomph.collapse_pressure_events(old + [{"t": t0 + 999, "iso": "x", "kind": "sleep_gap"}])
check([e["kind"] for e in col] == ["pressure_flapping", "sleep_gap"] and col[0]["flips"] == 6,
      "report: logged flips collapse into one row")

# --- incidents: headlined by the most severe reason, a kill announced once, the 2-hour limit
d3 = oomphd.Daemon()
notes = []
d3.notify = lambda title, msg, **kw: notes.append(dict(kw, msg=msg))
t3 = time.time() + 7 * 86400  # ids of their own, after every other incident of this test
d3.evaluate(dict(base, t=t3, pressure=4))
id3 = (d3.incident or {}).get("id")
kill = {"kind": "jetsam_report", "t": t3 + 5, "msg": "Processes killed by jetsam, reason low-swap"}
d3.pending_triggers.append(kill)
d3.evaluate(dict(base, t=t3 + 5, pressure=4))
d3.pending_triggers += [dict(kill, t=t3 + 10), {"kind": "dialog", "t": t3 + 10, "msg": "Your system has run out of "
                        "application memory"}, {"kind": "jetsam_storm", "t": t3 + 10, "msg": "storm"}]
d3.evaluate(dict(base, t=t3 + 10, pressure=4))
inc3 = d3.incident or {}
disk3 = json.load(open(os.path.join(LOG, "incidents", str(id3), "incident.json")))
check(inc3.get("id") == id3 and [r["kind"] for r in disk3["reasons"]] == ["jetsam_report", "dialog", "jetsam_storm", "pressure"]
      and disk3.get("opened_by") == "pressure", "a kill after pressure headlines the incident; id and opened_by stay (%s)"
      % [r["kind"] for r in disk3.get("reasons", [])])
check(len(notes) == 2 and notes[1].get("event") == "kill" and kill["msg"] in notes[1]["msg"],
      "a kill after pressure is notified once, past the cool-down (%s)" % [n.get("event") for n in notes])
inc3["start"] -= oomphd.INCIDENT_MAX_S
d3.evaluate(dict(base, t=t3 + 15, pressure=4))
old3 = json.load(open(os.path.join(LOG, "incidents", str(id3), "incident.json")))
new3 = d3.incident or {}
check(old3.get("rolled") and not old3.get("open") and os.path.exists(os.path.join(LOG, "incidents", str(id3), "report.html"))
      and new3.get("continues") == id3 and new3.get("id") != id3 and len(notes) == 2,
      "an incident is closed at 2 hours and continued in a new one without a notification")
new3["last_trigger"] -= oomphd.INCIDENT_CLOSE_AFTER + 60
d3.evaluate(dict(base, t=t3 + 20, pressure=1))
check(d3.incident is None, "the continued incident closes when its triggers clear")
buf = io.StringIO()
with redirect_stdout(buf):
    oomph.main(["incidents"])
check(any(str(id3) in ln and kill["msg"] in ln for ln in buf.getvalue().splitlines()),
      "oomph incidents shows the kill as the headline")


def incident_at(dm, t, **kw):
    """An open incident as run() resumes it, its folder made."""
    dm.incident = dict({"id": "%s-%d" % (dm.__class__.__name__, t), "start": t, "start_iso": "", "last_trigger": t,
                        "open": True, "reasons": [{"kind": "pressure", "t": t, "desc": "x"}]}, **kw)
    os.makedirs(os.path.join(LOG, "incidents", dm.incident["id"]), exist_ok=True)
    return dm.incident["id"]


d4, notes = oomphd.Daemon(), []
d4.notify = lambda title, msg, **kw: notes.append(dict(kw, msg=msg))
t4 = t3 + 86400
id4 = incident_at(d4, t4 - 5 * 3600, last_trigger=t4 - 4.9 * 3600)
d4.pending_triggers.append(dict(kill, t=t4))
d4.evaluate(dict(base, t=t4, pressure=1))
old4 = json.load(open(os.path.join(LOG, "incidents", id4, "incident.json")))
new4 = d4.incident or {}
check(not old4.get("open") and not old4.get("rolled") and new4.get("opened_by") == "jetsam_report"
      and "continues" not in new4 and d4.rolled is None and len(notes) == 1,
      "a kill after a sleep or restart opens a new incident and is notified (%d notes)" % len(notes))

d5, notes = oomphd.Daemon(), []
d5.notify = lambda title, msg, **kw: notes.append(dict(kw, msg=msg))
t5 = t4 + 86400
d5.evaluate(dict(base, t=t5, pressure=4))
d5.incident["start"] -= oomphd.INCIDENT_MAX_S
d5.evaluate(dict(base, t=t5 + 5, pressure=1))
rolled5 = d5.incident is None and d5.rolled is not None
d5.pending_triggers.append(dict(kill, t=t5 + 10))
d5.evaluate(dict(base, t=t5 + 10, pressure=1))
new5 = d5.incident or {}
check(rolled5 and new5.get("continues") and len(notes) == 2 and notes[1].get("event") == "kill",
      "a kill just after a roll-over opens the continuation and is notified once (%s)" % [n.get("event") for n in notes])
new5["start"] -= oomphd.INCIDENT_MAX_S
d5.evaluate(dict(base, t=t5 + 15, pressure=4))
d5.pending_triggers.append(dict(kill, t=t5 + 20))
d5.evaluate(dict(base, t=t5 + 20, pressure=4))
check((d5.incident or {}).get("continues") == new5.get("id") and (d5.incident or {}).get("escalated")
      and len(notes) == 2, "a kill joining the continuation of an announced kill stays silent (%d notes)" % len(notes))

# --- summaries and reports stream: a day of samples, then a 2-hour incident closed by the logger
day_dir = tempfile.mkdtemp(prefix="oomph-selftest-day-")
t_end = (int(time.time()) // 86400 - 3) * 86400 + 0.5  # three days ago, its own files
tmpl = dict(base, top=[{"pid": 100 + i, "name": "proc%d" % i, "mb": 500 + 40 * i, "ppid": 1, "uid": 501, "g": "app%d" % (i % 15)}
                       for i in range(25)], groups=[{"name": "app%d" % i, "mb": 900 + 70 * i, "n": 3} for i in range(15)])
files = {}
times = [t_end - 86400 + 30 * i for i in range(2880 - 240)] + [t_end - 7200 + 5 * i for i in range(1441)]
for i, t in enumerate(times):
    smp = dict(tmpl, t=t, iso=oomphd.now_iso(t), pressure=4 if t >= t_end - 7200 else 1, jetsam_kills=int(i % 97 == 0),
               swap_used_gb=(i % 300) / 100.0, top=[dict(p, pid=p["pid"] + 1000 * (i // 400), mb=p["mb"] + i % 211)
                                                    for p in tmpl["top"]])
    day = oomphd.datetime.date.fromtimestamp(t).isoformat()
    files.setdefault(day, []).append(json.dumps(smp))
for day, lines in files.items():
    open(os.path.join(day_dir, "samples-%s.jsonl" % day), "w").write("\n".join(lines) + "\n")
probe = r"""
import json, os, resource, sys
sys.path.insert(0, sys.argv[1])
import oomphd
t = float(sys.argv[2])
d = oomphd.Daemon()
d.incident = {"id": "day", "start": t - 7200, "start_iso": "", "last_trigger": t - 180, "open": True,
              "reasons": [{"kind": "pressure", "t": t - 7200, "desc": "x"}]}
os.makedirs(os.path.join(oomphd.LOG_DIR, "incidents", "day"), exist_ok=True)
d.close_incident(t)
inc = json.load(open(os.path.join(oomphd.LOG_DIR, "incidents", "day", "incident.json")))
print(json.dumps({"rss_mb": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1048576.0,
                  "samples": inc.get("summary", {}).get("samples"),
                  "report": os.path.getsize(os.path.join(oomphd.LOG_DIR, "incidents", "day", "report.html"))}))
"""
r = subprocess.run([sys.executable, "-I", "-B", "-c", probe, os.path.join(ROOT, "daemon"), str(t_end)],
                   env=dict(os.environ, OOMPH_DIR=day_dir), capture_output=True, text=True, timeout=300)
pr = json.loads(r.stdout.strip().splitlines()[-1]) if r.returncode == 0 and r.stdout.strip() else {}
check(pr.get("samples") == 1441 + 30 and pr.get("report", 0) > 100000 and pr.get("rss_mb", 999) < 96,
      "closing a 2-hour incident on a full day's log stays under 96 MB (%.0f MB, %s samples)%s"
      % (pr.get("rss_mb", -1), pr.get("samples"), "" if pr else ": " + r.stderr.strip()[-300:]))
saved_dir = oomph.LOG_DIR
oomph.LOG_DIR = day_dir
w = (t_end - 7200, t_end)
check(oomph.summarize(oomph.iter_samples(*w), []) == oomph.summarize(oomph.load_samples(*w), []),
      "a summary streamed from the files equals the one from the loaded list")
sub = oomph.load_samples(t_end - 4 * 3600, t_end)
views = oomph.report_views(t_end - 4 * 3600, t_end)
strip = lambda h: re.sub(r"generated [^<]* by|\bnd\d+", "", h)  # noqa: E731
check(strip(oomph.render_html(sub, [], "r", None, views)) ==
      strip(oomph.render_html(oomph.SampleWindow(t_end - 4 * 3600, t_end), [], "r", None, views)),
      "a report from the files read twice equals the one from the loaded list (%d samples)" % len(sub))
oomph.LOG_DIR = saved_dir
shutil.rmtree(day_dir, ignore_errors=True)

# --- CLI against the generated data
for args in (["status"], ["report", "--last", "10m"], ["incidents"], ["incident", "latest"],
             ["html", "--last", "1h", "-o", os.path.join(LOG, "adhoc.html")]):
    buf = io.StringIO()
    with redirect_stdout(buf):
        rc = oomph.main(args)
    check(rc == 0 and buf.getvalue().strip(), "oomph %s" % " ".join(args))
html = open(os.path.join(LOG, "adhoc.html")).read()
check(html.count("<svg") >= 3, "HTML report contains its charts")
check("by %s %s</p>" % (oomph.BRAND, oomph.VERSION) in html and "id=oomph-data" in html,
      "HTML report: the footer names BRAND, the data element keeps its id")
blob = re.search(r'<script type="application/json" id=oomph-data>(.*?)</script>', html, re.S)
rd = json.loads(blob.group(1)) if blob and "<" not in blob.group(1) else {}  # every < escaped (1.14.2)
vw = rd.get("views") or {}
first = next(iter(vw.values()), {})
check(first.get("procs") and first.get("apps") is not None and isinstance(rd.get("events"), list),
      "HTML report embeds its table data per view (%s; %d processes, %d apps, %d events)"
      % ("/".join(vw), len(first.get("procs") or []), len(first.get("apps") or []), len(rd.get("events") or [])))
views = oomph.report_views(0, 86400)
check([v[0] for v in views] == ["24h", "6h", "1h"], "a 24h report switches between 24h / 6h / 1h")

# --- agent protocol: check / verdict / session / MCP
v = oomph.verdict(oomph.sample(with_procs=False))
check(v["level"] in oomph.LEVELS and v["exit_code"] == oomph.LEVELS.index(v["level"]),
      "oomph check: %s, %.1fG free" % (v["level"], v["free_gb"]))
# fixed numbers, not this Mac's: 36 GB RAM, 10 GB free, empty swap (live swap could be full)
fixed = {"ram_gb": 36.0, "app_gb": 20.0, "wired_gb": 4.0, "compressed_gb": 2.0, "swap_used_gb": 0.0,
         "swap_total_gb": 0.0, "jetsam_kills": 0, "unowned_gb": 2.0, "pressure": 1, "disk_free_gb": 60.0}
check(oomph.verdict(fixed)["level"] == "ok", "verdict: ok with 10 GB free, normal pressure, 60 GB disk")
fake = dict(fixed, pressure=2, disk_free_gb=9.8)
check(oomph.verdict(fake)["level"] == "tight", "verdict escalates to tight on WARN pressure / low disk")
fake.update(pressure=4)
check(oomph.verdict(fake)["level"] == "critical", "verdict escalates to critical on CRITICAL pressure")
check(oomph.verdict(dict(fixed, swap_used_gb=7.5, swap_total_gb=8.0, disk_free_gb=12.0))["level"] == "critical",
      "verdict: full swap on a disk too full to grow it is critical")
ses = oomph.find_session()
check(ses is None or ses["total_mb"] >= 0, "oomph session: %s" % ("not under Claude" if ses is None else "pid %s" % ses["pid"]))

reqs = [
    {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                                                                  "clientInfo": {"name": "selftest", "version": "0"}}},
    {"jsonrpc": "2.0", "method": "notifications/initialized"},
    {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
    {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "memory_check", "arguments": {}}},
    {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "incidents", "arguments": {"limit": 3}}},
]
if MAC:  # MCP server in a child process: it measures this machine
    out = subprocess.run(["/usr/bin/python3", "-I", "-B", os.path.join(ROOT, "daemon", "oomph.py"), "mcp"],
                         input="\n".join(json.dumps(r) for r in reqs) + "\n", capture_output=True, text=True,
                         env=dict(os.environ), timeout=60).stdout
    resp = {m["id"]: m for m in map(json.loads, out.strip().splitlines())}
    check(resp.get(1, {}).get("result", {}).get("serverInfo", {}).get("name") == "oomph", "MCP initialize")
    names = [t["name"] for t in resp.get(2, {}).get("result", {}).get("tools", [])]
    check({"memory_check", "my_session", "wait_for_memory", "incidents", "incident", "memory_status",
           "reserve_memory", "release_memory", "reservations", "update_reservation", "reservation_history"} <= set(names),
          "MCP tools/list: %s" % ", ".join(names))
    txt = resp.get(3, {}).get("result", {}).get("content", [{}])[0].get("text", "{}")
    check(json.loads(txt).get("level") in oomph.LEVELS, "MCP tools/call memory_check")
    inc_list = json.loads(resp.get(4, {}).get("result", {}).get("content", [{}])[0].get("text", "null"))
    check(isinstance(inc_list, list) and len(inc_list) >= 1, "MCP tools/call incidents (%d)" % len(inc_list or []))
else:
    print("skip  MCP server in a child process: it measures this machine")
check(os.path.exists(os.path.join(ROOT, "skills", "oomph", "SKILL.md")), "skills/oomph/SKILL.md present")

# --- coordination ledger: decisions against a fixed sample (36 GB RAM, 10 GB free, normal pressure)
fake = dict(oomph.live_sample(with_procs=False), ram_gb=36.0, app_gb=20.0, wired_gb=4.0, compressed_gb=2.0,
            pressure=1, disk_free_gb=60.0, swap_used_gb=0.0, swap_total_gb=0.0)
oomph._sample_override = lambda: dict(fake)
me = {"pid": os.getpid(), "start": None, "kind": "process", "project": ROOT}
other_proc = subprocess.Popen(["/bin/sleep", "120"])
other = {"pid": other_proc.pid, "start": None, "kind": "session", "project": "/tmp/other"}
a = oomph.reserve(4, "build A", me)
check(a["status"] == "granted", "ledger: 4G granted with 10G free (%s)" % a["status"])
b = oomph.reserve(6, "build B", other)
check(b["status"] == "queued" and b["position"] == 1, "ledger: 6G queued behind it (%s)" % b["status"])
c = oomph.reserve(0.5, "small C", other)
check(c["status"] == "queued" and c["position"] == 2, "ledger: small request waits its turn (strict FIFO)")
v = oomph.checked_verdict(other["pid"])
check(v["coordination"]["reserved_by_others_gb"] == 4.0, "check: sees 4G reserved by another session")
r = oomph.release(a["id"])
check(set(r["next_granted"]) == {b["id"], c["id"]}, "ledger: release hands the room to the queue (%s)" % r["next_granted"])
huge = oomph.reserve(20, "huge", me)
check(huge["status"] == "queued", "ledger: oversize request waits while others hold grants")
other_proc.kill()
other_proc.wait()
huge = oomph.reserve(20, "huge", me, ticket=huge["id"])
check(huge["status"] == "granted" and huge.get("note"), "ledger: dead holder reaped; oversize granted when alone")
check(oomph.reserve(40, "x", me)["status"] == "refused", "ledger: request larger than RAM refused")
fake["pressure"] = 4
crit = oomph.reserve(0.1, "during critical", me)
check(crit["status"] == "queued", "ledger: nothing granted while memory is critical")
fake["pressure"] = 1
oomph.release("all", me["pid"])
check(not oomph.read_ledger()["leases"], "ledger: release all clears this holder's entries")
rc = oomph.main(["run", "--reserve", "256M", "--for", "selftest run", "--", "/bin/sh", "-c", "exit 3"])
hist = oomph.read_ledger()["history"]
check(rc == 3 and hist[-1]["purpose"] == "selftest run" and hist[-1]["outcome"] == "released",
      "oomph run: waits for a grant, passes the exit code through, releases")

# --- editing reservations, and the persistent history log
log_path = os.path.join(os.environ["OOMPH_LEDGER_DIR"], "reservations.jsonl")


def log_recs():
    return [json.loads(x) for x in open(log_path)] if os.path.exists(log_path) else []


check([r["id"] for r in log_recs()] == [h["id"] for h in oomph.read_ledger()["history"]],
      "history log: every finished reservation recorded (%d)" % len(log_recs()))
os.rename(log_path, log_path + ".bak")
oomph.release(oomph.reserve(0.1, "seed", me)["id"])
check([r.get("backfilled", False) for r in log_recs()] == [True] * (len(log_recs()) - 1) + [False],
      "history log: a new log is seeded with the ledger's own history")
os.replace(log_path + ".bak", log_path)
other_proc = subprocess.Popen(["/bin/sleep", "120"])
other = {"pid": other_proc.pid, "start": None, "kind": "session", "project": "/tmp/other"}
a = oomph.reserve(4, "amend A", me)
b = oomph.reserve(6, "amend B", other)
check(a["status"] == "granted" and b["status"] == "queued", "amend: 4G granted, 6G queued behind it")
g = oomph.amend(a["id"], gb=5)
lease = lambda rid: next((x for x in oomph.read_ledger()["leases"] if x["id"] == rid), {})  # noqa: E731
check(g["status"] == "refused" and "separately" in g["advice"] and lease(a["id"])["gb"] == 4,
      "amend: growing a grant while others are queued is refused, with advice; the grant stays")
time.sleep(0.15)  # spans are kept to 0.1 s: changes within that merge
sh = oomph.amend(a["id"], gb=1.5)
check(sh["status"] == "granted" and sh["changed"]["gb"] == [4, 1.5], "amend: shrinking applies at once")
check(oomph.reserve(6, "amend B", other, ticket=b["id"])["status"] == "granted",
      "amend: the room a shrink frees goes to the queue")
oomph.release(b["id"])
time.sleep(0.15)
gr = oomph.amend(a["id"], gb=3)
check(gr["status"] == "granted" and gr["changed"]["gb"] == [1.5, 3], "amend: growing applies when it fits and nobody waits")
t_before = time.time()
tt = oomph.amend(a["id"], ttl_s=600, purpose="amend A, second phase")
ex = lease(a["id"]).get("expires", 0)
check(abs(ex - (t_before + 600)) < 5 and lease(a["id"])["purpose"] == "amend A, second phase",
      "amend: new ttl counts from now (%.0f s left), new purpose" % (ex - time.time()))
check(oomph.amend(a["id"], gb=40)["status"] == "refused", "amend: more than the Mac's RAM refused")
check([x["gb"] for x in lease(a["id"])["segments"]] == [4, 1.5, 3], "amend: the size timeline keeps a segment per change")
edits = [x for x in log_recs() if x["event"] == "edit" and x["id"] == a["id"]]
check(len(edits) == 3 and edits[-1]["change"].get("purpose") and edits[-1]["change"].get("expires_in_min"), "history log: one edit record per applied change (%d)" % len(edits))
t_rel = time.time()
oomph.release(a["id"])
end = [x for x in log_recs() if x["event"] == "end" and x["id"] == a["id"]]
check(end and end[-1]["outcome"] == "released" and abs(end[-1]["ended"] - t_rel) < 3 and
      [x["gb"] for x in end[-1].get("segments", [])] == [4, 1.5, 3] and end[-1]["holder"] == "process",
      "history log: a release ends the span at the release time, with its size timeline")
x = oomph.reserve(0.5, "will expire", me, ttl_s=60)
with oomph.Ledger() as L:
    for r in L["leases"]:
        if r["id"] == x["id"]:
            r["granted"], r["expires"] = round(time.time() - 200, 1), round(time.time() - 100, 1)
            planned = r["expires"]
oomph.coordination()
end = [r for r in log_recs() if r["event"] == "end" and r["id"] == x["id"]]
check(end and end[-1]["outcome"] == "expired" and end[-1]["ended"] == planned,
      "history log: an expired grant ends at its expiry, not when it was noticed")
y = oomph.reserve(0.5, "holder dies", other)
other_proc.kill()
other_proc.wait()
# the root daemon's thread hands the refresh to `oomph _ledger-refresh` running as nobody; same payload here
payload = json.dumps({"s": dict(fake), "procs": list(P.collect_procs().values())}, default=str)
rr = subprocess.run([sys.executable, "-I", "-B", oomph.__file__, "_ledger-refresh"], input=payload,
                    capture_output=True, text=True, env=dict(os.environ))
check(rr.returncode == 0 and isinstance(json.loads(rr.stdout).get("leases"), list),
      "daemon tick: the unprivileged ledger refresh runs, answers the snapshot (%s)" % rr.stderr.strip()[-200:])
end = [r for r in log_recs() if r["event"] == "end" and r["id"] == y["id"]]
check(end and end[-1]["outcome"] == "holder_gone" and not oomph.read_ledger()["leases"],
      "daemon tick: a dead holder's reservation is retired and logged")
hist = oomph.reservation_history(3600)
mine_a = next((h for h in hist["reservations"] if h["id"] == a["id"]), {})
check(len(mine_a.get("gb_changes", [])) == 3 and mine_a["outcome"] == "released" and hist["finished"] >= 4,
      "reservation_history: spans with their size changes (%d finished)" % hist["finished"])
seen_ids = {r["id"] for r in log_recs()}
os.remove(os.path.join(os.environ["OOMPH_LEDGER_DIR"], "ledger.json"))
z = oomph.reserve(0.5, "after a reset", me)
check(z["id"] not in seen_ids and lease(z["id"])["key"].startswith(z["id"] + "@"),
      "ids stay unique after the ledger is deleted (%s, key %s)" % (z["id"], lease(z["id"]).get("key")))
# the log is appended in time order: a record past HISTORY_DAYS is its first line, and makes the next write prune it
# whole (CLI-B-3, 1.16.0)
with open(log_path) as f:
    _log_now = f.read()
with open(log_path, "w") as f:
    f.write(json.dumps({"event": "end", "t": time.time() - 20 * 86400, "ended": time.time() - 20 * 86400,
                        "key": "r0@1", "id": "r0", "purpose": "ancient", "gb": 1, "requested": 1}) + "\n" + _log_now)
with oomph.Ledger() as L:
    L["history_pruned"] = 0
oomph.release(z["id"])
check(not any(r["id"] == "r0" for r in log_recs()) and any(r["id"] == z["id"] for r in log_recs()),
      "history log: records older than 14 days are pruned")
w = oomph.reserve(0.5, "cli amend", me)
for args, want in ((["amend", w["id"], "--gb", "256M", "--ttl", "5m"], 0), (["amend", "r999999", "--gb", "1G"], 75),
                   (["amend", w["id"]], 2), (["reservations", "--history", "--last", "1h"], 0)):
    buf = io.StringIO()
    with redirect_stdout(buf):
        rc = oomph.main(args)
    check(rc == want and buf.getvalue().strip(), "oomph %s → exit %d" % (" ".join(args), rc))
oomph.release(w["id"])
# --- H0: the shared ledger directory is world-writable, so anything in it may be hostile
import hashlib  # noqa: E402
import secrets  # noqa: E402
import stat  # noqa: E402
import threading  # noqa: E402
LD = os.environ["OOMPH_LEDGER_DIR"]
scratch = tempfile.mkdtemp(prefix="oomph-h0-")


def timed(fn, *a, **kw):
    t = time.time()
    try:
        return fn(*a, **kw), time.time() - t
    except Exception as e:  # noqa: B902
        return e, time.time() - t


def digest(p):
    st = os.lstat(p)
    return hashlib.sha256(open(p, "rb").read()).hexdigest(), st.st_size, st.st_mtime_ns, st.st_nlink


fifo = os.path.join(scratch, "fifo")
os.mkfifo(fifo)
os.symlink("/dev/zero", os.path.join(scratch, "zero"))
reg = os.path.join(scratch, "reg")
open(reg, "w").write('{"a": 1}')
os.symlink(reg, os.path.join(scratch, "link"))
sparse = os.path.join(scratch, "sparse")
with open(sparse, "wb") as f:
    f.truncate(1 << 30)
under = os.path.join(scratch, "under")
open(under, "wb").write(b"x" * (oomph.LIMITS["ledger"] - 1))
os.link(reg, os.path.join(scratch, "hard"))
os.mkdir(os.path.join(scratch, "dir"))
lines = os.path.join(scratch, "lines")
open(lines, "wb").write(b"".join(b'{"n": %d}\n' % i for i in range(200000)))
for name, want in (("fifo", None), ("zero", None), ("link", None), ("sparse", None), ("hard", None), ("dir", None),
                   ("missing", None)):
    got, dt = timed(oomph.read_bounded, os.path.join(scratch, name), oomph.LIMITS["ledger"])
    check(got is want and dt < 1, "read_bounded: %s → refused at once (%.2f s)" % (name, dt))
got, dt = timed(oomph.read_bounded, under, oomph.LIMITS["ledger"])
check(isinstance(got, bytes) and len(got) == oomph.LIMITS["ledger"] - 1, "read_bounded: a file just under the limit is read")
open(under, "ab").write(b"xx")
check(oomph.read_bounded(under, oomph.LIMITS["ledger"]) is None, "read_bounded: just over the limit is refused")
tail = oomph.read_bounded(lines, 4096, tail=True)
check(tail and tail.endswith(b'{"n": 199999}\n') and tail.startswith(b'{"n": ') and len(tail) <= 4096,
      "read_bounded tail: the newest whole lines of a bigger file")
odd = os.path.join(scratch, "odd")       # the tail as the cut of a copy gave it, at every boundary


def cut_tail(whole, cap):
    if len(whole) <= cap:
        return whole
    d = whole[-cap:]
    return d[d.find(b"\n") + 1:] if b"\n" in d else b""


bad_tail = []
for whole in (b"".join(b'{"n": %d}\n' % i for i in range(300)), b"a\n" + b"b" * 5000, b"x" * 9000 + b"\n",
              b"\n" * 50, b"ab\ncd\nef", b"", b"q" * 70000 + b"\n" + b"r" * 100 + b"\n"):
    open(odd, "wb").write(whole)
    for cap in (1, 2, 3, 9, 10, 11, 100, 2999, 3000, 5001, 5002, 9001, 65536, 70102, 1 << 20):
        if oomph.read_bounded(odd, cap, tail=True) != cut_tail(whole, cap):
            bad_tail.append((len(whole), cap))
check(not bad_tail, "read_bounded tail: the fragment skipped before the read gives what cutting a copy gave, at "
      "every boundary (%s)" % (bad_tail[:3] or "none differ"))
got, dt = timed(oomph.read_bounded, sparse, oomph.LIMITS["history"], tail=True)
check(isinstance(got, bytes) and len(got) == 0 and dt < 2, "read_bounded tail: 1 GB sparse file → nothing, %.2f s" % dt)
U = oomph.loads_untrusted
check(U(b'{"a": [1, 2.5, "x", null]}') == {"a": [1, 2.5, "x", None]} and U("9" * 30) == int("9" * 30),
      "loads_untrusted: ordinary JSON")
check(all(U(x) is None for x in ("9" * 31, "-" + "9" * 31, "NaN", "[Infinity]", "1e999", "[" * 100000 + "]" * 100000,
                                 json.dumps({str(i): i for i in range(300)}), b"\xff\xfe", "{", "")),
      "loads_untrusted: huge int, NaN/Infinity, overflow, deep nesting, too many keys, bad bytes → None")

# malformed leases and records: dropped, never raised, by every reader and writer
me_pid = os.getpid()
good = {"id": "r900", "state": "granted", "gb": 0.5, "purpose": "valid one", "project": "/tmp/" + "p" * 300,
        "holder": {"pid": me_pid, "start": None, "kind": "process"}, "watch": me_pid, "ttl": 1800,
        "requested": time.time() - 5, "seen": time.time() - 5, "granted": time.time() - 5, "expires": time.time() + 900}
bad = [{"id": "r1"}, {"id": "r2", "state": "granted", "gb": "x", "purpose": "p", "holder": {"pid": 1}, "requested": 1},
       {"id": "r3", "state": "queued", "gb": 1, "purpose": "p", "holder": {"pid": "x"}, "requested": 1},
       {"id": "r4", "state": "granted", "gb": 1, "purpose": "p", "holder": {"pid": me_pid}, "requested": 1},
       {"id": "../x", "state": "queued", "gb": 1, "purpose": "p", "holder": {"pid": me_pid}, "requested": 1},
       {"id": "r6", "state": "queued", "gb": 1e300, "purpose": "p", "holder": {"pid": me_pid}, "requested": 1},
       {"id": "r7", "state": "queued", "gb": 1, "purpose": "p", "holder": {"pid": me_pid}, "requested": 1e300}, "r8", None]
odd = dict(good, id="r901", watch=[1], segments="x", used_gb="lots", holder={"pid": me_pid, "start": "x"})
open(os.path.join(LD, "ledger.json"), "w").write(json.dumps({"seq": "zz", "leases": bad + [good, odd],
                                                              "history": [{"id": 5}, {"id": "r3"}], "state": []}))
with open(log_path, "a") as f:
    f.write('{"id": "r1"}\n{"key": "x"}\nnot json\n' + "[" * 50000 + "\n" + '{"id": "r2", "gb": 1, "requested": %s}\n'
            % ("9" * 40) + '{"event": "end", "id": "r3", "gb": "x", "requested": 1, "ended": 2}\n')
L0 = oomph.read_ledger()
check([r["id"] for r in L0["leases"]] == ["r900", "r901"] and L0["history"] == [] and L0["seq"] == 901,
      "malformed ledger: invalid leases and history dropped, seq repaired (%s)" % [r["id"] for r in L0["leases"]])
o = next(r for r in L0["leases"] if r["id"] == "r901")
check(o["watch"] is None and "segments" not in o and "used_gb" not in o and o["holder"]["start"] is None,
      "malformed ledger: mistyped optional fields reset")
check(next(r for r in L0["leases"] if r["id"] == "r900")["project"] == good["project"],
      "malformed ledger: a long project path is carried through uncut (no view limit on the write path)")
ok, snap = True, []
try:
    oomph.coordination(me_pid)
    oomph.reservation_history(30 * 86400, 500)
    snap = oomph.ledger_snapshot(P.collect_procs())
    oomph.release("r901")
    oomph.release("r900")
except Exception as e:  # noqa: B902
    ok = repr(e)
check(ok is True and [b["id"] for b in snap] == ["r900", "r901"], "malformed ledger: coordination, history, snapshot, "
      "release all work (%s)" % ok)
tick, dt = timed(oomph.ledger_tick, {"s": dict(fake), "procs": P.collect_procs()})
check(isinstance(tick, tuple) and tick[1] is None and dt < 5, "daemon tick on the repaired ledger (%.2f s)" % dt)

# what root republishes: typed fields, capped
blk = oomph.sample_leases([{"id": "r%d" % i, "state": "granted", "gb": 1.0, "purpose": "p" * 5000, "project": i,
                            "used_gb": 0.5, "for_min": "x", "evil": {"deep": [1]}} for i in range(500)] + ["x", None])
check(0 < len(blk) <= 64 and len(json.dumps(blk)) <= 16 << 10 and all(len(b["purpose"]) == 200 and b["project"] is None
      and set(b) == {"id", "state", "gb", "purpose", "project", "used_gb"} for b in blk),
      "sample leases block: %d entries, %d bytes, typed fields only" % (len(blk), len(json.dumps(blk))))

# a held lock: a clean "busy" within the deadline, never a hang
holder = subprocess.Popen([sys.executable, "-I", "-c", "import fcntl, os, sys, time\n"
                           "fd = os.open(sys.argv[1], os.O_RDONLY)\nfcntl.flock(fd, fcntl.LOCK_EX)\n"
                           "print('held', flush=True)\ntime.sleep(60)", os.path.join(LD, "ledger.lock")],
                          stdout=subprocess.PIPE, text=True)
holder.stdout.readline()
got, dt = timed(oomph.reserve, 0.1, "while locked", me)
check(isinstance(got, oomph.LedgerBusy) and oomph.LOCK_WAIT_S <= dt < oomph.LOCK_WAIT_S + 2,
      "held lock: reserve gives up with LedgerBusy after %.1f s" % dt)
oomph._lock_wait = 0.5
err = io.StringIO()
from contextlib import redirect_stderr  # noqa: E402
with redirect_stdout(io.StringIO()), redirect_stderr(err):
    rc = oomph.main(["reserve", "100M", "--for", "while locked"])
check(rc == 75 and "busy" in err.getvalue(), "held lock: `oomph reserve` exits 75 with %r" % err.getvalue().strip()[:60])
oomph._lock_wait = oomph.LOCK_WAIT_S
open(os.path.join(LD, "ledger.json"), "w").write(json.dumps({"seq": 1, "leases": [good], "history": []}))
tick, dt = timed(oomph.ledger_tick, {"s": dict(fake), "procs": P.collect_procs()})
check(isinstance(tick, tuple) and "busy" in (tick[1] or "") and [b["id"] for b in tick[0]] == ["r900"] and dt < 3,
      "held lock: the daemon's child gives up after 1 s, still answers the snapshot (%.2f s)" % dt)
holder.kill()
holder.wait()
oomph.release("r900")

# planted links: zero writes through them, by construction
victim = os.path.join(scratch, "victim")  # someone's ~/.zshrc
open(victim, "w").write("export PATH=/usr/bin\n")
before = digest(victim)
for name in ("ledger.json", "reservations.jsonl"):
    p = os.path.join(LD, name)
    keep = open(p, "rb").read() if os.path.exists(p) else None
    for how in ("symlink", "hardlink"):
        if os.path.lexists(p):
            os.remove(p)
        (os.symlink if how == "symlink" else os.link)(victim, p)
        x = oomph.reserve(0.1, "planted " + how, me)
        oomph.release(x["id"])
        st = os.lstat(p)
        check(digest(victim) == before and stat.S_ISREG(st.st_mode) and st.st_nlink == 1,
              "planted %s at %s: the victim is unchanged, a fresh file took the name" % (how, name))
    if keep is not None and name == "reservations.jsonl":
        open(p, "ab").write(keep)
pid = os.getpid()
for name in ("ledger.json", "reservations.jsonl"):  # 1.8.3's predictable temporary names
    os.symlink(victim, os.path.join(LD, "%s.%d.tmp" % (name, pid)))
real_hex = oomph._token_hex
oomph._token_hex = lambda n=None: "c0ffee"  # make the random name predictable, and plant a link there
os.symlink(victim, os.path.join(LD, "ledger.json.c0ffee.tmp"))
got = timed(oomph.reserve, 0.1, "planted temp", me)[0]
oomph._token_hex = real_hex
check(isinstance(got, (oomph.LedgerError, OSError)) and digest(victim) == before,
      "planted link at the temporary name: the write fails (O_EXCL), nothing through it (%s)" % type(got).__name__)
x = oomph.reserve(0.1, "temp names", me)
oomph.release(x["id"])
check(digest(victim) == before, "planted links at 1.8.3's temporary names: unused, the victim is unchanged")
for f in os.listdir(LD):
    if f.endswith(".tmp"):
        os.remove(os.path.join(LD, f))

# the read side's race (03-linux C.3 row 19), planted deterministically: the attacker links someone's
# private file at the log's name, and removes the link right after the writer opened it, so the open
# file has one link again by the time it is checked. A hook in os.open plays the attacker.
real_open = os.open
armed = []


def racing_open(path, flags, mode=0o777, *, dir_fd=None):
    fd = real_open(path, flags, mode, dir_fd=dir_fd)
    if armed and path == armed[0][0] and not flags & (os.O_WRONLY | os.O_RDWR):
        armed.pop(0)[1](path, dir_fd)
    return fd


def raced(fn, *a, moves=(), **kw):
    """fn(*a, **kw) with os.open hooked: each move (name, action(name, dir_fd)) runs right after
    the next read-only open of that name, once."""
    armed[:] = list(moves)
    os.open = racing_open
    try:
        return fn(*a, **kw), not armed
    finally:
        os.open = real_open
        armed[:] = []


def unlink_it(name, dfd):
    os.unlink(name, dir_fd=dfd)


log_p = os.path.join(LD, "reservations.jsonl")
keep_log = open(log_p, "rb").read()
secret = os.path.join(scratch, "private-log")  # someone's own oomph-shaped file, mode 0600
now_t = time.time()
open(secret, "w").write("".join(json.dumps({"event": "end", "t": now_t, "key": "r%d@1" % i, "id": "r%d" % i,
                                            "gb": 1, "requested": now_t - 60, "ended": now_t, "outcome": "released",
                                            "purpose": "SECRET-%d" % i}) + "\n" for i in range(3)))
os.chmod(secret, 0o600)
before_s = digest(secret)
os.remove(log_p)
os.link(secret, log_p)
dfd = os.open(LD, os.O_RDONLY | os.O_DIRECTORY)
got, fired = raced(oomph.read_bounded, "reservations.jsonl", 1 << 20, dfd, moves=[("reservations.jsonl", unlink_it)])
check(fired and got and b"SECRET-0" in got and not os.path.lexists(log_p),
      "read race planted: without `shared`, the private file is read through the vanished link (the old check)")
os.link(secret, log_p)
x = oomph.reserve(0.1, "read race", me)
real_lstat = oomph._lstat
oomph._lstat = lambda name, dfd: os.stat(secret) if name == "reservations.jsonl" else real_lstat(name, dfd)
# ^ and the attacker wins the race of the check by name, too (C.3 row 19): it reports the victim, one link
real_read_once, reads = oomph._read_once, []


def watched_read_once(name, cap, dfd, tail, shared):  # which read met the attacker, and what it returned
    n = len(armed)
    got = real_read_once(name, cap, dfd, tail, shared)
    reads.append((name, shared, len(armed) < n, got))
    return got


oomph._read_once = watched_read_once
try:
    _, fired = raced(oomph.release, x["id"], moves=[("reservations.jsonl", unlink_it)])
finally:
    oomph._lstat, oomph._read_once = real_lstat, real_read_once
log_now = open(log_p, "rb").read()
check(("reservations.jsonl", True, True, None) in reads, "read race: the raced open was the writer's shared read "
      "of the log, and it was refused (%s)" % [r[:3] + (r[3] if r[3] is None else len(r[3]),) for r in reads])
check(fired and b"SECRET" not in log_now and b"read race" in log_now and digest(secret) == before_s,
      "read race: a writer refuses a private file it opened through a vanished link, even when the check by name "
      "is raced too; nothing of it reaches the shared log, the file is unchanged")
public = os.path.join(scratch, "public-log")  # readable by everyone: only the link checks after the read can tell
open(public, "wb").write(open(secret, "rb").read())
os.chmod(public, 0o644)
os.remove(log_p)
os.link(public, log_p)
got, fired = raced(oomph.read_bounded, "reservations.jsonl", 1 << 20, dfd, shared=True,
                   moves=[("reservations.jsonl", unlink_it)])
check(fired and got is None, "read race: the name gone after the read: refused (%r)" % (got and got[:20]))


os.link(public, log_p)
real_fstat, calls = os.fstat, []


def fstat_relinking(fd):  # the attacker links the name again between the read and the check after it
    calls.append(fd)
    if len(calls) == 2:
        os.link(public, log_p)
    return real_fstat(fd)


os.fstat = fstat_relinking
try:
    got, fired = raced(oomph.read_bounded, "reservations.jsonl", 1 << 20, dfd, shared=True,
                       moves=[("reservations.jsonl", unlink_it)])
finally:
    os.fstat = real_fstat
check(fired and got is None, "read race: the link planted again after the read: still two links by name, refused")
os.remove(log_p)
sdfd = os.open(scratch, os.O_RDONLY | os.O_DIRECTORY)
modes = {}
for m in (0o644, 0o604, 0o640, 0o600):  # a user in the file's group gets the group's bits, not the others'
    os.chmod(public, m)
    modes[oct(m)] = oomph.read_bounded("public-log", 1 << 20, sdfd, shared=True) is not None
os.chmod(public, 0o644)
os.close(sdfd)
check(modes == {"0o644": True, "0o604": False, "0o640": False, "0o600": False},
      "shared read: only a file with all three read bits is read (%s)" % modes)


def renamed_over(name, dfd):  # an honest writer replaces the file while it is read
    oomph._replace(dfd, name, b'{"seq": 7, "leases": [], "history": []}')


keep_ledger = open(os.path.join(LD, "ledger.json"), "rb").read()
open(os.path.join(LD, "ledger.json"), "w").write('{"seq": 6, "leases": [], "history": []}')
got, fired = raced(oomph.read_bounded, "ledger.json", 1 << 20, dfd, shared=True, moves=[("ledger.json", renamed_over)])
check(fired and got and b'"seq": 7' in got, "shared read: a file renamed over the name meanwhile → read again, the new one")
oomph._replace(dfd, "ledger.json", keep_ledger)
odd_line = json.dumps({"t": now_t, "note": "SECRET-dated-but-not-oomph"}).encode()
oomph._replace(dfd, "reservations.jsonl", keep_log + odd_line + b"\n")
n0 = len(oomph.read_history())
x = oomph.reserve(0.1, "shape", me)
oomph.release(x["id"])
log_now = open(log_p, "rb").read()
check(b'"shape"' in log_now and not any("SECRET" in json.dumps(r) for r in oomph.read_history()),
      "history append (CLI-B-3, 1.16.0): a planted line not shaped like oomph's records stays until the next prune, "
      "and no reader takes it")
ancient = json.dumps({"event": "end", "t": now_t - 20 * 86400, "ended": now_t - 20 * 86400, "key": "r0@1", "id": "r0",
                      "purpose": "ancient", "gb": 1, "requested": 1}).encode()
oomph._replace(dfd, "reservations.jsonl", ancient + b"\n" + log_now)
os.close(dfd)
x = oomph.reserve(0.1, "shape 2", me)
oomph.release(x["id"])
log_now = open(log_p, "rb").read()
check(b"SECRET" not in log_now and b"ancient" not in log_now and len(oomph.read_history()) > n0 > 0
      and b'"shape 2"' in log_now, "history prune: the log rewritten whole once its oldest record is due, and a dated "
      "line not shaped like oomph's records is not carried over; oomph's are (%d)" % n0)

# the directory itself replaced by a link
real_ld = oomph.LEDGER_DIR
other_dir = os.path.join(scratch, "elsewhere")
os.mkdir(other_dir)
open(os.path.join(other_dir, "ledger.json"), "w").write(json.dumps({"seq": 1, "leases": [good], "history": []}))
os.symlink(other_dir, os.path.join(scratch, "linked"))
oomph.LEDGER_DIR = os.path.join(scratch, "linked")
listing = sorted(os.listdir(other_dir))
err = io.StringIO()
with redirect_stdout(io.StringIO()), redirect_stderr(err):
    rc = oomph.main(["reserve", "100M", "--for", "linked dir"])
r1 = oomph.read_ledger()
check(rc == 1 and "not a plain directory" in err.getvalue() and r1["leases"] == [] and sorted(os.listdir(other_dir))
      == listing, "directory replaced by a link: refused (exit %d), nothing read or written there" % rc)
tick = timed(oomph.ledger_tick, {"s": dict(fake), "procs": P.collect_procs()})[0]
check(isinstance(tick, tuple) and tick[0] == [] and "not a plain directory" in (tick[1] or ""),
      "directory replaced by a link: the daemon's child reports it, no snapshot")
oomph.LEDGER_DIR = real_ld

# the sampler never waits for the ledger child
x = timed(oomph.run_bounded, ["/bin/sleep", "30"], b"", 100, 0.5)
check(isinstance(x[0], oomph.LedgerError) and "timed out" in str(x[0]) and x[1] < 2,
      "run_bounded: a hanging child is killed after its timeout (%.2f s)" % x[1])
x = timed(oomph.run_bounded, ["/usr/bin/yes"], b"", 1000, 5)
check(isinstance(x[0], oomph.LedgerError) and "more than" in str(x[0]) and x[1] < 2,
      "run_bounded: a child that says too much is killed")
x = timed(oomph.run_bounded, ["/bin/cat"], b"z" * (1 << 20), 2 << 20, 5)[0]
check(isinstance(x, tuple) and x[0] == 0 and len(x[1]) == 1 << 20, "run_bounded: input bigger than a pipe buffer")
hang = threading.Event()
calls = []


def slow_tick(tick, **kw):  # tick["rates"]: the Meter's cores per process, from the second sample on
    calls.append(tick["s"]["t"])
    hang.wait(20)
    return [], None


dd = oomphd.Daemon()
dd.ledger = oomphd.LedgerWorker(dd.event, tick=slow_tick)
dd.ledger.FORCE_EVERY = 0  # no skipping here
dd.ledger.start()
times = [timed(dd.sample)[1] for _ in range(4)]
time.sleep(0.2)
check(max(times) < 1 and len(calls) == 1, "daemon: the sampler doesn't wait for a hanging ledger child "
      "(samples took %s s)" % ", ".join("%.2f" % t for t in times))
latest_t = dd.ledger.slot["s"]["t"] if dd.ledger.slot else None
hang.set()
time.sleep(0.3)
check(len(calls) == 2 and calls[1] == latest_t, "daemon: the mailbox keeps only the latest sample")
dd2 = oomphd.Daemon()
dd2.ledger.start()
x = oomph.reserve(0.5, "in the sample", me)
dd2.sample()
for _ in range(100):
    if dd2.ledger.runs:
        break
    time.sleep(0.05)
s2 = dd2.sample()
check([b["id"] for b in s2.get("leases", [])] == [x["id"]] and set(s2["leases"][0]) <= {"id", "state", "gb", "purpose", "project"}
      | set(oomph.SAMPLE_LEASE_NUMS), "daemon: the next sample carries the live reservation from the child")
dd2.ledger.at -= 3 * oomphd.INTERVAL
check(not dd2.ledger.latest(2 * oomphd.INTERVAL), "daemon: a snapshot older than two intervals is dropped")
net_calls = []


def net_tick(tick, answer):  # answers about the first network, then fails (a timeout under memory pressure)
    net_calls.append(tick.get("net"))
    if len(net_calls) == 1:
        answer["network"] = {"asked": "gw:192.168.178.1/24", "key": "rmac:00:00:5e:00:53:03", "entry": {"down": 5.0}}
        return [], None
    raise oomph.LedgerError("ledger refresh failed: timed out")


lw = oomphd.LedgerWorker(lambda *a, **k: None, tick=net_tick)
lw.run_once({"s": {"t": 1}, "procs": {}, "net": {"network": "gw:192.168.178.1/24"}})
first_ans = lw.network(60)
lw.start()
lw.offer({"s": {"t": 2}, "procs": {}, "net": {"network": "gw:10.0.0.1/24"}})
for _ in range(100):
    if lw.runs >= 2:
        break
    time.sleep(0.05)
check((first_ans or {}).get("asked") == "gw:192.168.178.1/24" and lw.network(60) is None,
      "daemon: the ledger child's answer names the network it was asked about, and a failed run drops it (after a "
      "move the answer about the network left is never taken over)")
oomph.release(x["id"])
dd2.sample()
for _ in range(100):
    if dd2.ledger.runs >= 2 and not dd2.ledger.slot:
        break
    time.sleep(0.05)
time.sleep(0.5)
n = dd2.ledger.runs
for _ in range(3):
    dd2.sample()
    time.sleep(0.2)
check(dd2.ledger.runs == n, "daemon: no child while nothing is reserved and ledger.json is unchanged")

# old and new on one ledger: 1.8.3 (still running as MCP servers) and this code read each other's files
old = os.path.join(scratch, "v183")
os.mkdir(old)
for f in ("oomph.py", "oomphd.py"):
    src = subprocess.run(["git", "-C", ROOT, "show", "v1.8.3:daemon/" + f], capture_output=True, text=True).stdout
    open(os.path.join(old, f), "w").write(src)
if MAC and os.path.getsize(os.path.join(old, "oomph.py")) > 1000:  # 1.8.3 measures with macOS's libraries
    def old_cli(*a):
        r = subprocess.run([sys.executable, "-I", "-B", os.path.join(old, "oomph.py")] + list(a), capture_output=True,
                           text=True, env=dict(os.environ), timeout=60)
        return json.loads(r.stdout) if r.stdout.strip().startswith("{") else {"rc": r.returncode, "err": r.stderr[-300:]}
    n_new = oomph.reserve(0.1, "new A", me)
    seen = old_cli("reservations", "--json")
    o_b = old_cli("reserve", "100M", "--for", "old B", "--json")
    ids = [r["id"] for r in oomph.read_ledger()["leases"]]
    check(any(b["id"] == n_new["id"] for b in seen.get("others", []) + seen.get("mine", [])) and o_b.get("id") in ids,
          "1.8.3 reads the new ledger, the new code keeps 1.8.3's lease (%s)" % ids)
    rel = old_cli("release", o_b.get("id", "r0"), "--json")
    oomph.release(n_new["id"])
    hist = old_cli("reservations", "--history", "--last", "1h", "--limit", "500", "--json")
    got = {x["id"]: x["outcome"] for x in hist.get("reservations", [])}
    mine_h = {x["id"]: x["outcome"] for x in oomph.reservation_history(3600, 500)["reservations"]}
    check(rel.get("released") and got.get(o_b.get("id")) == mine_h.get(o_b.get("id")) in ("released", "cancelled"),
          "history log: 1.8.3 appends, the new code rewrites, each reads the other's records")
    check(got.get(n_new["id"]) == "released", "1.8.3 reads the history log the new code rewrote")
else:
    print("skip  1.8.3 compatibility: %s" % ("tag v1.8.3 not in this clone" if MAC else "1.8.3 needs macOS"))

# ledger version 2 for readers (B0, 1.9.2) and the frozen-1.8.1 test: 1.8.1's ledger code from git and this
# code on each other's files and on a v2 ledger, both directions; runs anywhere (it measures nothing)
r = testkit.run_suite("ledgercompat.py", "ledgercompat", timeout=120, forward=False)
bad = [x for x in r.stdout.splitlines() if x.startswith("FAIL")]
if r.returncode == 2:
    print((r.stdout.strip().splitlines() or ["skip  the frozen-1.8.1 test"])[-1])
else:
    check(r.returncode == 0, "ledger v2 and the frozen-1.8.1 test: %d checks (%s)" % (
        sum(1 for x in r.stdout.splitlines() if x.startswith(("ok", "FAIL"))),
        "; ".join(bad) or (r.stdout.strip().splitlines() or [r.stderr[-300:]])[-1]))

# an install swaps a real /usr/local/libexec/oomph (1.6.0 to 1.8.0 installed one) for a link to
# this version under a 1.8.4 MCP server that has taken no tool call yet: its first one imports this
# oomphd, which must still answer the measuring names 1.8.4 calls on it (they moved to the backend)
lib = os.path.join(scratch, "libexec", "oomph")
new_lib = os.path.join(scratch, "libexec", "oomph-new")
os.makedirs(lib)
for f in ("oomph.py", "oomphd.py"):
    src = subprocess.run(["git", "-C", ROOT, "show", "v1.8.4:daemon/" + f], capture_output=True, text=True).stdout
    open(os.path.join(lib, f), "w").write(src)
if MAC and os.path.getsize(os.path.join(lib, "oomph.py")) > 1000:
    shutil.copytree(os.path.join(ROOT, "daemon"), new_lib, ignore=shutil.ignore_patterns("__pycache__"))
    mcp = subprocess.Popen([sys.executable, "-I", "-B", os.path.join(lib, "oomph.py"), "mcp"], stdin=subprocess.PIPE,
                           stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, env=dict(os.environ))
    mcp.stdin.write(json.dumps(reqs[0]) + "\n" + json.dumps(reqs[1]) + "\n")
    mcp.stdin.flush()
    up = mcp.stdout.readline()
    os.rename(lib, lib + ".old")  # what install.sh does, as one rename each
    os.symlink(new_lib, lib)
    try:
        out = mcp.communicate("".join(json.dumps(r) + "\n" for r in (
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "memory_check", "arguments": {}}},
            {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "reserve_memory",
                                                                           "arguments": {"gb": 0.1, "purpose": "swap"}}},
            {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "release_memory",
                                                                           "arguments": {"id": "all"}}})), timeout=90)[0]
    except subprocess.TimeoutExpired:
        mcp.kill()
        out = ""
    res = {r.get("id"): r for r in (json.loads(x) for x in out.splitlines() if x.startswith("{"))}
    bad = [i for i in (3, 4, 5) if "result" not in res.get(i, {}) or res[i]["result"].get("isError")]
    check(up.startswith("{") and not bad, "a 1.8.4 MCP server answers after an install swapped in this oomphd (%s)"
          % (", ".join("%d: %s" % (i, json.dumps(res.get(i))[:160]) for i in bad) or "check, reserve, release"))
else:
    print("skip  1.8.4 MCP server across an install: %s" % ("tag v1.8.4 not in this clone" if MAC else "needs macOS"))
buf = io.StringIO()
with redirect_stdout(buf):
    oomph.main(["version", "--json"])
check(json.loads(buf.getvalue()).get("hardening") == 1, "oomph version --json says hardening 1")
oomph._sample_override = None

reqs = [reqs[0], reqs[1],
        {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "reserve_memory",
                                                                       "arguments": {"gb": 0.1, "purpose": "mcp", "wait_s": 5}}},
        {"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "reservations", "arguments": {}}},
        {"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": "release_memory", "arguments": {"id": "all"}}},
        {"jsonrpc": "2.0", "id": 8, "method": "tools/call", "params": {"name": "update_reservation",
                                                                       "arguments": {"id": "r999999", "gb": 1}}},
        {"jsonrpc": "2.0", "id": 9, "method": "tools/call", "params": {"name": "reservation_history",
                                                                       "arguments": {"hours": 1, "purpose": "amend"}}}]
if MAC:  # MCP reservations in a child process: it measures this machine
    out = subprocess.run(["/usr/bin/python3", "-I", "-B", os.path.join(ROOT, "daemon", "oomph.py"), "mcp"],
                         input="\n".join(json.dumps(r) for r in reqs) + "\n", capture_output=True, text=True,
                         env=dict(os.environ), timeout=60).stdout
    resp = {m["id"]: m for m in map(json.loads, out.strip().splitlines())}
    res5 = json.loads(resp.get(5, {}).get("result", {}).get("content", [{}])[0].get("text", "{}"))
    check(res5.get("status") in ("granted", "queued"), "MCP reserve_memory (%s)" % res5.get("status"))
    res6 = json.loads(resp.get(6, {}).get("result", {}).get("content", [{}])[0].get("text", "{}"))
    check("available_gb" in res6, "MCP reservations")
    res7 = json.loads(resp.get(7, {}).get("result", {}).get("content", [{}])[0].get("text", "{}"))
    check(len(res7.get("released", [])) == 1, "MCP release_memory all")
    res8 = json.loads(resp.get(8, {}).get("result", {}).get("content", [{}])[0].get("text", "{}"))
    check(res8.get("status") == "gone", "MCP update_reservation (unknown id: %s)" % res8.get("status"))
    res9 = json.loads(resp.get(9, {}).get("result", {}).get("content", [{}])[0].get("text", "{}"))
    check(res9.get("reservations") and all("amend" in x["purpose"] for x in res9["reservations"]),
          "MCP reservation_history, filtered by purpose (%d)" % len(res9.get("reservations") or []))
else:
    print("skip  MCP reservations in a child process: it measures this machine")

# --- M4 (1.10.6): the MCP server reads its own lines and replaces itself after an update (roadmap 02 §9.3).
# An installed copy is root's; here the ownership check is injected (OOMPH_MCP_OWNER), and the "install" is a
# version directory behind a link, as install.sh makes it. Which code answers shows in initialize's version
# and, for a file changed without a new version, in a marker put into its instructions.
mcp_dir = tempfile.mkdtemp(prefix="oomph-mcp-")
mcp_lib = os.path.join(mcp_dir, "oomph-x")
os.mkdir(mcp_lib)
os.chmod(mcp_lib, 0o755)  # as install.sh leaves it, whatever the umask (Ubuntu's 002 makes it group-writable)
for f in sorted(n for n in os.listdir(os.path.join(ROOT, "daemon")) if n.startswith("oomph") and n.endswith(".py")):
    # every module, as the installers copy them (ARCH-9)
    shutil.copy(os.path.join(ROOT, "daemon", f), mcp_lib)
mcp_src = open(os.path.join(ROOT, "daemon", "oomph.py")).read()


def mcp_stamp(version, marker="", tail="", mode=0o644):
    """Installs oomph.py stamped `version` by a rename, as an install's files appear at once."""
    t = mcp_src.replace('VERSION = "dev"', 'VERSION = "%s"' % version, 1)
    t = t.replace('"%s reports %s memory', '"' + marker + '%s reports %s memory', 1) + tail
    tmp = os.path.join(mcp_lib, ".oomph.py.new")
    open(tmp, "w").write(t)
    os.chmod(tmp, mode)
    os.rename(tmp, os.path.join(mcp_lib, "oomph.py"))


mcp_stamp("9.0.1")
mcp_link = os.path.join(mcp_dir, "oomph")
os.symlink(os.path.join(mcp_lib, "oomph.py"), mcp_link)
mcp = subprocess.Popen([sys.executable, "-I", "-B", mcp_link, "mcp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                       stderr=subprocess.DEVNULL, bufsize=0,  # unbuffered: select() and our own lines agree
                       env=dict(os.environ, OOMPH_MCP_OWNER=str(os.getuid()), OOMPH_MCP_SELFCHECK_S="30"))
mcp_buf, mcp_got = bytearray(), {}  # bytes read and not yet a line; answers read, by id


def mcp_answer(rid, wait=20):
    """The answer with id `rid` (None after `wait` s): lines split from os.read here, never a buffered
    reader that select() cannot see into, and matched by id, so one late answer shifts nothing."""
    end = time.time() + wait
    while rid not in mcp_got:
        nl = mcp_buf.find(b"\n")
        if nl >= 0:
            mcp_line = bytes(mcp_buf[:nl])
            del mcp_buf[:nl + 1]
            try:
                mcp_msg = json.loads(mcp_line)
            except ValueError:
                continue
            if isinstance(mcp_msg, dict):
                mcp_got[mcp_msg.get("id")] = mcp_msg
            continue
        left = end - time.time()
        if left <= 0 or not select.select([mcp.stdout], [], [], left)[0]:
            return None
        mcp_chunk = os.read(mcp.stdout.fileno(), 65536)
        if not mcp_chunk:
            return None
        mcp_buf.extend(mcp_chunk[:1 << 20])
    return mcp_got.pop(rid)


def mcp_ask(*msgs, raw=None):
    """Sends `msgs` in one write (or `raw` bytes in pieces) and returns the answer to each request, by id."""
    for mcp_piece in raw or [b"".join(json.dumps(m).encode() + b"\n" for m in msgs)]:
        mcp.stdin.write(mcp_piece)
        mcp.stdin.flush()
        time.sleep(0.2 if raw else 0)
    return [mcp_answer(m["id"]) for m in msgs if "id" in m]


def mcp_init(i):
    return {"jsonrpc": "2.0", "id": i, "method": "initialize", "params": {}}


def mcp_who(r):
    """(version, instructions start) of an initialize answer."""
    mcp_res = (r or {}).get("result") or {}
    return (mcp_res.get("serverInfo") or {}).get("version"), (mcp_res.get("instructions") or "")[:8]


mcp_list = {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}
try:
    mcp_first = mcp_ask(mcp_init(1), {"jsonrpc": "2.0", "method": "notifications/initialized"}, mcp_list)
    mcp_half = json.dumps(mcp_init(3)).encode() + b"\n"
    mcp_split = mcp_ask(mcp_init(3), raw=[mcp_half[:17], mcp_half[17:]])  # one request in two writes
    mcp_stamp("9.0.2")
    mcp_swapped = mcp_ask(mcp_init(4), dict(mcp_list, id=5), {"jsonrpc": "2.0", "id": 6, "method": "ping"})
    try:  # the same process, now running other code: its arguments say so
        mcp_argv = open("/proc/%d/cmdline" % mcp.pid).read().replace("\0", " ")
    except OSError:
        mcp_argv = subprocess.run(["ps", "-o", "args=", "-p", str(mcp.pid)], capture_output=True, text=True).stdout
    mcp_stamp("9.0.2", marker="SAME")  # changed, same version: no replacement
    mcp_same = mcp_ask(mcp_init(7))
    mcp_stamp("dev", marker="DEVV")    # a checkout's file: no replacement
    mcp_dev = mcp_ask(mcp_init(8))
    mcp_stamp("9.0.3", marker="BADX", tail="\ndef (\n")  # fails its self-check: the old code keeps answering
    mcp_broken = mcp_ask(mcp_init(9))
    mcp_stamp("9.0.4", marker="OPEN", mode=0o666)  # writable by others: never an installed copy
    mcp_loose = mcp_ask(mcp_init(10))
    mcp_stamp("9.0.4")
    mcp.stdin.write(json.dumps(mcp_init(11)).encode())  # a last line without a newline, then the end of input
    mcp.stdin.close()
    mcp_fixed = [mcp_answer(11)]
    mcp_rc = mcp.wait(10)
except Exception as mcp_err:
    mcp.kill()
    mcp_first = mcp_split = mcp_swapped = mcp_same = mcp_dev = mcp_broken = mcp_loose = mcp_fixed = [None]
    mcp_argv, mcp_rc = repr(mcp_err), None
finally:
    shutil.rmtree(mcp_dir, ignore_errors=True)
mcp_tools0 = ((mcp_first[1] or {}).get("result") or {}).get("tools") if len(mcp_first) > 1 else None
check(mcp_who(mcp_first[0])[0] == "9.0.1" and mcp_tools0 and mcp_who(mcp_split[0])[0] == "9.0.1",
      "MCP: an installed 9.0.1 answers, also a request split over two writes (%s, %s)" % (
          mcp_who(mcp_first[0]), mcp_who(mcp_split[0])))
check(len(mcp_swapped) == 3 and mcp_who(mcp_swapped[0])[0] == "9.0.2" and
      ((mcp_swapped[1] or {}).get("result") or {}).get("tools") == mcp_tools0 and
      (mcp_swapped[2] or {}).get("result") == {} and
      "--resume-fd" in mcp_argv,
      "MCP: after an update to 9.0.2 the next request is answered by the new code in the same process, and the "
      "two sent with it in one write too, the tool list unchanged (%s; %s)" % (
          [mcp_who(x) for x in mcp_swapped[:1]], mcp_argv.strip()[-60:]))
check([mcp_who(x[0]) for x in (mcp_same, mcp_dev, mcp_broken, mcp_loose)] == [("9.0.2", "oomph re")] * 4,
      "MCP: no replacement for a file changed without a new version, one stamped dev, one that fails its "
      "self-check, or one others may write (%s)" % [mcp_who(x[0]) for x in (mcp_same, mcp_dev, mcp_broken, mcp_loose)])
check(mcp_who(mcp_fixed[0])[0] == "9.0.4" and mcp_rc == 0,
      "MCP: a good 9.0.4 after the broken 9.0.3 is taken at once; a last line without a newline is answered; "
      "the end of input ends the server (%s, exit %s)" % (mcp_who(mcp_fixed[0]), mcp_rc))
mcp_dir = tempfile.mkdtemp(prefix="oomph-mcp-")  # a file swapped between the check and the exec is not run
os.chmod(mcp_dir, 0o755)
mcp_file = os.path.join(mcp_dir, "oomph.py")
for mcp_v in ("9.0.5", "9.0.6"):
    open(mcp_file + ".new", "w").write('VERSION = "%s"\nraise SystemExit(0)\n' % mcp_v)
    os.chmod(mcp_file + ".new", 0o644)
    os.rename(mcp_file + ".new", mcp_file)
    if mcp_v == "9.0.5":
        mcp_sr = oomph._SelfReplace(mcp_file)
        mcp_sr.owner, mcp_sr.got = os.getuid(), oomph._stamped(mcp_file, os.getuid())
mcp_pid = os.fork()
if mcp_pid == 0:  # the child: hand_over must return; had it exec'd, the file's code exits 0
    try:
        os.dup2(os.open(os.devnull, os.O_RDONLY), 0)
        mcp_sr.hand_over(mcp_file, b"")
        os._exit(7 if mcp_sr.failed and mcp_sr.failed[1] == "9.0.5" else 1)
    finally:
        os._exit(1)
mcp_rc = os.waitpid(mcp_pid, 0)[1]
shutil.rmtree(mcp_dir, ignore_errors=True)
check(os.WIFEXITED(mcp_rc) and os.WEXITSTATUS(mcp_rc) == 7 and mcp_sr.got[1] == "9.0.5",
      "MCP: a file swapped after its check and self-check is not exec'd; it counts as a failed attempt (%s)" % mcp_rc)
mcp_st0 = os.stat(os.path.join(ROOT, "daemon", "oomph.py"))
check(oomph._stamped(os.path.join(ROOT, "daemon", "oomph.py"), owner=mcp_st0.st_uid)[1] in ("dev", None) and
      oomph._stamped(os.path.join(ROOT, "daemon", "oomph.py"))[0] is None and not oomph.STAMPED,
      "MCP: a checkout never replaces itself (it is not stamped, and not root's)")

# --- N1: one name for people (BRAND), one for machines (CMD, paths, labels), kept apart
src = {f: open(os.path.join(ROOT, "daemon", f)).read() for f in ("oomph.py", "oomph_upgrade.py", "oomphd.py")}
mac_paths = oomph.PATHS["darwin"]
check(oomph.CMD == "oomph" and mac_paths["log"] == "/Library/Logs/oomph" and mac_paths["ledger"] == "/Users/Shared/oomph"
      and mac_paths["state"] == "~/Library/Application Support/oomph" and
      'LOG_DIR = os.environ.get("OOMPH_DIR", PATHS_HERE["log"])' in src["oomph.py"] and
      'LEDGER_DIR = os.environ.get("OOMPH_LEDGER_DIR") or _ledger_default()' in src["oomph.py"] and
      'return shared if shared and os.path.lexists(shared) else _path("ledger")' in src["oomph.py"] and
      "shared_ledger" not in mac_paths and oomph.PATHS["linux"]["shared_ledger"] == "/var/lib/oomph/ledger" and
      oomph.SKILL_URL == "https://raw.githubusercontent.com/kleinzeug/oomph/main/skills/oomph/SKILL.md" and
      'os.environ.get("OOMPH_REPO", "https://github.com/kleinzeug/oomph.git")' in src["oomph_upgrade.py"] and
      mac_paths["config"] == "/Library/Application Support/oomph/config.json" and
      (not MAC or oomph.CONFIG_FILE == mac_paths["config"]),
      "identifiers frozen: CMD, log, ledger and state directories, skill URL, upgrade repository, config file")
check('"_ledger-refresh"' in src["oomph.py"] and "_ledger-refresh refuses to run as root" in src["oomph.py"] and
      "os.path.realpath(__file__)" in src["oomphd.py"], "the hidden ledger command, its root fence, oomphd's real path")
buf = io.StringIO()
with redirect_stdout(buf):
    oomph.main([])
first = buf.getvalue().splitlines()[0]
saved_brand = oomph.BRAND
oomph.BRAND = "oompire"
other = oomph.usage(oomph.__doc__).splitlines()
oomph.BRAND = saved_brand
check(first.startswith(oomph.BRAND + " — ") and other[0].startswith("oompire — ") and
      other[1:] == oomph.__doc__.strip().splitlines()[1:], "help: the first word is BRAND, the commands stay `oomph`")
for args, want in ((["version"], oomph.VERSION + "\n"), (["version", "--json"], None)):
    buf = io.StringIO()
    with redirect_stdout(buf):
        oomph.main(args)
    if want:
        check(buf.getvalue() == want, "oomph version prints exactly the version")
    else:
        vj = json.loads(buf.getvalue())
        check(set(vj) == {"version", "commit", "brand", "command", "hardening", "sharing"} and vj["command"] == "oomph"
              and vj["brand"] == oomph.BRAND and vj["sharing"] >= 1,
              "oomph version --json: version, commit, brand, command, hardening, sharing (what `share on` asks)")
if MAC:  # MCP serverInfo and tool names, from the child process
    init = resp.get(1, {}).get("result", {}).get("serverInfo", {})
    check(init.get("name") == "oomph" and init.get("title") == oomph.BRAND, "MCP serverInfo: name oomph, title BRAND")
    check(sorted(names) == sorted(["memory_check", "reserve_memory", "release_memory", "update_reservation", "reservations",
                                   "reservation_history", "my_session", "memory_status", "wait_for_memory", "incidents",
                                   "incident"]), "MCP tool names frozen")
else:
    print("skip  MCP serverInfo and tool names, from the child process")
skill = open(os.path.join(ROOT, "skills", "oomph", "SKILL.md")).read()
check(skill.startswith("---\nname: oomph\n") and "`oomph resources --json` lists under `reservable`" in skill[:1300],
      "SKILL.md: name oomph; its first lines say resource flags only for what `oomph resources` lists as reservable")
bl = subprocess.run([sys.executable, "-I", "-B", os.path.join(ROOT, "tools", "brandlint.py")], capture_output=True,
                    text=True, timeout=60)
check(bl.returncode == 0, "brandlint: prose and identifiers kept apart (%s)" % bl.stdout.strip().splitlines()[-1:])

# ARCH-9: the shipped modules are named by hand in eight places; each must name every daemon/oomph*.py (and the
# extension-less launcher daemon/oomph once it exists) minus its declared exclusions, so a new module fails here
# at once instead of with an ImportError on an installed machine at first use


def _mods(rel, start, end, pat=r"(oomph\w*\.py)"):
    t = open(os.path.join(ROOT, rel), encoding="utf-8").read()
    i = t.find(start)
    j = t.find(end, i + len(start)) if i >= 0 else -1
    return set(re.findall(pat, t[i:j])) if i >= 0 and j >= 0 else {"<%r not found>" % start}


ALL_MODS = {n for n in os.listdir(os.path.join(ROOT, "daemon")) if n.startswith("oomph") and n.endswith(".py")}
if os.path.isfile(os.path.join(ROOT, "daemon", "oomph")):
    ALL_MODS.add("oomph")
MOD_LISTS = (  # (where, the names it holds, what it leaves out on purpose): the lists still written by hand; the
    # installers, the build, CI, brandlint and the copies in the tests take a glob since 1.15.11 (ARCH-9 step 2)
    ("CONTRIBUTING.md layout", _mods("CONTRIBUTING.md", "daemon/oomphd.py ", "daemon/local.oomph.daemon.plist",
                            r"daemon/(oomph\w*\.py)"), set()),)
for where, got, left_out in MOD_LISTS:
    want = {m for m in ALL_MODS - left_out if m != "oomph" or where in ("install.sh", "build-app.sh")}
    check(got == want, "the module list in %s names every shipped module (missing %s, unknown %s)" % (
        where, sorted(want - got) or "none", sorted(got - want) or "none"))

# MACHINES-5: oomph top reads the machines through oomph_machines alone: neither the sync engine nor the wire (and
# their crypto and compression modules) in a dashboard with a 40 MB budget
_mt = subprocess.run([sys.executable, "-I", "-B", "-c", "import sys; sys.path.insert(0, %r); import oomph, oomph_top; "
                      "oomph_top.Machines(oomph_top.machines_module().machines_dir(), oomph_top.machines_module()); "
                      "print(sorted(m for m in ('oomph_sync', 'oomph_net', 'lzma', 'bz2', 'hmac', 'ssl') if m in "
                      "sys.modules))" % os.path.join(ROOT, "daemon")], capture_output=True, text=True, timeout=60)
check(_mt.returncode == 0 and _mt.stdout.strip() == "[]", "oomph top's machine tabs load neither oomph_sync nor "
      "oomph_net (%s%s)" % (_mt.stdout.strip(), _mt.stderr.strip()[-200:]))

# MACHINES-7: one atomic writer: a failed write leaves no temporary file; the logger's write_atomic neither writes
# through a link planted at its old fixed temporary name nor is blocked by a leftover one
_aw = tempfile.mkdtemp(prefix="oomph-aw-")
_awfd = oomph.dir_fd(_aw)
try:
    oomph.replace_at(_awfd, "f.json", "text, not bytes", mode=0o644)
    _raised = False
except TypeError:
    _raised = True
_victim = os.path.join(_aw, "victim")
open(_victim, "w").write("keep")
os.symlink(_victim, os.path.join(_aw, "cur.json.tmp"))
oomph_measure.write_atomic(os.path.join(_aw, "cur.json"), '{"a": 1}')
oomph.replace_path(os.path.join(_aw, "cur.json"), b'{"a": 2}', mode=0o640)
check(_raised and not [n for n in os.listdir(_aw) if n.endswith(".tmp") and n != "cur.json.tmp"]
      and open(_victim).read() == "keep" and open(os.path.join(_aw, "cur.json")).read() == '{"a": 2}'
      and stat.S_IMODE(os.stat(os.path.join(_aw, "cur.json")).st_mode) == 0o640,
      "the atomic writer (MACHINES-7): a failed write leaves no temporary file, a link at the old fixed name is not "
      "written through, the mode is the caller's (%s)" % sorted(os.listdir(_aw)))
os.close(_awfd)

# NETGPU-8: the network's two rules have one constant each per program; the import-free view's copies are held here
import oomph_ports  # noqa: E402
check(oomph_ports.NET_QUOTA_X == oomph.QUOTA_LOW_X and oomph_ports.NET_STALE_X == oomph._T().STALE_X,
      "the view's metered-low and stale-figure shares are the logger's (NETGPU-8)")

# LOGGER-8: one bounded child reader for both backends; each keeps its policy, and the modes hold on every system
import oomph_proc  # noqa: E402
_w, _rc = [], []
_t0 = time.monotonic()
check(oomph_proc.run_capped(["/bin/sh", "-c", "seq 1 1000"], 30, 5, as_user="self", tail=True, rc=_rc)
      == b"994\n995\n996\n997\n998\n999\n1000\n" and _rc == [0]
      and oomph_proc.run_capped(["/bin/sh", "-c", "seq 1 1000"], 30, 5, as_user="self", why=_w) is None and _w == ["cap"]
      and oomph_proc.run_capped(["/bin/sh", "-c", "echo x; exit 3"], 99, 5, as_user="self", why=_w) is None
      and _w[-1] == "exit 3"
      and oomph_proc.run_capped(["/bin/sh", "-c", "echo y; exit 3"], 99, 5, as_user="self", strict=False) == b"y\n"
      and oomph_proc.run_capped(["/bin/sh", "-c", "echo z; sleep 5"], 99, 0.5, as_user="self", tail=True) == b"z\n"
      and oomph_proc.run_capped(["/bin/sh", "-c", "sleep 5"], 99, 0.5, as_user="self", why=_w) is None
      and _w[-1] == "timeout" and time.monotonic() - _t0 < 4
      and oomph_proc.run_capped(["/nonexistent/x"], 99, 1, as_user={}, why=_w) is None and _w[-1] == "missing",
      "the bounded child reader (LOGGER-8): tail keeps the last whole lines within the cap, rc, the cap, a non-zero exit "
      "strict and not, a timeout (with tail: what came), a missing program (%s)" % _w)
try:
    oomph_proc.run_capped(["/bin/true"], 9, 1, as_user="nobody")
    _bad = False
except ValueError:
    _bad = True
check(_bad, "the bounded child reader takes \"self\" or the ids to run as, nothing else: no default privilege")

# ARCH-5: the parts take the host's names by name; a name of the host defined again in a part means something else
# there, so a new one must be a decision (these are the facades the host keeps and the part implements)
def _top_defs(path):
    out = set()
    for n in ast.parse(open(path, encoding="utf-8").read()).body:
        if isinstance(n, (ast.FunctionDef, ast.ClassDef)):
            out.add(n.name)
        elif isinstance(n, ast.Assign):
            out |= {t.id for t in n.targets if isinstance(t, ast.Name)}
    return out


_host_defs = _top_defs(os.path.join(ROOT, "daemon", "oomph.py"))
for _part, _facades in (("oomph_traffic.py", {"network_info", "public_sample", "quota_low"}),
                        ("oomph_netres.py", {"run_argv", "run_env"}), ("oomph_gpu.py", {"_gpu_parts"})):
    _shadow = (_top_defs(os.path.join(ROOT, "daemon", _part)) & _host_defs) - _facades - {"_H"}
    check(not _shadow, "%s defines none of oomph's names again beyond its known facades (new: %s)"
          % (_part, sorted(_shadow) or "none"))

# CLI-B-3 (1.16.0): the history log is appended to in place; a line planted in it is skipped by the readers and goes
# at the next rewrite; a hard link at its name, or a record older than HISTORY_DAYS at its head, makes that rewrite
hist = os.path.join(os.environ["OOMPH_LEDGER_DIR"], oomph.HISTORY_FILE)
oomph._sample_override = lambda: dict(fixed)
a1 = oomph.reserve(0.1, "append one", oomph.holder_for(os.getpid()))
oomph.release(a1.get("id"))
ino_a = os.stat(hist).st_ino
with open(hist, "ab") as f:
    f.write(b'[1]\n{"id": "planted"}\n')
a2 = oomph.reserve(0.1, "append two", oomph.holder_for(os.getpid()))
oomph.release(a2.get("id"))
ino_b, lines_b = os.stat(hist).st_ino, open(hist, "rb").read().splitlines()
keys_b = {r["key"] for r in oomph.read_history()}
os.link(hist, hist + ".x")      # two links: the next write must not append through them
a3 = oomph.reserve(0.1, "after a link", oomph.holder_for(os.getpid()))
oomph.release(a3.get("id"))
ino_c = os.stat(hist).st_ino
os.unlink(hist + ".x")
oomph._sample_override = None
check(ino_a == ino_b != ino_c and b"[1]" in lines_b and any(a2.get("id", "?") in k for k in keys_b) and
      b"[1]" not in open(hist, "rb").read(),
      "history log: appended in place (the same file), a planted line skipped by the readers and scrubbed at the next "
      "rewrite, which a second link forces")

# CLI-B-1 (1.16.0): ledger.json stores no state and is written only when it changed; check and the hook answer from
# an unlocked read with nothing reserved (no backend loaded, nothing created); a ledger of a later format is refused
led = os.path.join(os.environ["OOMPH_LEDGER_DIR"], "ledger.json")
oomph._sample_override = lambda: dict(fixed)
k1 = oomph.reserve(0.1, "write once", oomph.holder_for(os.getpid()))
st1 = os.stat(led)
oomph.coordination(os.getpid(), dict(fixed))       # nothing changed: no write
st2 = os.stat(led)
oomph.release(k1.get("id"))
on_disk = json.load(open(led))
oomph._sample_override = None
empty_led, hook_log = tempfile.mkdtemp(prefix="oomph-hook-"), tempfile.mkdtemp(prefix="oomph-hooklog-")
with open(os.path.join(hook_log, "current.json"), "w") as f:   # a running logger's fresh sample
    json.dump(dict(fixed, t=time.time(), os=P.OS, daemon={"pid": os.getpid(), "interval": 30, "version": oomph.VERSION,
                                                           "root": True, "started": time.time() - 60}), f)
rh = subprocess.run([sys.executable, "-I", "-B", "-X", "importtime", oomph.__file__, "hook"], input="",
                    capture_output=True, text=True, timeout=60,
                    env=dict(os.environ, OOMPH_LEDGER_DIR=os.path.join(empty_led, "ledger"), OOMPH_DIR=hook_log))
newer = tempfile.mkdtemp(prefix="oomph-fmt-")
with open(os.path.join(newer, "ledger.json"), "w") as f:
    json.dump({"fmt": oomph.FMT + 1, "leases": [], "history": []}, f)
try:
    oomph._valid_ledger(json.load(open(os.path.join(newer, "ledger.json"))))
    fmt_err = ""
except oomph.LedgerError as e:
    fmt_err = str(e)
check((st1.st_ino, st1.st_mtime_ns) == (st2.st_ino, st2.st_mtime_ns) and "state" not in on_disk and
      on_disk.get("fmt") == oomph.FMT and rh.returncode == 0 and "oomph_darwin" not in rh.stderr and
      "oomph_linux" not in rh.stderr and not os.listdir(empty_led) and "newer" in fmt_err,
      "ledger.json: no state stored, not written when nothing changed; the hook with nothing reserved loads no "
      "backend and creates nothing; a ledger of a later format is refused in words (%s)" % fmt_err[:60])

# --- strict options: an option this oomph doesn't know is refused, never taken for gigabytes (since 1.12.0 it
# knows --cpu, since 1.14.0 --gpu: --npu stands in for an option from a newer oomph)
oomph._sample_override = lambda: dict(fixed)
n_before = len(oomph.read_ledger()["leases"])
for args in (["reserve", "--npu", "60", "5G", "--for", "x"], ["reserve", "5G", "8", "--for", "x"],
             ["reserve", "5G", "--for"], ["reserve", "lots", "--for", "x"], ["reserve", "--cpu", "lots", "--for", "x"],
             ["reserve", "--cpu", "8..4", "--for", "x"], ["reserve", "--cpu", "2.25", "--for", "x"],
             ["amend", "r1", "--gb", "3G", "--npu", "2"], ["release", "r1", "r2"], ["release", "--all"],
             ["run", "--reserve", "1G", "--npu", "2", "--", "/usr/bin/touch", os.path.join(LOG, "ran")],
             ["run", "--cpu", "two", "--", "/usr/bin/touch", os.path.join(LOG, "ran")],
             ["run", "--reserve", "1G", "8", "--", "/usr/bin/touch", os.path.join(LOG, "ran")]):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        rc = oomph.main(args)
    check(rc == 2 and "usage: oomph %s" % args[0] in err.getvalue() and
          ("unknown option" in err.getvalue() or "unexpected argument" in err.getvalue() or
           "needs a value" in err.getvalue() or "not a size" in err.getvalue() or "cores" in err.getvalue()),
          "strict: `oomph %s` exits 2 (%s)" % (" ".join(args), err.getvalue().splitlines()[0] if err.getvalue() else rc))
check(len(oomph.read_ledger()["leases"]) == n_before and not os.path.exists(os.path.join(LOG, "ran")),
      "strict: nothing was reserved and nothing ran")
# CLI-A-7 (1.16.0): the commands parsed by hand refuse an option they do not know and a missing value, with exit 2
strict7 = []
for args in (["check", "--jsno"], ["wait", "--timeout"], ["report", "--last"], ["session", "--pid"],
             ["incidents", "--al"], ["html", "-o"], ["status", "--jsn"]):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        rc = oomph.main(args)
    strict7.append((rc, ("usage: oomph %s" % args[0]) in err.getvalue()))
check(all(x == (2, True) for x in strict7),
      "strict: check, wait, report, session, incidents, html and status refuse an unknown option or a missing value "
      "(exit 2 and their usage line; a trailing option ended in a traceback, a misspelled one was ignored) %s" % strict7)
oomph._sample_override = None
if MAC:  # MCP argument checks in a child process
    reqs2 = [reqs[0], reqs[1]] + [
        {"jsonrpc": "2.0", "id": 20 + i, "method": "tools/call", "params": {"name": n, "arguments": a}}
        for i, (n, a) in enumerate((("reserve_memory", {"gb": 1, "purpose": "x", "cpu": 8}),
                                    ("update_reservation", {"id": "r1", "gb_cpu": 2}),
                                    ("release_memory", {"id": "all", "force": True}),
                                    ("reserve_memory", {"purpose": "x"}),
                                    ("reserve_memory", {"gb": 0.1, "wait_s": 0}),
                                    ("release_memory", {"id": "all"})))]
    out = subprocess.run(["/usr/bin/python3", "-I", "-B", os.path.join(ROOT, "daemon", "oomph.py"), "mcp"],
                         input="\n".join(json.dumps(r) for r in reqs2) + "\n", capture_output=True, text=True,
                         env=dict(os.environ), timeout=60).stdout
    resp2 = {m["id"]: m for m in map(json.loads, out.strip().splitlines())}
    errs = [resp2.get(20 + i, {}).get("result", {}) for i in range(4)]
    check(all(e.get("isError") for e in errs) and "takes no argument cpu" in errs[0]["content"][0]["text"] and
          "needs gb, cpu_cores, disk_gb" in errs[3]["content"][0]["text"],
          "MCP: the reservation tools refuse unknown and missing arguments (%s)" % [e.get("isError") for e in errs])
    ok2 = [resp2.get(24 + i, {}).get("result", {}) for i in range(2)]
    check(all(e and not e.get("isError") for e in ok2),
          "MCP: reserve_memory without purpose still works, as \"unspecified\" (%s)" % [e.get("isError") for e in ok2])
else:
    print("skip  MCP argument checks in a child process")
oomph._sample_override = lambda: dict(fixed)
out, err = io.StringIO(), io.StringIO()
with redirect_stdout(out), redirect_stderr(err):
    rc = oomph.main(["reserve", "-1G", "--for", "x"])
oomph._sample_override = None
check(rc == 75 and "unknown option" not in err.getvalue() and "REFUSED" in out.getvalue(),
      "strict: a negative size is the ledger's to refuse, with its advice (%s)"
      % " ".join((out.getvalue() or err.getvalue()).split())[:80])
check(all(t["inputSchema"].get("additionalProperties") is False for t in oomph.MCP_TOOLS
          if t["name"] in ("reserve_memory", "update_reservation", "release_memory")),
      "MCP: the reservation tools' schemas are closed")

# --- the root-owned configuration file: anything not root's is ignored
cfgd = tempfile.mkdtemp(prefix="oomph-config-")
cfg = os.path.join(cfgd, "config.json")
open(cfg, "w").write('{"ioreport": true}')
os.chmod(cfg, 0o644)
check(oomph.read_config(cfg) == ({"ioreport": True} if os.geteuid() == 0 else {}),
      "config: a file root doesn't own is ignored")
check(oomph.read_config(os.path.join(cfgd, "missing.json")) == {} and oomph.read_config("/nonexistent/x.json") == {},
      "config: a missing file is no configuration")
os.environ["OOMPH_SELFTEST_SWITCH"] = "1"
check(oomph.setting("selftest_switch", config={"selftest_switch": False}) == "1" and
      oomph.setting("other", 5, config={"other": 7}) == 7 and oomph.setting("absent", 5, config={}) == 5,
      "config: OOMPH_<NAME> beats the file, the file beats the default")
os.environ.pop("OOMPH_SELFTEST_SWITCH")

# --- oomph top: the chart maths held to the app's, golden frames, one frame of this run's data (T0); the
# full-screen program in a pseudo-terminal, its decoder and writer, tmux as an oracle, --ssh (T1)
import oomph_view as view  # noqa: E402
for tool, what in (("chartvectors.py", "chart maths agree with the app's (tools/vectors/chart.json)"),
                   ("topfixture.py", "golden frames match (tools/golden/top)"),
                   ("toptest.py", "the dashboard in a terminal: keys, resizes, signals, suspend, --ssh, tmux "
                                  "(tools/toptest.py)")):
    r = testkit.run_suite(tool, tool[:-3], timeout=300, forward=False)
    bad = r.bad(("FAIL", "DIFFER"))
    check(r.returncode == 0, "top: %s (%s)" % (what, (bad or r.stdout.strip().splitlines()[-1:] or [r.stderr[-300:]])[0]))
check([view.nice_top(r * 1.1) for r in (8, 16, 36, 64)] == [10, 20, 40, 72] and
      view.y_top(36, [("data", dict(t=1, wired=8, app=22, comp=10, swap=0, away=False, kills=0))])[0] == 48,
      "top: the y axis tops out at a round value over 1.1 x RAM and the peak (8 → 10, 16 → 20, 36 → 40, 64 → 72)")
_vc, _span = {}, sorted(view.SPANS)[0]
for _i in range(5):   # five reloads (a sample appended each time), two plot widths a frame
    _m = dict(now=1795180000.0 + 10 * _i, first=None, pts=[dict(t=1795170000.0 + 30 * j, app=8.0, comp=1.0, swap=0.0, wired=3.0, away=False, kills=0) for j in range(300 + _i)],
              gaps=[], missing=(), pts_v=_i, view_cache=_vc)
    view.time_geometry(_m, _span, 120)
    view.time_geometry(_m, _span, 60)
_geo = _vc.get("geo", {})
check(len(_geo) == 2 and all(v[0] is _m["pts"] for v in _geo.values()),
      "top: the time geometry keeps only this frame's (its clock and points version): an older reload's points are "
      "let go (VIEW-3 kept up to 16 generations, ~3 MB a sample) (%d entries)" % len(_geo))
check([view.gfmt(x) for x in (5.97, 6.02, 5.5, 16)] == ["6G", "6G", "5.5G", "16G"],
      "top: a label's gigabytes round to the nearest whole within 0.05 (5.97 was \"5G\", VIEW-9)")
fa = view.Frame(16, 1, ascii_only=True)
fa.put(0, 0, "13:13–13:27 ·")
check(fa.text().rstrip() == "13:13-13:27 -", "top: in the ASCII glyph set every put says its punctuation in ASCII (the "
      "inspect title read \"13:13?13:27\", VIEW-5): %r" % fa.text().rstrip())
g8 = view.GLYPHS["unicode"]["eighths"]
cells = view.stack_cells([(0, 12, "wired"), (12, 16, "swap")], 2, g8)
check(cells[0] == (g8[8], "wired", None) and cells[1] == (g8[4], "wired", "swap") and
      view.stack_cells([(0, 3, "app"), (3, 8, "comp")], 1, g8)[0] == (g8[3], "app", "comp"),
      "top: a cell holds the lower series as glyph and the upper as background, to the eighth (%s)" % cells)
hostile = "\x1b]52;c;aGk=\x07\x1b[2J‮evil⁦ שלום \U0001F680 構築 é́́ \x9b31m\x7f﻿"
fr = view.Frame(40, 1)
fr.put(0, 0, hostile)
import unicodedata  # noqa: E402
check(not any(unicodedata.category(ch)[0] == "C" for c in fr.c[0] for ch in c[0]) and "ש" not in fr.text() and
      view.tw(fr.text().rstrip("\n")) == 40 and view.tw("構築") == 4 and view.fit("構築構築", 4) == "構 …",
      "top: text is cleaned (no control, format or right-to-left character reaches a cell; wide characters are two)")
import oomph_top  # noqa: E402
tlog = tempfile.mkdtemp(prefix="oomph-top-")
t_now = 1795180000.0
with open(os.path.join(tlog, "events.jsonl"), "w") as f:      # past EVENTS_CAP, the newest line last
    pad = json.dumps({"t": t_now - 86400, "kind": "daemon_start", "pad": "x" * 200}) + "\n"
    f.write(pad * (oomph_top.EVENTS_CAP // len(pad) + 50))
    f.write(json.dumps({"t": t_now - 60, "kind": "jetsam", "kills": 2}) + "\n")
ev = oomph_top.load_events(tlog)
check(os.path.getsize(os.path.join(tlog, "events.jsonl")) > oomph_top.EVENTS_CAP and ev and
      ev[0][1] == "2 killed by jetsam" and ev[0][2],
      "top: an events file bigger than the cap still shows its newest event (%r)" % (ev[:1],))
for i in range(oomph_top.INCIDENTS_SHOWN + 5):                 # every 2 days, all named by local start time
    st0 = t_now - 86400 * (2 * i + 1)
    iid = time.strftime("%Y%m%d-%H%M%S", time.localtime(st0))
    os.makedirs(os.path.join(tlog, "incidents", iid))
    with open(os.path.join(tlog, "incidents", iid, "incident.json"), "w") as f:
        json.dump({"id": iid, "start": st0, "end": st0 + 60}, f)
shown, n90 = oomph_top.load_incidents(tlog, t_now)
check(len(shown) == oomph_top.INCIDENTS_SHOWN and n90 == oomph_top.INCIDENTS_SHOWN + 5,
      "top: the incidents of 90 days are counted past the %d shown (%d shown, %d counted)"
      % (oomph_top.INCIDENTS_SHOWN, len(shown), n90))
odd = []
for cur in ({"t": -1e300}, {"t": t_now, "groups": 5, "claude": "x", "pressure": [1]},
            {"t": t_now, "ram_gb": 16, "app_gb": -40, "compressed_gb": 4, "wired_gb": 3, "pressure": {"a": 1}}):
    with open(os.path.join(tlog, "current.json"), "w") as f:
        json.dump(cur, f)
    try:
        m = oomph_top.load_model("24h", t_now, log_dir=tlog, live=False)
        fr = view.render(dict(m, host="h", os="o"), 130, 40, view.Caps("256", "unicode", "dark"), {"span": "24h"})
        lines = fr.text().rstrip("\n").split("\n")
        if len(lines) != 40 or any(view.tw(x) != 130 for x in lines):
            odd.append("%s: frame is not 130x40" % sorted(cur))
    except Exception as e:
        odd.append("%s: %r" % (sorted(cur), e))
check(not odd, "top: odd types in current.json draw a frame, not a traceback (%s)" % "; ".join(odd))
fr = view.Frame(20, 1)
view.meter(fr, 5, 0, 10, [(-40.0, "app"), (4.0, "comp")], 16.0, view.GLYPHS["unicode"], view.Caps("256", "unicode", "dark"))
check(all(c[0] == " " and c[1] is None for c in fr.c[0][:5] + fr.c[0][15:]),
      "top: a meter stays in its cells when a reading is negative")
shutil.rmtree(tlog, ignore_errors=True)
top_cmd = [sys.executable, "-I", "-B", os.path.join(ROOT, "daemon", "oomph.py"), "top"]
r = subprocess.run(top_cmd + ["--once"], capture_output=True, text=True, timeout=120, env=dict(os.environ))
lines = r.stdout.split("\n")[:-1]
check(r.returncode == 0 and len(lines) == 24 and all(view.tw(x) == 80 for x in lines) and "\x1b" not in r.stdout,
      "top: `oomph top --once` into a pipe prints 24 lines of 80 cells without escapes (exit %s %s)"
      % (r.returncode, r.stderr.strip()[-200:]))
check(lines and lines[0].lstrip().startswith(oomph.BRAND) and re.search(r"Logging every|Incident open|Logger", lines[-1]),
      "top: the frame has the name, this machine and the logger's status (%r)" % (lines[-1:] or [""])[0].strip())
m = oomph_top.load_model("24h", t_now, log_dir=tlog, live=False)
row0 = view.render(dict(m, host="ci-runner-" + "x" * 70, os="o"), 80, 24, view.Caps("256", "unicode", "dark"),
                   {"span": "24h"}).text().split("\n")[0]
check(row0.lstrip().startswith(oomph.BRAND) and "ci-runner-" in row0 and view.tw(row0) == 80,
      "top: a long host name is cut, the name stays in row 0 (%r)" % row0.strip()[:60])
host_w = {}
for w_ in range(30, 161):     # no width at which one column less gives the host name more of the row (the cliff)
    r0 = view.render(dict(m, host="ci-runner-" + "x" * 140, os="o"), w_, 24, view.Caps("256", "unicode", "dark"),
                     {"span": "24h"}).text().split("\n")[0]
    hm = re.search(r"ci-r[^ ]*", r0)
    host_w[w_] = len(hm.group(0)) if hm else 0
cliff = [w_ for w_ in range(31, 161) if host_w[w_ - 1] > host_w[w_]]
check(not cliff and host_w[80] >= 12, "top: a long host name gets no more of row 0 as the terminal narrows; no cliff "
      "(at %s)" % ["%d: %d > %d" % (w_, host_w[w_ - 1], host_w[w_]) for w_ in cliff[:3]])


class _Term99:
    entered = False

    def enter(self, extra=""):
        _Term99.entered = True
        raise oomph_top.Gone()        # (if reached, end the run rather than wait for keys)

    def restore(self):
        pass

    def size(self):
        return 80, 24

    def present(self, *a):
        pass

    def forget(self):
        pass


app99 = oomph_top.App(_Term99(), view.Caps("256", "unicode", "dark"), {}, "24h", tempfile.mkdtemp(prefix="oomph-top99-"),
                      readonly="test", probe=False)
app99.src.step = lambda: (_ for _ in ()).throw(oomph_top.Leave(15))
rc99 = app99.run()
app99.model = m
real_render, real_at = view.render, oomph_top.at
view.render = lambda *a, **k: (_ for _ in ()).throw(oomph_top.Leave(1))
oomph_top.at = lambda model, now: model
try:
    app99.paint()
    painted = "swallowed"
except oomph_top.Leave:
    painted = "raised"
finally:
    view.render, oomph_top.at = real_render, real_at
check(rc99 == 0 and not _Term99.entered and painted == "raised", "top: a SIGTERM (Leave) during the first step or a "
      "render leaves at once, never swallowed as a crash (entered %s, paint %s)" % (_Term99.entered, painted))
r = subprocess.run(top_cmd + ["--once", "--size", "100x30", "--span", "1h", "--glyphs", "ascii", "--color", "256",
                              "--some-later-option"], capture_output=True, text=True, timeout=120, env=dict(os.environ))
lines = r.stdout.split("\n")[:-1]
check(r.returncode == 0 and len(lines) == 30 and "\x1b[" in r.stdout and "ignored: --some-later-option" in lines[-1] and
      all(ord(ch) < 128 for ch in re.sub(r"\x1b\[[0-9;]*m", "", r.stdout)),
      "top: --size, --span, --glyphs ascii, --color 256; an unknown option is ignored and named")
r = subprocess.run(top_cmd + ["--once", "--span", "2d"], capture_output=True, text=True, timeout=60, env=dict(os.environ))
check(r.returncode == 2 and "--span" in r.stderr, "top: a span it does not know is a usage error (exit 2)")

# --- L0b: the portable core: one backend contract, the path table, `os` and `machine`, 80 columns, doctor
CONTRACT = oomph.CONTRACT
sys.path.insert(0, os.path.join(ROOT, "tools"))
import fixtureplat  # noqa: E402
backends = [fixtureplat] + ([P] if MAC else [])
check(all(hasattr(b, n) for b in backends for n in CONTRACT) and (not MAC or P.__name__ == "oomph_darwin"),
      "backend contract: %s %s every member" % (" and ".join(b.__name__ for b in backends), "have" if MAC else "has"))
probe = r"""
import json, os, sys
sys.platform = "linux"   # what imports on a Linux box, here
sys.path.insert(0, sys.argv[1])
import oomph, oomphd
try:
    backend = oomph.plat().__name__
    unsupported = None
except oomph.Unsupported as e:
    backend, unsupported = None, str(e)
paths = {"log": oomph.LOG_DIR, "ledger": oomph.LEDGER_DIR, "state": oomph.STATE_DIR, "config": oomph.CONFIG_FILE,
         "mode": oomph.PATHS_HERE["ledger_mode"]}
import tempfile   # the defaults read, `check` measures the recorded machine: never a running logger's folder or ledger here
oomph.LOG_DIR = tempfile.mkdtemp()
oomph.LEDGER_DIR = os.path.join(oomph.LOG_DIR, "ledger")
rc = oomph.main(["check"])
print(json.dumps(dict(paths, native=[m for m in ("ctypes", "oomph_darwin") if m in sys.modules], unsupported=unsupported,
                      backend=backend, rc=rc)))
"""
xdg = tempfile.mkdtemp(prefix="oomph-xdg-")
sys.path.insert(0, os.path.join(ROOT, "tools"))
import linuxfixture  # noqa: E402
linuxfixture.build(os.path.join(xdg, "root"), "ubuntu-server-idle")
clean = {k: v for k, v in os.environ.items() if not k.startswith("OOMPH_")}
r = subprocess.run([sys.executable, "-I", "-B", "-c", probe, os.path.join(ROOT, "daemon")], capture_output=True, text=True,
                   env=dict(clean, XDG_STATE_HOME=xdg, OOMPH_SYSROOT=os.path.join(xdg, "root")), timeout=60)
lx_ = json.loads(r.stdout.strip().splitlines()[-1]) if r.returncode == 0 and r.stdout.strip() else {}
check(lx_.get("native") == [] and lx_.get("backend") == "oomph_linux" and lx_.get("rc") == 0 and
      "14.4G available of 16G" in r.stdout,
      "on Linux: oomph and oomphd import without native code; oomph_linux measures (a recorded Ubuntu here): %s"
      % ((r.stdout.strip().splitlines() or [""])[0][:80] or r.stderr.strip()[-200:]))
shared_ = oomph.PATHS["linux"]["shared_ledger"]   # a Linux machine with a system install has it: the ledger is that one
check(lx_.get("log") == "/var/log/oomph" and lx_.get("state") == os.path.join(xdg, "oomph") and
      (lx_.get("ledger") == shared_ if os.path.lexists(shared_) else
       re.fullmatch(re.escape(os.path.join(xdg, "oomph", "ledger")) + r"/(m-[0-9a-f]{16}|local)", lx_.get("ledger", ""))) and
      lx_.get("config") == "/etc/oomph/config.json" and lx_.get("mode") == 0o700,
      "path table on Linux: logs, a per-user ledger per machine (0700), XDG state, /etc config (%s)" % lx_.get("ledger"))
probe2 = "import sys; sys.path.insert(0, sys.argv[1]); import oomph, oomphd; oomph.main(['incidents']); " \
         "oomph.main(['report', '--last', '10m']); print('NATIVE', [m for m in ('ctypes', 'oomph_darwin') if m in sys.modules])"
r = subprocess.run([sys.executable, "-I", "-B", "-c", probe2, os.path.join(ROOT, "daemon")], capture_output=True, text=True,
                   env=dict(os.environ), timeout=60)
check(r.stdout.strip().endswith("NATIVE []"), "reading logs loads no backend (incidents, report): %s"
      % (r.stdout.strip().splitlines()[-1:] or [r.stderr[-200:]])[0])
shutil.rmtree(xdg, ignore_errors=True)

# samples say which system wrote them; current.json says which machine
cur = json.load(open(os.path.join(LOG, "current.json")))
day_files = sorted(f for f in os.listdir(LOG) if f.startswith("samples-") and f.endswith(".jsonl"))
last = json.loads(open(os.path.join(LOG, day_files[-1])).read().splitlines()[-1]) if day_files else {}
mach = cur.get("daemon", {}).get("machine") or {}
check(cur.get("os") == last.get("os") == P.OS and "machine" not in last and "daemon" not in last,
      "samples carry os %r; the machine block is in current.json only" % last.get("os"))
check({"id", "name", "os", "arch", "os_version", "kernel", "kind", "cpus", "measures"} <= set(mach) and
      mach["os"] == P.OS and isinstance(mach["measures"], dict) and "all_procs" in mach["measures"] and
      (not MAC or (re.fullmatch(r"m-[0-9a-f]{16}", mach["id"] or "") and mach["kind"] in ("laptop", "desktop"))),
      "current.json: daemon.machine %s, %s, %s, measures %s" % (mach.get("id"), mach.get("os_version"), mach.get("kind"),
                                                               sorted(mach.get("measures") or {})))
check(oomph.live_sample(with_procs=False).get("os") == P.OS, "a live reading carries os too")
unclassified = sorted((set(last) | set(cur)) - set(oomph.SAMPLE_KEYS))
check(not unclassified and oomph.SAMPLE_KEYS["daemon"] == "full" and "top" not in oomph.slim_sample(cur),
      "every key the logger writes is classified for the wire (keep, drop, full)%s"
      % (": not " + ", ".join(unclassified) if unclassified else ""))
# ARCH-3: run as a script, oomph.py is the one copy every module imports (a second `oomph` compiled 8.9k lines again
# and kept its own globals and error classes)
copies3 = {}
for argv3 in (["serve", "--stdio"], ["remote", "list"], ["ps"]):
    r3 = subprocess.run([sys.executable, "-I", "-B", "-X", "importtime", oomph.__file__] + argv3, input="",
                        capture_output=True, text=True, timeout=60)
    copies3[" ".join(argv3)] = sum(1 for x in r3.stderr.splitlines() if x.rstrip().endswith("| oomph"))
check(not any(copies3.values()), "one copy of oomph.py run as a script: serve, remote and ps import no second (%s)"
      % copies3)
# ARCH-6: every field the wire may carry (the slim and full projections) has a type the remote reader checks, so a
# new field cannot fall through to "any scalar passes" unnoticed (1.15's network fields had)
import oomph_remote  # noqa: E402
wire = set(k for k, v in oomph.SAMPLE_KEYS.items() if v in ("keep", "full")) | set(oomph.FULL_DAEMON) | \
    set(oomph.FULL_MACHINE) | {"pools"}
for tab in (oomph.SLIM_BLOCKS, oomph.FULL_BLOCKS, oomph.FULL_LISTS):
    for k, (_, fields) in tab.items():
        wire |= {k} | set(fields)
for fields in oomph.FULL_POOLS.values():
    wire |= set(fields)
typed = (oomph_remote.TYPED_INT | oomph_remote.TYPED_NUM | oomph_remote.TYPED_STR | oomph_remote.TYPED_STRS |
         oomph_remote.TYPED_DICT | oomph_remote.TYPED_LIST | oomph_remote.TYPED_BOOL |
         {"user", "measures", "biggest", "from", "to"})
untyped = sorted(k for k in wire if k not in typed and not k.endswith("_gb"))
check(not untyped, "every field the wire carries has a type the remote reader checks%s" % (
    ": not " + ", ".join(untyped) if untyped else ""))
check(oomph.verdict(dict(fixed, disk_free_gb=3.0))["level"] == "critical" and
      oomph.verdict(dict(fixed, os="macos", disk_free_gb=3.0))["level"] == "critical" and
      oomph.verdict(dict(fixed, os="linux", disk_free_gb=3.0))["level"] == "ok",
      "verdict: a full disk counts on a Mac (os absent or macos), not on Linux")

# every reader takes old samples (no os, no machine) and newer ones (keys it does not know)
vdir = tempfile.mkdtemp(prefix="oomph-variants-")
t_v = time.time()
# the blocks of 1.9.1 as 02 §5.1 writes them, so that every reader meets them on every system (not only this Mac's)
RES_EXAMPLE = {
    "cpu": {"n": 14, "p": 10, "e": 4, "busy": 9.12, "user": 7.61, "sys": 1.51, "p_busy": 7.9, "e_busy": 1.22,
            "load": [10.2, 13.9, 13.1], "therm": 2},
    "gpu": [{"id": "gpu0", "name": "Apple M3 Max", "unified": True, "util": 47.0, "active": 47.0, "now": 52, "src": "clients",
             "mem_gb": 3.99, "mem_alloc_gb": 11.68, "mem_limit_gb": 27.0, "mem_limit_est": True}],
    "disks": [{"id": "data", "name": "Data", "mount": "/System/Volumes/Data", "dev": "disk3", "fs": "apfs", "total_gb": 994.7,
               "free_gb": 63.2, "roles": ["home", "swap", "tmp"], "watch": True, "low_gb": 20, "crit_gb": 5, "level": "ok"},
              {"id": "vol:5E0C61B2-0F4A-4D1B-9C57-3A1D2B7E9F10", "name": "Scratch", "mount": "/Volumes/Scratch",
               "dev": "disk7", "fs": "apfs", "total_gb": 1863.0, "free_gb": 912.4, "roles": [], "kind": "external",
               "watch": False}],
    "io": {"w_mb_s": 12.4, "r_mb_s": 3.1},
    "top_cpu": [{"pid": 4711, "name": "cargo", "g": "iTerm2", "cpu": 5.2, "s": 640}],
    "top_gpu": [{"pid": 413, "name": "WindowServer", "g": "WindowServer", "gpu": 9.1}],
    "top_io": [{"pid": 902, "name": "com.docker.virtualization", "g": "Docker", "w": 18.3}]}
RES_KEYS = tuple(RES_EXAMPLE)
newer = dict(cur, os="linux", psi={"mem_some": 0.1}, linux={"avail_gb": 4.0}, killed=[{"name": "x", "mb": 1, "by": "k"}],
             daemon=dict(cur.get("daemon", {}), machine=dict(mach, measures=dict(mach.get("measures") or {}, psi=True),
                                                             kind="container")), future_block={"x": [1]}, **RES_EXAMPLE)
newer["groups"] = [dict(g, cpu=1.5, gpu=2.0) for g in cur.get("groups") or []]
older = {k: v for k, v in cur.items() if k != "os" and k not in RES_KEYS}
older["daemon"] = {k: v for k, v in cur.get("daemon", {}).items() if k != "machine"}
saved_log = oomph.LOG_DIR
bad_reads = []
for label, cv in (("old", older), ("new", newer)):
    os.makedirs(os.path.join(vdir, label), exist_ok=True)
    rows = [dict(cv, t=t_v - 60 * i, iso=oomphd.now_iso(t_v - 60 * i)) for i in range(30, -1, -1)]
    for row in rows:
        row.pop("daemon", None)
        # each row in its own day's file, as the logger writes it: a run just after midnight reads yesterday's file
        with open(os.path.join(vdir, label, "samples-%s.jsonl" % oomphd.datetime.date.fromtimestamp(row["t"]).isoformat()),
                  "a") as f:
            f.write(json.dumps(row) + "\n")
    json.dump(dict(cv, t=t_v), open(os.path.join(vdir, label, "current.json"), "w"))
    # the events and an incident of each version: the new resources' kinds and summary fields (1.9.5, 02 §5.3)
    evl = [{"t": t_v - 900, "kind": "disk_low", "disk_free_gb": 12.0}, {"t": t_v - 800, "kind": "pressure_change", "old": 1,
                                                                         "new": 2}]
    if label == "new":
        evl += [{"t": t_v - 700, "kind": "thermal", "old": 0, "new": 2, "busy": 9.1},
                {"t": t_v - 650, "kind": "cpu_saturated", "busy": 13.1, "n": 14, "minutes": 10, "top": {"cargo": 9.0}},
                {"t": t_v - 600, "kind": "cpu_saturated_cleared", "busy": 2.0, "n": 14, "minutes": 14},
                {"t": t_v - 550, "kind": "disk_low", "disk_free_gb": 12.0, "pool": "data", "name": "Data", "mount": "/",
                 "free_gb": 12.0, "level": "low"},
                {"t": t_v - 500, "kind": "disk_filling", "pool": "data", "name": "Data", "free_gb": 30.0, "rate_gb_min": 2.5,
                 "eta_min": 10.0, "top": {"dd": 900.0}},
                {"t": t_v - 450, "kind": "volume", "pool": "vol:X", "name": "Scratch", "mount": "/Volumes/Scratch",
                 "what": "mounted"},
                {"t": t_v - 400, "kind": "unowned_memory", "gb": 20.0, "gpu_alloc_gb": 11.7},
                {"t": t_v - 350, "kind": "a_kind_of_1_10", "x": [1]}]
    for e in evl:
        e["iso"] = oomphd.now_iso(e["t"])
    with open(os.path.join(vdir, label, "events.jsonl"), "w") as f:
        f.write("".join(json.dumps(e) + "\n" for e in evl))
    iid = time.strftime("%Y%m%d-%H%M%S", time.localtime(t_v - 1200))
    os.makedirs(os.path.join(vdir, label, "incidents", iid))
    with open(os.path.join(vdir, label, "incidents", iid, "incident.json"), "w") as f:
        json.dump({"id": iid, "start": t_v - 1200, "end": t_v - 300, "open": False,
                   "reasons": [{"kind": "pressure", "desc": "Memory pressure CRITICAL", "t": t_v - 1200}],
                   "summary": oomph.summarize(rows, evl)}, f)
    oomph.LOG_DIR = os.path.join(vdir, label)
    try:
        with redirect_stdout(io.StringIO()):
            for args in (["status"], ["report", "--last", "1h"], ["html", "--last", "1h", "-o", os.path.join(vdir, "r.html")],
                         ["incidents"], ["incident", "latest"]):
                if oomph.main(args) != 0:
                    bad_reads.append("%s: oomph %s" % (label, args[0]))
        html_v = oomph.incident_html(oomph.list_incidents()[-1])
        if ("Cores busy" in html_v) != (label == "new"):
            bad_reads.append("%s: the incident report's CPU panel" % label)
        m = oomph_top.load_model("1h", t_v, log_dir=oomph.LOG_DIR, live=False)
        texts = [e[1] for e in m["events"]]
        if label == "new" and not ("disk low: Data 12.0 GB free" in texts and "disk mounted: Scratch" in texts and
                                   "cores saturated: 13.1 of 14 busy for 10 min" in texts and "thermal nominal → heavy" in texts
                                   and "a kind of 1 10" in texts):
            bad_reads.append("new: event words in oomph top %s" % texts)
        for ui in ({"span": "1h"}, {"span": "1h", "panel": "e"}, {"span": "1h", "overlay": {"kind": "inc", "id": iid}}):
            view.render(m, 80, 24, view.Caps("none", "unicode", "dark"), ui)
        lay = view.layout(m, 100, 30)
        for c in range(0, lay["plot_w"], 7):
            ui = {"span": "1h"}
            view.inspect_at(ui, m, lay, c)
            view.render(m, 100, 30, view.Caps("256", "unicode", "dark"), ui)
        import oomph_ai  # noqa: E402
        lg = oomph_ai.Logs(t_v - 3600, t_v)
        oomph_ai.briefing(lg)
        tl = lg.timeline({"step_minutes": 10})
        if ("cores_busy" in tl["rows"][-1]) != (label == "new"):
            bad_reads.append("%s: AI timeline rows %s" % (label, sorted(tl["rows"][-1])))
        for by in ("memory", "cpu", "gpu", "writes"):
            lg.top_at({"by": by})
        lg.events({"kind": "disk_filling"})
    except Exception as e:  # noqa: B902
        bad_reads.append("%s: %r" % (label, e))
oomph.LOG_DIR = saved_log
shutil.rmtree(vdir, ignore_errors=True)
check(not bad_reads, "old and newer samples, events and incidents through status, report, html, incidents, the incident "
      "report, oomph top (events, the incident card, inspect at every 7th column) and the AI tools (%s)"
      % ("; ".join(bad_reads) or "all read"))

# 80 columns: long names are cut by rule, prose is wrapped, headlines continue under their column
wide = []


def fits(what, text, w=80):
    """Lines longer than w, except where one word (a temporary folder's path) is longer than half a line."""
    long = [x for x in text.splitlines() if len(x) > w and max(len(y) for y in x.split()) <= w // 2]
    if long:
        wide.append("%s: %r" % (what, long[0]))


oomph._sample_override = lambda: dict(fixed)
lp = oomph.reserve(0.2, "a purpose far longer than any column could hold, by design", dict(me, project="/x/" + "p" * 80))
lq = oomph.reserve(0.2, "another long purpose that waits behind the first one, too", dict(me, project="/y/q"))
for args in (["status"], ["reservations"], ["incidents"], ["report", "--last", "1h"], ["check"],
             ["reserve", "100G", "--for", "a purpose far longer than any column could hold"]):
    buf = io.StringIO()
    with redirect_stdout(buf):
        oomph.main(args)
    fits("oomph " + " ".join(args[:1]), buf.getvalue())
v = oomph.checked_verdict()
v["reasons"] = ["a reason far longer than one line of a narrow terminal could ever hold without wrapping it"] * 2
fits("verdict line", oomph.verdict_line(v, 80))
fits("verdict line at 60", oomph.verdict_line(v, 60), 60)
oomph.release(lp["id"])
oomph.release(lq["id"])
oomph._sample_override = None
iid_l = "20990101-000000"
os.makedirs(os.path.join(LOG, "incidents", iid_l))
json.dump({"id": iid_l, "start": time.time() - 60, "open": True, "reasons": [
    {"kind": "pressure", "t": time.time(), "desc": "Memory pressure CRITICAL (swap 12.5 GB, disk 3 GB free) and then some more"}]},
    open(os.path.join(LOG, "incidents", iid_l, "incident.json"), "w"))
buf = io.StringIO()
with redirect_stdout(buf):
    oomph.main(["incidents"])
rows = buf.getvalue().splitlines()
k = next((i for i, x in enumerate(rows) if x.startswith(iid_l)), None)
check(rows[0].split() == ["incident", "took", "state", "kills", "headline"] and k is not None and
      rows[k][36:].startswith("Memory pressure") and "OPEN" in rows[k] and rows[k + 1].startswith(" " * 36),
      "incidents: a table with a header; a long headline continues under its column")
shutil.rmtree(os.path.join(LOG, "incidents", iid_l))
check(oomph.fit_group("docker:b81d07c2 (redis-server)", 24) == "docker:b81d07c2 (redis…)" and
      oomph.cut_middle("prometheus-config-reloader", 20) == "prometheus…-reloader" and
      oomph.cut_left("/Users/x/proj/api", 10) == "…/proj/api" and oomph.cut_end("gradle build", 6) == "gradl…",
      "cuts: a container's id stays whole, names keep head and tail, folders their end, purposes their start")
check(not wide, "every line fits 80 columns (%s)" % ("; ".join(wide) or "status, reservations, incidents, report, check"))

# MCP, in-process: the same tools on whatever measures here
names_ip = [t["name"] for t in oomph.MCP_TOOLS]
check(sorted(names_ip) == sorted(["memory_check", "reserve_memory", "release_memory", "update_reservation", "reservations",
                                  "reservation_history", "my_session", "memory_status", "wait_for_memory", "incidents",
                                  "incident"]), "MCP tool names frozen (in-process)")
oomph._sample_override = lambda: dict(fixed)
mr = oomph._mcp_call("reserve_memory", {"gb": 0.1, "purpose": "in-process", "wait_s": 0})
ml = oomph._mcp_call("reservations", {})
mf = oomph._mcp_call("release_memory", {"id": mr.get("id", "r0")})
oomph._sample_override = None
check(mr.get("status") == "granted" and any(b["id"] == mr["id"] for b in ml.get("mine", []) + ml.get("others", []))
      and mf.get("released"), "MCP in-process: reserve, list, release (%s)" % mr.get("status"))

# oomph doctor: one line per check, a fix where there is one, exit 0 / 1 / 2
buf = io.StringIO()
with redirect_stdout(buf):
    rc = oomph.main(["doctor", "--json"])
dj = json.loads(buf.getvalue())
ids = [x["id"] for x in dj["checks"]]
check(set(dj) == {"version", "machine", "ledger", "checks", "exit"} and rc == dj["exit"] and rc in (0, 1) and
      {"python", "memory", "processes", "logger", "versions", "ledger", "claude"} <= set(ids) and
      all(x["level"] in oomph.DOCTOR_LEVELS for x in dj["checks"]) and dj["ledger"]["path"] == oomph.LEDGER_DIR and
      (dj["exit"] == 1) == any(x["level"] == "warn" for x in dj["checks"]),
      "doctor --json: %s → exit %d" % (", ".join("%s %s" % (x["id"], x["level"]) for x in dj["checks"]), rc))
buf = io.StringIO()
with redirect_stdout(buf):
    rc2 = oomph.main(["doctor"])
fits("doctor", buf.getvalue())
check(rc2 == rc and buf.getvalue().splitlines()[0].startswith(oomph.BRAND + " ") and not wide,
      "doctor: the same verdict as text, in 80 columns")
planted = tempfile.mkdtemp(prefix="oomph-doctor-")
os.symlink(LD, os.path.join(planted, "linked"))
os.mkdir(os.path.join(planted, "fifo"))
os.mkfifo(os.path.join(planted, "fifo", "ledger.json"))
os.mkdir(os.path.join(planted, "private"))
os.close(os.open(os.path.join(planted, "private", "reservations.jsonl"), os.O_CREAT | os.O_WRONLY, 0o600))
os.mkdir(os.path.join(planted, "group"))
os.close(os.open(os.path.join(planted, "group", "ledger.json"), os.O_CREAT | os.O_WRONLY, 0o604))
os.chmod(os.path.join(planted, "group", "ledger.json"), 0o604)
os.mkdir(os.path.join(planted, "lock"))
os.close(os.open(os.path.join(planted, "lock", "ledger.lock"), os.O_CREAT | os.O_WRONLY, 0o600))
saved_ld = oomph.LEDGER_DIR
found = []
for name in ("linked", "fifo", "private", "group", "lock"):
    oomph.LEDGER_DIR = os.path.join(planted, name)
    r = oomph.doctor()
    found.append(next(x for x in r["checks"] if x["id"] == "ledger"))
oomph.LEDGER_DIR = saved_ld
check([x["level"] for x in found] == ["warn"] * 5 and "symbolic link" in found[0]["text"] and
      "not a regular file" in found[1]["text"] and "not readable by everyone" in found[2]["text"] and
      "not readable by everyone, so it is refused" in found[3]["text"] and "can't take the lock" in found[4]["text"]
      and all(x.get("fix") for x in found) and all(x["fix"].startswith("chmod 666 ") for x in found[2:]),
      "doctor: a ledger folder replaced by a link, a FIFO planted as ledger.json, a private reservations.jsonl, a "
      "ledger.json its group can't read, a private lock: warn, with the fix (chmod for a mode; nothing opened)")
shutil.rmtree(planted, ignore_errors=True)

# --- side-by-side installs, into a throwaway prefix (install.sh's test mode: no root, no launchd)
if MAC:  # install.sh needs macOS (BSD tools, launchd)
    inst = tempfile.mkdtemp(prefix="oomph-install-")
    pfx = os.path.join(inst, "root")
    os.mkdir(pfx)


    def flat_source(name, version, skill_note):
        """An app bundle's Resources folder, stamped with `version`."""
        d = os.path.join(inst, name)
        os.makedirs(os.path.join(d, "skills", "oomph"))
        for f in sorted(n for n in os.listdir(os.path.join(ROOT, "daemon")) if n.startswith("oomph") and
                        n.endswith(".py")) + ["oomph", "local.oomph.daemon.plist"]:   # every module, the launcher
            shutil.copy(os.path.join(ROOT, "daemon", f), d)
        for f in ("install.sh", "uninstall.sh"):
            shutil.copy(os.path.join(ROOT, f), d)
        open(os.path.join(d, "skills", "oomph", "SKILL.md"), "w").write(skill + skill_note)
        for f in ("oomphd.py", "oomph_darwin.py"):  # say where they were imported from, when asked to
            with open(os.path.join(d, f), "a") as h:
                h.write('\nif __import__("os").environ.get("OOMPH_SELFTEST_IMPORTS"):\n'
                        '    open(__import__("os").environ["OOMPH_SELFTEST_IMPORTS"], "a").write(__file__ + "\\n")\n')
        t = open(os.path.join(d, "oomph.py")).read().replace('VERSION = "dev"', 'VERSION = "%s"' % version, 1)
        open(os.path.join(d, "oomph.py"), "w").write(t)
        return d


    def sh(script, *args, umask=None):
        r = subprocess.run(["/bin/bash", script] + list(args), capture_output=True, text=True, timeout=120,
                           env=dict(os.environ, OOMPH_INSTALL_ROOT=pfx),
                           preexec_fn=None if umask is None else (lambda: os.umask(umask)))
        return r.returncode, (r.stdout + r.stderr).strip()


    lx = os.path.join(pfx, "usr", "local", "libexec")
    lib, binp = os.path.join(lx, "oomph"), os.path.join(pfx, "usr", "local", "bin", "oomph")
    os.makedirs(lib)  # the old layout: a real directory, as installed by 1.8.4 and before
    os.makedirs(os.path.dirname(binp))
    old = open(os.path.join(ROOT, "daemon", "oomph.py")).read().replace('VERSION = "dev"', 'VERSION = "1.8.4"', 1)
    open(os.path.join(lib, "oomph.py"), "w").write(old)
    os.symlink(os.path.join(lib, "oomph.py"), binp)
    A, B = flat_source("A", "1.8.5", ""), flat_source("B", "1.8.6", "\n<!-- installed with 1.8.6 -->\n")
    rc, msg = sh(os.path.join(A, "install.sh"))
    ls = lambda: sorted(x for x in os.listdir(lx) if x != "oomph_pyc")  # noqa: E731  (the prefix: CLI-A-1)
    ver = lambda: subprocess.run([binp, "version"], capture_output=True, text=True, timeout=30).stdout.strip()  # noqa: E731
    check(rc == 0 and os.readlink(lib) == "oomph-1.8.5" and ls() == ["oomph", "oomph-1.8.4", "oomph-1.8.5"] and
          ver() == "1.8.5" and os.path.realpath(binp) == os.path.join(os.path.realpath(lx), "oomph-1.8.5", "oomph") and
          os.path.isfile(os.path.join(lx, "oomph_pyc", lx.lstrip("/"), "oomph-1.8.5", "oomph_top.cpython-39.pyc")),
          "install over the old layout: the real directory moves aside, the link points at the new version (%s)"
          % (msg.splitlines()[-1:] if rc == 0 else msg[-300:]))
    rc, msg = sh(os.path.join(A, "install.sh"))
    check(rc == 0 and os.readlink(lib) == "oomph-1.8.5" and ls() == ["oomph", "oomph-1.8.4", "oomph-1.8.5"],
          "install again: the same files are reused, nothing new")
    cache = os.path.join(lx, "oomph-1.8.5", "__pycache__")
    check(any(n.startswith("oomph_top.") and n.endswith(".pyc") for n in os.listdir(cache))
          if os.path.isdir(cache) else False,
          "install compiles the modules once (oomph top and every command import instead of compiling)")
    os.makedirs(cache, exist_ok=True)  # as `sudo oomph …` may leave
    os.symlink("oomph-gone", os.path.join(lx, ".oomph.link.99999"))  # an interrupted swap's
    os.symlink("gone", os.path.join(os.path.dirname(binp), ".oomph.link.99999"))
    rc, msg = sh(os.path.join(A, "install.sh"))
    check(rc == 0 and os.readlink(lib) == "oomph-1.8.5" and ls() == ["oomph", "oomph-1.8.4", "oomph-1.8.5"] and
          os.listdir(os.path.dirname(binp)) == ["oomph"],
          "install again with a bytecode cache in the current version: still nothing new, leftover links removed (%s)" % ls())
    # a process started through the link imports from the version directory it resolved, and keeps it
    here_a = subprocess.run(["/usr/bin/python3", "-I", "-B", "-c", "import sys; sys.path.insert(0, sys.argv[1]); "
                             "import oomph; print(oomph.HERE)", lib], capture_output=True, text=True, timeout=30).stdout.strip()
    imports = os.path.join(inst, "imports")
    mcp = subprocess.Popen([binp, "mcp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                           env=dict(os.environ, OOMPH_SELFTEST_IMPORTS=imports))
    mcp.stdin.write(json.dumps(reqs[0]) + "\n")
    mcp.stdin.flush()
    init = json.loads(mcp.stdout.readline() or "{}")  # it has answered, so it has resolved where it runs from
    rc, msg = sh(os.path.join(B, "install.sh"), umask=0)     # as from a sudo that passed on a umask of 000
    loose = [os.path.relpath(os.path.join(dp, x), lx) for dp, dn, fn in os.walk(os.path.join(lx, "oomph-1.8.6"))
             for x in dn + fn if os.lstat(os.path.join(dp, x)).st_mode & 0o022]
    pyc = [x for x in os.listdir(os.path.join(lx, "oomph-1.8.6", "__pycache__"))] \
        if os.path.isdir(os.path.join(lx, "oomph-1.8.6", "__pycache__")) else []
    check(rc == 0 and pyc and not loose, "install under a umask of 000: the bytecode (%d files) and everything else in "
          "the version directory is writable by its owner alone (%s)" % (len(pyc), loose[:3]))
    st_a = os.stat(os.path.join(lx, "oomph-1.8.5"))
    check(rc == 0 and os.readlink(lib) == "oomph-1.8.6" and ver() == "1.8.6" and here_a.endswith("/oomph-1.8.5") and
          os.path.exists(os.path.join(here_a, "oomphd.py")) and time.time() - st_a.st_mtime < 120,
          "install a newer version: one rename switches; the version a running process started from stays, "
          "dated when it was replaced")
    out = mcp.communicate("\n".join(json.dumps(r) for r in (reqs[1], {
        "jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "reservations", "arguments": {}}})) + "\n",
        timeout=60)[0]
    got = {m["id"]: m for m in map(json.loads, out.strip().splitlines())}
    imported = open(imports).read().split() if os.path.exists(imports) else []
    check(init.get("result", {}).get("serverInfo", {}).get("version") == "1.8.5" and
          not got.get(3, {}).get("result", {}).get("isError", True) and imported and
          all(os.path.dirname(x) == os.path.join(os.path.realpath(lx), "oomph-1.8.5") for x in imported),
          "an MCP server started before the install still answers, as the version it started as, "
          "and imports later from its own directory (%s)" % [os.path.basename(os.path.dirname(x)) for x in imported])
    for n in ("oomph-1.8.4", "oomph-1.8.5", "oomph-1.8.6"):
        os.utime(os.path.join(lx, n), (time.time() - 8 * 86400,) * 2)
    os.utime(os.path.join(lx, "oomph-1.8.5"), (time.time() - 6 * 86400,) * 2)
    rc, msg = sh(os.path.join(B, "install.sh"))
    check(rc == 0 and ls() == ["oomph", "oomph-1.8.5", "oomph-1.8.6"],
          "versions replaced more than 7 days ago are removed, the current one never (%s)" % ls())
    home = os.path.join(inst, "home")
    os.mkdir(home)
    r = subprocess.run([binp, "setup-claude"], capture_output=True, text=True, timeout=60,
                       env=dict(os.environ, HOME=home, PATH="/usr/bin:/bin"))
    got = os.path.join(home, ".claude", "skills", "oomph", "SKILL.md")
    check(r.returncode == 0 and os.path.exists(got) and open(got).read().endswith("<!-- installed with 1.8.6 -->\n"),
          "setup-claude installs the SKILL.md installed with this oomph, not main's")
    rc, msg = sh(os.path.join(B, "uninstall.sh"), "--purge")
    left = [os.path.join(dp, f) for dp, dn, fn in os.walk(pfx) for f in fn + [x for x in dn if os.path.islink(os.path.join(dp, x))]]
    check(rc == 0 and not left and not os.path.lexists(lib) and ls() == [], "uninstall removes every version and both links (%s)" % left)
    shutil.rmtree(inst, ignore_errors=True)
    shutil.rmtree(cfgd, ignore_errors=True)
else:
    print("skip  install.sh needs macOS (BSD tools, launchd)")

# --- AI report harness against a local mock of the Claude, OpenAI and Ollama APIs
import http.server  # noqa: E402
import threading  # noqa: E402
sys.path.insert(0, os.path.join(ROOT, "daemon"))
import oomph_ai  # noqa: E402
seen = []
REPORT_MD = "## Verdict\nAll fine.\n## Timeline\n- 10:00 **quiet**\n## Evidence\n| a | b |\n|---|---|\n| 1 | 2 |"


class Mock(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def reply(self, obj):
        b = json.dumps(obj).encode()
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        seen.append((self.path, dict(self.headers), None))
        if self.headers.get("x-api-key") == "sk-bad" or self.headers.get("authorization") == "Bearer sk-bad":
            b = json.dumps({"error": {"type": "authentication_error", "message": "invalid x-api-key"}}).encode()
            self.send_response(401)
            self.send_header("content-length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)
        elif "/models/" in self.path:
            self.reply({"id": self.path.rsplit("/", 1)[1], "type": "model"})
        else:
            self.reply({"models": [{"name": "mock-model"}]})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["content-length"])))
        seen.append((self.path, dict(self.headers), body))
        if self.path == "/v1/messages":
            first = len(body["messages"]) == 1
            self.reply({"stop_reason": "tool_use" if first else "end_turn", "content":
                        [{"type": "thinking", "thinking": "", "signature": "x"},
                         {"type": "tool_use", "id": "t1", "name": "overview", "input": {"since": "-1h"}}] if first
                        else [{"type": "text", "text": REPORT_MD}]})
        elif self.path == "/v1/responses":
            first = "previous_response_id" not in body
            self.reply({"id": "r1" if first else "r2", "output":
                        [{"type": "function_call", "call_id": "c1", "name": "timeline", "arguments": '{"step_minutes": 30}'}]
                        if first else [{"type": "message", "content": [{"type": "output_text", "text": REPORT_MD}]}]})
        else:  # /api/chat
            first = len(body["messages"]) == 2
            self.reply({"message": {"role": "assistant", "content": "" if first else REPORT_MD, "tool_calls":
                        [{"function": {"name": "events", "arguments": {"kind": "stall"}}}] if first else []}})


srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Mock)
threading.Thread(target=srv.serve_forever, daemon=True).start()
base = "http://127.0.0.1:%d" % srv.server_address[1]
for pk, url in (("claude", base), ("openai", base + "/v1"), ("ollama", base)):
    seen.clear()
    out = os.path.join(LOG, "ai-%s.html" % pk)
    buf = io.StringIO()
    os.environ["OOMPH_AI_TOKEN"] = "sk-test"
    with redirect_stdout(buf):
        rc = oomph_ai.cmd_ai_report(["--provider", pk, "--base-url", url, "--last", "1h", "-o", out])
    lines = [json.loads(x) for x in buf.getvalue().splitlines() if x.startswith("{")]
    page = open(out).read() if os.path.exists(out) else ""
    check(rc == 0 and lines[-1].get("done") and "AI analysis" in page and "<table>" in page and sum(b is not None for _, _, b in seen) == 2,
          "AI report via mock %s: %d requests, %d progress lines, tool %s" % (
              pk, len(seen), sum("progress" in x for x in lines), lines[-1].get("tool_calls") if lines else "?"))
for pk, url, tok, model, want in (("claude", base, "sk-test", "claude-opus-5-5", 0), ("claude", base, "sk-bad", None, 3),
                                   ("openai", base + "/v1", "sk-test", None, 0), ("ollama", base, "", "mock-model", 0),
                                   ("ollama", base, "", "nope", 3)):
    seen.clear()
    os.environ["OOMPH_AI_TOKEN"] = tok
    buf = io.StringIO()
    with redirect_stdout(buf):
        rc = oomph_ai.cmd_ai_check(["--provider", pk, "--base-url", url] + (["--model", model] if model else []))
    last = json.loads(buf.getvalue().splitlines()[-1])
    check(rc == want and (last.get("ok") if want == 0 else last.get("error")) and len(seen) == 1,
          "ai-check %s %s: %s" % (pk, "accepts" if want == 0 else "rejects", last.get("model") or last.get("error")))
os.environ["OOMPH_AI_TOKEN"] = "sk-test"
claude_req = None
seen.clear()
with redirect_stdout(io.StringIO()):
    oomph_ai.cmd_ai_report(["--provider", "claude", "--base-url", base, "--last", "1h", "-o", os.path.join(LOG, "x.html")])
h, b2 = {k.lower(): v for k, v in seen[1][1].items()}, seen[1][2]
check(h.get("anthropic-version") == "2026-10-21" and h.get("x-api-key") == "sk-test"
      and b2["messages"][1]["content"][0]["type"] == "thinking" and b2["messages"][2]["content"][0]["type"] == "tool_result"
      and b2["output_config"]["effort"] == "high", "Claude request: headers, thinking passed back, tool_result")
os.environ.pop("OOMPH_AI_TOKEN")
srv.shutdown()

# --- upgrades: check / changelog / build against a throwaway repository with tagged releases
if MAC:  # upgrades need macOS (xcrun git, the app build)
    import oomph_upgrade  # noqa: E402
    up = tempfile.mkdtemp(prefix="oomph-upgrade-")
    repo = os.path.join(up, "repo")
    os.makedirs(repo)
    g = lambda *a: subprocess.run(["git", "-C", repo] + list(a), capture_output=True, text=True,  # noqa: E731
                                  env=dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t",
                                           GIT_COMMITTER_EMAIL="t@t")).stdout.strip()
    g("init", "-q", "-b", "main")
    # a stand-in for build-app.sh: an app whose executable is a script that answers --version --json with the
    # commit it was built from (or what `says` names), signed ad hoc, with the upgrade contract line `contract`
    fake_build = """#!/bin/bash
%s
set -e
echo "==> Compiling"
A="$1/oomph.app/Contents"
mkdir -p "$A/MacOS"
c=$(git rev-parse HEAD)
cat > "$A/MacOS/oomph" <<EOF
#!/bin/sh
echo '{"commit": "%s"}'
EOF
chmod 755 "$A/MacOS/oomph"
/usr/bin/plutil -create xml1 "$A/Info.plist"
/usr/bin/plutil -replace CFBundleIdentifier -string test.oomph.selftest "$A/Info.plist"
/usr/bin/plutil -replace CFBundleExecutable -string oomph "$A/Info.plist"
/usr/bin/plutil -replace OOMPHCommit -string "$c" "$A/Info.plist"
/usr/bin/codesign --force --sign - "$1/oomph.app" >/dev/null
echo "==> Built"
"""

    def put_build(msg, contract="OOMPH_UPGRADE_CONTRACT=1", says="$c", tag=None):
        open(os.path.join(repo, "build-app.sh"), "w").write(fake_build % (contract, says))
        g("add", "-A"); g("commit", "-q", "-m", msg)
        if tag:
            g("tag", tag)
        return g("rev-parse", "HEAD")

    c1 = put_build("First release", tag="v1.0.0")
    # a release (v1.1.0), then a docs commit straight onto main: never offered, never built (1.16.5)
    open(os.path.join(repo, "f1"), "w").write("1")
    g("add", "-A"); g("commit", "-q", "-m", "Change 1", "-m", "- detail **1**\n\nCo-Authored-By: x"); g("tag", "v1.1.0")
    c2 = g("rev-parse", "HEAD")
    open(os.path.join(repo, "README.md"), "w").write("docs")
    g("add", "-A"); g("commit", "-q", "-m", "docs: a README")
    c3 = g("rev-parse", "HEAD")
    os.environ.update(OOMPH_REPO=repo, OOMPH_UPGRADE_DIR=os.path.join(up, "support"))
    import importlib  # noqa: E402
    importlib.reload(oomph_upgrade)
    U = oomph_upgrade
    check([oomph.version_of_describe(d) for d in ("v1.5.0", "v1.5.0-3-gabc1234-dirty", "abc1234", "")] ==
          ["1.5.0", "1.5.0-3-gabc1234-dirty", "0.0.0-gabc1234", "0.0.0-nogit"] and
          os.path.exists(os.path.join(ROOT, ".git")) and oomph._checkout_version()[0] != "0.0.0-nogit",
          "version: one rule from git describe (tools/version.sh's), and a checkout whose .git is a file (a worktree) "
          "is a checkout (AI-UPGRADE-5)")
    check(U.parse_version("1.5.0-3-gabc1234-dirty") == (1, 5, 0, 3) and
          U.parse_version("2.0.0") > U.parse_version("1.9.9-12-gabc"), "upgrade: version ordering")
    check(U.BASE == os.path.join(up, "support") and
          'or os.path.join(oomph.STATE_DIR, "upgrade.noindex")' in open(U.__file__).read(),
          "upgrade: its folder is upgrade.noindex in the state folder (Spotlight stays out), OOMPH_UPGRADE_DIR moves it")
    saved = (oomph.VERSION, oomph.COMMIT)
    oomph.VERSION, oomph.COMMIT = "1.0.0", c1
    r = U.check()
    check(r["newer"] and r["behind"] == 1 and r["available"] == "1.1.0" and r["commit"] == c2,
          "upgrade check: 1 release behind, the newest tag on main offered and not the docs commit after it "
          "(%s at %s)" % (r["available"], r["commit"][:7]))
    lg = U.log()
    check([(e["version"], e["status"]) for e in lg] == [("1.1.0", "new"), ("1.0.0", "installed")]
          and "Co-Authored-By" not in lg[0]["body"] and "detail" in lg[0]["body"],
          "upgrade log: the releases alone, newest first, statuses, versions, trailers dropped (%s)"
          % [(e["version"], e["status"]) for e in lg])
    oomph.VERSION, oomph.COMMIT = r["available"], r["commit"]
    check(not U.check()["newer"], "upgrade check: up to date at the newest release")
    oomph.VERSION, oomph.COMMIT = "1.1.0-1-g" + c3[:7], c3   # built from main's docs commit: ahead of the release
    check(not U.check()["newer"], "upgrade check: a build of a docs commit after the release is up to date")
    oomph.VERSION, oomph.COMMIT = "0.9.0", "f" * 40  # a build whose commit main no longer has
    check(U.check()["newer"], "upgrade check: falls back to comparing versions after a rewrite")

    def build_msgs():
        buf = io.StringIO()
        err = None
        with redirect_stdout(buf):
            try:
                res = U.build(os.path.join(up, "staging"))
            except U.UpgradeError as e:
                res, err = None, e
        return res, err, [json.loads(x) for x in buf.getvalue().splitlines()]

    res, err, msgs = build_msgs()
    app, v = res or (None, None)
    check(err is None and os.path.isdir(app) and v == "1.1.0" and any(m.get("progress") == "Compiling" for m in msgs)
          and any(m.get("progress") == "Checking the new build" for m in msgs)
          and any(m.get("commit") == c2 for m in msgs),
          "upgrade build: builds the newest release (%s, not main's docs commit after it), runs build-app.sh into "
          "staging, streams its steps, checks the app against the release's commit (%s)" % (v, err))

    def refused(msg, want, **kw):
        put_build(msg, tag="v1.%d.0" % (2 + refused.n), **kw)
        refused.n += 1
        _, e, _ = build_msgs()
        return e is not None and want in str(e), e
    refused.n = 0
    ok, e = refused("A build script without the contract", "by hand", contract="")
    check(ok, "upgrade build: a build-app.sh without the upgrade contract is refused, never run (%s)" % e)
    ok, e = refused("A build script for a newer upgrader", "newer upgrader", contract="OOMPH_UPGRADE_CONTRACT=2")
    check(ok, "upgrade build: a newer contract is refused (%s)" % e)
    ok, e = refused("A build that starts as another commit", "doesn't start properly", says="0" * 40)
    check(ok, "upgrade build: the staged app's --version must report the release's commit (%s)" % e)
    ok, e = refused("A build that doesn't answer", "--version within 10 s", says="\"}'; sleep 30; echo '{\"")
    check(ok, "upgrade build: a staged app that hangs on --version is refused within 10 s (%s)" % e)

    # up to 1.16.6 the folders lay beside the app's other state: they move into upgrade.noindex once
    old = os.path.join(up, "oldstate")
    os.makedirs(os.path.join(old, "src", ".git"))
    os.makedirs(os.path.join(old, "staging", "oomph.app", "Contents"))
    os.makedirs(os.path.join(old, "previous.app", "Contents"))
    new = os.path.join(old, "upgrade.noindex")
    moved = U.migrate(old, new)
    check(sorted(moved) == [os.path.join(new, "previous", "oomph.app"), os.path.join(new, "src")] and
          os.path.isdir(os.path.join(new, "src", ".git")) and not os.path.exists(os.path.join(old, "staging")) and
          not os.path.exists(os.path.join(old, "previous.app")) and U.migrate(old, new) == [],
          "upgrade: the old src, staging and previous.app move into upgrade.noindex, once")

    # `upgrade install --wait` follows the app's upgrade.json for its own request
    import threading  # noqa: E402
    real = (U.app_running, U._post)
    U.app_running, U._post = (lambda: []), (lambda name: None)
    with redirect_stderr(io.StringIO()):
        check(U.install() == 1 and not os.path.exists(U.REQUEST), "upgrade install: refused while the app isn't running")
    U.app_running = lambda: [1]

    def fake_app():
        req = {}
        for _ in range(100):
            req = U._read_json(U.REQUEST)
            if req.get("id"):
                break
            time.sleep(0.05)
        for st in ({"state": "building", "progress": "Compiling"}, {"state": "launching", "to": "1.0.1"},
                   {"state": "launched", "to": "1.0.1"}):
            U._write_json(U.STATUS, dict(st, request=req.get("id")))
            time.sleep(0.6)
    U._write_json(U.STATUS, {"state": "launched", "request": "someone-else"})
    th = threading.Thread(target=fake_app)
    th.start()
    buf = io.StringIO()
    with redirect_stdout(buf):
        rc = U.install(wait=True, timeout=30)
    th.join()
    check(rc == 0 and buf.getvalue().splitlines() == ["building: Compiling", "starting the new version (1.0.1)",
                                                      "the new version is running (1.0.1)"],
          "upgrade install --wait: follows its own request to the end (%r)" % buf.getvalue())
    err = io.StringIO()
    with redirect_stderr(err), redirect_stdout(io.StringIO()):
        rc = U.install(wait=True, ack_timeout=1)
    check(rc == 1 and "didn't pick up" in err.getvalue(), "upgrade install --wait: says so when the app doesn't pick it up")
    U.app_running, U._post = real
    # the notification itself reaches an app (a tiny observer, under a name of its own)
    obs = os.path.join(up, "observer")
    open(obs + ".swift", "w").write(
        'import Foundation\nDistributedNotificationCenter.default().addObserver(forName: Notification.Name('
        '"test.oomph.selftest.note"), object: nil, queue: .main) { _ in print("heard"); exit(0) }\n'
        'print("ready"); fflush(stdout)\n'
        'DispatchQueue.main.asyncAfter(deadline: .now() + 10) { exit(1) }\nRunLoop.main.run()\n')
    if subprocess.run(["/usr/bin/xcrun", "swiftc", "-o", obs, obs + ".swift"], capture_output=True).returncode == 0:
        o = subprocess.Popen([obs], stdout=subprocess.PIPE, text=True)
        o.stdout.readline()
        time.sleep(0.3)
        U._post("test.oomph.selftest.note")
        try:
            heard = o.communicate(timeout=12)[0].strip() == "heard"
        except subprocess.TimeoutExpired:
            o.kill()
            heard = False
        check(heard, "upgrade install: its distributed notification reaches an app")
    else:
        print("skip  the notification check needs swiftc")
    oomph.VERSION, oomph.COMMIT = saved
    for k in ("OOMPH_REPO", "OOMPH_UPGRADE_DIR"):
        os.environ.pop(k)
else:
    print("skip  upgrades need macOS (xcrun git, the app build)")

# build-app.sh keeps its contract (AI-UPGRADE-1): every released app's upgrade runs main's script, so the real one
# runs here, with a stand-in compiler and signer (seconds, no app built), OOMPH_NO_KILL=1 and a pkill that fails
# loudly, and the bundle is checked as installUpgrade and the bundled CLI need it
if MAC:
    bd = tempfile.mkdtemp(prefix="oomph-buildapp-")
    stub = os.path.join(bd, "bin")
    os.makedirs(stub)
    for name, body in (("swiftc", 'while [ $# -gt 0 ]; do [ "$1" = -o ] && { shift; touch "$1"; }; shift; done\n'),
                       ("codesign", 'echo "$*" >> "$(dirname "$0")/codesign.args"\n'),
                       ("pkill", 'echo "pkill called despite OOMPH_NO_KILL" >&2; exit 99\n')):
        with open(os.path.join(stub, name), "w") as f:
            f.write("#!/bin/bash\n" + body)
        os.chmod(os.path.join(stub, name), 0o755)
    rb = subprocess.run(["/bin/bash", os.path.join(ROOT, "build-app.sh"), os.path.join(bd, "dest")], cwd=ROOT,
                        capture_output=True, text=True, timeout=120,
                        env=dict(os.environ, OOMPH_NO_KILL="1", SWIFTC=os.path.join(stub, "swiftc"),
                                 CODESIGN=os.path.join(stub, "codesign"), PATH=stub + ":" + os.environ.get("PATH", "")))
    appd = os.path.join(bd, "dest", "oomph.app", "Contents")
    steps = [x[4:] for x in rb.stdout.splitlines() if x.startswith("==> ")]
    try:
        plist = subprocess.run(["/usr/bin/plutil", "-convert", "json", "-o", "-", os.path.join(appd, "Info.plist")],
                               capture_output=True, text=True).stdout
        info = json.loads(plist or "{}")
    except ValueError:
        info = {}
    want_v = subprocess.run([os.path.join(ROOT, "tools", "version.sh")], capture_output=True, text=True).stdout.strip()
    stamped = re.search(r'(?m)^VERSION = "([^"]*)"', open(os.path.join(appd, "Resources", "oomph.py")).read()) \
        if os.path.isfile(os.path.join(appd, "Resources", "oomph.py")) else None
    shipped = sorted(n for n in os.listdir(os.path.join(appd, "Resources")) if n.endswith(".py")) \
        if os.path.isdir(os.path.join(appd, "Resources")) else []
    check(rb.returncode == 0 and "pkill called" not in rb.stderr and steps[:1] == ["Compiling oomph %s" % want_v] and
          steps[-1:] == ["Built %s" % os.path.join(bd, "dest", "oomph.app")] and
          os.path.isfile(os.path.join(appd, "MacOS", "oomph")) and
          info.get("CFBundleShortVersionString") == want_v and len(info.get("OOMPHCommit") or "") == 40 and
          stamped is not None and stamped.group(1) == want_v and
          shipped == sorted(n for n in os.listdir(os.path.join(ROOT, "daemon")) if n.startswith("oomph") and
                            n.endswith(".py")) and
          os.path.isfile(os.path.join(appd, "Resources", "skills", "oomph", "SKILL.md")) and
          ('VERSION = "%s"' % want_v) in open(os.path.join(appd, "Resources", "oomph")).read() and
          os.path.isfile(os.path.join(appd, "Resources", "__pycache__", "oomph.%s.pyc" % subprocess.run(
              ["/usr/bin/python3", "-c", "import sys; print(sys.implementation.cache_tag)"], capture_output=True,
              text=True).stdout.strip()))
          and
          all(os.path.isfile(os.path.join(appd, "Resources", n)) for n in ("install.sh", "uninstall.sh",
                                                                           "local.oomph.daemon.plist")),
          "build-app.sh keeps its contract: DEST/oomph.app, \"==> \" steps, no pkill under OOMPH_NO_KILL, the version "
          "in Info.plist and oomph.py, every module and the skill (%s; %s)" % (steps, rb.stderr[-200:].strip()))
    # what OOMPH_UPGRADE_CONTRACT=1 promises the upgraders from 1.16.7 on (oomph_upgrade.CONTRACT): the line itself,
    # OOMPHCommit, CODESIGN_IDENTITY honoured; the app's --version and --watchdog are the Swift side's (Upgrade.swift)
    signed = open(os.path.join(stub, "codesign.args")).read().splitlines() \
        if os.path.isfile(os.path.join(stub, "codesign.args")) else []
    rb2 = subprocess.run(["/bin/bash", os.path.join(ROOT, "build-app.sh"), os.path.join(bd, "dest2")], cwd=ROOT,
                         capture_output=True, text=True, timeout=120,
                         env=dict(os.environ, OOMPH_NO_KILL="1", SWIFTC=os.path.join(stub, "swiftc"),
                                  CODESIGN=os.path.join(stub, "codesign"), CODESIGN_IDENTITY="ABCDEF0123",
                                  PATH=stub + ":" + os.environ.get("PATH", "")))
    signed2 = open(os.path.join(stub, "codesign.args")).read().splitlines()[len(signed):] \
        if os.path.isfile(os.path.join(stub, "codesign.args")) else []
    count = subprocess.run([os.path.join(ROOT, "tools", "version.sh"), "--count"], capture_output=True,
                           text=True).stdout.strip()
    import oomph_upgrade  # noqa: E402
    swift = "".join(open(os.path.join(ROOT, "app", f)).read() for f in ("oomph.swift", "Upgrade.swift"))
    check(oomph_upgrade.contract(os.path.join(ROOT, "build-app.sh")) == oomph_upgrade.CONTRACT == 1 and
          info.get("OOMPHUpgradeContract") == 1 and info.get("CFBundleVersion") == count and count.isdigit() and
          signed == ["--force --sign - %s" % os.path.join(bd, "dest", "oomph.app")] and "Signing (ad hoc)" in steps and
          rb2.returncode == 0 and signed2 == ["--force --timestamp=none --sign ABCDEF0123 %s"
                                              % os.path.join(bd, "dest2", "oomph.app")] and
          "==> Signing with ABCDEF0123" in rb2.stdout and
          'if args.contains("--version") { printVersion(json: args.contains("--json")) }' in swift and
          swift.index("printVersion(json:") < swift.index("for other in NSRunningApplication.runningApplications") and
          "other.processIdentifier != watchdog" in swift and '"launched", ["pid": me' in swift,
          "build-app.sh keeps upgrade contract 1: the line, OOMPHUpgradeContract, CFBundleVersion the first-parent "
          "count (%s), ad hoc by default and CODESIGN_IDENTITY honoured; the app answers --version before the instance "
          "cleanup, spares --watchdog's pid and reports launched (%s; %s)" % (count, signed, signed2))
    shutil.rmtree(bd, ignore_errors=True)

# --- M1 (1.9.1): CPU, GPU, I/O and disks in the samples; status, check, resources, ps, volumes (roadmap 02 §4, §5, §7)
FIX = os.path.join(ROOT, "tools", "fixtures")


class StubPlat:
    """A backend whose readings the test sets: uptime, ticks, the pid list."""
    OS = "macos"

    def __init__(self):
        self.up, self.ticks, self.pids = 1000.0, None, None

    def uptime_s(self):
        return self.up

    def cpu_ticks(self):
        return self.ticks

    def cpu_topology(self):
        return {"n": 4, "p": 2, "e": 2, "e_ids": [0, 1]}

    def thermal_level(self):
        return 0

    def list_pids(self):
        return self.pids


def ptab(*rows):
    """A process table: (pid, ppid, start, cpu_s, child_s[, wr])."""
    return {r[0]: {"pid": r[0], "ppid": r[1], "uid": 501, "name": "p%d" % r[0], "start": r[2], "fp": 0, "rss": 0, "path": "",
                   "cpu_s": float(r[3]), "child_s": float(r[4]), "rd": 0, "wr": r[5] if len(r) > 5 else 0} for r in rows}


def meter_run(steps):
    """Readings one second apart: each step (process table, raw pids or None). Returns the per-pid CPU of each."""
    sp, m, out = StubPlat(), None, []
    m = oomphd.Meter(sp)
    for procs, raw in steps:
        sp.up += 1.0
        sp.pids = raw
        out.append({pid: round(x["cpu"], 3) for pid, x in m.read(procs)[1].items()})
    return out


old_t = int(time.time()) - 3600
# a child busy for 2 s, seen alive twice, then reaped at once with 0.5 s more: the parent reads 0.5, not 2.5
r = meter_run([(ptab((10, 1, old_t, 0, 0), (11, 10, old_t, 0, 0)), None),
               (ptab((10, 1, old_t, 0, 0), (11, 10, old_t, 1.0, 0)), None),
               (ptab((10, 1, old_t, 0, 0), (11, 10, old_t, 2.0, 0)), None),
               (ptab((10, 1, old_t, 0, 2.5)), None)])
check(r[3].get(10) == 0.5 and r[1].get(11) == 1.0 and max(x.get(10, 0) for x in r) <= 1.3,
      "cpu: a reaped child's time is counted once: the parent reads 0.5 cores after it, not 2.5 (%s)" % r[3])
# the zombie case (A.25): the child exits after 3 s, stays unreaped for three readings, then is reaped
zt = [(ptab((10, 1, old_t, 0, 0), (11, 10, old_t, 0, 0)), [10, 11]),
      (ptab((10, 1, old_t, 0, 0), (11, 10, old_t, 1.0, 0)), [10, 11]),
      (ptab((10, 1, old_t, 0, 0), (11, 10, old_t, 2.0, 0)), [10, 11]),
      (ptab((10, 1, old_t, 0, 0)), [10, 11]), (ptab((10, 1, old_t, 0, 0)), [10, 11]), (ptab((10, 1, old_t, 0, 0)), [10, 11]),
      (ptab((10, 1, old_t, 0, 3.0)), [10])]
r = meter_run(zt)
total = sum(x.get(10, 0) + x.get(11, 0) for x in r)
check(max(x.get(10, 0) for x in r) <= 1.3 and abs(total - 3.0) < 0.01,
      "cpu: a child reaped three readings after it exited: no spike in the parent, its 3 s counted once (%.2f)" % total)
# six short children no reading saw: their time is found in the parent
r = meter_run([(ptab((10, 1, old_t, 0, 0)), None), (ptab((10, 1, old_t, 0.1, 3.0)), None)])
check(r[1].get(10) == 3.1, "cpu: six short children nobody saw leave their 3 s in the parent (%s)" % r[1])
# launchd reaps every orphan: its child time is ignored; nothing reads above the core count
r = meter_run([(ptab((1, 0, old_t, 0, 0), (12, 1, old_t, 0, 0)), None), (ptab((1, 0, old_t, 0.2, 50.0), (12, 1, old_t, 9.0, 0)), None)])
check(r[1].get(1) == 0.2 and r[1].get(12) == 4.0, "cpu: launchd's reaped time is ignored; 9 s in a second reads as the "
      "4 cores there are (%s)" % r[1])
# the clamp: the per-process sum never exceeds what the machine was busy, plus half a core
sp = StubPlat()
m = oomphd.Meter(sp)
sp.ticks = [[0, 0, 100, 0]] * 4
m.read(ptab((20, 1, old_t, 0, 0), (21, 1, old_t, 0, 0)))
sp.up += 1.0
sp.ticks = [[25, 0, 175, 0]] * 4  # each core a quarter busy: one core in all
blocks, use = m.read(ptab((20, 1, old_t, 2.0, 0), (21, 1, old_t, 2.0, 0)))
check(abs(blocks["cpu"]["busy"] - 1.0) < 1e-6 and abs(sum(x["cpu"] for x in use.values()) - 1.5) < 1e-6 and m.scaled > 1,
      "cpu: 4 cores of processes on a machine 1 core busy are scaled to 1.5, and that is reported (%.2f)"
      % sum(x["cpu"] for x in use.values()))
check(blocks["cpu"]["user"] + blocks["cpu"]["sys"] == blocks["cpu"]["busy"] and blocks["cpu"]["e_busy"] == 0.5 and
      blocks["cpu"]["p_busy"] == 0.5, "cpu: busy = user + sys, split by cluster (%s)" % blocks["cpu"])
sp.up += 1.0
sp.ticks = [[25 + (1 << 32) - 10, 0, 175 + 10, 0]] * 4  # a 32-bit counter wrapped
blocks, _ = m.read(ptab((20, 1, old_t, 2.0, 0)))
check(blocks["cpu"]["busy"] <= 4 and blocks["cpu"]["busy"] >= 0, "cpu: a wrapped 32-bit tick counter (%s)" % blocks["cpu"]["busy"])
blocks, _ = m.read(ptab((20, 1, old_t, 2.0, 0)), gap=True)
check("busy" not in blocks["cpu"] and "io" not in blocks and blocks["cpu"]["n"] == 4,
      "cpu: no rates in the first reading after a gap, the core count stays")
# the GPU from the registry: rung 2 (clients) after a first reading of rung 3, hostile creator strings, no clients
greg = {n: P.parse_gpu_registry(open(os.path.join(FIX, "ioreg", n + ".plist"), "rb").read()) if MAC else None
        for n in ("accelerator", "hostile", "noclients")}
if MAC:
    acc = greg["accelerator"][0]
    check(acc["name"] == "Apple M3 Max" and acc["now"] == 38 and acc["clients"][4294971540] == (413, 125000000000) and
          acc["usage"], "gpu: the registry's property list: model, utilization, memory, GPU time per client")
    hos = greg["hostile"][0]["clients"]
    check(hos == {4294972000: (4242, 5000000), 4294972002: (77, 2500)},
          "gpu: a hostile creator string gives its pid and the real time, nothing else (%s)" % hos)
    check(greg["noclients"][0]["clients"] == {} and not greg["noclients"][0]["usage"], "gpu: a device without clients")
    sp = StubPlat()
    seq = [greg["accelerator"]]
    nxt = json.loads(json.dumps(greg["accelerator"], default=list))
    nxt[0]["clients"] = {int(k): tuple(v) for k, v in nxt[0]["clients"].items()}
    nxt[0]["clients"][4294971540] = (413, 125000000000 + 300000000)    # 0.3 s of GPU time in one second
    nxt[0]["clients"][4294971800] = (900, 100000000)                    # a new client, 0.1 s
    del nxt[0]["clients"][4294971700]                                   # a client that closed
    seq.append(nxt)
    sp.gpu_registry = lambda: seq.pop(0)
    sp.gpu_mem_limit_gb = lambda ram: (27.0, True)
    m = oomphd.Meter(sp)
    b0, _ = m.read({}, ram_gb=36)
    sp.up += 1.0
    b1, u1 = m.read({}, ram_gb=36)
    g0, g1 = b0["gpu"][0], b1["gpu"][0]
    check(g0["src"] == "ioreg" and g0["util"] == 38.0 and "active" not in g0 and g1["src"] == "clients" and
          g1["util"] == 40.0 and abs(u1[413]["gpu"] - 30.0) < 1e-6 and abs(u1[900]["gpu"] - 10.0) < 1e-6 and
          g1["mem_limit_gb"] == 27.0 and g1["mem_limit_est"] and g1["mem_gb"] == 0.92,
          "gpu: first the driver's instantaneous figure (ioreg), then busy time from the clients' GPU time (%s, %s)"
          % (g0.get("util"), g1.get("util")))
    sp.gpu_registry = lambda: None
    check("gpu" not in m.read({})[0], "gpu: a registry that cannot be read costs the block, nothing else")
    # LOGGER-11: while the clients say the GPU idles, the registry is read at most once a minute, its block held
    sp, regs = StubPlat(), []
    idle_reg = json.loads(json.dumps(greg["accelerator"], default=list))
    idle_reg[0]["clients"] = {int(k): tuple(v) for k, v in idle_reg[0]["clients"].items()}
    sp.gpu_registry = lambda: regs.append(1) or [dict(idle_reg[0], clients=dict(idle_reg[0]["clients"]))]
    m = oomphd.Meter(sp)
    utils = []
    for _ in range(9):
        g = (m.read({}, ram_gb=36)[0].get("gpu") or [{}])[0]
        utils.append((g.get("src"), g.get("util")))
        sp.up += 10.0
    check(len(regs) == 3 and utils[1] == ("clients", 0.0) and utils[2] == utils[1],
          "gpu: an idle GPU's registry is read twice to know it idles, then once a minute, its block held between "
          "(%d reads in 9 samples 10 s apart: %s)" % (len(regs), utils[:3]))
    # the safety net: the clients' figure 30 points from the driver's for five minutes, and the device reads rung 3
    sp, n_calls = StubPlat(), [0]

    def drift():
        n_calls[0] += 1
        d = json.loads(json.dumps(greg["noclients"], default=list))
        d[0].update(now=0, usage=True, clients={1: (413, n_calls[0] * 3 * 10 ** 9)})  # 30 % of each 10 s
        return d
    sp.gpu_registry = drift
    m = oomphd.Meter(sp)
    srcs = []
    for _ in range(40):
        g = m.read({})[0]["gpu"][0]
        srcs.append(g.get("src"))
        sp.up += 10.0
    errs = [e for w, e in m.errors if w == "gpu"]
    check(srcs[1] == "clients" and srcs[30] == "clients" and srcs[32:] == ["ioreg"] * 8 and len(errs) == 1,
          "gpu: the clients' figure 30 points from the driver's for five minutes: that device reads the driver's "
          "figure from then on, said once (%s)" % "".join(x[0] for x in srcs))
    # what the system hands the root logger is read with a cap and a deadline
    t0 = time.time()
    big = P.run_capped([sys.executable, "-I", "-c", "import sys; sys.stdout.write('x' * 20000000)"], 8 << 20, 5)
    slow = P.run_capped(["/bin/sleep", "30"], 1 << 20, 1)
    check(big is None and slow is None and time.time() - t0 < 8,
          "a command that prints 20 MB or never ends costs its reading within the deadline (%.1f s)" % (time.time() - t0))
    why_x = []
    part = P.run_capped(["/bin/sh", "-c", "echo partial; exit 3"], 1 << 20, 5, why_x, strict=True)
    check(part is None and why_x == ["exit 3"] and P.run_capped(["/bin/sh", "-c", "echo ok; exit 3"], 1 << 20, 5)
          == b"ok\n", "strict (nettop): a command that exits non-zero after printing part of its output is no answer "
          "(%s); others keep what they printed" % why_x)
else:
    print("skip  the registry parser and the bounded reads are the Mac backend's")

# --- M2 (1.9.3): the GPU at full speed, from the IOReport helper as nobody; opt-in (roadmap 02 §4.2, §10.6)
A4 = [0.0, 338.0, 618.0, 796.0, 832.0, 924.0, 952.0, 1056.0, 1064.0, 1182.0, 1182.0, 1312.0, 1242.0, 1380.0]  # 02 A.4
U = 72000  # residency units of one part in a thousand of 3 s at 24 MHz


def gpuph(**res):
    """GPUPH's 16 states (OFF, P1 … P15) with residencies in thousandths of the interval."""
    return [[n, res.get(n, 0) * U] for n in ["OFF"] + ["P%d" % i for i in range(1, 16)]]


A15 = gpuph(OFF=501, P1=427, P2=30, P3=26, P5=16)  # the desktop of 02 A.3
DT = 1000 * U
util, active = oomphd.full_speed(A15, A4, DT)
check(abs(util - 14.37) < 0.01 and abs(active - 49.9) < 1e-9,
      "full speed: the residencies of A.3 weighed with the table of A.4 give the hand-computed 14.4 %% (busy %.1f %%; %.2f)"
      % (active, util))
lower_last = A4[:12] + [1380.0, 1242.0]
check(abs(oomphd.full_speed(gpuph(P1=1000), lower_last, DT)[0] - 338 / 1380 * 100) < 1e-9 and
      oomphd.full_speed(gpuph(OFF=1000), A4, DT) == (0.0, 0.0),
      "full speed: the table's maximum is full speed, not its last entry (it is not monotonic); an idle GPU reads 0")
for what, args in (("residency in P14, which has no frequency", (gpuph(OFF=900, P14=100), A4, DT)),
                   ("a renamed state", ([["OFF", 500 * U]] + [["GPU%d" % i, 0] for i in range(1, 15)] + [["P15", 500 * U]], A4, DT)),
                   ("a table of one frequency", (A15, [0.0, 338.0], DT)),
                   ("residencies that add up to half the interval", (A15, A4, 2 * DT)),
                   ("a negative residency", (gpuph(OFF=1001, P1=-1), A4, DT)),
                   ("a state with residency at 0 MHz", (gpuph(OFF=500, P2=500), [0.0, 338.0, 0.0, 796.0], DT)),
                   ("states that are not a list of pairs", ([["OFF", 1.5]], A4, DT)),
                   ("a table that is not one", (A15, ["338"] * 14, DT)),
                   ("a residency of 2^64", (gpuph(OFF=1000)[:1] + [["P1", 2 ** 64]], A4, DT)),
                   ("an interval of 2^64", (A15, A4, 2 ** 64))):
    r = oomphd.full_speed(*args)
    check(r[0] is None and isinstance(r[1], str), "full speed: %s falls back to busy time (%s)" % (what, r[1]))

# opt-in: off unless the root-owned config or OOMPH_IOREPORT says so; OOMPH_NO_IOREPORT wins. Checked with the
# default off and, below, on (IOREPORT_DEFAULT, the one constant that switches it on for everybody: 1.10.6)
io_default = oomph.IOREPORT_DEFAULT
oomph.IOREPORT_DEFAULT = False
os.environ.pop("OOMPH_IOREPORT")
wanted = [oomph.ioreport_wanted(config=c) for c in ({}, {"ioreport": True}, {"ioreport": "yes"}, {"ioreport": 0},
                                                       {"ioreport": True, "no_ioreport": True})]
os.environ["OOMPH_IOREPORT"] = "1"
wanted.append(oomph.ioreport_wanted(config={}))
os.environ["OOMPH_NO_IOREPORT"] = "1"
wanted.append(oomph.ioreport_wanted(config={"ioreport": True}))
os.environ.pop("OOMPH_NO_IOREPORT")
os.environ["OOMPH_IOREPORT"] = "0"
wanted.append(oomph.ioreport_wanted(config={"ioreport": True}))
check(wanted == [False, True, True, False, False, True, False, False] and oomphd.full_speed_rung(P) is None and
      oomphd.full_speed_rung(StubPlat()) is None,
      "full speed is opt-in: only \"ioreport\": true in the config or OOMPH_IOREPORT=1 starts it; no_ioreport wins (%s)" % wanted)
oomph.IOREPORT_DEFAULT = True  # what the owner's switch does, as if it were thrown
os.environ.pop("OOMPH_IOREPORT")
wanted = [oomph.ioreport_wanted(config=c) for c in ({}, {"ioreport": True}, {"ioreport": False}, {"ioreport": 0},
                                                       {"no_ioreport": True}, {"ioreport": True, "no_ioreport": True})]
rung = oomphd.full_speed_rung(P, log_dir=tempfile.mkdtemp(prefix="oomph-ioreport-")) if MAC else None
os.environ["OOMPH_IOREPORT"] = "0"
wanted.append(oomph.ioreport_wanted(config={}))
os.environ.pop("OOMPH_IOREPORT")
os.environ["OOMPH_NO_IOREPORT"] = "1"
wanted.append(oomph.ioreport_wanted(config={}))
os.environ.pop("OOMPH_NO_IOREPORT")
nfs = oomph._no_full_speed
oomph._no_full_speed = lambda: False
dg_on = oomph._doctor_gpu(None, "kick")
oomph._no_full_speed = lambda: True
dg_none = oomph._doctor_gpu(None, "kick")
oomph._no_full_speed = lambda: False
os.environ["OOMPH_IOREPORT"] = "0"
dg_off = oomph._doctor_gpu(None, "kick")
oomph._no_full_speed = nfs
oomph.IOREPORT_DEFAULT = False  # the opt-in's doctor lines below
check(wanted == [True, True, False, False, False, False, False, False] and
      (not MAC or isinstance(rung, oomphd.FullSpeed)) and oomphd.full_speed_rung(StubPlat()) is None,
      "full speed on by default (the switch thrown): no setting starts it; \"ioreport\": false, OOMPH_IOREPORT=0 or "
      "no_ioreport stops it (%s; the logger's rung: %s)" % (wanted, type(rung).__name__))
check("on by default" in dg_on[2] and not any("sudo" in str(x) for x in dg_on) and "not available here" in dg_none[2]
      and "switched off" in dg_off[2] and len(dg_off) == 3,
      "doctor with full speed on by default: says so and offers no sudo command; where it cannot work, says that; "
      "switched off, says by what (%s | %s)" % (dg_on[2], dg_off[2]))
print("note  full speed for everybody (IOREPORT_DEFAULT) is %s in this version" % ("on" if io_default else "off"))

# doctor: a designed state is a note, a broken one a warning; no "switch it on" where the figure cannot work
nfs = oomph._no_full_speed
dg = [oomph._doctor_gpu({"daemon": {"ioreport": st}}, "kick") for st in ("table", "unavailable", "missing", "shape")]
oomph._no_full_speed = lambda: True
no_table = oomph._doctor_gpu(None, "kick")
oomph._no_full_speed = lambda: False
table = oomph._doctor_gpu(None, "kick")
oomph._no_full_speed = nfs
check([d[1] for d in dg] == ["note", "note", "warn", "warn"] and "reinstall" in dg[2][2] and "60" in dg[3][2] and
      len(no_table) == 3 and "not available here" in no_table[2] and len(table) == 4 and "sudo" in table[3],
      "doctor: no table or channel is a note, a missing helper or bad readings a warning; the opt-in is offered only "
      "where the figure can work")
oomph.IOREPORT_DEFAULT = io_default

# the helper's protocol, with stand-ins for it: a good one, one that crashes four ways, one whose readings never fit
ird = tempfile.mkdtemp(prefix="oomph-ioreport-")
st_path = os.path.join(ird, "ioreport.json")
GOOD = json.dumps({"dt": DT, "hz": 24e6, "states": A15})


def stand_in(body):
    """A helper that answers each line of input with `body`, a Python expression for the line."""
    return [sys.executable, "-I", "-c", "import sys, time\nfor _ in sys.stdin:\n    sys.stdout.write(%s)\n"
            "    sys.stdout.flush()" % body]


fs = oomphd.FullSpeed(stand_in(repr(GOOD + "\n")), A4, st_path, (1000, "27.2 26B1"))
r = [fs.figure(None), fs.figure(None), fs.figure(3.0), fs.figure(9.0)]
check(r[0] is None and r[1] is None and r[2] is not None and abs(r[2][0] - util) < 1e-9 and r[3] is None and
      fs.bad == 0 and not fs.errors and fs.status() == "on",
      "helper: started at the first sample, asked every sample; a reading over another interval is dropped, not held "
      "against it (%s)" % r)
fs.close()
ident, crashes, t0 = (1000, "27.2 26B1"), [], time.time()
for what, cmd in (("exits", [sys.executable, "-I", "-c", "import sys; sys.exit(1)"]),
                  ("hangs", stand_in("time.sleep(30) or ''")),
                  ("prints garbage", stand_in(repr("{not json\n"))),
                  ("prints a 10 MB line", stand_in("'x' * 10000000 + '\\n'"))):
    fs = oomphd.FullSpeed(cmd, A4, st_path, ident)
    on = fs.status()
    fs.figure(None)
    time.sleep(0.2)
    got = fs.figure(3.0)
    saved = json.load(open(st_path))
    crashes.append((what, on, got, saved["crashes"], saved["off"], fs.status()))
    fs.close()
check([c[3] for c in crashes] == [1, 2, 3, 4] and all(c[1] == "on" and c[2] is None for c in crashes) and
      [c[5] for c in crashes] == ["on", "on", "on", "crashes"] and crashes[-1][4] == "crashes" and time.time() - t0 < 10,
      "helper: one that exits, hangs, prints garbage or a 10 MB line costs that sample; the count is kept in "
      "ioreport.json and the fourth crash switches it off (%s; %.1f s)" % ([c[:1] + c[3:] for c in crashes], time.time() - t0))
again = oomphd.FullSpeed(stand_in(repr(GOOD + "\n")), A4, st_path, ident)
reboot = oomphd.FullSpeed(stand_in(repr(GOOD + "\n")), A4, st_path, (2000, "27.2 26B1"))
update = oomphd.FullSpeed(stand_in(repr(GOOD + "\n")), A4, st_path, (1000, "27.3 26C1"))
check(again.status() == "crashes" and again.figure(None) is None and again.proc is None and reboot.status() == "on" and
      update.status() == "on", "helper: off for the rest of the boot across restarts of the logger; a new boot or macOS "
      "update starts the count afresh")
os.remove(st_path)
fs = oomphd.FullSpeed(stand_in(repr(json.dumps({"dt": DT, "hz": 24e6, "states": gpuph(OFF=900, P14=100)}) + "\n")),
                      A4, st_path, ident)
fs.figure(None)
r = [fs.figure(3.0) for _ in range(oomphd.IOREPORT_BAD_OFF)]
check(not any(r) and fs.status() == "shape" and json.load(open(st_path))["off"] == "shape" and fs.proc is None and
      len(fs.errors) == 1 and "P14" in fs.errors[0],
      "helper: %d readings in a row that do not fit the table switch it off until the next boot, said once"
      % oomphd.IOREPORT_BAD_OFF)
os.remove(st_path)
fs = oomphd.FullSpeed(stand_in(repr('{"error": "no channel"}\n')), A4, st_path, ident)
fs.figure(None)
r = fs.figure(3.0)
check(r is None and fs.status() == "unavailable" and fs.proc is None and not fs.errors and len(fs.notes) == 1 and
      not os.path.exists(st_path), "helper: a Mac without the GPU's performance states reads busy time for the run, "
      "a note and no error (no alarm at every start of the logger)")
fs = oomphd.FullSpeed(stand_in(repr(GOOD + "\n")), [0.0, 338.0], st_path, ident)
check(fs.status() == "table" and fs.figure(None) is None and fs.proc is None and not fs.errors and len(fs.notes) == 1,
      "helper: not started without a usable table, a note and no error")
huge = oomphd.FullSpeed(stand_in(repr(json.dumps({"dt": 2 ** 64, "hz": 24e6, "states": A15}) + "\n")), A4, st_path, ident)
huge.figure(None)
r = [huge.figure(3.0), huge.figure(3.0)]
huge.close()
check(r == [None, None] and huge.bad == 2 and huge.status() == "on" and not os.path.exists(st_path),
      "helper: an interval of 2^64 is a bad reading, not an exception that escapes the sample (%s)" % huge.why)
fs = oomphd.FullSpeed(stand_in("time.sleep(30) or ''"), A4, st_path, ident)
fs.figure(None)
fs.close(final=True)  # the logger's stop, while a reading would be pending
fs._crash("ended (exit status -9)")  # what a reading the stop interrupted would make of it
check(fs.figure(3.0) is None and fs.proc is None and not os.path.exists(st_path) and not fs.errors,
      "helper: after the logger's stop nothing is asked, and nothing counts as a crash")

# the sample: util at full speed, active busy time, src ioreport; a process's GPU is its share of busy time × util
if MAC:
    class Fig:
        def __init__(self):
            self.asked = []

        def figure(self, dt_s):
            self.asked.append(dt_s)
            return (14.4, 50.0) if dt_s else None
    sp, fig = StubPlat(), Fig()
    seq = [greg["accelerator"], nxt]
    sp.gpu_registry = lambda: seq.pop(0)
    sp.gpu_mem_limit_gb = lambda ram: (27.0, True)
    m = oomphd.Meter(sp, fig)
    b0, _ = m.read({}, ram_gb=36)
    sp.up += 1.0
    b1, u1 = m.read({}, ram_gb=36)
    g0, g1 = b0["gpu"][0], b1["gpu"][0]
    check(fig.asked == [None, 1.0] and g0["src"] == "ioreg" and g1["src"] == "ioreport" and g1["util"] == 14.4 and
          g1["active"] == 50.0 and abs(u1[413]["gpu"] - 10.8) < 1e-6 and abs(u1[900]["gpu"] - 3.6) < 1e-6,
          "sample: with the helper the GPU reads %.1f %% at full speed and %.0f %% busy; WindowServer's 0.3 s of 0.4 s "
          "is 10.8 %% of the GPU (%s)" % (g1["util"], g1.get("active", -1), {p: round(x["gpu"], 2) for p, x in u1.items()}))

    # the real helper, where this Mac has the channel: its readings fit, it does not grow, and this process never
    # loads the private library (CI's runners are VMs: the channel is usually missing there)
    def images():
        dyld = __import__("ctypes").CDLL("/usr/lib/libSystem.B.dylib")
        dyld._dyld_get_image_name.restype = __import__("ctypes").c_char_p
        return [dyld._dyld_get_image_name(i) or b"" for i in range(dyld._dyld_image_count())]
    if os.path.exists(st_path):
        os.remove(st_path)
    fs = oomphd.FullSpeed(P.ioreport_helper(), P.gpu_dvfs_mhz(), st_path, P.boot_id())
    fs.figure(None)
    time.sleep(0.6)
    t1 = P.uptime_s()
    fs.figure(None)
    time.sleep(0.6)
    real = fs.figure(P.uptime_s() - t1)
    if fs.status() in ("unavailable", "table"):
        print("skip  the real IOReport helper: this Mac has no %s" % (
            "GPU performance-state channel" if fs.status() == "unavailable" else "usable GPU frequency table"))
    else:
        check(real is not None and 0 <= real[0] <= real[1] <= 100 and fs.bad == 0 and not fs.errors,
              "the real helper: a reading fits this Mac's table (%s %% at full speed, %s %% busy; table %s MHz)"
              % (real and round(real[0], 1), real and round(real[1], 1), P.gpu_dvfs_mhz()))
    fs.close()
    hp = subprocess.Popen(P.ioreport_helper(), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)

    def rss_kb():
        return int(subprocess.run(["/bin/ps", "-o", "rss=", "-p", str(hp.pid)], capture_output=True, text=True,
                                  timeout=10).stdout.strip() or 0)
    def answer(deadline=2.0):
        """One line of the helper's within `deadline` seconds, or b"" (a helper that hangs costs the test, not CI)."""
        buf, fd, end = b"", hp.stdout.fileno(), time.monotonic() + deadline
        while not buf.endswith(b"\n") and len(buf) < 1 << 16:
            left = end - time.monotonic()
            if left <= 0 or not select.select([fd], [], [], left)[0]:
                return b""
            b = os.read(fd, 1 << 16)  # one question, one line: nothing of the next answer can follow it
            if not b:
                return b""
            buf += b
        return buf
    try:
        lines, rss = [], [0, 0]
        for i in range(1200):
            hp.stdin.write(b"\n")
            hp.stdin.flush()
            lines.append(answer())
            if not lines[-1] or b"no channel" in lines[0]:
                break
            if i in (199, 1199):
                rss[i > 199] = rss_kb()
    finally:
        try:
            hp.stdin.close()
            hp.wait(10)
        except (OSError, subprocess.TimeoutExpired):
            hp.kill()
            hp.wait(10)
        hp.stdout.close()
    if b"no channel" not in lines[0]:
        check(len(lines) == 1200 and all(x.endswith(b"\n") and b'"states"' in x for x in lines) and
              rss[1] - rss[0] < 2048 and rss[1] < 40 << 10,
              "the real helper: 1,000 readings leave its memory unchanged (%d -> %d KB; without CFRelease it would grow "
              "by 6 MB)" % tuple(rss))
    check(not any(b"IOReport" in x for x in images()), "this process, the logger's, never loads libIOReport")
shutil.rmtree(ird, ignore_errors=True)

# disks: the class table on captured and made-up mount records; diskutil only for /dev/disk names
vfix = json.load(open(os.path.join(FIX, "volumes.json")))["mounts"]
SSD = next(i for i, c in enumerate(vfix) if "A.30" in c["case"])
WORK = next(i for i, c in enumerate(vfix) if "second internal" in c["case"])
if MAC:
    wrong = []
    for c in vfix:
        if c["want"][0] == "watched":
            continue
        got = P.classify_volume(c["rec"], c.get("facts"))
        if list(got[:2]) != c["want"]:
            wrong.append("%s: %s" % (c["case"], got))
    check(not wrong and len(vfix) >= 12, "volumes: %d mount records classified as 02 §4.4 says, the external SSD of A.30 "
          "listed%s" % (len(vfix), ": " + "; ".join(wrong) if wrong else ""))
    recs = [c["rec"] for c in vfix]
    facts = {P.mount_key(c["rec"]): c["facts"] for c in vfix if "facts" in c}
    pools, rows = P.disk_pools(recs, facts)
    ids = [p["id"] for p in pools]
    check(ids == ["data", "vol:5E0C61B2-0F4A-4D1B-9C57-3A1D2B7E9F10", "vol:55555555-6666-4777-8888-999999999999"] and
          pools[0]["watch"] and pools[0]["level"] == "ok" and not pools[1]["watch"] and pools[1]["kind"] == "external" and
          "low_gb" not in pools[1], "volumes: the system's pool (VM volume and all) is watched, the SSD and a second "
          "internal disk are listed, by UUID; nothing else is sampled (%s)" % ids)
    same = dict(vfix[SSD]["rec"], mount="/Volumes/Scratch 1", dev=16777999)
    twin = dict(vfix[SSD]["rec"], mount="/Volumes/Scratch 2", dev=16777998)
    twin["from"] = "/dev/disk40s1"
    f2 = {P.mount_key(same): vfix[SSD]["facts"], P.mount_key(twin): dict(vfix[SSD]["facts"], pool_uuid="77777777-0000-4000-8000-000000000000")}
    p2 = P.disk_pools([vfix[0]["rec"], same, twin], f2)[0]
    check([p["id"] for p in p2[1:]] == ["vol:5E0C61B2-0F4A-4D1B-9C57-3A1D2B7E9F10", "vol:77777777-0000-4000-8000-000000000000"],
          "volumes: the same volume at a new mount point is the same pool; another of the same name is another")
    weak = P.disk_pools([vfix[0]["rec"], vfix[WORK]["rec"]], {P.mount_key(vfix[WORK]["rec"]): dict(vfix[WORK]["facts"], pool_uuid=None)})[0]
    odd = dict(vfix[WORK]["rec"], mount="/Volumes/My Disk \u00e9" + "x" * 90)
    weak2 = P.disk_pools([vfix[0]["rec"], odd], {P.mount_key(odd): dict(vfix[WORK]["facts"], pool_uuid="bad uuid\x1b")})[0]
    check(re.fullmatch(r"mnt:[0-9a-f]{16}", weak[1]["id"]) and weak[1]["id"] == P.mount_id("/Volumes/Work")
          and weak[1].get("weak") and oomph._str(80, oomph._ID)(weak2[1]["id"]) and weak2[1].get("weak"),
          "volumes: a volume without a UUID (or with one that is not one) is listed by a hash of its mount point, "
          "weakly: an id the ledger keeps, whatever the mount point holds (%s)" % weak2[1]["id"])
    low = P.disk_pools([dict(vfix[0]["rec"], free_gb=4.0)], {})[0][0]
    check(low["level"] == "critical" and P.disk_pools([dict(vfix[0]["rec"], free_gb=19.0)], {})[0][0]["level"] == "low",
          "volumes: the system's pool is low under 20 GB, critical under 5")
    sraw = json.load(open(os.path.join(FIX, "volumes.json")))["statfs"]["records"]
    kept = P.mount_records(sraw)
    bad_root = [dict(r, free=r["size"] + 1) if r["mount"] == "/" else r for r in sraw]
    bad_data = [dict(r, size=1 << 61) if r["mount"] == "/System/Volumes/Data" else r for r in sraw]
    check(kept is not None and [m["mount"] for m in kept] == ["/", "/System/Volumes/Data", "/Volumes/Scratch"] and
          P.mount_records(bad_root) is None and P.mount_records(bad_data) is None and
          P.mount_records([r for r in sraw if r["mount"] != "/"]) is None,
          "volumes: a FUSE mount answering absurd sizes is left out, not the whole table; an absurd or missing "
          "/ or Data volume refuses it")

    class VolPlat:
        asked = []
        mounts = staticmethod(lambda: [c["rec"] for c in vfix])
        mount_key, disk_pools = staticmethod(P.mount_key), staticmethod(P.disk_pools)

        @staticmethod
        def volume_facts(dev):
            VolPlat.asked.append(dev)
            return next((c.get("facts") for c in vfix if c["rec"]["from"] == dev), None)
    vp, vr = oomphd.Volumes(VolPlat, wait=True).read()
    check(all(re.fullmatch(r"/dev/disk\d+(s\d+)*", d) for d in VolPlat.asked) and "-rf" not in VolPlat.asked and
          "/dev/disk3s5" not in VolPlat.asked and "/dev/disk9s3" not in VolPlat.asked and
          [p["id"] for p in vp] == ids, "volumes: diskutil is asked about disks only, never about the system's pool, a "
          "hidden volume or a FUSE mount's 'device' (%s)" % VolPlat.asked)
    n_ask, VolPlat.asked = len(VolPlat.asked), []
    bg = oomphd.Volumes(VolPlat)
    first = [p["id"] for p in bg.read()[0]]
    u0 = bg.unsure
    deadline = time.time() + 10
    while len(VolPlat.asked) < n_ask and time.time() < deadline:
        time.sleep(0.05)
    time.sleep(0.2)
    later = [p["id"] for p in bg.read()[0]]
    check(first == ["data"] and later == ids, "volumes: the logger's first sample lists the system's pool only; the "
          "others follow once diskutil has answered, off the sampling path")

    class FailPlat(VolPlat):
        volume_facts = staticmethod(lambda dev: None)

    class OkPlat(VolPlat):
        volume_facts = staticmethod(lambda dev: VolPlat.volume_facts(dev) or {"VolumeName": "Any", "Internal": True})
    vf, vo = oomphd.Volumes(FailPlat, wait=True), oomphd.Volumes(OkPlat, wait=True)
    vf.read()
    vo.read()
    check(u0 is True and vf.unsure is True and vo.unsure is False,
          "volumes: a list is unsure (a missing pool is not gone) while diskutil has not answered, or failed, for a "
          "mounted disk (%s, %s, %s)" % (u0, vf.unsure, vo.unsure))
else:
    print("skip  the volume class table is the Mac backend's")

# the real thing, on this Mac: two samples of the logger
if MAC:
    dm = oomphd.Daemon()
    s1 = dm.sample()
    time.sleep(1.0)
    s2 = dm.sample()
    c2, n_ = s2.get("cpu") or {}, os.cpu_count()
    check(s1.get("cpu", {}).get("n") == n_ and "busy" not in s1.get("cpu", {}) and 0 <= c2.get("busy", -1) <= n_ and
          abs(c2.get("user", 0) + c2.get("sys", 0) - c2.get("busy", 0)) < 0.02 and c2.get("therm") in (0, 1, 2, 3, 4),
          "sample: cpu %s of %s cores busy, thermal %s; the first sample has no rates" % (c2.get("busy"), n_, c2.get("therm")))
    dk = {d["id"]: d for d in s2.get("disks") or []}
    data = dk.get("data") or {}
    check(0 < data.get("free_gb", 0) <= data.get("total_gb", 0) and {"home", "tmp"} <= set(data.get("roles") or []) and
          data.get("watch"), "sample: disks has the system's pool, %.0f of %.0f GB free, roles %s"
          % (data.get("free_gb", 0), data.get("total_gb", 0), data.get("roles")))
    gl = s2.get("gpu")
    check(isinstance(gl, list) and all(0 <= g.get("util", 0) <= 100 and g.get("src") in ("ioreport", "clients", "ioreg")
                                       for g in gl), "sample: gpu %s" % ([(g.get("name"), g.get("util"), g.get("src"))
                                                                          for g in gl] if gl else gl))
    check(isinstance(s2.get("io"), dict) and s2["io"]["w_mb_s"] >= 0 and
          all(isinstance(x.get("cpu"), float) for x in s2.get("top_cpu") or []) and len(s2.get("top_cpu") or []) <= 8,
          "sample: io %s, top_cpu %d entries" % (s2.get("io"), len(s2.get("top_cpu") or [])))
    sz = len(json.dumps(s2, separators=(",", ":")))
    print("      a sample of this run: %d bytes (%s)" % (sz, ", ".join("%s %d" % (k, len(json.dumps(s2[k], separators=(",", ":"))))
                                                                    for k in RES_KEYS if k in s2)))
    # the time base: a busy child's CPU as rusage reads it equals what the child counted itself
    bc = subprocess.Popen([sys.executable, "-I", "-c", "import time, sys\nt = time.process_time()\n"
                           "while time.process_time() - t < 0.8: pass\nprint(time.process_time(), flush=True)\n"
                           "time.sleep(5)"], stdout=subprocess.PIPE, text=True)
    own = float(bc.stdout.readline())
    seen = P.collect_procs().get(bc.pid, {}).get("cpu_s", 0)
    bc.kill()
    bc.wait()
    check(abs(seen - own) <= 0.1 * own, "cpu: rusage's CPU time in seconds (the Mach time base applied): %.2f s, the child "
          "counted %.2f s" % (seen, own))
    # native memory given back: 2,000 rounds of every native reading in a child, its peak size grows < 1 MB
    soak = r"""
import os, resource, sys
sys.path.insert(0, sys.argv[1])
import oomph_darwin as P
def once():
    P.cpu_ticks(); P.thermal_level(); P.mounts(); P._rusage(os.getpid()); P.list_pids()
for _ in range(300): once()
a = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
for _ in range(2000): once()
print(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss - a)
"""
    r = subprocess.run([sys.executable, "-I", "-B", "-c", soak, os.path.join(ROOT, "daemon")], capture_output=True,
                       text=True, timeout=60)
    grew = int(r.stdout.strip() or -1) if r.returncode == 0 else -1
    check(0 <= grew < 1 << 20, "soak: 2,000 rounds of ticks, thermal level, mounts, rusage and the pid list grow the "
          "process by %d KB" % (grew // 1024))
    # the ledger's child is told what it needs of a process, not the new counters
    check(set(oomph.PROC_KEYS) >= {"pid", "ppid", "start", "fp", "name"} and "cpu_s" not in oomph.PROC_KEYS,
          "the ledger child's process table: %s" % ", ".join(oomph.PROC_KEYS))
else:
    print("skip  sampling CPU, GPU and disks needs macOS")

# the wire: the chart's numbers travel slim, names stay home; the full current sample carries the GPU's name. The
# disks stay home in 1.9.1: every mirror up to 1.9.0 refuses a row whose *_gb is above 16 x RAM, as a disk's size is
sl = oomph.slim_sample(dict(cur, **RES_EXAMPLE))
fu = oomph.full_sample(dict(cur, **RES_EXAMPLE))
check(sl["cpu"].get("busy") == 9.12 and "load" not in sl["cpu"] and sl["gpu"][0] == {
      "id": "gpu0", "util": 47.0, "active": 47.0, "now": 52, "src": "clients", "mem_gb": 3.99, "mem_alloc_gb": 11.68} and
      not {"top_cpu", "top_gpu", "top_io", "disks"} & set(sl), "slim samples: the chart's CPU, GPU and I/O numbers; no "
      "names, no disks, no per-process lists (%d bytes more)" % (len(json.dumps(sl)) - len(json.dumps(oomph.slim_sample(cur)))))
check("disks" not in fu and fu["top_cpu"][0]["cpu"] == 5.2 and fu["gpu"][0]["name"] == "Apple M3 Max",
      "full sample: the GPU's name and the top lists; no disks")
# a Linux tab's tiles (1.13.3) read the kernel's swap, zram's size, the stall time at a container's limit and whether
# the logger sees every process: in the full current sample only, named fields, three cgroups at most, cut
lxs = dict(cur, os="linux", psi={"mem_some": 1.0, "mem_full": 0.0, "limit": {"some": 97.0, "full": 41.0, "x": {"y": 1},
                                 "cgroups": ["docker:9d02c41b (node)", 5, "c" * 500, "d", "e"]}},
           linux={"avail_gb": 4.0, "kswap_total_gb": 8.0, "kswap_free_gb": 2.0, "zram_disk_gb": 8.0, "commit_pct": 40},
           daemon=dict(cur.get("daemon") or {}, all_procs=False, user="oomphd"))
lfu, lsl = oomph.full_sample(lxs), oomph.slim_sample(lxs)
check(lfu["psi"]["limit"] == {"some": 97.0, "full": 41.0, "cgroups": ["docker:9d02c41b (node)", "c" * oomph.LIMITS["str"]]}
      and lfu["linux"] == {"avail_gb": 4.0, "kswap_total_gb": 8.0, "kswap_free_gb": 2.0, "zram_disk_gb": 8.0}
      and lfu["daemon"].get("all_procs") is False and "user" not in lfu["daemon"] and "linux" not in lsl
      and "limit" not in lsl.get("psi", {}), "full sample of a Linux machine: what its tab reads (zram, the stall at a "
      "limit, all processes seen), named and cut; slim samples carry none of it")
import oomph_sync  # noqa: E402
eight = dict(cur, ram_gb=8.0, disk_free_gb=900.0, **dict(RES_EXAMPLE, disks=[dict(RES_EXAMPLE["disks"][0], total_gb=1000.0,
                                                                                  free_gb=900.0)]))
ing = oomph_sync.Ingest({"now": time.time(), "ram_gb": 8.0})
ok_rows = [ing.row(json.dumps(x), "samples") for x in (oomph.slim_sample(eight), oomph.full_sample(eight), eight)]
check(all(ok_rows) and ing.dropped["samples"] == 0 and not ing.row(json.dumps(dict(eight, app_gb=300.0)), "samples"),
      "a mirror lets in an 8 GB machine with 900 GB free on a 1 TB disk (slim, full, whole), and still refuses 300 GB "
      "of app memory there")
def _walk_gb(x, top):
    """gb_ok as a mirror up to 1.9.0 has it: every *_gb, nested ones too, at most 16 x RAM."""
    if isinstance(x, dict):
        return all((not (isinstance(k, str) and k.endswith("_gb")) or v is None or 0 <= v <= top) and _walk_gb(v, top)
                   for k, v in x.items())
    return all(_walk_gb(v, top) for v in x) if isinstance(x, list) else True


class _PutJson:
    def put_json(self, sub, name, x):
        self.last = x


_sy = oomph_sync.Sync.__new__(oomph_sync.Sync)
_sy.m, _sy.net_ring, _sy.net_t = _PutJson(), [], None
_nb = {"if": "en0", "network": "rmac:00:00:5e:00:53:01", "src": "flows", "down_mbps": 176.0, "up_mbps": 1.0}
_np = {"t": 1795180000.0, "net.down": {"network": _nb["network"], "cap": 150.0, "margin": 37.5}}
_notes = []
for _i in range(4):
    _sy.put_current(dict(eight, t=1795180000.0 + 20 * (_i // 2), net=_nb, pools=_np))
    _notes.append(((_sy.m.last.get("view") or {}).get("tiles") or {}).get("net", {}).get("note"))
check(_notes[0] is None and _notes[1] is None and len(_sy.net_ring) == 2 and "view" in _sy.m.last, "a mirror's view "
      "block counts a remote's sample once however often its current comes, and holds the stale hint until it has three")
_sy.put_current(dict(eight, t=1795180040.0, net=_nb, pools=_np))
check(((_sy.m.last.get("view") or {}).get("tiles") or {}).get("net", {}).get("note") == "seen 176 > 150",
      "a mirror's view block (PARITY-1) says the stale hint from the remote's last three samples, as its logger would")

check(_walk_gb(oomph.slim_sample(dict(eight, disk_free_gb=60.0)), 128.0) and
      _walk_gb(oomph.full_sample(dict(eight, disk_free_gb=60.0)), 128.0) and not _walk_gb(eight, 128.0), "what a 1.9.1 logger sends passes a 1.9.0 mirror's check; the disks block would not")

# the CLI on a fixed sample: check, status, resources, ps, volumes
res_s = dict(fixed, t=time.time(), iso="2026-11-22T10:00:00+01:00", source="daemon", **RES_EXAMPLE)
oomph._sample_override = lambda: dict(res_s)
real_measure = oomph_measure.measure
oomph_measure.measure = lambda *a, **k: (_ for _ in ()).throw(AssertionError("a plain check measured"))
buf = io.StringIO()
with redirect_stdout(buf):
    rc = oomph.main(["check"])
out = " ".join(buf.getvalue().split())
check(rc == 0 and "9.1 of 14 cores busy (P 7.9 · E 1.2) · thermal heavy" in out and
      "busy 47 % of the time (speed not reported) · 4.0 of 27 GB GPU memory" in out and "Data 63 GB free of 995" in out and
      "Scratch 912 GB free of 1,863 · not watched" in out and out.index("cpu") < out.index("advice:"),
      "oomph check: a line for CPU, GPU and each disk before the advice; the exit code as before")
oomph._sample_override = lambda: dict(fixed, source="daemon")
buf = io.StringIO()
with redirect_stdout(buf):
    oomph.main(["check"])
check("not recorded by the logger" in buf.getvalue(), "oomph check: a logger older than 1.9.1 is named as the reason")
oomph._sample_override = lambda: dict(fixed, source="live")
buf = io.StringIO()
with redirect_stdout(buf):
    oomph.main(["check"])
check("not measured (logging is off; `oomph check --measure`" in buf.getvalue(), "oomph check without the logger: CPU and "
      "GPU not measured, and it does not wait")
oomph_measure.measure = real_measure
# pins: a listed volume this user pinned counts in check and hook; one nobody pinned never does
low_s = dict(res_s, disks=[RES_EXAMPLE["disks"][0], dict(RES_EXAMPLE["disks"][1], free_gb=10.0)])
oomph._sample_override = lambda: dict(low_s)
v_unpinned = oomph.checked_verdict()
oomph.save_user_settings({"volumes": {"pinned": ["vol:5E0C61B2-0F4A-4D1B-9C57-3A1D2B7E9F10"]}, "other": 1})
v_pinned = oomph.checked_verdict()
mode = os.stat(oomph.settings_path()).st_mode & 0o777
check(v_unpinned["level"] == "ok" and v_pinned["level"] == "tight" and "on Scratch (pinned)" in " ".join(v_pinned["reasons"])
      and mode == 0o600 and "disks" in v_pinned["resources"], "pins: 10 GB free on a pinned 1.8 TB disk is low for this "
      "user (floors 20 and 5 GB there), and nothing when not pinned (%s / %s)" % (v_unpinned["level"], v_pinned["level"]))
check(v_pinned["advice"].startswith("Disk space is short on Scratch") and "parallelism" not in v_pinned["advice"] and
      not v_pinned.get("notes"), "pins: a pinned low disk gets disk advice, not memory advice")
dk_p = {d["id"]: d for d in v_pinned["resources"]["disks"]}
dk_mcp = {d["id"]: d for d in oomph._mcp_call("memory_check", {})["resources"]["disks"]}
pin_id = "vol:5E0C61B2-0F4A-4D1B-9C57-3A1D2B7E9F10"
check(all(d[pin_id].get("pinned") is True and d[pin_id].get("low_gb") == 20.0 and d[pin_id].get("crit_gb") == 5.0 and
          d[pin_id].get("level") == "low" and d["data"].get("pinned") is False for d in (dk_p, dk_mcp)) and
      all(x.get("pinned") is False and "low_gb" not in x for x in v_unpinned["resources"]["disks"] if x["id"] == pin_id),
      "check --json and MCP memory_check: each disk says whether it is pinned, a pinned pool carries its floors and "
      "level, as `resources --json` (%s)" % {k: (v.get("pinned"), v.get("low_gb")) for k, v in dk_p.items()})
oomph._sample_override = lambda: dict(low_s, pressure=2)
v_both = oomph.checked_verdict()
oomph._sample_override = lambda: dict(res_s, disks=RES_EXAMPLE["disks"][:1])
v_gone = oomph.checked_verdict()
line_gone = oomph.verdict_line(v_gone, width=200)
oomph._sample_override = lambda: dict(low_s)
check("parallelism" in v_both["advice"] and "Disk space is short on Scratch" in v_both["advice"] and
      v_gone["level"] == "ok" and "not checked" in " ".join(v_gone.get("notes") or []) and "note: pinned vol:5E0C" in
      line_gone, "pins: memory and disk advice when both are short; a pin the sample has no pool for is said to be "
      "unchecked")
open(oomph.settings_path(), "w").write('{"volumes": {"pinned": "vol:x", "hidden": [1, null, "../x"]}}')
check(oomph.volume_prefs() == (set(), set()) and oomph.checked_verdict()["level"] == "ok",
      "pins: a damaged settings file reads as none")
os.unlink(oomph.settings_path())
# status on a sample with the new blocks
os.makedirs(os.path.join(LOG, "m1"), exist_ok=True)
saved_log = oomph.LOG_DIR
oomph.LOG_DIR = os.path.join(LOG, "m1")
json.dump(dict(res_s, daemon={"pid": 1, "version": "1.9.1", "interval": 30, "root": True}, away={}, groups=[], claude=[],
               free_pct=60, cached_gb=3.0, free_gb=4.0, swapfiles=0),
          open(os.path.join(oomph.LOG_DIR, "current.json"), "w"))
buf = io.StringIO()
with redirect_stdout(buf):
    rc = oomph.main(["status"])
out = " ".join(buf.getvalue().split())
check(rc == 0 and "cpu 9.1 of 14 cores busy" in out and "io read 3.1 MB/s · write 12.4 MB/s" in out and
      "busiest (cores):" in out and "cargo (iTerm2)" in out and "writing to disk (MB/s):" in out,
      "oomph status: CPU, GPU, disk and I/O lines and the busiest processes per resource")
for argv, want in ((["ps", "--json"], ("cpu", 5.2)), (["ps", "--gpu", "--json"], ("gpu", 9.1)),
                   (["ps", "--io", "--json", "-n", "1"], ("w", 18.3))):
    buf = io.StringIO()
    with redirect_stdout(buf):
        rc = oomph.main(argv)
    d = json.loads(buf.getvalue())
    check(rc == 0 and d["resource"] == want[0] and d["rows"][0][want[0]] == want[1], "oomph %s: from the logger's sample"
          % " ".join(argv))
json.dump(dict({k: v for k, v in res_s.items() if k not in ("top_gpu", "top_io")}, away={}, groups=[], claude=[],
               daemon={"pid": 1, "version": "1.9.1", "interval": 30, "root": True}, free_pct=60, cached_gb=3.0, free_gb=4.0,
               swapfiles=0),
          open(os.path.join(oomph.LOG_DIR, "current.json"), "w"))
oomph_measure.measure = lambda *a, **k: (_ for _ in ()).throw(AssertionError("ps measured against a current logger"))
buf = io.StringIO()
with redirect_stdout(buf):
    rc = oomph.main(["ps", "--gpu"])
oomph_measure.measure = real_measure
check(rc == 0 and "nothing measurable right now" in buf.getvalue() and "older" not in buf.getvalue(),
      "oomph ps --gpu: a 1.9.1 logger with no GPU clients means nothing measurable, not an old logger")
nocpu = {k: v for k, v in res_s.items() if k not in ("cpu", "disks")}
lines_new = dict(oomph.resource_lines(dict(nocpu, daemon={"version": "1.9.1"})))
lines_old = dict(oomph.resource_lines(dict(nocpu, gpu=None, daemon={"version": "1.9.0"})))
check(lines_new["cpu"] == oomph.NOT_READ and lines_old["cpu"] == oomph.NOT_LOGGED and
      oomph.logger_measures({"cpu": {}}) and not oomph.logger_measures({"daemon": {"version": "1.10"}}) and
      oomph.logger_measures({"daemon": {"version": "1.10.0"}}), "a 1.9.1 sample without its cpu block is not "
      "blamed on an old logger; the version decides when no block is there")
with redirect_stderr(io.StringIO()):
    check(oomph.main(["ps", "--cpu", "--gpu"]) == 2 and oomph.main(["ps", "-n", "0"]) == 2 and oomph.main(["ps", "--x"]) == 2,
          "oomph ps: one resource, 1 to 100 rows, no unknown option")
buf = io.StringIO()
with redirect_stdout(buf):
    rc = oomph.main(["resources", "--json"])
d = json.loads(buf.getvalue())
check(rc == 0 and d["reservable"] == ["memory"] + (["cpu"] if oomph.cpu_reservable() else []) +
      (["disk"] if oomph.disk_reservable() else []) and
      d["memory"]["reservable"] and d["cpu"]["n"] == 14 and d["cpu"]["reservable"] == oomph.cpu_reservable() and
      (not oomph.cpu_reservable() or {"reserved", "left", "margin"} <= set(d["cpu"])) and
      d["gpu"][0]["name"] == "Apple M3 Max" and not d["gpu"][0]["reservable"] and
      [x["id"] for x in d["disks"]] == ["data", "vol:5E0C61B2-0F4A-4D1B-9C57-3A1D2B7E9F10"] and d["disks"][0]["watched"]
      and all(x["reservable"] == oomph.disk_reservable() for x in d["disks"]),
      "oomph resources --json: memory reservable, cores where they are measured (with what is reserved and left), "
      "disks where volumes are listed by id; the GPU listed, not yet reservable")
buf = io.StringIO()
with redirect_stdout(buf):
    rc = oomph.main(["resources"])
can = {(True, True): "Memory, cores and disk space can be reserved", (True, False): "Memory and cores can be reserved",
       (False, True): "Memory and disk space can be reserved", (False, False): "Memory can be reserved"}
check(rc == 0 and ("not reservable yet" in buf.getvalue() or "reservable: off (gpu_reservations)" in buf.getvalue()) and
      can[oomph.cpu_reservable(), oomph.disk_reservable()] in buf.getvalue(),
      "oomph resources: says what can be reserved")
oomph.LOG_DIR = saved_log
oomph._sample_override = None
if MAC:
    here = os.stat(LOG).st_dev & 0xFFFFFFFF

    class PinPlat:
        @staticmethod
        def mounts():
            return [dict(vfix[0]["rec"], dev=1), dict(vfix[SSD]["rec"], dev=here)]
        mount_key, disk_pools = staticmethod(P.mount_key), staticmethod(P.disk_pools)
        volume_facts = staticmethod(lambda dev: vfix[SSD]["facts"])
    real_plat = oomph._plat
    import types
    oomph._plat = types.SimpleNamespace(**dict({k: getattr(real_plat, k) for k in dir(real_plat) if not k.startswith("__")},
                                               **{k: getattr(PinPlat, k) for k in ("mounts", "mount_key", "disk_pools",
                                                                                   "volume_facts")}))
    try:
        outs = []
        for argv in (["volumes", "watch", LOG], ["volumes", "--json"], ["volumes", "hide", LOG], ["volumes"],
                     ["volumes", "--all", "--json"], ["volumes", "unwatch", LOG], ["volumes", "unhide", LOG]):
            buf = io.StringIO()
            with redirect_stdout(buf), redirect_stderr(io.StringIO()):
                outs.append((oomph.main(argv), buf.getvalue()))
        pinned_after = oomph.volume_prefs()
        lst = json.loads(outs[1][1])
        allv = json.loads(outs[4][1])
        check(outs[0][0] == 0 and "pinned" in outs[0][1] and any(e.get("pinned") for e in lst) and outs[2][0] == 0 and
              "Scratch" not in outs[3][1] and any(e.get("hidden") for e in allv) and outs[5][0] == outs[6][0] == 0 and
              pinned_after == (set(), set()), "oomph volumes watch / hide / unwatch / unhide: per user, by pool id")
        with redirect_stderr(io.StringIO()):
            check(oomph.main(["volumes", "watch", "/nonexistent/x"]) == 1 and oomph.main(["volumes", "watch"]) == 2,
                  "oomph volumes watch: a path on no recorded volume is refused")
    finally:
        oomph._plat = real_plat
    buf = io.StringIO()
    with redirect_stdout(buf):
        rc = oomph.main(["volumes", "--all", "--json"])
    vl = json.loads(buf.getvalue())
    check(rc == 0 and any(e.get("id") == "data" and e["class"] == "watched" for e in vl) and
          all(e["class"] in ("watched", "listed", "ignored") and e["why"] for e in vl),
          "oomph volumes --all on this Mac: %s" % ", ".join("%s %s" % (e["name"], e["class"]) for e in vl
                                                            if e["class"] != "ignored"))
else:
    print("skip  oomph volumes reads the Mac's mount table")

# --- M3 (1.9.5): events, incident fields and report panels for the other resources (roadmap 02 §5.3)
dm = oomphd.Daemon()
ev3, notes3 = [], []
dm.event = lambda kind, **kw: ev3.append(dict(kw, kind=kind))
dm.notify = lambda title, msg, **kw: notes3.append((title, msg))
dm.started -= 1000
t3 = time.time()
DATA = {"id": "data", "name": "Data", "mount": "/System/Volumes/Data", "free_gb": 60.0, "watch": True, "low_gb": 20,
        "crit_gb": 5, "level": "ok"}
EXT = {"id": "vol:5E0C61B2-0F4A-4D1B-9C57-3A1D2B7E9F10", "name": "Scratch", "mount": "/Volumes/Scratch", "free_gb": 900.0,
       "watch": False}


def s3(t, busy=2.0, therm=0, pools=(DATA,), **kw):
    x = dict(t=t, iso=oomphd.now_iso(t), pressure=1, swap_used_gb=0.0, disk_free_gb=pools[0]["free_gb"] if pools else 60.0,
             ram_gb=36.0, unowned_gb=1.0, compressor_logical_gb=1.0, away={"idle_s": 0}, os="macos",
             cpu={"n": 14, "busy": busy, "therm": therm},
             top_cpu=[{"pid": 1, "name": "cargo", "cpu": 6.0}, {"pid": 2, "name": "cargo", "cpu": 3.0}],
             top_io=[{"pid": 3, "name": "dd", "w": 900.0}], disks=[dict(p) for p in pools])
    x.update(kw)
    return x


def kinds3(*k):
    return [e for e in ev3 if e["kind"] in k]


for i, th in enumerate([0, 2, 3, 2, 2, 2, 2, 2]):      # a change, then two more within the minute: batched
    dm.evaluate(s3(t3 + 30 * i, therm=th))
th_ev = kinds3("thermal")
check(len(th_ev) == 2 and (th_ev[0]["old"], th_ev[0]["new"]) == (0, 2) and th_ev[1].get("flips") == 2 and
      th_ev[1]["new"] == 2, "events: the thermal level, a change at once and the flips after it in one event (%s)"
      % [(e["old"], e["new"], e.get("flips")) for e in th_ev])
for i in range(25):                                   # 12.5 minutes at 13 of 14 cores, a pause, then again within the hour
    dm.evaluate(s3(t3 + 600 + 30 * i, busy=13.0))
dm.evaluate(s3(t3 + 600 + 30 * 25, busy=2.0))
for i in range(25):
    dm.evaluate(s3(t3 + 1500 + 30 * i, busy=13.5))
sat = kinds3("cpu_saturated", "cpu_saturated_cleared")
check([e["kind"] for e in sat] == ["cpu_saturated", "cpu_saturated_cleared"] and sat[0]["minutes"] == 10 and
      sat[0]["top"] == {"cargo": 9.0} and sat[0]["n"] == 14, "events: cores saturated after ten minutes at 90 %%, cleared "
      "below 75 %%, and not again within the hour (%s)" % [(e["kind"], e.get("minutes"), e.get("top")) for e in sat])
dz = oomphd.Daemon()
ev_z = []
dz.event = lambda kind, **kw: ev_z.append(dict(kw, kind=kind))
dz.notify = lambda *a, **kw: None
for i in range(9):                                    # 4.5 minutes busy, a sleep of eight hours, busy again
    dz.evaluate(s3(t3 + 30 * i, busy=13.3))
dz.evaluate(dict(s3(t3 + 8 * 3600, busy=13.3), cpu={"n": 14, "therm": 0}))     # (no rates after the gap)
for i in range(1, 12):
    dz.evaluate(s3(t3 + 8 * 3600 + 30 * i, busy=13.3))
sat_z = [(e["kind"], e.get("minutes")) for e in ev_z if e["kind"].startswith("cpu_sat")]
for i in range(22):                                   # saturated for real, then the lid closes: over where last seen
    dz.evaluate(s3(t3 + 9 * 3600 + 30 * i, busy=13.3))
dz.evaluate(s3(t3 + 12 * 3600, busy=13.3))
sat_z2 = [(e["kind"], e.get("minutes"), e.get("gap")) for e in ev_z if e["kind"].startswith("cpu_sat")]
check(sat_z == [] and sat_z2[0] == ("cpu_saturated", 10, None) and sat_z2[1:] == [("cpu_saturated_cleared", 10, 10170)],
      "events: a sleep starts the saturation clock again and ends an episode where it was last seen (%s, %s)"
      % (sat_z, sat_z2))
del ev3[:]
dm.prev_pools = None
for i in range(8):                                    # 2.5 GB less every 30 s: full in minutes
    dm.evaluate(s3(t3 + 3000 + 30 * i, pools=(dict(DATA, free_gb=40.0 - 2.5 * i),)))
fill = kinds3("disk_filling")
hot_filling = dm.hot
dm.evaluate(s3(t3 + 3300, pools=(dict(DATA, free_gb=22.0),)))
dm.evaluate(s3(t3 + 3600, pools=(dict(DATA, free_gb=22.0),)))
check(len(fill) == 1 and fill[0]["pool"] == "data" and fill[0]["rate_gb_min"] == 5.0 and fill[0]["top"] == {"dd": 900.0}
      and hot_filling and not dm.hot and sum(1 for n in notes3 if n[0] == "Disk filling up") == 1,
      "events: a watched disk filling (5 GB a minute, full in minutes): one event with the writers, one notification, "
      "hot sampling while it fills (%s)" % [(e["rate_gb_min"], e["eta_min"]) for e in fill])
del ev3[:], notes3[:]
low_ext = dict(EXT, watch=True, low_gb=20, crit_gb=5, level="low", free_gb=12.0)
for i in range(3):
    dm.evaluate(s3(t3 + 4000 + 30 * i, pools=(dict(DATA, free_gb=15.0, level="low"), low_ext)))
low = kinds3("disk_low")
check(len(low) == 2 and {e["pool"] for e in low} == {"data", EXT["id"]} and
      next(e for e in low if e["pool"] == "data").get("disk_free_gb") == 15.0 and
      [n[0] for n in notes3] == ["Disk space low", "Disk space low"] and "on Scratch" in notes3[1][1],
      "events: disk_low per watched disk, the startup disk's as before (disk_free_gb, the swap warning), each once in "
      "six hours (%s)" % [(e["pool"], e.get("free_gb")) for e in low])
del ev3[:]
dm.prev_pools, dm.started = None, t3 + 4500
dm.evaluate(s3(t3 + 4600, pools=(DATA, EXT)))        # within the first two minutes after a start: what is there
dm.evaluate(s3(t3 + 4610, pools=(DATA,)))
dm.started = t3
dm.evaluate(s3(t3 + 4700, pools=(DATA, EXT)))
dm.evaluate(s3(t3 + 5100, pools=(DATA, dict(EXT, watch=True))))
dm.evaluate(s3(t3 + 5500, pools=(DATA,)))
dm.evaluate(s3(t3 + 5530))                           # a sample without its disks block: no news
for i, there in enumerate([1, 0, 1, 0, 0, 0]):       # a mount that flaps: told at once, then once after a quiet time
    dm.evaluate(s3(t3 + 5900 + 30 * i if i < 5 else t3 + 6250, pools=(DATA, EXT) if there else (DATA,)))
del dm.prev_pools["data"]
vol = [(e["what"], e["name"], e.get("changes")) for e in kinds3("volume")]
check(vol == [("mounted", "Scratch", None), ("watched", "Scratch", None), ("unmounted", "Scratch", None),
              ("mounted", "Scratch", None), ("unmounted", "Scratch", 3)],
      "events: a disk mounted, watched and gone; none in the first minutes after a start; a flapping mount in one "
      "event after five quiet minutes (%s)" % vol)
del ev3[:]
dm2 = oomphd.Daemon()
dm2.event = lambda kind, **kw: ev3.append(dict(kw, kind=kind))
dm2.notify = lambda *a, **kw: None
for i in range(15):                                   # a 1.9.0 sample: no cpu, gpu or disks block
    old3 = {k: v for k, v in s3(t3 + 5000 + 30 * i, disk_free_gb=12.0, unowned_gb=140.0, procs_gb=10.0).items()
            if k not in ("cpu", "disks", "top_cpu", "top_io")}
    dm2.evaluate(old3)
dm2.evaluate(dict(s3(t3 + 5500, unowned_gb=140.0, procs_gb=10.0),
                  gpu=[{"id": "gpu0", "util": 4.0, "src": "clients", "mem_gb": 3.0, "mem_alloc_gb": 11.68}]))
old_low = kinds3("disk_low")
un = kinds3("unowned_memory")
dm2.evaluate(s3(t3 + 5530, pools=(dict(DATA, free_gb=12.0, level="low"),)))    # the disks block back: no second warning
check(len(kinds3("disk_low")) == 1 and len(old_low) == 1 and set(old_low[0]) == {"disk_free_gb", "kind"} and
      not kinds3("thermal", "cpu_saturated", "disk_filling", "volume") and un and "gpu_alloc_gb" not in un[0],
      "events: samples without the new blocks keep the events of 1.9.4, the startup disk's disk_low too (%s)"
      % [e["kind"] for e in ev3])
dm3 = oomphd.Daemon()
dm3.event = lambda kind, **kw: ev3.append(dict(kw, kind=kind))
dm3.notify = lambda *a, **kw: None
del ev3[:]
for i in range(15):
    dm3.evaluate(dict(s3(t3 + 6000 + 30 * i, unowned_gb=140.0, procs_gb=10.0),
                      gpu=[{"id": "gpu0", "util": 4.0, "src": "clients", "mem_gb": 3.0, "mem_alloc_gb": 11.68}]))
un = kinds3("unowned_memory")
check(un and un[0].get("gpu_alloc_gb") == 11.68, "events: unowned memory says how much the GPU has allocated (%s)"
      % (un[0].get("gpu_alloc_gb") if un else None))
check(oomph.notify_text('Vol"ume\\\\ \x1b[2J‮evil\nname', 30) == "Vol ume    [2J evil name" and
      len(oomph.notify_text("x" * 500)) == 200, "notifications: names their owners chose lose quotes, backslashes, control "
      "and direction characters, and are cut (%r)" % oomph.notify_text('Vol"ume\\\\ \x1b[2J‮evil\nname', 30))
# the summary and the report: the GPU's two kinds of figure apart, nothing for samples before 1.9.1
seq3 = []
for i in range(60):
    t = t3 - 3600 + 60 * i
    x = s3(t, busy=2.0 + (i % 10), pools=(dict(DATA, free_gb=60.0 - i / 10.0), EXT))
    x.update(app_gb=10.0, wired_gb=5.0, compressed_gb=3.0, swap_total_gb=0.0, jetsam_kills=0,
             top=[{"pid": 1, "name": "cargo", "mb": 500 + i, "cpu": 6.0, "gpu": 0.5}],
             groups=[{"name": "iTerm2", "mb": 900, "n": 3, "cpu": 6.5}],
             gpu=[{"id": "gpu0", "util": 30.0 + i % 7 if i >= 30 else 80.0 + i % 5, "active": 70.0,
                   "src": "ioreport" if i >= 30 else "clients", "mem_gb": 4.0 + i / 100.0, "mem_alloc_gb": 11.0,
                   "mem_limit_gb": 27.0}],
             top_gpu=[{"pid": 2, "name": "WindowServer", "gpu": 5.0}])
    seq3.append(x)
sm = oomph.summarize(seq3, [])
lx = [dict(seq3[0], os="linux", ram_gb=32.0, app_gb=20.0, wired_gb=2.0, compressed_gb=0.0), dict(seq3[1], os="linux", ram_gb=None),
      {k: v for k, v in dict(seq3[2], os="linux").items() if k != "ram_gb"}]
check(oomph.summarize(lx, []).get("min_available_gb") == 10.0,
      "summary: a Linux sample without a RAM figure after a good one leaves the least available as it was")
olds = [{k: v for k, v in x.items() if k not in ("cpu", "gpu", "disks", "top_cpu", "top_gpu", "top_io")} for x in seq3]
so = oomph.summarize(olds, [])
check(sm["max_cpu_busy"] == 11.0 and sm["cpu_n"] == 14 and sm["max_gpu_busy"] == 84.0 and sm["max_gpu_util"] == 36.0 and
      sm["max_gpu_mem_gb"] == 4.59 and sm["min_free_gb"] == {"data": 54.1, EXT["id"]: 900.0} and
      sm["writers"][0]["name"] == "dd" and sm["top_cpu_at_peak"][0]["name"] == "cargo" and
      sm["top_gpu_at_peak"][0]["name"] == "WindowServer" and sm["process_risers"][0].get("cpu_peak") == 6.0 and
      not {"max_cpu_busy", "max_gpu_util", "max_gpu_busy", "max_gpu_mem_gb", "min_free_gb", "writers"} & set(so) and
      "cpu_peak" not in so["process_risers"][0],
      "summary: the CPU's, the GPU's (busy time and full speed apart, across the change), GPU memory's peaks, the least "
      "free space per disk and the writers; absent, not zero, for older samples")
h_mixed = oomph.render_html(seq3, [], "r")
h_busy = oomph.render_html(seq3[:30], [], "r")
h_old = oomph.render_html(olds, [], "r")
check("<h2>GPU at full speed and busy time (%)" in h_mixed and "<h2>GPU busy time (%)" in h_busy and
      "full speed" not in h_busy.split("Biggest risers")[0] and "Cores busy (of 14)" in h_mixed and
      "GPU memory (GB)" in h_mixed and "working-set limit 27" in h_mixed and "Free space on Data (GB)" in h_mixed and
      "Busiest on the CPU at its peak" in h_mixed and "Writing to disk, peak" in h_mixed and '"cpu":6.0' in h_mixed and
      not any(w in h_old for w in ("Cores busy", "GPU busy", "GPU at full", "Free space on", "Busiest on", '"cpu":')),
      "report: panels for the cores, the GPU in its two wordings, GPU memory against its limit, each watched disk with "
      "its floors; the busiest per resource; CPU and GPU columns in the risers; none of it for older samples")
lines3 = oomph.resource_summary_lines(sm, {"data": "Data"})
check(any(x.startswith("cores: at most 11.0 of 14 busy") for x in lines3) and
      any("% of full speed" in x for x in lines3) and any("speed not reported" in x for x in lines3) and
      any("Data 54.1 GB" in x for x in lines3) and not oomph.resource_summary_lines(so),
      "oomph report: the other resources in words, the GPU's two figures named apart (%s)" % lines3[:2])
ing3 = oomph_sync.Ingest({"now": time.time(), "ram_gb": 8.0})
check(ing3.row(json.dumps({"t": time.time() - 60, "kind": "disk_low", "pool": "vol:x", "free_gb": 900.0}), "events") and
      ing3.row(json.dumps({"t": time.time() - 60, "ram_gb": 8.0, "free_gb": 4.0}), "samples") and
      not ing3.row(json.dumps({"t": time.time() - 60, "ram_gb": 8.0, "free_gb": 900.0}), "samples"),
      "a mirror lets in a disk's event with 900 GB free on an 8 GB machine; a sample's free memory stays bounded")
import oomph_top as _ot  # noqa: E402
words = {k: _ot.event_text(dict(e, kind=k)) for k, e in (
    ("thermal", {"old": 2, "new": 0}), ("cpu_saturated", {"busy": 13.25, "n": 14, "minutes": 12}),
    ("cpu_saturated_cleared", {"minutes": 30}), ("disk_filling", {"mount": "/Volumes/X", "eta_min": 7.4, "rate_gb_min": 3}),
    ("volume", {"pool": "vol:Y", "what": "unwatched"}), ("disk_low", {"disk_free_gb": 3.0}))}
check(words == {"thermal": "thermal heavy → nominal", "cpu_saturated": "cores saturated: 13.2 of 14 busy for 12 min",
                "cpu_saturated_cleared": "cores no longer saturated, after 30 min",
                "disk_filling": "disk filling: /Volumes/X, full in 7 min at 3.0 GB/min", "volume": "disk no longer watched: vol:Y",
                "disk_low": "disk low: 3.0 GB free"} and "disk_filling" in _ot.ALARMING,
      "event words (the app's ChartEvent says the same; the chart vectors hold them together): %s" % words)
odd = os.path.join(tempfile.mkdtemp(prefix="oomph-odd-"), "events.jsonl")
with open(odd, "w") as f:       # odd values in a line cost that line at most, never the list
    for e in ({"kind": "volume", "what": ["x"]}, {"kind": "pressure_change", "old": [1], "new": {}},
              {"kind": "thermal", "old": 1e308, "new": 2}, {"kind": "jetsam", "kills": 2}):
        f.write(json.dumps(dict(e, t=time.time() - 60)) + "\n")
odd_ev, odd_c = _ot.load_events(os.path.dirname(odd), chart=True)
check(len(odd_c) >= 1 and any(t == "2 killed by jetsam" for _, t, _ in odd_ev) and
      _ot.event_text({"kind": "volume", "what": ["x"]}) == "disk changed: ?",
      "event words: a line with odd values (a list for a word) does not take the other events with it (%s)"
      % [x[1] for x in odd_ev])

# --- 1.9.9: the busiest by name with a count, the report's words and clean names, smaller fixes
procs99 = {i: {"pid": i, "name": "yes"} for i in range(100, 114)}
procs99.update({200: {"pid": 200, "name": "cc1plus"}, 201: {"pid": 201, "name": "cc1plus"},
                300: {"pid": 300, "name": "WindowServer"}})
use99 = {i: {"cpu": 0.9} for i in range(100, 114)}
use99.update({200: {"cpu": 1.0}, 201: {"cpu": 0.5}, 300: {"cpu": 0.2}, 999: {"cpu": 5.0}})
cn99 = oomphd.cpu_names(procs99, use99)
check(cn99 == [{"name": "yes", "cpu": 12.6, "n": 14}, {"name": "cc1plus", "cpu": 1.5, "n": 2},
               {"name": "WindowServer", "cpu": 0.2, "n": 1}],
      "sample: cpu_names adds up each name's cores over the whole process table, with a count (%s)" % cn99[:2])
dn99, ev99 = oomphd.Daemon(), []
dn99.event = lambda kind, **kw: ev99.append(dict(kw, kind=kind))
dn99.notify = lambda *a, **kw: None
for i in range(22):
    dn99.evaluate(s3(t3 + 30 * i, busy=13.3, cpu_names=cn99))
sat99 = [e for e in ev99 if e["kind"] == "cpu_saturated"]
check(sat99 and sat99[0]["top"] == {"yes": 12.6, "cc1plus": 1.5, "WindowServer": 0.2} and
      sat99[0]["top_n"] == {"yes": 14, "cc1plus": 2, "WindowServer": 1},
      "events: cpu_saturated names the busiest from the whole process list, by name with a count, not from the "
      "eight rows of top_cpu (%s)" % (sat99[0] if sat99 else None))
sm99 = oomph.summarize([dict(x, cpu_names=cn99) for x in seq3], [])
l99 = oomph.resource_summary_lines(sm99, {"data": "Data"})
check(sm99.get("names_cpu_at_peak", [None])[0] == {"name": "yes", "cpu": 12.6, "n": 14} and
      any("(yes ×14 12.6, cc1plus ×2 1.5, WindowServer 0.2)" in x for x in l99) and
      any("(cargo ×2 9.0)" in x for x in lines3) and any("(WindowServer 5 %)" in x for x in lines3),
      "oomph report, other resources: the busiest grouped by name with a count; an older sample's top_cpu grouped "
      "too (%s | %s)" % ([x for x in l99 if x.startswith("cores")], [x for x in lines3 if x.startswith("cores")]))
vol99 = {"t": t3, "iso": oomphd.now_iso(t3), "kind": "volume", "pool": "vol:5E0C61B2-0F4A-4D1B-9C57-3A1D2B7E9F10",
         "mount": "/Volumes/Datasets", "name": "Datasets", "what": "unmounted"}
check(oomph._event_detail(vol99) == "Datasets unmounted" and
      oomph._event_detail(dict(vol99, name=None, what="watched", changes=3)) == "/Volumes/Datasets watched (3 changes)",
      "oomph report, events: a volume event in words (%r)" % oomph._event_detail(vol99))
rdir = tempfile.mkdtemp(prefix="oomph-report99-")
evil = "ev\x1b]0;owned\x07il\x1b[2J\u202e"
for x in seq3[-20:]:
    y = dict(x, cpu_names=[dict(cn99[0], name="yes" + evil)] + cn99[1:], groups=[{"name": "app" + evil, "mb": 900, "n": 1}])
    with open(os.path.join(rdir, "samples-%s.jsonl" % oomphd.datetime.date.fromtimestamp(y["t"]).isoformat()), "a") as f:
        f.write(json.dumps(y) + "\n")
with open(os.path.join(rdir, "events.jsonl"), "w") as f:
    f.write(json.dumps(dict(vol99, t=seq3[-5]["t"], iso=oomphd.now_iso(seq3[-5]["t"]), name="Data" + evil)) + "\n")
saved_log99, oomph.LOG_DIR = oomph.LOG_DIR, rdir
buf = io.StringIO()
try:
    with redirect_stdout(buf):
        rc = oomph.main(["report", "--last", "2h"])
finally:
    oomph.LOG_DIR = saved_log99
rep99 = buf.getvalue()
check(rc == 0 and not re.search("[\x00-\x09\x0b-\x1f\x7f-\x9f\u202a-\u202e]", rep99) and "yesev?]0;owned?il?[2J? ×14" in rep99
      and "Dataev?]0;owned?il?[2J? unmounted" in rep99,
      "oomph report: names with escape and direction characters reach the terminal cleaned (%r)"
      % [x for x in rep99.splitlines() if "owned" in x][-2:])
check(oomph.term_text("a\u200fb\u061cc\u200ed\ufeff\x1b") == "a?b?c?d??",
      "oomph report: the bidi marks (LRM, RLM, ALM) and a BOM are cleaned too (%r)" % oomph.term_text("a\u200fb\u061c"))
_saved99 = (os.environ.get("OOMPH_LEDGER_PRIVATE"), oomph.LEDGER_DIR)
try:
    oomph.LEDGER_DIR = os.path.join(os.environ["OOMPH_DIR"], "named-ledger")  # a folder named on purpose
    os.environ.pop("OOMPH_LEDGER_PRIVATE", None)
    named = oomph._per_user_ledger()
    os.environ["OOMPH_LEDGER_PRIVATE"] = "1"
    told = oomph._per_user_ledger()
    os.environ["OOMPH_LEDGER_PRIVATE"] = "0"
    off = oomph._per_user_ledger()
finally:
    oomph.LEDGER_DIR = _saved99[1]
    if _saved99[0] is None:
        os.environ.pop("OOMPH_LEDGER_PRIVATE", None)
    else:
        os.environ["OOMPH_LEDGER_PRIVATE"] = _saved99[0]
check(not named and told and not off, "ledger: a sudo caller's child is told that its folder is the per-user default "
      "(OOMPH_LEDGER_PRIVATE=1) and checks it; the variable switches the check on, never off (%s %s %s)" % (named, told, off))
check(oomph._on_ram({"os": "linux", "ram_gb": 0.5, "scope": {"kind": "cgroup", "id": "/x"}}) == "in a cgroup limited to 0.5 GB"
      and oomph._on_ram({"os": "linux", "ram_gb": 2.0, "scope": {"kind": "cgroup", "id": "/x"}}) == "in a cgroup limited to 2 GB"
      and oomph._on_ram({"ram_gb": 36.0}) == "on a Mac with 36 GB RAM",
      "a refusal says 0.5 GB for a 512 MB cgroup, not 0 GB")
now99 = time.time()
fut99 = {"holder": {"pid": 1, "start": 1, "ns": "pid:[4026531999]"}, "state": "granted", "requested": now99 - 60,
         "granted": now99 + 30 * 86400, "seen": now99 + 30 * 86400, "ttl": 1800.0, "expires": now99 + 30 * 86400 + 1800}
check(oomph._holder_gone(fut99, {}, now99) and oomph._holder_gone(dict(fut99, state="queued", granted=None), {}, now99) and
      not oomph._holder_gone(dict(fut99, granted=now99 - 60, seen=now99 - 30, expires=now99 + 1740), {}, now99),
      "a lease of another pid namespace stamped in the future is gone (it would hold its place until then); a "
      "current one is not")


class _VolP:
    mounts = staticmethod(lambda: [])
    mount_key = staticmethod(lambda r: r["mount"])
    disk_pools = staticmethod(lambda recs, facts: ([], []))


vq = oomphd.Volumes(_VolP)
vq.todo = [("/Volumes/Gone", "/dev/disk9s1")]
vq.read()
check(vq.todo == [], "volumes: a mount gone before diskutil was asked about it leaves the queue")
saved_ds, saved_me = oomph._daemon_sample, oomph_measure.measure
oomph._daemon_sample, oomph_measure.measure = (lambda: None), (lambda *a, **k: ({}, {}, {}))
buf = io.StringIO()
try:
    with redirect_stdout(buf):
        oomph.main(["ps", "--gpu"])
finally:
    oomph._daemon_sample, oomph_measure.measure = saved_ds, saved_me
check("every user's processes" in buf.getvalue() and "your own" not in buf.getvalue(),
      "oomph ps --gpu without the logger: the note says the GPU covers every user (%r)" % buf.getvalue().strip()[-90:])
check("`OOMPH top` is a full-screen dashboard for people" in skill and "OOMPH status --json" in skill and
      "OOMPH top --once" in skill, "SKILL.md: oomph top is for people; agents use status --json or top --once")
swift99 = "".join(open(os.path.join(ROOT, "app", n)).read()  # every file build-app.sh compiles
                  for n in sorted(os.listdir(os.path.join(ROOT, "app"))) if n.endswith(".swift"))
gets99 = [m_.start() for m_ in re.finditer(r"Keychain\.get\(", swift99)]
fn99 = swift99.find("func reportToken(")
check(len(gets99) == 1 and fn99 != -1 and fn99 < gets99[0] < swift99.find("\n    }\n", fn99) and
      re.search(r"var aiConnected: Bool \{ aiOn \}", swift99) and "Keychain.get" not in swift99[swift99.find("func loadDraft"):
                                                                                              swift99.find("func fetchOllamaModels")],
      "the app reads the keychain only for a report (reportToken): not to know it is connected, not to fill the dialog")

# --- M6–M8 (1.11.0): every reservation in its agent's colour (D11, 02 §3.8.4); the capsule follows the verdict
slots = lambda leases, hist=(), key="new", now=1e9: oomph.agent_slot(key, leases, list(hist), now)  # noqa: E731
live6 = [{"agent": {"key": "k%d" % i, "slot": i}, "holder": {"pid": 10 + i, "start": 500 - i}} for i in range(6)]
check([slots(live6[:n]) for n in range(6)] == [0, 1, 2, 3, 4, 5],
      "agent slot: the first three agents live at once wear three hues, the next three their lighter steps")
check(slots([live6[1]]) == 0 and slots([live6[0], live6[3]]) == 1,
      "agent slot: a free slot whose hue nobody live wears comes first")
check(slots(live6) == 5, "agent slot: a seventh agent shares the slot whose holder started first")
check(slots([], [{"agent": {"key": "new", "slot": 4}, "ended": 1e9 - 3600}]) == 4 and
      slots([], [{"agent": {"key": "new", "slot": 4}, "ended": 1e9 - 15 * 86400}]) == 0,
      "agent slot: an agent keeps its slot from its records of the last 14 days, not older")
check(slots([], [{"agent": {"key": "old", "slot": 0}, "ended": 1e9 - 60}]) == 1,
      "agent slot: a new agent does not take the colour of one that just finished")
procs_now = P.collect_procs()
sleeper = subprocess.Popen(["/bin/sleep", "120"])
time.sleep(0.2)
try:
    procs_now = P.collect_procs()
    a_me = {"pid": os.getpid(), "start": procs_now.get(os.getpid(), {}).get("start"), "kind": "session", "project": ROOT}
    a_ot = {"pid": sleeper.pid, "start": procs_now.get(sleeper.pid, {}).get("start"), "kind": "session",
            "project": "/tmp/other"}
    ra, rb = oomph.reserve(0.2, "colour A", a_me), oomph.reserve(0.2, "colour B", a_ot)
    led = {x["id"]: x for x in oomph.read_ledger()["leases"]}
    ag = [led.get(x["id"], {}).get("agent") or {} for x in (ra, rb)]
    check(all("slot" in x for x in ag) and ag[0]["slot"] % 3 != ag[1]["slot"] % 3,
          "agent slot: two sessions reserving get two hues, stored in their leases (%s)" % ag)
    with oomph.Ledger() as L:      # a lease of a writer older than 1.11.0: a key and no slot
        for x in L["leases"]:
            if x["id"] == rb["id"]:
                x["agent"] = {"key": x["agent"]["key"]}
    oomph.coordination()
    again = next((x for x in oomph.read_ledger()["leases"] if x["id"] == rb["id"]), {}).get("agent") or {}
    check(again.get("slot") == ag[1].get("slot"), "agent slot: a lease without one gets it from the next evaluation")
    oomph.release(ra["id"])
    rc_ = oomph.reserve(0.2, "colour A again", a_me)
    led = {x["id"]: x for x in oomph.read_ledger()["leases"]}
    check((led.get(rc_["id"], {}).get("agent") or {}).get("slot") == ag[0].get("slot"),
          "agent slot: the same agent's next reservation keeps its colour")
    oomph.release("all", a_me["pid"])
    oomph.release(rb["id"])
    hp = os.path.join(oomph.LEDGER_DIR, "reservations.jsonl")
    recs = [x for x in map(json.loads, open(hp)) if x["id"] in (ra["id"], rb["id"])] if os.path.exists(hp) else []
    check(recs and all((x.get("agent") or {}).get("slot") is not None for x in recs),
          "agent slot: the history log's records carry it (%d records)" % len(recs))
    import oomph_view  # noqa: E402
    sleeper.kill()
    sleeper.wait()
    gone = dict(a_ot, project="/tmp/gone")
    rd = oomph.reserve(0.2, "colour gone", gone)
    with oomph.Ledger() as L:      # an older writer's lease (no slot), its holder gone before anyone evaluates
        for x in L["leases"]:
            if x["id"] == rd["id"]:
                x["agent"] = {"key": x["agent"]["key"]}
    oomph.coordination()
    recs = [x for x in map(json.loads, open(hp)) if x["id"] == rd["id"]] if os.path.exists(hp) else []
    check(recs and recs[-1].get("outcome") == "holder_gone" and (recs[-1].get("agent") or {}).get("slot") is not None,
          "agent slot: a lease retired in the evaluation that would first have given it one still gets one")
    lv = oomph.ledger_view(since=time.time() - 3600)
    seen = {x["id"]: x for x in lv["records"]}
    want = {x["id"]: (x.get("agent") or {}).get("slot") for x in recs}
    merged = {x["id"]: x for x in oomph_view.merge_reservations(lv["records"], {}, time.time())}
    check(rd["id"] in seen and (seen[rd["id"]].get("agent") or {}).get("slot") == want.get(rd["id"])
          and merged.get(rd["id"], {}).get("agent") == want.get(rd["id"])
          and oomph_view.res_role({"rv": True}, merged[rd["id"]]) == "g%d" % want[rd["id"]],
          "agent slot: oomph top's records (ledger_view) keep the agent, so a finished reservation keeps its colour")
finally:
    sleeper.kill()
    sleeper.wait()
base_s = dict(ram_gb=36.0, app_gb=20.0, wired_gb=4.0, compressed_gb=2.0, pressure=1, disk_free_gb=60.0,
              swap_used_gb=0.0, swap_total_gb=0.0)
caps_cases = [({}, "Normal"), ({"pressure": 2}, "Memory tight"), ({"pressure": 4}, "Memory critical"),
              ({"jetsam_kills": 2}, "Memory tight"), ({"app_gb": 29.5}, "Memory tight"),
              ({"unowned_gb": 20.0}, "Memory tight"), ({"disk_free_gb": 12.0}, "Disk low"),
              ({"disk_free_gb": 3.0}, "Disk critical"), ({"disk_free_gb": 3.0, "pressure": 4}, "Memory critical"),
              ({"disk_free_gb": 12.0, "pressure": 2}, "Memory tight"), ({"disk_free_gb": 3.0, "pressure": 2}, "Disk critical"),
              ({"disk_free_gb": 15.0, "swap_used_gb": 5.8, "swap_total_gb": 6.0}, "Memory critical")]
got_caps = [(oomph.capsule(dict(base_s, **c)), oomph.verdict(dict(base_s, **c))) for c, _ in caps_cases]
check([c["text"] for c, _ in got_caps] == [w for _, w in caps_cases],
      "capsule: Normal, Memory tight or critical, Disk low or critical, memory first on a tie (%s)"
      % [c["text"] for c, _ in got_caps])
check(all(c["level"] == v["exit_code"] for c, v in got_caps),
      "capsule: its level is always `oomph check`'s (the chip agrees with the verdict)")

# --- B1 (1.12.0): cores, reserved elastically and admitted per pool (roadmap 02 §6.1, §6.4, §7, §13)
b1_dir = os.path.join(LOG, "ledger-b1")
saved_ld, saved_env_ld, saved_res = oomph.LEDGER_DIR, os.environ["OOMPH_LEDGER_DIR"], oomph.cpu_reservable
oomph.LEDGER_DIR = os.environ["OOMPH_LEDGER_DIR"] = b1_dir  # the refresh child and `oomph run` too
oomph.cpu_reservable = lambda: True  # a machine that measures its cores (a Mac; the stand-in backend elsewhere)
saved_uc = oomph.usable_cores
oomph.usable_cores = lambda: None    # nothing holds this process below the machine's cores
b1 = dict(ram_gb=36.0, app_gb=20.0, wired_gb=4.0, compressed_gb=2.0, pressure=1, disk_free_gb=60.0,
          swap_used_gb=0.0, swap_total_gb=0.0, os="macos", t=time.time(), cpu={"n": 14, "busy": 0.0})
oomph._sample_override = lambda: json.loads(json.dumps(b1))
sleepers = [subprocess.Popen(["/bin/sleep", "120"]) for _ in range(3)]
H = [{"pid": x.pid, "start": None, "kind": "session", "project": "/tmp/b1-%d" % i} for i, x in enumerate(sleepers)]
b1l = lambda rid: next((x for x in oomph.read_ledger()["leases"] if x["id"] == rid), {})  # noqa: E731
b1recs = lambda rid: [json.loads(x) for x in open(os.path.join(b1_dir, "reservations.jsonl"))  # noqa: E731
                      if json.loads(x)["id"] == rid] if os.path.exists(os.path.join(b1_dir, "reservations.jsonl")) else []


def b1_clear():
    for h in H + [me]:
        oomph.release("all", h["pid"])
    b1.update(pressure=1, cpu={"n": 14, "busy": 0.0})
    b1.pop("pools", None)


try:
    check([oomph.parse_cores(x) for x in ("8", "8..8", "1..8", "7", "2.5")] == [(8, 4), (8, 8), (8, 1), (7, 4), (2.5, 1.3)]
          and oomph.cpu_margin(14) == 2 and oomph.cpu_margin(8) == 1 and oomph.cpu_margin(4) == 1,
          "cores: --cpu 8 is 4..8, 8..8 exactly, a fraction keeps one decimal; 2 of 14 and 1 of 8 are kept back")
    # (d) nothing reserved, unreserved load on all 14 cores: granted the minimum at once, with the reason
    b1["cpu"]["busy"] = 14.0
    d = oomph.reserve(0, "busy machine", H[0], cpu=8)
    check(d["status"] == "granted" and d.get("run_with") == {"cpu_cores": 4} and "holds no reservation" in d.get("note", "")
          and d["advice"].startswith("Run with 4 cores (-j4)"),
          "(d) cores busy with unreserved work: cpu 8 granted its minimum of 4 at once, with the note (%s)" % d.get("run_with"))
    lz = b1l(d["id"])
    check(lz.get("v") == 2 and lz["gb"] == oomph.NO_MEM_GB and lz["res"] == {"cpu": {"ask": 8, "min": 4, "got": 4}}
          and lz.get("res_granted") and oomph.no_memory(lz) and oomph._brief(lz, time.time())["gb"] == 0.0,
          "a request for cores alone: a vector lease (v 2), granted by this code, gb only the mirror %s" % oomph.NO_MEM_GB)
    check(type(d["run_with"]["cpu_cores"]) is int and type(d["granted"]["cpu_cores"]) is int
          and all(type(lz["res"]["cpu"][k]) is int for k in ("ask", "min", "got")) and '"cpu_cores": 4}' in json.dumps(d)
          and oomph.parse_cores("2.5")[0] == 2.5, "cores are whole numbers in JSON (4, not 4.0: -j takes integers), "
          "fractions stay fractions")
    import oomph_linux
    import types
    real_plat = oomph._plat
    oomph._plat = types.SimpleNamespace(OS="linux", cpu_ticks=lambda: None, **{
        k: getattr(oomph_linux, k) for k in ("RESERVES_CPU",) if hasattr(oomph_linux, k)})
    try:
        lin_res = saved_res()
        os.environ["OOMPH_CPU_RESERVATIONS"] = "off"
        lin_off = saved_res()
    finally:
        os.environ.pop("OOMPH_CPU_RESERVATIONS", None)
        oomph._plat = real_plat
    check(getattr(oomph_linux, "RESERVES_CPU", False) is True and lin_res and not lin_off,
          "cores are reservable on Linux (1.16.6, G2: its backend opts in); cpu_reservations off switches them off")
    oomph.usable_cores = lambda: 3  # taskset -c 0-2: no more than this process can run is asked
    try:
        u8 = oomph.reserve(0, "capped", H[0], cpu=8)
    finally:
        oomph.usable_cores = saved_uc
    oomph.release(u8.get("id", "r0"))
    check(u8["status"] == "granted" and u8["asked"]["cpu_cores"] == 3 and u8["run_with"]["cpu_cores"] == 3,
          "cores: a request above what this process may use (affinity, a cgroup's quota) asks for that many (%s)"
          % u8.get("asked"))
    check([r.get("res") for r in b1recs(d["id"]) if r.get("event") == "grant"] == [{"cpu": 4}],
          "history log: a grant record with the granted vector")
    oomph.release(d["id"])
    end = [r for r in b1recs(d["id"]) if r.get("event") == "end"]
    check(end and end[-1].get("res") == {"cpu": 4} and end[-1].get("v") == 2, "history log: the end record carries res")
    b1_clear()
    # (e) six of twelve reservable cores granted, 2.1 idle (the logger's figure): cpu 4 gets 2, 8..8 waits
    g6 = oomph.reserve(0, "six", H[0], cpu=6, cpu_min=6)
    b1["pools"] = {"t": time.time(), "cpu": {"cap": 14, "margin": 2, "reserved": 6, "busy": 9.9, "others": 3.9}}
    e4 = oomph.reserve(0, "four", H[1], cpu=4)
    e8 = oomph.reserve(0, "eight exactly", H[1], cpu=8, cpu_min=8)
    check(g6["run_with"] == {"cpu_cores": 6} and e4["status"] == "granted" and e4.get("run_with") == {"cpu_cores": 2}
          and e4.get("asked") == {"cpu_cores": 4, "cpu_min": 2},
          "(e) with 6 of 12 granted and 2.1 idle: cpu 4 (2..4) is granted 2 at once (%s)" % e4.get("run_with"))
    check(e8["status"] == "queued" and e8.get("waiting_on") == ["cpu"] and "cpu_min 4" in e8["advice"]
          and b1l(e8["id"]).get("hold") == ["cpu"],
          "(e) 8..8 waits for cores (waiting_on, hold), and is told it could start now with 4 (%s)" % e8["advice"][:60])
    a2 = oomph.reserve(0.5, "memory meanwhile", H[2])
    check(a2["status"] == "granted", "a memory request passes a request that waits for its turn at the cores")
    b1_clear()
    # (c) behind an exact request that waits under an `oomph run` grant: short of memory and cores
    run12 = oomph.reserve(0, "a run with every core", dict(H[2], kind="run"), cpu=12, cpu_min=12)
    m4 = oomph.reserve(4, "memory held", H[1])
    big = oomph.reserve(20, "big and parallel", H[0], cpu=8, cpu_min=8)
    small = oomph.reserve(2, "small", H[1])
    check(run12["status"] == m4["status"] == "granted" and big["status"] == "queued"
          and big.get("waiting_on") == ["cpu", "ram"] and small["status"] == "granted",
          "(c) a 2 GB request is granted while an earlier one waits, short of memory and of the cores a run holds "
          "(%s, %s)" % (big.get("waiting_on"), small["status"]))
    oomph.release(run12["id"])
    later_m = oomph.reserve(1, "later memory", H[1])
    later_c = oomph.reserve(0, "later cores", H[2], cpu=2)
    lb = b1l(big["id"])
    check(lb.get("waiting_on") == ["ram"] and lb.get("hold") == ["cpu", "ram"] and later_m["status"] == "queued"
          and later_c["status"] == "queued" and later_c.get("waiting_on") == ["cpu"],
          "(c) once the cores are free and it lacks only memory, it holds up memory and the cores it was short of: "
          "no later request takes either (no alternation)")
    oomph.release(m4["id"])
    oomph.release(small["id"])
    lb = b1l(big["id"])
    check(lb.get("state") == "granted" and lb["res"]["cpu"]["got"] == 8 and lb["res"]["ram"] == {"ask": 20, "got": 20}
          and lb["res"]["mem"]["got"] == 20 and lb["gb"] == 20 and "no other work is reserved" in lb.get("note", ""),
          "(c) and then it is granted all at once: memory alone (the note), its 8 cores; the mirrors agree")
    b1_clear()
    # (f) two requests in one pass: the second is not "alone" once the first was granted
    hold2 = oomph.reserve(2, "holds memory", H[2])
    f1, f2 = oomph.reserve(20, "first big", H[0]), oomph.reserve(20, "second big", H[1])
    rel = oomph.release(hold2["id"])
    check(f1["status"] == f2["status"] == "queued" and rel["next_granted"] == [f1["id"]] and b1l(f2["id"])["state"] == "queued",
          "(f) two big requests, one pass: the first is granted alone, the second is not alone after it (%s)"
          % rel["next_granted"])
    b1_clear()
    # memory critical blocks everything; refusals
    b1["pressure"] = 4
    cr = oomph.reserve(0, "cores while critical", H[0], cpu=2)
    check(cr["status"] == "queued" and cr.get("waiting_on") == ["critical"], "memory critical: nothing new starts, "
          "cores neither (%s)" % cr.get("waiting_on"))
    b1_clear()
    rf = oomph.reserve(0, "too many", H[0], cpu=14, cpu_min=13)
    check(rf["status"] == "refused" and "at most 12" in rf["advice"], "refused: a minimum above the cores that can be "
          "reserved (14 less 2) (%s)" % rf["advice"][:70])
    oomph.cpu_reservable = lambda: False
    rf = oomph.reserve(1, "elsewhere", H[0], cpu=2)
    oomph.cpu_reservable = lambda: True
    check(rf["status"] == "refused" and "does not measure" in rf["advice"] and not oomph.read_ledger()["leases"],
          "refused: cores where the machine does not measure them (roadmap §4.4), nothing written")
    # a grant using 13 of its 6 cores: charged 6, the other 7 are others'; others never negative
    g6 = oomph.reserve(0, "six on a tree", H[0], cpu=6, cpu_min=6)
    procs_b1 = P.collect_procs()
    payload = json.dumps({"v": 2, "s": dict(b1, t=time.time()), "procs": [
        dict({k: x[k] for k in oomph.PROC_KEYS if k in x}, **({"cpu": 13.0} if x["pid"] == H[0]["pid"] else {}))
        for x in procs_b1.values()]}, default=str)
    rr = subprocess.run([sys.executable, "-I", "-B", oomph.__file__, "_ledger-refresh"], input=payload,
                        capture_output=True, text=True, env=dict(os.environ), timeout=60)
    snap = (json.loads(rr.stdout or "{}").get("leases") or [{}])[0]
    c6 = b1l(g6["id"]).get("res", {}).get("cpu", {})
    check(rr.returncode == 0 and c6.get("used") == 13.0 and c6.get("peak") == 13.0 and snap.get("cpu") == 6
          and snap.get("cpu_used") == 13.0, "the refresh child (input v2, the logger's rates) charges a grant its "
          "tree's cores and samples the peak; the snapshot carries them (%s, %s)" % (c6, rr.stderr[-200:]))
    pool = oomph.cpu_pool(dict(b1, cpu={"n": 14, "busy": 13.0}), oomph.read_ledger()["leases"], time.time())
    check(pool["others"] == 7.0 and pool["room"] == 6 and pool["idle"] == -1.0,
          "a grant using 13 of its 6 cores: charged 6, others 7, room unchanged by the excess (%s)" % pool)
    blk = oomphd.cpu_pool_block({"n": 14, "busy": 13.0}, [snap])
    blk2 = oomphd.cpu_pool_block({"n": 14, "busy": 3.0}, [snap], blk["others"])
    check(blk == {"cap": 14, "margin": 2, "reserved": 6, "busy": 13.0, "others": 7.0} and blk2["others"] == 3.5
          and oomphd.cpu_pool_block({}, []) is None, "the logger's pools.cpu: others = busy less what grants are charged, "
          "never negative, smoothed by half (%s, %s)" % (blk, blk2))
    # amend per resource
    time.sleep(0.15)
    sh = oomph.amend(g6["id"], cpu=4)
    q8 = oomph.reserve(0, "waits for cores", H[1], cpu=10, cpu_min=10)
    gr = oomph.amend(g6["id"], cpu=6)
    dr = oomph.amend(g6["id"], cpu=0)
    check(sh.get("changed", {}).get("cpu") == [6, 4] and b1l(g6["id"])["res"]["cpu"]["got"] == 4
          and q8["status"] == "queued" and gr["status"] == "refused" and "queued" in gr["advice"]
          and b1l(g6["id"])["res"]["cpu"]["got"] == 4 and dr["status"] == "refused" and "release it instead" in dr["advice"],
          "amend: shrinking cores applies at once; growing while a request for cores waits is refused; a reservation "
          "of cores alone cannot drop them (%s)" % [sh.get("changed"), gr["status"], dr["status"]])
    sh2 = oomph.amend(g6["id"], cpu=2)
    check(b1l(q8["id"]).get("state") == "granted" and sh2.get("available", {}).get("cpu_cores") == 0
          and sum(x["res"]["cpu"]["got"] for x in oomph.read_ledger()["leases"]   # (no state block in ledger.json
                  if x["state"] == "granted" and "cpu" in x.get("res", {})) == 12,  # since 1.16.0: the grants' sum)
          "amend: a shrink hands the cores to the request that waits for them in the same call, and the answer shows "
          "the pool after it (%s)" % sh2.get("available"))
    oomph.release(q8["id"])
    both = oomph.reserve(1, "memory and cores", H[2], cpu=2)
    nomem = oomph.amend(both["id"], gb=0)
    lb = b1l(both["id"])
    check(nomem.get("changed", {}).get("gb") == [1, 0] and lb["gb"] == oomph.NO_MEM_GB and "ram" not in lb["res"]
          and lb["segments"][-1].get("res") == {"cpu": 2}, "amend: a reservation with cores can drop its memory "
          "(gb back to the mirror, the segment says so)")
    nocpu = oomph.amend(both["id"], gb=1, cpu=0)
    lb = b1l(both["id"])
    check(nocpu.get("changed", {}).get("cpu") == [2, 0] and lb["gb"] == 1 and "cpu" not in lb["res"],
          "amend: and back to memory alone, without its cores")
    v1 = oomph.reserve(0.5, "memory, as before", H[1])
    add = oomph.amend(v1["id"], cpu=2)
    check(add["status"] == "refused" and "separately" in add["advice"] and "v" not in b1l(v1["id"])
          and "res" not in b1l(v1["id"]), "amend: a lease of memory alone (1.8's shape) takes no cores: reserve them "
          "separately")
    b1_clear()
    # oomph run: the granted number into {cpu} and the job counts, where not already set
    out_f = os.path.join(LOG, "b1-run.txt")
    os.environ["MAKEFLAGS"] = "-j1"  # already set: kept
    try:
        rc = oomph.main(["run", "--cpu", "2..4", "--for", "b1 run", "--", "/bin/sh", "-c",
                         'echo "{cpu} $OOMPH_CPU_CORES $MAKEFLAGS $CARGO_BUILD_JOBS $OOMPH_RESERVATION" > ' + out_f])
    finally:
        os.environ.pop("MAKEFLAGS", None)
    words = open(out_f).read().split() if os.path.exists(out_f) else []
    check(rc == 0 and words[:4] == ["4", "4", "-j1", "4"] and words[4:5] and re.fullmatch(r"r\d+", words[4]),
          "oomph run --cpu 2..4: the grant in {cpu} and OOMPH_CPU_CORES, CARGO_BUILD_JOBS set, a MAKEFLAGS of "
          "the caller's kept (%s)" % words)
    check(not oomph.read_ledger()["leases"] and oomph.read_ledger()["history"][-1]["res"] == {"cpu": 4},
          "oomph run --cpu: released afterwards, its history keeps the cores")
    # MCP: the tools take vectors
    tl = {t["name"]: t for t in oomph.MCP_TOOLS}
    check({"cpu_cores", "cpu_min"} <= set(tl["reserve_memory"]["inputSchema"]["properties"])
          and tl["reserve_memory"]["inputSchema"]["required"] == ["purpose"]
          and "cpu_cores" in tl["update_reservation"]["inputSchema"]["properties"]
          and "resource" in tl["reservation_history"]["inputSchema"]["properties"],
          "MCP: reserve_memory takes cpu_cores and cpu_min (gb no longer required), update_reservation cpu_cores, "
          "reservation_history a resource")
    mc = oomph._mcp_call("reserve_memory", {"purpose": "mcp cores", "cpu_cores": 6, "wait_s": 0})
    mu = oomph._mcp_call("update_reservation", {"id": mc.get("id", "r0"), "cpu_cores": 3})
    mh = oomph._mcp_call("reservation_history", {"resource": "cpu", "hours": 1})
    mr = oomph._mcp_call("reservations", {})
    check(mc.get("status") == "granted" and mc.get("run_with") == {"cpu_cores": 6} and mc.get("granted") == {"cpu_cores": 6}
          and mu.get("changed", {}).get("cpu") == [6, 3] and mr.get("cpu", {}).get("reserved") == 3
          and mc["id"] in [x["id"] for x in mh["reservations"]] and all("cpu" in x.get("res", {}) for x in mh["reservations"]),
          "MCP: reserve_memory with cpu_cores answers run_with; update_reservation and the history by resource "
          "(%s)" % mc.get("run_with"))
    bad = []
    for a in ({"purpose": "x"}, {"purpose": "x", "cpu_min": 2}, {"purpose": "x", "cpu_cores": 2, "cpu_min": 4},
              {"purpose": "x", "cpu_cores": "8"}, {"purpose": "x", "cpu_cores": 2.25}):
        try:
            oomph._mcp_args("reserve_memory", a)
        except oomph.ToolArgError as e:
            bad.append(str(e))
    check(len(bad) == 5, "MCP: reserve_memory refuses no amount, a minimum without cores or above them, cores that are "
          "not a number of cores (%d of 5)" % len(bad))
    oomph._mcp_call("release_memory", {"id": mc.get("id", "r0")})
    if MAC:  # no logger and no busy figure: an elastic request measures a quarter-second window
        b1.pop("cpu")
        w = oomph.reserve(0, "measured", H[0], cpu=2)
        check(w["status"] == "granted" and w.get("window_s") == 0.25, "no logger: an elastic request measures how busy "
              "the cores are in a quarter-second window, and says so (%s)" % w.get("window_s"))
        w2 = oomph.reserve(0, "measured", H[0], cpu=2, ticket=w["id"])
        check(w2["status"] == "granted" and "window_s" not in w2 and oomph._to_weigh(None)
              and not oomph._to_weigh(w["id"]), "no logger: a granted ticket's re-poll (an extension) measures no window")
        b1_clear()
        # the logger: pools in current.json (not in the samples), the grant's cores in the snapshot
        g = oomph.reserve(0, "logger sees cores", {"pid": os.getpid(), "start": None, "kind": "process", "project": ROOT},
                          cpu=2)
        oomph._sample_override = None
        dd3 = oomphd.Daemon()
        dd3.notify = lambda *a: None
        dd3.ledger.FORCE_EVERY = 0
        dd3.ledger.start()
        for _ in range(3):
            n0 = dd3.ledger.runs
            dd3.sample()
            for _ in range(100):
                if dd3.ledger.runs > n0:
                    break
                time.sleep(0.05)
        s3_ = dd3.sample()
        cur = json.load(open(os.path.join(LOG, "current.json")))
        pc = (cur.get("pools") or {}).get("cpu") or {}
        mine = [x for x in s3_.get("leases", []) if x["id"] == g["id"]]
        check(pc.get("cap") == cur["cpu"]["n"] and pc.get("margin") == oomph.cpu_margin(pc.get("cap") or 1)
              and pc.get("reserved") == 2 and "others" in pc and "pools" not in s3_ and mine and mine[0].get("cpu") == 2
              and "cpu_used" in mine[0], "the logger: pools.cpu in current.json (cap, margin, reserved, busy, others), "
              "not in the samples; the snapshot carries the grant's cores and their use (%s)" % pc)
        oomph.release(g["id"])
finally:
    for x in sleepers:
        x.kill()
        x.wait()
    oomph.LEDGER_DIR, oomph.cpu_reservable, oomph.usable_cores = saved_ld, saved_res, saved_uc
    os.environ["OOMPH_LEDGER_DIR"] = saved_env_ld
    oomph._sample_override = None

# --- B2 (1.12.1): disk space on a volume, by the pool's id; volume_gone (roadmap 02 §4.4, §6.1 to §6.4, §7, §13)
b2_dir = os.path.join(LOG, "ledger-b2")
saved_b2 = (oomph.LEDGER_DIR, os.environ["OOMPH_LEDGER_DIR"], oomph.disk_reservable, oomph.disk_pool_of,
            oomph.live_volumes, oomph.VOLUME_GONE_S)
oomph.LEDGER_DIR = os.environ["OOMPH_LEDGER_DIR"] = b2_dir
SCR = "vol:5E0C61B2-0F4A-4D1B-9C57-3A1D2B7E9F10"
B2_DATA = {"id": "data", "name": "Data", "mount": "/nonexistent-oomph-selftest/data", "dev": "disk3", "fs": "apfs",
           "total_gb": 994.7, "free_gb": 40.0, "roles": ["home", "tmp", "swap"], "watch": True, "low_gb": 20,
           "crit_gb": 5, "level": "ok"}
B2_SCR = {"id": SCR, "name": "Scratch", "mount": "/nonexistent-oomph-selftest/Scratch", "dev": "disk7", "fs": "apfs",
          "total_gb": 1863.0, "free_gb": 912.4, "roles": [], "kind": "external", "watch": False}
b2 = dict(ram_gb=36.0, app_gb=20.0, wired_gb=4.0, compressed_gb=2.0, pressure=1, disk_free_gb=40.0,
          swap_used_gb=0.0, swap_total_gb=0.0, os="macos", t=time.time(), cpu={"n": 14, "busy": 0.0},
          disks=[dict(B2_DATA), dict(B2_SCR)])
oomph._sample_override = lambda: json.loads(json.dumps(b2))
B2_PATHS = {"/tmp/b2-data": B2_DATA, "/tmp/b2-scratch": B2_SCR}


def b2_pool_of(path, s):  # the stand-in for the mount table: two pools, and a disk image the logger ignores
    if path == "/tmp/b2-ram":
        return None, oomph.RAM_DISK, None
    if path == "/tmp/b2-image":
        return None, "/tmp/b2-image is on b2-image, which oomph does not record (disk image)", None
    p = next((x for x in s.get("disks") or () if x["id"] == B2_PATHS.get(path, B2_DATA)["id"]), None)
    return (dict(p), None, None) if p else (None, "%s: No such file or directory" % path, None)


oomph.disk_reservable = lambda: True
oomph.disk_pool_of = b2_pool_of
oomph.live_volumes = lambda: (json.loads(json.dumps(b2["disks"])), [])
b2sl = [subprocess.Popen(["/bin/sleep", "120"]) for _ in range(3)]
H2 = [{"pid": x.pid, "start": None, "kind": "session", "project": "/tmp/b2-%d" % i} for i, x in enumerate(b2sl)]
b2l = lambda rid: next((x for x in oomph.read_ledger()["leases"] if x["id"] == rid), {})  # noqa: E731
b2recs = lambda rid: [json.loads(x) for x in open(os.path.join(b2_dir, "reservations.jsonl"))  # noqa: E731
                      if json.loads(x)["id"] == rid] if os.path.exists(os.path.join(b2_dir, "reservations.jsonl")) else []
rram = oomph.reserve(1, "on a RAM disk", H2[0], disk=2, disk_path="/tmp/b2-ram")
check(rram["status"] == "granted" and rram["gb"] == 3.0 and "disk" not in (rram.get("granted") or {}) and
      not any("disk" in (x.get("res") or {}) for x in oomph.read_ledger()["leases"]),
      "disk: a path on a RAM disk (tmpfs) is accepted, its space reserved as memory (1 + 2 GB), no disk part (%s)"
      % {k: rram.get(k) for k in ("status", "gb", "granted")})
oomph.release(rram["id"])
mnt_pool = saved_b2[3]("/mnt/oomph-selftest-nosuch/x", b2)
check(mnt_pool[0] is None and "No such file" in (mnt_pool[1] or ""),
      "disk: a mistyped path under /mnt is not taken for the disk above it (%s)" % (mnt_pool[1],))
plat_saved, saved_tmpdir = sys.platform, os.environ.get("TMPDIR")
try:
    os.environ["TMPDIR"], sys.platform = "/nonexistent-oomph-tmp", "linux"
    lin_tmp = oomph.default_disk_path()
    os.environ["TMPDIR"] = LOG
    lin_tmp2 = oomph.default_disk_path()
finally:
    sys.platform = plat_saved
    if saved_tmpdir is None:
        os.environ.pop("TMPDIR", None)
    else:
        os.environ["TMPDIR"] = saved_tmpdir
check(lin_tmp == ("/var/tmp" if os.path.isdir("/var/tmp") else "/tmp") and lin_tmp2 == LOG,
      "disk: on Linux a request without a path goes to $TMPDIR, else /var/tmp, else /tmp (%s, %s)" % (lin_tmp, lin_tmp2))


def b2_clear():
    for h in H2 + [me]:
        oomph.release("all", h["pid"])
    b2.update(pressure=1, disks=[dict(B2_DATA), dict(B2_SCR)])


try:
    bad = []
    for x in ("0G", "lots", "20G@", "-5G", "nanG", "4M", "0.004G"):
        try:
            oomph.parse_disk(x)
        except ValueError:
            bad.append(x)
    check(oomph.parse_disk("20G") == (20.0, None) and oomph.parse_disk("512M@/Volumes/Scratch") == (0.5, "/Volumes/Scratch")
          and oomph.parse_disk("0M", zero=True) == (0.0, None) and oomph.parse_disk("0.0G", zero=True) == (0.0, None)
          and oomph.parse_disk("11M") == (0.01, None) and len(bad) == 7 and oomph.disk_margin(20) == 25 and oomph.disk_margin(5) == 7.0
          and oomph.disk_floors(B2_SCR) == (20.0, 5.0) and oomph.disk_floors(dict(B2_SCR, total_gb=100)) == (5.0, 1.0),
          "disk: --disk 20G[@PATH]; the margin is the low floor and headroom, 25 GB where the floor is 20 (%s)" % bad)
    # a listed volume, by its id: granted in full, a vector lease without memory, the pool's free space as its base
    g = oomph.reserve(0, "dataset download", H2[0], disk=20, disk_path="/tmp/b2-scratch")
    lz = b2l(g.get("id"))
    dz = lz.get("res", {}).get("disk", {})
    check(g["status"] == "granted" and g.get("granted") == {"disk_gb": 20.0} and g.get("asked", {}).get("disk") == SCR
          and lz.get("v") == 2 and lz["gb"] == oomph.NO_MEM_GB and oomph.no_memory(lz) and dz.get("pool") == SCR
          and dz.get("name") == "Scratch" and dz.get("got") == 20.0 and lz.get("base", {}).get("free_gb") == 912.4
          and "Write at most 20 GB to Scratch" in g["advice"],
          "disk: 20 GB on the Scratch volume, named by its pool id, granted in full; gb only the mirror (%s)"
          % g.get("advice", "")[:60])
    check(g.get("available", {}).get("disk_gb", {}).get(SCR) == round(912.4 - 25 - 20, 1)
          and g.get("available", {}).get("disk_gb", {}).get("data") == 15.0,
          "disk: the answer says what is left to reserve on each pool: free − margin − what grants have not "
          "written (%s)" % g.get("available"))
    check([r.get("res") for r in b2recs(g["id"]) if r.get("event") == "grant"] == [{"disk": 20.0, "disk_pool": SCR}]
          and lz["segments"][0].get("res") == {"disk": 20.0},
          "disk: the grant record and the segment carry the disk part and its pool")
    # refusals: beyond free − margin, an ignored volume, a machine that lists no volumes; nothing written
    n0 = len(oomph.read_ledger()["leases"])
    r1 = oomph.reserve(0, "too big", H2[1], disk=16, disk_path="/tmp/b2-data")
    r2 = oomph.reserve(0, "on an image", H2[1], disk=1, disk_path="/tmp/b2-image")
    oomph.disk_reservable = lambda: False
    r3 = oomph.reserve(1, "elsewhere", H2[1], disk=1)
    oomph.disk_reservable = lambda: True
    check(r1["status"] == r2["status"] == r3["status"] == "refused" and "at most 15 GB can be reserved there"
          in r1["advice"] and "disk image" in r2["advice"] and "list its volumes" in r3["advice"]
          and len(oomph.read_ledger()["leases"]) == n0,
          "disk: refused beyond free − margin (40 − 25), on a volume the logger ignores (with the reason), and where "
          "volumes are not listed; nothing written (%s)" % [r1["advice"][:40], r2["advice"][:40]])
    # too little to keep (rounds to 0.00), a pool id the ledger cannot keep: refused, so nothing jams the line
    t1 = oomph.reserve(0, "tiny", H2[1], disk=0.004, disk_path="/tmp/b2-scratch")
    B2_PATHS["/tmp/b2-odd"] = dict(B2_SCR, id="mnt:/Volumes/My Disk")
    b2["disks"].append(dict(B2_SCR, id="mnt:/Volumes/My Disk", name="My Disk"))
    t2 = oomph.reserve(0, "odd id", H2[1], disk=1, disk_path="/tmp/b2-odd")
    saved_rd = oomph._refuse_disk
    oomph._refuse_disk = lambda *a: None  # the backstop: a lease the reader could not weigh is never written
    t3 = oomph.reserve(0, "odd id, unchecked", H2[1], disk=1, disk_path="/tmp/b2-odd")
    oomph._refuse_disk = saved_rd
    t4 = oomph.reserve(1, "memory after", H2[1])
    check(t1["status"] == t2["status"] == t3["status"] == "refused" and "0.01" in t1["advice"] and "no id" in t2["advice"]
          and "weigh" in t3["advice"] and t4["status"] == "granted" and len(oomph.read_ledger()["leases"]) == n0 + 1,
          "disk: 0.004 GB, a pool whose id the ledger cannot keep: refused, nothing written; memory after them is "
          "granted (%s)" % [t1.get("advice", "")[:50], t2.get("advice", "")[:50], t3.get("advice", "")[:50]])
    oomph.release(t4.get("id", "r0"))
    b2["disks"].pop()
    # admission per pool: a request short of space waits and holds up only that pool
    a = oomph.reserve(0, "first on data", H2[1], disk=10, disk_path="/tmp/b2-data")
    b = oomph.reserve(0, "second on data", H2[1], disk=10, disk_path="/tmp/b2-data")
    m = oomph.reserve(1, "memory meanwhile", H2[2])
    c3 = oomph.reserve(0, "small, behind it", H2[2], disk=3, disk_path="/tmp/b2-data")
    sc = oomph.reserve(0, "other volume", H2[2], disk=3, disk_path="/tmp/b2-scratch")
    check(a["status"] == "granted" and b["status"] == "queued" and b.get("waiting_on") == ["disk:data"]
          and "5.0 GB can be reserved there" in b["advice"] and m["status"] == "granted" and c3["status"] == "queued"
          and c3.get("waiting_on") == ["disk:data"] and sc["status"] == "granted",
          "disk: 10 + 10 GB on a pool with 15 to reserve: the second waits for disk:data; memory and another volume "
          "pass it, a smaller request on the same pool does not (%s)" % [b.get("waiting_on"), c3.get("waiting_on")])
    rel = oomph.release(a["id"])
    check(b2l(b["id"]).get("state") == b2l(c3["id"]).get("state") == "granted" and b["id"] in rel["next_granted"],
          "disk: a release hands the space to those in line, in their order (%s)" % rel["next_granted"])
    b2_clear()
    # the shared drop (02 §6.3): Σ used over a pool never exceeds what the pool lost; no credit without own writes
    now = time.time()
    t0 = now - 60

    def b2lease(rid, watch, got, gt):
        return {"id": rid, "state": "granted", "gb": oomph.NO_MEM_GB, "v": 2, "watch": watch, "granted": gt,
                "res": {"disk": {"ask": got, "got": got, "pool": SCR, "used": 0.0, "peak": 0.0, "w": 0.0, "wt": gt}},
                "base": {"free_gb": 912.4}}
    procs2 = {11: {"pid": 11, "ppid": 1}, 12: {"pid": 12, "ppid": 1, "w": 512.0}, 13: {"pid": 13, "ppid": 12, "w": 0.0}}
    L2 = {"leases": [b2lease("ra", 11, 20.0, t0), b2lease("rb", 12, 20.0, t0 + 1)]}
    s2 = dict(b2, disks=[dict(B2_DATA), dict(B2_SCR, free_gb=882.4)])
    oomph._charge_disk(L2, s2, procs2, oomph._children(procs2), now)
    da, db = (x["res"]["disk"] for x in L2["leases"])
    check(da["used"] == 0.0 and da["w"] == 0.0 and db["w"] == 29.5 and db["used"] == 20.0 and db["peak"] == 20.0,
          "disk: the pool lost 30 GB; a grant whose tree wrote nothing is charged nothing, the writer its 20 "
          "(%s, %s)" % (da, db))
    procs2[11]["w"] = 512.0
    for x in L2["leases"]:
        x["res"]["disk"].update(w=0.0, wt=t0 + 1)
    oomph._charge_disk(L2, s2, procs2, oomph._children(procs2), now)
    da, db = (x["res"]["disk"] for x in L2["leases"])
    view2 = oomph.disk_view(s2, L2["leases"])[0][SCR]
    check(da["used"] + db["used"] == 30.0 and da["used"] == 20.0 and round(view2["left"], 1) == 847.4,
          "disk: both wrote 30 GB, the pool lost 30: Σ used is 30, never 60, and what is left counts the 10 "
          "not yet written (%s, %s)" % (da.get("used"), db.get("used")))
    # the refresh child (the logger's rates): it charges a grant's writes; the snapshot carries the disk part
    gd = oomph.reserve(0, "writes", H2[0], disk=5, disk_path="/tmp/b2-scratch")
    procs_b2 = P.collect_procs()
    payload = json.dumps({"v": 2, "s": dict(b2, t=time.time()), "procs": [
        dict({k: x[k] for k in oomph.PROC_KEYS if k in x}, **({"cpu": 0.5, "w": 100.0} if x["pid"] == H2[0]["pid"] else {}))
        for x in procs_b2.values()]}, default=str)
    time.sleep(0.25)
    rr = subprocess.run([sys.executable, "-I", "-B", oomph.__file__, "_ledger-refresh"], input=payload,
                        capture_output=True, text=True, env=dict(os.environ), timeout=60)
    snap = [x for x in json.loads(rr.stdout or "{}").get("leases") or [] if x.get("id") == gd.get("id")]
    dd = b2l(gd.get("id")).get("res", {}).get("disk", {})
    check(rr.returncode == 0 and dd.get("w", 0) > 0 and dd.get("wt", 0) > dd.get("w", 0) and snap and snap[0].get("disk") == 5.0
          and snap[0].get("disk_pool") == SCR and "disk_used" in snap[0],
          "disk: the refresh child counts the tree's writes from the logger's rates; the sample's lease carries "
          "the disk, its pool and its use (%s, %s)" % (dd, rr.stderr[-200:]))
    check(oomph.sample_leases([{"id": "r1", "state": "granted", "gb": 0.0, "disk": 5.0, "disk_pool": "vol:\x1b[2J"},
                               {"id": "r2", "state": "granted", "gb": 0.0, "disk": 5.0, "disk_pool": "x" * 81}])
          == [{"id": "r1", "state": "granted", "gb": 0.0, "purpose": "?", "project": None, "disk": 5.0},
              {"id": "r2", "state": "granted", "gb": 0.0, "purpose": "?", "project": None, "disk": 5.0}],
          "disk: a pool id from the shared ledger reaches the sample only as printable text of at most 80")
    b2_clear()
    # volume_gone: unplugged, the reservation ends; remounted in time (even at another mount point), it stays
    oomph.VOLUME_GONE_S = 1.0
    v1 = oomph.reserve(0, "on the volume", H2[0], disk=20, disk_path="/tmp/b2-scratch")
    b2["disks"] = [dict(B2_DATA)]  # unplugged
    oomph.reserve(0.5, "someone evaluates", H2[1])
    miss = b2l(v1["id"]).get("res", {}).get("disk", {}).get("missing")
    b2["disks"] = [dict(B2_DATA), dict(B2_SCR, mount="/Volumes/Scratch 1")]  # back, at another mount point
    time.sleep(1.1)
    oomph.reserve(0.5, "someone evaluates", H2[1])
    lv = b2l(v1["id"])
    check(miss and lv.get("state") == "granted" and "missing" not in lv["res"]["disk"],
          "volume_gone: a pool missing from the logger's list is marked; back in time (another mount point, the same "
          "id) the reservation stays and the mark is cleared")
    for partial in ({"disks": [dict(B2_DATA)], "disks_partial": True}, {"disks": None}):
        b2.update(partial)
        oomph.reserve(0.5, "someone evaluates", H2[1])
    b2.pop("disks_partial", None)
    check("missing" not in b2l(v1["id"]).get("res", {}).get("disk", {"missing": 1}),
          "volume_gone: a sample without a list of every pool (the system's pool alone, or none) says nothing is gone")
    b2["disks"] = [dict(B2_DATA)]
    oomph.reserve(0.5, "someone evaluates", H2[1])
    m1 = b2l(v1["id"]).get("res", {}).get("disk", {}).get("missing")
    time.sleep(1.2)  # nothing evaluated for longer than the grace (the Mac slept): it starts again
    oomph.reserve(0.5, "someone evaluates", H2[1])
    lw = b2l(v1["id"])
    check(m1 and lw.get("state") == "granted" and lw["res"]["disk"].get("missing", 0) > m1,
          "volume_gone: after a gap in evaluating longer than the grace (a sleep), the grace starts again")
    for _ in range(3):
        time.sleep(0.4)
        oomph.reserve(0.5, "someone evaluates", H2[1])
    ends = [r for r in b2recs(v1["id"]) if r.get("event") == "end"]
    gone = oomph._status(oomph.read_ledger(), v1["id"], time.time())
    check(not b2l(v1["id"]) and ends and ends[-1].get("outcome") == "volume_gone"
          and ends[-1].get("res") == {"disk": 20.0, "disk_pool": SCR} and gone.get("outcome") == "volume_gone",
          "volume_gone: unplugged for longer, the reservation ends with outcome volume_gone, its vector in the end "
          "record (%s)" % (ends[-1].get("outcome") if ends else None))
    oomph.VOLUME_GONE_S = saved_b2[5]
    b2_clear()
    # amend per resource: shrink at once, grow only if it fits with nobody queued for the pool, drop, refuse
    g1 = oomph.reserve(0, "amend me", H2[0], disk=10, disk_path="/tmp/b2-data")
    sh = oomph.amend(g1["id"], disk=4)
    qd = oomph.reserve(0, "waits for data", H2[1], disk=12, disk_path="/tmp/b2-data")
    gr = oomph.amend(g1["id"], disk=6)
    check(sh.get("changed", {}).get("disk") == [10.0, 4.0] and b2l(g1["id"])["res"]["disk"]["got"] == 4.0
          and qd["status"] == "queued" and gr["status"] == "refused" and "queued" in gr["advice"]
          and b2l(g1["id"])["res"]["disk"]["got"] == 4.0,
          "amend: shrinking disk space applies at once; growing while a request for that pool waits is refused "
          "(%s)" % [sh.get("changed"), gr["status"]])
    dr = oomph.amend(g1["id"], disk=0)
    both = oomph.reserve(1, "memory and disk", H2[2], disk=2, disk_path="/tmp/b2-scratch")
    nod = oomph.amend(both["id"], disk=0)
    old = oomph.reserve(0.5, "memory alone", H2[2])
    add = oomph.amend(old["id"], disk=2)
    check(dr["status"] == "refused" and "release it instead" in dr["advice"] and nod.get("changed", {}).get("disk")
          == [2.0, 0] and "disk" not in b2l(both["id"])["res"] and b2l(both["id"])["gb"] == 1
          and add["status"] == "refused" and "separately" in add["advice"] and "res" not in b2l(old["id"]),
          "amend: a reservation of disk alone cannot drop it; one with memory can; one of memory alone takes none")
    b2_clear()
    both = oomph.reserve(1, "memory and disk", H2[2], disk=2, disk_path="/tmp/b2-scratch")
    tiny = oomph.amend(both["id"], disk=0.004)
    outs = []
    for x in ("4M", "0M"):
        buf, err = io.StringIO(), io.StringIO()
        with redirect_stdout(buf), redirect_stderr(err):
            outs.append(oomph.main(["amend", both["id"], "--disk", x]))
    check(tiny["status"] == "refused" and b2l(both["id"])["res"].get("disk", {}).get("ask") is None and outs == [2, 0],
          "amend: 0.004 GB of disk is refused, not kept as none; `--disk 4M` is a usage error, `--disk 0M` drops it "
          "(%s, %s)" % (tiny.get("advice", "")[:50], outs))
    b2_clear()
    both = oomph.reserve(1, "memory and disk", H2[2], disk=2, disk_path="/tmp/b2-scratch")
    nom = oomph.amend(both["id"], gb=0)
    lb = b2l(both["id"])
    check(nom.get("changed", {}).get("gb") == [1, 0] and lb["gb"] == oomph.NO_MEM_GB and "ram" not in lb["res"]
          and lb["segments"][-1].get("res") == {"disk": 2.0}, "amend: a reservation with disk space can drop its memory")
    b2_clear()
    # weighing: a disk part this code cannot read holds the line, as a later writer's lease does
    check(not oomph.weighable({"v": 2, "gb": 0.01, "state": "queued", "res": {"disk": {"ask": 5}}})
          and oomph.weighable({"v": 2, "gb": 0.01, "state": "queued", "res": {"disk": {"ask": 5, "pool": "data"}}})
          and oomph.lease_need({"v": 2, "gb": 0.01, "res": {"disk": {"ask": 5, "pool": "data"}}}) == {"disk:data": (5, 5)},
          "disk: a lease's disk part needs its pool to be weighed; it asks for disk:<pool id>")
    # oomph run --disk: OOMPH_DISK_GB, the history keeps the disk part
    out_f = os.path.join(LOG, "b2-run.txt")
    rc = oomph.main(["run", "--disk", "2G@/tmp/b2-scratch", "--for", "b2 run", "--", "/bin/sh", "-c",
                     'echo "$OOMPH_DISK_GB $OOMPH_RESERVATION" > ' + out_f])
    words = open(out_f).read().split() if os.path.exists(out_f) else []
    check(rc == 0 and words[:1] == ["2"] and not oomph.read_ledger()["leases"]
          and oomph.read_ledger()["history"][-1].get("res") == {"disk": 2.0, "disk_pool": SCR},
          "oomph run --disk 2G@PATH: the grant in OOMPH_DISK_GB; released afterwards, its history keeps the disk (%s)" % words)
    # the CLI: what is not a disk size is refused, a new volume on amend too
    for args in (["reserve", "--disk", "lots", "--for", "x"], ["reserve", "--disk", "20G@", "--for", "x"],
                 ["amend", "r1", "--disk", "5G@/tmp"], ["run", "--disk", "0G", "--", "/usr/bin/true"]):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = oomph.main(args)
        check(rc == 2 and "usage: oomph %s" % args[0] in err.getvalue(), "strict: `oomph %s` exits 2 (%s)" % (
            " ".join(args), (err.getvalue().splitlines() or [rc])[0]))
    out = io.StringIO()
    with redirect_stdout(out):
        rc = oomph.main(["reserve", "--disk", "3G@/tmp/b2-scratch", "--for", "cli disk", "--json"])
    cl = json.loads(out.getvalue() or "{}")
    out2 = io.StringIO()
    with redirect_stdout(out2):
        oomph.main(["reservations"])
    oomph.release(cl.get("id", "r0"))
    check(rc == 0 and cl.get("granted") == {"disk_gb": 3.0} and "3.0G on Scratch" in out2.getvalue(),
          "oomph reserve --disk 3G@PATH --json: granted; `oomph reservations` shows the disk and its volume")
    b2_clear()
    # MCP: the tools take disk_gb and disk_path
    tl = {t["name"]: t for t in oomph.MCP_TOOLS}
    check({"disk_gb", "disk_path"} <= set(tl["reserve_memory"]["inputSchema"]["properties"])
          and "disk_gb" in tl["update_reservation"]["inputSchema"]["properties"]
          and "disk" in tl["reservation_history"]["inputSchema"]["properties"]["resource"]["enum"],
          "MCP: reserve_memory takes disk_gb and disk_path, update_reservation disk_gb, the history resource disk")
    mc = oomph._mcp_call("reserve_memory", {"purpose": "mcp disk", "disk_gb": 4, "disk_path": "/tmp/b2-scratch", "wait_s": 0})
    mu = oomph._mcp_call("update_reservation", {"id": mc.get("id", "r0"), "disk_gb": 3})
    mh = oomph._mcp_call("reservation_history", {"resource": "disk", "hours": 1})
    mr = oomph._mcp_call("reservations", {})
    check(mc.get("status") == "granted" and mc.get("granted") == {"disk_gb": 4.0} and mu.get("changed", {}).get("disk")
          == [4.0, 3.0] and mr.get("disk", {}).get(SCR, {}).get("reserved") == 3.0
          and mc["id"] in [x["id"] for x in mh["reservations"]] and all("disk" in x.get("res", {}) for x in mh["reservations"]),
          "MCP: reserve_memory with disk_gb, update_reservation, reservations (by pool) and the history by resource")
    oomph._mcp_call("release_memory", {"id": mc.get("id", "r0")})
    bad = []
    for a2 in ({"purpose": "x", "disk_path": "/tmp"}, {"purpose": "x", "disk_gb": "5"}, {"purpose": "x", "disk_gb": 0},
               {"purpose": "x", "disk_gb": 2, "disk_path": 5}, {"purpose": "x", "disk_gb": 0.004}):
        try:
            oomph._mcp_args("reserve_memory", a2)
        except oomph.ToolArgError as e:
            bad.append(str(e))
    try:
        oomph._mcp_args("update_reservation", {"id": "r1", "disk_gb": 0.004})
    except oomph.ToolArgError as e:
        bad.append(str(e))
    check(len(bad) == 6, "MCP: reserve_memory refuses a path without disk_gb, a disk_gb that is not a number, 0 or "
          "below 0.01, a path that is not text; update_reservation a disk_gb below 0.01 (%d of 6)" % len(bad))
    b2_clear()
    # resources: disks are reservable, with what is reserved and left
    buf = io.StringIO()
    with redirect_stdout(buf):
        oomph.main(["resources", "--json"])
    rj = json.loads(buf.getvalue())
    check("disk" in rj["reservable"] and all(d["reservable"] for d in rj["disks"])
          and {"left_gb", "reserved_gb", "margin_gb"} <= set(rj["disks"][0]),
          "oomph resources --json: disks are reservable, each with what is reserved and left (%s)" % rj["disks"][:1])
    # without the logger's list: `oomph reservations` reads every pool live; check and the hook never do (02 §7.4)
    held = oomph.reserve(0, "held for the hook", H2[0], disk=2, disk_path="/tmp/b2-scratch")
    asked = []
    oomph.live_volumes = lambda: (asked.append(1), (json.loads(json.dumps([B2_DATA, B2_SCR])), []))[1]
    b2["disks"] = None
    oomph.checked_verdict(s=oomph._sample_override())
    n_check = len(asked)
    cz = oomph.coordination(me["pid"])
    check(held["status"] == "granted" and n_check == 0 and len(asked) == 1 and SCR in cz.get("disk", {}),
          "disk: without the logger's list, check and the hook read no volume; `oomph reservations` reads them live "
          "(%s, %s)" % (n_check, len(asked)))
    b2_clear()
finally:
    for x in b2sl:
        x.kill()
        x.wait()
    (oomph.LEDGER_DIR, os.environ["OOMPH_LEDGER_DIR"], oomph.disk_reservable, oomph.disk_pool_of, oomph.live_volumes,
     oomph.VOLUME_GONE_S) = saved_b2
    oomph._sample_override = None

if MAC:  # the real mount table: any path names its volume; the system's pool and what the logger ignores
    s_ = oomph.live_sample(with_procs=False)
    pd, _, _ = oomph.disk_pool_of(tempfile.gettempdir(), s_)
    _, why_dev, _ = oomph.disk_pool_of("/dev", s_)
    _, why_no, _ = oomph.disk_pool_of("/nonexistent-oomph-path", s_)
    pn, _, _ = oomph.disk_pool_of(os.path.join(tempfile.gettempdir(), "oomph-not-made-yet", "out"), s_)
    _, why_vol, _ = oomph.disk_pool_of("/Volumes/oomph-no-such-volume/out", s_)
    check(pn and pn["id"] == "data" and "No such file" in (why_vol or ""),
          "disk: a folder not made yet is on the volume of the nearest one above it; a volume that is not there is "
          "not the startup disk (%s)" % why_vol)
    check(oomph.disk_reservable() and pd and pd["id"] == "data" and oomph._num(pd["free_gb"], 0)
          and "part of the system" in (why_dev or "") and "No such file" in (why_no or ""),
          "disk: on this Mac the temporary folder is on the system's pool; /dev is ignored, with the reason (%s)" % why_dev)

# --- B3 + T4b (1.12.3): the advice on a grant (over, idle), and a band per reserved resource with its words in the
# terminal (roadmap 02 §3.4.5, §3.4.6, §3.7.6, §3.7.7, §6.3). The app's words are held to these by tools/vectors/chart.json.
sys.path.insert(0, os.path.join(ROOT, "tools"))
import oomph_top as T3  # noqa: E402
import oomph_view as V3  # noqa: E402
import topfixture  # noqa: E402

now3 = time.time()


def b3lease(rid, watch, cpu=None, disk=None, gb=oomph.NO_MEM_GB, granted=None):
    res = {}
    if cpu is not None:
        res["cpu"] = {"ask": cpu, "got": cpu}
    if disk is not None:
        res["disk"] = {"ask": disk, "got": disk, "pool": "data", "w": 0.0, "wt": now3 - 1}
    return {"id": rid, "state": "granted", "gb": gb, "v": 2, "watch": watch, "granted": granted or now3 - 900,
            "res": res, "purpose": "b3 " + rid, "holder": {"pid": watch, "start": 1, "kind": "session"},
            "requested": now3 - 900, "base": {"free_gb": 100.0}}


procs3 = {21: {"pid": 21, "ppid": 1, "cpu": 9.0}, 22: {"pid": 22, "ppid": 1, "cpu": 0.2}, 23: {"pid": 23, "ppid": 1}}
L3 = {"leases": [b3lease("ro", 21, cpu=6), b3lease("ri", 22, cpu=8)]}
oomph._charge_cpu(L3, procs3, oomph._children(procs3), now3 - 700)
first = [dict(x["res"]["cpu"]) for x in L3["leases"]]
oomph._charge_cpu(L3, procs3, oomph._children(procs3), now3 - 650)
second = [dict(x["res"]["cpu"]) for x in L3["leases"]]
oomph._charge_cpu(L3, procs3, oomph._children(procs3), now3)
third = [dict(x["res"]["cpu"]) for x in L3["leases"]]
check("flag" not in first[0] and first[0].get("over_n") == 1 and second[0].get("flag") == "over"
      and second[0].get("over_t") == first[0].get("over_t") and "flag" not in second[1] and third[1].get("flag") == "idle"
      and third[1].get("low_t") == first[1].get("low_t") and oomph.advice_flags(L3["leases"][0])["cpu"][0] == "over",
      "advice: cores used at more than 1.25 × the grant are `over` from the second evaluation on, under 10 %% for ten "
      "minutes `idle`, each since when it began (%s)" % [first[0].get("over_n"), second[0].get("flag"), third[1].get("flag")])
procs3[21]["cpu"], procs3[22]["cpu"] = 6.5, 2.0
oomph._charge_cpu(L3, procs3, oomph._children(procs3), now3 + 5)
calm = [x["res"]["cpu"] for x in L3["leases"]]
check(not any(set(c) & {"flag", "over_n", "over_t", "low_t", "rate_t"} for c in calm)
      and not oomph.advice_flags(L3["leases"][1]),
      "advice: back within the grant (6.5 of 6 is under 1.25 ×; 2 of 8 is over 10 %), the flags and their counters go")
LT3 = {"leases": [b3lease("rt", 21, cpu=6), b3lease("ru", 22, cpu=6)]}
LT3["leases"][0]["res"]["cpu"].update(second[0])
LT3["leases"][1]["res"]["cpu"].update(flag="over", over_n=3, over_t=now3 - 700)   # no rate_t: an older evaluation's
oomph._advice_stale(LT3, now3 - 650 + 60)
kept = dict(LT3["leases"][0]["res"]["cpu"])
oomph._advice_stale(LT3, now3 - 650 + oomph.ADVICE_STALE_S + 1)
check(kept.get("flag") == "over" and kept.get("rate_t") == round(now3 - 650, 1)
      and not set(LT3["leases"][0]["res"]["cpu"]) & set(oomph.ADVICE_FIELDS)
      and not set(LT3["leases"][1]["res"]["cpu"]) & set(oomph.ADVICE_FIELDS) and not oomph.advice_flags(LT3["leases"][0]),
      "advice the logger no longer rates (it stopped, the pool left the sample) is dropped after %d s: no stale "
      "'over on CPU since …'" % oomph.ADVICE_STALE_S)
D3 = {"leases": [b3lease("rd", 23, disk=5.0)]}
s3_ = {"disks": [{"id": "data", "name": "Data", "free_gb": 90.0, "total_gb": 500.0, "watch": True}]}
procs3[23]["w"] = 1024.0 * 6 / 120.0  # 6 GB over the longest interval counted
oomph._charge_disk(D3, s3_, procs3, oomph._children(procs3), now3 + 300)
dd3 = D3["leases"][0]["res"]["disk"]
check(dd3.get("flag") == "over" and dd3["w"] > dd3["got"] and dd3.get("used") == 5.0,
      "advice: a disk grant whose processes wrote more than it reserved is `over` (%s)" % dd3)
san = oomph._res({"cpu": {"ask": 4, "got": 4, "flag": "on fire", "over_n": -1, "over_t": "x", "low_t": 1e99},
                  "disk": {"ask": 2, "got": 2, "pool": "data", "flag": "over", "over_t": now3}})
check(san["cpu"] == {"ask": 4, "got": 4} and san["disk"]["flag"] == "over",
      "advice: a flag or a counter of the wrong type in the shared ledger is dropped (%s)" % san["cpu"])
LS3 = {"leases": [dict(L3["leases"][0], expires=now3 + 1200, ttl=1800.0, res={"cpu": {"ask": 8, "min": 4, "got": 6,
       "used": 9.1, "flag": "over", "over_n": 3, "over_t": now3 - 60}}), dict(D3["leases"][0], expires=None)],
       "history": [], "state": {}}
st3, br3 = oomph._status(LS3, "ro", now3), oomph._brief(LS3["leases"][0], now3)
st3d = oomph._status(LS3, "rd", now3)
check(st3.get("flags") == {"cpu": "over"} and st3["advice"].startswith("Your processes keep 9.1 cores busy, more than the "
      "6 granted: run with fewer jobs (-j6)") and br3.get("flags") == {"cpu": "over"} and "over on CPU" in oomph._fmt_brief(br3)
      and st3d.get("flags") == {"disk": "over"} and "more than the 5.0 GB reserved" in st3d["advice"],
      "advice: the holder's answer leads with it, the brief and `oomph reservations` name it (%s)" % st3["advice"][:80])
q3 = dict(LS3["leases"][0], state="granted", res_granted=None)
q3.pop("res_granted")
LQ = {"leases": [q3], "history": []}
oomph._normalize(LQ)
check(LQ["leases"][0]["state"] == "queued" and not set(LQ["leases"][0]["res"]["cpu"]) & {"flag", "over_n", "over_t"},
      "advice: a grant put back in the queue (made by older code) loses its advice with its figures")
# the terminal's words (oomph_view): a lease and a record of the resources fixture, through the model
rec3, led3 = topfixture.reservations(topfixture.LIVE_RES, agents=True)
rs3 = V3.merge_reservations(rec3, led3, topfixture.NOW)
by3 = {r["purpose"]: r for r in rs3 if r["ended"] is None}
g3, c3, d3 = by3["gradle assembleDebug"], by3["cargo build --release"], by3["render frames"]
check(g3.get("mem", True) and g3["cpu"] == 6 and g3["flags"]["cpu"][0] == "over" and not c3.get("mem", True)
      and c3["waiting"] == ["cpu"] and d3["pool"] == "vol:4F632FD2" and d3["disk_w"] == 47.0
      and by3["docker build api"]["waiting"] == ["memory"] and not set(by3["pnpm check"]) & {"mem", "cpu", "flags", "rsegs"},
      "the terminal reads a reservation's cores, disk, advice and what it waits for (%s)" % [g3["cpu"], c3["waiting"]])
check(V3.amounts_text(g3, "data") == "6G · 6 cores" and V3.amounts_text(d3, "data") == "40G Scratch"
      and V3.status_text(c3, ["cpu"], "cpu", topfixture.NOW) == "waiting 1 min · for CPU"
      and V3.status_text(g3, ["memory"], "memory", topfixture.NOW) == "over on CPU · using 4.1G · 18m left"
      and V3.status_text(by3["pytest -n 8"], ["cpu"], "cpu", topfixture.NOW) == "idle 12 min · 35m left",
      "a row's amounts and status: chips as text, the flag (on CPU when not the focus), one use figure, the time left")
check(V3.bands(rs3, ["memory", "cpu", "gpu", "disk"], "cpu", "data") == ["cpu", "memory", "disk"]
      and V3.bands(rs3, ["gpu"], "gpu", "data") == [] and V3.bands(rs3, ["disk"], "disk", "vol:none") == []
      and V3.ordered_res(rs3, flags_first=True)[0][0]["purpose"] in ("gradle assembleDebug", "pytest -n 8", "render frames"),
      "bands: of the resources shown those reserved in 14 days, the focus's first; none for the GPU; flagged rows first")
base3, saved3 = tempfile.mkdtemp(prefix="oomph-b3-"), oomph.LEDGER_DIR
try:
    log3, ledd3 = topfixture.write_fixture(os.path.join(base3, "fx"), "resources")
    oomph.LEDGER_DIR = ledd3
    m3 = T3.load_model("6h", topfixture.NOW, log_dir=log3, live=False, rv={"sel": ["memory", "cpu", "disk"], "focus": "memory"})
    m3.update(host="studio", os="macOS")
    fr3 = V3.render(m3, 100, 40, V3.Caps("256", "unicode", "dark"), {"span": "6h"})
    txt3 = "\n".join("".join(c[0] for c in row) for row in fr3.c)
    m4 = T3.load_model("6h", topfixture.NOW, log_dir=log3, live=False, rv={"sel": ["memory"], "focus": "memory"})
    m4.update(host="studio", os="macOS")
    txt4 = "\n".join("".join(c[0] for c in row) for row in V3.render(m4, 100, 40, V3.Caps("256", "unicode", "dark"),
                                                                     {"span": "6h"}).c)
    plain = T3.load_model("6h", topfixture.NOW, log_dir=log3, live=False)
    plain.update(host="studio", os="macOS")
    txt5 = "\n".join("".join(c[0] for c in row) for row in V3.render(plain, 100, 40, V3.Caps("256", "unicode", "dark"),
                                                                     {"span": "6h"}).c)
    cards3 = {}                 # a reservation's card with the resources on (the app's ReservationCard)
    for name in ("cargo build --release", "gradle assembleDebug"):
        r3 = next(r for r in m3["res"] if r["purpose"] == name and r["ended"] is None)
        fc = V3.Frame(100, 40)
        V3.card_res(fc, V3.Caps("256", "unicode", "dark"), V3.GLYPHS["unicode"], m3, r3)
        cards3[name] = "\n".join("".join(c[0] for c in row) for row in fc.c)
finally:
    oomph.LEDGER_DIR = saved3
    shutil.rmtree(base3, ignore_errors=True)
check("Waits for  CPU" in cards3["cargo build --release"] and "Needs" not in cards3["cargo build --release"]
      and "0.0 GB" not in cards3["cargo build --release"] and "Using" in cards3["gradle assembleDebug"]
      and "Cores" in cards3["gradle assembleDebug"],
      "a card with the resources on: a request without memory says what it waits for and no memory figures")
check(" CPU│" in txt3 and "Disk│" in txt3 and "over on CPU" in txt3 and "waiting 1 min · for CPU" in txt3
      and "14 cores · 70 GB disk" in txt3 and m3["tiles"]["cpu"]["queue"] == 1 and m3["tiles"]["memory"]["queue"] == 1,
      "oomph top with the resources on: a band per reserved resource shown (named in the gutter), the rows' flags and "
      "what they wait for, the caption sums the shown resources, each tile counts its own queue")
check("On other resources: 40 GB disk reserved · 1 waiting for CPU" in txt4 and " CPU│" not in txt4
      and "cargo build" not in txt4, "oomph top, Memory alone: no other band; what holds no memory is one line "
      "under the rows")
check(txt5 == txt4, "oomph top's only view (1.16.0): a model given no selection draws the resources view with memory "
      "alone, as a selection of memory does")

# TESTS-4: the sub-suites that share nothing run side by side (each its own folders and ports), taken below in table
# order with their lines printed whole; toptest, sharetest (deadlines) and this file's own timing checks stay alone
POOL = testkit.Pool()
POOL.start("gputest.py", "gpu", timeout=300, drop=("OOMPH_DIR", "OOMPH_LEDGER_DIR", "OOMPH_STATE_DIR", "OOMPH_GPU_RESERVATIONS"))
POOL.start("traffictest.py", "traffic", timeout=300, drop=("OOMPH_DIR", "OOMPH_LEDGER_DIR", "OOMPH_STATE_DIR"))
POOL.start("netrestest.py", "netres", timeout=300, drop=("OOMPH_DIR", "OOMPH_LEDGER_DIR", "OOMPH_STATE_DIR", "OOMPH_NET_RESERVATIONS"))
POOL.start("quotatest.py", "metered", timeout=300, drop=("OOMPH_DIR", "OOMPH_LEDGER_DIR", "OOMPH_STATE_DIR", "OOMPH_NET_RESERVATIONS", "TMPDIR", "XDG_RUNTIME_DIR"))
POOL.start("netviewtest.py", "network view", timeout=300, drop=("OOMPH_DIR", "OOMPH_LEDGER_DIR", "OOMPH_STATE_DIR", "OOMPH_NET_RESERVATIONS", "TMPDIR", "XDG_RUNTIME_DIR"))
POOL.start("nettest.py", "net", timeout=600, drop=("OOMPH_DIR", "OOMPH_LEDGER_DIR"))
POOL.start("reporttest.py", "report", timeout=600, drop_prefix="OOMPH_")
POOL.start("linuxtest.py", "linux", timeout=900, drop_prefix="OOMPH_", keep=("OOMPH_LINUXTEST_STRICT",))


# GPU reservations (1.14, roadmap 02 §6.5.1): the switch, a Mac's GPU, NVIDIA cards as pools (tools/gputest.py)
r = POOL.take("gputest.py", "gpu")
check(r.returncode == 0, "GPU reservations (tools/gputest.py): %s" % r.last())

# internet traffic (NET step N1, 1.15): nettop's and ss's rows, LAN or internet, deltas, identity, networks.json,
# oomph net, ps --net, the network line (tools/traffictest.py)
r = POOL.take("traffictest.py", "traffic")
check(r.returncode == 0, "internet traffic (tools/traffictest.py): %s" % r.last())

# network reservations (NET step N2, 1.15): the pools net.down and net.up, elastic grants, unmanaged ones, the switch
# net_reservations, the network changing under a grant, over and idle, oomph run's limiter flags (tools/netrestest.py)
r = POOL.take("netrestest.py", "netres")
check(r.returncode == 0, "network reservations (tools/netrestest.py): %s" % r.last())

# metered networks (NET step N3, 1.15): the periods, the logger's day counters (netdays.json), net.quota, quota
# admission and amend, oomph net metered, the network line, the hook's line once per session and period, the capsule
r = POOL.take("quotatest.py", "metered")
check(r.returncode == 0, "metered networks (tools/quotatest.py): %s" % r.last())

# how the network is shown (NET step N4, 1.15): the fifth tile in every state, a lease's network parts as rows and a
# band, the scales, the mirror's current sample, oomph top's frames of the network fixture in every glyph set
r = POOL.take("netviewtest.py", "network view")
check(r.returncode == 0, "the network shown (tools/netviewtest.py): %s" % r.last())

# the protocol core: serve --stdio, remote sync --once, coverage, the mirror (tools/nettest.py, a file of its own)
r = POOL.take("nettest.py", "net")
check(r.returncode == 0, "the protocol core (tools/nettest.py): %s" % r.last())

# the connect popover's reading of what is typed or pasted agrees with the CLI's (1.10.2, tools/vectors/connect.json)
r = testkit.run_suite("connectvectors.py", "connect", timeout=60, forward=False)
check(r.returncode == 0, "the popover reads links, codes and addresses as the CLI does (tools/connectvectors.py): %s"
      % ([x for x in r.stdout.splitlines() if "FAIL" in x] or r.stdout.strip().splitlines()[-1:] or [r.stderr[-300:]])[0])

# a tab's link as `oomph top` judges it, and a link live when read never "Not connected" however long ago the read was;
# the strip's drag (tools/vectors/tabs.json)
r = testkit.run_suite("tabvectors.py", "tabs", timeout=60, forward=False)
check(r.returncode == 0, "a tab's link and the strip's drag keep their rules and oomph top's verdict (tools/tabvectors.py): %s"
      % ([x for x in r.stdout.splitlines() if "FAIL" in x] or r.stdout.strip().splitlines()[-1:] or [r.stderr[-300:]])[0])

# a Linux tab (1.13.3, 03 §3.9): the app's words held to the gate and to the logger (tools/vectors/linux.json), and a
# Linux machine mirrored through the real serve and sync as the app draws it: its os and measures, its quiet incidents
# kept quiet, the account that asked on each lease (who · project)
r = testkit.run_suite("linuxvectors.py", "linuxvec", timeout=60, forward=False)
check(r.returncode == 0, "a Linux tab's tiles, kills, quiet incidents and remedies keep the gate (tools/linuxvectors.py): %s"
      % ([x for x in r.stdout.splitlines() if "FAIL" in x] or r.stdout.strip().splitlines()[-1:] or [r.stderr[-300:]])[0])
lfx = os.path.join(tempfile.mkdtemp(prefix="oomph-linux-tab-"), "fx")
r = testkit.run_suite("mirrorfixture.py", "mirror", timeout=120, args=(lfx, "linux", "container"), forward=False,
                      drop=("OOMPH_DIR", "OOMPH_LEDGER_DIR", "OOMPH_MACHINES_DIR"))
try:
    lm = json.load(open(os.path.join(lfx, "mirror", "machine.json")))
    lq = [json.load(open(os.path.join(lfx, "mirror", "log", "incidents", i, "incident.json")))
          for i in os.listdir(os.path.join(lfx, "mirror", "log", "incidents"))]
    ll = json.load(open(os.path.join(lfx, "mirror", "ledger", "ledger.json")))["leases"]
    lmj = json.load(open(os.path.join(lfx, "machines", "machines.json")))["machines"]
except (OSError, ValueError) as e:
    lm, lq, ll, lmj = {}, [], [], []
    print("      linux tab: %s %s" % (e, r.stderr[-300:]))
check(r.returncode == 0 and lm.get("os") == "linux" and lm.get("kind") == "container" and
      (lm.get("measures") or {}).get("zswap") is True and len([i for i in lq if i.get("quiet") is True]) == 3 and
      len([i for i in lq if not i.get("quiet")]) >= 1 and {x.get("user") for x in ll} == {"ada", "kim"} and
      [e["os"] for e in lmj] == ["linux"],
      "a Linux machine mirrored for its tab: os, kind and measures, 3 quiet incidents beside its own, who asked each lease")
# what its tiles read crosses serve, ingest and the mirror: a 2 GB container on a 62.7 GB host (the host's figures are
# more than 16 x the limit), and the stall at a container's limit on the host
try:
    lc = json.load(open(os.path.join(lfx, "mirror", "log", "current.json")))
    lh = [json.loads(x) for n in sorted(os.listdir(os.path.join(lfx, "mirror", "log"))) if n.startswith("samples-")
          for x in (lambda b: gzip.decompress(b) if n.endswith(".gz") else b)(
              open(os.path.join(lfx, "mirror", "log", n), "rb").read()).splitlines()]
    lsy = json.load(open(os.path.join(lfx, "mirror", "sync.json")))
except (OSError, ValueError) as e:
    lc, lh, lsy = {}, [], {}
    print("      linux tab current: %s" % e)
check(lc.get("ram_gb") == 2.0 and (lc.get("scope") or {}).get("host_ram_gb") == 62.7 and
      (lc.get("linux") or {}).get("kswap_total_gb") == 8.0 and (lc.get("daemon") or {}).get("all_procs") is True and
      len(lh) > 100 and all((x.get("scope") or {}).get("host_ram_gb") == 62.7 for x in lh) and
      not any((lsy.get("dropped") or {}).values()),
      "a 2 GB container on a 62.7 GB host mirrored whole: current.json with its scope, its linux block and all_procs, "
      "every history sample with the host's RAM, none dropped (%d samples)" % len(lh))
shutil.rmtree(os.path.dirname(lfx), ignore_errors=True)
lfx = os.path.join(tempfile.mkdtemp(prefix="oomph-linux-tab-"), "fx")
r = testkit.run_suite("mirrorfixture.py", "mirror", timeout=120, args=(lfx, "linux", "limit"), forward=False,
                      drop=("OOMPH_DIR", "OOMPH_LEDGER_DIR", "OOMPH_MACHINES_DIR"))
try:
    lc = json.load(open(os.path.join(lfx, "mirror", "log", "current.json")))
except (OSError, ValueError) as e:
    lc = {}
    print("      linux tab limit: %s %s" % (e, r.stderr[-300:]))
check(r.returncode == 0 and ((lc.get("psi") or {}).get("limit") or {}).get("some") == 97.0 and
      (lc["psi"]["limit"].get("cgroups") or [None])[0] == "docker:9d02c41b (node)" and
      (lc.get("linux") or {}).get("zram_disk_gb") == 0.0,
      "the stall at a container's limit and the linux block cross serve, ingest and the mirror")
shutil.rmtree(os.path.dirname(lfx), ignore_errors=True)

# 1.14.1, hardening: a sample whose disks are not a list fails no check, hook or MCP call; the renders' fixture
# never draws this Mac's own resources switch
hv, herr = None, ""
try:
    hs = dict(oomph.sample(with_procs=False))
    hv = [oomph.checked_verdict(s=dict(hs, disks=x)) for x in (5, "x", {"a": 1}, [None, 3, {"id": 1}])]
except Exception as e:
    herr = repr(e)
check(hv is not None and all(isinstance(v.get("level"), str) and v["resources"].get("disks") == [] for v in hv),
      "check with a sample whose disks are a number, a text, an object or junk: a verdict, no disks, no exception %s" % herr)
rd = next((ast.literal_eval(x.split("=", 1)[1].split("#")[0].strip())
           for x in open(os.path.join(ROOT, "tools", "renderfixture.py"), encoding="utf-8") if x.startswith("DEFAULTS =")), [])
check("-aiOn" in rd and rd[rd.index("-aiOn") + 1] == "NO" and "-resourcesUI" not in rd and "-machinesUI" not in rd,
      "renderfixture pins the AI off (-aiOn NO): never this Mac's own settings; the resources and machines switches "
      "are gone (1.16.0)")

# another machine read here (1.14.2, R2): full samples and incident files, `--machine`, reports drawn here, and the
# gate: a report over hostile strings has only the template's elements (tools/reporttest.py, a file of its own)
r = POOL.take("reporttest.py", "report")
check(r.returncode == 0, "another machine read here (tools/reporttest.py): %s" % r.last())

# Linux for agents (1.9.4): the Linux backend on recorded machines, here too; the exit codes of the CLI on this
# system (the same table on a Mac and on Linux); on Linux the live backend and linux/install.sh (tools/linuxtest.py)
r = POOL.take("linuxtest.py", "linux")
check(r.returncode == 0, "Linux for agents (tools/linuxtest.py): %s" % r.last())

# (after the pooled suites: its deadline checks run on a machine at rest)
# remote machines (1.10.0): the peer gate, pairing and tokens, TLS, the share commands, remote over TCP and ssh,
# the engine (tools/sharetest.py, a file of its own)
r = testkit.run_suite("sharetest.py", "share", timeout=600, drop=("OOMPH_DIR", "OOMPH_LEDGER_DIR", "OOMPH_SHARE_DIR", "OOMPH_MACHINES_DIR"))
check(r.returncode == 0, "remote machines (tools/sharetest.py): %s" % r.last())

# === the end of the sections: _run_sections prints the summary and exits
