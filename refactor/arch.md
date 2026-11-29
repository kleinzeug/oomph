# Cross-cutting: module boundaries, lazy imports, formats

Scope: how the Python modules are started, how they import each other, and where the formats are defined. Part of the [refactor review](README.md); the narrative picture is in [architecture.md](architecture.md).

The Python side is a hub with spokes. `daemon/oomph.py` (8.9k lines) holds the paths, validators, ledger, admission, MCP, CLI, doctor and the HTML template. Every other module imports it. In return, `oomph.py` lazily imports `oomphd` (to measure), `oomph_remote`, `oomph_top`, and `oomph_gpu`/`oomph_traffic`, the last two through a `globals().update` host binding.

The biggest lever is how the hub is started, not how it is split. Every entry point runs `oomph.py` as a script:
- `/usr/local/bin/oomph`, the hook and MCP servers
- the logger's per-sample `_ledger-refresh` child
- `remote sync` / `_link`
- `serve`

Python never reuses bytecode for a script, and on this Mac the installs carry no bytecode at all ([LOGGER-9](logger.md#logger-9)). Four ordered steps fix it:
1. [LOGGER-9](logger.md#logger-9): make the install-time compile work, and make CI see it.
2. [CLI-A-1](cli-a.md#cli-a-1): a root-owned pycache prefix on the command line of every installed macOS entry point, filled after the final rename.
3. [ARCH-1](#arch-1): add a launcher.
4. [ARCH-2](#arch-2): ship bytecode in the app bundle, which runs with no prefix.

A prefix, once set, hides `__pycache__`, and it is keyed by absolute path. So each runner reads its bytecode from exactly one place. [CLI-A-1](cli-a.md#cli-a-1)'s table says which, and the four steps follow it.

Running as `__main__` also splits the module's identity in two ([ARCH-3](#arch-3)).

The second lever is the schemas. What a sample may carry is described in four parallel tables, and the remote reader's types have drifted from what the wire sends ([ARCH-6](#arch-6)). The module list is kept by hand in eight places ([ARCH-9](#arch-9)); every split proposed in this review adds to it. The third is the day format: five readers parse whole sample lines to chart a few figures ([ARCH-10](#arch-10)).

<a id="arch-1"></a>
## ARCH-1 · Start-up step 3: a launcher so `oomph.py` is imported from bytecode, never run as a script

- **Kind:** performance
- **Impact:** high
- **Effort:** M
- **Confidence:** confirmed. Measured by two reviewers and a verifier. The gain exists only where bytecode exists (see Depends on).
- **Files:** `daemon/oomph.py:1`, `daemon/oomph.py:2566-2580`, `daemon/oomph.py:6121`, `daemon/oomph.py:7076`, `daemon/oomph.py:8085-8192`, `daemon/oomph.py:8710-8721`, `daemon/oomph.py:8788-8796`, `daemon/oomph.py:8848-8861`, `daemon/oomph_sync.py:1944`, `daemon/oomph_sync.py:1967`, `daemon/oomph_sync.py:2549`, `daemon/oomph_net.py:2262`, `daemon/oomph_net.py:2412`, `daemon/oomph_net.py:2534`, `daemon/oomph_top.py:2058`, `install.sh:175`, `install.sh:184`, `linux/install.sh:149`, `linux/oomph-alert.service:15`, `app/oomph.swift:3055-3063`, `DESIGN.md:410`
- **Also covers:** CLI-B-2, LOGGER-2 (part 1, the child's compile), CLI-A-1 (part b, the launcher)
- **Depends on:** LOGGER-9 (installs must actually contain bytecode), CLI-A-1 (prefix for the stdlib, and the per-runner bytecode table), ARCH-9 step 2 (the installers take the launcher from the manifest or glob)
- **See also:** ARCH-2 (the app's `cliPath` switch waits for bytecode in the bundle)

**Problem.** `/usr/local/bin/oomph` is a symlink to `libexec/oomph/oomph.py`, so every caller runs the 8.9k-line module as `__main__`:
- the Claude hook after every Bash command, and `oomph check`
- each MCP server (one per Claude session)
- `serve --stdio` and `serve --inetd`
- the app's `remote sync` engine and its `_link` children
- the logger's `_ledger-refresh` child on every sample: every 30 s, every 5 s under pressure, while anything is reserved (`oomph.py:7076`)
- `_ledger-call` for every root caller (6121)

Python never caches a script's bytecode, so the compile (about 46-48 ms on `/usr/bin/python3` 3.9.6) runs on every start. The memory it touches stays in long-lived processes' arenas. `DESIGN.md:410` already records this for `oomph top`, which alone is fixed, with `_importable()` plus an `execv` (8788-8796, 8848-8856). `-B` on the children only stops writing bytecode; reading still works.

**Proposal.** Add a launcher, `daemon/oomph` (no `.py`, mode 755). Its shebang in the checkout is plain `-I`. `install.sh` stamps [CLI-A-1](cli-a.md#cli-a-1)'s flags into it on macOS (`-I -S -X pycache_prefix=$PYC`), and `linux/install.sh` stamps `$PY -I` into it, as it does for `oomph.py`. The launcher sets no prefix itself, so `import oomph` reads from wherever CLI-A-1's table puts that runner's bytecode: `$PYC` on a macOS install, and `__pycache__` on Linux and in the bundle.

```python
#!/usr/bin/python3 -I
VERSION = "dev"   # stamped like oomph.py, see below
import os, sys
sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import oomph
sys.exit(oomph.main(sys.argv[1:]) or 0)
```

Then:
0. Add the launcher to every module list ([ARCH-9](#arch-9)); ARCH-9 step 2 lands first, in the same wave. It has no `.py` extension, so an `oomph*.py` glob or guard must name it explicitly. ARCH-9's wave-0 guard already allows `daemon/oomph` by name.
1. Point `/usr/local/bin/oomph` (`install.sh:175`) and `~/.local/bin/oomph` (`linux/install.sh:149`) at `$LIB/oomph`.
2. Add one helper, `self_argv(*a) -> [PY, "-I", "-B", *PY_FLAGS, os.path.join(HERE, CMD), *a]`, where `PY_FLAGS` is CLI-A-1's helper that passes on the parent's own `-S` and `-X pycache_prefix` (so `$PYC` on a macOS install, nothing in the bundle, a checkout or on Linux). Use it at every self-spawn: `oomph.py:2566-2580` (alert unit, `systemd-run`), 6121, 7076, 8150, 8178 (MCP selfcheck and exec); `oomph_sync.py:1944`, 1967, 2549; `oomph_net.py:2262`, 2412, and the share plist at 2534; `oomph_top.py:2058`. Also the app's `cliPath` (Resources/oomph) once ARCH-2 ships bytecode there.
3. Keep `if __name__ == "__main__"` in `oomph.py`, and extend the `top` execv to the long-lived commands (`mcp`, `remote sync`/`_link`, `serve`), so old registrations still shed the compile memory.
4. Make the MCP hot upgrade work through the launcher:
   - `_SelfReplace` reads `VERSION = "…"` from the first 16 KB of whatever `realpath(watch)` resolves to, and the hand-over execs that real path again (8085-8180). The launcher must therefore carry its own stamped `VERSION` line; `install.sh`, `build-app.sh` and `tools/version.sh` stamp it. Running 1.15.7 MCP servers then keep upgrading by exec'ing the launcher with `mcp --resume-fd … --watch …`.
   - The default watch is `os.path.abspath(__file__)` (`_mcp_resumed`, 8192). Under the launcher that is the versioned real directory's `oomph.py`, a file no install ever swaps, so new servers would silently never upgrade. Take the default watch from `sys.argv[0]` (the link), or have the launcher pass it.
5. `_registered_path()` (8710-8721) compares `realpath(candidate)` with `realpath(__file__)`. It must accept the launcher's realpath, or `setup-claude` falls back to registering `oomph.py`.

Once nothing runs `oomph.py` directly any more (old app builds, old share plists, old alert units), this retires `_importable()` and the `top` execv, the `sys.modules.setdefault(CMD, …)` calls ([ARCH-3](#arch-3)), and most of the 11 `if HERE not in sys.path` blocks ([CLI-B-10](cli-b.md#cli-b-10)).

**Risk, compatibility, migration.** `oomph.py` must stay runnable. Older app builds' `cliPath`, the existing `local.oomph.share` plist until the next `share reload`, `oomph-alert.service` until reinstall, and any hand-written registration name it directly; they keep working, only slower. Registrations made through `/usr/local/bin/oomph` (the case on this Mac) pick up the launcher with no edit to `settings.json` or `~/.claude.json`. Version stamping and the app's `VERSION = "…"` regex (`app/oomph.swift:2886-2892`) keep reading `oomph.py` as well. Bytecode is per interpreter version, so a different `python3` falls back to source, which is no worse than today. Frozen-release tests run old tags' `oomph.py` directly and are unaffected.

Migration: ship the launcher and relink in one release, with `doctor` reporting a hook or MCP command that names `oomph.py`. Regenerate the share plist and alert unit on install. Switch the self-spawns in the same release or the next.

**Evidence.** The installs have no bytecode: none of the installed `/usr/local/libexec/oomph-*` versions has a `__pycache__` (checked independently by four verifiers). The original ARCH-1 text assumed `install.sh:127`'s compile works; it does not on this Mac.

So all of the following were measured on scratch copies compiled with `compileall`, on macOS 27.2 with `/usr/bin/python3` 3.9.6, under `oomph run --reserve 2G`, with temporary `OOMPH_LEDGER_DIR`/`OOMPH_STATE_DIR`:

| Measurement | As a script | Imported from bytecode |
|---|---|---|
| `hook`, wall time (CLI-A-1 verifier, median of 7; with the stdlib prefix of CLI-A-1 in both columns) | 97 ms | 56 ms |
| `check --json`, wall time (n=10) | 184 ms | 137 ms |
| `_ledger-refresh`, wall time (n=20) | 132 ms | 91 ms |
| `_ledger-refresh`, user CPU for 10 runs | 1.15 s | 0.76 s |
| MCP server after initialize + memory_check + reservations, phys_footprint (scratch copy) | 52 MB | 19 MB |
| `oomph.py version` (verifier) | 0.12 s, 55.7 MB max RSS | 0.08 s, 21 MB max RSS |

- `_ledger-refresh` saves about 39 ms of CPU per sample, about 110 s of CPU a day at 30 s intervals.
- The five MCP servers running on this Mac measure 33-45 MB phys_footprint each, not the scratch copy's 52 MB. So the live saving is about 14-26 MB per server, not 33 MB.
- Importing from source with no bytecode gives 53 MB, so the whole gain comes from bytecode and none from the launcher by itself.

<a id="arch-2"></a>
## ARCH-2 · Start-up step 4: ship checked-hash bytecode in the app bundle, which runs with no prefix

- **Kind:** performance
- **Impact:** medium
- **Effort:** S
- **Confidence:** confirmed for the missing bytecode and its cost. Plausible for signing: one build must confirm that `codesign --verify --deep --strict` and `spctl -a` still pass with `__pycache__` inside `Contents/Resources`.
- **Files:** `build-app.sh:30-35`, `app/oomph.swift:2743-2749`, `app/oomph.swift:3055-3058`, `daemon/oomph_sync.py:1944`, `daemon/oomph_sync.py:1967`, `daemon/oomph_upgrade.py:158-167`
- **Also covers:** AI-UPGRADE-3 (part 2, compileall in `build-app.sh`)
- **See also:** ARCH-1 (most of the gain comes with the launcher)
- **See also:** AI-UPGRADE-1 (`build-app.sh` is a frozen interface)

**Problem.** The app runs the CLI bundled in its Resources (`cliPath`, `app/oomph.swift:3055`) for `remote sync --json` (the engine, alive while the popup is open plus 60 s), for reports, upgrades and AI, and, through the engine, for every `_link` child. `build-app.sh:30-35` copies `daemon/*.py`, stamps `VERSION`, chmods and signs, but never compiles. Every spawn passes `-B`. That is right, because otherwise Python would write into the signed bundle, but it also means no bytecode ever exists there. Each start therefore compiles `oomph_sync` (2.6k lines), `oomph_net` (2.9k), `oomph` (8.9k) and the rest from source.

**Proposal.** In `build-app.sh`, after the copy and the VERSION stamp and before `codesign`:

```sh
/usr/bin/python3 -I -m compileall -q --invalidation-mode checked-hash "$R"
```

Checked-hash bytecode does not depend on file mtimes surviving the copy into `/Applications`, and it stays safe against a hand-edited `.py` in the bundle, at the cost of hashing each source. Have `doctor` or a CI check confirm that the bundle's `cpython-XY` tag matches `/usr/bin/python3`; otherwise the bytecode is silently ignored. Combined with ARCH-1's launcher in Resources, the engine and links start from bytecode for oomph's own modules.

This works only for runs with no pycache prefix, which is why the bundle row of [CLI-A-1](cli-a.md#cli-a-1)'s table passes none. A prefix hides `__pycache__`, and it is keyed by absolute path. The in-app upgrade runs `build-app.sh` into a staging folder, and `installUpgrade` then moves the bundle over `Bundle.main.bundleURL` ([AI-UPGRADE-1](ai-upgrade.md#ai-upgrade-1)). Prefix bytecode cannot follow that move; a relative `__pycache__` can. The cost: the stdlib still compiles from source at each engine, `_link` or report start (about 66 ms for an import set the size of the hook's). The engine lives while the popup is open plus 60 s, so this is paid per popup opening, not per sample.

*The alternative, an owner decision.* The app passes a per-user prefix to its own spawns (`~/Library/Caches/oomph/pyc`, filled by the spawns themselves, so without `-B`). That covers the stdlib too and makes this finding unnecessary. In exchange, the cache refills once after each upgrade's move, and the cache is writable by the user, which is no escalation, because it feeds only that user's own processes. Recommended: ship this finding first, and measure the engine's start before deciding.

**Dropped.** `--invalidation-mode unchecked-hash` (the original proposal). It would let a stale `.pyc` win over an edited `.py`.

**Risk, compatibility, migration.** Bytecode is valid only for the interpreter version that built it (3.9.x from CI's `/usr/bin/python3`); a Mac with a different `/usr/bin/python3` falls back to compiling, as today. The bundle grows by about 1-2 MB. `codesign` must run after `compileall` so the new files are signed. Old apps run the newest `build-app.sh` during in-app upgrade, so the step must not need tools they do not check (`python3` is already required). No format cost.

**Evidence.** Emulating the engine (run `oomph.py` as a script, then import `oomph_sync` and `oomph_net`) from a copy without `__pycache__`: 175-186 ms and 56.4 MB RSS, against 116-119 ms and 53.4-54.2 MB with bytecode. That is about 60-70 ms and 3 MB per engine or link start, before ARCH-1. With ARCH-1, it is the precondition for the engine's roughly 35 MB drop. `grep compileall build-app.sh` finds nothing.

<a id="arch-3"></a>
## ARCH-3 · One module identity: `__main__` and `oomph` load as two copies in serve, share, remote, ai-*, upgrade, ps, volumes and `check --measure`

- **Kind:** architecture
- **Impact:** medium
- **Effort:** S
- **Confidence:** confirmed for the second copy (by `-X importtime`). No path was found where an exception from the second copy escapes `main()`'s handlers, so that part is a latent risk, not an observed failure.
- **Files:** `daemon/oomph.py:111`, `daemon/oomph.py:2809-2817`, `daemon/oomph.py:5083-5089`, `daemon/oomph.py:8836-8884`, `daemon/oomph_net.py:58`, `daemon/oomph_sync.py:46`, `daemon/oomphd.py:28`, `daemon/oomph_ai.py:23`, `daemon/oomph_upgrade.py:23`
- **Also covers:** CLI-A-2 (the duplicate-copy part), AI-UPGRADE-3 (part 1, the alias)
- **See also:** ARCH-5 (must come after this), CLI-B-10 (`_sibling` loader helper)

**Problem.** Run as a script, `oomph.py` is `__main__`. Every submodule does `import oomph`, which loads a second copy unless `sys.modules` was aliased first. Only `_rmod()` (5087) and the `top` branch (8861) alias it.

These routes load a second copy:
- the `upgrade`, `ai-check`/`ai-report`, `serve`, `share` and `remote` branches (8836-8884)
- `_daemon_module()` (2809), which imports `oomphd`, which runs `import oomph`; this route serves `ps`, `check --measure`, `volumes`, a logger-less `resources` and the MCP server's cpu path

The two copies have separate globals (`_plat`, `_lock_wait`, `LOG_DIR`, `REMOTE`, caches) and separate `LedgerError`, `Unsupported` and `UsageError` classes. Today they agree only because both compute their globals from the same environment.

The concrete costs:
- In the app bundle, which has no bytecode (ARCH-2), every `remote sync` engine and `_link` compiles the 8.9k-line module twice: about 46 ms more, plus its memory, for as long as the engine lives.
- Installed, the second copy costs about 1.3 MB of allocations from bytecode.
- `cmd_ai_report` reads `oomph.REMOTE`, and works only because `--machine` went through `_rmod` first.

**Proposal.** Put this two-line stopgap right after the imports (about `oomph.py:111`), and delete the two scattered `setdefault` calls:

```python
if __name__ == "__main__":
    sys.modules.setdefault(CMD, sys.modules[__name__])
```

`CMD` is fixed as `"oomph"` (105). ARCH-1 later makes this permanent, because `oomph` is then always imported under its own name.

Add a self-test that runs `oomph.py serve --stdio`, `remote list` and `ps` under `-X importtime` and asserts that no line ends in `| oomph` (only `__main__` may appear).

**Dropped.** The claim that `oomph_net.py:1122` shows a `LedgerError` escaping. It raises and catches the same copy's class.

**Risk, compatibility, migration.** The alias is what `_rmod` and `top` already do in production. Tests import `oomph` normally and are unaffected. `ledgercompat` loads old tags under other module names, so it is unaffected too. Before any later split, check that no `tools/*.py` loads `oomph.py` under another name through `spec_from_file_location`; that would create copies again. Nothing changes on disk.

**Evidence.** `-X importtime` shows a second `oomph` imported under `oomph_sync` for `remote list --json`, under `oomph_upgrade` for `upgrade check --json` (45.7-48.5 ms), and under `oomph_net` for `share status`. `oomph.py:8861`: `sys.modules.setdefault(CMD, sys.modules[__name__])` appears only in the `top` branch, plus 5087 in `_rmod`.

<a id="arch-9"></a>
## ARCH-9 · The shipped module list is kept by hand in eight places: one manifest and a guard test

- **Kind:** code-quality
- **Impact:** medium
- **Effort:** S
- **Confidence:** confirmed. All eight lists agree today, because each was edited by hand in the same commits.
- **Files:** `install.sh:116-118`, `build-app.sh:30-31`, `linux/install.sh:100`, `.github/workflows/build.yml:38`, `.github/workflows/build.yml:241`, `tools/brandlint.py:35-38`, `tools/selftest.py:1689-1691`, `tools/roottest.py:54-55`, `README.md:923`
- **Also covers:** TESTS-10, AI-UPGRADE-10, LOGGER-9 (part 2), LINUX-5 (part a)
- **See also:** every module split in this review (ARCH-1, CLI-A-4, LOGGER-4, LOGGER-8, MACHINES-5, NETGPU-7, VIEW-1, TOP-8)

**Problem.** Each of the 14 daemon modules is named in:
- `install.sh` and `build-app.sh`'s `cp`
- `linux/install.sh` (12 names; leaves out `oomph_darwin.py` and `oomph_ioreport.py` by design)
- CI's `py_compile` list and bundle check
- `brandlint`'s `PY` tuple
- `selftest`'s `flat_source`
- `roottest`'s code copy (leaves out `oomph_ai` and `oomph_upgrade` by design)

`README.md:923` documents the list as well. `git log -S` shows that adding `oomph_traffic.py` (87451c9) and `oomph_gpu.py` (a81e236) each touched all of them in one commit.

A missed entry fails late: a lazily imported module (`_T()`, `_G()`, `oomph_view`) gives an ImportError on an installed machine at first use. It can also fail silently: `brandlint` stops linting the file, or `roottest` stops copying it. Every split proposed in this review adds a file.

**Proposal.**
1. **(Wave 0.)** First, with no installer change: a selftest guard that parses each list (the shell ones by regex) and asserts that it equals `set(daemon/oomph*.py)`, plus `daemon/oomph` when that file exists, minus that list's declared exclusions. A missed entry then fails at once with a clear message. Naming the launcher now keeps the guard green when [ARCH-1](#arch-1) adds it, instead of failing on an extension-less file it does not know.
2. **(Wave 2, before ARCH-1.)** Then switch the consumers to a glob or a manifest. The glob `oomph*.py` misses [ARCH-1](#arch-1)'s extension-less launcher `daemon/oomph`, so name it explicitly (or use the manifest):
   - `install.sh` must glob `"$SRC"/oomph*.py`, because it also runs from an app bundle's Resources, where the modules sit flat next to it.
   - `linux/install.sh` uses the same glob minus an explicit `oomph_darwin.py oomph_ioreport.py`.
   - `build-app.sh`, CI's `py_compile` (its daemon part; it also lists `tools/*.py`), `brandlint` and `flat_source` use the glob.
   - Use a `daemon/MANIFEST` file with a platform column (macos, linux, bundle, rootcopy) only if the per-list exclusions grow beyond a line each. Then ship it in the bundle's Resources too.

**Risk, compatibility, migration.** A stray `daemon/oomph_scratch.py` would ship under a glob; the guard catches it in CI. Older bundles carry their own `install.sh` lists, and a newer `install.sh` globbing a newer bundle is consistent. The CI step "Old upgraders build this commit" runs v1.6.2/v1.8.1's `upgrade build` against main's `build-app.sh`, which works as long as any manifest is read relative to the script's directory. No runtime or format cost.

**Evidence.** `git grep oomph_gpu.py` hits `install.sh:117`, `build-app.sh:31`, `tools/brandlint.py:38`, `tools/selftest.py:1691`, `tools/roottest.py:55`, `.github/workflows/build.yml:38` and `:241`, and `linux/install.sh:100`. The Linux lint (`build.yml:313`) and toptest's minute (`toptest.py:2685`) already glob the folder.

<a id="arch-6"></a>
## ARCH-6 · The sample's schema is written in four tables that have drifted: type the 1.15 fields now, one declarative table later

- **Kind:** architecture
- **Impact:** medium
- **Effort:** S (first step), L (one table)
- **Confidence:** confirmed for the drift. No reader crash was found; the readers are defensive.
- **Files:** `daemon/oomph.py:480-536`, `daemon/oomph.py:586-650`, `daemon/oomph.py:4672-4677`, `daemon/oomph.py:6986-6987`, `daemon/oomph.py:7150`, `daemon/oomph_net.py:303-313`, `daemon/oomph_net.py:413-420`, `daemon/oomph_net.py:566-568`, `daemon/oomph_remote.py:32-92`, `daemon/oomph_sync.py:168-228`, `daemon/oomph_traffic.py:1316`, `tools/selftest.py:1464`
- **Also covers:** MACHINES-6
- **See also:** PARITY-1 (adds a `view` block to `current.json`), CLI-A-4 (where the wire projection should live)

**Problem.** What a sample may carry is defined in four places:

| Table | What it defines | Where |
|---|---|---|
| `SAMPLE_KEYS` | keep, drop or full per top-level key; a self-test fails on an unknown key (`selftest.py:1464`) | `oomph.py:480-492` |
| `SLIM_BLOCKS`/`FULL_BLOCKS`/`FULL_LISTS`/`FULL_POOLS`/`FULL_DAEMON`/`FULL_MACHINE` | the wire projection, used by `slim_sample` and `full_sample` | `oomph.py:493-536` |
| `TYPED_INT/NUM/STR/STRS/DICT/LIST/NEEDS/CURRENT` | what the remote reader may rely on | `oomph_remote.py:32-50` |
| `gb_ok`, plus `Ingest.row` and `clean` | the ingest bounds | `oomph_sync.py:168-228` |

The typed reader was never extended for 1.15. `net`, `pools`, `hot`, `gap`, `stall`, `net_names`, `top_net`, `down`/`up`, `scope.host_pressure`, `gpu.unified`, `gpu.mem_limit_est` and `cgroup_kills` all fall through to `_retype`'s catch-all (`oomph_remote.py:91`: any finite scalar, string or bool passes). That is why `oomph_traffic` re-validates the net block itself.

`gb_ok` also rejects a whole row when any `*_gb` is out of range. That has frozen the format: the comments at `oomph.py:496-499` and `507-509` say disks and the day's network GB "stay home". For disks the blocker is mirrors older than 1.9.1 (`DISK_GB`). For the day's network GB, even the current `gb_ok` bounds `net.*_gb` by 16×RAM.

On the ledger side, `LEASE_V2`/`RECORD_V2` already reuse `oomph.V2_LEASE`/`V2_RECORD` (`oomph_net.py:311-313`), so that part has one source.

**Proposal.**
1. **(S, now).** Extend `TYPED_*` for the 1.15 network and pools fields and for `hot`, `gap`, `stall`, `net_names`, `top_net` (with `TYPED_NEEDS`), `down` and `up`. Extend the existing self-test at `selftest.py:1464` so that every field named in `SLIM_BLOCKS`, `FULL_BLOCKS`, `FULL_LISTS`, `FULL_POOLS` and `FULL_DAEMON` must have a `TYPED_*` class. This closes the drift and stops it recurring. [PARITY-1](parity.md#parity-1)'s `view` block in `current.json` is classified `drop` in `SAMPLE_KEYS` (never on the wire), so it needs no `TYPED_*` entry. If it ever joins a `FULL_*` block, this guard requires one for each of its fields.
2. **(M, when a new field needs it).** Per-field ingest. A field that is out of range is dropped and counted; the row is kept. Negotiate before sending new fields: `PROTO = (1, 2)`, where a v2 client says it drops per field, and the server sends disks and network GB only when the negotiated version is 2 or later. Negotiation already exists (`oomph_net.py:566-568`).
3. **(L, optional).** A pure `oomph_schema.py` (stdlib, no imports from `oomph`) with one table per record kind, e.g. `{"net": Block(wire="slim", since="1.15.0", fields={"down_mbps": NUM, "if": Str(32, wire="full")})}`, from which `slim_sample`, `full_sample`, `typed_sample`, `lease_out`/`record_out`, `VIEW_FIELDS` and the `V2_*` validators are derived.

   The table must express the special cases the projections carry today: `_scalar` cuts, `user` typed by its parent, the scope/linux host-RAM bounds, and disks' `DISK_GB`. Before deleting any old list, prove byte-equal output over the fixtures (`topfixture`, `mirrorfixture`, `nettest`).

**Risk, compatibility, migration.** Step 1 makes `typed_sample` stricter, so a garbled value in a 1.15 net field that passes today would be dropped. That is the intent. Show with the golden fixtures that legitimate samples from 1.9.1 to 1.15.7 survive unchanged. Mirrors already on disk are re-read through `typed_sample`; they need no migration.

For step 2: older mirrors (1.14 and earlier) keep rejecting whole rows, so new fields may only go to clients that negotiated v2.

For step 3: the wire format must not change; byte-equality pins it. The `ledgercompat` frozen-release tests exercise the ledger validators and must stay green.

**Evidence.** Probe on `/usr/bin/python3` 3.9.6: `typed_sample({'t':1e9,'net_names':'x','top_net':[{},{'pid':'1','down':'fast'}],'top':[{},{'pid':'1'}],'pools':[1],'net':5})` returns `net_names 'x'`, `top_net [{}, {'down':'fast'}]`, `pools [1]` and `net 5` unchanged, while `top` is filtered. `TYPED_LIST` (`oomph_remote.py:45`) has 13 names and lacks `net_names` and `top_net`; `FULL_LISTS` (`oomph.py:518-529`) has both. Commit aa05492 (1.15.4) documents an earlier drift: until 1.15.3 only `gb` of a reservation travelled.

<a id="arch-10"></a>
## ARCH-10 · Readers parse whole 7.7 KB sample lines to chart about 15 numbers: a slim projection of each local day, written once

- **Kind:** performance
- **Impact:** medium
- **Effort:** L
- **Confidence:** plausible. Added in the review revision; it was raised from TOP-2's step 3 and not checked by a separate verifier. The per-reader costs are the cited findings' figures. The slim size and parse time below were measured on one real day. To settle it: prototype the writer in `oomphd`, then time `oomph top`'s 14-day open and one server `samples` page against the sidecar.
- **Files:** `daemon/oomph.py:586-650`, `daemon/oomphd.py:1622`, `daemon/oomphd.py:1651`, `daemon/oomph_top.py:169-202`, `daemon/oomph_top.py:944-946`, `daemon/oomph_top.py:1510-1521`, `daemon/oomph_net.py:625-657`, `daemon/oomph_net.py:1053-1110`, `daemon/oomph_ai.py:81-85`, `app/oomph.swift:2315-2372`
- **Depends on:** the minimum-logger policy of PARITY-1 (for dropping the full-parse fallback; not for shipping the writer)
- **See also:** TOP-2 (its step 3 now lives here; steps 1-2 are the reader-side fixes), APP-A-4 (the app's double decode), MACHINES-3 (server pages), AI-UPGRADE-8 (`Logs`), PARITY-1 (the same "logger writes once, readers stop recomputing" pattern)

**Problem.** A local `samples-DAY.jsonl` line carries about 7.7 KB: about 3.6 KB of `top`, 1.2 KB of `claude` and 0.8 KB of `groups`. Most readers want only the chart's figures, and each pays for the whole line, on its own schedule:
- **`oomph top`** parses about 2.5 s of CPU per 14-day open of this Mac's tab, and again on returning to it after more than 60 s ([TOP-2](top.md#top-2)). Mirror tabs re-parse too, but their rows are already slim (below), so they cost about a tenth.
- **The app** decodes each local day line by line, twice where the off layout is on: 105-160 ms per 2,880-line day of 4 KB lines ([APP-A-4](app-a.md#app-a-4), reviewer figures).
- **The share server** parses every row of two or three whole days per `samples` page: 1.18 s for 83 rows, 81 % of it in `loads_untrusted` ([MACHINES-3](machines.md#machines-3)).
- **The AI `Logs` tool** re-reads whole days for every sub-window ([AI-UPGRADE-8](ai-upgrade.md#ai-upgrade-8)).
- **The report** reads whole days as well. It also needs the process lists, though, so only its chart part would gain.

TOP-2 placed the fix last, as an L step inside one reader's finding. It is a cross-cutting format decision, so it is weighed here with the minimum-logger policy instead.

Mirrors are not the target. A mirror's day already holds the slim rows that came over the wire: on this Mac, the newest full mirror days average 717 and 879 B per line, and parse in 20 ms for 2,867 lines.

**Proposal.**
1. The logger also appends `slim_sample(s)` to `points-DAY.jsonl` beside each local day, at the same moment it appends the full line, and compresses it with the day. Use the existing projection, not a new list of chart keys, so there is no fifth schema ([ARCH-6](#arch-6)). It is exactly what a `samples` page sends, and it holds every figure the chart reads.
2. Readers prefer the sidecar for a day when it exists and is at least as long, in time, as the day file, and fall back to the full parse otherwise. These readers are `oomph top`'s `Day.add`, the app's local history load, the server's `samples` pages (after the same `slim_sample` pass, which is idempotent on its own output; check that with a self-test), and `Logs` for its chart figures.
3. Retention follows `samples-*` (`oomph_sync`'s file lists and the pruning). Mirror sync does not ship sidecars.

**Risk, compatibility, migration.** Older loggers write no sidecar, and a root logger can stay old until "Upgrade logger". So the full parse stays as the fallback until the app and `top` adopt the same "logger ≥ X" floor as [PARITY-1](parity.md#parity-1). Decide both together. The writer costs one more `json.dumps` of an 800-byte dict per sample and about 2.4 MB a day before compression. The sidecar is root-written in the log folder, so readers treat it as untrusted, as they treat the day file. If a sidecar line is missing or broken, that reader falls back to the full day file. Older readers ignore the new file. TOP-2 step 2's per-user cache becomes unnecessary for local days once the sidecar exists, which also keeps `top`'s "writes only top.json" rule.

**Evidence.** Review revision, one real day (`samples-2026-11-28.jsonl.gz`, 2,938 lines), `/usr/bin/python3` 3.9.6. The mean full line is 7,660 B, and the mean `slim_sample` line is 815 B. `json.loads` of the whole day takes 190 ms; of the slim lines, 23 ms.

<a id="arch-5"></a>
## ARCH-5 · `oomph_gpu` and `oomph_traffic` bind to the host by copying its globals once: make the binding explicit

- **Kind:** architecture
- **Impact:** low
- **Effort:** M
- **Confidence:** confirmed. No bare stale use exists today; the invariant is held by convention only.
- **Files:** `daemon/oomph_gpu.py:11`, `daemon/oomph_gpu.py:846-863`, `daemon/oomph_traffic.py:26-27`, `daemon/oomph.py:4069-4106`, `daemon/oomph.py:3162-3190`, `daemon/oomph_remote.py:787-815`, `tools/ledgercompat.py:105-135`
- **Also covers:** NETGPU-1, CLI-A-2 (the globals-copy part)
- **Depends on:** ARCH-3
- **See also:** CLI-A-9 (validator renames belong in the same pass)

**Problem.** `_G()` and `_T()` set `sys.modules["oomph_gpu_host"]` and `["oomph_traffic_host"]` to `oomph`. The part modules then start with `globals().update((k, v) for k, v in vars(sys.modules["oomph_traffic_host"]).items() ...)`, which copies all of `oomph.py`'s roughly 565 names. They actually use 54 (traffic, 8 of them stdlib modules) and 37 (gpu).

Two hazards follow, plus some oddities:
- **Snapshots.** A host global rebound later is stale in the part. Rebinding happens to `LOG_DIR`, `LEDGER_DIR`, `REMOTE`, `CLOCK_S`, `FULL_DIR` and `FULL_SPANS` (`oomph_remote.py:787-815`), to `_lock_wait` (the hook, `_ledger-refresh`), and to tests' `oomph.X = …` patches. `oomph_traffic` therefore keeps a second handle, `_H`, and must remember to write `_H.LEDGER_DIR`, `_H.LOG_DIR`, `_H._lock_wait` and `_H._quietly_leases` (nine sites).
- **Shadowing.** Seven host names are defined again in the part with another meaning:
  - `quota_low(s)` takes a sample in `oomph.py:2993`, but `quota_low(q)` takes a quota dict in traffic
  - the same holds for `network_info`, `public_sample`, `run_env`, `run_argv` and `_when`
  - `_gpu_parts` in gpu

  Most host versions are deliberate facades that delegate to the part. Nothing calls one expecting the other.
- **Oddities.** `oomph_gpu.py:850-862` reaches itself through the host's loader (`_G().parse_gpu`). 25 of `oomph_gpu`'s 28 entry points are underscore-named but called from outside.

**Proposal.**
1. After ARCH-3 makes `oomph` a single module, replace the copy with explicit binding: `import oomph as H` and qualified access for anything rebound (`H.LEDGER_DIR`, `H._lock_wait`), plus a literal `from oomph_traffic_host import (ADVICE_FIELDS, BRAND, ...)` (or `from oomph import (...)` once the alias is gone) for constants that never change. A missing name then fails at import, and linters can follow it. An AST script produces the name list.
2. Add a selftest check that the part's own top-level names and the host's do not intersect. That catches new shadowing at almost no cost.
3. Optional: rename the shadowing part-side implementations (traffic `quota_low` → `quota_is_low`, `network_info` → `network_object`, `run_env`/`run_argv` → `net_run_env`/`net_run_argv`; drop traffic's `_when` for `when_text`, which differs only for absurd timestamps). Replace `_G().x` with `x` inside `oomph_gpu`.

**Risk, compatibility, migration.** Before ARCH-3, `import oomph` in a part would bind a second copy when `oomph.py` runs as `__main__`. It would then read the default `_lock_wait` instead of the 0.25 s the hook sets, or `LOCK_WAIT_TICK_S` for `_ledger-refresh` (`oomph.py:7091`, `7732`): a real behaviour change, so ARCH-3 comes first.

- **Tests:** tests call `T.network_info` (`quotatest.py:475`, `traffictest.py:981`), so renames need a one-release alias or test edits. Tests that patch `oomph.X` start working correctly; none relies on the stale copy.
- **ledgercompat:** `_tag_helper` changes rather than disappears. Frozen tags up to 1.15.7 still bind through `*_host`. For later tags, a part doing `import oomph` would bind to the checkout's `oomph`, so the helper must temporarily install the tag's module as `sys.modules["oomph"]` while it loads the tag's part.
- **Formats:** no file or wire format changes.

**Evidence.** `oomph_traffic.py:27`: `_H = sys.modules["oomph_traffic_host"]   # for the host's names that change after import (_lock_wait)`. AST counts as stated. `_H.` reads at `oomph_traffic.py:791, 793, 808, 876, 895, 986, 1323, 1480, 1780`. Import cost of the laziness: `_T()` about 8 ms, `_G()` 0.2-0.5 ms.

<a id="arch-7"></a>
## ARCH-7 · `oomph.py` is an 8.9k-line hub: cut only the two pieces that pay, defer the rest

- **Kind:** architecture
- **Impact:** low
- **Effort:** XL (full split); the two recommended cuts are L and M
- **Confidence:** plausible. Whether a full split pays for itself is a judgment call; prototype cut 2 and count the test edits it forces before going further.
- **Files:** `daemon/oomph.py:968-1973`, `daemon/oomph.py:2415-2780`, `daemon/oomph.py:4186-5944`, `daemon/oomph.py:5945-7758`, `daemon/oomph.py:7759-8700`, `daemon/oomph.py:2809-2816`, `daemon/oomphd.py:24-52`, `tools/ledgercompat.py:95-110`
- **See also:** LOGGER-4 (cut 1), CLI-A-4 (cut 2), MACHINES-10 (rebindable globals), ARCH-9 (manifest first)

**Problem.** One file holds:

| Section | Lines |
|---|---|
| paths and versions, untrusted-input readers, sample projection, incident summary | — |
| HTML/JS/CSS report template | 968-1973 (1,006 lines) |
| Linux alert hooks | 2415-2780 |
| ledger (formats, history, admission) | 4186-5944 |
| root callers and commands | 5945-7758 (1,814 lines) |
| MCP | 7759-8280 |
| doctor | 8281-8700 |

Every module imports it for a handful of names: `oomph_remote` uses 54 distinct `oomph.*` names, `oomph_net` 42, `oomph_ai` 36, `oomph_top` and `oomphd` 26 each, `oomph_sync` 19. The layering is circular: `oomphd` imports `oomph`, and `oomph` lazily imports `oomphd` to measure. The split is not a speed win: from bytecode, `oomph` costs about 3 ms of its own against about 55 ms total; the rest is the stdlib.

**Proposal.** Do only two cuts:
1. Move `measure`, `summarize_procs`, `Volumes` and `Meter` out of `oomphd` into `oomph_measure` ([LOGGER-4](logger.md#logger-4)). This breaks the cycle.
2. Move the report (`summarize`, `render_html`, `incident_html` and the template) into `oomph_report` ([CLI-A-4](cli-a.md#cli-a-4)). It has the fewest test patches.

Before any further cut, give the rebindable globals (`LOG_DIR`, `LEDGER_DIR`, `REMOTE`, `CLOCK_S`, `FULL_DIR`, `FULL_SPANS`, `DAY_PAD`) one owner module that everyone reads qualified, and set them in one place ([MACHINES-10](machines.md#machines-10)). Otherwise `oomph_remote`'s rebinding silently stops reaching moved code. Defer the ledger split.

**Risk, compatibility, migration.**
- **Tests:** test monkeypatching is the main cost. About 125 `oomph.X = …` sites (selftest about 75, reporttest 13, linuxtest 9, traffictest 7, roottest 6, and others) patch names that would be read in another module after a split. A facade re-export does not carry assignments.
- **ledgercompat:** it loads `git show TAG:daemon/oomph.py` in-process. For tags after a split it must load the tag's whole `daemon/`, preferably in a subprocess.
- **Running processes:** they are safe, because versioned install directories (`install.sh:5-13`) keep old MCP servers importing their own version.
- **Order:** do [ARCH-9](#arch-9) first.

**Evidence.** Section line counts from `oomph.py`'s `# ----` markers. `-X importtime`: `oomph` total 56 ms, self 3.1 ms.

## Merged into other findings

| Id | Title | Verdict | Now part of |
|---|---|---|---|
| ARCH-4 | The hook loads the measuring backend and scans the whole process table on every Bash command, though the documented boundary says it reads only | confirmed | [CLI-B-1](cli-b.md#cli-b-1) |
| ARCH-8 | Ledger-merge rules are copied between oomph.py and the 'pure' oomph_view.py (MERGE_KEEP, QUEUE_STALE_S, _key, the merge loop) | confirmed | [VIEW-7](view.md#view-7) |
