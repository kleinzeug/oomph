# CLI, ledger, MCP, hook (first half)

Scope: lines 1-4500 of `daemon/oomph.py`, which cover:
- paths and version
- reading the logs, and what a sample may send over the wire
- the report fold and the whole HTML report (about 1,300 lines)
- the text commands (status, report, incidents, the Linux alert hooks)
- the agent verdict, check, capsule and session
- resources, ps and volumes
- the ledger basics (cores, disk pools, `read_bounded`, `loads_untrusted`, config)

Part of the [refactor review](README.md).

The code is careful and well commented, and the safety primitives (`read_bounded`, `loads_untrusted`, `read_config`) are good single sources of truth. The problems are in how the code is packaged and started on the hot paths, not in the logic.

Every `oomph`, hook and MCP call runs the 8.9k-line `oomph.py` as `__main__`. On this Mac, `/usr/bin/python3 -I` also has no pycache prefix and writes no bytecode, so the interpreter's start-up modules and the stdlib it imports are compiled from source on every run too. Fixing the stdlib half ([CLI-A-1](#cli-a-1)) is the larger win: a root-owned prefix passed on the command line of every installed macOS entry point. Its table of where bytecode lives for each runner is the reference for all four start-up steps. The launcher ([ARCH-1](arch.md#arch-1)) is the next step.

