# Logger and macOS sampling

Scope: `daemon/oomphd.py` (1,935 lines), the macOS backend `daemon/oomph_darwin.py`, the IOReport helper, and the macOS installer. Part of the [refactor review](README.md).

`oomphd.py` holds `Meter`, `FullSpeed`, `Volumes` and `LedgerWorker`, then a 990-line `Daemon` class with about 61 state attributes. The algorithms are careful and well documented. The cost and complexity come from how the pieces are put together, not from what they compute.

Measured unprivileged on this Mac, one sample takes about 140-200 ms of wall time and forks 7 children. Three sources dominate:
- `away_state` is about 63 ms of that, and 3 of the children ([LOGGER-1](#logger-1)). The GPU registry read is about 25 ms more, and with `vm_stat`, `route` and `nettop` it makes the other 4 children ([LOGGER-11](#logger-11)).
- While anything is reserved, each sample also starts a ledger child of at least 133 ms. About 46 ms of it is the recompile of `oomph.py` ([ARCH-1](arch.md#arch-1)), and on Linux the child is fed a process table without the key it needs ([LOGGER-2](#logger-2)).
- While the machine is hot, `log show` runs every 10 s at a fixed cost of about 3 G instructions ([LOGGER-3](#logger-3)).

The installer stops the logger before it stages anything, and it hides the failure of the one step that makes bytecode exist ([LOGGER-9](#logger-9)). That second point blocks every start-up fix in this review.

The architecture levers:
- a shared measuring module that breaks the `oomph`↔`oomphd` import cycle ([LOGGER-4](#logger-4))
- macOS kill reading behind the backend, as Linux already has it ([LOGGER-5](#logger-5))
- one bounded-child helper instead of four ([LOGGER-8](#logger-8))
- one incident store ([LOGGER-6](#logger-6))

<a id="logger-9"></a>
## LOGGER-9 · Start-up step 1: `install.sh` hides a failing `compileall` (no install on this Mac has bytecode) and stops the logger before anything is staged

- **Kind:** code-quality
- **Impact:** high (the verifier rated the original finding medium; it is raised here because the merged-in compile failure blocks every start-up fix in the review)
- **Effort:** S
- **Confidence:** confirmed for the missing bytecode and the bootout order. The cause of the failing compile is unknown, and wave 2 rests on it, so settle it in wave 0. Run the real install path once (the app's privileged `install.sh`, or `sudo ./install.sh`) with `compileall`'s output not discarded, and check that `__pycache__/oomph.cpython-39.pyc` appears in the new `/usr/local/libexec/oomph-<ver>`. CI's own `sudo ./install.sh` step does this for free once it asserts the result (proposal 2). A lead from the review revision: as a normal user, `/usr/bin/python3 -I -m compileall` does write `__pycache__` (tested). Apple's interpreter sets `dont_write_bytecode=1` under `-I` only when no prefix is configured, and reads 0 with `-X pycache_prefix` (tested). So check whether root's run picks up a prefix, by looking for stray `.oomph-new.*` paths under root's `~/Library/Caches/com.apple.python` and under the invoking user's (`sudo` keeps `HOME`).
- **Files:** `install.sh:22-34`, `install.sh:63`, `install.sh:90-104`, `install.sh:110-140`, `install.sh:127`, `install.sh:137-138`, `install.sh:178-190`, `uninstall.sh:12-23`, `linux/install.sh:127`, `app/oomph.swift:3018`, `.github/workflows/build.yml:83`, `tools/toptest.py:2355-2362`, `tools/toptest.py:2677-2688`
- **Also covers:** the bytecode half of CLI-B-2 and of the correction to LOGGER-2
- **See also:** CLI-A-1, ARCH-1, ARCH-2 (start-up steps 2-4, all of which need bytecode), ARCH-9 (the module list, originally part 2 of this finding)

**Problem.**
1. **No bytecode in any install.** `install.sh:127` (and `linux/install.sh:127`) runs `compileall` with `>/dev/null 2>&1 || true`. None of the installed `/usr/local/libexec/oomph-*` versions on this Mac (0.0.0 through 1.15.7) has a `__pycache__`, and neither does `oomph.app/Contents/Resources`. The same command run as a normal user does write `__pycache__`, so the failure is specific to the install context: root, `sudo`, or the app's `do shell script … with administrator privileges` (`oomph.swift:3018`).

   As a result, every hook, check, MCP start and ledger child compiles every module it imports from source. `import oomph` from `/usr/local/libexec/oomph-1.15.7` shows 46.8 ms of self time under `-X importtime`, against 3.3 ms from a compiled copy. The `oomph top` re-exec (8851-8858) and its 40 MB budget assume this bytecode exists.

   `install.sh`'s `same()` check keeps an old directory when its `.py` files match (63, 137-138), so an existing install without bytecode is never recompiled.

   CI does not notice. `toptest --minute` compiles its own copy as a normal user (`toptest.py:2677-2688`), so the 40 MB pin passes in CI while no real install has bytecode. The checkout case admits up to 58 MB "with or without bytecode" (2355-2362). CI's `sudo ./install.sh` step (`build.yml:83`) checks the link and the version, not the bytecode.
2. **The logger is down while the install runs, and stays down if a step fails.** `launchctl bootout system/local.oomph.daemon` (104) runs before the new version is staged, stamped and compiled (110-140), and bootstrap comes only at 180. Under `set -euo pipefail`, a failure in between (a git error in `gitver`, `sed`, `install`, `mv`, a full disk) exits with the logger booted out and nothing to bring it back. Stopping it early protects nothing, because the running logger imports from its own realpath directory.
3. **Duplicated guard.** `root_only()` and the `OOMPH_INSTALL_ROOT` checks are identical in `install.sh:24-34` and `uninstall.sh:13-23`.

**Proposal.**
1. Make the compile visible and checked. Drop the redirect. After `compileall`, verify that `"$NEW/__pycache__/oomph.cpython-"*.pyc` exists, and print a clear warning, or fail, if not. This plain `__pycache__` stays useful after [CLI-A-1](cli-a.md#cli-a-1), for the callers that run with no prefix (its table). Find the cause with the settle step above. When `same()` keeps an old directory that lacks `__pycache__`, compile it anyway. Have `doctor` report an install without bytecode.
2. Make CI see it. After the existing `sudo ./install.sh` step (`build.yml:83`), assert `ls /usr/local/libexec/oomph/__pycache__/oomph.cpython-*.pyc`. Run `toptest --minute` against the tree that `install.sh` produced, not against a copy it compiled itself; keep the copy mode only for local runs, with `install.sh`'s exact compile commands.
3. Fill the root-owned prefix of [CLI-A-1](cli-a.md#cli-a-1) after the final rename (or after `same()` kept a folder), never in `$NEW`; the prefix is keyed by absolute path. Check `$PYC$LIBEXEC/$NAME/oomph.cpython-*.pyc` the same way, and assert it in CI once CLI-A-1 ships.
4. Reorder: stage, stamp, compile and relink first, and only then stop and restart the logger. Keep the `bootout` immediately before the `bootstrap`, because `launchctl bootstrap` fails on a service that is already loaded. Use `launchctl kickstart -k system/local.oomph.daemon` when the plist is unchanged. On an early failure the old version keeps running.
5. Put `root_only` and the `OOMPH_INSTALL_ROOT` check in a sourced `tools/install-common.sh`.
6. The memwatch migration (90-102) has been in the history since 1.0.0 (1138efc, touched again in 1.8.5); this Mac has no leftover. Keep it, optionally behind a one-time marker, until no supported install can predate it.

**Risk, compatibility, migration.** `roottest.py:692-710` runs `install.sh`/`uninstall.sh` as root into a prefix and pins the refusal messages, so keep their texts. A changed plist still needs bootout plus bootstrap, so compare the plist first. The app bundle runs `install.sh` from its flat Resources folder; the reorder does not change paths. No format change.

**Evidence.** `ls /usr/local/libexec/oomph-*/__pycache__` finds none in 14 versions (checked independently by four verifiers). `install.sh:104`: `launchctl bootout system/local.oomph.daemon 2>/dev/null || true` comes before `:115` `NEW=$(mktemp -d ...)`.

<a id="logger-1"></a>
## LOGGER-1 · `away_state` is about 40% of every sample: three children and a 218 KB plist, read as often as memory

- **Kind:** performance
- **Impact:** high (raised from medium in the review revision: it runs on every sample and is a measured 40 % of it, which is high on the README's scale)
- **Effort:** S (cadence); M (in-process IOKit)
- **Confidence:** confirmed. Re-measured by the verifier.
- **Files:** `daemon/oomph_darwin.py:213-231`, `daemon/oomphd.py:1508-1516`, `daemon/oomphd.py:1568-1569`, `daemon/oomph.py:473`, `app/oomph.swift:324`, `app/oomph.swift:2357`
- **See also:** LOGGER-11 (the other four children of a sample)

**Problem.** Every sample (30 s, 5 s while hot) calls `away_state`, which forks three children:
- `ioreg -c IOHIDSystem`
- `pmset -g assertions`
- `ioreg -n Root -d1 -a`

The last one dumps the whole root entry (218 KB, mostly IOKitDiagnostics) only to read `IOConsoleUsers`, and parses it with `plistlib` in the root process. Hot mode raises the rate exactly when the machine is short on memory.

Only `idle_s` needs sample resolution. Readers use the rest only for away-ness: `oomph.is_away` (473) and the app (`oomph.swift:324`, `2357`) both compute `idle >= 300 or locked or display_on == false`. `self.console` (used by `notify`) tolerates 60 s of staleness.

**Proposal.**
- **(a) Cadence, S.** Read `HIDIdleTime` every sample. Read the `pmset` and Root parts at most every 60 s, and again at once when `idle_s` drops (user activity), keeping the last answer in a small cache in `oomph_darwin`. This saves 2 forks and about 40 ms per sample.
- **(b) In-process IOKit through `ctypes`, M, public frameworks only.** Use `IORegistryGetRootEntry` + `IORegistryEntryCreateCFProperty("IOConsoleUsers")`, `IOServiceGetMatchingService(IOServiceMatching("IOHIDSystem"))` + `"HIDIdleTime"`, and `IOPMCopyAssertionsByProcess`. Convert each CF result with one generic helper: `CFPropertyListCreateData` (binary) → `plistlib.loads`, then `CFRelease`. This replaces all three children. `display_on` comes from powerd's assertion "Prevent sleep while display is on", which `IOPMCopyAssertionsByProcess` exposes.

**Risk, compatibility, migration.** (a): the lock state and sleep preventers in a sample can be up to 60 s old. A hotkey lock does not lower `idle_s`, so it is seen up to 60 s late, and so is the display turning off. The away band then starts up to 60 s late, which is negligible against the 300 s idle rule.

(b): loads IOKit and CoreFoundation into the root logger. A missed `CFRelease` leaks on every sample; the IOReport helper documents 6.3 KB per reading (02 A.16). It needs a selftest that checks RSS growth over a few thousand calls, plus a parity test against `pmset` output.

No file-format change for either option.

**Evidence.** Verifier, unprivileged, this Mac: `away_state` median 62.6 ms (HID 16.6, pmset 17.9, Root 19.4 ms; the Root plist is 218,415 bytes), out of a full `Daemon.sample()` of 142-150 ms. A fork trace of one sample shows 7 children: `vm_stat`, `ioreg`, `pmset`, `ioreg`, `ioreg` (GPU), `route` and `nice`.

<a id="logger-3"></a>
## LOGGER-3 · The jetsam `log show` poll runs every 10 s while hot, at a fixed cost of about 3 G instructions and 35 MB each

- **Kind:** performance
- **Impact:** high (raised from medium in the review revision: 1.46 s of CPU every 10 s is about 15 % of a core, spent exactly while memory is short)
- **Effort:** S
- **Confidence:** confirmed. Measured unprivileged on a calm machine; as root under pressure the log store is larger and the cost likely higher.
- **Files:** `daemon/oomphd.py:67-68`, `daemon/oomphd.py:1043-1092`, `daemon/oomphd.py:1313`, `daemon/oomph.py:228-239`

**Problem.** launchd's `OS_REASON_JETSAM` exits reach only `log show` (DESIGN.md:52-55), so `poll_loop` spawns `/usr/bin/log show --start <since-3s>` every 60 s, and every 10 s while hot. The cost hardly depends on the window, so hot mode multiplies a mostly fixed start-up cost by 6, under memory pressure.

The streamed `LOG_PREDICATE` (`oomph.py:234`) still includes `JETSAM_EXIT_PREDICATE`, a clause the stream never delivers (comment at 228-232). It is evaluated against every launchd line anyway.

**Proposal.** Poll every 10 s only while pressure is critical or the stream has seen a ReportSystemMemory kill in the last minute, and every 60 s otherwise. Split the predicate into `STREAM_PREDICATE` (without the jetsam clause) and `SYSLOG_PREDICATE` (with it, for the poll and for `dump_syslog`, `oomphd.py:1313`).

**Dropped.** A flat `JETSAM_POLL_HOT = 30`. It moves the kill counts in the samples by up to 30 s in every hot period; the conditional cadence avoids most of that.

**Risk, compatibility, migration.** `jet['kills']` is counted only from launchd exit lines, which come only from the poll (`handle_log` 1074-1092), and `flush_jetsam` lands them in whichever sample follows. A slower poll therefore moves kills in charts and incident summaries later. The `jetsam_storm` incident (≥10 kills in 60 s) also opens later, and so does its first snapshot. ReportSystemMemory covers only `TRIGGER_REASONS` (`jetsam_report`) and adds no counts. The conditional cadence keeps 10 s exactly when it matters. `selftest` lines 71-108 pin `handle_log` and `poll_jetsam`, not the cadence. No format change.

**Evidence.** `/usr/bin/time -l log show --style ndjson --start <t> --predicate '(process == "launchd" AND eventMessage CONTAINS "OS_REASON_JETSAM")'`:
- reviewer: 0.77-1.01 s wall, 2.5-4.3 G instructions and 33-39 MB peak footprint, for both a 13 s and a 63 s window
- verifier, 13 s window: 1.46 s, 3.43 G instructions, 32 MB

<a id="logger-11"></a>
## LOGGER-11 · A fork budget per sample: the GPU registry dump is about 25 ms of every sample, and the sample's other children have no owner

- **Kind:** performance
- **Impact:** high (on every sample, in the root logger; about 17 % of a 142-150 ms sample)
- **Effort:** S (registry cadence and a budget test); M (the registry through IOKit, with LOGGER-1 option b)
- **Confidence:** confirmed for the cost and the call path. Added in the review revision from the critic's reading; measured at user level, not by a separate verifier. To settle the root figure, time `Meter.read` with and without `gpu_registry` inside the logger on a Mac with 60 or more GPU clients.
- **Files:** `daemon/oomphd.py:216-224`, `daemon/oomphd.py:298-342`, `daemon/oomph_darwin.py:165-176`, `daemon/oomph_darwin.py:434-480`, `daemon/oomph_darwin.py:753-759`, `daemon/oomph_darwin.py:776-810`, `daemon/oomph_darwin.py:919`, `daemon/oomph_traffic.py:497`, `daemon/oomph_traffic.py:1582`
- **See also:** LOGGER-1 (`away_state`'s three children, and the `ctypes` route of option b), LOGGER-8 (the bounded-child helper every child goes through)

**Problem.** LOGGER-1's fork trace lists 7 children per sample: `vm_stat`, `ioreg` (HID), `pmset`, `ioreg` (Root), `ioreg` (GPU), `route` and `nice` (which runs `nettop`). LOGGER-1 proposes changes for the first three `away_state` children only. Nothing states what a sample may spend on children, so a new reading adds a fork without anyone weighing it.

The largest of the rest is the GPU registry. On a Mac, `Meter.read` calls `gpu_registry` on every sample, without a condition (`oomphd.py:298` → `oomph_darwin.py:471`). That runs `ioreg -a -r -w 0 -c IOAccelerator -l`, which dumps every client entry, and parses the result with `plistlib` in the root logger. It needs from it only each card's `now`, `mem` and `alloc` and each client's cumulative GPU time. The registry grows with every process that opens the GPU; the docstring notes 160 KB with 60 clients.

The other children are cheap: `vm_stat` about 1.8 ms and `route -n get` about 1.8 ms. They still fork in the root logger on every sample. `route` answers a question that changes only when the network changes (`net_route`, called from `oomph_traffic.py:497` and `1582`).

**Proposal.**
1. **(S) A budget.** Add a self-test that counts the children of one `Daemon.sample()` on each OS, with `subprocess.Popen` wrapped, and fails above a stated budget (today 7 on macOS). Each new child then has to raise the number in the same commit.
2. **(S) Registry cadence.** Read the registry every sample only while the GPU is busy, judged by IOReport's figure where `FullSpeed` runs, or by the last registry reading. Otherwise read it at most every 60 s. The client times are cumulative, so the per-process deltas stay correct over a longer window. Two conditions apply. `busy` must divide by the registry's own interval, not the sample's `dt` (`oomphd.py:330`). And a skipped read must carry the last client state forward rather than reset it, or the next read takes `delta = ns` and counts each client's whole lifetime as busy. Between reads, the GPU memory figures hold their last value. Mark that in the block, or accept it as up to 60 s stale while idle.
3. **(M) No fork for the registry.** Read the cards' `PerformanceStatistics` and the clients through IOKit with `ctypes` (`IOServiceGetMatchingServices(IOServiceMatching("IOAccelerator"))`, `IORegistryEntryCreateCFProperties`, the child iterator for clients), sharing LOGGER-1 option (b)'s CF helper. Converting to a binary plist and then `plistlib.loads` replaces the 175 KB XML text.
4. **(S, small.)** `vm_stat` → `host_statistics64(HOST_VM_INFO64)` through `ctypes`, with the same helper. Cache `net_route` until the interface list or the default gateway changes; re-check at most every 60 s, or at once when a read fails.

**Risk, compatibility, migration.** Option 2 makes per-process GPU shares coarser while the GPU is idle, which is when they are near zero anyway. A GPU job that starts between two slow reads is seen up to 60 s late, unless the busy test uses IOReport. Option 3 carries LOGGER-1(b)'s leak risk: one missed `CFRelease` per sample. It needs the same RSS-growth self-test, plus a parity test against `parse_gpu_registry` on a few machines. Option 4's `route` cache can miss a VPN coming up for up to 60 s; the network figures name the egress, so a fresh read on a counter jump would bound that. No file-format change.

**Evidence.** Review revision, this Mac, user level, `/usr/bin/python3` 3.9.6, median of 9-11 runs:
- `ioreg -a -r -w 0 -c IOAccelerator -l`: 175,255 bytes, 19.9-20.0 ms to run, and 5.2 ms for `plistlib.loads`.
- `vm_stat`: 1.8 ms. `route -n get 1.1.1.1`: 1.8 ms.
- `oomphd.py:298`: `devs = self._get("gpu_registry")` runs on every Mac sample. Only Linux takes the `gpu_cards` branch above it.

<a id="logger-2"></a>
## LOGGER-2 · The ledger child: on Linux its process table lacks the `agent` key, and every process's unused `path` doubles the payload

- **Kind:** performance (plus a Linux correctness bug)
- **Impact:** medium
- **Effort:** S (key fix, payload); M (persistent child)
- **Confidence:** confirmed. Code read for both points; payload sizes measured.
- **Files:** `daemon/oomph.py:3109`, `daemon/oomph.py:5743`, `daemon/oomph.py:7041`, `daemon/oomph.py:7044-7085`, `daemon/oomphd.py:839-926`, `daemon/oomph_traffic.py:558`
- **See also:** ARCH-1 (the child's compile, originally part 1 of this finding), LOGGER-8 (a `LineChild` helper for a persistent child), CLI-B-1 (why the child runs so often)

**Problem.** While a lease exists, `LedgerWorker` runs `python3 -I -B <realpath>/oomph.py _ledger-refresh` as `nobody` on every sample (every 30 s, every 5 s hot), and feeds it the process table as JSON, restricted to `PROC_KEYS` (7041).

1. **Linux bug.** `_evaluate` (5743) → `_agent_of` → `_session_root` (3109) → `plat().is_agent`, which reads `p.get('agent')`. `PROC_KEYS` drops that key, so inside the child old npm/node Claude sessions are never recognised as session roots on Linux.
2. **Payload.** `path` is in `PROC_KEYS`, but nothing reachable from `_cmd_ledger_refresh` reads it. The only process-path readers are `oomph_traffic.py:558` (`top_net`, logger side) and the CLI's `group_key` callers. It is about half the payload.
3. **Plumbing.** `offer()` and `run_once()` pass seven positional slots and rebuild kwargs through nested `dict(... **(...))` expressions.

**Proposal.**
1. Add `agent` to `PROC_KEYS` (fix the bug) and drop `path`.
2. Pass one "tick input" dict through `offer`/`run_once`/`ledger_tick` instead of 7 slots and 10 keyword parameters.
3. Optional, bold: a persistent `nobody` child for ledger ticks, using the bounded line protocol `FullSpeed` already has (newline-delimited JSON, cap, deadline, crash count), built on [LOGGER-8](#logger-8)'s `LineChild`. It starts on the first lease and exits after `FORCE_EVERY` idle, so a reserved machine stops forking a Python every sample. It must keep the rule that root never opens the ledger folder.

**Risk, compatibility, migration.** The frozen ledger format and older writers are unaffected. Confirm (1) by running the ledger tests after removing `path`; `selftest.py:2487` checks only a minimal key set. A persistent child holds about 20-30 MB resident as `nobody` while leases exist. It is started from the logger's own realpath, so an upgrade restarts it with the logger.

**Evidence.** Payload for 524 processes: 116,779 bytes with `path`, 62,561 without. With `/usr/bin/python3` 3.9 and an empty input (verifier): `oomph.py _ledger-refresh` as a script takes 131-132 ms; importing `oomph` from bytecode and calling `main` takes 87 ms; a bare interpreter takes 32 ms. The 45 ms difference is [ARCH-1](arch.md#arch-1)'s.

<a id="logger-8"></a>
## LOGGER-8 · Four bounded-child readers, three `nobody` resolvers and two identical `run()` helpers, with opposite security defaults

- **Kind:** simplification
- **Impact:** medium
- **Effort:** M
- **Confidence:** confirmed
- **Files:** `daemon/oomph_darwin.py:165-169`, `daemon/oomph_darwin.py:296-368`, `daemon/oomph_darwin.py:938-944`, `daemon/oomph_linux.py:1104-1110`, `daemon/oomph_linux.py:1426-1501`, `daemon/oomph.py:5986-6050`, `daemon/oomphd.py:94-98`, `daemon/oomphd.py:569-591`, `tools/selftest.py:2075-2081`, `tools/roottest.py:69-70`
- **Also covers:** LINUX-7

**Problem.** The project's central safety rule is that whatever the system or a child hands the root logger is read with a cap and a deadline, and the child is always reaped. It is implemented four times:
- `oomph_darwin.run_capped`
- `oomph_linux.run_capped`
- `oomph.run_bounded` (adds stdin and stderr, raises `LedgerError`)
- `FullSpeed._line` (a persistent child)

A fix to the loop (a partial read on timeout, the kill/wait order) must be made four times. `_nobody()` is copied in darwin and Linux, differing only in the fallback uid (4294967294 vs 65534), and again as `oomph._drop_to('nobody','nobody')`. `_v6` is byte-identical in both backends. `oomphd.run` and `oomph_darwin.run` are the same 5 lines.

The two `run_capped` have opposite conventions:

| | Linux `(cmd, cap, timeout, tail, rc, as_root, why)` | Mac `(cmd, cap, timeout, why, as_nobody, strict)` |
|---|---|---|
| Default user, when root | `nobody` (`as_root` opts out) | root (`as_nobody` opts in) |
| Non-zero exit | always failure (unless `tail` has output) | failure only with `strict` |
| Extras | `tail` and `rc` | catches `OSError` during the read as "missing" |

The fourth positional argument is `why` on the Mac but `tail` on Linux. `selftest.py:2080` calls `P.run_capped(cmd, cap, t, why_x, strict=True)` with the Mac's shape; against the Linux backend that would bind `tail=why_x`. It runs only against darwin today.

**Proposal.** One stdlib-only module that imports nothing of `oomph` (so the backends can use it), e.g. `oomph_proc.py`, or an existing portable module both backends already import:
- `nobody_ids(fallback_uid)`
- `run_capped(cmd, cap, timeout, *, as_user, why=None, rc=None, tail=False, strict=True, stdin=None, env=None)`. `as_user` is keyword-only and required with no default, so no backend changes privilege by accident.
- `LineChild` (start, `ask(line, cap, deadline)`, close) for `FullSpeed` and a persistent ledger child ([LOGGER-2](#logger-2)).

Each backend writes its current policy out explicitly at each call site:
- Mac: `ioreg`, `diskutil`, `arp` and `ndp` run as root and non-strict; `route` and `scutil` run as `nobody`; `nettop` is strict.
- Linux: `ip` and `nvidia-smi` run as `nobody` and strict, with `nvidia-smi` using `rc`; `ss` runs as root (it names other users' sockets); `journalctl` uses `tail`.

`run()` becomes `run_capped` with a generous cap. `_v6` moves with them, or into `oomph_traffic`.

**Risk, compatibility, migration.** Keep Linux's tail behaviour exactly (it returns what it kept on a timeout), and keep `run_bounded`'s `LedgerError` messages, which ledger tests match. Keep thin wrappers with the old names and signatures for one release, so test monkeypatches of `oomphd.run` and `oomph_darwin.run_capped`, and `roottest.py:69`'s `_nobody` patch, keep working. Add a direct test for Linux's `tail` and `rc` modes. A new file joins the module list ([ARCH-9](arch.md#arch-9)). No format change.

**Evidence.** Select loops at `oomph_darwin.py:331`, `oomph_linux.py:1468`, `oomph.py:~6025` and `oomphd.py:580`. The `_nobody` bodies differ only in `uid = gid = 4294967294` vs `65534`.

<a id="logger-5"></a>
## LOGGER-5 · macOS log reading (stream, `log show` poll, regexes, kill aggregation) sits in the portable logger; put it behind the backend as Linux does

- **Kind:** architecture
- **Impact:** medium
- **Effort:** M
- **Confidence:** confirmed
- **Files:** `daemon/oomphd.py:1021-1133`, `daemon/oomphd.py:1517-1526`, `daemon/oomphd.py:1891-1902`, `daemon/oomph_linux.py:1754-2090`, `tools/selftest.py:67-108`
- **See also:** LINUX-4, AI-UPGRADE-9 (the AI tool's own kill regexes)

**Problem.** `oomphd`'s docstring says it measures only through `oomph.plat()`. Yet about 110 lines of Mac-only code live in the `Daemon`: `JETSAM_EXIT_RE` and `REPORT_RE`, `TRIGGER_REASONS`, `stream_loop` (`log stream`), `poll_loop` and `poll_jetsam` (`log show`), `handle_log` and `flush_jetsam`, plus the `seen_exits`, `kill_times`, `storm`, `report_trig`, `kernel_budget` and `jet` state. Linux implements the same role as `oomph_linux.KillWatcher` (start/flush/stop/mode, with trigger and event callbacks). So `sample()` branches on whether a watcher exists (1517-1526), `run()` branches on `P.OS == "macos"` to start two threads, and `stop()` terminates the stream process by hand.

**Proposal.** Move it into `oomph_darwin.KillWatcher` with Linux's interface. The Mac watcher does more than kills: `handle_log` also writes `log` events under its own rate budget (`kernel_budget`, `KERNEL_LINES_PER_MIN`), and raises `dialog` and `lowmem` triggers. So it takes the trigger, storm and event callbacks for those too.

To make `sample()` a single code path, each watcher emits its own event inside `flush`: the Mac's `jetsam` event with names and reasons, Linux's `oom_kill`. `flush` then returns only the kill count plus the optional Linux fields (`cgroup`, `victims`); the Mac leaves `cgroup` absent. The `JETSAM_*` constants move with the watcher.

**Risk, compatibility, migration.** The selftest drives `d.handle_log`, `d2.poll_jetsam`, `d2.jet`, `d2.pending_triggers` and a monkeypatched `oomphd.run` (`selftest.py:67-108`); all of these move to the backend object. The `Daemon` can keep thin delegating wrappers for one release. Sample fields stay the same (`jetsam_kills` on the Mac; `cgroup_kills` and `killed` Linux-only), and so do the `events.jsonl` kinds `jetsam` and `log`.

**Evidence.** `oomphd.py:1892`: `if P.OS == "macos":  # kills are read from the unified log`. `oomphd.py:1518-1526`: `if self.kills is not None: killed = self.kills.flush(...) ... else: jetsam_kills = self.flush_jetsam()`.

<a id="logger-4"></a>
## LOGGER-4 · Break the `oomph`↔`oomphd` import cycle: move `Meter`, `FullSpeed`, `Volumes` and the summaries into `oomph_measure.py`

- **Kind:** architecture
- **Impact:** medium
- **Effort:** L
- **Confidence:** confirmed
- **Files:** `daemon/oomphd.py:28`, `daemon/oomphd.py:38-52`, `daemon/oomphd.py:102-187`, `daemon/oomphd.py:190-418`, `daemon/oomphd.py:420-690`, `daemon/oomphd.py:690-780`, `daemon/oomphd.py:819-836`, `daemon/oomph.py:2809-2817`, `daemon/oomph.py:2842`, `daemon/oomph.py:3431-3437`, `daemon/oomph.py:3539-3541`, `daemon/oomph.py:3682`, `daemon/oomph.py:3923`, `daemon/oomph.py:6404`, `daemon/oomph.py:8215`, `.github/workflows/build.yml:38`, `.github/workflows/build.yml:241`
- **Also covers:** CLI-A-5, ARCH-7 (cut 1)
- **Depends on:** ARCH-9

**Problem.** `oomphd.py` is two modules in one file:
- lines 94-936: portable measuring code (`Meter`, `FullSpeed`, `Volumes`, `_summarize`, `rate_lists`, `cpu_names`, `measure`, `cpu_pool_block`, `LedgerWorker`)
- lines 940-1931: the logger process

`oomph.py` reaches the first half through `_daemon_module()` at 9 call sites (`live_sample`, `resource_sample`, `cmd_ps`, `cmd_volumes`, `live_volumes`, `_cpu_busy`, `_mcp_selfcheck`). So `oomph ps`, `status --live`, `check --measure`, `volumes` and the MCP answers import the logger module, which itself imports all of `oomph.py`.

Private names leak both ways. The CLI calls `m._summarize` (3435, 3541); the logger calls `oomph._T`, `oomph._whoami` and `oomph._drop_to`.

There is also a hidden hazard. The logger runs `oomphd.py` as `__main__`, so any future logger-side path that reached `_daemon_module()` would load a second copy of `oomphd` under its module name, with its own state. The route through `oomphd` also loads a second copy of `oomph` ([ARCH-3](arch.md#arch-3)).

`Meter.read` (226-345) is one 120-line method mixing system CPU, per-process CPU/IO with child-debt accounting, the Linux disk counters, the Linux NVIDIA cards and the Mac GPU clients/full-speed rung. It is steered by about 17 `hasattr`/`getattr`/`P.OS` probes.

**Proposal.** Create `daemon/oomph_measure.py` (stdlib; imports `oomph` only for paths and `loads_untrusted`) holding:
- `Meter`, split into `_cpu`, `_proc_rates`, `_gpu_mac` and `_cards`
- `FullSpeed`, `full_speed` and `dvfs_usable`
- `Volumes`
- `summarize`, `_summarize` (made public as `summarize_procs_rates`), `rate_lists`, `cpu_names` and `_by_name`
- `measure` and `cpu_pool_block`

`oomph.py` imports it directly, and `_daemon_module` goes away. `oomphd.py` keeps the `Daemon`, `LedgerWorker` and event logic. Make the leaking privates public (`oomph.drop_to`, `oomph.whoami`, `oomph.traffic()`). The dependency graph becomes a DAG: backends → `oomph_measure` → `oomph` → `oomphd`.

**Risk, compatibility, migration.** Tests reach about 40 `oomphd.*` names (selftest: `oomphd.FullSpeed` ×12, `Meter` ×5, `Volumes` ×5, `measure` ×8, `full_speed_rung` ×4, `cpu_pool_block` ×3, plus monkeypatches of `oomphd.run`). `oomphd` re-exports the moved names. Its existing `_MOVED` PEP 562 forwarder (38-52) also serves MCP servers of 1.6.2-1.8.7 and must stay, so forward the new names the same way, permanently. The new file joins every module list ([ARCH-9](arch.md#arch-9)). No on-disk format changes. Frozen-release tests that import an older tree's `oomphd` are unaffected.

**Evidence.** `grep _daemon_module()` gives 9 call sites in `oomph.py`. `oomphd.py:28`: `import oomph  # noqa: E402  (shared paths + HTML/summary rendering)`. Importing `oomphd` from bytecode after `oomph` takes 7.8 ms, so the cost is structural, not speed.

<a id="logger-6"></a>
## LOGGER-6 · Incident lifecycle written twice (loud and quiet), `incident.json` read and written in 11 places, a positional 5-tuple

- **Kind:** code-quality
- **Impact:** low
- **Effort:** M
- **Confidence:** confirmed
- **Files:** `daemon/oomphd.py:965`, `daemon/oomphd.py:1239-1341`, `daemon/oomphd.py:1384-1468`, `daemon/oomphd.py:1494-1500`, `daemon/oomphd.py:1714-1730`, `daemon/oomphd.py:1880-1890`, `daemon/oomphd.py:1911-1913`

**Problem.** Closing an incident is written twice, almost line for line: `close_incident` (1324-1336) and `quiet_storms`' close branch (1436-1446). Each summarises, writes `incident.json` and `report.html`, and writes `incident.json` again in its except branch. In `close_incident` that second write is unguarded. `run()`'s catch-all (1911-1913) turns a failure there into `daemon_error where=loop`, so only the rest of that sample's evaluation is lost.

The two ID rules differ on purpose: a loud incident steps past only a quiet folder (1245-1248), while a quiet one steps past any existing folder (1397-1401).

The path `incidents/<id>/incident.json` is built and written 7 times and read 4 times. `run()`'s resume path reads with an unclosed `json.load(open(f))` (1884). `self.rolled` is a 5-tuple (id, t, top rank, escalated, inc) read by index, with `len(cont) > 4` guards.

**Proposal.** An `IncidentStore` in `oomphd`, or a small `oomph_incidents.py`, with `new_id(t)`, `path(id)`, `write(inc)`, `read(id)`, `finish(inc, t)` (summary plus report, guarded, one `daemon_error`), `latest(n)` and `prune(now)`. `open_incident`, `close_incident`, `quiet_storms`, `maintenance` and `run()` use it. Replace the rolled tuple with a dict `{id, t, top, escalated, alerted}`. Loud and quiet incidents then differ only in policy (notify, alert, journal), not in I/O. Unifying the ID rules to "step past any existing folder" is harmless but is a change of behaviour; say so in the commit.

**Risk, compatibility, migration.** Low. The `incident.json` and `report.html` formats stay byte-compatible (`json.dumps(indent=1)`), and readers (`oomph.py`, the app, mirrors) are unaffected. The selftest pokes `d.incident` and `d.close_incident`; keep those names. The same-second ID rule (a quiet incident keeps its folder) must keep its test.

**Evidence.** `grep -n incident.json daemon/oomphd.py` gives 11 hits: writes at 1261, 1308, 1330, 1334, 1428, 1440 and 1443; reads at 1452, 1459, 1495 and 1882.

<a id="logger-10"></a>
## LOGGER-10 · Two hand-rolled flap batchers and a 61-attribute `Daemon`: extract small detector objects (last)

- **Kind:** code-quality
- **Impact:** low
- **Effort:** M
- **Confidence:** confirmed
- **Files:** `daemon/oomphd.py:941-1001`, `daemon/oomphd.py:1508-1654`, `daemon/oomphd.py:1656-1677`, `daemon/oomphd.py:1758-1872`
- **Depends on:** LOGGER-5, LOGGER-6 (they take state out of the `Daemon` first)

**Problem.** Pressure flapping (`evaluate` 1659-1675) and thermal flapping (`resource_events` 1764-1777) are the same window and report-every state machine, with different payloads (a set of levels against an old value). Most of the `Daemon`'s roughly 61 attributes are private state of independent detectors: CPU saturation, disk low and filling, volume events, unowned memory, swap jump. All are initialised in one 60-line `__init__` and mutated inside `evaluate` (about 100 lines) and `resource_events` (about 115 lines). `sample()` (about 147 lines) reads, composes, offers to the ledger and publishes in one body.

**Proposal.** A `Batcher(window, report_every)` with a payload hook, for pressure and thermal (it saves about 15 lines). The real value is turning each detector into a class with `step(s, t) -> [events]` (`PressureDetector`, `UnownedDetector`, `CpuSaturation`, `DiskWatch`, `VolumeWatch`), so that `evaluate` becomes about 20 lines of incident policy. Split `sample()` into read, compose, offer and publish. Do this last, after LOGGER-5 and LOGGER-6.

**Risk, compatibility, migration.** Event kinds and fields in `events.jsonl` must stay identical. The selftest drives `d.sample()` and `d.evaluate()` and reads some attributes (e.g. `d.incident`); keep those names. Wide, but low risk.

**Evidence.** Pressure, 1661-1670: `if self.flap is None and t - self.last_pr_event > FLAP_WINDOW: ... else: f = self.flap = self.flap or {...}; f["flips"] += 1`. Thermal, 1767-1773: the same shape on `self.therm_batch`.

## Merged into other findings

| Id | Title | Verdict | Now part of |
|---|---|---|---|
| LOGGER-7 | Linux groups disagree inside one sample: top/groups use the cgroup group, top_cpu/top_gpu/top_io/top_net use the program name | confirmed | [LINUX-3](linux.md#linux-3) |
