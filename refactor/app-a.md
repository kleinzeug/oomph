# The app (first half)

Scope: lines 1-5000 of `app/oomph.swift`. Part of the [refactor review](README.md).

This half holds three things:
- about 1,300 lines of pure rules and words that mirror Python: `Reservation`, `ResBlock`, `Verdict`, `Tile`, `Selection`, `LinuxTab`, `mergeReservations` and `ChartEvent` (514-1793, 2899-3008)
- two stores: `MachineStore` (1905-2391), and `Store` (2395-3500), an 1,100-line god object
- the chart: `TimeAxis` and `MemoryChart` (3696-5089)

The code is careful and defensive. It carries four kinds of weight:
1. **A second copy of the Python logic.** Its words and rules duplicate `oomph_view`/`oomph`, held together by about 1 MB of vectors. Single-sourcing them is [PARITY-1](parity.md#parity-1) and [PARITY-2](parity.md#parity-2).
2. **Legacy switches.** The resourcesUI/machinesUI "off" paths survive, although both switches have defaulted to on since 1.15.7, and the renders still pin them off ([APP-A-2](#app-a-2)).
3. **Repeated work on hot paths.**
   - Each hover move or animation frame can re-bucket the history up to three times ([APP-A-3](#app-a-3)).
   - Each sample line is JSON-decoded twice, and every mirror's reload re-runs even for tabs not shown ([APP-A-4](#app-a-4)).
   - Each 10 s tick re-parses the reservation history ([APP-A-5](#app-a-5)).
4. **A god object.** `Store` mixes tabs, engine, share, AI, upgrades and install ([APP-A-6](#app-a-6)). Its copy-pasted Python child launchers are [APP-B-6](app-b.md#app-b-6).

Splitting the file into several files is [APP-B-1](app-b.md#app-b-1).

<a id="app-a-2"></a>
## APP-A-2 · Retire the resourcesUI-off and machinesUI-off popups (default on since 1.15.7); until then, render the default

- **Kind:** simplification
- **Impact:** high
- **Effort:** L
- **Confidence:** confirmed. Retiring the off layout is an owner decision for both surfaces, the app and `oomph top`.
- **Files:** `app/oomph.swift:40-49`, `app/oomph.swift:567-599`, `app/oomph.swift:1925`, `app/oomph.swift:2172`, `app/oomph.swift:2215`, `app/oomph.swift:2365`, `app/oomph.swift:2521-2523`, `app/oomph.swift:2978-2997`, `app/oomph.swift:4049-4085`, `app/oomph.swift:4306-4335`, `app/oomph.swift:5205-5291`, `app/oomph.swift:5461-5467`, `app/oomph.swift:5853-5919`, `app/oomph.swift:6108-6262`, `app/oomph.swift:6537-6582`, `app/oomph.swift:6788-6836`, `app/oomph.swift:9400-9425`, `app/oomph.swift:9765-9771`, `tools/renderfixture.py:58`, `tools/renderfixture.py:90`, `tools/selftest.py:3961-3962`, `tools/linuxvectors.py:158`, `tools/linuxvectors.py:204-232`, `daemon/oomph_top.py:206-216`, `tools/toptest.py:906-927`
- **Also covers:** APP-B-5
- **See also:** VIEW-6 (the `oomph top` twin of this decision), APP-B-1 (preferably do this first, so the split does not move dead code; the split does not wait for it)

**Problem.** Both switches read "on" where they were never set (`uiSwitch`, 46-49), but the app keeps the complete legacy popup alongside the new one. `resourcesUIOn` appears 58 times (43 of them after line 5000), and `machinesUI` 29 times.

The off path includes:
- `stats`, `macStats`, `linuxStats`, `LinuxStat`, `topAppTile` and `groupTile`, used instead of `tilesRow`
- `ChartLegend`, used instead of `ResourceLegend`
- a second `MemoryChart` call (6576-6581) and the legacy chart (4054-4084), which differs from `resourceChart` (4306-4335) in its marks (`ramMark`/`areaMarks` against `capacityMarks`/`resourceMarks`) as well as its scales
- dual texts in `reservedList`, `reservationRow`, `rowHelp`, `moreLine` and `reservationTail`
- dual tour copy (6788-6836), dual `stripHeight` and `chartHeight`, a second branch of `updateIcon`, and `ReservationCard`
- the purpose colours (`Reservation.color`/`palette`/`colorIndex`, 567-599), which only the off path reads (through `tint`, 584)
- `LinuxTab.tiles`, called only from the off path (5877) and the vectors (9768)

Several functions read as `if resourcesUIOn { ... } else { <old code, unindented> }` (6201-6204, 6241-6244, 6545-6552). `Store.worst` reads the global switch inside a function that should be pure (2995), so `multires` grew an `aggregate:` parameter just so the vectors can force it (2978-2980).

The renders pin both switches OFF by default (`renderfixture.py:58` sets `-resourcesUI NO` and `-machinesUI NO`; `selftest.py:3961-3962` asserts it). So the bulk of the `ALL` render set (about 95 states, light and dark) draws a layout new users no longer see, against about 60 states forced on.

**Proposal.**
1. **Release N.** Keep reading the switches, log a deprecation, and flip `renderfixture`'s `DEFAULTS` to `-resourcesUI YES` / `-machinesUI YES`, updating the selftest assertion. Keep the explicit pin, so a future switch cannot leak this Mac's settings. Then `renderfixture --against OLD` compares the on layout across builds.
2. **Release N+1.** Delete the off branches, the legacy chart, the purpose colours and the `color_index` vector group, the switch-dependent defaults of `worst`/`multires` (always aggregate), the conditional second decode in `parse` ([APP-A-4](#app-a-4)), the `resourcesUIOn` guards, and the `machinesUI` guards that only hide tabs. `--against` against release N holds it. The `fxr`/`fxn` "switch off" renders are deleted rather than re-baselined.
3. **The Linux tile vectors.** `LinuxTab.tiles` and `linux.json`'s `tiles` group go with the off path, but `linuxvectors.py` also checks tile labels against the roadmap's word matrix (204-232), and its `legend` inputs are derived from the tile cases (158). Re-point the matrix check to the on-path tiles (or `LinuxTab.memoryTile`), and build the legend inputs independently. Python's `linux_tiles` stays in use.
4. **`oomph top`.** Retire the off path in the same release with [VIEW-6](view.md#view-6): `top.json`'s `"resourcesUI": false` and its tests (`toptest.py:906-927`).

**Risk, compatibility, migration.** Users who ran `defaults write local.oomph.menubar resourcesUI -bool NO` (documented in the 1.15.7 notes) lose the old popup and the plain pressure chip; announce it a release ahead. There are no stored goldens: the render check is a byte comparison of an OLD build against the NEW one, which is why the defaults flip one release before the deletion. No ledger, mirror or file-format cost.

**Evidence.** `grep -c resourcesUIOn app/oomph.swift` gives 58; `grep -c machinesUI` gives 29. `renderfixture.py:58`: `DEFAULTS = ["-aiOn", "NO", "-machinesUI", "NO", "-resourcesUI", "NO", ...]`, with `RON` at :90 used only for some renders.

<a id="app-a-4"></a>
## APP-A-4 · History loading decodes each sample line twice, and every mirror's "changed" event reloads that machine's points even when its tab is not shown

- **Kind:** performance
- **Impact:** medium
- **Effort:** S
- **Confidence:** confirmed in the code. The decode timings are the reviewer's micro-benchmark and were not reproduced in verification.
- **Files:** `app/oomph.swift:337-346`, `app/oomph.swift:504-511`, `app/oomph.swift:2315-2372`, `app/oomph.swift:2616`, `app/oomph.swift:2782-2808`, `daemon/oomph_sync.py:2113`
- **See also:** MACHINES-1 (part b, re-parsing today's mirror file after each rename, is fixed there), APP-A-2 (removes the conditional second decode)

**Problem.** `parse()` decodes every line twice when the resources are on: once as `ChartSample`, then as `ChartSampleR` (2356, 2365).

`engineData` calls `reloadPoints` for any machine on a `samples`, `ledger` or `events` change (2796-2799). The sync engine follows every wanted machine up to `MAX_MACHINES`, not only the focused one (`oomph_sync.py:2113`), so mirror tabs that are not shown re-parse their files on every live tick. Each reload also re-runs `multires` over 14 days, plus [APP-A-5](#app-a-5)'s reservation reload.

**Proposal.**
- **(a) Decode once.** One `ChartRow` `Decodable` holding the memory fields plus the resource blocks. Every resource field stays `Soft`, including `disk_free_gb`, so a malformed resource field never drops the memory point; today's separate `try?` guarantees that. With [APP-A-2](#app-a-2), the switch-dependent second decode disappears anyway.
- **(c) Reload only the shown machine** on "changed". Other tabs mark themselves dirty and reload when selected (`select()` already calls `refreshAll`, 2616). Badges and critical state come from `refreshCurrent`, not from history, so they are unaffected.
- **(b)** The tail-only re-parse after a mirror rename is no longer needed once [MACHINES-1](machines.md#machines-1)'s append path keeps the inode. If it is wanted earlier: remember the last parsed `t`, and on a new inode scan back from the end to the first line at or below it. That is valid because `merge_day` writes rows deduplicated and sorted. Fall back to a full parse on a backfill.

**Risk, compatibility, migration.** (a) changes decode semantics slightly. The `Soft` wrapping must keep today's "drop only the resource part" behaviour; add a render with a malformed `disks`. No file-format change.

**Evidence.** Reviewer's micro-benchmark with the app's own structs (lines 224-346 and 504-511 copied), `swiftc -O`, 2,880-line day files:

| Lines | Two decodes | One merged decode |
|---|---|---|
| slim fixture lines (538 B) | 44.7 ms | 33.6 ms |
| full 4 KB lines | 160.7 ms | 105.4 ms |

That is about −25 to −35 % per day file. A cold 14-day load is about 0.6-2.2 s of `loadQueue` CPU.

<a id="app-a-3"></a>
## APP-A-3 · `MemoryChart` can recompute columns, strips and the whole Chart on every pointer move, and every machine's change re-renders the shown chart

- **Kind:** performance
- **Impact:** medium
- **Effort:** M
- **Confidence:** plausible. The structure is confirmed, the magnitude is not. `points` is the multires history (a few thousand points), so one columns pass may cost only about 1 ms, and whether the Chart re-diff dominates is unmeasured. To settle it: add `os_signpost` intervals around the GeometryReader content, `TimeAxis.columns` and the Chart construction. Then sweep the pointer over a 14-day chart (fxr fixture, resources on, focus=net, rows shown) in Instruments with SwiftUI View Body and Hitches, counting columns calls and ms per pointer event. Also check whether `MemoryChart.body` reruns on an engine "changed" event for a tab not selected.
- **Files:** `app/oomph.swift:474-499`, `app/oomph.swift:2420-2423`, `app/oomph.swift:4029-4033`, `app/oomph.swift:4046-4111`, `app/oomph.swift:4166-4167`, `app/oomph.swift:4377-4380`, `app/oomph.swift:4481-4506`, `app/oomph.swift:4560`, `app/oomph.swift:4573-4575`, `app/oomph.swift:4661-4703`, `app/oomph.swift:4733`, `app/oomph.swift:5049-5050`
- **See also:** APP-B-2 (leaf state in `PopoverView`; the same `objectWillChange` forwarding)

**Problem.** `hoverX` and `stripHover` are `@State` on `MemoryChart` (4031, 4033). They are set on every `onContinuousHover` `.active` (4733, 4560) and read inside the root GeometryReader's content. So each pointer move can re-run the whole body:
- `axis.columns` with identical arguments, up to three times: at 5050, in `resourceEntries` (4167, when the focus is not memory) and in `rowsLayer` (4380). Each run calls `Store.worst` per bucket, which with resources on is `Point.aggregate`, allocating about 15 arrays per bucket (474-499).
- the grid lines and axis labels
- a Chart of about 360 columns × 4 series, diffed again
- `stripRects` for every band. On a strip hover, `stripHit` re-runs `stripRects` per band (4664) and `otherRects` per band (4699).

Separately, `Store` forwards `objectWillChange` from every `MachineStore` (2420-2423), so a sync event for a tab not shown can re-render the shown chart.

**Proposal.**
1. **The main lever.** Move `hoverX` and `stripHover` into child overlay views (`HoverOverlay`, `StripHoverOverlay`) that receive the frozen chart data, so a pointer move invalidates only the overlay. `renderHoverX` and `renderStripHover` initialise the child's state, as today.
2. Make a `ChartFrame` value (columns, entries, away, gap and missing bands, grid, labels, band rects), computed once per (`axis.animatableData`, `axis.now`, points and gaps identity, focus, rows), and shared by the chart, the rows, the strip and the hover. During a range morph it is still recomputed per frame, which is required, but once instead of three times.
3. Forward a machine's `objectWillChange` only for the selected machine and This Mac (the chip). Move build and AI progress into their own `ObservableObject`s ([APP-A-6](#app-a-6)).

**Risk, compatibility, migration.** Behaviour stays the same; the static renders catch regressions. `MemoryChart` is driven per frame through `animatableData`, so any memo key must include `lgRange` and `blend`. The hover card needs points, events and reservations, so pass references, not copies. No compatibility cost.

**Evidence.** `@State private var hoverX: CGFloat? = renderHoverX` (4031) is read in `hoverLayer` inside `.overlayPreferenceValue` inside `GeometryReader { geo in ... }` (4047-4110). `let cols = axis.columns(points, time: { $0.id }, gaps: gaps, f, reduce: Store.worst)` appears verbatim at 4167, 4380 and 5050.

<a id="app-a-6"></a>
## APP-A-6 · `Store` is a 1,100-line god object: split it into observable controllers

- **Kind:** code-quality
- **Impact:** medium
- **Effort:** L
- **Confidence:** confirmed
- **Files:** `app/oomph.swift:2395-3500`, `app/oomph.swift:3250`, `tools/selftest.py:3004-3010`
- **See also:** APP-B-6 (the CLI runner, which took this finding's launcher half), APP-B-1 (the file split), APP-A-3

**Problem.** `Store` (about 2395-3500, 41 `@Published` properties) mixes:
- the range and resource selection
- machine tabs and engine IPC
- connect and share state
- AI connection and reports (keychain)
- app upgrades (check, changelog, build, swap)
- privileged install and launch-at-login

Everything is `@Published` on `Store`, so each build output line (`buildLines`, capped at 400 by 3250) or AI progress update may re-render the whole popup. That last part is plausible: SwiftUI may skip `MemoryChart` when its inputs are unchanged.

**Proposal.** Split `Store` into `ObservableObject`s, each with its own `@Published` state:
- `Machines`: tabs, engine, share and connect
- `Upgrades`
- `AIReports`
- a thin `Store`: range, selection and actions

The popup observes the controller it draws. Do it mechanically, one controller at a time, after [APP-B-1](app-b.md#app-b-1) has put each in its own file, and on top of [APP-B-6](app-b.md#app-b-6)'s runner.

**Risk, compatibility, migration.** Views reference `store.x` throughout the second half, so the split touches many call sites. `selftest.py:3004-3010` greps the Swift source for `func reportToken(` and for where `Keychain.get` is placed; those assertions must follow the code into its new type and file. No compatibility cost to files or ledgers.

**Evidence.** `Store` spans 2395 to about 3500 with 41 `@Published` properties.

<a id="app-a-5"></a>
## APP-A-5 · Reservations are re-read and re-merged on every reload, with no change stamp

- **Kind:** performance
- **Impact:** low
- **Effort:** S
- **Confidence:** plausible. To settle it: stat `ledger.json` and `reservations.jsonl` (inode, size, mtime) over a few minutes of a live logger with one lease held, to see how often each changes. Then signpost `loadReservations` with a generated 8 MB `reservations.jsonl`, to get its milliseconds per 10 s tick.
- **Files:** `app/oomph.swift:188`, `app/oomph.swift:623-627`, `app/oomph.swift:2166-2173`, `app/oomph.swift:2182-2198`, `app/oomph.swift:2208-2220`, `app/oomph.swift:2288-2296`, `app/oomph.swift:2909-2958`, `daemon/oomph.py:5276`
- **See also:** PARITY-2 (the larger move), CLI-B-1 (`ledger.json` is rewritten on most hooks today)

**Problem.** Every `reloadPoints` runs `loadReservations`: every 10 s tick while the popup is open, and every mirror "changed" event. It reads up to 8 MB of `reservations.jsonl` (`historyCap`, 188) and `ledger.json`, and JSON-parses every line. `loadEvents` already skips unchanged files by stamp (2288-2296). `mergeReservations` builds a full `Reservation` (segments plus `readVector`) for every record just to learn its id (2918-2919), then again for each merged key (2931). `apply()` assigns all `@Published` arrays even when nothing changed (2166-2173), so every tick re-renders the popup.

**Proposal.**
1. Stamp `reservations.jsonl` and `ledger.json` by (inode, size, mtime), as `loadEvents` does. The history log is replaced whole on each append (`oomph.py:5276`), so its inode changes reliably. `ledger.json` may be rewritten on most samples today ([CLI-B-1](cli-b.md#cli-b-1)), so the stamp mostly saves the history log's parse.
2. Cache the merged records. When the files are unchanged, recompute only what depends on `now`: lease expiry, lapse, holder liveness and the 14-day cut-off.
3. Add a static `Reservation.key(o) -> String?` with the same guard as `init` (a string id, numeric `requested` and `gb`; 623-624), so hostile records the merge drops today are still dropped. Hoist the leases' id `Set` out of the reset check.
4. Publish only when the stamp or the `now` bucket changed.

**Dropped.** Reusing `bandBlocks["memory"]` as the reservations list. That one stacks `rs.filter(\.holdsMemory)` (2184), while the return value stacks all reservations (2219). The return value feeds the list, the 24 h count and `stripBands`, so reusing it would drop CPU-only, disk-only and network-only bookings. The reset check is also cheap (live, unended keys × leases), so it is a tidy-up, not a complexity win.

**Risk, compatibility, migration.** Liveness (`kill(pid,0)`) and expiry must still be re-evaluated every tick even when the files are unchanged, or a dead holder's lease would linger until the next write. `chart.json`'s `merge` group pins the semantics. No format or compatibility cost.

**Evidence.** 2918-2919: `guard let o = ..., let r = Reservation(o) else { continue }`, where only `r.id` is used. For scale, `JSONSerialization` on 11.7 MB of 4 KB lines took 98.5 ms in [APP-A-4](#app-a-4)'s benchmark.

<a id="app-a-8"></a>
## APP-A-8 · Two Swift functions exist only for the vector harness, while the popup draws through other code that no vector pins

- **Kind:** tests
- **Impact:** low
- **Effort:** S
- **Confidence:** confirmed
- **Files:** `app/oomph.swift:788-801`, `app/oomph.swift:1204-1216`, `app/oomph.swift:3582-3613`, `app/oomph.swift:6036`, `app/oomph.swift:6043`, `app/oomph.swift:6615`, `app/oomph.swift:9968`, `app/oomph.swift:10013`
- **See also:** PARITY-8 (the harness more broadly)

**Problem.**
- **The flag's short form.** `Tile.flagText(short: true)` is called only from the chart-vectors runner (9968). The popup draws the flag slot with `ResourceTile.flag(_ short: Int)` (3587-3613), a separate five-level scheme that no vector sees. The long `flagText` is shown: the tile's VoiceOver label (6036) and its tooltip (6043) use it. So only the drawn short forms are unpinned.
- **The bands.** `Reservation.bands` and `bandResources` (788-794) are called only from the harness (10013). Since 1.15.5 the popup uses `stripBands` (799-801, called at 6615).

**Proposal.**
1. Express the drawn flag as a pure function, `Tile.flagParts(short: Int) -> [(text, style)]`, used by both `ResourceTile.flag` and the harness. Pin all five levels against `oomph_view.flag_text` extended to the same levels, or declare them app-only. Delete `flagText(short:)`.
2. Delete `Reservation.bands` and `bandResources`. Pin `stripBands` in the `rows` group instead, so the popup's band choice is covered. `oomph top`'s Python `bands` stays tested by toptest.
3. Rule for the harness ([APP-B-9](app-b.md#app-b-9)): it may call only functions the app itself uses.

**Risk, compatibility, migration.** `chart.json`'s expectations for `tiles` and `rows` must be regenerated with `tools/chartvectors.py --app BINARY --write`, which needs one app build. No user-visible change.

**Evidence.** `grep -n 'flagText(short' app/oomph.swift` gives 1206 (the definition) and 9968 (the harness). `grep -n 'Reservation.bands(' app/oomph.swift` gives only 10013.

<a id="app-a-10"></a>
## APP-A-10 · Small duplicates and per-call allocations: identical formatters, two away rules, `DateFormatter`s per call

- **Kind:** simplification
- **Impact:** low
- **Effort:** S
- **Confidence:** confirmed
- **Files:** `app/oomph.swift:322-325`, `app/oomph.swift:474`, `app/oomph.swift:491`, `app/oomph.swift:816`, `app/oomph.swift:844`, `app/oomph.swift:1143-1146`, `app/oomph.swift:1299`, `app/oomph.swift:1365`, `app/oomph.swift:1620`, `app/oomph.swift:1641`, `app/oomph.swift:2226`, `app/oomph.swift:2357`, `app/oomph.swift:3826-3869`, `app/oomph.swift:4898-4901`, `app/oomph.swift:5068-5073`
- **See also:** APP-B-3 (one `enum Fmt` for the second half's formatters), VIEW-9 and NETGPU-11 (the Python twins)

**Problem.**
- `Tile.mbps` (1299) and `Tile.q` (1365) have identical bodies.
- `Reservation.amtG` (816) and `netNum` (844) differ only by the "G".
- `LinuxTab`'s clamping `int` is defined twice (1620, 1641).
- The away rule is written twice, in `Sample.isAway` (322-325) and inline in `parse` (2357), so a change to the 300 s rule must be made in both.
- `DateFormatter`s are built per call in `quotaHelp` (1143), `loadHistory` (2226) and `MemoryChart.when` (5071). The last runs per hover or remedy text, not per frame.
- `gridLines` and `axisLabels` (3826-3869) duplicate the same clock-aligned stepping loop, and both run per frame.
- There are three `mean`s, but they are not equivalent. 474 and 491 are Float means over input that is already filtered; 4898 filters NaN itself and returns `Double?`.

**Proposal.**
- Fold `q` into `mbps`, and `amtG`/`netNum` into one formatter plus a suffix.
- One `Away.isAway`, used by both `Sample` and `parse`.
- Static cached formatters, in the same `enum Fmt` as [APP-B-3](app-b.md#app-b-3). Keep `MemoryChart.when`'s locale behaviour: unlike `quotaHelp`, it deliberately does not set POSIX.
- One `TimeAxis.ticks(f, plotW, minSpacing)` generator that both `gridLines` and `axisLabels` consume.
- Merge the means only where the callers' pre-filtering is kept.

**Risk, compatibility, migration.** The vectors pin the formatted words (tiles, rows, hover, mapper, labels), so these changes are safe against them.

**Evidence.** 1299: `static func mbps(_ x: Double) -> String { x >= 10 ? String(format: "%.0f", x) : String(format: "%.1f", x) }`. 1365 has the same body under the name `q`.

<a id="app-a-9"></a>
## APP-A-9 · Defensive JSON parsing in `Reservation` is repeated by hand: strict-bool, number-not-bool, flag extraction, per-resource ternaries

- **Kind:** code-quality
- **Impact:** low
- **Effort:** M
- **Confidence:** confirmed
- **Files:** `app/oomph.swift:587-592`, `app/oomph.swift:652-661`, `app/oomph.swift:671-764`, `app/oomph.swift:778-786`, `app/oomph.swift:900-931`
- **See also:** PARITY-2 (which would replace most of this with `Decodable` structs)

**Problem.** `readVector` and its helpers repeat the same patterns:
- The "is a real Bool" test appears twice (702, 725-726), each as `(x as? Bool) == true && CFGetTypeID(x as CFTypeRef) == CFBooleanGetTypeID()`.
- The "NSNumber but not a Bool" test appears four times (590, 653, 658, 708).
- Flag extraction appears three times (697, 713, 734), with different guards around it.
- Per-resource dispatch uses nested ternaries (780).
- `totals` has seven near-identical filter/reduce blocks (903-929).

Adding a resource means editing about 8 scattered places.

**Proposal.**
- Add a small `JSON` accessor, `extension Dictionary where Key == String` with `num(_:)`, `strictBool(_:)`, `amt(_:)`, `since(_:)` and `flag()`. It replaces the copies; the guards around the three flag sites stay at the call sites.
- Store per-resource amounts in a `[Resource: Held]` (amount, used, segs, flag) instead of 20 optional fields.
- Make `totals` table-driven.

If [PARITY-2](parity.md#parity-2) lands, most of this is superseded. Do PARITY-2 first, or this as the cheap interim.

**Risk, compatibility, migration.** `chart.json`'s `merge`, `rows` and `agent` groups pin the parsing results, including hostile cases. Keep the bounds exactly: 0…1e6, bools rejected as numbers, strings cut to 200 or 8 characters.

**Evidence.** 702: `let unified: Bool = (v["unified"] as? Bool) == true && CFGetTypeID(v["unified"] as CFTypeRef) == CFBooleanGetTypeID()`. 725-726 is the same test for `unmanaged`.

## Merged into other findings

| Id | Title | Verdict | Now part of |
|---|---|---|---|
| APP-A-1 | One source of truth for the popup's words: the bundled CLI as a view-model child, geometry stays in Swift | plausible | [PARITY-2](parity.md#parity-2) (rows and merge through a child), [PARITY-1](parity.md#parity-1) (capsule and tiles in current.json) |
| APP-A-7 | Split oomph.swift into layered files and remove the model→view dependencies that block it | confirmed | [APP-B-1](app-b.md#app-b-1) |
