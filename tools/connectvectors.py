#!/usr/bin/python3 -I
"""Holds the app's connect popover (app/Connect.swift, ConnectInput; roadmap 01 §3.7) to the CLI that
does the connecting (daemon/oomph_sync.py) and to fixed words.

tools/vectors/connect.json holds inputs and the expected answers: what a pasted pairing link names
(target and code), how a typed code reads, which way a text goes (link, ssh, a shared Mac), the
command the SSH step shows, the host a target names, completion over known machines, how long ago
a machine was connected, the popover's message for each answer of `oomph remote add --json`, and what
connect.log keeps of a text (no pairing code in any shape oomph_net.norm_code reads, no link's code).
The expected answers are the app's: `oomph --connect-vectors FILE` runs its own functions over the
inputs. The link, code and kind answers must be the CLI's as well (oomph_sync.parse_link,
oomph_net.norm_code, oomph_sync.parse_target), so the popover never offers what the CLI refuses; and the host
and message answers (oomph_machines.target_host, connect_message's app texts, PARITY-3), so the popover's own copy
of the words is the one table's.

    tools/connectvectors.py                  the CLI against the file (the self-test runs this)
    tools/connectvectors.py --app BINARY     the app against the file (CI runs this after the build)
    tools/connectvectors.py --app BINARY --write
                                             new inputs (cases below) answered by the app, written
                                             to the file; then run without --app to see the CLI agree
Exit 0 when every group agrees, 1 when one differs, 2 when it could not run.
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FILE = os.path.join(ROOT, "tools", "vectors", "connect.json")
sys.path.insert(0, os.path.join(ROOT, "daemon"))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import vectorkit  # noqa: E402

import oomph_net as net  # noqa: E402
import oomph_sync as sync  # noqa: E402

GROUPS = ("link", "code", "kind", "ssh_command", "host", "matches", "ago", "message", "message_shown", "note", "add_reply",
          "log_redact")
CLI_GROUPS = ("link", "code", "kind", "host", "message", "add_reply")   # message, host: PARITY-3 (one table)
# the lines of `oomph remote add --json --ask` the app reads (APP-B-6: AddReply), and fields of another shape
FP = "sha256:" + "ab" * 32
ADD_REPLIES = [
    {"ev": "ask", "known": {"mid": "m-0123456789abcdef", "label": "studio"}}, {"ev": "ask", "known": {"mid": 5}},
    {"ok": True, "new": True, "machine": {"mid": "m-0123456789abcdef", "os": "macos", "name": "studio.local",
                                          "os_version": "macOS 27.2", "ram_gb": 128, "version": "1.16.0"}},
    {"ok": True, "new": False, "machine": {"mid": "m-0123456789abcdef", "os": "linux", "ram_gb": "lots"}},
    {"ok": 1, "machine": {"mid": "m-0123456789abcdef"}}, {"ok": True, "machine": "x"},
    {"ok": False, "error": "needs_code", "fp": FP, "fp_short": "ABAB ABAB ABAB ABAB", "revoked": True},
    {"ok": False, "error": "incompatible", "detail": "1.15.7", "side": "old", "fast": False,
     "message": "studio's oomph is too old for remote access. Update it there."},
    {"ok": False, "error": ["x"], "detail": None, "fast": "yes", "fp": 7}, {}]


def cases():
    links = ["oomph://K7QF-2M9X-D4TR@studio.local:6674", "oomph://k7qf2m9xd4tr@studio.local", "oomph://K7QF-2M9X-D4TR@10.0.4.23/",
             "  oomph://K7QF-2M9X-D4TR@studio:7000  ", "oomph://K7QF-2M9X-D4TR@[fe80::1%en0]:6674", "oomph://K7QF 2M9X D4TR@mini",
             "oomph://O1IL-2M9X-D4TR@studio", "oomph://K7QF-2M9X-D4T@studio", "oomph://K7QF-2M9X-D4TU@studio",
             "oomph://K7QF-2M9X-D4TR@sam@atlas", "oomph://K7QF-2M9X-D4TR@-oProxyCommand=x", "oomph://K7QF-2M9X-D4TR@studio:99999",
             "oomph://K7QF-2M9X-D4TR@studio:", "oomph://K7QF-2M9X-D4TR@a b", "oomph://K7QF-2M9X-D4TR@studio/x",
             "https://K7QF-2M9X-D4TR@studio", "oomph://@studio", "oomph://K7QF-2M9X-D4TR@studio..local",
             "oomph://K7QF-2M9X-D4TR@::1", "oomph://K7QF-2M9X-D4TR@[::1]:6674", "oomph://K7QF-2M9X-D4TR@[nothex]:6674"]
    codes = ["K7QF-2M9X-D4TR", "k7qf 2m9x d4tr", "O1IL00000000", "K7QF2M9XD4T", "K7QF2M9XD4TU", "", "K7QF-2M9X-D4TR-", "ÄBCD-EFGH-JKMN"]
    kinds = ["studio.local", "studio:7000", "10.0.4.23", "sam@atlas", "ssh://atlas", "ssh://sam@atlas:2222", "[fe80::1]:6674",
             "oomph://K7QF-2M9X-D4TR@studio", "render-01"]
    ssh = ["sam@atlas", "ssh://sam@atlas:2222", "ssh://deploy@build-box/", "ann@[fe80::1]:22"]
    hosts = ["studio.local", "studio.local:7000", "[fe80::1%en0]:6674", "sam@atlas", "ssh://sam@atlas:2222", "::1", "render-01"]
    known = [{"mid": "m-7f3a9c1e5b2d4a68", "names": ["studio", "studio.local", "192.168.1.20"]},
             {"mid": "m-5a6b7c8d9e0f1a2b", "names": ["render-01", "render-01.local", "10.0.4.23"]},
             {"mid": "m-1b2c3d4e5f607182", "names": ["Mini CI", "mini-ci", "mini-ci.local", "10.0.4.31"]}]
    matches = [{"text": t, "known": known} for t in ("stu", "STUDIO.L", "10.0.4", "ren", "mini", "x", "", "  stu ", "192.168.1.2")]
    now = 1795180000.0
    ago = [{"t": now - a, "now": now} for a in (0, 90, 120, 3599, 3600, 86399, 86400, 2 * 86400 + 5, 30 * 86400, -50)]
    message = [{"code": c, "target": t, "detail": d, "side": s} for c, t, d, s in (
        ("refused", "studio.local", "", None), ("turned_away", "studio.local:7000", "", None),
        ("local_network_denied", "studio.local", "", None), ("timeout", "10.0.4.23", "", None),
        ("dns", "studoi.local", "", None), ("not_oomph", "studio.local:7000", "", None),
        ("not_oomph", "sam@atlas", "oomph is not installed on atlas", None), ("not_oomph", "sam@atlas", "unknown command", None),
        ("pair_failed", "studio.local", "", None), ("incompatible", "studio.local", "", "old"),
        ("incompatible", "studio.local", "", "new"), ("incompatible", "studio.local", "", None),
        ("too_many", "studio.local", "", None), ("busy", "studio.local", "", None), ("ssh", "sam@atlas", "", None),
        ("identity_changed", "studio.local", "", None), ("revoked", "studio.local", "", None),
        ("bad_address", "a b", "", None), ("ask", "studio.local", "", None), ("closed", "studio.local", "it closed", None))]
    return {"link": [{"s": s} for s in links], "code": [{"s": s} for s in codes], "kind": [{"s": s} for s in kinds],
            "ssh_command": [{"s": s} for s in ssh], "host": [{"s": s} for s in hosts], "matches": matches, "ago": ago,
            "message": message, "message_shown": [dict(code=c, target=t, detail=d, side=None, v=v) for c, t, d, v in SHOWN],
            "note": [{"s": s, "v": v} for s, v in NOTES], "add_reply": [{"line": r} for r in ADD_REPLIES],
            "log_redact": [{"s": s, "keep": k} for s, k in REDACT]}


# the error box with words from elsewhere in it (ConnectInput.message, then noteText; 1.14.1): a typed or pasted target,
# a server's own error message as the detail. `v` must show exactly as it came, never as emphasis, code or a link
SHOWN = [("closed", "studio.local", "**x** `rm -rf` [here](https://evil.example)", "**x** `rm -rf` [here](https://evil.example)"),
         ("timeout", "**studio**", "", "**studio**"),
         ("busy", "`studio`.local", "", "`studio`"),
         ("refused", "_st_udio.local", "", "_st_udio.local"),
         ("ssh", "**sam**@atlas", "", "ssh **sam**@atlas"),
         ("closed", "studio.local", "", "Connecting to studio.local failed.")]


# a note of the popover with a machine's name, label, version or address put in (ConnectInput.md, noteText; 1.14.1):
# it reads as it came, never as a link, emphasis or code
NOTES = [("Forget {}? Its history on this Mac is deleted.", "studio"),
         ("Forget {}? Its history on this Mac is deleted.", "[click here](https://evil.example/x)"),
         ("**Here:** {} reports the same machine id.", "https://evil.example"),
         ("Whoever can sign in to {} can read it.", "sam@evil.example"),
         ("{} no longer knows this Mac.", "www.evil.example"),
         ("{}", "**bold** `code` _it_ <b>x</b> \\ \\* # 1. - [x]"),
         ("{}", "macOS 27.2 · 64 GB · oomph 1.10.2"),
         ("Paired with {}.", "<https://evil.example>"),
         ("{} reports it.", "fe80::1%en0"),
         ("{} reports it.", "mailto:a@b.c")]


# connect.log's redaction (app/ConnectLog.swift): a text, and the words of it that must survive (a host, an error)
REDACT = [("oomph://K7QF-2M9X-D4TR@studio.local:6674", ["@studio.local:6674"]),
          ("OOMPH://k7qf2m9xd4tr@10.0.4.23/", ["@10.0.4.23"]),
          ("oomph://K7QF 2M9X D4TR@mini", ["@mini"]),
          ("oomph://K7QF-2M9X-D4TR", []),
          ("K7QF2M9XD4TR", []), ("k7qf-2m9x-d4tr", []), ("K7QF 2M9X D4TR", []), ("O1IL-2M9X-D4TR", []),
          ("K7QF--2M9X  D4TR", []), ("K7 QF 2M 9X D4 TR", []),
          ("code K7QF-2M9X-D4TR expired", [" expired"]), ("the pairing code K7QF-2M9X-D4TR expired", ["the pairing "]),
          ("pair_failed: K7QF2M9XD4TR@studio", ["pair_failed: ", "@studio"]),
          ("bad code (K7QF-2M9X-D4TR)", ["bad code ("]),
          ("ÄK7QF2M9XD4TRÄ", ["Ä"]),
          ("studio.local", ["studio.local"]), ("sams-macbook-pro.local", ["sams-macbook-pro.local"]),
          ("192.168.1.20:6674", ["192.168.1.20:6674"]), ("fe80::1%en0", ["fe80::1%en0"]),
          ("no answer from studio.local", ["no answer from studio.local"]),
          ("no answer from studio.local within 8 s", ["no answer from studio."]),  # a digit: it errs on taking out
          ("K7QF2M9XD4TU", ["K7QF2M9XD4TU"]), ("K7QF2M9XD4T", ["K7QF2M9XD4T"]), ("XK7QF2M9XD4TR", ["XK7QF2M9XD4TR"]),
          ("K7QF2M 9XD4TR", []), ("K7QF2M9X D4TR", []),
          ('{"code": "K7QF-2M9X-D4TR", "link": "oomph://K7QF-2M9X-D4TR@studio.local", "expires": 1796900600}',
           ['"code": "', '"link": "oomph://…@studio.local"', '"expires": 1796900600']),
          ("", [])]


def code_shaped(s):
    """The parts of `s` the CLI would read as a pairing code (oomph_net.norm_code) in the shapes connect.log takes
    out: whole runs of letters and digits, alone or joined by dashes, or joined by whitespace where they hold a digit
    or are groups of at most four (only digit-free words, one longer than four, joined by spaces stay); and a link's
    code."""
    import re
    if re.search(r"(?i)oomph://(?!…@)[^@/\n]{1,80}@", s):
        return ["a link's code"]
    runs = [(m.start(), m.end()) for m in re.finditer(r"[A-Za-z0-9]+", s)]
    found = []
    for a in range(len(runs)):
        spaced = False
        for b in range(a, len(runs)):
            gap = s[runs[b - 1][1]:runs[b][0]] if b > a else ""
            if not re.fullmatch(r"[-\s]*", gap):
                break
            spaced = spaced or bool(re.search(r"\s", gap))
            w = s[runs[a][0]:runs[b][1]]
            if net.norm_code(w) and not (spaced and any(e - st > 4 for st, e in runs[a:b + 1]) and
                                         not re.search(r"[0-9]", w)):
                found.append(w)
    return found


def redact_rules(v):
    """What connect.log keeps of each text holds no code and keeps the words it must. A list of failures."""
    cases_, answers = v["inputs"].get("log_redact") or [], v["expected"].get("log_redact") or []
    if len(cases_) != len(answers) or not cases_:
        return ["log_redact: answers for every case"]
    return ["log_redact %r: %r" % (c["s"], a) for c, a in zip(cases_, answers)
            if not isinstance(a, str) or code_shaped(a) or any(k not in a for k in c["keep"])]


def note_rules(v):
    """Each note and shown message holds its words exactly as they came and no link. A list of failures."""
    bad = []
    for g in ("note", "message_shown"):
        for c, a in zip(v["inputs"].get(g) or [], v["expected"].get(g) or []):
            if not (isinstance(a, list) and len(a) == 2 and a[1] == 0 and c["v"] in a[0]):
                bad.append("%s %r: %r" % (g, c, a))
        if len(v["expected"].get(g) or []) != len(v["inputs"].get(g) or []) or not v["inputs"].get(g):
            bad.append("%s: answers for every case" % g)
    return bad


def add_reply_answer(r):
    """A remote add line as the app takes it: each field only when it has its type (a number for ram_gb, never a
    bool), else None; in the app's order."""
    def typed(o, k, t):
        x = o.get(k) if isinstance(o, dict) else None
        if t is float:
            return float(x) if isinstance(x, (int, float)) and not isinstance(x, bool) else None
        return x if isinstance(x, t) and (t is not int or not isinstance(x, bool)) else None
    known = r.get("known") if isinstance(r.get("known"), dict) else {}
    m = r.get("machine") if isinstance(r.get("machine"), dict) else {}
    return [typed(r, "ev", str), typed(known, "mid", str), typed(known, "label", str), typed(r, "ok", bool),
            typed(r, "new", bool), typed(m, "mid", str), typed(m, "os", str), typed(m, "name", str),
            typed(m, "os_version", str), typed(m, "ram_gb", float), typed(m, "version", str), typed(r, "error", str),
            typed(r, "detail", str), typed(r, "side", str), typed(r, "fast", bool), typed(r, "fp", str),
            typed(r, "fp_short", str), typed(r, "revoked", bool), typed(r, "message", str)]


