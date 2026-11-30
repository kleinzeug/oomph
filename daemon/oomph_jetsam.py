"""A Mac's kill watcher (LOGGER-5, in the logger before 1.16): the unified log streamed for memory kills, launchd's
jetsam exits polled with `log show`. A module of its own, free of ctypes, so that a stand-in for a Mac's backend
(tools/fixtureplat.py, the self-test's portable half on Linux) runs the same watcher; oomph_darwin re-exports it.
Standard library only."""
import os
import re
import subprocess
import time


class KillWatcher:
    """What the unified log says about memory kills, for the logger, with oomph_linux.KillWatcher's interface (start,
    flush once a sample, stop; no `mode` and no containers: the Mac's machine block and quiet incidents are Linux's). Jetsam kills are logged by launchd and ReportSystemMemory, not by the kernel, and a
    low-swap storm is ~1000 lines a minute, so they are counted here and written as one `jetsam` event a sample. A
    `log stream` thread reads ReportSystemMemory's kills, the "out of application memory" dialog and the kernel's low
    swap; a poll thread counts launchd's jetsam exits with `log show` (they are too many to stream), every
    JETSAM_POLL s, every JETSAM_POLL_HOT s while memory is critical or a kill was just reported.

    `trigger(kind, msg)` raises an incident trigger; `event(kind, **fields)` logs an event; `pressure()` is the last
    sample's pressure level; `run(cmd, timeout)` runs `log show` (the logger's own, so its tests can replace it);
    `stream_predicate`, `exit_predicate` and `exit_re` are oomph's (shared with the AI's tools)."""
    REPORT_RE = re.compile(r"Process (.+?) \[(\d+)\] killed by jetsam reason (\S+)")
    TRIGGER_REASONS = {"low-swap", "vm-pageshortage", "vm-thrashing", "vm-compressor-thrashing",
                       "vm-compressor-space-shortage", "fc-thrashing", "zone-map-exhaustion"}
    STORM_KILLS_PER_MIN = 10
    KERNEL_LINES_PER_MIN = 60
    JETSAM_POLL = 60          # s between `log show` queries for launchd's jetsam exits
    JETSAM_POLL_HOT = 10      # ... while memory is critical, or the stream saw a jetsam kill in the last minute

    def __init__(self, trigger, event, pressure, run, stream_predicate, exit_predicate, exit_re):
        import threading
        self.trigger, self.event, self.pressure, self.run = trigger, event, pressure, run
        self.stream_predicate, self.exit_predicate, self.exit_re = stream_predicate, exit_predicate, exit_re
        self.lock = threading.Lock()
        self.kernel_budget = [time.time(), 0]
        self.jet = {"kills": 0, "names": {}, "reasons": {}}
        self.kill_times = []
        self.storm = False
        self.report_trig = False
        self.report_kill_t = 0.0
        self.seen_exits = {}
        self.stopping = False
        self.stream_proc = None

    def start(self):
        import threading
        threading.Thread(target=self.stream_loop, daemon=True).start()
        threading.Thread(target=self.poll_loop, daemon=True).start()
        return self

    def stop(self):
        self.stopping = True
        if self.stream_proc:
            try:
                self.stream_proc.terminate()
            except Exception:
                pass

    def stream_loop(self):
        import json
        while not self.stopping:
            try:
                p = self.stream_proc = subprocess.Popen(["/usr/bin/log", "stream", "--style", "ndjson", "--level", "info",
                                                         "--predicate", self.stream_predicate],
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

    def hot(self, now=None):
        """Whether launchd's jetsam exits are polled every 10 s, not every 60 s: while memory is critical, or the
        stream saw a ReportSystemMemory kill in the last minute (LOGGER-3: each `log show` costs about 1.5 s of CPU,
        and "hot" alone made it 15 % of a core whenever memory was merely tight)."""
        now = time.time() if now is None else now
        return self.pressure() >= 4 or now - self.report_kill_t < 60

    def poll_loop(self):
        since = polled = time.time()
        while not self.stopping:
            time.sleep(self.JETSAM_POLL_HOT)
            now = time.time()
            if now - polled < self.JETSAM_POLL and not self.hot(now):
                continue
            polled = now
            try:
                since = self.poll(since)
            except Exception as e:  # pragma: no cover
                self.event("daemon_error", where="jetsam_poll", error=repr(e))

    def poll(self, since):
        """Count launchd's jetsam exits since `since` with `log show`; returns the next cursor.
        Windows overlap by a few seconds; handle_log drops lines it has already counted."""
        import datetime
        import json
        now = time.time()
        start = datetime.datetime.fromtimestamp(since - 3).strftime("%Y-%m-%d %H:%M:%S")
        out = self.run(["/usr/bin/log", "show", "--style", "ndjson", "--start", start,
                        "--predicate", self.exit_predicate], timeout=120)
        if '"finished"' not in out:
            return since  # timed out or failed: retry the same window next time
        for line in out.splitlines():
            if line.startswith("{") and "eventMessage" in line:
                try:
                    self.handle_log(json.loads(line))
                except ValueError:
                    pass
        return now

    @staticmethod
    def log_time(j, default):
        import datetime
        try:
            return datetime.datetime.strptime(j["timestamp"], "%Y-%m-%d %H:%M:%S.%f%z").timestamp()
        except Exception:
            return default

    def handle_log(self, j):
        msg = (j.get("eventMessage") or "").strip()
        proc = os.path.basename(j.get("processImagePath") or "")
        now = time.time()
        m = self.exit_re.search(msg)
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
                ts = self.log_time(j, now)
                jet["kills"] += 1
                jet["names"][m.group(1)] = jet["names"].get(m.group(1), 0) + 1
                self.kill_times = sorted([x for x in self.kill_times if ts - x <= 60] + [ts])
                recent = [x for x in self.kill_times if ts - x <= 60]
                storm = len(recent) >= self.STORM_KILLS_PER_MIN and not self.storm
                if storm:
                    self.storm = True
            elif r:
                self.report_kill_t = now
                reason = r.group(3)
                jet["reasons"][reason] = jet["reasons"].get(reason, 0) + 1
                report = reason in self.TRIGGER_REASONS and not self.report_trig
                if report:
                    self.report_trig = True
        if m:
            if storm:
                self.trigger("jetsam_storm", "macOS is killing processes for memory (%d jetsam kills in 60 s)" % len(recent))
            return
        if r:
            if report:
                self.trigger("jetsam_report", "Processes killed by jetsam, reason %s" % reason)
            return
        # anything else matched by the predicate (dialog text, kernel low-swap) is rare -> log verbatim
        if now - self.kernel_budget[0] > 60:
            self.kernel_budget = [now, 0]
        self.kernel_budget[1] += 1
        if self.kernel_budget[1] > self.KERNEL_LINES_PER_MIN:
            return
        low = msg.lower()
        trig = "application memory" in low or "low swap" in low
        self.event("log", process=proc, pid=j.get("processID"), msg=msg[:500], trigger=trig)
        if trig:
            self.trigger("dialog" if "application memory" in low else "lowmem", msg[:300])

    def flush(self, level=1, procs=None):
        """Once a sample: the kills counted since the last flush, as one `jetsam` event; {"kills": n}."""
        with self.lock:
            jet = self.jet
            self.jet = {"kills": 0, "names": {}, "reasons": {}}
            if not self.kill_times or time.time() - max(self.kill_times) > 120:
                self.storm = False
            self.report_trig = False
        if jet["kills"] or jet["reasons"]:
            names = sorted(jet["names"].items(), key=lambda kv: -kv[1])[:15]
            self.event("jetsam", kills=jet["kills"], reasons=jet["reasons"], top=dict(names))
        return {"kills": jet["kills"]}
