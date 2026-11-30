"""What the three parity-vector tools share (TESTS-7: each carried its own copy): running the built app on a vector
file's inputs, and the exact per-group comparison of its answers. Each tool keeps its own cases, its Python answers
and its rules; the file shapes stay theirs (the app's --chart-vectors reads chart.json whole). Stdlib only."""
import json
import os
import subprocess
import tempfile


def run_app(binary, flag, inputs, timeout=120):
    """The app's answers to `inputs` (a dict, written to a temporary file): `binary flag FILE`'s JSON. RuntimeError
    with the app's last words when it fails."""
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
        json.dump(inputs, f)
    try:
        r = subprocess.run([binary, flag, f.name], capture_output=True, text=True, timeout=timeout)
    finally:
        os.unlink(f.name)
    if r.returncode != 0:
        raise RuntimeError("%s %s exited %d: %s" % (binary, flag, r.returncode, r.stderr.strip()[-300:]))
    return json.loads(r.stdout)


def compare(got, want, groups, who):
    """One line per group, ok or FAIL with the cases that differ; the number of groups that differ."""
    bad = 0
    for g in groups:
        if got.get(g) != want.get(g):
            bad += 1
            print("FAIL  %s, %s:" % (who, g))
            for i, (a, b) in enumerate(zip(got.get(g) or [], want.get(g) or [])):
                if a != b:
                    print("        case %d: %r, expected %r" % (i, a, b))
        else:
            print("ok    %s agrees on %s (%d cases)" % (who, g, len(want.get(g) or [])))
    return bad
