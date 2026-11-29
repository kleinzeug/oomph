# Shared views (words and pictures)

Scope: `daemon/oomph_view.py`, one 5,106-line module with 273 functions that draws `oomph top` and holds the Python half of the app's parity surface. Part of the [refactor review](README.md).

The module mixes six layers:
- terminal primitives: themes, SGR, cell sanitising, `Frame`, `diff_ansi`
- about 40 functions (about 900 lines) ported from `app/oomph.swift`, spread over ten regions
- the view's words: tiles, capsule, rows, machine sentences, connect messages
- the drawing
- the overlays
- input handling: press, mouse, inspect

Golden frames and `tools/vectors/chart.json` (900 KB) guard correctness well.

Several confirmed problems come from one thing being computed in two places:
- **Mouse hit regions.** They are worked out apart from the drawing, and span clicks land on the wrong label when another resource has the plot ([VIEW-4](#view-4)).
- **ASCII translation.** The ASCII words are translated by hand at 24 call sites, and the en dash in the inspect title slips through as `?` ([VIEW-5](#view-5)).
- **Reservation merge.** Reservation records are merged twice in Python ([VIEW-7](#view-7)).
- **Time geometry.** `columns()` runs 4-5 times per frame in tall multi-resource layouts ([VIEW-3](#view-3)). In the default layout it runs 0 times per warm frame.

The biggest levers:
1. Split the file along the Swift-port line, so that one module is visibly the parity surface ([VIEW-1](#view-1)).
2. Make Python the one producer of the load-time data. That is now [PARITY-1](parity.md#parity-1) and [PARITY-2](parity.md#parity-2).
3. Record hit regions while drawing.

A test gap sits under all of this. 31 of the 36 golden frames draw the legacy memory-only mode, while the resources view has been the default since 1.15.7 ([VIEW-6](#view-6)).

<a id="view-5"></a>
## VIEW-5 · Apply the ASCII translation in `Frame.put`, as CP437's already is, instead of 24 hand-placed `asc()` calls

- **Kind:** code-quality (visible bug)
- **Impact:** medium
- **Effort:** S
- **Confidence:** confirmed. Rendering topfixture `default` at 160x50 with `Caps('none', 'ascii')` and the key `i` gives the section title `Inspect - Fri 20 13:13?13:27`.
- **Files:** `daemon/oomph_view.py:365-368`, `daemon/oomph_view.py:1759-1766`, `daemon/oomph_view.py:4406-4410`, `daemon/oomph_view.py:4631`, `daemon/oomph_view.py:5024`, `daemon/oomph_top.py:2033`

**Problem.** Three mechanisms make non-ASCII text safe:
1. `Frame.put` translates `CP437_WORDS` for `--glyphs cp437` on every put (366-367).
2. For `--glyphs ascii`, every call site that may carry `·`, `…`, `–`, `↓`, `↑` or `≈` must wrap its text in `asc(text, fr)`. There are 24 such calls.
3. `cells_of(ascii_only=True)` turns anything left over into `?`.

A forgotten `asc()` therefore shows as `?`. The inspect title comes from `hover_info`'s `"%s %s–%s"` (en dash, 4408) and is drawn by `section()` at 4631 without `asc()`. `oomph_top.detected_text` picks its own separator by glyph set (2033). The line `asc(caption_text(...), fr).replace(" · ", " %s " % g["mid"])` at 5024 does nothing in any glyph set.

**Proposal.** In `Frame.put`:

```python
if not text.isascii():
    if self.cp437: text = text.translate(CP437_WORDS)
    elif self.ascii_only: text = text.translate(ASCII_WORDS)
```

Extend `ASCII_WORDS` with every key of `CP437_WORDS` (`—`, `●`, `○`, `◆`, box corners and so on), each mapped to ASCII. Then delete `asc()` and its 24 calls, the `.replace` at 5024, and `detected_text`'s own separator. `fit()` widths stay right, because every `ASCII_WORDS` entry maps one cell to one cell.

**Dropped.** The original one-liner `text.translate(... else None)`. `str.translate(None)` raises `TypeError` in unicode mode.

**Risk, compatibility, migration.** Behaviour change: untrusted text (purposes, host names, pool names) containing `·`, `…` or `→` becomes `-`, `~` or `>` instead of `?` in ASCII frames. That reads better, and a translate cannot introduce a control character. The ASCII golden frames (`80x24-ascii`, `80x24-network-ascii`) need a reviewed `topfixture.py --update`. No file formats and no Swift parity are involved, since ASCII is terminal-only.

**Evidence.** `grep -c 'asc(' daemon/oomph_view.py` gives 24. The `Frame.__init__` comment reads: "cp437: CP437_WORDS on every put".

<a id="view-4"></a>
## VIEW-4 · Hit regions are recomputed apart from the drawing: span clicks miss when another resource has the plot

- **Kind:** code-quality (bug)
- **Impact:** medium
- **Effort:** S (bug fix); M (hits recorded while drawing)
- **Confidence:** confirmed by running it. Mouse reporting is off by default, so few users hit this today.
- **Files:** `daemon/oomph_view.py:1969`, `daemon/oomph_view.py:2191-2209`, `daemon/oomph_view.py:3123-3132`, `daemon/oomph_view.py:3376`, `daemon/oomph_view.py:3440-3446`, `daemon/oomph_view.py:4663-4676`, `daemon/oomph_view.py:4720-4733`, `daemon/oomph_view.py:4995`, `daemon/oomph_top.py:2533-2543`, `tools/toptest.py:534`

**Problem.** `mouse()` hit-tests with geometry it recomputes itself. `span_hits` copies `draw_chart_head`'s span layout but hardcodes the title, `if w >= 100: cx += tw(" Memory ") + 1`. `draw_chart_head` draws `RES_WORDS[focus]` instead once the resources view is on (4995). The label widths differ (`" CPU "` is 5 cells, `" Memory "` is 8), so span clicks land:
- 3 columns off with focus CPU or GPU
- 2 columns off with focus Disk
- 1 column off with focus Network

With focus CPU, a click on "24h" chooses ∞, and the 1h label cannot be hit at all.

The panel's columns are derived three times: `panel_page` (3130), `draw_panel` (3376) and `draw_apps` (3445). `mouse` has a fourth derivation (4729-4733). Machine tabs, by contrast, already record their hits while drawing (`fr.tab_hits`, 1969).

**Proposal.**
1. **(S, now.)** Pass the drawn title (`RES_WORDS[focus]` or "Memory") into `span_hits`.
2. **(M.)** Record every clickable region while drawing, `fr.hits.append((x0, x1, y, kind, payload))`, in `draw_chart_head`, `draw_res_rows`, `draw_incident_rows`, `draw_panel` and `section`. `mouse()` then becomes a lookup over `fr.hits` plus the chart-area rule.

   `oomph_top` does not keep the last frame; for `tab_hits` it redraws a one-row `Frame` on the click (2533-2534). So choose one of two: keep the last rendered `Frame` in the program, or re-render on a click, which takes a few ms and is fine for a click. Compute the panel geometry only in `panel_page`.

**Risk, compatibility, migration.** Input only; golden frames are unchanged. `tools/toptest.py:534` calls `V.span_hits`, so keep it, or rewrite that test, when (2) replaces it. Migration for (2): add `fr.hits` beside the old code, assert in toptest that the old `mouse()` and the hits agree on every golden frame, then delete the old path.

**Evidence.** topfixture `network` at 160x40 with the resources view on and focus CPU. The drawn row is `╭─ CPU ─ ∞  24h  6h  1h ──`. `span_hits` returns ∞ at 11-13, but the cells drawn there are ` 24`.

<a id="view-6"></a>
## VIEW-6 · 31 of 36 golden frames pin the legacy memory-only mode, while the resources view has been the default since 1.15.7

- **Kind:** tests
- **Impact:** medium
- **Effort:** M
- **Confidence:** confirmed
- **Files:** `tools/topfixture.py:499-528`, `tools/topfixture.py:624-629`, `tools/topfixture.py:670-700`, `daemon/oomph_top.py:206-216`, `daemon/oomph_view.py:1189-1199`, `daemon/oomph_view.py:2054-2098`, `daemon/oomph_view.py:4980-5045`, `tools/toptest.py:905-1004`
- **See also:** APP-A-2 (the app's twin of this decision)

**Problem.** `model['rv']` switches between two complete UIs. There are 16 branches on `model.get("rv")`. Each UI has its own stats renderer (`draw_stats` against `draw_tiles`), capsule (`capsule` against `capsule_rv`) and strip (`draw_strip` against `draw_bands`), with different list filters and caption words.

Since 1.15.7, `res_view` returns the resources view unless `top.json` says `"resourcesUI": false`. Yet `frames()` passes `rv` only for the `resources` and `network` scenarios (683), and `machine_model` has no `rv`. So 27 of 32 `FRAMES`, all 4 `MACHINE_FRAMES` and both `ROW_FRAMES` draw the opt-out UI. The resources view is also exercised through `toptest.py:905-1004` and `test_pty_resources`, by row expectations and a pty, but in golden frames the default UI is pinned by only 5.

**Proposal.** This reopens a recorded owner decision first. `topfixture.py:624-629` says "§11 Q5: the old frames stay" and "04 §10 closes the list of goldens".

If the owner agrees:
1. Render `default`, `critical`, `silent`, `fresh`, `hostile`, `linux-server` and the machine frames with the resources view on (`rv={"sel": ["memory"], "focus": "memory"}`, or the full selection).
2. Keep two or three legacy frames, named `*-legacy`, for `resourcesUI=false`.

Longer term, retiring the legacy path is a product decision for both surfaces ([APP-A-2](app-a.md#app-a-2)). It means drawing `resourcesUI=false` as the resources view with the selection fixed to memory, which deletes `draw_stats`' macOS branch, the legacy `capsule()` branch, the memory-only `draw_strip` call and about half of the `rv` branches. `linux_tiles` stays, because `draw_stats`' Linux branch (2082) and `draw_right` (3510) use it.

**Risk, compatibility, migration.** Step 1 only adds or replaces golden files, reviewed with `topfixture.py --update`. Frozen-release and vector tests are not touched. Retiring the legacy path changes what users with `resourcesUI: false` see. Deprecate it in the release notes first.

**Evidence.** A `Counter` over `topfixture.FRAMES` scenarios gives: `default` 21, `network` 3, `critical` 2, `resources` 2, `silent` 1, `fresh` 1, `hostile` 1, `linux-server` 1. `tools/golden/top` holds 36 files.

<a id="view-1"></a>
## VIEW-1 · Split `oomph_view.py` by layer, with the Swift ports in one module as the parity surface

- **Kind:** architecture
- **Impact:** medium
- **Effort:** L
- **Confidence:** confirmed. The gain is navigation and a machine-checkable parity boundary; there is no speed effect (the import takes 2.6 ms).
- **Files:** `daemon/oomph_view.py:1-14`, `daemon/oomph_view.py:25-495`, `daemon/oomph_view.py:497-950`, `daemon/oomph_view.py:1189-1550`, `daemon/oomph_view.py:2543`, `daemon/oomph_view.py:2672`, `daemon/oomph_view.py:2805-3010`, `daemon/oomph_view.py:3068-3165`, `daemon/oomph_view.py:4341-4480`, `daemon/oomph_view.py:4663-4772`, `daemon/oomph_view.py:5061-5106`, `daemon/oomph_top.py:37`
- **Depends on:** ARCH-9 (the module list is spelled out in six places that matter here)

**Problem.** The file has 5,106 lines and 273 functions in six unrelated layers:
- **(a) terminal primitives**, about 600 lines with no oomph knowledge: `THEMES`, `Caps`, `resolve`/`paint`, `cells_of`/`fit`, `Frame`, `diff_ansi`
- **(b) Swift ports**, about 40 functions whose docstrings name a Swift counterpart, spread over ten regions
- **(c) machine-link words**
- **(d) drawing**
- **(e) input**

The module header (1-14) lists the chart-maths ports, and each docstring names its Swift counterpart, but no machine-checkable boundary exists. `tools/chartvectors.py` imports the whole drawing module to test pure maths. `_PLOT` (2543) and `_RBLOCKS` (2672) are frame state kept at module level, although the header says the module is pure. The other caches (`_INDEX`, `_PAINT`, `_CLASS`) are deterministic memos and may stay.

**Proposal.** Split into stdlib-only modules, loaded the way `oomph_top` already loads `oomph_view`:
- `oomph_term.py`: `Caps`, the themes, `resolve`/`paint`, `cells_of`/`fit`/`fit_mid`/`tw`, `Frame`, `diff_ansi`, `GLYPHS`/`CP437_WORDS`
- `oomph_ports.py`: exactly the functions held by `chart.json`, `linux.json` and `connect.json`, with a header naming the Swift regions; `chartvectors.py` imports only this module
- `oomph_view.py`: drawing and overlays
- optionally `oomph_view_input.py`: `press`, `mouse`, `inspect_*`, `span_hits`

`oomph_view.py` re-exports the moved names. `from x import *` skips underscore names, and `tools/` uses `V._norm` 14 times and `V._in` twice, so either import those explicitly or give `oomph_ports` an `__all__` that names them. Move `_PLOT` and `_RBLOCKS` into a `ViewCache` that `oomph_top` owns and passes in. Migrate in order: `oomph_term` (golden frames byte-identical), then `oomph_ports` (chart vectors identical), then input.

**Risk, compatibility, migration.** The module list must change in the same commit in every place that names it ([ARCH-9](arch.md#arch-9)): `build-app.sh`, `install.sh`, `linux/install.sh`, `selftest.py:1690`, `brandlint.py:38` and `roottest.py:55` (the last matters for what root may load). A missed file makes `oomph top` fail with ImportError after an install.

Monkeypatches that target names staying in `oomph_view` keep working: `view.render` (`toptest.py:2479`, `selftest.py:1383`) and `view.BRAND`. A patch of a moved function must target its new module. `ledgercompat.py:677` calls `merge_reservations`, which stays importable. No data-format change.

**Evidence.** An AST walk finds 273 functions; 42 docstrings name a Swift type or "the app's" (924 lines in total). The longest functions: `res_vector` 132 lines, `draw_panel` 110, `_draw_plot` 99, `draw_res_rows` 95, `mouse` 90.

<a id="view-7"></a>
## VIEW-7 · Reservation records are merged twice in Python, with `MERGE_KEEP`, `QUEUE_STALE_S` and `_key` defined twice

- **Kind:** simplification
- **Impact:** low
- **Effort:** S
- **Confidence:** confirmed
- **Files:** `daemon/oomph_view.py:28-31`, `daemon/oomph_view.py:671-672`, `daemon/oomph_view.py:893-948`, `daemon/oomph.py:3770`, `daemon/oomph.py:4547-4549`, `daemon/oomph.py:5168-5169`, `daemon/oomph.py:5208-5225`, `daemon/oomph.py:6987-7006`, `daemon/oomph_top.py:37`, `daemon/oomph_top.py:606-612`, `daemon/oomph_top.py:1036-1050`, `tools/chartvectors.py:479`, `tools/chartvectors.py:488`
- **Also covers:** ARCH-8
- **See also:** PARITY-2 (the per-load model; the Swift copy)

**Problem.** `oomph_view` stays import-free so the golden frames run alone, so it re-declares the ledger's merge rules:
- `QUEUE_STALE_S = 180.0`
- `MERGE_KEEP = ("res","peak","v","agent","user")`
- an identical `_key`
- in `merge_reservations` (893-918), the same "end is never undone" loop as `oomph.merge_history` (5208-5225)

Both `oomph_top` call sites hand it records that `merge_history` has already merged: `ledger_view` → `_view_records`, and `mirror_reservations` → `oomph._view_records` (`oomph_top.py:1045`). So the second merge is a no-op on real data. It exists because `chart.json` feeds raw log lines (`chartvectors.py:479`, `488`). `oomph_top.py:37` also injects `view.BRAND = oomph.BRAND`.

These rules are part of ledger format v2. A change made in one file only, such as a new `MERGE_KEEP` field, makes `oomph top` and `oomph reservations --history` disagree. Only comments link the two today.

The keys agree with the app's. Swift's `Reservation.id` is `(o["key"] as? String) ?? "\(rid)@\(Int(req))"` (`app/oomph.swift:627`), the same key as Python's `_key`. One edge differs: an empty `key` string falls back in Python but not in Swift.

**Proposal.** Move `merge_history`, `MERGE_KEEP`, `_key` and `QUEUE_STALE_S` (and `BRAND`, which ends the injection) into one small stdlib module with no imports, for example `oomph_records.py`. `oomph.py` and `oomph_view.py` both import it, and `oomph_view` stays free of `oomph` itself. `merge_reservations` keeps its `ok()` filter, which skips records without id, requested or gb, and calls `merge_history(filter(ok, records))` before its own live/expired logic. The `merge` vector group then still tests the raw path. Make the empty-key edge agree with Swift, or record it as a known difference. If `BRAND` moves, `tools/brandlint.py` must learn the new location.

**Risk, compatibility, migration.** Behaviour is identical, because the merge is idempotent on merged input. `chart.json`'s `merge` group and `ledgercompat.py:677-686` pin it. A new module joins the module lists ([ARCH-9](arch.md#arch-9)). No history-log format change. The Swift `mergeReservations` stays (see [PARITY-2](parity.md#parity-2)), so a rule change still touches two languages, but no longer three files.

**Evidence.** `oomph_view.py:30`: `MERGE_KEEP = ("res", "peak", "v", "agent", "user")  # ... (oomph.MERGE_KEEP)`. `oomph.py:4549` is identical. Measured on the `resources` fixture: `ledger_view` 2.6 ms plus `merge_reservations` 0.5 ms for 171 records.

<a id="view-9"></a>
## VIEW-9 · `gfmt` truncates 5.97 to "5G"; duplicate formatters and eight overlapping validators

- **Kind:** code-quality (small bug)
- **Impact:** low
- **Effort:** S
- **Confidence:** confirmed. `'%dG' % 5.97` gives `5G`. The `mid_fit` sub-item was refuted in verification.
- **Files:** `daemon/oomph_view.py:704-710`, `daemon/oomph_view.py:1164-1182`, `daemon/oomph_view.py:1281-1282`, `daemon/oomph_view.py:1285-1307`, `daemon/oomph_view.py:1431-1438`, `daemon/oomph_view.py:1497-1498`, `daemon/oomph_view.py:1617-1630`, `daemon/oomph_view.py:2659-2663`, `daemon/oomph_view.py:2823-2831`, `daemon/oomph_view.py:4169-4200`, `daemon/oomph_view.py:4332-4351`, `daemon/oomph.py:4491-4497`
- **See also:** NETGPU-11 (`_mb` equals `mbps`), CLI-A-9, APP-A-10 (Swift's `mbps`/`q`)

**Problem.**
1. `gfmt` (1180) does `"%dG" % v if abs(v - round(v)) < 0.05`, which truncates: `gfmt(5.97)` gives "5G", while `amt_g` (2829) correctly gives "6G". `gfmt` labels the plot's RAM tick and y labels and the card's Sizes/Ahead/Holding/Reserved lines. So a card can say 5G where the list row says 6G. This is rare: only within 0.05 below an integer.
2. `mbps` (1431) and `_q` (1497) have identical bodies.
3. There are four duration styles. The reservation card mixes `ago` and `left_of`, while the list uses the ported `duration` and `short_duration`.
4. Eight validators exist for "a finite number in range": `_n`, `_f`, `_t`, `_amt`, `_since`, `_fig`, `_gb` and `_s`. They follow different rules, and only `_f` guards against `OverflowError`. `oomph.py` has `_num`/`_t` under the same names with the opposite contract: they return a bool where the view's return the value or None.

**Proposal.**
- Fix `gfmt` to `"%dG" % int(round(v))`, or use `amt_g`.
- Delete `_q` in favour of `mbps`.
- Keep one `num(x, lo=-inf, hi=inf)` that returns the value or None, plus `moment = partial(num, lo=0, hi=1e11)` and `amount = partial(num, lo=0, hi=1e6)`.
- Make the terminal-only `ago` and `left_of` aliases of the ported `duration` and `short_duration`, keeping the ported pair exactly as it is.
- Put these helpers in `oomph_term` or `oomph_ports` ([VIEW-1](#view-1)), so `oomph_top` stops growing its own `_num`.

**Dropped.** Making `mid_fit` a wrapper over `fit_mid`. `mid_fit` is the port of Swift `Tile.midFit` (`app/oomph.swift:1243-1248`), which counts Characters, not cells. Changing it would change tile and row words that both programs must produce identically (the tiles, rows and net_row vectors).

**Risk, compatibility, migration.** The `gfmt` fix changes golden frames only where a value sits within 0.05 below an integer; review with `--update`. Merging `ago` and `left_of` changes visible card words (for example, "waiting 3 h 05 min" becomes "3 h 5 min"), so goldens need review. The validator merge changes no behaviour: the untrusted loader already rejects integers over 30 digits (`oomph.py:4204`, `4368`).

**Evidence.** `mbps` and `_q` both read `return "%.0f" % x if x >= 10 else "%.1f" % x`. Use counts by grep: `_n` 13, `_amt` 20, `_since` 6, `_fig` 8, `_f` 8, `_t` 7, `_gb` 10, `_s` 8.

<a id="view-10"></a>
## VIEW-10 · Small wins: dead code, no-op lines, and a queue count that differs from the app's (deliberately)

- **Kind:** simplification
- **Impact:** low
- **Effort:** S
- **Confidence:** confirmed
- **Files:** `daemon/oomph_view.py:773`, `daemon/oomph_view.py:804`, `daemon/oomph_view.py:822-831`, `daemon/oomph_view.py:847-851`, `daemon/oomph_view.py:1226-1228`, `daemon/oomph_view.py:1336-1347`, `daemon/oomph_view.py:2505-2506`, `daemon/oomph_view.py:2729`, `daemon/oomph_top.py:226-232`, `app/oomph.swift:1415-1423`, `daemon/oomph.py:5708`

**Problem.**
- `agent_role` (1226) has no caller in `daemon/`, `tools/` or the app.
- `waiting_on(leases)` (1336), the port of Swift's `Tile.waiting`, is never called.
- `eighths[n] if caps.glyphs != "ascii" else eighths[n]` (2505) is a no-op.
- The gutter-name dict is spelled out twice (2506 with GPU, 2729 without).
- The first `if flags:` in `res_vector` (773) is redundant, because `out['flags']` is the same dict the network loop later adds to (804).

The tiles' queue counts also differ between `oomph top` and the app:
- `oomph_top.resource_facts` counts from merged reservations: `for k in r.get("waiting") or ["memory"]` (230). `res_vector`'s `waiting` defaults to what a queued lease asks for (822-831), and `_waiting_ids`' docstring (847-851) shows that this default is deliberate. Python also skips leases already ended as lapsed.
- Swift's `Tile.waiting` (1415-1423) defaults to `["ram"]` and counts raw `state == "queued"` leases, including ones lapsed past `QUEUE_STALE_S`.

The two programs diverge for a queued lease without `waiting_on` (a v2 lease before its first `_evaluate`, which sets it via `_waits`, `oomph.py:5708`), and for lapsed queued leases.

**Proposal.**
- Delete `agent_role` and `waiting_on`.
- Collapse 2505 to `eighths[n]`.
- Use one `RES_SHORT = {"memory": "Mem", "cpu": "CPU", "gpu": "GPU", "disk": "Disk", "net": "Net"}`.
- Drop the first `if flags:`.
- Python's queue rule looks like the deliberate one, so if the two are aligned, fix Swift's `Tile.waiting` (default to the lease's asked kinds, skip lapsed leases). Add a `waiting` vector group whose inputs are raw leases plus `now`.

**Risk, compatibility, migration.** The deletions are pure. A Swift-side fix changes the app's "n waiting" only for those two lease kinds. No format change.

**Evidence.** A whole-tree regex scan finds `agent_role` only at its definition. `grep -rn 'waiting_on(' daemon tools` lists only the definition. Swift 1418-1419: `let got = Set((ids.isEmpty ? ["ram"] : ids)...)`.

<a id="view-3"></a>
## VIEW-3 · One per-frame time geometry instead of repeated `columns()` passes and four copied plot preambles

- **Kind:** performance
- **Impact:** low
- **Effort:** M
- **Confidence:** confirmed. The saving appears only in tall multi-resource layouts or with a non-memory focus. In the default layout `columns()` runs 0 times per warm frame.
- **Files:** `daemon/oomph_view.py:2355-2358`, `daemon/oomph_view.py:2421-2424`, `daemon/oomph_view.py:2490-2493`, `daemon/oomph_view.py:2505-2506`, `daemon/oomph_view.py:2532-2568`, `daemon/oomph_view.py:2729`, `daemon/oomph_view.py:2737-2739`, `daemon/oomph_view.py:4479-4487`, `daemon/oomph_view.py:4990-5009`

**Problem.** Four plot functions repeat the same preamble: `plot_geometry`, `draw_rplot`, `draw_netplot` and `draw_spark`. Each one picks `first`, gets `f, finv = mapper(...)`, calls `cols = columns(...)`, and builds labels, gridcols and incident columns, the empty-cell rule (hatch, miss, grid) and the time-label loop. `draw_strip` and `inspect_geometry` repeat only the cheap mapper part.

`columns()` is the costly step. It walks every point, runs `worst()` and `res_agg` on each bucket, and searches for the nearest column. It runs again in the sparks and in the uncached `rplot`/`netplot`, even when `draw_plot`'s raster cache hits.

**Proposal.** Add `geometry(model, ui, W)`, returning `f`, `finv`, `cols`, `labels`, `gridcols`, `inc` and `first`, memoised per frame. Key it like `_PLOT` without the style fields: `pts_v`, `gaps`, `missing`, `first`, `ram`, `span`, `W` and the `now` epoch. Every plot, spark, the strip and the inspect readout take it. Factor `_empty_cell(st, c, geo, g)` and `_time_labels(fr, x0, y, W, geo)`. A memo within one frame is exact. A key across frames on the `now` epoch is an approximation, as `draw_plot`'s already is.

**Risk, compatibility, migration.** A pure refactor. The golden frames must stay byte-identical (`topfixture.py` without `--update`). Chart vectors are unaffected. Key on `pts_v`, which `oomph_top` bumps on every reload (`oomph_top.py:957`), so a stale cache cannot outlive a reload.

**Evidence.** Verifier, topfixture `network`, `/usr/bin/python3`, warm frames:

| Layout | Focus | `columns()` calls per frame | Time in `columns()` / whole frame |
|---|---|---|---|
| all five resources, 200x60 | memory | 4 | 7.6 ms of 16 ms |
| all five resources, 200x60 | net or cpu | 5 | 9.3 ms of 22-24 ms |
| memory and cpu, 120x40 | — | 1 | 1.5 ms |
| default (memory only), or any 80x24 frame | — | 0 | — |

`oomph_top` redraws data at most twice a second.

<a id="view-8"></a>
## VIEW-8 · `res_vector`: 132 lines parsing two input shapes, with three near-copies of the grant-or-ask and flag reading

- **Kind:** code-quality
- **Impact:** low
- **Effort:** M
- **Confidence:** confirmed
- **Files:** `daemon/oomph_view.py:713-845`, `daemon/oomph.py:3859`, `daemon/oomph.py:5487-5500`
- **See also:** PARITY-2 (which would shrink this to the record branch)

**Problem.** `res_vector` reads both a lease (a `res` of parts) and a history record (a flat `res` of amounts) in one function. The lease branch repeats "granted amount, else asked amount" and "flag `over`/`idle` with its since-time" for (cpu, disk), (vram, gpu) and the network parts.

The three readers are not identical:
- the network branch has the unmanaged rule (no fallback to `ask`, and the ask is kept)
- the GPU and network flags are first-wins
- disk and network carry different extras

The function mirrors Swift's `Reservation.vector`, and that line-for-line correspondence is what makes the port reviewable. The writer's `advice_flags` includes `elsewhere` (`ADVICE_FLAGS`, `oomph.py:3859`), but both viewers drop it without saying why.

**Proposal.** Factor `_part_amount(part, granted, unmanaged=False)` and `_part_flag(part, granted)`, and split out `_record_vector` and `_waiting`. Write the flags once. Document next to `ADVICE_FLAGS` that `elsewhere` is advice for the holder only, or ask the owner (02 §6.5.1).

**Dropped.** A single driving table for all part kinds. The asymmetries above would hide inside it.

**Risk, compatibility, migration.** A pure refactor, pinned by `chart.json`'s `rows`, `net_row` and `band_stack` groups, `nettest.py:214-216` and `ledgercompat`. Keep the first-wins order explicit. The Python will then read less like `Reservation.vector`, and the vectors remain the only guard of that correspondence.

**Evidence.** `res_vector` spans 713-845, and `grep -n 'if flags:'` finds 773 and 804.

## Merged into other findings

| Id | Title | Verdict | Now part of |
|---|---|---|---|
| VIEW-2 | One source of truth for load-time data: the CLI and logger produce merged reservations, capsule and tile facts, and the per-pointer maths stays ported | plausible | [PARITY-1](parity.md#parity-1) (part b: capsule and tiles), [PARITY-2](parity.md#parity-2) (part a: reservations) |