def cli_answers(v):
    """What the CLI makes of the same inputs, in the app's shapes."""
    def link(s):
        try:
            t, c = sync.parse_link(s)
            return [t, c]
        except ValueError:
            return None

    def kind(s):
        s = s.strip()
        return "link" if s.startswith("oomph://") else sync.parse_target(s)["transport"]
    return {"link": [link(c["s"]) for c in v["link"]], "code": [net.norm_code(c["s"]) for c in v["code"]],
            "kind": [kind(c["s"]) for c in v["kind"]], "host": [sync.target_host(c["s"]) for c in v["host"]],
            "message": [sync.connect_message(c["code"], c["target"], c["detail"], c["side"], brand=sync.oomph.BRAND)
                        for c in v["message"]],
            "add_reply": [add_reply_answer(c["line"]) for c in v.get("add_reply") or []]}


def app_answers(binary, inputs):
    try:
        return vectorkit.run_app(binary, "--connect-vectors", inputs, timeout=60)
    except RuntimeError as e:
        print("the app could not answer: %s" % e)
        return None


compare = vectorkit.compare


def main(argv):
    if "--app" in argv:
        binary = argv[argv.index("--app") + 1]
        if "--write" in argv:
            inputs = cases()
            got = app_answers(binary, inputs)
            if got is None:
                return 2
            json.dump({"inputs": inputs, "expected": got}, open(FILE, "w"), indent=1, ensure_ascii=False, sort_keys=True)
            open(FILE, "a").write("\n")
            print("wrote %s" % FILE)
            return 0
        v = json.load(open(FILE))
        got = app_answers(binary, v["inputs"])
        if got is None:
            return 2
        bad = note_rules({"inputs": v["inputs"], "expected": got}) + redact_rules({"inputs": v["inputs"], "expected": got})
        for b in bad:
            print("FAIL  the app, " + b)
        return 1 if compare(got, v["expected"], GROUPS, "the app") or bad else 0
    v = json.load(open(FILE))
    bad = note_rules(v) + redact_rules(v) + vectorkit.drifted(v["inputs"], cases(), GROUPS)
    for b in bad:
        print("FAIL  the file, " + b)
    return 1 if compare(cli_answers(v["inputs"]), v["expected"], CLI_GROUPS, "the CLI") or bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
