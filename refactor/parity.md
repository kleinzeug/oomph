# Cross-cutting: Swift/Python duplication and one source of truth

Scope: everything the app (`app/oomph.swift`) and the Python viewers (`oomph.py`, `oomph_view.py`, `oomph_top.py`) both compute. Part of the [refactor review](README.md); the narrative is in [architecture.md](architecture.md).

The app reads the same raw files as `oomph top`: `current.json`, `samples-*.jsonl`, `ledger.json`, `reservations.jsonl`, `events.jsonl`, and the mirrors' `sync.json`. It computes everything from them again.

Some of it has to stay in Swift. The chart geometry (`TimeAxis`, `multires`, gaps, stack, hover, selection) runs per frame and per pointer event, so it cannot sit behind a subprocess. History loading stays in Swift too, and so do their vectors.

The rest is re-implemented with no such reason:
- the verdict and the tile words, about 230 KB of `chart.json` ([PARITY-1](#parity-1))
- the reservation merge and its words ([PARITY-2](#parity-2))
- the Linux tile matrix ([PARITY-6](#parity-6))
- the event words ([PARITY-4](#parity-4))
- the connect messages ([PARITY-3](#parity-3))

Several of these twins are held loosely or not at all, and three diverge today:
- the event words: confirmed, and `oomph top` breaks the Linux gate
- the connect messages: confirmed, and Python shortens `10.0.4.23` to `10`
- the mirror gaps: the algorithms differ, but the outputs agree on engine-written input ([PARITY-5](#parity-5))

The run's decision is **one source of truth over parity**. The levers are a Python view model in two parts:
1. The per-sample part (capsule, tiles, the Linux tile ids) goes into `current.json`. The logger writes it for this Mac, and the local sync writes it for mirrors. It costs about 8 µs per sample.
2. The per-load part (merged, normalised reservations with their words) comes from a long-lived child process. Spawning Python per reload would cost about 0.15 s each time.

Both are gated on decisions that have not yet been made:
- a minimum-logger policy, because an older logger can persist until the user presses "Upgrade logger"
- a prototype that shows a child answers a tile click within a frame

The cheap steps do not wait for those: fix the divergences now, and pin the loose twins.

One refuted finding (PARITY-7, generating constants into Swift) is listed at the end. CLI-B-9 was refuted too, so this set does not claim that the Swift `merge` vectors go while the app still reads raw lines.

<a id="parity-4"></a>
## PARITY-4 · Event words diverge between the app and the terminal: `oomph top` counts kills at a limit into the machine's, and says "limit stall"

- **Kind:** code-quality (bug)
- **Impact:** medium
- **Effort:** S
- **Confidence:** confirmed. The words were measured over `linux.json`'s event inputs. The roadmap's `03-linux/DESIGN.md:419` and `:1437` define the app's wording as the spec, so `oomph top`'s version is drift, not a deliberate shortening.
- **Files:** `daemon/oomph_top.py:486-574`, `app/oomph.swift:349-430`, `app/oomph.swift:1619-1660`, `app/oomph.swift:4867-4868`, `daemon/oomph.py:1014`, `daemon/oomph.py:1625`, `daemon/oomph_ai.py:449-488`, `daemon/oomph_ai.py:591`, `tools/linuxvectors.py:249-262`, `tools/chartvectors.py:579-582`
- **Also covers:** TOP-4

**Problem.** `oomph_top.event_text` claims to give "ChartEvent's words for a line of events.jsonl", but it has its own Linux words:
- **oom_kill.** It prints "N OOM-killed · names" and sums `n = num("kills") + num("cgroup")`. DESIGN.md's gate row forbids that: kills at a container's limit are never in the machine's count. The app uses `LinuxTab.killText`, e.g. "5 killed by the OOM killer (+1 at their limit): a ×2, b, c, …" and "6 killed at their cgroup's limit: node ×6".
- **limit_stall.** It has no branch, so it falls through to "limit stall". The app says "<cgroup> stalled at its limit".
- **Hover counts.** `chart_event` passes `int(kills)` (the machine's count only, where Swift uses kills+cgroup), and takes `top` only for jetsam (569-572), so an oom_kill's names never reach the hover.

Nothing holds it. `linuxvectors` checks only the app's answers. `chart.json`'s hover vectors carry 16 event kinds, with neither oom_kill nor limit_stall. No golden pins top's "OOM-killed" wording, so fixing it costs no golden regeneration.

Separately, `grep -rn limit_stall daemon linux` finds no emitter, only `oomph_ai`'s tool docs (449, 466, 482, 488, 591), which describe the kind to the model. Either the Swift case and those docs are dead, or the Linux logger is missing an event. So only the oom_kill half of this bug can happen today; the "limit stall" half cannot until something emits the kind.

**Proposal.**
1. Port `killText`'s wording and counts (kills+cgroup, top names, the killer names) and the `limit_stall` case into `oomph_top.event_text` and `chart_event`.
2. Make `linuxvectors.check_rules` run the `event` inputs through `oomph_top.event_text` against the same rules.
3. Add an `event` group to `chart.json` covering every kind `ChartEvent.init` handles, oom_kill (with by/cgroup/top) and limit_stall included.
4. Write down why the CLI's `BAD_KINDS` (`oomph.py:1014`, used at 1625; it includes `incident_open` and `log` and leaves out `pressure_flapping`) differs from the chart's alarming list. They serve different purposes, so do not derive one from the other.
5. Decide `limit_stall`: add the logger event, or delete the Swift case. The decision also covers the AI tool docs, which describe that event kind to the model as if it occurred (`oomph_ai.py:449`, `466`, `482`, `488`, `591`). Delete those mentions together with the Swift case, or keep all of them once a logger emits it.

**Dropped.** Having the logger stamp `text` into each `events.jsonl` line. Swift merges the oom_kill events of one pixel and calls `killText` on the merged dict (4867-4868), so a per-line text cannot replace the Swift table. It would also tie UI wording to root-daemon upgrades, and older lines and mirrors would keep the fallback forever. Event words single-source only if the per-load model of [PARITY-2](#parity-2) lands.

**Risk, compatibility, migration.** Words only. `events.jsonl` does not change.

**Evidence.** Under `oomph run`, `python3 -I -B`, over `tools/vectors/linux.json`'s event inputs:

| Case | App | `oomph top` |
|---|---|---|
| machine kills, plus one at a limit | "5 killed by the OOM killer (+1 at their limit): a ×2, b, c, …" | "6 OOM-killed · a, b" |
| kills at a cgroup limit | "6 killed at their cgroup's limit: node ×6" | "6 OOM-killed at a container's limit · node" |
| limit_stall | "docker:9d02c41b (node) stalled at its limit" | "limit stall" |

<a id="parity-8"></a>
## PARITY-8 · The parity harness: assign every vector group, move the Swift harness into its own file, and stop the harnesses re-implementing production code

- **Kind:** tests
- **Impact:** medium
- **Effort:** M
- **Confidence:** confirmed
- **Files:** `tools/vectors/chart.json`, `tools/chartvectors.py:536-543`, `tools/chartvectors.py:598-610`, `tools/linuxvectors.py:366-367`, `app/oomph.swift:9704-10055`, `daemon/oomph_view.py:2339-2341`, `daemon/oomph_view.py:2427-2429`, `.github/workflows/build.yml:139-150`
- **See also:** APP-A-8 (harness-only Swift functions), APP-B-9 (the Swift harness's own duplication), TESTS-7 (the Python harness's duplication)

**Problem.** The expected answers are the app's. A Python change is caught locally by the self-test, but a Swift change only in CI after the app build (`build.yml:139-150`). Each change to a shared function needs a local app build, `--write`, and a regenerated 904 KB `chart.json` in the diff. The app binary carries about 340 lines of harness (`connectVectors` 9707, `linuxVectors` 9752, `chartVectors` 9839) and three argv entry points.

The Python side holds a third copy of production logic:
- `chartvectors.axis_start` (536) re-implements `TimeAxis.start`.
- The `net_row` case computes its own scale top over both directions of all multires rows (608), while `oomph top` draws with two other derivations: download-only over the points (`oomph_view.py:2339-2341`), and both directions over the visible columns only (2427-2429). So the `net_row` group does not prove what `top` draws.
- `linuxvectors.LinuxTabPct` duplicates `oomph_view.stall_pct`.

**Proposal.**
1. **(S, after [AI-UPGRADE-1](ai-upgrade.md#ai-upgrade-1)'s `app/*.swift` glob, since this is the first second Swift file.)** Move the three vector entry points into `app/Vectors.swift` (or [APP-B-1](app-b.md#app-b-1)'s `Dev/Vectors.swift`), compiled by the same `swiftc` call. Harness code that calls `private` members needs their access widened to internal.
2. **(S, now.)** Make the Python side call production code only:
   - expose `axis_start` from `oomph_view` and use it in `oomph_top`
   - import `stall_pct` instead of keeping `LinuxTabPct`
   - reconcile `oomph_view`'s two net-scale derivations, then have `net_row` call the one `top`'s network chart actually uses
3. **(Later, as each owning finding lands.)** Assign every group:
   - `chart.json` (20 groups):
     - capsule and tiles go with [PARITY-1](#parity-1)
     - rows and agent go with [PARITY-2](#parity-2)
     - color_index goes with [APP-A-2](app-a.md#app-a-2)
     - merge and order stay while the app reads raw lines (CLI-B-9 was refuted)
     - mapper, invert, strip_top, multires, gaps, calm_bands, stack, band_stack, band_top, net_scale, net_row, hover and selection stay, as per-frame geometry
     - add `mirror_gaps` ([PARITY-5](#parity-5)) and `event` ([PARITY-4](#parity-4))
   - `linux.json`:
     - tiles shrink to a label table ([PARITY-6](#parity-6), [APP-A-2](app-a.md#app-a-2))
     - group_name goes with PARITY-6's block
     - event is shared with the terminal
     - the rest stay
   - `connect.json`: message moves to a Python test ([PARITY-3](#parity-3)); the rest stay.
4. **Optional.** Write `chart.json` as one file per group (`tools/vectors/chart/<group>.json`), so a change touches only the groups it affects.

**Risk, compatibility, migration.** Remove a group only once its function exists in one language, in the same commit as that change. Splitting `chart.json` changes the paths `chartvectors.py` and `build.yml` read, but no product format. Frozen-release tests and `ledgercompat` are unaffected.

**Evidence.** Group sizes (`json.dumps` of each list; 903,923 B in all): hover 199,409; tiles 158,028; rows 119,913; capsule 73,431; band_stack 60,722; net_row 51,775; selection 45,215; multires 21,442; merge 10,259. The groups that can go (capsule, tiles, rows, agent, color_index) total about 355 KB.

<a id="parity-1"></a>
## PARITY-1 · The capsule and the tile words are computed twice per sample: compute them once in Python and write them into `current.json`

- **Kind:** architecture
- **Impact:** medium
- **Effort:** L
- **Confidence:** plausible. The duplication is confirmed, close to line for line. Before deleting Swift code, decide a minimum-logger policy. Also prototype `view_block` in `oomphd` and diff its stale hint against the chart-point hint on `topfixture`/`renderfixture`, and time `oomph check` under `-X importtime` before and after the module split. Before relying on the Linux branch, compare `_linux_reasons` against Swift's Linux branch over `tools/vectors/linux.json`.
- **Files:** `app/oomph.swift:1120-1191`, `app/oomph.swift:1193-1424`, `app/oomph.swift:1560`, `app/oomph.swift:5985-5989`, `daemon/oomph.py:483-492`, `daemon/oomph.py:533-535`, `daemon/oomph.py:2879-2915`, `daemon/oomph.py:2941-3041`, `daemon/oomph_view.py:1301-1544`, `daemon/oomph_traffic.py:1333`, `daemon/oomph_top.py:224`, `daemon/oomph_top.py:248-250`, `daemon/oomphd.py:28`, `daemon/oomphd.py:996`, `daemon/oomphd.py:1651`, `daemon/oomph_sync.py:153`, `daemon/oomph_sync.py:210-230`, `daemon/oomph_sync.py:765-772`, `daemon/oomph_sync.py:1622-1636`, `tools/chartvectors.py:590-597`, `tools/selftest.py:1464`
- **Also covers:** CLI-A-8, VIEW-2 (part b), APP-A-1 (the capsule and tiles part)
- **See also:** NETGPU-8 (the stale-figure rule), PARITY-6 (the Linux block), ARCH-6 (the sample schema)

**Problem.** Swift re-implements the verdict and the tile words:
- `Verdict.capsule`, `quotaLeft` and `quotaHelp` (`app/oomph.swift:1144-1182`) restate `oomph._verdict_parts`, `capsule`, `quota_low` and `quota_line` (`oomph.py:2941-3041`), with every threshold copied by hand: disk under 5 or 20 GB, swap at 90 % with a full disk, free under 5 % of RAM, strict overcommit at 95 %, unowned memory at `max(16, 40 % of RAM)`, metered quota under 10 %, and the quota wording.
- `Tile.facts`, `net`, `netPools`, `netStale`, `netTop`, `busiest` and `pool` (1220-1386) restate `oomph_view.tiles`, `net_tile` and their helpers.

That is about 300 Swift lines mirroring about 340 Python lines. Only 61 capsule vectors (73 KB) and 96 tile vectors (158 KB) hold them together, and the app side is checked only in CI. Every threshold or word change means editing two languages, building the app, regenerating with `chartvectors.py --app … --write`, and committing a regenerated 904 KB file. The capsule is the menu-bar chip's colour, and the design promises it agrees with `oomph check` (DESIGN 02 §3.4.9).

The Linux branch agrees only because `_linux_reasons` always returns exactly one finding, at level 2 if p >= 4, else 1, which Swift silently assumes. Python's Linux branch uses `_linux_reasons(s, p)`, while Swift uses only `s.pressure`.

The Python side has one capsule, not two: `oomph.capsule`, which `oomph_top` calls (224) and `view.capsule` wraps.

**Proposal.**
1. Move `oomph.capsule` with `_verdict_parts`, `quota_low` and `oomph_view.tiles` with `net_tile` into one small stdlib module (e.g. `oomph_model.py`), so the root logger does not import the 5k-line renderer. Add `view_block(sample, recent)`, which returns `{"v": 1, "capsule": {text, level, memory, disk, network}, "tiles": {memory: {reading, short, note, flag, level, top, meter, full}, cpu: …, gpu: …, disk: …, net: …}}`.
2. `oomphd` calls it before `write_atomic(current.json)` (1651). It already imports `oomph`. The stale hint needs a new 3-sample ring of (down, up, flows, network), since `oomphd` keeps only `net_prev` (996). Compute the hint with `oomph_traffic.stale`'s rule (1333), which makes that function the single truth for the hook, the CLI and the tile. The hint then stops depending on the chart's range; app and `top` today use the last three chart points (5985-5989, `oomph_top.py:248-250`).
3. Register `view` in `SAMPLE_KEYS` (`oomph.py:483-492`) as `drop`, which means never on the wire. The self-test at `selftest.py:1464` classifies every key of `current.json` as well as of the samples, and fails on an unknown one. `slim_sample` lets an unknown key travel when it is a scalar. Under `drop`, [ARCH-6](arch.md#arch-6) step 1's typing guard needs no `TYPED_*` entry for it.
4. The local mirror sync calls `view_block` on the validated row before `put_json("log", "current.json", …)` (765-772, 1622-1636), and always overwrites any `view` the remote sent. `clean()` (153) passes unknown keys and `Ingest.row` writes clean rows "exactly as they came", so a remote's block would otherwise reach the app's words as it is. Add the block to `full_sample`'s whitelist (`FULL_POOLS`/blocks, `oomph.py:533-535`) only if mirrors should carry the remote's own; the local sync recomputes it anyway. If it is added, move it to `full` in `SAMPLE_KEYS`, and give each of its fields a `TYPED_*` class (ARCH-6 step 1).
5. The app decodes `Sample.view`. It adds only what it alone knows: the queue counts (`Tile.waiting`, from the ledger) and the "metered?" hint for this Mac's expensive network. `Verdict.trouble` and `.color` stay, since they are UI. `LinuxTab.memoryTile` (1560) still overrides the memory tile on Linux tabs, so it stays in Swift or moves into the block ([PARITY-6](#parity-6)).
6. Delete `Verdict.capsule`, `quotaLeft`, `Tile.facts` and friends (about 250 lines), and the `capsule` and `tiles` groups of `chart.json`, only after the fallback window below. Until then the change adds a third representation instead of removing one.

**Risk, compatibility, migration.**
- **Old loggers.** The logger is a root daemon, upgraded separately. The app shows "Upgrade logger" while `store.needsUpdate`, and that state can last indefinitely. So the Swift fallback, at least `Verdict.capsule` for the chip while the popup is closed, must stay until the app adopts a "logger >= X" floor. Without a block, or with an unknown `v`, the app falls back. This is a policy decision for the owner.
- **Mirrors.** No cost: the local sync, which is the local version, writes the block whatever version the remote runs.
- **Fixture writers.** `topfixture.py`, `renderfixture.py`, `mirrorfixture.py` and `linuxfixture.py` write `current.json` themselves and must call `view_block`, or the renders change.
- **The hook.** `current.json` grows by about 1-2 KB, which the hook parses on every shell command. Moving `_verdict_parts` into a new module adds an import on the `oomph check` path; measure it with `-X importtime`.
- **Root.** The words move into a file the root logger writes, so keep the module free of settings and branding.

**Evidence.** Computing `oomph.capsule` plus `oomph_view.tiles` takes 0.008 ms per sample (Python 3.14, this Mac). The thresholds appear in both languages: `oomph.py:2965-2984` (`disk < 5`, `disk < 20`, `0.9 * s["swap_total_gb"]`, `free < 0.05 * ram`, `commit_pct >= 95`, `max(16.0, 0.4 * ram)`) and `oomph.swift:1156-1170`. `chartvectors.py:596-597` generates the capsule vectors from `oomph.capsule`.

<a id="parity-2"></a>
## PARITY-2 · The reservation read model exists three times and its words twice: Python should produce normalised reservations, and the app should only stack them

- **Kind:** architecture
- **Impact:** medium
- **Effort:** XL
- **Confidence:** plausible. The triplication is confirmed. The proposal brings a new runtime dependency into the popup's core list. To settle it: prototype `oomph view --serve --json` for the rows and merge group only, on the topfixture ledger and an 8 MB `reservations.jsonl`, and measure (a) child RSS and the cost of one model computation; (b) the time from a tile ⌘-click to new row words over the pipe, which must stay under about 16 ms; (c) the Swift and vector lines deleted. Proceed past that group only if (b) holds. Check the output against `Store.mergeReservations` with `renderfixture --against`.
- **Files:** `app/oomph.swift:514-965`, `app/oomph.swift:1433-1793`, `app/oomph.swift:2208-2222`, `app/oomph.swift:2716-2770`, `app/oomph.swift:2899-2958`, `app/oomph.swift:3055-3058`, `daemon/oomph_view.py:671-950`, `daemon/oomph_view.py:2798-3000`, `daemon/oomph.py:3770`, `daemon/oomph.py:5184-5226`, `daemon/oomph_sync.py:1898-1930`
- **Also covers:** VIEW-2 (part a), APP-A-1
- **Depends on:** VIEW-7 (the shared Python merge loop, step 1), APP-A-5 (the stamp cache, which fixes the reload cost without Python)

**Problem.** The history merge (per key, with `MERGE_KEEP` nulls and an `end` that is never undone) is written three times: `oomph.merge_history` (5208-5224), `oomph_view.merge_reservations` (about 895-950) and `Store.mergeReservations` (2909-2958). The viewer-side retirement ("expired", "lapsed" after 180 s, "holder_gone", "unknown") and the 14-day window are written in Python and again in Swift, with 180 and 14*86400 as Swift literals (2944, 2956).

The words are line-for-line ports: `amountsText`, `gpuAmounts`, `netAmounts`, `useFigure`, `statusText`, `totals`, `captionText` and `otherText` (825-965) against `amounts_text`, `gpu_amounts`, `net_amounts`, `use_figure`, `status_text`, `_totals`, `caption_text` and `other_text` (2841-3000). That is where most changes land; 1.15.4's VRAM words went into both. The keys agree, `Reservation.id` being `(o["key"] as? String) ?? "\(rid)@\(Int(req))"` (627), except for an empty `key` string.

Some of the row words are not per-load. `statusText(shown:focus:now:)`, `amountsText(pool:)` and `captionText(shown:day:)` change on every 10 s tick and on every tile click or ⌘-click. `LinuxTab.tiles` measures `NSFont` widths with `fits()` while building cells (1596).

**Proposal.**
1. **Step 1, S, within Python.** One merge loop for `oomph.merge_history` and `oomph_view.merge_reservations`: [VIEW-7](view.md#view-7).
2. **Step 2, S, in Swift.** Stamp-cache `loadReservations`: [APP-A-5](app-a.md#app-a-5). This fixes the re-parse every 10 s without Python.
3. **Step 3, XL, gated on the prototype above.** Add `oomph_view.reservation_model(records, ledger, now, holder_alive, known=None, local=True)`. It returns the merged, retired and normalised list (key, purpose, project, user, requested, granted, ended, outcome, segments, the res vectors with flags, waiting and use, queue, agent slot), each row with its words. Serve it from a dedicated child, `oomph view --serve`, started when the popup opens and stopped when it closes. It cannot be the sync engine: that runs only with `machinesUI` on and more than one machine (2716-2721), exits when idle, and handles commands inline in its select loop (`oomph_sync.py:1898-1930`), so an 8 MB parse there would stall links.

   The child takes selection changes as commands, like the engine's `watch`, and answers within a frame. Otherwise Swift keeps `statusText` and `amountsText` as short assemblers over pre-made strings. For Linux cells, the child emits the value plus long and short forms, and Swift picks with `fits()`. A mirror tab needs `known` and no liveness checks. Swift keeps the per-frame geometry: `ResBlock.stack`, `stripBands`, `bandTop` and `stripTop`.

   Groups that can then go: `rows` and `agent` (`color_index` goes with [APP-A-2](app-a.md#app-a-2)). `merge` and `order` go only if the app stops reading raw lines entirely; `chartvectors` feeds raw records today.

**Risk, compatibility, migration.**
- **Versions.** No file format changes. The app's `cliPath` is the bundle's `oomph.py`, falling back to `/usr/local/libexec/oomph` only when unbundled (3055-3058), so app and CLI ship together.
- **Run-time cost.** Measured with `/usr/bin/python3` 3.9.6 `-I -B`, as the app runs it: importing `oomph` plus `oomph_view` takes 0.15 s and 20.6 MB RSS before parsing any history. The bundle has no bytecode until [ARCH-2](arch.md#arch-2). A spawn per reload would cost about 1.5 % of a core while the popup is open, hence a long-lived child.
- **Opening.** The first open waits about 0.15 s; draw the previous state meanwhile.
- **Render mode.** `--render-popup --fixture` then needs the bundled Python, run with `--fixture`/`--now`.
- **Failure.** A broken bundled CLI would blank the list, so design a degraded state.
- **Liveness.** `os.kill(pid, 0)` raising `PermissionError` must count as alive, as Swift's `ESRCH` test does.
- **Migration.** One group at a time. Ship the Python model beside the Swift merge, compare with `renderfixture --against` per step, then delete the Swift twin and its vector group in the same release. `ledgercompat` is unaffected.

**Evidence.** Swift `else if r.granted == nil, now - seen > 180 { r.ended = seen + 180; r.outcome = "lapsed" }` (2944) against `oomph_view.py:932` `elif r["granted"] is None and now - seen > QUEUE_STALE_S`. The three merge loops: `oomph.py:5222-5224`, `oomph_view.py:917` and `app/oomph.swift:2923`.

<a id="parity-3"></a>
## PARITY-3 · Connect error messages exist twice, with different host parsing: the terminal shortens an IP address to "10"

- **Kind:** code-quality (bug in the terminal)
- **Impact:** low
- **Effort:** S (fix), M (one table)
- **Confidence:** confirmed. Reproduced with `python3 -I`.
- **Files:** `app/oomph.swift:7884-7889`, `app/oomph.swift:7915-7984`, `app/oomph.swift:5812-5826`, `app/oomph.swift:8198`, `app/oomph.swift:8208`, `app/oomph.swift:8373`, `daemon/oomph_view.py:3620-3665`, `daemon/oomph_view.py:3893-3907`, `tools/connectvectors.py:34-35`, `tools/connectvectors.py:108-121`, `tools/toptest.py:1148-1151`
- **Also covers:** APP-B-8

**Problem.** Three word tables exist for the codes of `oomph remote add --json`:
- `ConnectInput.message` in Swift (7939-7981)
- `oomph_view.CONNECT_WORDS` with `connect_message`, for `oomph top`'s dialog (3620-3665)
- `oomph_view`'s `ATTENTION_TEXT` short/long pairs (3893-3907), next to the app's own short map in `mirrorStatusLine` (5822-5823)

The host parsing differs:
- Python's `n = h.split(".")[0]` shortens `10.0.4.23` to `10` and `sam@atlas.example.com` to `atlas`, and keeps brackets and port on IPv6.
- Swift's `shortName` drops only `.local`, and `host()` strips brackets and port.

Some word differences are deliberate: "this computer" against "this Mac", the app's "+ › Share this Mac" against "sudo oomph share on", and `local_network_denied`, which names a terminal against the app. Others are drift: "Something answers on port N there" against "Something answers there", and "this app" against "this dashboard". Swift also hard-codes the product name in "isn't oomph", where it should use `brand`.

`connectvectors`' `CLI_GROUPS` covers only link, code and kind, so the terminal's table is held only by `toptest.py:1148-1151` unit checks.

**Proposal.**
1. **(S, now.)** Make `connect_message` derive host and short name by `ConnectInput.host`/`shortName`'s rules (strip brackets and port; drop only `.local`). Add terminal tests for IPv4, IPv6 and user@fqdn. Fix Swift's "isn't oomph" to use `brand`.
2. **(M, one source of truth.)** One table in `oomph_sync` (which owns `remote add`), with per-surface variants for the deliberate differences (about six messages). `oomph remote add --json` adds `message`: the app variant as Markdown, its substitutions already Markdown-escaped. The app shows it without escaping the whole message again; the Swift templates carry intentional backtick code spans, which `message_shown` pins. `oomph top` uses the terminal variant of the same function.

   The app keeps local text for the codes it decides itself, `bad_address` (8198, 8208) and `local_network_denied` (its own probe, 8373), plus a generic fallback ("Connecting to h failed." + `md(detail)`) for a dev build whose CLI lacks the field. The mirror's `status.json` can carry the short words for the tab status line, with a built-in fallback map for older engines. `connect.json`'s `message` group becomes a Python unit test of both surfaces. `message_shown`, `note`, `link`, `code`, `kind`, `ssh_command`, `host`, `matches` and `ago` stay, because they run on every keystroke, before any CLI call.

**Risk, compatibility, migration.** `runAdd` uses the bundled CLI, so the app's words and the CLI ship together. The `--json` output only gains a field. The Markdown escaping moves to Python, so `md()` must be mirrored exactly (CommonMark ASCII punctuation); `message_shown` pins it.

**Evidence.** `connect_message('busy','10.0.4.23')` returns "10 has as many viewers as it serves at once…". `connect_message('timeout','[fe80::1]:6674')` returns "No answer from [fe80::1]:6674…".

<a id="parity-5"></a>
## PARITY-5 · `mirrorGaps` is a twin that no vector holds; its algorithm differs from Python's (no merging, quadratic)

- **Kind:** tests
- **Impact:** low
- **Effort:** S
- **Confidence:** confirmed. The outputs agree on engine-written `sync.json`, because `oomph_sync.Coverage` keeps spans sorted, disjoint and merged. They differ only on untidy input.
- **Files:** `app/oomph.swift:2224-2287`, `daemon/oomph_view.py:1996-2053`, `daemon/oomph_sync.py:73-98`, `tools/toptest.py:1122-1135`, `tools/chartvectors.py:539`

**Problem.** `MachineStore.mirrorGaps` and `oomph_view.mirror_gaps` decide which stretches of another machine's chart are "no data", "not received", "gone" or "not connected". Python sorts and merges the three span lists, then walks them once. Swift runs nested loops: every no-data gap against every `have` span, and every hole against every `gone` span. It neither sorts nor merges, and takes `have.first` as the earliest. `chart.json` has no `mirror_gaps` group (only a comment at `chartvectors.py:539`), and `toptest.test_mirror_gaps` tests only Python.

**Proposal.** Add a `mirror_gaps` group to `chart.json` with overlapping, unsorted, touching and empty `have`/`gone` lists, with the machine both down and up. Then either make Swift merge first, as Python does, or move the hole and gone classification into the engine, which owns the coverage and could write the holes with their kinds into `sync.json`. Even then, the no-data ∩ have intersection and extending the youngest hole to now stay with each viewer.

**Risk, compatibility, migration.** The vector group alone has no risk. Moving holes into `sync.json` changes that file's shape. Viewers would read the new field when present and compute as today otherwise, and mirrors written by an older engine lack it until the next sync. With merged spans the quadratic cost is small (tens of spans), so there is no performance angle.

**Evidence.** Swift `for g in noData { for (a, b) in have where b > g.from && a < g.to { … } }` (2259-2266). Python `no_data, have, gone = _merged(no_data), _merged(have), _merged(gone)`, then a two-pointer walk (2003-2012).

<a id="parity-6"></a>
## PARITY-6 · The Linux tile matrix is decided twice and held only loosely

- **Kind:** architecture
- **Impact:** low
- **Effort:** S (exact comparison), M (decision in the `view` block)
- **Confidence:** confirmed
- **Files:** `app/oomph.swift:1433-1620`, `daemon/oomph_view.py:2101-2155`, `daemon/oomph_top.py:325-361`, `tools/linuxvectors.py:199-245`, `tools/linuxvectors.py:366-394`
- **Depends on:** PARITY-1 (for step 2, the M step, only; step 1 ships on its own in wave 1)
- **See also:** LINUX-1 (the stall rule's literals), APP-A-2 (retires the off-path `LinuxTab.tiles`)

**Problem.** Swift's `LinuxTab.Facts`/`tiles`/`seventh`/`group` (about 190 lines) and Python's `oomph_top.linux_facts` with `oomph_view.linux_tiles` both decide which eight tiles a Linux machine shows and which figure each carries:
- Available or Compressed
- RAM total or Memory limit
- swap or zram
- stall time, Idle, or the share available
- when stall time turns red

Python never computes the app's tiles. `linuxvectors` checks `oomph top` through `top_agrees` (370-394), which compares values with `startswith`, labels by their first word, and special-cases tile 4. Part of the `startswith` is intended (`top`'s values extend the app's, e.g. "+limit"), but a matrix change can pass in one program and not in the other. The percentage formatter exists three times: `LinuxTab.pct` (1478), `oomph_view.stall_pct` (2106) and `linuxvectors.LinuxTabPct` (366).

**Proposal.**
1. **(S, now.)** Make `top_agrees` compare tile ids and exact figures through a small explicit label map, not first-word and `startswith` heuristics. Import `oomph_view.stall_pct` instead of `LinuxTabPct`.
2. **(M, an extension of [PARITY-1](#parity-1), gated on the same minimum-logger policy.)** Put the decision into the `view` block as tile ids and figures, e.g. `[["app", 3.2], ["avail", 12.1], ["kernel", 1.0], ["ram", 16.0, {"limit": true, "host": 64.0}], ["zram", used, size], ["disk", 120], ["stall", some, {"red": false}], ["group", name, gb]]`, computed once from `linux_facts`. The app and `top` each keep a static table from id to label, help and width. The gate's word rules then run over those static tables, and `LinuxTab.groupName` and the `group_name` group go. Value strings stay per surface, so expect about half of the Swift lines to go, not all.

**Risk, compatibility, migration.** The same as PARITY-1. The app's tooltips stay in Swift, so the gate's "no Mac word" check on help texts stays as it is.

**Evidence.** Both programs carry the same rule: Swift `if f.zram && !f.zswap && (s.swapfiles ?? 0) == 0 && s.swap_total_gb < 0.05` (1535), Python `f["zram_only"]` (2134). `linuxvectors.py:384-386`: `same_l = lab == want_l or want_l.startswith(lab.split(" / ")[0].split()[0]) or (i == 4 and lab == "zram / size")`.

## Refuted

- PARITY-7: Constants and word tables are copied by hand into Swift: generate them from one Python data module
