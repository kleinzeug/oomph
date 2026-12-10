#!/usr/bin/python3 -I
"""Holds the app's tabs (app/Rules.swift LinkRule, app/PopoverView.swift TabDrop.slot, app/Store.swift Store.moved;
roadmap 01 §3.2–§3.6, §4.4) to `oomph top` and to their rules.

tools/vectors/tabs.json holds inputs and the expected answers: a tab's link (is it live, the opening's step, the glyph:
live, grace, connecting, attention, blocked or not_connected) from status.json as read, when it was read, whether its
pid exists and the opening; where a dragged tab would go in the strip; the tabs' order after the drop. The expected
answers are the app's: `oomph --tab-vectors FILE` runs its own functions over the inputs.

Without the app the answers in the file are held to `oomph top` (a link is live exactly when oomph_view.link_view,
judging status.json at the moment it was read, says so) and to the rules: a link that was live when its status.json
was read is live however long ago that read was (up to 1.16.7 a quiet machine turned "Not connected" between its
samples), and only a link that is not live is ever not_connected; This Mac stays first and takes no drag, and a
drag beside the dragged tab moves nothing.

    tools/tabvectors.py                    the rules and `oomph top` against the file (the self-test runs this)
    tools/tabvectors.py --app BINARY       the app against the file (CI runs this after the build)
    tools/tabvectors.py --app BINARY --write
                                           new inputs (cases below) answered by the app, written to the file;
                                           then run without --app to check them
Exit 0 when everything agrees, 1 when something differs, 2 when it could not run.
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FILE = os.path.join(ROOT, "tools", "vectors", "tabs.json")
sys.path.insert(0, os.path.join(ROOT, "daemon"))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import vectorkit  # noqa: E402

import oomph_view as view  # noqa: E402

GROUPS = ("link", "slot", "moved")
T = 1796917900.0   # an invented moment


def status(state, updated=T - 2, pid=4242, **kw):
    st = {"v": 1, "state": state, "was": None, "since": T - 600, "last_contact": updated, "error": None, "detail": None,
          "attempt": 0, "next_try": None, "connect_ms": 188, "transport": "ssh", "peer": "192.0.2.20", "pid": pid,
          "fast": None, "updated": updated}
    st.update(kw)
    return st


def link(st, read_at=T, now=T, pid_alive=True, ssh=True, opened_at=None, opened_live=False, probe_denied=False, why=""):
    return {"status": st, "read_at": read_at, "now": now, "pid_alive": pid_alive, "ssh": ssh, "opened_at": opened_at,
            "opened_live": opened_live, "probe_denied": probe_denied, "why": why}


def cases():
    links = [
        link(status("live"), why="live, read now"),
        link(status("live"), now=T + 25, why="live when read 25 s ago: a quiet machine between its samples (the bug)"),
        link(status("live", updated=T - 8), now=T + 29, why="read 8 s after a heartbeat, drawn 29 s later"),
        link(status("catching_up"), now=T + 40, why="catching up when read"),
        link(status("live", updated=T - 12), why="followed, but no heartbeat for 12 s when read: silent"),
        link(status("live", updated=T - 10), why="10 s is too old"),
        link(status("live"), pid_alive=False, why="its process is gone"),
        link(status("live", pid=None), why="no pid"),
        link(status("live", pid=0), why="pid 0"),
        link(status("catching_up", updated=T - 30), why="catching up, gone silent: still trying"),
        link(status("connecting", updated=T - 1), why="connecting"),
        link(status("offline", error="timeout", detail="no answer", attempt=2, next_try=T + 4), why="an attempt failed"),
        link(status("offline", error="local_network_denied", fast=True), ssh=False, why="macOS said no"),
        link(status("offline", error="refused", fast=True), ssh=False, probe_denied=True, why="the app's probe said no"),
        link(status("needs_attention", error="ssh", detail="Permission denied"), why="ssh can't sign in"),
        link(status("idle", pid=None, was="needs_attention", error="revoked"), ssh=False, why="idle, was needs attention"),
        link(status("idle", pid=None, was="live", updated=T - 100), opened_at=T - 1, opened_live=True,
             why="an opening's grace (ssh: 1.5 s at least)"),
        link(status("idle", pid=None, was="live", updated=T - 100), opened_at=T - 5, opened_live=True,
             why="an opening, after the grace: Connecting…"),
        link(status("idle", pid=None, was="live", updated=T - 100), opened_at=T - 25, opened_live=True,
             why="an opening, after 20 s (ssh): the verdict"),
        link(status("idle", pid=None, was="live", updated=T - 100), why="nobody follows it, no opening"),
        link(status("idle", pid=None, was="offline", updated=T - 100), opened_at=T - 1, opened_live=False,
             why="an opening of a machine that was not live: no grace"),
        link(status("offline", error="timeout"), opened_at=T - 1, opened_live=True, why="a definite failure ends the opening"),
        link(status("idle", pid=None, was="live", updated=T - 100, connect_ms=2000), ssh=False, opened_at=T - 2.5,
             opened_live=True, why="TCP, a slow last connect: a grace of 3 s"),
        link(status("idle", pid=None, was="live", updated=T - 100, connect_ms=2000), ssh=False, opened_at=T - 3.5,
             opened_live=True, why="TCP, after its grace: Connecting…"),
        link(status("live"), opened_at=T - 1, opened_live=True, now=T + 30, why="live again in the opening"),
        link(None, why="no status.json"),
        link(status("live", updated="soon"), why="a status.json of another shape"),
    ]
    xs = [[0, 70], [72, 160], [162, 240], [242, 330]]
    slots = [dict(x=x, dragged=d, visible=v, frames=f) for (x, d, v, f) in [
        (10, 2, [0, 1, 2, 3], xs), (100, 3, [0, 1, 2, 3], xs), (300, 1, [0, 1, 2, 3], xs), (200, 1, [0, 1, 2, 3], xs),
        (120, 1, [0, 1, 2, 3], xs), (190, 1, [0, 1, 2, 3], xs), (320, 3, [0, 1, 2, 3], xs), (250, 2, [0, 1, 2, 3], xs),
        (80, 0, [0, 1, 2, 3], xs), (100, 5, [0, 1, 2, 3], xs),
        (300, 1, [0, 1, 4, 6], xs), (100, 6, [0, 1, 4, 6], xs)]]
    ids = ["local", "m-a", "m-b", "m-c", "m-d", "m-e", "m-f"]
    moved = [dict(ids=ids[:4], **m) for m in (dict(frm=3, before=1), dict(frm=1, before=4), dict(frm=1, before=3),
                                              dict(frm=2, before=0), dict(frm=0, before=3), dict(frm=2, before=2),
                                              dict(frm=2, before=3), dict(frm=9, before=1))]
    moved += [dict(ids=ids, frm=1, before=7), dict(ids=ids, frm=6, before=4), dict(ids=ids, frm=1, before=5)]
    for m in moved:
        m["from"] = m.pop("frm")
    return {"link": links, "slot": slots, "moved": moved}


def top_live(c):
    """oomph top's answer for the same file: oomph_view.link_view at the moment it read it."""
    st = c["status"]
    pid = st.get("pid") if isinstance(st, dict) else None
    alive = c["pid_alive"] and isinstance(pid, int) and not isinstance(pid, bool) and pid > 0
    return view.link_view({"status": st, "pid_alive": alive, "transport": "ssh" if c["ssh"] else "tcp"},
                          c["read_at"])["live"]


