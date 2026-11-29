"""The refactor's release gates, measured on this Mac's installed oomph (refactor/README.md, "Gates"):

    /usr/bin/python3 -I -B tools/measure.py [--json]

    hook          median wall time of `oomph hook` (the installed /usr/local/bin/oomph), 9 runs
    sample        the logger's own figure for its last sample (current.json daemon.sample_ms), when it reports one
    children      the child processes of the logger's last sample (daemon.children), when it reports them
    share tick    median time of the share server's per-tick read (Server.marks) over the real log, 5 calls
    mcp           phys_footprint of a fresh `oomph mcp` after initialize

Read-only: it reserves nothing, writes nothing outside a temporary folder, and starts no logger."""
import json
import os
import statistics
import subprocess
import sys
import time

OOMPH = "/usr/local/bin/oomph"
LOG = "/Library/Logs/oomph"
LIB = os.path.realpath("/usr/local/libexec/oomph")
PY = "/usr/bin/python3"


def hook_ms(n=9):
    times = []
    for _ in range(n):
        t = time.perf_counter()
        subprocess.run([OOMPH, "hook"], input=b"{}", capture_output=True, timeout=30)
        times.append((time.perf_counter() - t) * 1000)
    return statistics.median(times)


def logger():
    try:
        d = json.load(open(os.path.join(LOG, "current.json"))).get("daemon") or {}
    except (OSError, ValueError):
        d = {}
    return d.get("version"), d.get("sample_ms"), d.get("children")


def share_tick_ms(n=5):
    code = ("import sys, time, statistics; sys.path.insert(0, %r); import oomph_net\n"
            "s = oomph_net.Server(log_dir=%r); s.marks(); ts = []\n"
            "for _ in range(%d):\n    t = time.perf_counter(); s.marks(); ts.append((time.perf_counter() - t) * 1000)\n"
            "print(statistics.median(ts))" % (LIB, LOG, n))
    r = subprocess.run([PY, "-I", "-c", code], capture_output=True, text=True, timeout=120, cwd="/")
    try:
        return float(r.stdout.strip())
    except ValueError:
        return None


def mcp_mb():
    p = subprocess.Popen([OOMPH, "mcp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    try:
        msg = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
               "params": {"protocolVersion": "2024-11-05", "capabilities": {},
                          "clientInfo": {"name": "measure", "version": "1"}}}
        p.stdin.write((json.dumps(msg) + "\n").encode())
        p.stdin.flush()
        p.stdout.readline()
        time.sleep(1.0)
        out = subprocess.run(["/usr/bin/footprint", "-p", str(p.pid)], capture_output=True, text=True).stdout
        for line in out.splitlines():
            if "phys_footprint:" in line:
                v, unit = line.split("phys_footprint:")[1].split()[:2]
                return float(v) * {"KB": 1 / 1024, "MB": 1, "GB": 1024}.get(unit, 1)
        return None
    finally:
        p.kill()
        p.wait()


def main():
    ver, sample, children = logger()
    r = {"logger": ver, "hook_ms": round(hook_ms(), 1), "sample_ms": sample, "children": children,
         "share_tick_ms": share_tick_ms(), "mcp_mb": mcp_mb()}
    r["share_tick_ms"] = round(r["share_tick_ms"], 1) if r["share_tick_ms"] is not None else None
    r["mcp_mb"] = round(r["mcp_mb"], 1) if r["mcp_mb"] is not None else None
    if "--json" in sys.argv:
        print(json.dumps(r))
    else:
        for k, v in r.items():
            print("%-14s %s" % (k, v))


if __name__ == "__main__":
    main()
