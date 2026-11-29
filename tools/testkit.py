"""The suite runner the self-test shares (TESTS-3): a sub-suite runs in its own interpreter, its lines reach the
log as they come (not in bursts at the end), a hang is a failure with the output so far rather than an exception that
takes every later suite's results with it, and each suite says how long it took. Stdlib only, Python 3.9."""
import os
import subprocess
import sys
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FORWARD = ("ok    ", "FAIL  ", "ok   ", "FAIL ", "skip  ", "info  ", "warn  ")


class Result:
    def __init__(self, returncode, stdout, stderr, seconds, timed_out):
        self.returncode, self.stdout, self.stderr = returncode, stdout, stderr
        self.seconds, self.timed_out = seconds, timed_out

    def last(self):
        """The suite's last line (its verdict), or what its stderr ended with."""
        return ((self.stdout.strip().splitlines() or [""])[-1] + self.stderr[-400:]).strip()

    def bad(self, marks=("FAIL",)):
        return [x for x in self.stdout.splitlines() if any(m in x for m in marks)]


class Pool:
    """Suites that share nothing, run side by side (TESTS-4): start() them all, then take() each in table order, which
    waits for it and prints its lines and its timing whole, as if it had run alone."""

    def __init__(self, workers=None):
        import concurrent.futures
        self.ex = concurrent.futures.ThreadPoolExecutor(max_workers=workers or min(4, os.cpu_count() or 2))
        self.futs = {}

    def start(self, tool, label, **kw):
        self.futs[(tool, label)] = self.ex.submit(run_suite, tool, label, quiet=True, **kw)

    def take(self, tool, label):
        r = self.futs.pop((tool, label)).result()
        for line in r.stdout.splitlines():
            if line.startswith(FORWARD):
                print("%9s: %s" % (label, line), flush=True)
        print(r.summary, flush=True)
        return r


def run_suite(tool, label=None, timeout=300, args=(), drop=(), drop_prefix=None, keep=(), forward=True, quiet=False):
    """Run tools/<tool> under this interpreter (-I -B -u) and return a Result. `drop`: variables taken out of the
    environment; `drop_prefix`: every variable with that prefix, except those in `keep`. `label`: forward the
    suite's ok/FAIL/skip lines prefixed with it as they arrive (None: forward nothing). A suite that outlives
    `timeout` is killed and fails, with what it printed until then."""
    env = {k: v for k, v in os.environ.items()
           if k not in drop and not (drop_prefix and k.startswith(drop_prefix) and k not in keep)}
    path = tool if os.path.isabs(tool) else os.path.join(ROOT, "tools", tool)
    t0 = time.time()
    p = subprocess.Popen([sys.executable, "-I", "-B", "-u", path] + list(args), stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, env=env)
    out, err = [], []

    def pump(stream, into, show):
        for raw in iter(stream.readline, b""):
            line = raw.decode("utf-8", "replace")
            into.append(line)
            if show and label is not None and forward and not quiet and line.startswith(FORWARD):
                print("%9s: %s" % (label, line.rstrip("\n")), flush=True)
        stream.close()

    threads = [threading.Thread(target=pump, args=(p.stdout, out, True), daemon=True),
               threading.Thread(target=pump, args=(p.stderr, err, False), daemon=True)]
    for t in threads:
        t.start()
    timed_out = False
    try:
        rc = p.wait(timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        p.kill()
        rc = p.wait()
    for t in threads:
        t.join(5)
    secs = time.time() - t0
    stdout, stderr = "".join(out), "".join(err)
    if timed_out:
        rc = rc or 1
        stderr += "\ntimed out after %d s" % timeout
    res = Result(rc, stdout, stderr, secs, timed_out)
    if label is not None:
        lines = stdout.splitlines()
        n_ok = sum(1 for x in lines if x.startswith("ok "))
        n_skip = sum(1 for x in lines if x.startswith("skip "))
        n_fail = sum(1 for x in lines if x.startswith("FAIL"))
        res.summary = "%9s: %d ok, %d skip, %d FAIL in %.1f s%s" % (label, n_ok, n_skip, n_fail, secs,
                                                                    " (timed out)" if timed_out else "")
        if not quiet:
            print(res.summary, flush=True)
    return res
