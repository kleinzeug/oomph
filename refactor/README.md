# oomph refactor review

A code review of **oomph 1.15.7** (commit `6911615`). It covers the Python daemon and CLI (`daemon/`), the macOS app (`app/oomph.swift`), the installers and the tests.

**This is suggestions only.** Nothing in the code was changed. Every finding was checked by a separate verifier against the code at that commit, often by re-running the measurement. Findings the verifier refuted were removed. Where the verifier corrected a finding, the correction is applied in the text. A later review revision checked the set against an adversarial critique: it re-measured what it changed, and added two findings that no separate verifier has checked ([LOGGER-11](logger.md#logger-11), [ARCH-10](arch.md#arch-10)). The [Review notes](#review-notes) at the end list what changed and what was rejected.

**The owner's decisions govern the implementation.** They were settled on 2026-11-29, before any code changed, and are in [Owner decisions](#owner-decisions-2026-11-29) below. Where a finding's proposal, risk note or wave placement disagrees with them, the decision wins. The area docs are left as the review wrote them.

| | Count |
|---|---|
| Findings that survived verification | 129 |
| … kept as separate findings | 105 |
| … merged into one of those as duplicates | 24 |
| Findings added in the review revision, not separately verified | 2 |
| Findings refuted and removed | 8 |
| Areas | 14 |

## How to read this set

| File | What it holds |
|---|---|
| [README.md](README.md) | This page: decisions, the ranked top list, bugs found, themes, the order of work, measurements |
| [architecture.md](architecture.md) | The cross-cutting picture: module boundaries, start-up, formats, one source of truth between the app and Python |
| [cli-a.md](cli-a.md) | CLI, ledger, MCP, hook: first half of `oomph.py` |
| [cli-b.md](cli-b.md) | CLI, ledger, MCP, hook: second half of `oomph.py` |
| [logger.md](logger.md) | The logger (`oomphd.py`), macOS sampling, the macOS installer |
| [linux.md](linux.md) | The Linux backend and service |
| [view.md](view.md) | `oomph_view.py`: shared words and pictures |
| [top.md](top.md) | `oomph_top.py`: the terminal dashboard |
| [machines.md](machines.md) | The share protocol, the mirror, machine links |
| [netgpu.md](netgpu.md) | The network line and GPU modules |
| [ai-upgrade.md](ai-upgrade.md) | AI reports, in-app upgrades, `build-app.sh` |
| [app-a.md](app-a.md) | The app, first half: rules, stores, chart |
| [app-b.md](app-b.md) | The app, second half: popup, connect/share, harness |
| [tests.md](tests.md) | Tests, fixtures and CI |
| [parity.md](parity.md) | Swift/Python duplication and one source of truth |
| [arch.md](arch.md) | Module boundaries, lazy imports, formats |
| [findings.json](findings.json) | Every finding as data (see below) |

**What each finding holds.** Each area doc opens with a summary. Its findings are ordered by impact, then effort. Each finding has:
- an id and title
- its kind, impact, effort and confidence (with what would settle a "plausible")
- the files, as `file:line` at commit `6911615`
- the problem, the proposal, and a "Dropped" note where the verifier showed part of the original proposal to be wrong
- risk, compatibility and migration
- the evidence

At the end of each area doc, a table lists the duplicates merged elsewhere, with links to where they now live, and the refuted ids.

**Scales.**
- **Impact.** *High*: runs per call or per sample and costs a measurable share of it, or blocks other work. The review revision re-rated CLI-B-1, LOGGER-1, LOGGER-3 and MACHINES-1 to high by this rule, and CLI-B-3 to medium on the real log's size. *Medium*: user-visible, or a real maintenance cost. *Low*: hygiene.
- **Effort.** *S*: one focused change. *M*: several files, or one migration step. *L*: a migration across releases, or a large mechanical move. *XL*: a redesign across modules or both languages.
- **Confidence.** *Confirmed*: the verifier reproduced it, or checked it in the code. *Plausible*: the shape is right, but the size or a premise is not settled; each one names the test that would settle it.

**`findings.json`.** It is generated from the area docs by `refactor/regen.py` (`python3 refactor/regen.py refactor`; `--check` compares without writing), and was regenerated after the review revision; regenerate it if a doc changes. Its `counts` include the two added findings among the canonical ones (107). Each entry has `id`, `area`, `status` (`canonical`, `merged` or `refuted`) and `title`. Canonical entries add `verdict`, `kind`, `impact`, `effort`, `confidence`, `files`, `also_covers`, `see_also`, `depends_on`, `problem`, `proposal`, `dropped`, `risk`, `evidence` and `doc` (a link to the section). Merged entries add `merged_into`.

## Owner decisions, 2026-11-29

Settled with the owner in an interview, after the review and before implementation. Each decision lists why, and the options turned down where they matter later.

### Compatibility

- **A minor version is a format line.**
  - Within one minor (1.16.x), every app, CLI, logger, MCP server, share server and mirror works with every other.
  - Across minors, file formats, the share wire and the CLI's flags may change. Mixed versions refuse loudly with "upgrade X" instead of guessing.
  - *Why:* oomph is public, since the website invites installs, but the owner upgrades all machines together. Keeping every tagged release readable is what made half of the later waves expensive.
  - *Supersedes* the review's "Compatibility-aware" decision below. That includes the pinned 1.8.1 reader that CLI-B-3 (b) was dropped for.
  - *Frozen-release tests:* from 1.16.0 on, `ledgercompat` and the other frozen tests pin only the current minor's first tag.
  - *Until 1.16.0:* the 1.15.x releases change no format.
  - *Turned down:* keep every contract; support the previous minor line too (1.14+).
- **Logger floor: the same minor.**
  - The app, `oomph top` and remote tabs require a logger of their own minor, local or remote.
  - A tab whose logger is older shows a **basic view**: memory, swap and disk figures and the chart, from fields every logger has. Its tiles and the capsule words are hidden, because they now come from the logger. A banner on the tab says "Logger 1.15 — upgrade".
  - Duplicated code ([PARITY-1](parity.md#parity-1), [PARITY-6](parity.md#parity-6), [NETGPU-8](netgpu.md#netgpu-8)) and [ARCH-10](arch.md#arch-10)'s full-parse fallback go in the same release as their producer. The basic view is the only fallback that stays.
  - *Turned down:* a banner with no data (a lagging machine would be invisible); full support for the previous minor.
- **Fail loudly instead of misreading.**
  - From 1.16.0, `ledger.json`, `current.json` and the day files carry `"fmt": 2`. A reader that does not know a file's `fmt` says "oomph was upgraded: restart or upgrade" and does not parse the file.
  - The share server and links exchange their minor versions. On a mismatch, the tab says "Mac Studio runs 1.15 — upgrade it" and shows no data.
  - 1.15 readers do not check `fmt`, so the first break relies on all three machines being upgraded together. MCP servers already upgrade themselves on install.
  - *Turned down:* the installer restarting old processes itself.
- **Rollback: fix forward, no backup.**
  - No downgrade path, no copy of files before migration. A broken release is fixed by the next patch.
  - History and day files are observations, so losing a day's chart is acceptable.

### Formats (all in the one format release, 1.16.0)

- **`state` leaves `ledger.json`** ([CLI-B-1](cli-b.md#cli-b-1)).
  - `current.json` already carries free and available GB and CPU idle. The logger adds `reserved_gb` and `margin_gb` there on its tick.
  - These readers switch to the current sample, mirrored for a remote machine:
    - remote coordination (`oomph_remote.py:437-439`);
    - `oomph top`'s `load_reservations` (`oomph_top.py:616`);
    - the mirror (`oomph_sync.py:780-788`).
  - Then CLI-B-1's write-if-changed compares the whole ledger with nothing masked, so an observer writes only when something really changed. That ends theme 2's cascade.
  - *Turned down:*
    - a 60 s logger heartbeat;
    - readers preferring the sample while `state` stays;
    - computing the figures on read, which would put the margin rule into every reader, Swift included.
- **The day file is split** ([ARCH-10](arch.md#arch-10), in a stronger form than proposed).
  - The logger writes the slim rows (`slim_sample`'s chart fields) to `samples-DAY.jsonl`.
  - The process lists (`top`, `claude`, `groups`) go to a separate file, joined by `t`.
  - These readers read only the slim file: the app, `oomph top`, the share server's `samples` pages and the AI `Logs` tool. The report and the AI's process tools read both files.
  - No data is written twice. [TOP-2](top.md#top-2)'s per-user cache question is moot.
  - *Turned down:* a slim sidecar beside the full file; reader-side fixes only.
- **History is append-only** ([CLI-B-3](cli-b.md#cli-b-3); this revives (b) in a simpler form).
  - Writers append a record's bytes and do not rewrite the file.
  - The scrub (validate every line, drop bad ones) runs only when the file is pruned anyway, at the 14-day window or the 8 MB cap.
  - Every reader already skips malformed lines. Checked during the interview:
    - Python `read_history` (1.14.0 and 1.15.7) passes each line through `loads_untrusted` and `_valid_finished`;
    - the app's `Store.mergeReservations` (`app/oomph.swift:2917-2919`) `continue`s past any line that is not a valid record.
  - *Accepted risk:* a line planted in the world-writable folder survives until the next prune, about a day. Readers validate it, so it cannot crash anything or count as a reservation.
  - CLI-B-3 (a), (c) and (d) still apply.
  - *Turned down:* a scrub by the root logger every few minutes; never scrubbing.
- **`watch_also` and `watch_names` are removed** from the schema and the validator. No writer ever set them.
  - [CLI-B-6](cli-b.md#cli-b-6)'s one walker follows `watch` only.
  - They can be re-added together with a feature that needs them.
  - *Turned down:* charging every resource for them; keeping today's split by kind.
- **`limit_stall` is removed.** This is no format change, because nothing emits the kind, so it ships early, with wave 1 (1.15.10). What goes:
  - the Swift `ChartEvent` case;
  - the AI tool docs (`oomph_ai.py:449`, `466`, `482`, `488`, `591`).
  - [PARITY-4](parity.md#parity-4) shrinks to its oom_kill half. Re-add the kind together with a Linux emitter if one is ever wanted.
- **The CLI's flags become strict** ([CLI-A-7](cli-a.md#cli-a-7)).
  - Every command refuses an unknown flag or a missing value with exit 2 and its usage line. The hook stays lenient.
  - The app calls only a CLI of its own minor. If the installed CLI is older, the app shows "Upgrade logger" instead of calling it.
  - *Turned down:* an environment switch that only warns, for the app; fixing only the crashes.

### UI and the view model

- **The legacy popup is deleted outright in 1.16.0** ([APP-A-2](app-a.md#app-a-2), [VIEW-6](view.md#view-6)).
  - What goes:
    - both switches: the `resourcesUI`/`machinesUI` defaults keys and the `top.json` keys;
    - all off-path code in the app and in `oomph top`.
  - The render goldens and the closed list of golden frames are rebuilt around the default layout.
  - No two-release deprecation.
- **The Swift split comes after that deletion.** [APP-B-1](app-b.md#app-b-1) follows 1.16.0, so the split moves no dead code. This settles the review's "does the split wait" question by ordering, not by dependency.
- **The Python view model:**
  - [PARITY-1](parity.md#parity-1) is committed. The logger computes the capsule and tile words once and writes them into `current.json`'s `view` block. Swift deletes its about 300 duplicated lines in the same release.
  - [PARITY-2](parity.md#parity-2) gets its prototype. It is adopted only if a hover or click is answered within one frame (about 16 ms) on this Mac; otherwise the chart stays in Swift, pinned by vectors.

### Start-up (wave 2): as recommended in CLI-A-1

- Every installed macOS entry point gets the root-owned prefix `/usr/local/libexec/oomph_pyc` on its command line, with `-S`.
  - `install.sh` fills the prefix after the final rename.
  - The plain `__pycache__` stays for flagless callers.
- The app bundle compiles its bytecode before `codesign` and runs with no prefix ([ARCH-2](arch.md#arch-2)).
- Linux keeps a plain `__pycache__`, written by its installer.
- CI asserts that the bytecode exists after a real `sudo ./install.sh` ([LOGGER-9](logger.md#logger-9)).

### Scope and releases

- **Scope: all of waves 0-5.**
- **Each wave is one release.** Parts that change a format, the wire, the CLI's flags or the UI switches are held back and gathered into 1.16.0. The version numbers below are indicative.

| Release | Content |
|---|---|
| 1.15.9 | Wave 0 |
| 1.15.10 | Wave 1, including PARITY-4's oom_kill half and the removal of `limit_stall` (no format change) |
| 1.15.11 | Wave 2, start-up |
| 1.15.12 | Wave 3 without its format parts: CLI-B-5 (a), CLI-B-3 (a)(c)(d), MACHINES-1/2/3/4, APP-A-4/5, APP-B-11, TOP-2 step 1, TOP-3, the CI items; and wave 4's Python module moves that change no format |
| 1.16.0 | **The format release:** `state` into `current.json` with CLI-B-1's write-if-changed, the day split, append-only history, `watch_also`/`watch_names` removed, strict CLI flags with the app pinned to its minor, the logger floor with the basic view, `fmt` and the handshake, the legacy UI deleted, PARITY-1 (plus PARITY-6 and NETGPU-8's deletions). README and website get a "what changed" section with the new compatibility promise |
| 1.16.x | The rest of wave 4 (APP-B-1, the Swift split, first) and wave 5 (the CLI-B-5 kind table, ARCH-6/7, NETGPU-7, the PARITY-2 prototype and its verdict, LOGGER-1 (b), the rest) |

### How the work runs

- **On main, one finding at a time.** One commit per finding, naming its id. No worktrees and no parallel agents; the fix-on-main rule holds.
- **Straight through.** No pause for approval between waves. For each release:
  1. Both selftests, then tag and push.
  2. Build and install the app on this Mac, and on the Mac Studio over ssh.
  3. Raise the admin dialog for this Mac's `install.sh`. Stage the Epyc's install under `~/oomph-*` with one `sudo` command for the owner. Notify the owner.
  4. Keep coding the next wave meanwhile. The next release is not cut until the previous one is installed on all three machines.
- **Gates before each release, beyond both selftests:**
  - **Measured targets on the installed Mac**, from the release where they apply. Each is recorded in [Measured after](#measured-after). A miss stops the run with a report.

    | Target | From |
    |---|---|
    | hook ≤ 70 ms | 1.15.11 |
    | logger sample ≤ 90 ms | 1.15.10 |
    | no ledger child in a sample where nothing changed | 1.16.0 |
    | share server ≤ 5 ms per tick per viewer | 1.15.10 |
    | MCP server ≤ 22 MB phys_footprint | 1.15.11 |

  - **A fork-budget selftest** ([LOGGER-11](logger.md#logger-11)) from 1.15.10 on, so the per-sample child count cannot creep back.
  - *Not gates:* waiting for CI (about 25 min) before the next release, and a live reserve/run/release cycle across the fleet. CI still runs, and a red run is fixed in the next commit.
- **When something not covered here comes up**: a finding that turns out wrong, a new bug, or a measurement that contradicts the review. Decide in the spirit of these decisions, record it in the [Decision log](#decision-log) with the reason, and continue. Stop only if it would change a format, the compatibility promise, or something user-visible that is not decided here.
- **Docs change with the code.** Each commit updates the README, skill text, website and design docs it affects.
- **This folder lives on main.** It was merged from `feature/refactor-review`; that branch and its worktree are removed.

### Open questions

These are to be settled during implementation and logged below:
- **Machines without a logger.** With no root logger there is no `current.json`. Who supplies `reserved_gb`/`margin_gb` then: the CLI computing them on demand?
- **The process file.** Settled 2026-11-30, see the Decision log (ARCH-10).
- **The basic view.** Settled 2026-11-30, see the Decision log (PARITY-1).
- **1.15 MCP servers.** Settled 2026-11-30, see the Decision log.
- **Unmeasured targets.** The share-server and MCP targets come from the review's prototype figures (MACHINES-2's stat gate, ARCH-1's 19 MB), not from an installed system. The first measurement may move them; log any change.
- **CLI-B-1's open point.** Does the hook load `oomph_traffic` when the history holds a network grant? Check with `-X importtime`.

### Progress

Each finding's commit names its id; `git log --grep <ID>` finds it.

| Release | Findings |
|---|---|
| 1.15.9 (wave 0) | LOGGER-9 (bytecode compiled visibly, CI asserts it, the logger stopped last), TESTS-3 (`tools/testkit.py`), ARCH-9 step 1 (the module-list guard), AI-UPGRADE-1 (the build contract, `app/*.swift`), plus `tools/measure.py` for the gates |
| 1.15.10 (wave 1) | Bugs: NETGPU-3, LINUX-3, PARITY-4 (1-3, `limit_stall` removed), APP-B-10, LOGGER-2 (1), PARITY-3 (1), VIEW-4 (1), VIEW-5, VIEW-9, AI-UPGRADE-2, AI-UPGRADE-9, AI-UPGRADE-5 (1-2), TOP-1 (the `--once --machine` window). Cheap performance: MACHINES-2, LOGGER-3, LOGGER-1 (a), LOGGER-11 (1-2, plus `daemon.sample_ms`), AI-UPGRADE-4, TESTS-8, TESTS-9. Hygiene: CLI-B-7, ARCH-6 (1), NETGPU-9, VIEW-10, TOP-9, LINUX-4, PARITY-6 (1), PARITY-8 (1-2). And an oomph top status that gives way to its head |
| 1.15.11 (wave 2) | ARCH-9 step 2 (the installers on a glob), CLI-A-1 (the root-owned bytecode prefix with `-S` on every installed command line, the stdlib compiled once), ARCH-3 (one module copy), ARCH-1 (the launcher `daemon/oomph`, `self_argv`), ARCH-2 (bytecode in the bundle, the app runs its CLI through the bundled launcher), CLI-B-10 (`_sibling`) |
| 1.15.12 (wave 3) | CLI-B-5 (a) (the phase split), CLI-B-3 (a, d) (one history write per session, writer-only numbering), MACHINES-1 (the mirror appends), MACHINES-3 (the samples page's time probe), MACHINES-4 (ledger notes), APP-A-5 (the history merge kept by stamp), APP-A-4 (c) (only the shown tab reloads), APP-B-11 (the closed popup's tick), TOP-3 (column aggregation), TESTS-2 (two macOS jobs), TESTS-4 (pooled sub-suites), TESTS-6 (settled keys) |
| 1.16.0 (the format release) | CLI-A-7 (strict flags; the app asks only a CLI of its own minor), CLI-B-6 (watch fields gone, one tree walker), CLI-B-3 (b) (append-only history, scrub on prune), CLI-B-1 with the state block gone from ledger.json (`fmt: 2`, write-if-changed, `margin_gb`/`reserved_gb` in current.json, the hook's unlocked early exit), share protocol 2 (a 1.15 peer is refused in words), VIEW-6 and APP-A-2 (the legacy view and popup deleted), PARITY-1 (the view block: the logger's capsule and tile words, the app's basic view and "Logger 1.15 — upgrade"), PARITY-6 step 2 (the Linux Memory tile in the view block, Swift's eight-tile matrix deleted), NETGPU-8's app-side stale rule gone with PARITY-1, ARCH-10 (procs-DAY.jsonl beside each day), APP-A-4 (a) (one decode per line), the "what changed" docs |
| 1.16.1 (waves 4 and 5) | Wave 4: VIEW-7, ARCH-5, CLI-A-9, MACHINES-5 (1), LOGGER-4, APP-B-1 (the Swift split), APP-B-4, CLI-A-4, PARITY-5, LOGGER-8, APP-B-2 (1-2), LOGGER-6, LOGGER-5, MACHINES-7, VIEW-3, APP-B-6 (1-2), TOP-1, APP-A-10, APP-B-3, TOP-5, TOP-6, APP-A-8 (1-2), AI-UPGRADE-8, NETGPU-10, NETGPU-4, APP-B-7 (1, the retry), NETGPU-6 (1-3), MACHINES-10, LINUX-1, MACHINES-8, NETGPU-11, APP-B-9 (1), LINUX-8, AI-UPGRADE-7, AI-UPGRADE-6, TESTS-7 (1-2), VIEW-1, LINUX-5. Wave 5: NETGPU-8 (1), NETGPU-7, APP-A-9, APP-A-6 (two controllers: the build's output, the AI's progress), CLI-B-8, VIEW-8, LOGGER-10 (the one batcher), APP-A-3 (3), TOP-8 (1-2), MACHINES-5 (2), LOGGER-1 (b) with LOGGER-11 (3), LOGGER-2 (2), PARITY-2 (the prototype; not adopted), PARITY-3 (2), TESTS-5. The steps not done are in the Decision log |
| 1.16.2 (the fixes of 1.16.1's rollout) | The logger's top_net from the process list again (ARCH-10's split had shadowed it), oomph top's time geometry keeps only the frame's (VIEW-3 kept 16 generations of points, ~3 MB a sample), the ledger child reads its parent's log folder; the tests: toptest's argv file written whole, roottest's relative names, ledgercompat's tags limited to the checkout's ancestors. Installed only 1.16.1 and then 1.16.2 (the owner's release path, see the Decision log) |
| 1.16.3 (the sample gate, the tests on an installed machine) | nettop's wait overlaps the rest of the sample (the logger sample gate missed at 1.16.2); `OOMPH_CONFIG`, the probe's own folders and `OOMPH_SYSROOT` for the doctor's unit keep a machine's own install out of the tests |
| 1.16.4 (the release branch) | No code: the gates measured on 1.16.3, the Epyc's ledger cleaned, the refactor closed; `main` is the release branch from here on; the history from 1.15.9 on squashed to one commit per release |

### Decision log

| Date | Finding | Decision | Why |
|---|---|---|---|
| 2026-11-29 | LOGGER-9 | The cause of the missing bytecode is not settled locally: as a user, `-I -m compileall` writes `__pycache__` (tested); only root's run, which needs the owner's password, can show it. `install.sh` now compiles each file to an explicit `__pycache__` path (which bypasses any prefix the interpreter has) and prints the interpreter's prefix if it has one. The next real install settles it | No sudo here; the explicit path works whatever the cause |
| 2026-11-29 | LOGGER-9 (5) | The shared `tools/install-common.sh` is not done | `install.sh` also runs flat from the app bundle's Resources, so a sourced helper would need its own bundle entry; two copies of a 10-line guard, pinned by roottest's messages, do not pay for that |
| 2026-11-29 | TESTS-3 | Each suite keeps its own environment rule (passed to `run_suite` as `drop=`) instead of one uniform rule | The finding asks to diff each suite's environment before switching; keeping the rules exactly is the no-diff choice. Streaming, timeouts and timing are all in |
| 2026-11-29 | doctor | The new "no bytecode" check is a note, not a warning | A warning turns doctor's exit to 1; the missing cache costs speed, not function, and linuxtest pins exit 0 |
| 2026-11-29 | LOGGER-9 | **Settled** by the 1.15.9 install on this Mac: as root (the password dialog), Apple's `/usr/bin/python3 -I` keeps bytecode under `/var/root/Library/Caches/com.apple.python`, so `compileall` wrote there and never into `__pycache__`. The explicit `cfile` path fixed it; the root logger, which reads through that same default prefix, gets its bytecode from CLI-A-1's command-line prefix from 1.15.11 | The install printed "this interpreter keeps bytecode under /var/root/Library/Caches/com.apple.python" |
| 2026-11-29 | 1.15.9 | The tag's toptest failed one check only when run from a long checkout path ("Logging is off: sudo <path>/install.sh" did not fit 80 columns and the note went); re-run from a short path it passed on both Pythons. The status now gives way to its head (1.15.10) | A test that depends on the checkout's path length, not a release defect |
| 2026-11-29 | TESTS-8 | Step 2 (reusing the fixture folders for the "40 days later" pass) is not done | Rewriting the fixtures under a shifted clock is part of what that pass shows; the cached `T` already took 13 → 8 s |
| 2026-11-29 | VIEW-10 | Aligning Swift's `Tile.waiting` with Python's queue rule is left to PARITY-1 | The logger computes the tiles in 1.16.0; one rule then |
| 2026-11-29 | TOP-9 | The ui/overlay keys' comment block is not written | Documentation only; the named tuple and the initialised fields carry the value |
| 2026-11-29 | PARITY-8 | `axis_start` moves to oomph_view but oomph top keeps deriving the start from `mirror_gaps` | Its docstring already says the two agree; wiring it into the feed is TOP-1's model unification (wave 4) |
| 2026-11-29 | TESTS-1 | Not done: the tag trigger stays | The release flow tags a commit behind main's head (each wave's commits continue while the previous release waits to be installed), so without the tag's own run a release would have no CI run, and that run is the gate for the installer's password dialog |
| 2026-11-29 | TOP-2 | Step 1 (the shared `sample_fields`) is not done | About 10 % of a day's parse; ARCH-10's slim day files (1.16.0) take the parse from 190 to 23 ms per day |
| 2026-11-29 | toptest | The budget's 58 MB "from the checkout" is borderline before and after the refactor (58.8 MB measured at 1.15.9, 57.1 MB at 1.15.12 alone) | A pre-existing margin, not a regression; the 40 MB of an install is the design budget and holds |
| 2026-11-30 | PARITY-1 | **The basic view** (a logger without the `view` block): the tile row stays, since it is the charts' selector. Memory and Disk show their figures (used of total, free) with a level from the pressure and the free disk alone; CPU, GPU and Network show "–". The capsule says that level's word. The verdict's other rules (swap, unowned memory, overcommit, kills, the metered cap) and every other tile word are the logger's only. The local tab's upgrade button reads "Logger 1.15 — upgrade" | The spec's "tiles hidden" would also hide the chart selector; "–" tiles keep the popup working and still show nothing the app would have to compute |
| 2026-11-30 | PARITY-1 | The network's stale hint moves to the producers: the logger keeps its last three samples' network points, a mirror keeps the last three current samples it wrote (`Sync.put_current`), and the app reads `view.tiles.net.note`. The app's own part is the queue and "metered?" | Without the mirror's ring, a remote tab would have lost the hint the app used to compute from its history |
| 2026-11-30 | PARITY-1 | `Point.netFlows`/`netKey` stay in the app for now | The chart row's vectors (`net_row`) carry them; they go with NETGPU-8's network-chart work in wave 5 |
| 2026-11-30 | PARITY-1 | The capsule and tile vectors stay in `chart.json`, unchanged; the harness hands the app each sample with the view block `oomph_view.view_block` computes | The file holds the app to the logger's words plus its own queue and hint, with no 20,000-line diff |
| 2026-11-30 | PARITY-6 | Step 2 shrinks: the app has not drawn the eight Linux tiles since APP-A-2 deleted the stats rows, so Swift's matrix (`LinuxTab.tiles`, `seventh`, `group`, `Cell`, `fits`, `groupName`, about 150 lines) is deleted instead of fed from the view block. What the app still shows of it, the Linux Memory tile (the RAM with its decimal, the Linux group name, "stalled"), moves into `oomph_view.tiles`, so the view block carries it and `oomph top`'s resources view says the same (it said "36 GB" where the app said "36.0 GB": one golden frame redrawn). linuxvectors keeps the app's 1.15 answers for the eight tiles and the group names in the file, frozen, and holds `oomph top` to them; the app answers a new `memory` group | Feeding a matrix nobody draws would keep the duplication it was meant to remove |
| 2026-11-30 | 1.15 on a 1.16 ledger | Checked with 1.15.12's code (30de64f) on a ledger the 1.16 code wrote: `read_ledger`, `reserve`, `check --json` and `reservations --json` all work. Its write puts a `state` block back and drops `fmt`; 1.16 ignores the one and reads the other's absence as the old format, so nothing breaks until those servers re-exec into 1.16 | The hard cut accepts this window; it degrades rather than crashes, as the spec asked |
| 2026-11-30 | ARCH-10 | **The split:** `samples-DAY.jsonl` keeps every field but the process lists (`oomph.PROC_LISTS`: `top`, `groups`, `claude`, `gone`, `top_cpu`, `top_gpu`, `top_io`, `top_net`); they go to `procs-DAY.jsonl`, one line per sample that has any, `t` first. It is compressed and pruned with its day (same 14 days). `load_samples`/`iter_samples` join the two by walking both in time order (no day held); the share server's full pages join per day for the page's window. A day written before 1.16 has the lists inline and reads as before | The spec's "slim rows" would have taken from this Mac's own charts what `slim_sample` drops (`disks`, the network's key, `net_names`, a container's stall): the local charts read those. Taking out only the process lists keeps every chart identical with no reader change, and still moves most of a line's 7.7 KB (top, claude, groups) out of the chart readers' way |
| 2026-11-30 | VIEW-7 | `BRAND` stays in `oomph.py` and `oomph_top` keeps setting `oomph_view.BRAND` | brandlint anchors rule 1 on `BRAND = ` in `daemon/oomph.py`; one assignment is cheaper than moving that anchor. The empty-key edge now agrees with Swift (an empty `key` string is the key) |
| 2026-11-30 | ARCH-5 | The parts keep reaching the host as `sys.modules["oomph_*_host"]` (now `from oomph_traffic_host import (...)` and `_H.X`), not `import oomph` | It leaves ledgercompat's frozen-tag loader as it is; ARCH-3 already made the alias the one `oomph` module. Step 3's renames of the seven facades are not done: the selftest names them, so a new one is a decision |
| 2026-11-30 | CLI-A-9 | `_fin` becomes `_finite`, not `_num`; the three `_hm` stay apart | `_num`'s default range (±1e15) would have changed the remote reader's type checks for larger figures; the `_hm`s print three different formats (H:M:S, H:M, m-d H:M), so sharing one would change output |
| 2026-11-30 | ARCH-7 | Done by its two cuts: LOGGER-4 (oomph_measure) and CLI-A-4 (oomph_report), with MACHINES-10's `pointed_at` as the one place the rebindable globals are set | The finding asks for exactly these two cuts and that precondition; the ledger split stays deferred, as it says |
| 2026-11-30 | ARCH-6 | Steps 2 and 3 are not done | Step 2 is "when a new field needs it" and none does; step 3 is marked optional (L) and must first prove byte-equal projections over every fixture: the cost is not justified by a field list that the guard (step 1) already keeps complete |
| 2026-11-30 | TOP-2 | Step 2 (a per-user cache of parsed days) is not done | Moot since ARCH-10: the chart readers read day files without the process lists |
| 2026-11-30 | APP-B-9 | Step 2's clip-or-scroll view is not done | Of the five render forks only one is the plain clip-or-scroll shape; the others show a fixed excerpt (the changelog's four, the rows' fourteen) or a frozen timer by design |
| 2026-11-30 | VIEW-1 | `oomph_view` is three modules: `oomph_term` (the terminal layer), `oomph_ports` (exactly the closure of what the vector files hold: 92 names, 1,060 lines) and the drawing; the frame-to-frame caches (`_PLOT`, `_RBLOCKS`, VIEW-3's `_GEO`) ride in the model as `view_cache`, which oomph top's Feed owns per machine. The optional input module is not split out | The golden frames and every vector group are byte-identical through the move; an input module would add a fourth file for about 400 lines that only `oomph_top` calls |
| 2026-11-30 | CLI-B-5 | (b) the kind table and (c) admission over kinds are not done | Read side by side, the fifteen GPU/network call pairs in oomph.py differ in their presence test (a lease's flags, a brief's fields, MCP arguments, `run_with`) and in their arguments: a table would need a predicate per hook per kind and add a layer without removing a rule. (c) the finding itself makes conditional on (b) working out |
| 2026-11-30 | NETGPU-7 | Two modules, not three: the reservations' part (1,120 lines: what commands take, a lease's parts, admission's view, what holders are told, the logger's pools, oomph's hooks) is oomph_netres; measuring and the networks' store stay oomph_traffic | The measuring side reads the store (Identity and Sampler call read_networks and resolve), so a separate meter module would need the store passed in or moved along; the root logger holds all of oomph anyway, so the memory argument for that third cut is weak, as the finding says |
| 2026-11-30 | MACHINES-5 | Step 2 is the share split only: sharing this machine (the share folders, TLS, the peer gate, the TCP front ends, `oomph share`: 72 names) is oomph_share; oomph_net keeps the wire, the client and the read-only server, and re-exports the share names. The wire is not split further into a protocol and a server module | The read-only server and the wire share their framing, limits and page builders line for line; a third module would only re-export them. The share part was the one with its own state and its own tests (sharetest now patches oomph_share) |
| 2026-11-30 | LOGGER-1 | Option (b) is done together with LOGGER-11 step 3: the idle time, the console users, the power assertions and the GPU registry are read in-process through IOKit (ctypes, public frameworks), each falling back to its child on any failure. The in-process reads have no deadline: a stuck powerd or IOKit call would stall the sampler, where a stuck child cost at most its timeout | They are mach calls to the kernel and powerd, which answer in under a millisecond (0.36 ms for the away parts, 4 ms for the registry with 87 clients); a thread per call to bound them would cost more than the forks saved. The GPU loop has a cap instead of the 8 MB one (GPU_CLIENTS_MAX, 4,096 clients, then ioreg). Checked: both paths agree, `display_on` included with the display lit (powerd's "Prevent sleep while display is on" is an AssertName), and +80 KB of footprint over 2,500 reads |
| 2026-11-30 | PARITY-2 | Prototype built and measured; **not adopted**: the rows, the merge and the chart stay in Swift, pinned by the vectors. Step 3 is not done | The owner's rule is one frame (about 16 ms) for a click. A long-lived `/usr/bin/python3 -I -B` child serving the rows group (key, amounts, status; the rest, the caption, the other line) over a pipe, on the topfixture ledger and an 8.4 MB `reservations.jsonl` (24,966 records), answers a selection change in 8-13 ms within one 10 s tick. But a click on a new tick takes 184-190 ms (19-23 ms with the history merged once per file and only the retirement redone per tick, which answers the same, checked), a click after a history write 270-290 ms, and opening 300 ms, with a 150-160 MB child. At the real history size (345 KB) every case is under 1 ms after a 75 ms open, with 21-24 MB, but the gate is set at 8 MB. What it would have removed: about 130 Swift lines of words in Rules.swift, the merge in Store.swift only if the app stopped reading raw lines, and the `rows` and `agent` vector groups |
| 2026-11-30 | LOGGER-2 | Step 2 done (one tick input dict, oomph.TICK_KEYS, through offer, run_once and ledger_tick); step 3, the persistent ledger child, is not done | LOGGER-1 (b) took the away and GPU children off every sample; the ledger child runs only while something is reserved (and at most every FORCE_EVERY otherwise), and a long-lived child as nobody would hold 20-30 MB for the whole of every lease, against a fork of about 130 ms per sample while one exists. Its own protocol, crash count and restart on upgrade are not worth that trade on the figures measured |
| 2026-11-30 | PARITY-3 | Step 2: the one table is `oomph_machines.connect_message` (an "app" text, Markdown with the words from elsewhere escaped as `ConnectInput.md` does, and a "terminal" text where the two differ by design), with `target_host`/`target_port` by ConnectInput's rules; `remote add --json` sends the app text as `message`, which the popover shows, and oomph top's dialog uses the terminal texts (`oomph_view.CONNECT_WORDS` is gone). `ConnectInput.message` stays as the app's copy for a CLI without the field, for the codes the app decides itself and for the render mode; `connect.json`'s `message` and `host` groups are now CLI groups, so the copy is held word for word to the table. Two drifts are settled: the terminal now names the port ("Something answers on port N there") and an `ssh://user@host/` target's host loses its slash. The status line's short words (`ATTENTION_TEXT`) do not move to `status.json` | Removing the Swift copy would make the render mode and every connect render depend on the bundled CLI; holding it by the vectors gives one source of truth for the words at the same safety |
| 2026-11-30 | APP-A-8 | Step 1: the five narrowness levels of the drawn flag are declared app-only. `Tile.flagParts(short:)` is what `ResourceTile.flag` draws and what chart.json's new `flag_parts` group pins (36 cases, the app's answers alone: chartvectors' APP_ONLY); `flagText(short:)`, which only the harness called, is gone, and with it the tiles group's ninth element | oomph top draws its flags its own way (a glyph column, `oomph_ports.flag_text`); extending Python to five levels the terminal never draws would be code for the harness alone, which step 3's rule forbids. 190 renders byte-identical to the build before |
| 2026-11-30 | APP-B-2 | Step 2 done (the strip's bands made once a load in `MachineStore.apply`, so the chart gets the same arrays every body); step 3, `.equatable()` on MemoryChart, is not done | The finding makes step 3 conditional on a profile that still shows chart re-runs, and its key would have to cover a dozen inputs plus the animation's data: a stale chart is the worse failure. Nothing measured here asks for it |
| 2026-11-30 | APP-A-3 | Steps 1 and 2 (the hover state in child overlays, a ChartFrame shared by the chart, the rows, the strip and the hover) are not done | The owner placed APP-A-3 "after measuring", and the finding is plausible only, its magnitude unmeasured: it asks for signposts and an Instruments sweep of the pointer over a 14-day chart. This session runs the app only through the tools' render and vector modes, which have no pointer. The two levers that need no measurement are done: step 3 (another tab's changes redraw only its tab) and APP-B-2 step 2 (the strip's arrays kept from load to load). Moving the hover into child views would also move `@Environment` reads out of MemoryChart's body, a risk the renders cannot see |
| 2026-11-30 | LOGGER-10 | The detector classes (`PressureDetector`, `UnownedDetector`, `CpuSaturation`, `DiskWatch`, `VolumeWatch`) and the split of `sample()` are not done; the one batcher (`Flips`) is | Low impact by the finding's own rating and marked "last"; the incident policy it would move is covered only end to end by the selftest: moving it into five classes risks the incidents' behaviour for no user-visible gain |
| 2026-11-30 | TESTS-7 | Step 2 done: a recorded Linux machine never runs the host's `ss` (`ss_path` honours OOMPH_SYSROOT, as `_ip` did) and its free disk is invented (`INVENTED_SAMPLE`, 37.2 GB, the file's figure); each vector tool's Python mode fails while the file's inputs are not what `cases()` makes (`vectorkit.drifted`), and linuxvectors' `--write` takes `cases()` while its frozen answers stay. The drift found: chart.json's `hover` points (the fixture's resource fields since 1.16) and linux.json's `measures.net`; neither changed an answer | chart.json's writer keeps a record of plain values on one line, so the hover points stay one line each |
| 2026-11-30 | TESTS-5 | The sections are the file's own 28 `# --- ` blocks, run one by one in the module's namespace by a small driver (`_run_sections`): an exception ends only its section, as one FAIL with its traceback, and the globals a raising section patched (oomph's modules, `subprocess.Popen`, the environment) are put back; `--list` numbers them, `selftest.py WORD ...` runs the sections whose title has a word, and a section that needs an earlier one's names fails with the NameError that names it. The code is not rewritten into `def section_<name>()` functions, and H0, M2, B1 and B2 are not moved into files of their own | Turning 4,000 lines of module-level code into functions would touch nearly every line of the tool every other check relies on, for the same three properties; compiled with their own line numbers, the blocks keep their tracebacks. The run before and after has the same 496 check lines (numbers, temporary names and one list in an ok line apart). Making each section independent (no NameError when run alone) stays open: the driver now shows where they lean on each other |
| 2026-11-30 | LINUX-5 | (a) `linux/installer.py` holds the swap, the stamp, `own` and `unit` (CI's py_compile sees it); (b) the first-sample wait stays inline (it runs as oomphd, which cannot read a checkout in a home folder); (c) `linux/guard.sh`, sourced by install.sh and uninstall.sh, holds the root-as-itself guard and the OOMPH_INSTALL_ROOT checks, install.sh keeping its `-d` check. The units are not templated from `PATHS` (item 3: the layout stays written where it is) | Templating the units would change what CI's `systemd-analyze security` rates for a gain in one place; the shell and Python halves now each have one copy. Checked on the Epyc under ~/oomph-l5: linuxtest's `system` mode, and a user install, reinstall and uninstall into a scratch HOME with PATH=/usr/bin:/bin |
| 2026-11-30 | linuxtest | Its `system` check expected `/usr/local/bin/oomph` to resolve to `oomph.py`; since ARCH-1 the command is the launcher `oomph`, so it failed on Linux (found running it on the Epyc; not yet pushed, so CI had not seen it): it now expects the launcher. Four `fixtures`/`logger` checks fail on a machine with oomph installed system-wide and configured (the Epyc: GPU reservations on in `/etc/oomph/config.json`, its logger running, the shared ledger at `/var/lib/oomph/ledger`); the same four fail at v1.15.9, so they come from the host, not the refactor. One of them, the per-user ledger folder check, then reserved and released 1 GB through the real shared ledger: six such records (r5-r10, `own folder`/`loose folder`, released within 0.2 s, no lease left) are in the Epyc's reservation history from this session's runs. It now skips where the default ledger is not the test's (checked: the real history unchanged by a run). The other three read the host's config and logger and are not fixed here | The config file has no test override on Linux, and pinning it would need a new environment knob in the product. A CI container has no system install, so there the default ledger is the test's and the check runs as before |
| 2026-11-30 | NETGPU-6 | Steps 1 and 2 done: `oomph.SWITCHES` and `reservations_on`, `switch_text`, `switch_refusal`, `switch_off`; the old names (`gpu_switch_text`, `net_switch_text`, `_gpu_off`, `net_off`, `gpu_reservations_on`, `net_reservations_on`) stay as one-line aliases | Forty-four call sites and the tests use the old names; the texts and the refused answers are byte-identical (compared with the commit before, the config file present and absent, plain and JSON) |
| 2026-11-30 | APP-B-6 | Step 2 done (`Admin.run`: every argument as AppleScript's `quoted form of`, checked on `/usr/bin/printf` with quotes, backslashes, `$(...)`, backticks and an empty argument, without the administrator prompt). Step 3 (one `LineReader` for the four process readers) and the optional step 4 are not done | The four readers differ in their end handling (the engine's staleness, remote add's question on stdin, the build's 400-line window, the AI's abort), and each runs only with a live child: no render, vector or test here drives them, so a shared reader would be changed blind on the upgrade and pairing paths |
| 2026-11-30 | APP-B-7 | `Step.retry` holds the "Try again" decision; the full `Phase` enum with associated data is not done | The finding makes it optional ("can follow"); the `Fields` struct and the retry decision already remove the hand-kept lists it was about |
| 2026-11-30 | APP-A-6 | Two controllers: the build's output (BuildLog) and the AI report's progress (AIRun), the state that changes many times a second while it runs. `Machines`, `Upgrades` and `AIReports` as whole controllers, and the thin Store, are not done | The rest of the state changes on a person's action, where redrawing the popup is the point; splitting it moves some fifty `store.x` call sites for no measured gain. 190 renders byte-identical after each step |
| 2026-11-30 | NETGPU-8 | Step 2 (the logger writing the stale hint into the network pools) is not done | Marked optional (M); step 1 gave each rule one constant per program, and PARITY-1 removed the app's own copy of the stale rule |
| 2026-11-30 | release chain | The local, unpushed history was rewritten once: linuxtest's launcher expectation (a one-line test fix) now sits right after ARCH-1 (73dccb5; 77d15a9 after the install fix moved in front, see the install row), so the release commits 1.15.11 (9e8f0b3), 1.15.12 (30de64f) and 1.16.0 (7163eb3) pass CI's Linux `system` check (run at each on the Epyc); 1.15.10 (40c9d90) is unchanged. The final tree is byte-identical to before (the old head kept as the branch `backup/pre-arch1-fix`) | "Fix forward" is for what has shipped; nothing of this was pushed, and tags whose CI fails on a test's stale expectation would hold up the one-release-at-a-time rollout |
| 2026-11-30 | LOGGER-5 | The Mac's KillWatcher is a module of its own, `oomph_jetsam` (ctypes-free; `oomph_darwin` re-exports it), which the self-test's stand-in backend uses too | Found by the portable self-test (what CI's Linux jobs run): since LOGGER-5 the daemon's `handle_log` and `poll_jetsam` go through the watcher, which the stand-in lacked, so two sections raised. It came after 1.16.0, so only 1.16.1 had it |
| 2026-11-30 | ARCH-10 (bug) | The logger's sample names the day file's process row `proc_row`; `procs` stays the process list | Since 1.16.0 `row, procs = oomph.split_sample(s)` overwrote the process list just before `top_net` was computed from it, so current.json's `top_net` (`oomph ps --net`, who moves the most) named no process. The root test's dry run found it (net, a recorded nettop); the self-test has no sample with flows. Fixed in 1.16.2 |
| 2026-11-30 | roottest | A name relative to a directory's descriptor is a ledger hit only when it is a file of the ledger directory (ledger.json, ledger.lock, reservations.jsonl, networks.json, members) or a temporary file of one | Since MACHINES-7 the logger writes current.json and netdays.json through its log folder's descriptor, and the hook counted every relative name: 15 checks failed in CI at 1.16.1. Reaching the ledger directory by descriptor takes opening it by its path, which the prefixes still catch. The root test is not part of the self-test, so the waves never ran it; it is part of each release's local checks from now on |
| 2026-11-30 | ledgercompat | It loads only the tags this checkout descends from (`git tag --merged HEAD`) | Once 1.16.1 was tagged, the CI runs of v1.15.11, v1.15.12 and v1.16.0 loaded its oomph.py, which needs `oomph_records`, a module their loader does not copy, and failed on every job. Those tags stay red for that alone (their code is not at fault); from 1.16.2 on a later tag cannot fail an earlier one |
| 2026-11-30 | ledger child | `run_bounded` passes the parent's log folder (`OOMPH_DIR`) to the ledger child | The child read the default folder whatever its parent read, so in the root test's dry run on this Mac a metered quota's `used` came from the real logger's netdays.json (20.4 GB this month) and a 4 GB reservation was refused; CI has no real logger, so it passed there. For the installed logger it is the same folder, so nothing changes. Found at 1.15.9 too |
| 2026-11-30 | VIEW-3 (bug) | `time_geometry` keeps only the entries of the frame's clock and points version | Each entry held its model's points, keyed by the clock, so up to 16 generations of 14 days stayed alive: oomph top grew about 3 MB per appended sample (the budget minute: 40-44 MB at 1.16.0, 55-57 MB at 1.16.1, over CI's 54 MB; found by main's CI). Now flat at about 42.5 MB. A first bisect on the peak blamed VIEW-1 (whether one more append fell in the minute); the one on growth found VIEW-3. The self-test checks the cache holds only the frame's points |
| 2026-11-30 | tests on an installed Linux machine | `OOMPH_CONFIG` names the configuration file read (`CONFIG_READ`; the advice still names `/etc/oomph/config.json`, the doctor the file read); the self-test, gputest and linuxtest point it at a file that does not exist; the self-test's Linux probe measures with a log folder and ledger of its own and accepts the machine's shared ledger where it exists; the doctor looks for the service unit under `OOMPH_SYSROOT` | Six checks failed only on the Epyc (and at 1.15.9 already): its `/etc/oomph/config.json` switches GPU reservations on, it has `/var/lib/oomph/ledger` and a running logger and a systemd unit, and the tests read them. The override can only switch off what root switched on: the file it names must be root's too, like the one it replaces. CI's runners have none of these, so it passed there |
| 2026-11-30 | logger sample gate | The flows' program (nettop, ss) starts first thing in a sample, in a thread, and `Sampler.read` collects it: its wait overlaps the process table and the rest of the sample. One run a sample; read() runs it again for another tunnel and never takes an earlier sample's or one older than 10 s; nothing starts while backing off | 1.16.2 installed here missed the 90 ms gate (100.5 ms median as root, internet traffic on). Unprivileged with samples 2 s apart: 100.7 ms median without, 81.7 ms with. Whether the gate holds as root is measured after the next install; the owner decides on the gate if it still misses |
| 2026-11-30 | the Epyc's ledger | On the owner's word the six test records (r5-r10, "loose folder" and "own folder", from linuxtest's per-user ledger check before 599f3d1's fix) were removed from /var/lib/oomph/ledger's reservations.jsonl and ledger.json's history, under the ledger lock, the originals kept in ~/oomph-ledger-backup there. ledger.json's `boot` was a recorded machine's (0f1e2d3c-…) and is the Epyc's again | The boot came from the self-test's Linux probe: before e56cc98 it ran `oomph check` with the default paths, so on a machine with the shared ledger it evaluated that ledger under the recorded machine's boot id (14:07, a portable self-test on the Epyc). With no active lease nothing was retired; the next reservation would have retired every lease then held. Since e56cc98 the probe measures with a ledger of its own |
| 2026-11-30 | closing the refactor | The owner's decision: none of the steps this log records as not done is built (they stay as decided here), and the tags 1.15.10, 1.15.11, 1.15.12, 1.16.0 and 1.16.1 keep their red CI runs (published tags are not moved). The refactor is done with 1.16.3 on all three machines | 1.16.3's tag is green on every job, its gates are met on this Mac and the Studio (Measured after), and every cause of the red runs is fixed in a later release; none of those versions is installed anywhere |
| 2026-11-30 | release history | On the owner's word the releases 1.15.9 to 1.16.3 are one commit each, every one with exactly the tree its tag had (and its release message and date), and their tags moved to them; 1.16.4 follows. The individual commits this log cites by hash are kept on the branch `archive/refactor-commits` (the head before the squash, 29efcd5) | The owner wants a history of meaningful release commits now that `main` is the release branch and oomph goes to friends and colleagues. Each moved tag builds the same files as before, so its CI result stands (1.16.3 green on every job); the in-app upgrader fetches with --force --tags --prune-tags and handles a rewritten main |
| 2026-11-30 | toptest | The check "o on another machine's incident" has its stand-in write the argv file aside and rename it | It waited for the file to exist and then parsed it; the child creates it before writing, so a slow runner read it empty: main's CI at 1.16.1 (the clean-clone job) ended toptest after 96 checks with a JSONDecodeError and no FAIL line. The check came in 1.14.2; a test-only fix on main after the 1.16.1 tag |
| 2026-11-30 | release path | The owner's decision: 1.15.11, 1.15.12, 1.16.0 and 1.16.1 are tagged together and only 1.16.1 is installed, on all three machines; bugs that show up there are fixed forward on 1.16.1. This replaces "each release goes to all three machines before the next is cut" for this chain. CI still runs on every tag, and the gates are measured once, on 1.16.1 | Five rounds of installs on two machines that need the owner's sudo, and 1.15.10 cannot pass its tag's CI (the launchd race, see the install row). 1.16.1 contains every earlier release's changes, and the share handshake refuses a 1.15 machine, so a short switch keeps the machines apart only briefly |
| 2026-11-30 | install | `install.sh` waits up to 10 s for launchd to let go of the old logger after its bootout and tries the bootstrap up to three times (eeb36db, right after 1.15.10, so 1.15.11 on carry it); the share service's `install_service` does the same (with 1.16.1) | Installing 1.15.9 on the Mac Studio failed once with "Bootstrap failed: 5: Input/output error" (bootout returns before launchd has released the service) and worked when run again; CI's install of 1.15.10 over itself failed the same way twice (v1.15.10's tag run, rerun included; its main run passed). 1.15.10 was already pushed and stays as it is: its tag's CI is red for this alone, and its installs may need a second run. The untagged chain was rewritten a third time to put the fix in front of it; each release commit differs from before only in `install.sh`, and the final tree is byte-identical (the old head is the branch `backup/pre-install-fix-move`): 1.15.11 ae82fca, 1.15.12 0bbd841, 1.16.0 d6a6760 |
| 2026-11-29 | roottest | A relative `config.json` open is not a ledger open | The dry run failed 14 checks on any Mac with `/Library/Application Support/oomph/config.json` (this one); the file is read through its own folder's descriptor |

### Measured after

| Release | Hook | Logger sample | Ledger child skipped | Share server per tick | MCP footprint |
|---|---|---|---|---|---|
| 1.15.7 (review) | 163 ms | 142-150 ms | no | about 61 ms | 33-45 MB |
| 1.15.7 installed, `tools/measure.py` (the gates' method) | 198 ms | not reported (the logger reports `sample_ms` from 1.15.10) | no | 70.2 ms | 50.0 MB |
| main after LOGGER-1 (b) and LOGGER-11 step 3, unprivileged `Daemon.sample()` in-tree against the commit before, 9 samples | | 83 ms against 101-105 ms (median); 3 children a steady sample against 5 | | | |
| 1.16.2 installed on this Mac (36 GB, internet traffic on), `tools/measure.py` | 34.6-36.3 ms | **100.5 ms median** of 10 (88-116; 106 the first after start): **over the 90 ms gate**. Unprivileged in-tree the same code takes 58 ms, 36 of them waiting for nettop | yes: in 70 s the logger started nettop, vm_stat and log, no ledger child | 0.1 ms | 8.2 MB |
| 1.16.3 installed on this Mac (the same), `tools/measure.py` | 31.7 ms | **83.4 ms median** of 11 after the first (77.9-87.6; 141.6 the first after start): within the 90 ms gate | (unchanged from 1.16.2) | 0.1 ms | 8.2 MB |
| 1.16.3 installed on the Mac Studio (128 GB, internet traffic off), `tools/measure.py` | 28.9 ms | 56.3 ms median of 8 (47.9-58.9 after the first, 95.4) | | 0.1 ms | 8.3 MB |

## The decisions this review works under

*Superseded in part by [Owner decisions](#owner-decisions-2026-11-29): the compatibility contract below is replaced there by "a minor version is a format line".*

The five decisions as given for this run:
- **Stdlib only.**
- **Python 3.9 is the default.**
- **Several Swift files, compiled by the same `swiftc` call.**
- **One source of truth over parity.**
- **Compatibility-aware.**

How this set reads them:
- *Stdlib only:* no third-party Python packages. The one native route proposed is `ctypes` against public frameworks ([LOGGER-1](logger.md#logger-1) option b).
- *Python 3.9:* that is `/usr/bin/python3` on macOS. Every proposal must run on 3.9.
- *Several Swift files:* one `swiftc` call over `app/*.swift`, with no Xcode project and no packages ([APP-B-1](app-b.md#app-b-1), [AI-UPGRADE-1](ai-upgrade.md#ai-upgrade-1)).
- *One source of truth:* where the same rule or word exists in Swift and Python, or twice in Python, prefer one producer over pinning two copies with vectors. The exception is where a verifier showed single-sourcing fails (for example [PARITY-4](parity.md#parity-4)'s per-line event text) or cannot pay (per-frame chart geometry).
- *Compatibility-aware:* file formats, the wire protocol, `build-app.sh`'s interface to older apps, MCP self-upgrade and the frozen-release tests are treated as contracts. Each proposal states its compatibility cost and a migration path.

## Ranked top list

These are the most impactful findings across all areas. Confirmed findings that are measured or reproduced, and that run per call or per sample, rank first; confirmed bugs and the enablers other work waits for come next. The start-up cost is one row, because its four steps share one saving; count it once. Rows 1-10 are the top ten.

| # | Id | What | Impact / effort / confidence |
|---|---|---|---|
| 1 | [CLI-A-1](cli-a.md#cli-a-1) | **Start-up: nothing runs from bytecode.** Four steps under one bytecode layout, [CLI-A-1](cli-a.md#cli-a-1)'s per-runner table: (1) [LOGGER-9](logger.md#logger-9), make the install's silently failing `compileall` visible, and have CI assert it after its real `sudo ./install.sh`; (2) a root-owned pycache prefix with `-S` on the command line of every installed macOS entry point, filled by `install.sh` after the final rename; (3) [ARCH-1](arch.md#arch-1), a launcher so `oomph.py` is imported, not run as a script; (4) [ARCH-2](arch.md#arch-2), bytecode in the app bundle, which runs with no prefix. Hook 163 → 97 ms after step 2, → 56 ms after step 3; the bare interpreter 27.8 → 14.4 ms. Each MCP server drops to about 19 MB from the 33-45 MB measured live, 14-26 MB less. The logger's ledger child saves about 39 ms CPU per sample. | high / S+M+M+S / confirmed |
| 2 | [MACHINES-2](machines.md#machines-2) | The share server parses a 2 MB log tail every second per live viewer (about 61 ms per call), and cuts the link about every 4 days on its CPU allowance. A stat-gated incremental mark fixes it with no protocol change. | high / S / confirmed |
| 3 | [CLI-B-1](cli-b.md#cli-b-1) | Every hook, `check` and `memory_check` imports the backend, scans the process table twice and rewrites `ledger.json`. The rewrite defeats the logger's skip (a child per sample) and fires a ledger round trip to every remote viewer. | high / M / confirmed |
| 4 | [LOGGER-1](logger.md#logger-1) | `away_state` is about 40 % of every sample: 62.6 ms of a 142-150 ms sample, and 3 of its 7 children. Reading the `pmset` and Root parts at most every 60 s (option a) saves 2 forks and about 40 ms per sample. | high / S / confirmed |
| 5 | [LOGGER-3](logger.md#logger-3) | The jetsam `log show` poll runs every 10 s while hot: 1.46 s and 3.43 G instructions each, about 15 % of a core, spent while memory is short. Poll at 10 s only while pressure is critical or a kill report is fresh. | high / S / confirmed |
| 6 | [MACHINES-1](machines.md#machines-1) | Each live tick rewrites a mirror's whole day file, so the app and `oomph top` re-parse it. The write volume is quadratic: about 3.4 GB a day per followed machine at 30 s. | high / M / confirmed |
| 7 | [LINUX-3](linux.md#linux-3) | **Bug:** on Linux, a container's processes are labelled by cgroup in the memory lists but by program name in the CPU, GPU, I/O and network lists of the same sample. | medium / S / confirmed |
| 8 | [APP-B-10](app-b.md#app-b-10) | **Bug:** clicking an incident on a Linux tab, or the compact incident line on any remote tab, opens nothing. 1.14.2 fixed only one of four row variants. | medium / S / confirmed |
| 9 | [LOGGER-2](logger.md#logger-2) | **Bug:** on Linux the ledger child's process table lacks the `agent` key, so old npm sessions are never session roots. An unused `path` also doubles the payload. | medium / S / confirmed |
| 10 | [ARCH-3](arch.md#arch-3) | `__main__` and `oomph` load as two copies of the module in serve, share, remote, ai-*, upgrade, ps and volumes. A two-line alias fixes it, and it unblocks [ARCH-5](arch.md#arch-5). | medium / S / confirmed |
| 11 | [ARCH-9](arch.md#arch-9) | The shipped module list is kept by hand in 8 places. Every module split in this review needs one manifest or glob, plus a guard test, first. | medium / S / confirmed |
| 12 | [LOGGER-11](logger.md#logger-11) | The sample's other children: the GPU registry dump runs on every Mac sample, 175 KB, about 20 ms to run and 5 ms to parse in the root logger. Read it every sample only while the GPU is busy, and pin a fork budget per sample in a self-test. | high / S / confirmed at user level; added in the review revision, not separately verified |
| 13 | [NETGPU-3](netgpu.md#netgpu-3) | **Bug:** `amend --cpu 0` or `--disk 0` is refused on a lease that also holds a GPU or network part. Four copies of "anything else held?" have drifted. Narrow: GPU and network reservations ship switched off. | medium / S / confirmed (reproduced) |
| 14 | [PARITY-4](parity.md#parity-4) | **Bug:** `oomph top`'s Linux event words count kills at a container's limit as the machine's, which the Linux gate forbids. Only this oom_kill half is live: no logger emits `limit_stall`, so its "limit stall" wording cannot appear today. | medium / S / confirmed |
| 15 | [CLI-B-3](cli-b.md#cli-b-3) | Each history append re-parses, re-validates and rewrites the whole log under the lock, once per lease. On the real log (842 records over 7.1 days) that is about 40 ms per append at the 14-day window, and at most about 0.5 s at the 8 MB cap. The writer's scrub must stay, because the pinned 1.8.1 reader crashes on a malformed line. | medium / M / confirmed |
| 16 | [APP-A-2](app-a.md#app-a-2) | Retire the resourcesUI-off and machinesUI-off popups (on by default since 1.15.7; 58 `resourcesUIOn` and 29 `machinesUI` reads). Until then, the renders still mostly pin the off layout. An owner decision, together with [VIEW-6](view.md#view-6). | high / L / confirmed |
| 17 | [APP-B-1](app-b.md#app-b-1) | Split the 10k-line `oomph.swift`, and its 2,085-line `PopoverView`, into layered files; model types today call into the chart view. Needs [AI-UPGRADE-1](ai-upgrade.md#ai-upgrade-1)'s build-script contract test first; [APP-A-2](app-a.md#app-a-2) preferably first, but not a blocker. | high / L / confirmed |
| 18 | [MACHINES-3](machines.md#machines-3) | Each `samples` page parses every row of two or three whole day files. A strict `{"t":…` prefix probe removes up to about 80 % of a catch-up's server CPU. | medium / M / confirmed |
| 19 | [AI-UPGRADE-9](ai-upgrade.md#ai-upgrade-9) | **Bug:** the AI report counts container-limit kills on RHEL-8-class kernels as machine OOM kills. It uses its own regexes, not the logger's. | medium / S / confirmed |

## Bugs found along the way

The review was about structure and performance, but these defects turned up. Each is confirmed unless marked otherwise.

| Id | Defect |
|---|---|
| [NETGPU-3](netgpu.md#netgpu-3) | `amend` refuses to drop cores or disk from a cores+GPU, disk+VRAM or network lease. |
| [LINUX-3](linux.md#linux-3) | Linux group labels disagree within one sample. |
| [LOGGER-2](logger.md#logger-2) | The Linux ledger child lacks the `agent` key. |
| [PARITY-4](parity.md#parity-4) | `oomph top`'s Linux event words break the gate (the oom_kill half; no logger emits `limit_stall`, so the other half cannot occur today). |
| [PARITY-3](parity.md#parity-3) | The terminal's connect messages shorten `10.0.4.23` to "10" and keep IPv6 brackets and port. |
| [APP-B-10](app-b.md#app-b-10) | Incident clicks do nothing on Linux tabs and in the compact line on remote tabs. |
| [TOP-1](top.md#top-1) | `oomph top --once --machine X --span inf` draws only the two newest days. |
| [VIEW-4](view.md#view-4) | Span clicks land 1-3 columns off when a resource other than memory has the plot. |
| [VIEW-5](view.md#view-5) | The ASCII inspect title shows `?` for an en dash. |
| [VIEW-9](view.md#view-9) | `gfmt` truncates 5.97 to "5G". |
| [AI-UPGRADE-9](ai-upgrade.md#ai-upgrade-9) | The AI kill counts misclassify container-limit kills on older kernels. |
| [AI-UPGRADE-2](ai-upgrade.md#ai-upgrade-2) | AI and upgrade failures reach the app with no reason (socket timeout, non-JSON body, date-form `Retry-After`). |
| [AI-UPGRADE-5](ai-upgrade.md#ai-upgrade-5) | In a git worktree, `oomph.py` reports version `0.0.0-nogit`. |
| [CLI-A-7](cli-a.md#cli-a-7) | Several commands end in an `IndexError` traceback on a trailing option; misspelled flags are ignored with exit 0. |
| [LOGGER-9](logger.md#logger-9) | The installer hides the failing compile, and leaves the logger stopped if any staging step fails. |
| [MACHINES-7](machines.md#machines-7) | Three atomic writers leave temp files behind on failure, one of them in root's share folder. |
| [APP-B-4](app-b.md#app-b-4) | Callout arrows are centred by literals; changing a bubble width would misplace them (latent). |

## Themes across the areas

1. **Nothing runs from bytecode.** The CLI's entry point is a script. The installs' compile step fails silently, and CI's budget test compiles its own copy, so it does not notice. `-I` disables the stdlib cache, even for the interpreter's own start-up modules. The app bundle ships only sources. Every hook, check, MCP start, ledger child, engine and link pays a compile of 50-100 ms. A pycache prefix hides `__pycache__` and is keyed by absolute path, so the fix is one layout that names, for each runner, where its bytecode lives ([CLI-A-1](cli-a.md#cli-a-1), [ARCH-1](arch.md#arch-1), [ARCH-2](arch.md#arch-2), [LOGGER-9](logger.md#logger-9)).
2. **One observer write sets off a cascade.** The hook's unconditional `ledger.json` rewrite changes the inode. So the logger spawns its child per sample, the share server builds and sends a ledger note to every viewer, and those viewers re-fetch the ledger and history ([CLI-B-1](cli-b.md#cli-b-1), [MACHINES-4](machines.md#machines-4), [APP-A-5](app-a.md#app-a-5)).
3. **Whole files where an increment would do.** History appends, mirror days, the server's marks and pages, the app's day loads after a rename, reservation reloads, and `oomph top`'s history all redo whole-file work per event ([CLI-B-3](cli-b.md#cli-b-3), [MACHINES-1](machines.md#machines-1), [MACHINES-2](machines.md#machines-2), [MACHINES-3](machines.md#machines-3), [APP-A-4](app-a.md#app-a-4), [TOP-2](top.md#top-2)). Five readers parse whole 7.7 KB sample lines to chart a few figures; one slim projection of each local day, written by the logger, would serve the chart readers ([ARCH-10](arch.md#arch-10)).
4. **Two copies, and the copies drift.** This happens between Swift and Python ([PARITY-1](parity.md#parity-1) to [PARITY-6](parity.md#parity-6)), within Python ([VIEW-7](view.md#view-7), [TOP-1](top.md#top-1)), and per resource kind within the ledger ([NETGPU-3](netgpu.md#netgpu-3), [CLI-B-5](cli-b.md#cli-b-5), [CLI-B-6](cli-b.md#cli-b-6)). Five of the bugs above are drift between copies.
5. **Lists kept by hand.** The module list (8 places), the sample's wire schema (4 tables), the backend contract, the alarming event kinds, and the reservation switches ([ARCH-9](arch.md#arch-9), [ARCH-6](arch.md#arch-6), [LINUX-4](linux.md#linux-4), [NETGPU-6](netgpu.md#netgpu-6)).
6. **Small infrastructure written several times.** Atomic writers, bounded child readers, CLI launchers in Swift, flock with a deadline, pid liveness, number validators and formatters ([MACHINES-7](machines.md#machines-7), [LOGGER-8](logger.md#logger-8), [APP-B-6](app-b.md#app-b-6), [CLI-A-9](cli-a.md#cli-a-9), [VIEW-9](view.md#view-9), [NETGPU-11](netgpu.md#netgpu-11)).
7. **Module identity and import tricks.** `__main__` against `oomph`, the `*_host` globals copy, the oomph↔oomphd cycle, and lazy imports used to keep `oomph top` within its 40 MB budget ([ARCH-3](arch.md#arch-3), [ARCH-5](arch.md#arch-5), [LOGGER-4](logger.md#logger-4), [MACHINES-5](machines.md#machines-5)).
8. **Legacy paths are kept, and tests pin the wrong surface.** The opt-out UI is still pinned by most renders and goldens, the vector harness calls functions the app no longer draws with, and `--once` goes through a pipeline the live dashboard does not use ([APP-A-2](app-a.md#app-a-2), [VIEW-6](view.md#view-6), [APP-A-8](app-a.md#app-a-8), [TOP-1](top.md#top-1)).

## Suggested order of implementation

### What has to come first

| Do this | Before |
|---|---|
| [LOGGER-9](logger.md#logger-9), with its cause settled and CI asserting the install's bytecode | any start-up step can show its gain on an installed machine ([CLI-A-1](cli-a.md#cli-a-1)'s prefix is filled by the same install step, [ARCH-1](arch.md#arch-1) needs it for everything) |
| [CLI-A-1](cli-a.md#cli-a-1)'s per-runner bytecode table | LOGGER-9's prefix check, [ARCH-1](arch.md#arch-1)'s shebang and `self_argv`, [ARCH-2](arch.md#arch-2) |
| [ARCH-3](arch.md#arch-3) | [ARCH-5](arch.md#arch-5), otherwise the bound modules would read a second copy's lock waits |
| [CLI-B-5](cli-b.md#cli-b-5) part (a), the phase split, plus a decision on how stale the ledger's `state` block may get | [CLI-B-1](cli-b.md#cli-b-1)'s early exit and write-if-changed |
| [ARCH-9](arch.md#arch-9) step 1, the guard (it names `daemon/oomph` explicitly) | any new module: [CLI-A-4](cli-a.md#cli-a-4), [LOGGER-4](logger.md#logger-4), [LOGGER-8](logger.md#logger-8), [MACHINES-5](machines.md#machines-5), [NETGPU-7](netgpu.md#netgpu-7), [VIEW-1](view.md#view-1), [VIEW-7](view.md#view-7), [TOP-8](top.md#top-8) |
| [ARCH-9](arch.md#arch-9) step 2, the installers on the manifest or glob (wave 2) | [ARCH-1](arch.md#arch-1)'s launcher, and wave 4 |
| [AI-UPGRADE-1](ai-upgrade.md#ai-upgrade-1), the build-script contract test and the `app/*.swift` glob | [APP-B-1](app-b.md#app-b-1) and [ARCH-2](arch.md#arch-2) |
| [APP-A-2](app-a.md#app-a-2) (preferably; not a blocker) | [APP-B-1](app-b.md#app-b-1), so the split does not move dead code. If APP-A-2 waits for its owner decision, the split goes ahead and moves the off-path code too |
| a minimum-logger policy | [PARITY-1](parity.md#parity-1)'s deletions, and dropping [ARCH-10](arch.md#arch-10)'s full-parse fallback |
| [TESTS-3](tests.md#tests-3), the runner with per-suite timing | [TESTS-4](tests.md#tests-4) |

Also:
- [TOP-1](top.md#top-1) must keep the `multires_cols == view.multires` check that [TOP-3](top.md#top-3) relies on.
- [VIEW-7](view.md#view-7) and [APP-A-5](app-a.md#app-a-5) are the cheap first steps of [PARITY-2](parity.md#parity-2).
- [PARITY-1](parity.md#parity-1) carries [PARITY-6](parity.md#parity-6) part 2 and [NETGPU-8](netgpu.md#netgpu-8) part 2.
- [MACHINES-1](machines.md#machines-1)'s append path makes [APP-A-4](app-a.md#app-a-4) part (b) unnecessary.
- [CLI-B-1](cli-b.md#cli-b-1) removes most of [MACHINES-4](machines.md#machines-4)'s trigger.

### Wave 0: make things visible

Visibility and guards. The one behaviour change is LOGGER-9's reordered install, which restarts the logger only after the new version is staged.
- [LOGGER-9](logger.md#logger-9): show and check the install's `compileall`, and have CI assert the bytecode after its real `sudo ./install.sh`. Run `toptest --minute` on the tree `install.sh` produced. Settle why the compile fails; wave 2 rests on that answer. Reorder the logger bootout.
- [ARCH-9](arch.md#arch-9) step 1: the guard test over the 8 module lists, naming the launcher `daemon/oomph` explicitly.
- [TESTS-3](tests.md#tests-3): one suite runner with timeouts, streaming and per-suite timing.
- [AI-UPGRADE-1](ai-upgrade.md#ai-upgrade-1): the contract header and the real-script test.

### Wave 1: confirmed bugs and independent quick wins

All S.
- **Bugs:** [NETGPU-3](netgpu.md#netgpu-3) step 1, [LINUX-3](linux.md#linux-3), [PARITY-4](parity.md#parity-4) steps 1-3, [APP-B-10](app-b.md#app-b-10), [LOGGER-2](logger.md#logger-2) step 1, [PARITY-3](parity.md#parity-3) step 1, [VIEW-4](view.md#view-4) step 1, [VIEW-5](view.md#view-5), [VIEW-9](view.md#view-9) (`gfmt`), [AI-UPGRADE-2](ai-upgrade.md#ai-upgrade-2), [AI-UPGRADE-9](ai-upgrade.md#ai-upgrade-9), [AI-UPGRADE-5](ai-upgrade.md#ai-upgrade-5) steps 1-2, and [TOP-1](top.md#top-1)'s `once_machine` read window.
- **Cheap performance:** [MACHINES-2](machines.md#machines-2), [LOGGER-3](logger.md#logger-3), [LOGGER-1](logger.md#logger-1) option (a), [LOGGER-11](logger.md#logger-11) steps 1-2 (the fork budget, the registry cadence), [AI-UPGRADE-4](ai-upgrade.md#ai-upgrade-4), [TESTS-8](tests.md#tests-8), [TESTS-9](tests.md#tests-9).
- **Hygiene:** [CLI-B-7](cli-b.md#cli-b-7) (`_ids`), [ARCH-6](arch.md#arch-6) step 1 (type the 1.15 fields), [NETGPU-9](netgpu.md#netgpu-9), [VIEW-10](view.md#view-10), [TOP-9](top.md#top-9), [LINUX-4](linux.md#linux-4), [PARITY-6](parity.md#parity-6) step 1, [PARITY-8](parity.md#parity-8) step 2 (step 1 needs AI-UPGRADE-1's glob from wave 0).

### Wave 2: start-up

Follow [CLI-A-1](cli-a.md#cli-a-1)'s per-runner bytecode table throughout. In order:
1. [ARCH-9](arch.md#arch-9) step 2: the installers take the manifest or glob, naming the launcher.
2. [CLI-A-1](cli-a.md#cli-a-1): the root-owned prefix with `-S` on the command line of every installed macOS entry point. `install.sh` fills it after the final rename, and keeps the plain `__pycache__` for flagless callers.
3. [ARCH-3](arch.md#arch-3).
4. [ARCH-1](arch.md#arch-1): the launcher, with its MCP `VERSION` and watch caveats; switch the self-spawns through `self_argv`.
5. [ARCH-2](arch.md#arch-2): bytecode in the bundle, which runs with no prefix.
6. [CLI-B-10](cli-b.md#cli-b-10)'s `_sibling` loader, which tidies what the launcher leaves.

### Wave 3: hot paths

- **Ledger:** [CLI-B-5](cli-b.md#cli-b-5)(a), then [CLI-B-1](cli-b.md#cli-b-1), and [CLI-B-3](cli-b.md#cli-b-3) (a), (c) and (d); its byte-level rewrite (b) is dropped, because the writer's scrub must stay.
- **Share and mirror:** [MACHINES-4](machines.md#machines-4), [MACHINES-1](machines.md#machines-1), [MACHINES-3](machines.md#machines-3).
- **App:** [APP-A-4](app-a.md#app-a-4), [APP-A-5](app-a.md#app-a-5), [APP-B-11](app-b.md#app-b-11).
- **Dashboard:** [TOP-2](top.md#top-2) step 1, [TOP-3](top.md#top-3).
- **CI:** [TESTS-1](tests.md#tests-1) (one CI run per release), [TESTS-2](tests.md#tests-2), [TESTS-6](tests.md#tests-6), [TESTS-4](tests.md#tests-4).

### Wave 4: structure

After [ARCH-9](arch.md#arch-9) step 2 (wave 2) has switched the installers to the glob or manifest. [APP-B-1](app-b.md#app-b-1) does not wait for APP-A-2 (wave 5).
- **Python modules:** [LOGGER-4](logger.md#logger-4), [CLI-A-4](cli-a.md#cli-a-4), [ARCH-5](arch.md#arch-5) with [CLI-A-9](cli-a.md#cli-a-9), [MACHINES-5](machines.md#machines-5) step 1, [LOGGER-8](logger.md#logger-8), [LOGGER-5](logger.md#logger-5), [LOGGER-6](logger.md#logger-6), [CLI-B-6](cli-b.md#cli-b-6), [MACHINES-7](machines.md#machines-7), [VIEW-7](view.md#view-7), [TOP-1](top.md#top-1), [VIEW-1](view.md#view-1), [VIEW-3](view.md#view-3).
- **App:** [APP-B-1](app-b.md#app-b-1), [APP-B-6](app-b.md#app-b-6), [APP-B-4](app-b.md#app-b-4), [APP-B-2](app-b.md#app-b-2).
- **Tests:** [TESTS-5](tests.md#tests-5), [PARITY-5](parity.md#parity-5).
- **Smaller:** [CLI-A-7](cli-a.md#cli-a-7), [LINUX-1](linux.md#linux-1), [LINUX-5](linux.md#linux-5), [LINUX-8](linux.md#linux-8), [NETGPU-4](netgpu.md#netgpu-4), [NETGPU-6](netgpu.md#netgpu-6), [NETGPU-10](netgpu.md#netgpu-10), [NETGPU-11](netgpu.md#netgpu-11), [TOP-5](top.md#top-5), [TOP-6](top.md#top-6), [MACHINES-8](machines.md#machines-8), [MACHINES-10](machines.md#machines-10), [AI-UPGRADE-6](ai-upgrade.md#ai-upgrade-6), [AI-UPGRADE-7](ai-upgrade.md#ai-upgrade-7), [AI-UPGRADE-8](ai-upgrade.md#ai-upgrade-8), [APP-A-8](app-a.md#app-a-8), [APP-A-10](app-a.md#app-a-10), [APP-B-3](app-b.md#app-b-3), [APP-B-7](app-b.md#app-b-7), [APP-B-9](app-b.md#app-b-9), [TESTS-7](tests.md#tests-7).

### Wave 5: owner decisions and big moves

- **Retire the legacy UI:** [APP-A-2](app-a.md#app-a-2) and [VIEW-6](view.md#view-6), over two releases.
- **Python view model:** [PARITY-1](parity.md#parity-1), which needs a minimum-logger policy; [PARITY-2](parity.md#parity-2), which needs a prototype that answers a click within a frame; and [PARITY-3](parity.md#parity-3) step 2.
- **Bigger reorganisations:** [CLI-B-5](cli-b.md#cli-b-5)(b)/(c), [ARCH-6](arch.md#arch-6) steps 2-3, [ARCH-7](arch.md#arch-7), [NETGPU-7](netgpu.md#netgpu-7), [NETGPU-8](netgpu.md#netgpu-8), [MACHINES-5](machines.md#machines-5) step 2, [TOP-8](top.md#top-8) step 2, [ARCH-10](arch.md#arch-10) (decided with the minimum-logger policy), then [TOP-2](top.md#top-2) step 2 only if still needed, [APP-A-6](app-a.md#app-a-6), [APP-A-3](app-a.md#app-a-3) (after measuring), [APP-A-9](app-a.md#app-a-9), [LOGGER-10](logger.md#logger-10), [LOGGER-1](logger.md#logger-1) option (b) with [LOGGER-11](logger.md#logger-11) step 3, [LOGGER-2](logger.md#logger-2) step 3, [VIEW-8](view.md#view-8), [CLI-B-8](cli-b.md#cli-b-8).

### Decisions only the owner can make

All of them were answered on 2026-11-29; see [Owner decisions](#owner-decisions-2026-11-29).

| Decision | Findings | Answer |
|---|---|---|
| How long the app must support a logger without the `view` block (a "logger ≥ X" floor) | [PARITY-1](parity.md#parity-1), [PARITY-6](parity.md#parity-6), [NETGPU-8](netgpu.md#netgpu-8), [ARCH-10](arch.md#arch-10) | The same minor; an older logger gets a basic view with an upgrade banner |
| Whether the logger writes a slim projection of each day for the chart readers. Recommended: yes, with the full parse as fallback until the floor above | [ARCH-10](arch.md#arch-10), [TOP-2](top.md#top-2) | Yes, stronger than proposed: the day file is split into slim rows and a process file (1.16.0) |
| Whether the app's spawns use bundle bytecode and no prefix, or a per-user prefix that also covers the stdlib. Recommended: bundle bytecode first, then measure | [ARCH-2](arch.md#arch-2), [CLI-A-1](cli-a.md#cli-a-1) | Bundle bytecode, no prefix |
| Whether the Swift split waits for the legacy UI's retirement. Recommended: it does not | [APP-B-1](app-b.md#app-b-1), [APP-A-2](app-a.md#app-a-2) | Moot: the legacy UI is deleted in 1.16.0 and the split follows it |
| Whether to retire `resourcesUI`/`machinesUI` off, and reopen the closed list of golden frames | [APP-A-2](app-a.md#app-a-2), [VIEW-6](view.md#view-6) | Delete outright in 1.16.0, and rebuild the goldens |
| How stale the ledger's `state` block may be when nothing is reserved, and which readers must prefer the current sample | [CLI-B-1](cli-b.md#cli-b-1) | `state` leaves the ledger; its figures live in `current.json` |
| The start-up layout: one root-owned pycache prefix (`/usr/local/libexec/oomph_pyc`) on the command line, with `-S`, no prefix set inside `oomph.py`, and no per-user cache. Recommended as written in CLI-A-1 | [CLI-A-1](cli-a.md#cli-a-1), [LOGGER-9](logger.md#logger-9), [ARCH-1](arch.md#arch-1) | As recommended |
| Whether `oomph top` may write a per-user cache (moot for local days if the logger writes the slim projection) | [TOP-2](top.md#top-2) | Moot (the day split) |
| Whether `watch_also`/`watch_names` charge memory, cores and disk too | [CLI-B-6](cli-b.md#cli-b-6) | Neither: both fields are removed |
| Whether `limit_stall` gets a logger event, or the Swift case and the AI tool docs' mentions go | [PARITY-4](parity.md#parity-4) | They go |
| Whether unknown CLI flags may become errors, given that the app may call an older installed CLI | [CLI-A-7](cli-a.md#cli-a-7) | Yes; the app calls only a CLI of its own minor |

## Measured

Unless noted, measurements were taken on macOS 27.2 with `/usr/bin/python3` 3.9.6, under `oomph run --reserve 2G`, in scratch copies with temporary `OOMPH_LEDGER_DIR`/`OOMPH_STATE_DIR`. "Verifier" marks a re-measurement by the checking pass; "reviewer" marks the original pass's figures. "Review revision" marks figures taken while checking the critique: `/usr/bin/python3` 3.9.6 on the same Mac, at user level and in scratch copies, and not under `oomph run`. The savings overlap: do not add rows together.

| Subject | Result | Who / notes |
|---|---|---|
| `hook` start-up, median of 7: script / + stdlib prefix (set in the file) / stub with bytecode / stub + prefix | 163 / 97 / 126 / 56 ms | verifier, CLI-A-1 |
| Bare interpreter, median of 21: `-I` / `-I -S` / `-I` + warm prefix / both | 27.8 / 18.6 / 16.2 / 14.4 ms | review revision, CLI-A-1 |
| `oomph_view` import, self time: warm `__pycache__`, no prefix / the same with a prefix set / prefix compiled before a rename / at the final path | 0.96 / 28.0 / 28.2 / 0.75 ms | review revision, CLI-A-1 |
| `version` start-up, same columns | 142 / 74 / 87 / 31 ms | verifier, CLI-A-1 |
| `compile(oomph.py)` | 46-48 ms (3.9); 56 ms (3.14) | several |
| `import oomph`: installed 1.15.7 (no bytecode) / compiled copy | 46.8 / 3.3 ms self | verifier, LOGGER-2 |
| Installed versions with a `__pycache__` | 0 of 14 | four verifiers independently |
| `check --json`; `_ledger-refresh`, script / imported | 184 / 137 ms; 132 / 91 ms wall, about 39 ms CPU per sample | reviewer, compiled copies, ARCH-1 |
| MCP server footprint, script / imported (scratch copy); the live servers today | 52 / 19 MB; 33-45 MB phys_footprint, so 14-26 MB saved | reviewer, ARCH-1 |
| `oomph.py version`, script / imported | 0.12 s, 55.7 MB / 0.08 s, 21 MB | verifier, ARCH-1 |
| Hook body in-process (cProfile) | 27 ms: backend import 10, scans about 6+2, `secrets` import 3 | verifier, CLI-B-1 |
| History append, synthetic 4.8 MB log | about 0.25-0.3 s per append, about 25 µs per record | reviewer, not re-run, CLI-B-3 |
| The real history log | 842 records, 314 KB over 7.1 days: about 1,700 records and 40 ms per append at 14 days | review revision, `stat` and a count, CLI-B-3 |
| `Server.marks()` / `newest()` on a 4,000-row real-sample day | 61.4 / 59.2 ms per call | verifier, MACHINES-2 |
| One `samples` page (30-minute window) | 1.18 s for 83 rows; 81 % in `loads_untrusted` | verifier, MACHINES-3 |
| Mirror `merge_day` per tick (2,600 rows) | 21 ms; 63 ms at 8,640 rows (Python 3.14) | reviewer, MACHINES-1 |
| `away_state` per sample (unprivileged) | 62.6 ms of a 142-150 ms sample; 7 forks per sample | verifier, LOGGER-1 |
| One `log show` jetsam poll | 1.46 s, 3.43 G instructions, 32 MB | verifier, LOGGER-3 |
| GPU registry read (`ioreg … IOAccelerator`), per Mac sample | 175 KB; 19.9 ms to run, 5.2 ms to parse | review revision, user level, LOGGER-11 |
| Ledger child payload, with / without `path` | 116,779 / 62,561 B | reviewer, LOGGER-2 |
| `oomph top` reading one real day (2,938 lines, 22.5 MB) | 196-221 ms, about 160 ms of it `json.loads` | reviewer and verifier, TOP-2 |
| The same day, full lines / `slim_sample` lines | 7,660 / 815 B per line; `json.loads` 190 / 23 ms | review revision, ARCH-10 |
| A mirror's day (two machines) | 717 and 879 B per line; 20 ms for 2,867 lines | review revision, ARCH-10 |
| `multires_cols`, 14 days, memory only / with resources | 12 / 100 ms | verifier, synthetic, TOP-3 |
| `columns()` per frame, all resources at 200x60 / default layout | 4-5 calls, 7.6-9.3 ms / 0 calls | verifier, VIEW-3 |
| `oomph_sync` import into `oomph top` | +8.3 ms, +2.3 MB max RSS | verifier, bytecode warm, MACHINES-5 |
| `import oomph, oomph_view` as the app would run it | 0.15 s, 20.6 MB | verifier, PARITY-2 |
| `upgrade log`, per-commit / batched describe | 0.75 / 0.01 s | reviewer, AI-UPGRADE-4 |
| AI `Logs` max RSS, 24 h report then 8 tool calls | 154 → 250 MB | reviewer, not re-run, AI-UPGRADE-8 |
| Swift decode of a 2,880-line day, two decodes / one | 44.7 / 33.6 ms (slim lines); 160.7 / 105.4 ms (4 KB lines) | reviewer, not re-run, APP-A-4 |
| CI macOS job; self-test; `toptest` | 1,596 s; 615 s; 187 s | GitHub run 46215582565, TESTS-2 |
| `topfixture.py`, as is / with cached `T` | 12.0 / 7.4 s, frames identical | reviewer, TESTS-8 |
| `ledgercompat.py`: compile of tagged releases / total | 3.8 / 5.8 s | reviewer, TESTS-9 |
| Three pty tests, fixed waits / settle waits | 25.7 / 16.9 s | verifier prototype, TESTS-6 |

## Review notes

An adversarial critique of this set raised 12 required changes. Each was checked against the code at `6911615`, and the figures it depends on were re-measured where possible. None was rejected outright. Three were rejected in part (items 1, 10 and 11, marked *Rejected in part*). Item 2's mechanism was superseded by item 4's. Item 9's PARITY-6 part needed no change, because the text was already scoped.

| # | Critique | Outcome |
|---|---|---|
| 1 | One bytecode layout for every runner | **Applied.** [CLI-A-1](cli-a.md#cli-a-1) now carries a per-runner table, and LOGGER-9, ARCH-1, ARCH-2 and [architecture.md](architecture.md) §2 follow it. The prefix moved to the command line. `install.sh` compiles it after the final rename, outside the version folder, so `same()` is unaffected. ARCH-2 is limited to the bundle, which runs with no prefix. The critic's figures were reproduced: 0.96 against 28.0 ms, and 28.2 against 0.75 ms. *Rejected in part:* that LOGGER-9's `__pycache__` check, `linux/install.sh:127` and `toptest`'s `compileall` become dead. They do only for runs with a prefix; under the table they serve the flagless callers, Linux and the tests. |
| 2 | Set the prefix only in entry points | **Superseded by item 4.** Nothing in `oomph.py` sets a prefix any more, which meets the goal (no import-time state change, no growth from `ledgercompat`, no overridden `-B`) more strongly. The "112 loads" were not counted; TESTS-9's 53 tags loaded twice, about 106, is used instead. |
| 3 | Settle LOGGER-9's compile in wave 0; fix the CI test that hides it | **Applied.** CI asserts the bytecode after `sudo ./install.sh`, `toptest --minute` measures the real install, and the settle hint is recorded. Wave 0's "no behaviour changes" now names the bootout reorder. The cited lines are `toptest.py:2355-2362` and `2677-2688`, not 3 and 14. |
| 4 | The interpreter's own start-up modules; `-S` | **Applied, folded into CLI-A-1** as its mechanism rather than a new finding. Re-measured: 27.8 / 18.6 / 16.2 / 14.4 ms. Tested in this pass: macOS passes every shebang argument. `version`, `hook`, `check`, `reservations`, `status`, `ps` and MCP `initialize` ran under `-I -S`. Linux keeps no prefix. That its distributions ship stdlib bytecode is inferred, not tested. |
| 5 | CLI-B-3(b) breaks the 1.8.1 reader | **Applied.** Confirmed in `v1.8.1:daemon/oomph.py:1483-1497` and in the permissions (`drwxrwxrwx`, 0666). (b) is dropped rather than reworked. The critic's `(ino, size)` variant needs a tamper-proof place for its stamp, which the world-writable folder lacks, and a forged stamp would keep a planted line for good. At about 40 ms per append, it does not pay. A `ledgercompat` case now pins the scrub. |
| 6 | Re-rank against real data | **Applied.** The real log: 842 records, 314 KB, 7.1 days. CLI-B-3 is now medium and #15. CLI-B-1 is high. LOGGER-1 (#4) and LOGGER-3 (#5) joined the top list. NETGPU-3 is #13. PARITY-4 is #14, with the AI tool docs in its decision 5 (no emitter of `limit_stall`, confirmed). The MCP saving is 14-26 MB. By the same rule, MACHINES-1 was raised to high. Not re-rated in this pass: LOGGER-2, MACHINES-4, APP-B-11 and TOP-3, whose per-tick share is small or unmeasured. |
| 7 | The rest of the sample's forks | **Applied as [LOGGER-11](logger.md#logger-11)** (new, not separately verified). The GPU registry was measured: 175 KB, 19.9 + 5.2 ms. `vm_stat` and `route` measure about 1.8 ms each, so they are minor parts of it. The seventh child, `nice`, is `nettop`. |
| 8 | APP-B-1 depends on wave-5 APP-A-2 | **Applied.** The hard dependency was dropped; the off-path code moves too if APP-A-2 has not landed. Effort is now L. The order is an owner decision, with a recommendation. |
| 9 | Schedule ARCH-9 step 2; the guard and the launcher | **Applied.** Step 2 is now wave 2, before ARCH-1, and the wave-0 guard names `daemon/oomph`. PARITY-6's dependency was already scoped ("for the M step"). Its wording is clarified; the `depends_on` list cannot carry a scope, so no schema change was made. |
| 10 | Raise TOP-2 step 3 to a cross-cutting finding | **Applied as [ARCH-10](arch.md#arch-10)** (new, plausible, not separately verified). Measured: slim lines are 815 B against 7,660 B, and parse in 23 against 190 ms per day. *Rejected in part:* "five readers keep about 15 numbers". The report and AI `Logs` also read process lists, so only their chart parts gain, and mirror days already hold slim rows (717-879 B per line, measured), so the sidecar is for local days. It reuses `slim_sample`, not a new key list, to avoid a fifth schema. |
| 11 | PARITY-1: the `view` block in the sample tables | **Applied.** The open question is settled: `selftest.py:1464` classifies `current.json`'s keys too. `view` is registered as `drop`. *Rejected in part:* an entry in ARCH-6's typing guard, which applies only if `view` joins a `FULL_*` block; both docs now say so. |
| 12 | Small fixes | **Applied.** TESTS-1 moved to wave 3's CI line. The PARITY-4 row and its bug line say that only the oom_kill half is live. CLI-B-3's settle step was replaced by the measured figures. |