def rules(v):
    """What the answers must say whoever gave them: failure lines."""
    bad = []
    for i, (c, a) in enumerate(zip(v["inputs"]["link"], v["expected"]["link"])):
        live, step, mark = a
        if live != top_live(c):
            bad.append("link case %d (%s): live %s, oomph top says %s" % (i, c["why"], live, top_live(c)))
        st = c["status"] if isinstance(c["status"], dict) else {}
        upd = st.get("updated")
        fresh = (st.get("state") in ("live", "catching_up") and isinstance(upd, (int, float)) and
                 c["read_at"] - upd < 10 and c["pid_alive"] and isinstance(st.get("pid"), int) and st["pid"] > 0)
        if fresh and (not live or mark != "live"):
            bad.append("link case %d (%s): live when read %.0f s before it was drawn, but %s"
                       % (i, c["why"], c["now"] - c["read_at"], mark))
        if mark == "not_connected" and live:
            bad.append("link case %d (%s): not_connected while live" % (i, c["why"]))
    if not any(c["now"] - c["read_at"] >= 20 and a[2] == "live" for c, a in zip(v["inputs"]["link"], v["expected"]["link"])):
        bad.append("no link case drawn long after a read that found it live (the 1.16.7 bug)")
    for i, (c, k) in enumerate(zip(v["inputs"]["slot"], v["expected"]["slot"])):
        at = c["visible"].index(c["dragged"]) if c["dragged"] in c["visible"] else None
        if k is not None and (k < 1 or at is None or c["dragged"] == 0 or k in (at, at + 1)):
            bad.append("slot case %d: %s (before This Mac, beside the tab itself, or a tab that can't be dragged)" % (i, k))
    for i, (c, ids) in enumerate(zip(v["inputs"]["moved"], v["expected"]["moved"])):
        if sorted(ids) != sorted(c["ids"]) or (c["ids"] and ids[0] != c["ids"][0]):
            bad.append("moved case %d: %s (not the same tabs, or This Mac not first)" % (i, ids))
    return bad


def main(argv):
    if "--app" in argv:
        binary = argv[argv.index("--app") + 1]
        inputs = cases() if "--write" in argv else json.load(open(FILE))["inputs"]
        try:
            got = vectorkit.run_app(binary, "--tab-vectors", inputs, timeout=60)
        except RuntimeError as e:
            print("the app could not answer: %s" % e)
            return 2
        if "--write" in argv:
            with open(FILE, "w") as f:
                json.dump({"inputs": inputs, "expected": got}, f, indent=1, ensure_ascii=False, sort_keys=True)
                f.write("\n")
            print("wrote %s" % FILE)
            return 0
        v = json.load(open(FILE))
        bad = rules({"inputs": v["inputs"], "expected": got})
        for b in bad:
            print("FAIL  the app, " + b)
        return 1 if vectorkit.compare(got, v["expected"], GROUPS, "the app") or bad else 0
    v = json.load(open(FILE))
    bad = rules(v) + vectorkit.drifted(v["inputs"], cases(), GROUPS)
    for b in bad:
        print("FAIL  the file, " + b)
    if not bad:
        print("ok    the file keeps the rules and agrees with oomph top (%s)"
              % ", ".join("%d %s" % (len(v["inputs"][g]), g) for g in GROUPS))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
