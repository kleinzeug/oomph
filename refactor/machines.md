# Machines: protocol, mirror, links

Scope: `daemon/oomph_net.py` (2,945 lines: the wire protocol, the read-only server and all of macOS share administration), `daemon/oomph_sync.py` (2,592 lines: the client, the mirror, the live link, the engine and the `remote` CLI) and `daemon/oomph_remote.py` (854 lines: `--machine` commands over a mirror). Part of the [refactor review](README.md).

The code is careful. It is strongly defensive against hostile peers, consistent in its no-follow and temp-plus-rename discipline, and well documented. Its main weakness is that the hot paths redo whole-file work on every event:
- Each live tick rewrites and re-parses the mirror's whole day file, which also defeats the inode-plus-offset tailing in the app and in `oomph top` ([MACHINES-1](#machines-1)).
- The server re-reads and JSON-parses a 2 MB tail every second for every live viewer ([MACHINES-2](#machines-2)).
- The server parses every row of two or three day files for every page of samples ([MACHINES-3](#machines-3)).
- Every `oomph check` anywhere on the machine rewrites `ledger.json`, which sends every viewer a full ledger round trip ([MACHINES-4](#machines-4); the source is [CLI-B-1](cli-b.md#cli-b-1)).

All timings were taken with `/usr/bin/python3` 3.9.6 on synthetic files built from one real sample (7.9 KB raw, 817 B slim).

The structural levers:
- a pure `oomph_machines` module, so `oomph top` stops loading 5.5k lines for about ten helpers ([MACHINES-5](#machines-5))
- one typed description of the sample's wire format ([ARCH-6](arch.md#arch-6))
- one atomic writer ([MACHINES-7](#machines-7)): three of today's copies leave temp files behind on failure

<a id="machines-2"></a>
## MACHINES-2 · `Server.marks()` reads and parses a 2 MB tail of today's log every second for each live viewer; `newest()` does the same per ping and per page

- **Kind:** performance
- **Impact:** high
- **Effort:** S
- **Confidence:** confirmed. Reproduced by the verifier under `oomph run`.
- **Files:** `daemon/oomph_net.py:103`, `daemon/oomph_net.py:111`, `daemon/oomph_net.py:623`, `daemon/oomph_net.py:655`, `daemon/oomph_net.py:767`, `daemon/oomph_net.py:844-873`, `daemon/oomph_net.py:908-995`, `daemon/oomph_net.py:1011-1023`, `daemon/oomph_net.py:1143-1235`, `daemon/oomph_net.py:2136`

**Problem.** `serve()` calls `server.poll()` once a second while a viewer is subscribed, and every live link subscribes to all streams. `poll()` calls `marks()`. `marks()` opens today's day file, seeks to `size - 4*ITEM['sample_raw']` (2 MB), reads 2 MB, and runs `oomph.loads_untrusted` on every complete line, only to keep the `t` of the last one. On a real Mac raw samples are about 7.8 KB each, so that is about 260 full untrusted parses per second for each viewer, even when nothing was appended.

`newest()` repeats the same work through `_last_lines` for the last two files on every `ping` (623), every `samples` page (`vouch()`, 655) and every `subscribe` (767). The service runs on the shared Mac, beside the agents it protects, and allows up to 8 viewers.

A TCP connection's CPU allowance is `CPU_S[1]` = 6 h (111). `serve()` ends with bye `busy` near it (2136). At about 0.06 CPU-seconds per second, one live viewer burns about 1.4 CPU-hours a day on `marks()` alone. So the link is cut, and must reconnect and catch up, roughly every 4 days.

**Proposal.** Make the samples mark incremental and gated on `stat`:
- Keep `(path, ino, size, last_t)` and stat the file each second. If `(ino, size)` did not change, reuse the mark without reading.
- If the file only grew, read only the bytes appended since the last mark and parse their complete lines for the new last `t`. `poll()` already reads exactly that range for the tick, so the two can share one read.
- Fall back to the 2 MB tail read on the first call, when the inode changes (the logger's day rollover or gzip step), or when the file shrank.

Cache `newest()` the same way, keyed on `(ino, size)` of the last two files and `current.json`'s interval.

**Risk, compatibility, migration.** Nothing changes on the wire. `Server` instances live for one connection, so the cache is per process and needs no locking.

**Evidence.** Synthetic 31.8 MB day (4,000 raw samples, built from one real sample):

| Call | Reviewer | Verifier (real 7.7 KB sample, under `oomph run`) |
|---|---|---|
| `Server.marks()` | 59.5 ms | 61.4 ms |
| `Server.newest()` | 57.5 ms | 59.2 ms |

A real Mac's log here had 1,262 lines (9.9 MB) after 4 hours. The code: `f.seek(max(0, size - 4 * ITEM["sample_raw"])); chunk = f.read(4 * ITEM["sample_raw"])`, then `for line in chunk[:end].split(b"\n"): s = _untrusted(line)` (922-929).

<a id="machines-1"></a>
## MACHINES-1 · Every live tick rewrites the mirror's whole day file, so every reader re-reads that day from the start

- **Kind:** performance
- **Impact:** high (raised from medium in the review revision: it runs on every live tick, with quadratic write volume, which is high on the README's scale)
- **Effort:** M
- **Confidence:** confirmed
- **Files:** `daemon/oomph_sync.py:19`, `daemon/oomph_sync.py:274-306`, `daemon/oomph_sync.py:378-403`, `daemon/oomph_sync.py:845-857`, `daemon/oomph_sync.py:1006-1020`, `daemon/oomph_sync.py:1597-1611`, `daemon/oomph_top.py:730-770`, `app/oomph.swift:2310-2333`
- **Also covers:** APP-A-4 (part b, the app's re-parse after a rename)

**Problem.** `Live.tick` runs every 30 s (5 s under pressure) for each followed machine, and calls `Mirror.merge_day` for one or two new rows. `merge_day` calls `day_rows`, which reads the whole day file (decompressing it if `.gz`) and runs `json.loads` on every line to build `{t: line}`. It then writes the whole file to a temp file and renames it into place. Catch-up does the same on every page (`Sync.samples` 854-856), so a window fetched in k pages rewrites its day k times.

The rename gives the file a new inode on every tick. Both readers tail plain day files by (inode, offset): `oomph_top`'s `_read_day` (750, `old.ino == st.st_ino`) and the app's `loadDay` (`oomph.swift:2322`, `if entry.ino != ino`; comment at 2310: "a mirror replaces whole files by renaming"). So after each tick, the app's chart (while the popup is open, for every mirror tab, shown or not; see [APP-A-4](app-a.md#app-a-4)) and every `oomph top` tab re-parse the machine's whole day. The writer and the readers both do work proportional to the whole day per tick, where one row is enough.

The write volume is quadratic in the day's length, about N² × 817 B / 2 per day: roughly 3.4 GB a day per followed machine at a 30 s cadence (2,880 rows), and roughly 30 GB a day at 10 s.

**Proposal.** Add an append fast path to `Mirror`. When all of the following hold:
- every row of a merge is later than the file's last `t`
- the file is plain
- its `(inode, size)` still matches what this process last wrote

then append the bytes. Open the file with `os.open(name, O_WRONLY|O_APPEND|O_NOFOLLOW|O_CLOEXEC, dir_fd=<the mirror dir opened as today>)`, then `fstat` it and check `S_ISREG`, owner == euid and `st_nlink == 1`. Keep the last `t` and `(inode, size)` per day in memory, since `Live` lives for the whole session. Charge the appended bytes to `MIRROR_CAP` as `Mirror.write` does. Every other case (rows out of order, a backfill, a `.gz` file, the `full/` subdirectory, a size mismatch) falls back to `merge_day`.

During catch-up, collect `by_day` for the whole window and merge once per window instead of once per page. Extend `self.have` only after that merge, because `sync_once`'s `s.save()` on an exception (about 1006-1020) could otherwise persist coverage for rows never merged.

Update the docstring at `oomph_sync.py:19` ("nothing is appended in place, except new rows at the end of today's file in the mirror's own 0700 directory") and the app's comment at `oomph.swift:2310`.

**Risk, compatibility, migration.** This reverses the stated invariant at `oomph_sync.py:19`. It stays safe only under these conditions: the directory is the user's own and 0700 (checked in `Mirror.__init__`), it is opened through the existing `O_NOFOLLOW` chain, and the file is checked as regular with one link before each write.

A reader can now see a partial last line. Both readers already stop at the last newline, as they do on the local logger's own appended file. A crash mid-append leaves a partial line, which the next `merge_day` rewrite drops because `json.loads` fails on it. Nothing changes on disk except that the inode stays the same. `MIRROR_CAP` accounting must stay exact.

A cheaper first step that keeps the rename invariant: hold today's `{t: line}` in `Live`'s memory and skip `day_rows`. That removes only the writer's cost, though; the readers keep re-parsing.

**Evidence.** `/usr/bin/python3` 3.9.6 on a synthetic mirror day of slim samples: merging one tick row into a day of 2,600 rows (2.1 MB) cost 21 ms per tick; 8,640 rows (7 MB) cost 63 ms (Python 3.14). The writer's CPU is small; the readers' re-parse and the write volume are the cost. The real mirror on this Mac (an Epyc link) is still small, at 276 KB today.

<a id="machines-5"></a>
## MACHINES-5 · Move the pure machine helpers into `oomph_machines.py`, so `oomph top` stops loading `oomph_sync` and `oomph_net`; split `oomph_net` later

- **Kind:** architecture
- **Impact:** medium
- **Effort:** S (`oomph_machines`), L (splitting `oomph_net`)
- **Confidence:** confirmed
- **Files:** `daemon/oomph_net.py:61-69`, `daemon/oomph_net.py:135-300`, `daemon/oomph_net.py:514-1235`, `daemon/oomph_net.py:1236-2905`, `daemon/oomph_sync.py:1046`, `daemon/oomph_sync.py:1054-1200`, `daemon/oomph_top.py:1056`, `daemon/oomph_top.py:1062-1100`, `daemon/oomph_top.py:2853`
- **Depends on:** ARCH-9
- **See also:** TOP-5 (the private reach-ins `S._span` and `S._is_ip` become public here), ARCH-7

**Problem.** `oomph_top` imports `oomph_sync`, and through it `oomph_net`, only for helpers:
- `valid_entry` and `parse_target`
- `parse_link` and `show_target` ×2
- `label` ×2 and `MID` ×3
- `_span` ×2 and `_is_ip`
- `machines_dir` ×2 and `net.CODE_ALPHABET`

The sync engine runs as a child process, not inside `top`. The import pulls `bz2`, `lzma`, `tempfile`/`shutil`, `secrets`/`random`, `hashlib`/`hmac`, `ipaddress`, `socket` and `calendar` into a process with a 40 MB budget. `oomph_top` also keeps its own copy of `BACKOFF` as `SYNC_BACKOFF` (1056).

Separately, `oomph_net.py` holds four layers in one file:
1. wire primitives: framing, streams, pack, `ERR`, cursor, pairing crypto
2. the read-only `Server` with its `*_out` filters and the serve loop
3. macOS share administration: `ShareDir`, `RunDir`, `Session`, `Conn`, the peer gate with `getifaddrs` via `ctypes`, TLS contexts, role accounts, launchd, and a `_share` if-chain of about 150 lines
4. the `share`/`serve` CLI

The client reaches into private names: `net._b64` ×5, `net._rss`, `net._cursor` and `net._ssl`.

**Proposal.**
1. **(S, do first: it brings all of `top`'s import and memory saving.)** A pure `oomph_machines.py`, importing only `re`, `os` and `ipaddress`, holding `MID`, `HOST`, `USER`, `FP`, `parse_target`, `parse_link`, `show_target`, `valid_entry`, `label`, `machines_dir`, `span` (today `_span`), `is_ip`, `BACKOFF` and `CODE_ALPHABET`. `oomph_sync` re-exports them. `oomph_top` imports only this module, and handles its absence as it handles a missing `oomph_sync` today (no machine tabs).
2. **(L, lower priority: good layering, small runtime payoff.)** Split `oomph_net` into:
   - `oomph_proto.py`, about 400 lines of wire primitives, with today's `_b64`, `_cursor`, `_time` and `_max_bytes` made public
   - `oomph_serve.py`, with `Server`, `_page`, the `*_out` filters, `serve`, `drop_root` and `cmd_serve`
   - `oomph_share.py`, with the share administration; `_share` becomes a dict of small functions per subcommand

**Risk, compatibility, migration.** No file format or protocol changes. The launchd share plist runs `oomph.py serve --inetd`, and that entry point stays. Tests import `oomph_net as net` (`nettest`, `sharetest`, `connectvectors`, `mirrorfixture` and others); keep `oomph_net.py` as a re-export shim for a release or two, but no production path may import the shim. A mixed install cannot happen, because the upgrade swaps the whole versioned libexec folder. The new files join every module list ([ARCH-9](arch.md#arch-9)): `install.sh`, `build-app.sh`, `linux/install.sh`, both CI lists, `selftest`, `roottest`, `brandlint` and `README.md`.

**Evidence.** Verifier, bytecode warm (`-X pycache_prefix`, under `oomph run`): importing `oomph_sync` after `oomph` and `oomph_top` took 8.3 ms and added 2.3 MB of max RSS. `tracemalloc` shows 2.0 MB of Python heap kept, about 5-6 % of `top`'s 40 MB. Without bytecode (today's installs, [LOGGER-9](logger.md#logger-9)), `oomph_sync` plus `oomph_net` cost about 22 ms of compile.

<a id="machines-3"></a>
## MACHINES-3 · Each `samples` page parses and slims every row of two or three whole day files, whatever the window

- **Kind:** performance
- **Impact:** medium
- **Effort:** M
- **Confidence:** confirmed. This is catch-up cost (first link, reconnect holes, full report windows), not a continuous path.
- **Files:** `daemon/oomph_net.py:625-657`, `daemon/oomph_net.py:1053-1110`, `daemon/oomph_sync.py:827-871`, `daemon/oomph.py:4390-4420`, `daemon/oomphd.py:1554`

**Problem.** `rpc_samples` builds `rows()` over every day file from the day before `after[0]` to the day after `to`. For every line it runs `oomph.loads_untrusted` (depth check included), then `make(s)` (`slim_sample` or `report_sample`) and `dumps()`. `_page` then throws away the rows before the cursor, and skips rows later than `to` with `continue` (1092), never `break`. When the cursor is unanchored it scans the files twice.

A one-hour page therefore costs as much as parsing two or three full days, and every later page of the same window starts again from the beginning of the files. A first 14-day catch-up costs minutes of a core on the shared machine. Each page also calls `vouch()`, which runs `newest()` ([MACHINES-2](#machines-2)).

**Proposal.** In order of payoff:
1. **Probe the time cheaply.** The logger writes every sample starting with `{"t":<number>,` (`oomphd.py:1554`, on both systems). Read `t` with a bounded regex on the first 40 bytes, and run the full `loads_untrusted` only for rows inside `[after[0], to]` or with `t == t0` (the rows that count towards k). Accept only a row whose prefix is exactly `{"t":NUMBER,`; send everything else through the full parse. This is where nearly all the saving lies.
2. **Lazy payload.** `rows()` yields `(t, day, thunk)`, and `_page` calls `make()` and `dumps()` only for rows it takes. This saves about 12 %.
3. **Binary search** for the start offset applies only to today's plain file. Older days are `.gz` and must be decompressed from the start anyway, which is why (1) is the general fix.

**Risk, compatibility, migration.** `_page` promises file order "whatever their times", and k counts the rows with the same `t` within their day file and the one before (`day_counted`). Step (2) changes nothing observable. Step (1) must give exactly the `t` the full parse gives, and must drop a row the full parse would drop. A duplicate `"t"` key or a malformed row could make the two disagree, hence the strict prefix. Rows of other times do not affect k for rows inside the window, because the counters are per `t`. Breaking out of the loop on `t > to` is not safe, because a late row may still follow; skipping its parse is. `nettest`'s paging and anchoring cases pin the behaviour.

**Evidence.** Verifier, under `oomph run`, a 4,000-row day of real 7.7 KB samples: a 30-minute window took 1.18 s to return 83 rows. cProfile of 2.00 s: `loads_untrusted` 1.63 s (81 %), `slim_sample` 0.20 s, `dumps` 0.05 s, `newest`/`vouch` 0.10 s. Reviewer: a one-hour window returned 361 rows in 1.19 s and parsed 4,264.

<a id="machines-4"></a>
## MACHINES-4 · Every ledger rewrite sends each viewer a ledger note whose payload is built, discarded, and then fetched twice more

- **Kind:** performance
- **Impact:** medium
- **Effort:** M
- **Confidence:** confirmed. How often it fires depends on hook traffic; on an idle machine the ledger changes rarely.
- **Files:** `daemon/oomph_net.py:697-713`, `daemon/oomph_net.py:935-936`, `daemon/oomph_net.py:985-987`, `daemon/oomph_sync.py:873-912`, `daemon/oomph_sync.py:1653-1662`, `tools/nettest.py:502`
- **See also:** CLI-B-1 (removes most of the trigger at its source)

**Problem.** The server's ledger mark is `ledger.json`'s file stamp (ino, mtime, size) (935). `Ledger.__exit__` rewrites the file on every hook ([CLI-B-1](cli-b.md#cli-b-1)), so the mark changes about once a second while agents work. Each change makes `poll()`:
1. call `rpc_ledger({})`, which reads and validates `ledger.json`, runs `lease_out`/`finished_out` on every lease and history record, and zlib-packs the result
2. unpack it and `json.loads` it again, only to send `leases` and `state` (985-987)

Since 1.10.0 the client ignores those params (the same in v1.10.0's `Live.follow`). On a `ledger` note it calls `self.ledger()`, which asks for the same full snapshot again, and `self.reservations()`. `reservations()` reads the server's history tail and validates each record there. On the client it reads the whole mirrored `reservations.jsonl` and rebuilds its `seen` set with `json.loads` on every line (`Sync.key`). The `events` and `incident` notes are likewise ignored in favour of a full paged or listing call.

**Proposal.** Server only, compatible with every client since 1.10:
1. Build the note's snapshot without the pack/unpack/loads round trip: a `_snapshot()` used by both `rpc_ledger` and `poll`.
2. Send `ledger` only when the leases part changed. Coalesce `state`-only changes to at most one note per `HEARTBEAT` (5 s), because `state.t` changes on every evaluation and the tick's current sample carries the fresh numbers anyway.
3. Add `{"history": bool}` to the note, from a separate stamp of `reservations.jsonl`.

On the client: skip `reservations()` when a new server says `history: false` (older servers send no such key, so keep today's behaviour for them), and keep `seen` in memory in `Live` across calls.

Optional protocol change: trigger-only notes (`{}` params) for events, ledger and incident. That changes `tools/nettest.py:502`, which pins `params.leases`.

**Risk, compatibility, migration.** Items 1-3 are compatible with every client since 1.10, because those ignore the params, and with older servers, because the new client handles a missing `history`. Coalescing `state` delays a viewer's view of free_gb and margin in the ledger by up to 5 s, which the current sample covers.

**Evidence.** `oomph_net.py:985-987`: `if "ledger" in self.subscribed and new["ledger"] != old.get("ledger"): snap = json.loads(unpack(self.rpc_ledger({})["data"])[0])`. `oomph_sync.py:1656-1658`: `elif method == "ledger": self.ledger(); self.reservations()`.

<a id="machines-8"></a>
## MACHINES-8 · The ssh hello is written twice in the client, and `status.json` has two writers with different defaults

- **Kind:** simplification
- **Impact:** low
- **Effort:** S
- **Confidence:** confirmed
- **Files:** `daemon/oomph_sync.py:969-980`, `daemon/oomph_sync.py:1486-1522`, `daemon/oomph_sync.py:1525-1538`, `daemon/oomph_sync.py:2218-2290`

**Problem.** `open_link` (1490-1500) and `add_machine` (2233-2244) each write the ssh hello and classify its exit status: rc 255 means ssh could not sign in, rc 127 means oomph is not installed there. `add_machine`'s ssh text adds "Try it in a terminal: ssh <target>". `status()` (969) and `write_status()` (1525) both write `status.json`. `status()` hard-codes transport `"pipe"`, always sets attempt 0 and `next_try` None, and leaves out `fast`, so readers get two shapes depending on which path wrote the file.

**Proposal.** One `ssh_hello(argv, host, hint="")` helper for the shared block, with `add_machine`'s extra hint as a parameter. Re-express `status()` through `write_status()`, so one writer with one set of defaults remains.

**Dropped.** A single `connect()` for all three flows and a shared `as_sync_error()`. The error mappings differ by design, and their codes are user-facing: `sync_once` maps `OSError` to `mirror` and others to `bad`; `run_link` maps everything to `bad` and remaps `closed` to `timeout`; `catch_up` maps `RPCError` to `not_oomph`. `connect.json` pins the per-code messages.

**Risk, compatibility, migration.** The pipe transport's status shape gains `fast: null`, which readers ignore.

**Evidence.** `open_link`: `if rc == 255: raise SyncError("ssh", "ssh could not sign in%s" % tail)` / `if rc == 127: raise SyncError("not_oomph", ...)`. `add_machine` has the same pair with the extra hint.

<a id="machines-10"></a>
## MACHINES-10 · `--machine` works by assigning seven globals in `oomph.py`, one of them from inside a callback

- **Kind:** code-quality
- **Impact:** low
- **Effort:** S
- **Confidence:** confirmed. Only single-shot `--machine` processes use this today, so the risk is theoretical until a long-lived process looks at two machines.
- **Files:** `daemon/oomph_remote.py:103-119`, `daemon/oomph_remote.py:677-702`, `daemon/oomph_remote.py:784-815`, `daemon/oomph.py:219-222`, `daemon/oomph.py:384-418`, `daemon/oomph.py:1987`
- **See also:** ARCH-7 (rebindable globals need one owner before any split)

**Problem.** `_machine_run` points the process at a mirror by assigning `oomph.LOG_DIR`, `LEDGER_DIR`, `DAY_PAD`, `REMOTE`, `CLOCK_S`, `FULL_DIR` and `FULL_SPANS` (787-815). The `want` closure from `_wanted`, which `catch_up` calls mid-fetch, also sets `oomph.CLOCK_S` (682). That assignment is load-bearing: `oomph.window()` reads `time.time() + CLOCK_S` (1987), and `list_incidents` reads `LOG_DIR` at that moment. Nothing restores the globals. `oomph.py` reads `REMOTE` about 21 times and calls `_rmod()` 8 times.

**Proposal.** A `pointed_at(mirror, e)` context manager in `oomph_remote` that sets the seven globals in one place and restores them on exit. `want()` takes the clock offset (or returns it) instead of assigning `oomph.CLOCK_S` itself.

**Dropped.** A `View` object whose properties keep the old global names working. A property cannot intercept bare-name reads of module globals inside `oomph.py` (`CLOCK_S` at 1677, 1987, 2070, 2405, 6969, 7137; `REMOTE` about 21 times). A full `View` is not worth the effort until a long-lived process needs two machines.

**Risk, compatibility, migration.** Behaviour and output are unchanged. `reporttest` and the `--machine` cases in `nettest` and `linuxtest` pin them.

**Evidence.** `oomph_remote.py:787-789`: `oomph.LOG_DIR, oomph.LEDGER_DIR = ...; oomph.DAY_PAD = 1; oomph.REMOTE = {...}`. Inside `want()`: `oomph.CLOCK_S = off` (682).

<a id="machines-7"></a>
## MACHINES-7 · About a dozen hand-written atomic writers with different guarantees (three leave temp files behind), plus duplicated directory-open, flock, pid-liveness and file-stamp helpers

- **Kind:** code-quality
- **Impact:** low
- **Effort:** M
- **Confidence:** confirmed. No live vulnerability was found: `oomphd.write_atomic`'s fixed `.tmp` name sits in folders only the logger's own account can write.
- **Files:** `daemon/oomph.py:2650-2662`, `daemon/oomph.py:2723-2745`, `daemon/oomph.py:3340-3355`, `daemon/oomph.py:5014-5038`, `daemon/oomph.py:7705-7719`, `daemon/oomphd.py:799-804`, `daemon/oomph_net.py:425-465`, `daemon/oomph_net.py:1003`, `daemon/oomph_net.py:1364-1430`, `daemon/oomph_net.py:1472-1490`, `daemon/oomph_sync.py:274-306`, `daemon/oomph_sync.py:1148-1162`, `daemon/oomph_sync.py:1248-1265`, `daemon/oomph_sync.py:2146-2161`, `daemon/oomph_remote.py:202`, `daemon/oomph_remote.py:566-583`, `daemon/oomph_top.py:594`, `daemon/oomph_top.py:1975-1985`, `daemon/oomph_linux.py:2078-2085`
- **Also covers:** CLI-A-6, and part 5 of CLI-B-7 (`_hook_save`)

**Problem.** "Temp file, write, chmod, rename, clean up on failure" is written out in about 12 places across 9 modules, each with different choices:

| Writer | Choices |
|---|---|
| `oomph._replace` | `O_EXCL`, `O_NOFOLLOW`, a dir fd, a random name, mode 0666 in the shared ledger folder |
| `_hook_save` | `O_EXCL`, `O_NOFOLLOW`, a path in `/tmp`, mode 0600 |
| `save_user_settings` | `tempfile.mkstemp` and `os.replace` |
| `_report_write` | `O_NOFOLLOW` only through `getattr` |
| `oomphd.write_atomic` | `open(path + '.tmp', 'w')`: a fixed name, follows links, no `O_EXCL` |

`oomph._replace`, `Mirror.write` and `remote._write_page` unlink the temp file on failure. `net._write_root_file` (root's share folder), `RunDir.write` (`run/`) and `sync._put` (`machines/`, including `secrets.json`) do not, so a full disk or an interrupted write leaves `.name.<hex>.tmp` files behind.

The surrounding helpers are duplicated too:
- the no-follow directory open (`O_RDONLY|O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC`), 19 times across `daemon/`
- flock with a polled deadline, three times
- pid liveness, three times
- the file stamp, twice, with different tuples: `net._stamp` uses float mtime, `sync._stamp` uses `mtime_ns`

None of the writers fsyncs. That matters little, because these are caches and state that are rewritten soon, and rename-over-old keeps the old copy.

**Proposal.** One set of filesystem primitives in `oomph.py` next to `_replace`, since every module imports it:
- `dir_fd(path, *parts, create_mode=None)`
- `replace_at(dfd, name, data, *, mode, dot=True, owner_check=None)`: one temp-name policy with a random name (keep the lazy `_token_hex` or `os.urandom`), cleanup on any exception, and an optional owner and 0o022 check of the directory for root's files
- `flock_wait(fd, wait, on_timeout)`, `regular_fdopen(fd)`, `alive(pid)` and `stamp(path)` (unified on `mtime_ns`)

The conventions differ, so they are parameters. `_replace` names the temp file without a leading dot and uses 0666; the others use a leading dot and 0600, 0644 or the caller's mode. `Mirror.write` keeps its `MIRROR_CAP` accounting as a wrapper. `_report_write`'s `-o FILE` deliberately writes to the user's chosen path and stays outside the helper.

Route the sites through it, one per commit. Then a grep-based test can forbid `os.rename(`/`os.replace(` outside the helper, with log rotation (`oomphd.py:1486`) as the documented exception.

**Risk, compatibility, migration.** File modes and locations stay the same, so readers see identical files. The intended change: `oomphd.write_atomic` gains `O_EXCL`, `O_NOFOLLOW` and a random name, so a leftover `.tmp` from a crash cannot block it. `sharetest` and `roottest` pin permissions and ownership.

**Evidence.** Cleanup on failure exists at `oomph.py:5029-5034` and `oomph_sync.py:297-302`, and is missing at `oomph_net.py:1372-1379`, `1420-1428` and `oomph_sync.py:1152-1160`. `grep -c "O_DIRECTORY | os.O_NOFOLLOW"` gives `oomph_net` 6, `oomph_sync` 5, `oomph` 4, `oomph_top` 2, `oomph_remote` 1 and `oomph_ai` 1.

## Merged into other findings

| Id | Title | Verdict | Now part of |
|---|---|---|---|
| MACHINES-6 | The sample's wire format is described three times (server shaping, ingest check, reader retyping); they already drift, and the whole-row ingest check has frozen the format | confirmed | [ARCH-6](arch.md#arch-6) |

## Refuted

- MACHINES-9: The app's ConnectInput re-implements the CLI's parsers for pairing links, codes and targets; parity is held by connect.json vectors