The second lever is the hook doing work it does not need. That is merged into [CLI-B-1](cli-b.md#cli-b-1).

The rest is structure:
- moving the report out of `oomph.py` ([CLI-A-4](#cli-a-4))
- two argument-parsing styles, one of which crashes on a missing value ([CLI-A-7](#cli-a-7))
- overlapping number validators ([CLI-A-9](#cli-a-9))

**Method.** A few early timing runs ran the installed CLI against the live ledger without `OOMPH_*` overrides. That is exactly what any session's hook does after each Bash command, so nothing changed beyond a normal hook run. Every A/B figure here comes from a private scratch copy with a temporary `OOMPH_LEDGER_DIR` and `OOMPH_STATE_DIR`, on `/usr/bin/python3` 3.9.6, under `oomph run --reserve 2G`.

<a id="cli-a-1"></a>
## CLI-A-1 · Start-up step 2: a root-owned pycache prefix on the command line of every installed macOS entry point, so the interpreter's own start-up and the stdlib come from bytecode

- **Kind:** performance
- **Impact:** high
- **Effort:** M (it touches the shebang stamp, two plists, the self-spawns and `install.sh`; revised from S)
- **Confidence:** confirmed for the cost and for the prefix's lookup rules (the verifier's figures, re-measured in the review revision). The per-runner layout below was revised after review and is not built yet. Settle it with one `sudo ./install.sh` on CI, then check `-X importtime` of `hook`, of the `nobody` ledger child and of `oomph top` for any `oomph*` or stdlib module compiled from source.
- **Files:** `daemon/oomph.py:1`, `daemon/oomph.py:81`, `daemon/oomph.py:7076`, `daemon/oomph.py:8848-8858`, `daemon/local.oomph.daemon.plist:9-12`, `daemon/oomph_net.py:2534`, `install.sh:61-62`, `install.sh:114-143`, `install.sh:166-169`, `uninstall.sh:41`, `linux/install.sh:127`, `tools/toptest.py:2677-2688`
- **Depends on:** LOGGER-9 (the install's compile must work, and its failure must be visible)
- **See also:** ARCH-1 (step 3, the launcher), ARCH-2 (step 4, the app bundle, which runs with no prefix), ARCH-9 (step 2 switches the installers first)

**Problem.** On this Mac, Apple's `/usr/bin/python3` 3.9.6 run with `-I` has `sys.pycache_prefix=None` and `dont_write_bytecode=1`, and its stdlib folder has no `__pycache__`. So `datetime`, `json`, `re`/`sre_*`, `subprocess`, `threading`, `html`, `gzip`, `ctypes` and the rest are compiled from source on every `-I` run. So are the modules the interpreter loads before line 1 of any script: `site`, `os`, `codecs`, `encodings` and `_collections_abc`. Without `-I`, the same interpreter reads them from `~/Library/Caches/com.apple.python`.

The cost hits every `oomph check`, every PostToolUse hook, every MCP start, every `_ledger-refresh` child the root logger spawns, and the logger itself. It is larger than the cost of compiling `oomph.py` itself (about 66 ms against about 37-40 ms for the hook).

The `top` re-exec at 8848-8858 and `_importable`'s docstring both assume bytecode that `install.sh` made. That bytecode does not exist on this Mac, so `oomph top` also compiles on import today.

Three properties of `sys.pycache_prefix` decide the design:
- **Once a prefix is set, Python looks only there.** It never falls back to `__pycache__`.
- **The prefix tree mirrors the absolute source path.** Bytecode compiled at one path is a miss after a rename or a move.
- **A prefix set at run time reaches only later imports.** It cannot reach the start-up modules above, nor a module imported before the assignment.

**Proposal.** Pass the prefix on the command line, never set it inside `oomph.py`. The prefix is a fixed, root-owned folder, `$PYC` = `/usr/local/libexec/oomph_pyc`. The name stays outside the `oomph-*` pattern that the pruning loop (`install.sh:166`) and `uninstall.sh:41` use. The flags are `-I -S -X pycache_prefix=$PYC`. `-S` skips `site`, which a stdlib-only program does not need; a smoke run of `version`, `hook`, `check --json`, `reservations`, `status`, `ps` and MCP `initialize` with `-I -S` behaved the same. Run the suites once with `-S` before shipping it.

Children learn the flags from their parent. One helper, `PY_FLAGS`, passes on the parent's own: `-S` when `sys.flags.no_site` is set, and `-X pycache_prefix=<sys.pycache_prefix>` when a prefix is set. It never derives a path of its own. So every row below holds by inheritance:
- an installed parent passes `$PYC` on
- the bundle, a checkout and the tests have no prefix, so they pass nothing
- a roottest install into `$PFX` passes `$PFX$PYC`

No child runs with more privilege than the process that chose its flags. The root logger's flags come from its plist, and `sudo`'s from the root-owned shebang. The `nobody` child runs with less privilege.

Where bytecode lives, per runner:

| Runner | How it is started | Where its bytecode is read | Who writes it |
|---|---|---|---|
| user CLI, hook, MCP (macOS install) | `/usr/local/bin/oomph`, whose shebang `install.sh` stamps as `#!/usr/bin/python3 -I -S -X pycache_prefix=$PYC` (macOS passes every shebang argument, tested) | `$PYC`: stdlib, start-up modules and oomph modules, at their realpath. `oomph.py` itself compiles as a script until [ARCH-1](arch.md#arch-1) | `install.sh`, as root |
| `sudo oomph …` | the same shebang | `$PYC` | `install.sh`; root also writes its own misses there (root-owned, so acceptable) |
| the `nobody` ledger child | `LedgerWorker`'s argv (`oomph.py:7076`) gains `PY_FLAGS` (below) | `$PYC`, read only | `install.sh` |
| the logger itself | the plist's `ProgramArguments` (`local.oomph.daemon.plist:9-12`) gain the flags | `$PYC` | `install.sh` |
| the `oomph top` execv | its argv (8848-8858) gains `PY_FLAGS`; today it passes only `-I`/`-B` | `$PYC` | `install.sh` |
| the other self-spawns: `_ledger-call` for root callers (6121), the MCP self-check and hand-over (8150, 8178), `oomph_sync` (1944, 1967, 2549), `oomph_net` (2262, 2412), `oomph_top` (2058) | their own `[PY, "-I", "-B", …]` lists, unchanged until [ARCH-1](arch.md#arch-1)'s `self_argv` adds `PY_FLAGS` | until then, `__pycache__` beside the modules; the stdlib compiles from source, as today | `install.sh`'s plain `compileall` |
| the share server | its plist (`oomph_net.py:2534`) gains the flags on the next `share reload` | `$PYC` | `install.sh` |
| callers that name `oomph.py` with no flag (old app builds, old share plists until reload, hand-written registrations) | as today | `$LIB/oomph-<ver>/__pycache__`, which `install.sh` keeps filling ([LOGGER-9](logger.md#logger-9)); the stdlib still compiles from source | `install.sh`'s plain `compileall` |
| the app bundle: engine, `_link`, reports, AI, upgrade | `Resources/oomph.py` with `-I -B`, no flag | the bundle's own `__pycache__` ([ARCH-2](arch.md#arch-2)). It is relative, so it survives the in-app upgrade, which builds into a staging folder and then moves the bundle. The stdlib still compiles on every start (about 66 ms of an import set the size of the hook's) | `build-app.sh` |
| Linux, system and per-user installs | the shebang carries one argument (`-I`), so no flag; `-S` may go on self-spawn argv | `__pycache__` beside the modules (`linux/install.sh:127`), and the distribution's own stdlib `__pycache__` (inferred: the missing stdlib bytecode is a property of Apple's Python; confirm on CI's Linux images) | `linux/install.sh` |
| dev checkout, `selftest`, `ledgercompat`, `toptest`, the bundle's build | `python3 -I …` with no flag | unchanged: no prefix | — |

`install.sh`, in this order:
1. Stage in `$NEW`, stamp `VERSION`/`COMMIT` and the shebang, then run the plain `compileall` into `$NEW/__pycache__` for the flagless callers. It is relative, so it survives the `mv`. `same()`'s `diff -r -x __pycache__` stays correct, because `$PYC` lives outside the version folder.
2. Decide the final folder: `same()` keeps an existing one, or `mv` gives the new one its name (114-143).
3. Only then, under `umask 022`, compile at the final realpath: `python3 -I -S -X pycache_prefix=$PYC -m compileall -q "$LIBEXEC/$NAME"`. Do this also when `same()` kept an old folder. Compiling in `$NEW` before the rename would miss on every lookup.
4. Compile the stdlib tree too, with the same prefix (`compileall` over `os.path.dirname(os.__file__)`, excluding `test`, `idlelib`, `tkinter`, `turtledemo`, `lib2to3` and `ensurepip`). Listing only what the shipped modules import at their top would miss imports inside functions, such as `secrets` in `_replace` on every hook, and the `html`/`gzip`/`heapq` that [CLI-B-1](cli-b.md#cli-b-1) step 6 moves into functions. Users cannot write `$PYC`, so a missed module would compile on every call. On this Mac the tree is 540 files and 7.9 MB of bytecode. Skip it when the stdlib's realpath and Python version match the last fill.
5. When the pruning loop deletes a version, delete its subtree in `$PYC` too. `uninstall.sh` removes `$PYC`.

Nothing in `oomph.py` sets `sys.pycache_prefix` or clears `sys.dont_write_bytecode`. That keeps `import oomph` (from `selftest`, `ledgercompat`, or [PARITY-2](parity.md#parity-2)'s in-app import) free of global import-state changes, and it never overrides an explicit `-B`.

**Dropped.**
- The original's claim that `-B` in the app and the self-spawns is why there is no bytecode. `-B` only stops writing; reading still works. The app has none because `build-app.sh` copies only `.py` files ([ARCH-2](arch.md#arch-2)).
- *A prefix set at the top of `oomph.py` (line 81).* It cannot reach the start-up modules. Under ARCH-1's launcher, `import oomph` would run before it, so `oomph.pyc` would have to sit in `__pycache__` while every other module sat in the prefix. Set at import time, it would also change global import state for every importer and clear `dont_write_bytecode`. `ledgercompat` loads each tagged `oomph.py` from a fresh `mkdtemp` path in-process (`tools/ledgercompat.py:71`, `98`), about 106 loads per run (53 tags twice, [TESTS-9](tests.md#tests-9)). Each would leave a pyc of about 400 KB under a new path in the user's cache, never evicted.
- *A self-filling per-user cache derived from the password database.* It existed only to serve that in-file prefix. Apple's `-I` sets `sys.flags.dont_write_bytecode=1` even without `-B`, so an explicit `-B` could not be told apart and would be overridden.
- *`$NEW/.pyc` inside the version folder.* It is keyed to the staging path, and `same()` does not exclude it, so every install would create a new folder.

**Risk, compatibility, migration.** Security rests on the path. `$PYC` sits under `/usr/local/libexec`, which `install.sh` already forces to root, mode 755, so nobody but root can plant bytecode there. A command-line prefix has no `lstat` owner check, so `install.sh` must create `$PYC` as root:wheel 755, and `doctor` should flag any other owner or mode. With `-X pycache_prefix` and no `-B`, Python writes its misses. As root, that writes into root's folder, which is acceptable. As a user, the write fails silently.

After an Xcode or CLT update, the stdlib entries go stale. Python then recompiles silently: correct, only slower, until root's next run or the next install. `doctor` can flag it.

Old callers keep working through `__pycache__`. A roottest install into `$PFX` leaves the stamped shebang pointing at the real `$PYC`, which is harmless (a miss) but must not be created by a test run as root. Stamp `$PFX$PYC` there. No format change.

**Evidence.** Verifier, scratch copy under `oomph run`, temporary `OOMPH_*` folders, a fresh copy of the live `current.json`, median of 7 runs. In this run, "prefix" means the prefix set in the file, which misses the start-up modules, so the command-line prefix can only do better:

| Command | Script | Script + prefix | Stub, bytecode for `oomph` | Stub + prefix |
|---|---|---|---|---|
| `hook` | 163 ms | 97 ms | 126 ms | 56 ms |
| `version` | 142 ms | 74 ms | 87 ms | 31 ms |

- **The interpreter alone** (review revision, `/usr/bin/python3` 3.9.6, median of 21 runs): `-I -c pass` takes 27.8 ms, `-I -S` 18.6 ms, `-I -X pycache_prefix=<warm>` 16.2 ms, and both 14.4 ms.
- **A prefix ignores `__pycache__`** (review revision, `-X importtime`): `oomph_view` from a warm `__pycache__` with no prefix shows 0.96 ms self. With a prefix set and the same `__pycache__`, it shows 28.0 ms.
- **The prefix is keyed by path.** Compiled into the prefix in a staging folder and then renamed, it shows 28.2 ms (a miss). Recompiled at the final path, 0.75 ms.
- `/usr/bin/python3 -I -c 'import datetime, json, re, subprocess, threading, html, gzip, heapq'` takes 0.08 s. Without `-I` it takes 0.03 s; with `-I -X pycache_prefix=~/Library/Caches/com.apple.python`, 0.03 s.
- A `source_to_code` trace of the hook shows the stdlib modules compiled from source.

<a id="cli-a-4"></a>
## CLI-A-4 · Move the report (summary fold, HTML, CSS, JS) out of `oomph.py` into `oomph_report.py`, and the Linux alert hooks into a Linux module

- **Kind:** architecture
- **Impact:** medium
- **Effort:** M
- **Confidence:** confirmed. Structural benefit; the performance gain is small (a few ms of compile today, about 1 ms of unmarshalling once bytecode exists).
- **Files:** `daemon/oomph.py:478-650`, `daemon/oomph.py:652-967`, `daemon/oomph.py:968-1973`, `daemon/oomph.py:2248-2350`, `daemon/oomph.py:2415-2690`, `daemon/oomph.py:2691-2780`, `tools/ledgercompat.py:842`, `tools/ledgercompat.py:1012-1014`, `tools/linuxvectors.py:332`
- **See also:** ARCH-7 (this is its cut 2), ARCH-9 (manifest first), ARCH-6 (where the wire projection goes)

**Problem.** `oomph.py` mixes the hot agent paths with about 1,300 lines of report rendering: `_Summary`, `_Risers`, `_View`, `_svg_chart`, `render_html`, `incident_html`, a 5 KB CSS string (969) and a 14 KB `REPORT_JS` string (1686). Their users are `oomphd` (incidents), `oomph_ai`, `oomph_remote` and the report, html and incident commands. The report block reads one global, `CLOCK_S`. The Linux alert-hook runner (about 275 lines) runs only on Linux. Every hook, check, MCP server and ledger child compiles or unmarshals all of it, and it makes an 8.9k-line file harder to work in.

**Proposal.**
1. Create `oomph_report.py` holding `summarize`, `_Summary`, `_Risers`, the HTML code, CSS, `REPORT_JS`, `report_views`, `_report_dir`, `_report_write`, `_open_report`, `cmd_report` and `cmd_html`. `oomph.py` keeps lazy re-export shims (`def summarize(*a): return _report().summarize(*a)`, and the same for `render_html`, `incident_html`, `collapse_pressure_events` and `resource_summary_lines`). External callers (`oomphd.py:1329`, `1438`, `1441`; `oomph_ai.py:100`, `1099`; `oomph_remote.py:624`, `664`) can move at leisure.
2. These helpers inside 652-1973 are shared and stay in `oomph.py`, or `oomph_top`, `oomph_traffic` and `oomph_gpu` would pull in the report module: `available_gb` (14 uses, bare in `oomph_gpu:692` and `oomph_traffic:1453/1493`), `disk_pools_of`, `_fin` (`oomph_remote` 6×), `calm_event` (`oomph_top.py:573`), `cpu_busy` and `gpu_reading`.
3. Leave the wire projection (`SAMPLE_KEYS`, `SLIM_BLOCKS`, `FULL_*`, `slim_sample`, `full_sample`, `_fields`) in `oomph.py`, or give it a small `oomph_wire.py` (it pairs with [ARCH-6](arch.md#arch-6)). Do not move it into `oomph_net`, because `oomph_traffic.py:1429` calls `full_sample`, and `oomph_sync` uses `oomph._fields`, `FULL_LISTS` and `SLIM_STR`.
4. Move the alert hooks (`alert_dir` through `cmd_alert`) to `oomph_linux` or a small `oomph_alert.py`.

**Dropped.** The original's move of the wire projection into `oomph_net`.

**Risk, compatibility, migration.** `tools/ledgercompat.py` probes `m.summarize`, `m.slim_sample`, `m.full_sample` and `m.capsule` by name on older tags and on this checkout, and `tools/linuxvectors.py:332` uses `oomph._View`; the shims keep both working. The installers' file lists gain a file ([ARCH-9](arch.md#arch-9)). A missing file would break reports only, not check or the hook. No data format changes. Migration: shims first, then move the callers, and drop the shims only once `ledgercompat` no longer needs the names on HEAD.

**Evidence.** `compile()` on `/usr/bin/python3` 3.9.6:
- all of `oomph.py`: 39.4 ms and 412 KB of marshalled code
- lines 652-1973: 5.3 ms and 74 KB
- lines 2415-2690: 1.1 ms and 12 KB

<a id="cli-a-7"></a>
## CLI-A-7 · Two argument-parsing styles: the ad-hoc `args[args.index(x) + 1]` crashes on a missing value and ignores unknown flags

- **Kind:** code-quality
- **Impact:** low
- **Effort:** S
- **Confidence:** confirmed. `oomph wait --timeout` and `oomph report --last` end in `IndexError` tracebacks.
- **Files:** `daemon/oomph.py:1986-2001`, `daemon/oomph.py:2389-2392`, `daemon/oomph.py:2765-2770`, `daemon/oomph.py:3223-3240`, `daemon/oomph.py:3276-3280`, `daemon/oomph.py:7223-7254`, `app/oomph.swift:8098`

**Problem.** `ps`, `resources`, `volumes`, `reserve`, `run`, `amend` and `release` parse with `_strict` (7232), which refuses unknown options and reports a missing value. `status`, `report`, `html`, `incidents`, `incident`, `session`, `wait` and `check` use `"--x" in args` and `args[args.index("--x") + 1]` instead.

Unguarded sites raise `IndexError` with a traceback on a trailing option: `window()`'s `--last`, `--since` and `--until` (1986-2001), `-o` (2769), `--pid` (3236), `--timeout` (3277) and `--free` (3278). The other `args.index` hits (7224, 7545, 7549, 8191) are guarded.

A misspelled flag is silently ignored. `check --jsno` gives the human output with exit 0, which is a quiet failure for an agent-facing CLI whose exit codes are a contract.

**Proposal.**
1. Move `_strict`, `_opt` and `UsageError` up to the CLI helpers (near `window`, 1986).
2. Have every `cmd_*` parse with `_strict(args, takes=(...), flags=(...), npos=...)` and print its usage line with exit 2 on `UsageError`, as `cmd_ps` does (3520-3526).
3. Make `window()` take the opts dict. It is also called from `oomph_remote` and `oomph_ai` with their own flags, so each caller passes its full flag set.
4. Keep the hook lenient: Claude Code calls it with no arguments, so `_strict(args, flags=())` is fine.

**Risk, compatibility, migration.** An unknown flag that was silently ignored now exits 2. The app may call the installed CLI (`installedCLI`, `app/oomph.swift:8098`), which can be older than the app. A newer app passing a flag an older CLI does not know is ignored today and would then fail. So the app's callers must stay within the flags every supported CLI knows. Release-note the change. The hook and MCP are unaffected.

**Evidence.** Against the scratch copy: `oomph wait --timeout` ends with `IndexError: list index out of range` at `timeout = parse_dur(args[args.index("--timeout") + 1])`. `grep -c '" in args\|" in rest'` counts 20 membership tests.

<a id="cli-a-9"></a>
## CLI-A-9 · Number validators with overlapping meanings (`_fin`, `_n`, `_num`, `_int`, `_t`, `_pid`), and the same names with other meanings in other modules

- **Kind:** code-quality
- **Impact:** low
- **Effort:** S
- **Confidence:** confirmed
- **Files:** `daemon/oomph.py:702-703`, `daemon/oomph.py:719-720`, `daemon/oomph.py:3310-3316`, `daemon/oomph.py:4491-4501`, `daemon/oomph.py:4552-4553`, `daemon/oomph_view.py:1281`, `daemon/oomph_top.py:94`, `daemon/oomph_linux.py:1504`, `daemon/oomph_ai.py:56`, `daemon/oomph_remote.py:345`
- **See also:** ARCH-5 (do the renames in the same pass), VIEW-9 (the view's own validators), NETGPU-11 (formatters)

**Problem.** Three spellings of "a finite non-bool number" coexist in `oomph.py`:
- `_fin(x)` returns a bool (22 uses)
- `_n(x)` returns x or None (17)
- `_num(x, lo, hi)` returns a bool with a range (121)

Beside them sit `_int`, `_t` and `_pid`. Elsewhere the same names mean other things: `oomph_view` defines its own `_n`, `oomph_top` a `_num(x, default)` that returns a default (a different contract under the same name), and `oomph_linux` a `_num_or_none`. Small helpers are defined again too: `_hm` in `oomph.py:702`, `oomph_ai.py:56` and `oomph_remote.py:345`, and `_gb` in three modules with different signatures.

**Proposal.** Keep one family in `oomph.py`: `_num(x, lo=-1e15, hi=1e15)` (bool) and `num_or_none(x, lo, hi)` (value or None), with `_t`, `_pid` and `_int` defined in terms of them. Replace `_fin` with `_num` and `_n` with `num_or_none`. Rename `oomph_top`'s `_num(x, default)` to `num_or(x, default)`. Share `_hm` from `oomph`. No aliases are needed for the bound modules, because no bare `_n(` appears in `oomph_traffic` or `oomph_gpu`. This is a cosmetic rename: do it alongside [ARCH-5](arch.md#arch-5)'s qualification pass, not as a stand-alone item.

**Risk, compatibility, migration.** Pure renames. Range semantics are preserved per site: `_fin` has no range and `_num` defaults to ±1e15, which matters only for values the code treats as invalid anyway.

**Evidence.** 719: `def _fin(x): return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)`. 3310: `_n` has the same test and returns x or None. 4491: `_num` has the same test plus `lo <= x <= hi`.

## Merged into other findings

| Id | Title | Verdict | Now part of |
|---|---|---|---|
| CLI-A-2 | One module identity: oomph loads twice as __main__ and as oomph; oomph_traffic and oomph_gpu copy its globals at import | confirmed | [ARCH-3](arch.md#arch-3) (duplicate copy), [ARCH-5](arch.md#arch-5) (globals copy) |
| CLI-A-3 | The hook (and check) scan the process table twice, import the backend, and rewrite ledger.json under the exclusive lock on every Bash call; the rewrite defeats the logger's skip | confirmed | [CLI-B-1](cli-b.md#cli-b-1) |
| CLI-A-5 | The CLI imports the logger daemon (oomphd) for measuring helpers, including its private names: a cycle between oomph and oomphd | confirmed | [LOGGER-4](logger.md#logger-4) |
| CLI-A-6 | About a dozen hand-written atomic or secure file writers with differing guarantees: one helper | confirmed | [MACHINES-7](machines.md#machines-7) |
| CLI-A-8 | Capsule and verdict thresholds are computed in both Python and Swift: have the logger write the capsule into current.json so the app reads it | confirmed | [PARITY-1](parity.md#parity-1) |
