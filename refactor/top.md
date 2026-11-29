# Terminal dashboard

Scope: `daemon/oomph_top.py` (3,638 lines, 194 definitions). Part of the [refactor review](README.md).

The file does four jobs:

| Job | Lines |
|---|---|
| reading files | 59-1050 |
| machine tabs and their child processes | 1053-1573 |
| the terminal: decoder, `Term`, probes, `--ssh` | 1576-1910, 3226-3394 |
| the `App` loop and `cmd_top` | 2008-3638 |

The `App` class alone runs 1,186 lines. The code is careful and heavily defended (bounded reads, no symlinks, crash logs), but it carries two of everything:
- **Two pipelines.** Two history pipelines and two model builders, held equal piecewise by toptest ([TOP-1](#top-1)). They have already drifted into a live bug: `oomph top --once --machine X --span inf` draws a truncated history.
- **Small copied rules.** Several small rules are copied three or four times within the file ([TOP-6](#top-6)).
- **Event words.** The event words are a hand copy of the app's and have drifted. That is now [PARITY-4](parity.md#parity-4).

The measured performance lever is history parsing ([TOP-2](#top-2)). A real day is 2,938 samples and 22.5 MB of JSON. Parsing it takes about 200 ms on `/usr/bin/python3` 3.9.6, nearly all in `json.loads`, just to keep about 15 numbers per line. A 14-day open costs about 2.8 s of CPU on the worker thread, after the first frame. So does every return to a mirror tab left for more than 60 s.

With resources on (the default since 1.15.7), each new sample re-thins the whole series with one dict per raw sample ([TOP-3](#top-3)). That costs about 15 ms at the default 24 h span and about 100 ms at `inf` over 14 days.

<a id="top-1"></a>
## TOP-1 · Two history pipelines and two model builders: make `--once` a one-shot `Feed` (and fix `--once --machine` truncation)

- **Kind:** architecture (with a live bug)
- **Impact:** medium
- **Effort:** M
- **Confidence:** confirmed, including the truncation, which was measured on the fixture.
- **Files:** `daemon/oomph_top.py:150-166`, `daemon/oomph_top.py:254-272`, `daemon/oomph_top.py:640-680`, `daemon/oomph_top.py:684-885`, `daemon/oomph_top.py:941-1031`, `daemon/oomph_top.py:1113-1115`, `daemon/oomph_top.py:1503-1504`, `daemon/oomph_top.py:3620-3636`, `tools/toptest.py:620-680`, `tools/toptest.py:758-820`, `tools/toptest.py:876`, `tools/toptest.py:1424-1455`, `tools/topfixture.py:365`, `tools/topfixture.py:682`
- **See also:** TOP-3 (relies on a check this finding must keep), TOP-6 (the silent-rule helper)

**Problem.** There are two parallel implementations of "samples on disk to a frame model":

| | Path | Used by |
|---|---|---|
| (a) | `_lines` → `load_points` (a dict per sample) → `view.multires` → `view.find_gaps` → `load_model` | `--once`, the goldens, chartvectors, selftest |
| (b) | `_read_day` → `Day` (typed arrays) → `History.series` → `multires_cols` → `gaps_cols` → `Feed.step` → `Feed.model` → `at()` | the live dashboard |

Each pipeline restates the other's rules: the window (the day before `since`, a 60 s future cut), the logger state (interval, and "silent" after `3*interval+15`), the live-sample fallback with no logger, readings and `resource_facts`, and the status note. The silent rule alone appears four times (657-659, 1016-1019, 1113-1115, 1503-1504).

The models drift. Only `Feed.model` sets `last_t`, `log_dir`, `off_text` and `pts_v`; only `load_model` sets `rv`. So with the logger off, `--once` says "Logging is off" while the live dashboard says "Logging is off: sudo …/install.sh".

The live bug: `once_machine` (3620-3636) does a single `Source.step`, and `Feed.step`'s first call reads only `refresh(newest=2)`. So `oomph top --once --machine X --span inf` draws only the two newest days.

The golden frames and chart vectors exercise pipeline (a). Pipeline (b) is held to (a) by `test_series`, by the `multires_cols == view.multires` check (toptest 631, 876), by the hostile-days child, and end to end by `test_pty` (1424-1455), which compares the real program's final frame with `V.render(with_tabs(load_model(...)))` for one scenario.

**Proposal.** Make `load_model(span, now, log_dir, live, rv)` a thin wrapper:
1. `Feed(log_dir, res=rv is not None, measure=False)`. The new `measure=False` flag keeps `Feed` from calling `oomph.live_sample` when `now` is fixed.
2. A windowed first read: `History.refresh(newest=k)`, with k covering `since` minus one day (all days for `inf`). This also fixes `once_machine`.
3. `feed.step(now, span)`, then `at(feed.model(now), now)`, then add `rv`.
4. Move the logger-state block into one `logger_state(s, now) -> (logger, logger_t, interval)`, used by `Feed.model`, `cur_summary` and `Source.step`.

Then delete `_lines`, `load_points` and `load_model`'s own body (about 60 lines). Rewrite `test_series` and the hostile child's `load_points` half with explicit expected values: keep the out-of-order, future and hostile-day cases rather than an oracle. Keep the `multires_cols == view.multires` check while `view.multires` remains the Swift reference ([TOP-3](#top-3) depends on it).

**Risk, compatibility, migration.** No golden changes, because every fixture writes `current.json` (`topfixture.py:365`), so `off_text` never appears in a golden. Tests that call `load_model(..., live=False)` keep working, since the signature is the same. Tests that call `T.load_points` directly (toptest 663, 802) are rewritten against `History`. Migration: land the wrapper and keep `load_points` for one release as a test-only oracle, then delete it. No on-disk format changes.

**Evidence.** On the fixture directories from `topfixture.py --dir`, `/usr/bin/python3` 3.9.6:
- `load_model` and a 2-step `Feed` + `at` gave identical pts and gaps for the `default` and `network` scenarios, at spans 24h and `inf` (1,521 and 1,964 points).
- On `default` at `inf`, a 1-step `Feed` gave 1,265 points with `first`=1795042800, against 1,964 points with `first`=1794554400.

<a id="top-2"></a>
## TOP-2 · Each history read parses whole 7.6 KB sample lines to keep about 15 numbers; mirror tabs re-parse on return

- **Kind:** performance
- **Impact:** medium
- **Effort:** S (step 1), M (step 2)
- **Confidence:** confirmed for the cost. To settle step 2, time `array.frombytes` for 14 cached days against the 2.8 s parse, and measure the peak RSS of a 14-day open, with and without the cache, against the 40 MB budget.
- **Files:** `daemon/oomph_top.py:8-9`, `daemon/oomph_top.py:169-202`, `daemon/oomph_top.py:232-247`, `daemon/oomph_top.py:701-769`, `daemon/oomph_top.py:944-946`, `daemon/oomph_top.py:1057`, `daemon/oomph_top.py:1510-1521`
- **See also:** MACHINES-1 (the mirror day rewrite that forces re-reads), TOP-6 item 8, ARCH-10 (the slim day projection, formerly step 3 here)

**Problem.** `Day.add` runs `_loads(line)` on the full sample. A real line carries about 3.6 KB of `top`, 1.2 KB of `claude` and 0.8 KB of `groups` that the history never reads. The chart needs `t`, wired/app/compressed/swap, `away`, `jetsam_kills`, `cpu.busy`/`sys`, `gpu[0]`, the Disk tile's pool, and `net`.

The first frame reads only `refresh(newest=2)` (944-946). The other 12 days, about 2.5 s of CPU, are parsed on the worker afterwards. The same happens for a mirror's tab, and again on returning to a tab left for more than `FEED_KEEP_S` = 60 s (`Source.step` drops its `Feed`, 1513-1516). At the 5 s pressure interval a day is six times larger, capped by `DAY_CAP` = 128 MB inflated.

**Proposal.** In order:
1. **(S, code quality, about 10 %.)** `Day.add` appends straight from the parsed sample into the arrays, with no intermediate dicts. One shared `sample_fields(s)` serves `Day.add`, `res_point` and `resource_facts`, which also removes their double extraction (183-197 against 232-247).
2. **(M.)** A per-user column cache for finished `.gz` days, which never change after the logger compresses them. Store `~/Library/Application Support/oomph/top-cache/<local|mid>/<day>.cols`: one `array.tobytes` per column, plus a header with a format version, the source's ino/size/mtime and the res flag. Load it with `array.frombytes`. Skip the cache when running as root or read-only; the parse path stays as the fallback. This breaks the module's stated rule that `top` "reads only, and writes one settings file (top.json)" (8-9). That is a decision for the owner. The cache also needs eviction, delete entries whose day file is gone, and `O_NOFOLLOW` 0600 writes like `save_settings`.
3. *Moved.* The logger-written slim projection of each day, which every chart reader would share, is now its own cross-cutting finding, [ARCH-10](arch.md#arch-10). Where it exists, step 2 is unnecessary for local days. Decide step 2 only after ARCH-10.

**Risk, compatibility, migration.**
1. Step 1: none outside the file. It relies on the typed-array parity tests, which [TOP-1](#top-1) rewrites; keep explicit cases.
2. Step 2: a new per-user directory. Older versions ignore it, and nothing is written as root.
3. Step 3: see [ARCH-10](arch.md#arch-10).

**Evidence.** A scratchpad copy of one real day (`samples-2026-11-28.jsonl.gz`, 2,938 lines, 22.5 MB inflated, mean line 7,661 B), `/usr/bin/python3` 3.9.6:
- `_read_day` took 196-201 ms with res off and 215-221 ms with res on.
- `json.loads` alone took about 160 ms; inflating took 11 ms.
- `_point` plus `res_point` took about 22 ms (verifier). The reviewer's fixture profile overstated their share, because the fixture's lines are about 80 B.

<a id="top-8"></a>
## TOP-8 · One 3.6k-line module with a 1,186-line `App` class: break up the long dispatchers first, split modules later

- **Kind:** architecture
- **Impact:** medium
- **Effort:** M (internal refactors), L (module split)
- **Confidence:** confirmed
- **Files:** `daemon/oomph_top.py:59-1050`, `daemon/oomph_top.py:1053-1573`, `daemon/oomph_top.py:1576-1910`, `daemon/oomph_top.py:2039-3224`, `daemon/oomph_top.py:2866-3006`, `daemon/oomph_top.py:3397-3583`, `tools/toptest.py:2204-2246`, `tools/toptest.py:2477`, `tools/netrestest.py:309`, `tools/selftest.py:1382-1384`
- **Depends on:** ARCH-9 (for the module split)

**Problem.** The file mixes untrusted-file reading, a worker thread, child-process protocols (`SyncChild`, `AddRun`), a byte-level terminal decoder, raw-mode handling, `--ssh` and the interactive `App`.
- `App` (2039-3224) holds the loop, signals, key routing, nine machine dialogs, the remote-add flow, reports and the clipboard.
- `key_machine_dialog` (2866) is a 141-line if-chain over the 9 dialog kinds.
- `cmd_top` (3397) is 187 lines: a hand-rolled option parser plus three programs (`--once`, `--ssh`, full screen).
- `App.key` (77 lines) splits key handling between itself and `oomph_view.press`/`inspect_key`/`mouse`.

**Proposal.**
1. **(M, first, with no packaging cost.)** Turn `key_machine_dialog` into a dict `{kind: method}`, one method of about 15 lines per dialog. Split `cmd_top` into `parse_top_args() -> opts`, `once_main(opts)`, `ssh_main(opts)` and `full_main(opts)`.
2. **(L, later.)** A module split along the existing section markers (58, 683, 1053, 1576, 1617, 1809, 1911, 2008, 3226):
   - `top_data.py`: readers, `Day`/`History`/`Feed`, `load_model`, mirror reads, with no terminal imports
   - `top_machines.py`: `Machines`, `SyncChild`, `AddRun`, `Source`, `at`
   - `top_term.py`: `Decoder`, `Term`, the probes, `run_ssh`, `ssh_command`
   - `oomph_top.py`: `App` and `cmd_top`

**Risk, compatibility, migration.** No speed gain: `oomph_top`'s own import is 19 ms of the 169 ms cumulative.

For the split:
- **Module lists.** Every place that names the module must change ([ARCH-9](arch.md#arch-9)): `build-app.sh:30`, `install.sh:117`, `linux/install.sh:100`, `tools/brandlint.py:37`, `tools/selftest.py:1690`, `tools/roottest.py:54`, `.github/workflows/build.yml:38` and `:241`, and `README.md:923`.
- **Monkeypatches.** Tests patch module globals: `T.FEED_KEEP_S` (toptest 2204, 2218), `T._current` (2237-2246), `T.readonly_reason` (2477), `T._ident_live` (`netrestest.py:309`), and `oomph_top.at` (`selftest.py:1382-1384`). After a split, a facade re-export makes these patches silently ineffective, because the moved code looks names up in its own module. Retarget them to the defining module. The `at` patch keeps working only if `App` stays in `oomph_top` and calls `at` through `oomph_top`'s globals.

**Evidence.** An AST scan finds 194 definitions. The longest: `cmd_top` 187 lines, `key_machine_dialog` 141, `Decoder._char` 81, `App.key` 77, `run_ssh` 62, `Feed.step` 61, `key_machines` 58.

<a id="top-3"></a>
## TOP-3 · Thinning with resources on builds a dict per raw sample, on every new sample

- **Kind:** performance
- **Impact:** low
- **Effort:** S
- **Confidence:** confirmed
- **Files:** `daemon/oomph_top.py:843-880`, `daemon/oomph_top.py:951-963`, `daemon/oomph_view.py:541-557`, `tools/toptest.py:876`
- **Depends on:** TOP-1 keeping the `multires_cols == view.multires` check

**Problem.** `Feed.step` re-runs `History.series` and `multires_cols` over the whole window whenever the history changed, which means on every new sample: every 30 s, or every 5 s under pressure. Buckets are age-dependent (`max(30 s, age/720)`), so the thinning cannot easily be incremental. With resources on, `multires_cols` builds `rows = [res_row(R, k) for k in range(i, j + 1)]`, a 10-key dict per raw sample, even for single-sample buckets (every bucket younger than 6 h). `view.res_agg` then walks those dicts with 8 list comprehensions per bucket. The memory-only path thins straight on the arrays.

**Proposal.** Aggregate the resources from column slices with `res_agg_cols(R, i, j)` beside `multires_cols`, without per-sample dicts. It must reproduce `view.res_agg` (`oomph_view.py:541-557`) exactly:
- the mean of `R[n][i:j+1]`, skipping NaN the way `res_row` maps NaN to None
- the max of `gmem`, the min of `disk`, and the newest `gfull`
- `ndp`/`nup` as the peak (the max of `r.get('ndp', r['nd'])`)
- `NET_MIXED` when `nk` differs within a bucket
- the GPU mean filtered to the newest `gfull` kind
- `nf` and `nk` unpacked from one shared byte column (bit 0, and the bits above)

`view.res_agg` stays the app's reference for the chart vectors. Optionally, re-thin spans other than the one on screen only on demand.

**Risk, compatibility, migration.** This adds a third copy of the aggregate, beside `view.res_agg` and Swift's `Point.aggregate`. It is pinned only by the `multires_cols == view.multires` check at toptest 876. [TOP-1](#top-1) originally proposed deleting that check; keep it. The order of summation matches (a sum of a list and a sum of a slice have the same order). No compatibility cost.

**Evidence.** Verifier, synthetic arrays under `/usr/bin/python3` 3.9.6, 40,320 samples (14 days at 30 s), 3,322 points: `multires_cols` took 12 ms memory-only and 100 ms with resources. The default 24 h span covers about two days, which is about 15 ms per re-thin on the worker thread.

<a id="top-5"></a>
## TOP-5 · Private reach-ins into `oomph` and `oomph_sync`, a second brand channel, and `mirror_reservations` re-implementing `ledger_view`

- **Kind:** architecture
- **Impact:** low
- **Effort:** S
- **Confidence:** confirmed. A rename is caught by the test suite, not silently.
- **Files:** `daemon/oomph_top.py:37`, `daemon/oomph_top.py:277`, `daemon/oomph_top.py:613`, `daemon/oomph_top.py:1034-1050`, `daemon/oomph_top.py:1110`, `daemon/oomph_top.py:1230-1231`, `daemon/oomph_top.py:3081`, `daemon/oomph_top.py:3586-3593`, `daemon/oomph.py:7008-7027`, `daemon/oomph_view.py:1604`, `daemon/oomph_view.py:3652`, `daemon/oomph_view.py:3838-3850`, `daemon/oomph_view.py:3929-3930`
- **See also:** MACHINES-5 (makes `_span` and `_is_ip` public in `oomph_machines`), VIEW-7 (`BRAND` in the shared records module)

**Problem.** `mirror_reservations` (1034-1050) repeats `ledger_view`'s body line for line: `_valid_ledger(loads_untrusted(read_bounded('ledger.json', LIMITS['ledger'], fd, shared=True)))`, then `_view_records(read_history(dfd=fd), since)`. The file also calls `oomph._t` (277, 1110), `oomph._own_ns` (613), `oomph._valid_ledger` (1043), `oomph._view_records` (1045), `S._span` (1230-1231) and `S._is_ip` (3081). The brand reaches the view twice: through `model['brand']`, and through a module-global injection `view.BRAND = oomph.BRAND` at import (37), which `oomph_view.py:1604` documents as "set by oomph_top".

**Proposal.**
- Factor an undecorated helper, `oomph.read_view_at(dfd, since) -> {ledger, records}`. `ledger_view` (still `@_unprivileged`, still raising) and `mirror_reservations` (keeping its own try/except that returns empty) both call it.
- Promote the used helpers to public names (`oomph.finite_time`, `oomph.own_namespace`), keeping the underscore aliases for one release. `_span` and `_is_ip` become public in [MACHINES-5](machines.md#machines-5)'s `oomph_machines`.
- Drop `view.BRAND`: the dialogs at `oomph_view.py:3652`, 3838, 3850 and 3929-3930 take the brand from the model or the overlay dict.

**Dropped.** A `dfd` parameter on `ledger_view`. It is `@_unprivileged` (7008): as root it runs in a child that receives JSON arguments, so an fd cannot cross that boundary. A path parameter could cross, but it would change what a root caller can ask the child to read. Root never reads mirrors anyway, because `no_tabs_reason` (3586-3593) refuses tabs as root.

**Risk, compatibility, migration.** Tests that patch `oomph.LEDGER_DIR` are unaffected. No file-format cost.

**Evidence.** `grep -no 'oomph\._[a-z_]*(\|S\._[a-z_]*('` finds the 8 call sites listed. `oomph.py:7024-7025` and `oomph_top.py:1043-1045` are the same two statements.

<a id="top-6"></a>
## TOP-6 · Small rules copied two to four times inside the file

- **Kind:** code-quality
- **Impact:** low
- **Effort:** S
- **Confidence:** confirmed
- **Files:** `daemon/oomph_top.py:183-197`, `daemon/oomph_top.py:232-247`, `daemon/oomph_top.py:286-287`, `daemon/oomph_top.py:486`, `daemon/oomph_top.py:927-932`, `daemon/oomph_top.py:1102-1104`, `daemon/oomph_top.py:1132-1137`, `daemon/oomph_top.py:1205-1207`, `daemon/oomph_top.py:1497-1502`, `daemon/oomph_top.py:2164`, `daemon/oomph_top.py:2366-2470`, `daemon/oomph_top.py:2818`, `daemon/oomph_top.py:2902`, `daemon/oomph_top.py:2993`, `daemon/oomph_top.py:3105-3108`, `daemon/oomph_top.py:3173-3180`, `daemon/oomph_top.py:3358-3364`, `daemon/oomph_top.py:3605-3607`

**Problem.** Each copy is small; together they make about 120 lines, and each pair can drift.
1. The file signature (ino, size, mtime_ns) appears three times: `Feed._sig`, `Machines._sig`, and inline in `Source.step` with plain `os.stat`.
2. The logger's "silent" rule `3 * interval + 15` appears four times.
3. The pressure word map appears twice (287, 1104), plus a lowercase `PRESSURE_WORD` (486).
4. The OSC 11 luminance and DCS truecolor regexes are parsed in `App.on_reply` (2462-2469) and again in `probe_quick` (3358-3363).
5. `App.copy` ends with `App.clip`'s body.
6. The guarded-handler block `except (Leave, Gone): raise / except Exception: write_crash(...)` appears five times.
7. The machine-lookup order (mid/id, label, name, host) appears in `Machines.cli_name` and `start_tab`.
8. `res_point` and `resource_facts` each re-extract cpu, `gpu[0]`, `tile_pool` and net.
9. The forget overlay is built three times.

**Proposal.**
- Module-level helpers: `file_sig(path)` (always `follow_symlinks=False`); `logger_silent(t, interval, now)`, shared with [TOP-1](#top-1)'s `logger_state`; `PRESSURE_NAME`/`pressure_name(s)`; `parse_bg_reply(data)` and `parse_dcs_truecolor(data)`; `find_entry(entries, name)`, or better, `oomph_sync`'s own finder; `sample_fields(s)` (see [TOP-2](#top-2)); `forget_overlay(...)`.
- In `App`: have `copy()` call `self.clip(text)`, and add `App._guarded(fn, what)` for the handler blocks.

**Risk, compatibility, migration.** Behaviour-preserving. Unifying the stat in (1) has no observable effect, because `_current` reads through `oomph.read_bounded`, which never follows a link; only the change-detection signature differs. toptest and the goldens cover the rest.

**Evidence.** For (4): `re.search(r"rgb:([0-9a-fA-F]{1,4})/…", data)` and the `0.2126 * r + 0.7152 * g + 0.0722 * b > 0.5` test at 2462-2465 and 3359-3362.

<a id="top-9"></a>
## TOP-9 · Lazily created attributes, dead bits and opaque tuples

- **Kind:** code-quality
- **Impact:** low
- **Effort:** S
- **Confidence:** confirmed
- **Files:** `daemon/oomph_top.py:17`, `daemon/oomph_top.py:51`, `daemon/oomph_top.py:957`, `daemon/oomph_top.py:1006`, `daemon/oomph_top.py:1022`, `daemon/oomph_top.py:2216`, `daemon/oomph_top.py:2931`, `daemon/oomph_top.py:3132-3202`, `daemon/oomph_view.py:2554`, `tools/toptest.py:2520-2527`

**Problem.**
- `Feed.pts_v` and `Feed.last_t` are never set in `__init__` and are read through `getattr(self, …, default)` (957, 1006, 1022).
- `import gzip` (17) is unused, since `oomph.open_log` inflates.
- Line 2931 is a tautology: a conditional on `k in ('up', 'down')` sits inside `if k in ('up', 'down')`.
- `App.children` is a list of anonymous 4-tuples `(p, kind, data, deadline)`, unpacked positionally at 2216, 3137, 3161, 3194 and 3202.
- The overlay and ui dicts carry about 20 ad-hoc keys with no single list.

**Proposal.**
- Initialise `pts_v=0` and `last_t=None` in `Feed.__init__` and read them directly. This is safe, because `oomph_view.py:2554` uses `model.get('pts_v') or hash(...)`.
- Drop the `gzip` import and the conditional at 2931.
- Make `children` a `namedtuple('Child', 'p kind data deadline')`.
- Document the ui and overlay keys in one comment block next to the list `select_mid` clears (2765-2766).
- Keep `getattr(self, "mid", "local")` at 3186, or update `toptest.py:2520`, which builds `App` via `__new__` without `mid`, to set `app.mid = "local"`.
- Keep `CELLS_TERMINALS = ()` (51): it is the documented 04 §8 extension point, not dead code.

**Risk, compatibility, migration.** None for users or formats.

**Evidence.** `grep -n 'gzip\.' oomph_top.py` finds no use.

## Merged into other findings

| Id | Title | Verdict | Now part of |
|---|---|---|---|
| TOP-4 | event_text/chart_event is a hand copy of Swift ChartEvent and has drifted (R8) | confirmed | [PARITY-4](parity.md#parity-4) |

## Refuted

- TOP-7: Per-model and per-key recomputation of things that do not change
