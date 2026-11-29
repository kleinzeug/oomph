"""The reservation history's merge rules (ledger format v2, 02 §9.2), in one place for every Python reader (VIEW-7,
1.16): oomph's `reservations --history` and the coordination, and oomph top's strip and list (oomph_view, which
stays free of oomph itself so that its frames draw alone). No imports. The app's Store.mergeReservations is the
Swift copy (tools/vectors/chart.json's `merge` group holds the two together)."""

QUEUE_STALE_S = 180   # a queued request lapses if its owner hasn't polled for this long
MERGE_KEEP = ("res", "peak", "v", "agent", "user")  # what a later history record without them does not undo


def key(r):
    """A reservation's key across ledger resets: its own `key` (any string, as the app reads it: an empty one too),
    else "<id>@<requested>"."""
    k = r.get("key")
    return k if isinstance(k, str) else "%s@%d" % (r["id"], int(r.get("requested") or 0))


def merge_history(recs):
    """The history log's records merged per key, in the order keys first appear: a later record overrides the fields
    it has, an "end" is never undone by a later record that is not one, and `res`, `peak`, `v`, `agent` and `user`
    stay from an earlier record when a later one lacks them (so a vector reservation stays a vector when a 1.8
    process, which knows none of these, writes its end). A record without `event` is an end (as 1.8.1 read it)."""
    by = {}
    for rec in recs:
        ev = rec["event"] if isinstance(rec.get("event"), str) else "end"
        k = key(rec)
        prev = by.get(k)
        if prev is None:
            by[k] = dict(rec, event=ev)
        elif ev == "end" or prev["event"] != "end":
            prev.update((f, x) for f, x in rec.items() if not (x is None and f in MERGE_KEEP))
            prev["event"] = ev
    return list(by.values())
