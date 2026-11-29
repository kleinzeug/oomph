# The app (second half)

Scope: lines 5000-10097 of `app/oomph.swift`, the presentation layer and the app's dev tooling. Part of the [refactor review](README.md).

This half contains:
- `PopoverView`, a single 2,085-line struct with 15 `@State` properties. It covers the header, the tiles, the reservation list, five callouts, the tour, the upgrade/changelog/build drawer, the AI dialog and the footer.
- the connect and share flow: `ConnectInput`, `ConnectDraft`, `Store`'s connect extension, `ConnectView`, `ShareView`
- `AppDelegate`'s panel sizing and its 10 s tick
- `ChipIcon`
- about 520 lines of render and parity-vector harness, which ship in the binary

The code works and carries a lot of hard-won layout knowledge. Its costs are structural:
- **One state owner.** The god view owns everything, so leaf state (a token being typed, a hover, a "copied" tick) and every machine's refresh invalidate the whole popup ([APP-B-2](#app-b-2)).
- **The legacy path.** The resourcesUI-off path is woven through 43 branches here; retiring it is [APP-A-2](app-a.md#app-a-2).
- **Duplication.** Callout chrome ([APP-B-4](#app-b-4)), incident rows ([APP-B-10](#app-b-10)) and CLI process plumbing ([APP-B-6](#app-b-6)) are each duplicated three to nine times.

The incident rows have already drifted into a bug: clicking an incident on a Linux tab, or the compact one-liner on any remote tab, does nothing.

The biggest levers, in order:
1. Split the file along these seams ([APP-B-1](#app-b-1)).
2. Give leaf views their own state.
3. Retire the off path.
4. One CLI runner.

<a id="app-b-1"></a>
## APP-B-1 · Split `oomph.swift` into layered files and `PopoverView` into sub-views with their own state

- **Kind:** architecture
- **Impact:** high
- **Effort:** L (raised from M in the review revision: a large mechanical move is L on the README's scale)
- **Confidence:** confirmed. Old upgraders never name `app/oomph.swift`, so `main`'s `build-app.sh` may glob.
- **Files:** `app/oomph.swift:1-10097`, `app/oomph.swift:388-389`, `app/oomph.swift:567-584`, `app/oomph.swift:812`, `app/oomph.swift:861-896`, `app/oomph.swift:954`, `app/oomph.swift:1054-1067`, `app/oomph.swift:2056`, `app/oomph.swift:5417-7508`, `app/oomph.swift:7787-9064`, `app/oomph.swift:9066-9513`, `app/oomph.swift:9515-10039`, `build-app.sh:16-17`, `tools/brandlint.py:39`, `tools/brandlint.py:181-182`, `tools/brandlint.py:213`, `tools/brandlint.py:221`, `tools/brandlint.py:244`, `tools/selftest.py:3004-3009`, `daemon/oomph_upgrade.py:158-167`
- **Also covers:** APP-A-7
- **Depends on:** AI-UPGRADE-1 (the build-script contract test and the `app/*.swift` glob)
- **See also:** APP-A-2 (preferably first, so the legacy popups are not moved; not a blocker, see Risk)

**Problem.** A single 10,097-line file hides the parity surface and the layering:
- **`PopoverView`.** One struct (5417-7508) holds the header and mirror header, the tiles row, the reservations list, five callouts, the incidents list, the guided tour (`tourPlan` alone is 107 lines), the upgrade button, the changelog, the build drawer, the AI connect dialog with its network call, and the footer. Four of its 15 `@State` properties are internal, not private, only so that `renderPopup` can inject them. A comment at 5991 says CI's older Swift (6.1) could not type-check the tile row as one expression.
- **Unrelated material after it.** The connect/share flow (about 1,280 lines), `AppDelegate` and `ChipIcon` (about 450 lines), and the render/vector harness (about 520 lines).
- **Model types call into the view type `MemoryChart`:**
  - `ChartEvent.init` uses `MemoryChart.duration` (388-389)
  - `Reservation.bandTop` uses `MemoryChart.stripTop` (812)
  - `useFigure` and `statusText` use `MemoryChart.duration`/`shortDuration` (861-896, 954)
  - `MachineStore.remedy` uses `MemoryChart.when` (2056)
- **The model carries SwiftUI `Color`s.** `Reservation.palette`, the agent colours (569-584) and `Resource.color` (1054-1067).

So the rules cannot be compiled or tested without SwiftUI, nor moved to their own file cleanly.

**Proposal.** Keep one `swiftc` call (`swiftc -O -wmo ... app/*.swift`) with a fixed, sorted file list. Proposed layout:

| File | Contents |
|---|---|
| `Formats.swift` | the `Decodable`s |
| `Rules.swift` | `Reservation`, `ResBlock`, `Verdict`, `Tile`, `Selection`, `LinuxTab`; Foundation only, with a small `Fmt` enum (`duration`, `shortDuration`, `when`, `mbps`, `amtG`, `gb`) that replaces the calls into `MemoryChart` |
| `Palette.swift` | the resource and agent colours, as View-layer extensions |
| `MachineStore.swift`, `Store.swift` | the stores (or the controllers of [APP-A-6](app-a.md#app-a-6)) |
| `TimeAxis.swift`, `MemoryChart.swift` | the chart |
| `Popup/PopoverView.swift` | body, overlays and state only |
| `Popup/Header.swift`, `Tiles.swift`, `Reservations.swift`, `Callouts.swift`, `Incidents.swift`, `Tour.swift`, `Upgrade.swift`, `AIConnect.swift` | the popup's sections |
| `Connect/ConnectInput.swift`, `ConnectFlow.swift`, `ConnectView.swift`, `ShareView.swift` | the connect and share flow |
| `App/AppDelegate.swift`, `App/ChipIcon.swift`, `App/Brand.swift` | the app shell; `Brand.swift` keeps `let brand` and `descriptor` where the tools can find them |
| `Dev/Render.swift`, `Dev/Vectors.swift` | the harness |

Move pieces as `extension PopoverView` first, then promote the parts that own state (the AI dialog, the tour, the report pair) to child Views.

**Risk, compatibility, migration.**
- **Access control.** Swift `private` is file-scoped. `PopoverView`'s `@State private var` fields and private helpers cannot be reached from an `extension` in another file, so the pure-move commit must widen them to internal or move them as fileprivate along with their users. That is mechanical, but not a zero diff.
- **`-wmo`.** Without it, `-O` compiles per file in batch mode, and the generic `TimeAxis.columns<P>`/`awayBands<P>` on the per-frame path lose cross-file specialisation. Check build time on CI's Swift 6.1.
- **Tooling.** Tools that read the single file must read the sorted `app/*.swift`: `build-app.sh:17`; `brandlint.py:39` (its `SWIFT` tuple feeds rule loops at 213, 221 and 244) and `:181-182`; and `selftest.py:3004`, whose keychain check spans `func loadDraft` to `func fetchOllamaModels` in one string and should key on a file plus function names. Docstrings in `tools/*vectors.py`, `daemon/oomph_view.py` and `README.md` name the file.
- **Old upgraders.** Installed copies upgrade by running `main`'s own `build-app.sh` (`oomph_upgrade.py:158-167`), and CI's "Old upgraders build this commit" (v1.6.2, v1.8.1) proves that path.
- **Migration.** A pure-move commit with `renderfixture --against` byte-identical, then the state extractions.
- **Order against [APP-A-2](app-a.md#app-a-2).** Retiring the off popups first would spare moving their code, but APP-A-2 is an owner decision that spans two releases. So this split does not wait for it. If the split comes first, the off-path code moves with its users, into the same files (`Popup/*`, `LinuxTab`), and APP-A-2 later deletes it from there. The pure-move commit then carries the off-path branches as well (43 in this half alone), but needs no extra design work. If the owner decides APP-A-2 soon, do it first.

**Evidence.** `PopoverView` runs from 5417 to `MachineTab` at 7508, with its `@State` properties at 5419-5435. `build-app.sh:16-17`: `swiftc -O -swift-version 5 -parse-as-library ... app/oomph.swift`.

<a id="app-b-10"></a>
## APP-B-10 · Four incident-row variants have drifted: on Linux tabs, and in the compact line on any remote tab, a click opens nothing

- **Kind:** code-quality (bug)
- **Impact:** medium
- **Effort:** S
- **Confidence:** confirmed from git history. One uncertainty remains: that `oomph --machine <linux-mirror> incident <id> --html` draws a Linux mirror's report. `cmd_incident` under `--machine` reads the mirror's `LOG_DIR`, so it very likely does.
- **Files:** `app/oomph.swift:2063-2070`, `app/oomph.swift:2389-2390`, `app/oomph.swift:3044-3048`, `app/oomph.swift:6630-6746`, `app/oomph.swift:6844`

**Problem.** Four pieces of code draw incidents:
1. the inline list's Button with its context menu (6659-6675)
2. `incidentButton`, used for Linux tabs (6693-6703)
3. `quietRow` (6707-6728) and `row` (6730-6746), which share their layout
4. the level-5 compact one-liner (6645-6649)

In 1.14.2 (6b63dc4) other machines' incident reports were enabled. The main list changed from `Button { if m.isLocal { store.open(inc) } }` to `Button { store.open(inc) }`, and "Open report" became unconditional. `Store.open` passes `--machine` (3044-3048). That change missed `incidentButton` (added in 1.13.3, 78f054d) and the one-liner (added in 1.11.0, 1ac5d72), which still guard on `m.isLocal`.

Linux rows appear only on remote Linux tabs (`quiet = isLinux ? still : []`, 2389-2390). So clicking an incident on a Linux tab does nothing, and neither does the one-liner on any remote tab. The tour text (6844) still promises clicks only on This Mac. Each row also allocates its own `DateFormatter` ([APP-B-3](#app-b-3)).

**Proposal.**
- One `IncidentRow(inc, style: .normal(unseenAfter:) / .quiet(earlier:) / .summary)` view, plus one `incidentMenu(inc, canOpen:)`.
- One `canOpen` rule on `MachineStore`, or no guard at all, as in the main list. Use it in all four places and in the tour text.
- Add "Open report" to `incidentButton`'s context menu.

**Risk, compatibility, migration.** The renders with Linux tabs (`fxr`, `tour:2`) pin the look. Add a render with `fxr` plus a level-5 state.

**Evidence.** 6663: `Button { store.open(inc) } label: { row(inc) }` (no guard). 6694: `Button { if m.isLocal { store.open(inc) } } label: { row(inc) }`. 6645: `Button { if m.isLocal { store.open(inc) } }`.

<a id="app-b-4"></a>
## APP-B-4 · Callout chrome is copy-pasted five times, with arrow centres hard-coded apart from the bubble widths, and five identical anchor keys

- **Kind:** simplification
- **Impact:** medium
- **Effort:** S
- **Confidence:** confirmed
- **Files:** `app/oomph.swift:5040-5043`, `app/oomph.swift:5197-5200`, `app/oomph.swift:5490-5584`, `app/oomph.swift:5892-5919`, `app/oomph.swift:6265-6296`, `app/oomph.swift:6323-6350`, `app/oomph.swift:6366-6517`, `app/oomph.swift:7417-7447`, `app/oomph.swift:7654-7668`, `app/oomph.swift:7723-7735`, `app/oomph.swift:7771-7774`, `app/oomph.swift:8548-8551`

**Problem.** Five callouts repeat the same block: a `CalloutArrow` fill plus stroke overlay, 16×8, offset by `arrowX - width/2`, then padding, a `.regularMaterial` rounded background, a stroke and a shadow (6289, 6398, 6447, 6471, 7439).

The `width/2` is hard-coded as 160 (6403, 6476) or 158 (7443), while the bubble widths (320, 316) are set separately at the call sites (5518, 5532). Changing a callout's width therefore silently misplaces its arrow; this is a latent bug.

Four `overlayPreferenceValue` blocks (5514-5584) repeat the GeometryReader, the left clamp, a click-catcher and a transition. Five `PreferenceKey`s (More, TopApp, Remedy, Star, Plus) are byte-identical. `topAppsCallout` and `consumersCallout` draw the same ranked row (6410-6431, 6484-6507). `topAppTile` and `groupTile` are the same button.

**Proposal.**
- `struct Callout<Content: View>: View { edge; arrowX; width; content }`, which derives the arrow offset from the width, never from a literal.
- An `.anchoredCallout(isPresented:, anchor:, width:, edge:, dismissOnTapOutside:, arrowX:)` modifier over one `[CalloutAnchor: Anchor<CGRect>]` key, the pattern `TourAnchorKey` already uses (7723-7735). The four overlays differ:
  - The AI callout is bottom-anchored with `+ 28` and has no click-catcher.
  - TopApps and Remedy are top-anchored with `r.midX - w + 40`.
  - More uses `r.minX + 40 - w/2`, with a width that depends on the switch.
  - The transition anchors differ.

  So these are parameters. The single anchor key is a nice-to-have.
- `RankedList(items:, color:, format:)` for the top-apps and consumers rows. `FigureButton` for the two tile buttons. A `.cardChrome()` modifier.

**Risk, compatibility, migration.** The renders are pixel-exact, so each callout's offsets, paddings and arrow direction must be kept, and `renderfixture --against` must stay byte-identical. The `PlusAnchorKey` popover in render mode (5490-5513) draws its arrow differently and keeps its own style flag. This saves about 150-200 lines.

**Evidence.** `.offset(x: arrowX - 160)  // centre of a 320-wide bubble` (6476) and `.offset(x: arrowX - 158)  // centre of a 316-wide bubble is 158` (7443). Five identical `static func reduce(value: inout Anchor<CGRect>?, ...) { value = value ?? nextValue() }`.

<a id="app-b-2"></a>
## APP-B-2 · Leaf state in `PopoverView` re-renders the whole popup, the chart included

- **Kind:** performance
- **Impact:** medium
- **Effort:** M
- **Confidence:** plausible. The facts hold; whether this costs visible CPU cannot be settled without building the app. To settle it: in a dev build, add `let _ = Self._printChanges()` (or an `os_signpost`) to `MemoryChart.body` and `PopoverView.body`. Then type into the AI token field, hover the chip, let the "copied" flip fire and let a hidden mirror tab update, and count the chart body evaluations. Add a Time Profiler of the open popup with two tabs.
- **Files:** `app/oomph.swift:3996-4040`, `app/oomph.swift:5419-5435`, `app/oomph.swift:6562-6575`, `app/oomph.swift:6602-6617`, `app/oomph.swift:7290-7433`, `app/oomph.swift:7449-7454`, `app/oomph.swift:2421-2422`
- **See also:** APP-A-3 (the chart's own hover state and `objectWillChange` forwarding)

**Problem.** Transient state lives on `PopoverView`:
- the AI dialog's `draftProvider`, `draftToken`, `draftModel`, `draftURL` and `ollamaModels`, which are used only in 7291-7429
- `chipHover`, `copied` and `shakes`
- `hoveredRow`

So each keystroke in the token field, each hover of the chip and the 1.6 s "copied" flip re-evaluate the 2,000-line body: `Tile.facts`, `Verdict.capsule`, the reservation list, and a new `MemoryChart`.

`MemoryChart` (3996) is `View, Animatable`, with tuple and array-of-tuple members and no `Equatable`. It always receives freshly built inputs: `bands: stripBands` is a new array on every body (6613-6617), and `netCap`/`netShare` are fresh tuples. SwiftUI's field-wise diff therefore cannot prove it unchanged. `Store.watchMachines` (2421-2422) also forwards every `MachineStore`'s change ([APP-A-3](app-a.md#app-a-3)).

**Proposal.**
1. **First, cheap, no staleness risk.** Extract the leaf state into child Views: `AIConnectCallout` with its own draft fields, `ReportPair` with `copied`, and `HeaderChip` with `chipHover`.
2. Cache the strip bands on `MachineStore` in `apply`, keyed by `compactLevel`, so `bands` keeps array identity and SwiftUI's own diff can succeed.
3. Use `.equatable()` on `MemoryChart` only if the profile still shows chart re-runs. Its inputs also include gaps, incidents, events, reservations, floors, the network figures, cores, Linux facts and `wiredName`, so a key of `historyNow` plus `history.count` would leave the chart stale. The key must include `axis.animatableData` too.

**Risk, compatibility, migration.** The renders must stay byte-identical. The 0.5 s range morph must keep driving updates. No file or format impact.

**Evidence.** The `@State` fields are at 5419-5435. `stripBands` (6613-6617) returns `.map { k in (k, m.blocks(for: k, pool: nil)) }`, passed as `bands:` at 6569.

<a id="app-b-6"></a>
## APP-B-6 · One CLI runner instead of nine hand-built `Process`+`python3` spawns, four line-JSON readers and two AppleScript builders

- **Kind:** code-quality
- **Impact:** medium
- **Effort:** M
- **Confidence:** confirmed. The divergences between the copies are real but low in severity.
- **Files:** `app/oomph.swift:2743-2808`, `app/oomph.swift:3012-3025`, `app/oomph.swift:3052-3065`, `app/oomph.swift:3217-3268`, `app/oomph.swift:3312-3325`, `app/oomph.swift:3362-3406`, `app/oomph.swift:3432-3489`, `app/oomph.swift:8080-8098`, `app/oomph.swift:8243-8358`, `app/oomph.swift:8412-8482`, `app/oomph.swift:9566-9576`
- **Also covers:** APP-A-6 (its launcher half)

**Problem.** Every CLI call repeats `Process()`, `/usr/bin/python3`, `["-I", "-B", cliPath, ...]`, pipes and `nullDevice`. That happens nine times: 2748, 3062, 3226, 3314, 3366, 3439, 8250, 8415 and 9569. The copies diverge in several ways:
- **End of output.** The engine clears its `readabilityHandler` on empty data (2758), because "at the end of output the handler fires again and again". `upgradeNow` (3235) and `runAIReport` (3454) just `return`, and spin on EOF until `terminationHandler` hops to main, which is usually milliseconds.
- **Buffers.** The engine caps its line buffer at 1 MB (2785); the build and AI buffers are uncapped, but only for a single unterminated line.
- **Errors.** `runCLI`'s `try? p.run()` drops launch errors (3064).
- **Reading.** `runUpgradeCLI` blocks on `readDataToEndOfFile` on a global queue (a fourth pattern). `connectAI` reads only the last line (3381-3384).
- **`runAdd`.** It needs a hand-rolled two-event counter (`addOpen = 2`, 8258) and `ObjectIdentifier` staleness checks. It parses its reply as `[String: Any]` with about 20 casts (8292-8356), although `ShareStatus` right below is `Decodable`, and it copies the same three fingerprint assignments three times.
- **AppleScript.** Two sites build `do shell script ... with administrator privileges` by string interpolation (3018, 8461), each with its own -128 (user cancelled) handling. `shareRun` filters words through a regex and quotes only the last argument.

**Proposal.** In order of value per effort:
1. `struct AddReply: Decodable { ok, error, detail, fp, fp_short, revoked, side, fast, new, machine }` for `remote add`.
2. `enum Admin { static func run(argv: [String], prompt: String) async -> Result<String, AdminError> }`, which quotes every argument with AppleScript's `quoted form of` and maps -128 to `.cancelled`. It must not open a general admin-command path: keep `ShareAction`'s closed set, its id regex `^c-[0-9a-f]{8}$` (8080) and the name filter (8090).
3. One `LineReader`/`CLIHandle` (`write(line:)`, `close()`, `terminate()`) that owns the line buffer, the 1 MB cap, end-of-output handling, staleness, the both-ended rule and the main-queue hop. The engine, the build, the AI report, `ai-check`, the upgrade check and log, and connect's add all use it.
4. Optionally, a general `CLI.run(args, cli: .bundled/.installed, env:, stdin:) async -> (out, status)`. Leave `renderPopup`'s blocking read (9575) synchronous.

**Risk, compatibility, migration.** Behaviour to keep:
- the installed-vs-bundled CLI choice: `shareRun` deliberately runs the root-owned `/usr/local/libexec/oomph/oomph.py` (8098), while reports use the bundle (3052-3056)
- the token passed through the environment, never argv (3376, 3450)
- reading before waiting, to avoid a full-pipe stall (3318)
- ignoring SIGPIPE

The work spans both halves of the file. No file-format or ledger impact.

**Evidence.** Nine sites match `p.executableURL = URL(fileURLWithPath: "/usr/bin/python3")`. `readabilityHandler` appears at 2755, 3233, 3452 and 8260. `NSAppleScript` `do shell script ... with administrator privileges` appears at 3018 and 8461.

<a id="app-b-3"></a>
## APP-B-3 · The same derived values are recomputed several times per render, and `DateFormatter`s are allocated per row

- **Kind:** performance
- **Impact:** low
- **Effort:** S
- **Confidence:** confirmed. The magnitude is small: at most 5 rows plus at most 30 incidents.
- **Files:** `app/oomph.swift:1925`, `app/oomph.swift:3871-3872`, `app/oomph.swift:5068-5073`, `app/oomph.swift:5103-5104`, `app/oomph.swift:5711-5713`, `app/oomph.swift:5803-5818`, `app/oomph.swift:6108-6163`, `app/oomph.swift:6267`, `app/oomph.swift:6299-6319`, `app/oomph.swift:6519-6628`, `app/oomph.swift:6707-6746`, `app/oomph.swift:7050`
- **See also:** APP-A-10 (the first half's formatters), APP-B-2

**Problem.** One body evaluation:
- evaluates `stripHeight` three times (6567, 6568, 6585-6586), each running `stripBands`, plus `stripBands` once more itself (6569)
- reads `netFacts` three times (6572)
- per reservation row, computes `tilePool` twice and calls `showsWho` (6299), which runs `m.liveReservations` (a filter and sort, 1925)
- per row, calls `store.selection` in `reservationTail`

`now` is duplicated verbatim at 6110 and 6267. `DateFormatter`s are allocated at 5071, 6708 and 6731, although static formatters already exist (3871-3872, 5103-5104, 7050). `MemoryChart.when` allocates only for timestamps before today, so the 1 s TimelineView of an offline mirror tab allocates at most about twice a second.

**Proposal.**
- A per-body `PopupModel` snapshot, built once at the top of `body` or cached on `MachineStore` (invalidated on apply/refresh). It holds the selection, live rows and rest, `tilePool`, `now`/`asOf`, `showsWho`, the strip bands, `netFacts` and `amountsWidth`.
- One `enum Fmt` with static formatters, shared with [APP-A-10](app-a.md#app-a-10). `chartVectors` sets `TimeAxis.dayFmt.locale` to `en_US_POSIX` (9914), so shared instances must keep that harness behaviour.

Do this as a by-product of [APP-B-1](#app-b-1) and [APP-B-2](#app-b-2), not on its own merit.

**Risk, compatibility, migration.** The formatters are all used on the main actor. The renders stay byte-identical.

**Evidence.** `let f = DateFormatter(); f.dateFormat = "EEE d MMM HH:mm"` appears at 5071, 6708 and 6731.

<a id="app-b-11"></a>
## APP-B-11 · The 10 s tick reloads incidents and assigns published state while the popup is closed; the chip image is redrawn when nothing changed

- **Kind:** performance
- **Impact:** low
- **Effort:** S
- **Confidence:** plausible. Whether an ordered-out `NSHostingView` actually re-renders `PopoverView` is not established, and the I/O is tiny on this Mac (5 incidents, 40 KB). To settle it: measure the app's CPU time over 10 minutes with the popup closed (Activity Monitor or Time Profiler), plus a signpost in `PopoverView.body`. Compare with a build whose tick skips the incidents while closed and assigns only changed values.
- **Files:** `app/oomph.swift:1912-1930`, `app/oomph.swift:2063-2070`, `app/oomph.swift:2117-2130`, `app/oomph.swift:2374-2391`, `app/oomph.swift:9149-9152`, `app/oomph.swift:9202-9214`, `app/oomph.swift:9284-9298`, `app/oomph.swift:9400-9425`

**Problem.** The menu-bar app is resident all the time. Every 10 s, open or closed, `tick` does the following:
- runs `store.local.refreshCurrent()` and `store.local.loadIncidents()` on the main thread; `loadIncidents` lists up to 200 entries and decodes until 30 of this Mac's own are found
- assigns four `@Published` fields unconditionally
- rebuilds the chip image and `Tile.facts` in `updateIcon`, even when nothing changed

When the popup is open, `tick` also forces `position(animated: true)` after `reloadPoints`.

The closed-popup incident reload is not useless, though. `Store.localHasSay` reads `local.hasUnseen` and `incidentOpen` (2063-2070), and `applyOpeningRule` uses them in `toggle` before `refreshAll` runs. So a new incident decides which tab the popup opens on.

**Proposal.**
- While closed, reload incidents only when the incidents directory's mtime changed (one stat). A new incident folder bumps it, and an open incident is also visible through `current.daemon.incident`. Alternatively, reload This Mac's incidents in `toggle` before `applyOpeningRule`.
- Assign `@Published` fields only on change (compare samples by `t`, incidents by id).
- Cache the chip image by key: running, body, label, mark and `effectiveAppearance`.
- Drop the explicit `position()` in `tick`, and let `sizeChanged` follow the content.

**Risk, compatibility, migration.** The unseen-incident badge and the opening rule must keep working.

**Evidence.** `tick` (9202-9207): `store.local.refreshCurrent(); store.local.loadIncidents(); if isShown { store.machine.reloadPoints(); DispatchQueue.main.async { self.position(animated: true) } }; updateIcon()`.

<a id="app-b-7"></a>
## APP-B-7 · `ConnectDraft`: 20 independent `@Published` fields and a hand-kept `reset()`

- **Kind:** code-quality
- **Impact:** low
- **Effort:** M
- **Confidence:** confirmed. No illegal-state bug was found today; the leak risk of a field forgotten in `reset()` is real.
- **Files:** `app/oomph.swift:7986-8027`, `app/oomph.swift:8184-8213`, `app/oomph.swift:8245`, `app/oomph.swift:8303-8358`, `app/oomph.swift:8637`, `app/oomph.swift:9663-9700`

**Problem.** `ConnectDraft` holds `step` plus 19 stored fields. Most are meaningful at one step only: `askMid`/`askLabel` at `.ask`, `paired*` at `.paired`, `fp`/`fpShort`/`revoked` at `.code`. `reset()` (8021-8026) must list each of them by hand, so a field added later and forgotten there leaks into the next pairing.

Transitions are spread over `connectTyped`, `runAdd` (`draft.from = draft.step == .connecting ? draft.from : (draft.step == .ask ? .code : draft.step)`, 8245), `addEnded`, and the error box's "Try again", which re-derives the action from the step (8637). `draft.` is used 115 times, and `text`, `code` and `tabName` are bound to TextFields with `touch()` didSets.

**Proposal.**
- First step: group the step-scoped fields into a `struct Fields`, held as `@Published var f = Fields()`, with `reset() { f = Fields(); edited = .distantPast }`. Keep the bindings via `$draft.f.text`.
- Move the "Try again" decision into a `Step.retry` method.
- A full `Phase` enum with associated data (`connecting(since:from:)`, `code(CodeStep)`, `ask(...)`, `paired(Paired)`) can follow if the render scenarios keep passing. `renderConnect` (9663-9700) would then build a state literal per scenario.

**Risk, compatibility, migration.** View-only and in memory only (the draft is never on disk). The render scenarios (add, pair, ask, paired, adderr, share) pin the result. The 15-minute "alive" rule and `touch()` on edits must be kept.

**Evidence.** The 20 stored properties are at 7988-8015, and `reset()` makes 21 assignments.

<a id="app-b-9"></a>
## APP-B-9 · Render and vector harness: three copy-pasted vector runners, a hand-written scroll fork, and a stringly `--ai` parser

- **Kind:** code-quality
- **Impact:** low
- **Effort:** M
- **Confidence:** confirmed
- **Files:** `app/oomph.swift:56-60`, `app/oomph.swift:6280`, `app/oomph.swift:6653-6656`, `app/oomph.swift:7070-7076`, `app/oomph.swift:8697`, `app/oomph.swift:9052`, `app/oomph.swift:9058-9064`, `app/oomph.swift:9515-9593`, `app/oomph.swift:9642-9702`, `app/oomph.swift:9704-10039`
- **See also:** PARITY-8 (moving the harness into its own file), APP-A-8

**Problem.**
- `renderPopup` and `renderConnect` parse `--ai` with about 45 values (`hover:X`, `rhover:X:Y:6h`, `lvl:N`, `tour:N`, `adderr:CODE`, `share:off`, …) through a chain of independent `if ai == ...`, `hasPrefix` and `hasSuffix` checks (9535-9590, 9663-9700). Suffix rules such as `ai.hasSuffix(":6h")` interact implicitly.
- The parsed state lands in seven mutable globals: `renderMode`, `renderHoverX`, `renderBlend`, `renderStripHover`, `renderResRowHover`, `renderShareGate` and `renderRowHover` (56-60, 9059-9061). Production views read them 29 times between lines 5000 and 9514.
- The `renderMode ? clipped VStack : ScrollView` fork is hand-written at five sites. `ImageRenderer` drops `ScrollView` content, so the fork is needed. The sites are not uniform: 6280 caps rows at 14, the others clip to different heights, and 8697/9052 switch on a row count.
- The three vector harnesses (connect, linux, chart; about 330 lines) each re-implement read-file/cases/num/emit-JSON. Point-from-dict appears three times (9813, 9868, 9975), and records-to-`mergeReservations` twice.

**Proposal.**
1. **(S.)** A `VectorFile` helper: `load(path)`, `cases(k)`, `num`, `str`, `point(_:)`, `records(_:)`, `emit(out)`. The three harnesses must stay in the binary, because `tools/*vectors.py` run `oomph --chart-vectors` and the others on the built app in CI.
2. **(S.)** `struct LiveScroll<C: View>: View { maxHeight; cap; content }`, which clips when rendering and scrolls otherwise.
3. **(M, only alongside [APP-B-1](#app-b-1)'s `Dev/Render.swift`.)** A `RenderScenario` struct that parses `--ai` once into typed fields, and an `enum Render { static var on; static var scenario }` grouping the globals. Test it against `renderfixture`'s `ALL` list.

**Risk, compatibility, migration.** The render outputs must stay byte-identical. `--fixture --now --no-liveness` is a pinned contract (roadmap 02 §8). The parser must reproduce today's precedence exactly, including `rhover:...:6h` and the exclusion that makes the changelog run This Mac's installed CLI. The vector JSON shapes must not change.

**Evidence.** `if ai.hasPrefix("hover:") || ai.hasPrefix("hoverlog:")` … `if ai == "6h" || ai.hasSuffix(":6h")` (9552-9565).

## Merged into other findings

| Id | Title | Verdict | Now part of |
|---|---|---|---|
| APP-B-5 | Retire or quarantine the resourcesUI-off popup: 43 branches in this half, with most render baselines still drawing it | confirmed | [APP-A-2](app-a.md#app-a-2) |
| APP-B-8 | Connect error words exist three times (Swift, TUI dialog, TUI attention table); make the CLI's reply carry the message (R8) | confirmed | [PARITY-3](parity.md#parity-3) |
