# Linux backend and service

Scope: `daemon/oomph_linux.py` (2.26k lines), `linux/*.sh`, the systemd units. Part of the [refactor review](README.md).

The Linux backend is in good shape and well tested. It has pure threshold functions, an `OOMPH_SYSROOT` seam for recorded machines, capped reads and children, and 15 fixture scenarios. Its hot paths are cheap. The hook never calls `collect_procs` on Linux (`oomph.py:3226` and the hook use `sample(with_procs=False)`), so a hook costs `system_memory` plus mounts. A logger scan of about 600 processes takes about 28 ms warm (measured on a synthetic tree on macOS).

The levers here are about structure, not speed:
- **Memory verdict.** The rule behind it is written as literals outside `oomph_linux.P` in three places, and the vectors check the app against those literals ([LINUX-1](#linux-1)).
- **Group labels.** Within one sample, Linux labels a process's group two different ways ([LINUX-3](#linux-3)). This is a user-visible bug.
- **Backend contract.** It is written out three times, and a few call sites branch on the OS name or set a module global from outside ([LINUX-4](#linux-4)).
- **Installers.** They carry five Python programs as shell strings and duplicated guard code ([LINUX-5](#linux-5)).
- **Smaller items.** `run_capped` has a twin in the Mac backend ([LOGGER-8](logger.md#logger-8)), and the network code repeats itself ([LINUX-8](#linux-8)).

Constraints to keep:
- the KillWatcher's `state.json` keys
- the unit security score of 2.5 or below that CI checks
- the fallbacks for older Linux loggers whose samples arrive through mirrors

Three findings were refuted in verification (see the end of this doc).

<a id="linux-3"></a>
## LINUX-3 · Group label on Linux: rate lists and `top_net` use the program name, memory lists use the cgroup group

- **Kind:** code-quality (user-visible bug)
- **Impact:** medium
- **Effort:** S
- **Confidence:** confirmed by reading. Nothing in the tools pins the rate-list `g`. One recorded container scenario run through a sample would show it end to end.
- **Files:** `daemon/oomph_linux.py:742-749`, `daemon/oomphd.py:123`, `daemon/oomphd.py:176`, `daemon/oomphd.py:669-686`, `daemon/oomphd.py:1572`, `daemon/oomphd.py:1601`, `daemon/oomphd.py:1627`, `daemon/oomph.py:3437`, `daemon/oomph.py:3541`, `daemon/oomph_traffic.py:547-558`, `tools/selftest.py:1404`
- **Also covers:** LOGGER-7

**Problem.** Linux has two grouping functions:
- `group_of(p)` returns the container, unit, app scope, or else the program name.
- `group_key(path, name)` is a contract stub that returns only the name.

`_summarize` uses `group_of`, so `top[].g` and `groups` call a container `docker:3f9c1a7e (nginx)`. `rate_lists` (`top_cpu`, `top_gpu`, `top_io`) and `oomph_traffic.top_net` receive `P.group_key` (`oomphd.py:1572`, `1601`, `1627`; `oomph.py:3437`, `3541`), although they have the whole process at hand, so the same process is labelled `nginx` there. On a Mac the two functions agree, which is why nobody noticed.

Readers that show or sum by `g` therefore disagree with the memory lists on any Linux host with units or containers:
- the app's busiest tile (`RateProc.g` via `busiest()`)
- `oomph_view._busiest`, which groups rate rows by `g`
- `oomph status`'s busiest lines (`oomph.py:2117`)
- the report's app column in the CPU and GPU tables

The report's row links are consistent already: `_row_attrs` takes `data-app` from `meta[pid].g`, which comes from `top[]`.

**Proposal.**
1. Make `group_of(p)` part of the contract on both backends. On darwin it is `group_key(p["path"], p["name"])`.
2. Add `group_of` to darwin's exports and to the backend contract in `selftest.py:1404` (`linuxtest.py:159-160` lists it already).
3. Give `rate_lists` and `top_net` a keyword-only `group_of=None` that is used when given. Keep the fourth positional parameter meaning `group_key(path, name)` so that existing callers keep working: an older `oomph.py`, which loads `oomphd` lazily, and the `traffictest`/`fixtureplat` fakes (`traffictest.py:910` defines `group_key(self, path, name)`).
4. Pass `group_of` from the logger (`oomphd.py:1572`, `1601`, `1627`) and from the CLI callers (`oomph.py:3437`, `3541`).
5. Drop the `getattr` fallback at `oomphd.py:123` once darwin exports `group_of`.

**Risk, compatibility, migration.** This changes sample content, not only code. On Linux the `g` of the rate lists changes from the program name to the container or unit group, which matches what `top[]` already shows. Older samples keep name-based `g`. Readers treat `g` as an opaque label, so mixed history renders fine; a span that crosses the upgrade may show both labels once. The Mac is unchanged.

**Evidence.** `oomphd.py:176` sets `"g": group_of(p)` for the memory top list. `oomphd.py:681` sets `"g": group_key(p["path"], p["name"])` for the rate lists, called with `P.group_key` at 1572. `oomph_traffic.py:558` sets `e["g"] = group_key(p.get("path"), p.get("name"))`. `oomph_linux.py:747-749` has `def group_key(path, name): ... return name`.

<a id="linux-1"></a>
## LINUX-1 · The Linux warning-stall rule is written as literals outside `oomph_linux.P`, and the vectors check the app against their own copy

- **Kind:** architecture
- **Impact:** low
- **Effort:** S
- **Confidence:** confirmed for the literals. The original wider claims, (b) and the `why` codes, were dropped in verification.
- **Files:** `daemon/oomph_linux.py:161-173`, `daemon/oomph_linux.py:328`, `daemon/oomph_linux.py:2125-2132`, `daemon/oomph_view.py:2142-2145`, `app/oomph.swift:1564`, `tools/linuxvectors.py:242`
- **See also:** PARITY-6 (the Linux tile matrix), PARITY-1 (the capsule in Python)

**Problem.** `oomph_linux.level()` is the only place that decides the Linux memory level, but its warning-stall rule (`some >= 10` or `full >= 5`) is also written out as literals in three other places, and once more inside the backend:
- `oomph_view.py:2145`: `"crit" if f["some"] >= 10 or f["full"] >= 5`
- `app/oomph.swift:1564`: `some >= 10 || (p.mem_full ?? 0) >= 5`
- `tools/linuxvectors.py:242`: checks the app's flag against its own literals
- `machine_stall` (`oomph_linux.py:328`) repeats the `P["some_warn"]`/`P["full_warn"]` test

If `P` changed, the app and the vectors would still agree with each other, and their drift from `level()` would go unseen.

`PressureWatch.tight()` (2128-2132) reads raw PSI and only the lower memory bound, and it omits the `swap_half` branch. That looks deliberate: it is a cheap trigger every 2 s that only wakes the sampler, and it runs in the logger, where the service's own cgroup is already stripped.

**Proposal.**
1. Add a `stalled(some, full)` helper in `oomph_linux` and use it in `level()` and `machine_stall`.
2. In `linuxvectors.py`, import `oomph_linux.P`, which is already reachable through `daemon/` on `sys.path`, and check the app's flag against `P`. CI runs `linuxvectors --app` against the built app, so this closes the loop.
3. `oomph_view` deliberately imports nothing from the daemon. Have its caller (`oomph_top`, which imports `oomph`) pass the two thresholds in through the facts `f`.
4. Optional: write `tight()` as `level(raw some, raw full, MemAvailable, MemTotal - hugetlb, swap_left(...)) >= 2` over the same single meminfo read, and say in its docstring that it uses undiscounted PSI on purpose.

**Dropped.** The proposed `why` rule codes and a `psi.stalled` sample field. Older Linux loggers seen through mirrors would never send them, so every fallback would stay for a whole support window and the number of copies would not shrink. Also dropped: the claim that `_linux_reasons` uses different inputs from `level()`. `free_physical_gb` equals `linux.avail_gb` up to rounding, and the zram branch runs before the no-swap test. And the claim that `linux.json` holds four `stalled` tiles: the string never occurs there as a JSON value.

**Risk, compatibility, migration.** Code and tests only. No sample field changes.

**Evidence.** `oomph_linux.py:2128`: `if some is not None and (some >= P["some_warn"] or (full or 0) >= P["full_warn"])`. `level()` at 171: `if pain_warn or vlow or (low and swap_left < P["swap_half"])`. The literals are quoted above.

<a id="linux-4"></a>
## LINUX-4 · Backend contract: one `CONTRACT` tuple, no OS-name branches, no module-global poke, delete dead `WORDS`

- **Kind:** architecture
- **Impact:** low
- **Effort:** S
- **Confidence:** confirmed for the narrowed proposal below. The original `FEATURES` frozenset was dropped.
- **Files:** `daemon/oomph_darwin.py:1-50`, `tools/selftest.py:1404-1410`, `tools/linuxtest.py:157-161`, `daemon/oomphd.py:1875-1876`, `daemon/oomphd.py:1891`, `daemon/oomph.py:6371`, `daemon/oomph_linux.py:2258-2259`, `daemon/oomph.py:3866-3867`, `tools/fixtureplat.py`
- **See also:** LOGGER-5 (moving the Mac's kill reading behind the backend)

**Problem.** The required backend contract (12 names) is written out in `selftest.py:1404` and in `linuxtest.py:159`, the second with three Linux extras. The Linux-only optional members (`group_of`, `scope`, `KillWatcher`, `PressureWatch`, `journal`, `statvfs_bounded`, `ss_path`, `gpu_cards`, `card_sample`, `ALERTS`, `LOGGER`) appear in no contract text. Darwin's docstring does list its own optional members.

A few call sites branch on the OS string where a member probe would do:
- `oomph.py:6371`: `P.collect_procs(only={pid}) if getattr(P, "OS", "") == "linux" else P.collect_procs()`, because darwin's `collect_procs()` takes no `only`
- `oomphd.py:1891`: `if P.OS == "macos"` for kill reading
- `oomphd.py:1875-1876`: sets `oomph.plat().LOGGER = True` on the module from outside

Two stale pieces remain. `WORDS` (`oomph_linux.py:2259`) has no reader in `daemon/`, `tools/` or `app/`. The `disk_reservable` docstring (`oomph.py:3867`) still says Linux opts in "once its logger lists volumes (L2)", although L2 shipped in 1.13.0.

**Proposal.**
1. Delete `WORDS`.
2. Fix only `disk_reservable`'s docstring. `cpu_reservable`'s text (gap G2) is still accurate.
3. Accept `collect_procs(only=None)` on darwin (ignored) and drop the OS branch at 6371.
4. Replace the `LOGGER` poke with `configure(logger=True)`, called through `getattr`, so darwin needs nothing.
5. Export one `CONTRACT` tuple from `oomph.py` next to `BACKENDS`. `selftest`, `linuxtest` (which adds its Linux extras) and `fixtureplat` use it. Name the Linux-only optional members in a docstring.

**Dropped.** A declared `FEATURES` frozenset per backend. The `hasattr` probes already are capability checks on the member itself, and the code already has explicit opt-in flags (`RESERVES_CPU`, `RESERVES_DISK`, `ALERTS`, `NET_FLOWS`). A second, declared list could drift from what a backend really has.

**Risk, compatibility, migration.** In-process only, with no file-format cost. Older MCP servers that import `oomphd` go through the `_MOVED` PEP 562 shim (`oomphd.py:38-50`), so keep the names it forwards. `roottest.py:69` patches `_nobody` on the backend and must keep working. Add the declarations and switch the tests first; then convert the two or three OS-string sites.

**Evidence.** `oomphd.py:1876`: `oomph.plat().LOGGER = True  # its service's own memory limit is not the machine's (1.15.3)`. `grep -rn '[^_A-Z]WORDS\b' daemon tools app` finds no reader of `oomph_linux.WORDS`. Probe counts by grep: `oomph.py` 7, `oomphd.py` 11, `oomph_traffic.py` 8, `oomph_gpu.py` 5.

<a id="linux-8"></a>
## LINUX-8 · Network part: decide the namespace once per sample, share the `ip` and prefix helpers, one machine-id chain

- **Kind:** simplification
- **Impact:** low
- **Effort:** S
- **Confidence:** confirmed
- **Files:** `daemon/oomph_linux.py:782-790`, `daemon/oomph_linux.py:876`, `daemon/oomph_linux.py:901-908`, `daemon/oomph_linux.py:945-1042`, `daemon/oomph_linux.py:1063-1091`, `daemon/oomph_linux.py:1113-1139`

**Problem.**
- `net_route` is 62 lines. Its two comprehensions at 1013-1018 compute the same mask-to-prefix value, and `lans` is just `nets` filtered by `not fl & 4`.
- The decode idiom `(run_capped([...], cap, 2.0) or b"").decode("utf-8", "replace")` appears five times (951, 967, 994, 1120, 1132).
- `_netdir() == "/proc/net"` decides at 876, 992, 1076 and 1117, and every call re-reads `/proc/net/dev`, and `/proc/1/net/dev` inside the service's `PrivateNetwork`. One logger sample therefore makes three decisions (six small reads).
- `import ipaddress` sits inside two functions.
- `machine_id()` and `host_secret()` each walk the same `/etc/machine-id` → `/var/lib/dbus/machine-id` chain with the same regex (786-789, 1087-1090).

**Proposal.**
- Add `_ip_text(args, cap=16<<10, timeout=2.0) -> str`, `_prefix(mask) -> int`, and `lans = [n for n, host in nets if not host]`.
- Decide the namespace directory once per sample and pass it down. A sticky cache across samples is optional and the riskiest part; a per-sample memo is enough.
- Split `net_route` into `_egress(d, ip)`, `_subnet(routes, dev, gw)` and `_v6_of(d, devs)`.
- Add `_platform_id() -> (value, src)`, shared by `machine_id` (which hashes it) and `host_secret` (which returns it). Keep `host_secret`'s `lru_cache`.

**Risk, compatibility, migration.** Nothing persists, so there is no compatibility cost. The network identity is pinned by `tools/nettest.py`, `traffictest.py` and `netrestest.py` plus the epyc-1 `ss` fixtures; run them. The performance gain is negligible (about 0.1 ms per sample). This is for readability.

**Evidence.** 1013: `nets = ["%s/%d" % (dest, bin(int.from_bytes(bytes(int(x) for x in mask.split(".")), "big")).count("1")) for ... ]`, and 1016 repeats the expression for `lans`.

<a id="linux-5"></a>
## LINUX-5 · Linux installers: Python programs in shell strings, a duplicated guard, the layout written five times

- **Kind:** code-quality
- **Impact:** low
- **Effort:** M
- **Confidence:** confirmed
- **Files:** `linux/install.sh:38-45`, `linux/install.sh:49-55`, `linux/install.sh:89-95`, `linux/install.sh:119-125`, `linux/system.sh:7-10`, `linux/system.sh:20-36`, `linux/system.sh:63-74`, `linux/system.sh:103-110`, `linux/uninstall.sh:23-29`, `linux/uninstall.sh:30-60`, `linux/uninstall.sh:68-75`, `linux/oomphd.service:17`, `linux/oomphd.service:45`, `daemon/oomph.py:150-157`
- **See also:** ARCH-9 (the module list, which this finding first raised), LOGGER-9 (the macOS installer)

**Problem.**
1. Five Python programs live inside shell strings, where CI's `py_compile` and any 3.9-compatibility check never see them, and shell quoting limits how they can grow:
   - the link swap (`install.sh:89-95`)
   - the version stamp (119-125)
   - `own()` (`system.sh:26-35`)
   - `unit()` (64-73)
   - the first-sample wait (103-110)
2. `install.sh` and `uninstall.sh` share the root/HOME guard and the `OOMPH_INSTALL_ROOT` checks. They are close but not identical: the messages differ, and `install.sh` also checks `[ -d "$PFX" ]`.
3. The Linux layout is written in `oomph.PATHS['linux']`, again in `system.sh:7-10`, in `uninstall.sh:30-60`, in the units' hardcoded paths, in `oomph_net.SHARE_DIRS` and in `oomph.ALERT_SECRET`.

**Proposal.**
- (a) Add `linux/installer.py` (stdlib, 3.9-compatible) with subcommands `swap`, `stamp`, `own` and `unit`, called as `"$PY" -I "$HERE/linux/installer.py" own 0755 "$LOGS" "$OWNER"`. `unit` can import `PATHS` from the new code (`$NEW/oomph.py`) and fill `@LOG@`, `@LIBEXEC@` and the like, so the units and `PATHS` share one source.
- (b) Keep the first-sample wait out of (a), or run it from `$NEW`. It runs as `setpriv --reuid=oomphd` after `cd /`, and the checkout usually sits in a home folder that the oomphd account cannot read. So copy `installer.py` into the per-version libdir first and run it from there, or leave that one snippet inline.
- (c) Add `linux/guard.sh`, sourced by both scripts. Pass it the script name for the messages; `install.sh` keeps its extra `-d` check.
- The module manifest is [ARCH-9](arch.md#arch-9).

**Risk, compatibility, migration.** The installers run from a checkout, so no installed release is affected, and an older checkout's `uninstall.sh` keeps working. The units must keep `systemd-analyze security` at 2.5 or below (checked in CI). Diff the rendered units before and after, so templating changes nothing. `shellcheck -S error` on `linux/*.sh` (`build.yml:312`) must still pass with the sourced file.

**Evidence.** The guard text `case "${SUDO_UID:-0}${SUDO_USER:-root}" in 0root) ;;` and the RHOME lookup match at `install.sh:40-44` and `uninstall.sh:70-74` apart from the messages.

## Merged into other findings

| Id | Title | Verdict | Now part of |
|---|---|---|---|
| LINUX-7 | One `run_capped` for both backends, with keyword-only, explicit privilege and exit policy | confirmed | [LOGGER-8](logger.md#logger-8) |

## Refuted

- LINUX-2: system_memory: compute a host view or a cgroup view, then render once (no compute-then-overwrite)
- LINUX-6: KillWatcher: split the journal follower, the line classifier and the kill book, and share the classifier with oom_excerpt
- LINUX-9: Logger process scan: parse /proc/<pid>/status with one regex, reuse stat for ancestors, read vmstat once
