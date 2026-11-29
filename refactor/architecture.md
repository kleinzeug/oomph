# Architecture: the cross-cutting picture

This page draws together the module-boundary findings ([arch.md](arch.md)), the Swift/Python findings ([parity.md](parity.md)), and the themes that recur in the area docs. Its purpose is to show where the changes are heading, so that each single finding can be judged against the target. Part of the [refactor review](README.md) of oomph 1.15.7 (`6911615`).

## 1. The shape today

```
                 ┌──────────────── oomph.py (8.9k lines, run as __main__) ─────────────────┐
                 │ paths, LIMITS, validators, read_bounded/loads_untrusted                 │
                 │ sample wire projection · summary + 1,000-line HTML report               │
                 │ ledger v2 · history log · admission · root callers                      │
                 │ CLI commands · hook · MCP · doctor                                      │
                 └──┬─────────────┬──────────────┬───────────────┬──────────────┬──────────┘
        lazy import │  lazy       │ lazy + host  │ lazy + host   │ lazy         │ lazy
                    ▼             ▼              ▼               ▼              ▼
              oomph_darwin   oomphd.py      oomph_gpu      oomph_traffic   oomph_remote
              oomph_linux    (logger +      (copies all    (copies all     (--machine;
              (backends)     measuring)     host globals)  host globals)   rebinds globals)
                                │ import oomph   ▲              ▲
                                └────────────────┘ cycle         │
   oomph_top ──► oomph_view (import-free, pure)      oomph_net ◄─ oomph_sync ◄─ oomph_top
   oomph_ai, oomph_upgrade ──► import oomph (second copy when oomph.py is __main__)

   app/oomph.swift (10k lines) reads the same files and recomputes verdict, tiles,
   reservation merge and words, Linux tiles, event words and connect messages itself.
```

Every Python module imports `oomph` for a handful of names: `oomph_remote` uses 54 of them, `oomph_net` 42, `oomph_ai` 36, `oomph_top` and `oomphd` 26 each, `oomph_sync` 19. `oomph.py` in turn reaches into `oomphd` for measuring, and into the backends and the GPU/traffic parts lazily, to keep `oomph top` within its 40 MB budget and the hook light.

The structure has three weak points:
1. **Start-up.** Everything is started as a script, and nothing has bytecode.
2. **Module identity.** The same module can exist twice, and the bound parts hold snapshots of the host's globals.
3. **Formats and rules.** They are defined in parallel lists in several places, in both languages.

## 2. How the code is started

This is the largest lever in the review. The four ordered steps are one effort:

| Step | Finding | What changes | Gain on top of the previous step |
|---|---|---|---|
| 1 | [LOGGER-9](logger.md#logger-9) | The install's `compileall` runs visibly and verifiably, and CI asserts it after its real `sudo ./install.sh`. Today it fails silently, so no install on this Mac has a `__pycache__`. | Precondition; nothing else pays without it |
| 2 | [CLI-A-1](cli-a.md#cli-a-1) | `-I -S -X pycache_prefix=$PYC` on the command line of every installed macOS entry point (stamped shebang, plists, self-spawns, the `top` execv). `$PYC` is one root-owned folder, filled by `install.sh` after the final rename. Nothing in `oomph.py` sets a prefix. | Hook 163 → 97 ms; bare interpreter 27.8 → 14.4 ms; the start-up modules and the stdlib stop being compiled on every `-I` run |
| 3 | [ARCH-1](arch.md#arch-1) | A launcher `daemon/oomph` imports `oomph`, and the link, self-spawns and app point at it | Hook 97 → 56 ms; MCP server about 19 MB (live servers measure 33-45 MB today, so 14-26 MB less); ledger child −39 ms CPU per sample |
| 4 | [ARCH-2](arch.md#arch-2) | `build-app.sh` ships checked-hash bytecode in the bundle, whose processes run with no prefix | The app's engine and links import oomph's modules from bytecode; the stdlib still compiles there |

**Where bytecode lives.** Two rules decide everything. A prefix, once set, hides `__pycache__`. And the prefix tree is keyed by absolute path, so bytecode compiled before a rename or a bundle move is a miss. Hence one place per runner:
- **Installed macOS runs** (CLI, hook, MCP, `sudo`, the `nobody` ledger child, the logger, `top`, the share server) read the root-owned prefix.
- **Old callers that name `oomph.py` without the flag** read the install's `__pycache__`.
- **The moving app bundle** reads its own `__pycache__`, with no prefix.
- **Linux** reads `__pycache__` and the distribution's stdlib bytecode. Its shebang carries only one argument.
- **Tests and checkouts** are unchanged.

The full table is in [CLI-A-1](cli-a.md#cli-a-1).

The launcher has two contracts to respect:
- **Its shebang.** The launcher's checkout shebang is plain `-I`. The installers stamp the flags of CLI-A-1's table into it, and the launcher itself sets no prefix before `import oomph`.
- **MCP self-replace.** A running MCP server finds its upgrade by reading `VERSION = "…"` from the head of whatever its watch path resolves to, then execs that path. So the launcher must carry a stamped `VERSION` line, and the default watch path must be the link, not the versioned `oomph.py`.
- **Old callers.** `oomph.py` stays runnable for old app builds, old share plists and old alert units.

## 3. Module identity and binding

When `oomph.py` runs as `__main__`, any `import oomph` creates a second module object, with its own globals and exception classes. This happens in serve, share, remote, ai-*, upgrade, and through `oomphd` in ps, volumes and `check --measure`. A two-line alias near the top of `oomph.py` fixes it ([ARCH-3](arch.md#arch-3)), and the launcher makes the fix permanent.

Only after that can [ARCH-5](arch.md#arch-5) replace `oomph_gpu`'s and `oomph_traffic`'s `globals().update(vars(host))` with explicit imports and qualified reads of the globals that change at run time. Today `oomph_traffic` keeps a second handle `_H` for `LEDGER_DIR`, `LOG_DIR`, `_lock_wait` and `_quietly_leases`, by convention only.

**Rebindable globals.** `LOG_DIR`, `LEDGER_DIR`, `REMOTE`, `CLOCK_S`, `DAY_PAD`, `FULL_DIR` and `FULL_SPANS` are assigned from outside by `--machine` (`oomph_remote.py:787-815`), and once from inside a fetch callback. Any later module split must give them one owner module that everyone reads qualified ([MACHINES-10](machines.md#machines-10), [ARCH-7](arch.md#arch-7)). A facade re-export does not carry assignments, and bare-name reads inside `oomph.py` cannot be intercepted by properties.

## 4. Target dependency graph

The aim is a DAG of modest modules, not a rewrite of `oomph.py`. Each new module is justified by its own finding.

```
 pure, import-free leaves     oomph_records (merge rules, BRAND)   VIEW-7
                              oomph_machines (targets, links)      MACHINES-5
                              oomph_term / oomph_ports (view)      VIEW-1
                              oomph_proc (bounded children)        LOGGER-8
 platform                     oomph_darwin, oomph_linux  (+ KillWatcher on both, LOGGER-5)
 measuring                    oomph_measure (Meter, FullSpeed, Volumes, summaries)   LOGGER-4
 core                         oomph.py (paths, ledger, CLI, hook, MCP, doctor)
   lazily, by command         oomph_report (summary + HTML)                         CLI-A-4
                              oomph_gpu, oomph_traffic (explicit imports)           ARCH-5
 logger                       oomphd.py (Daemon, LedgerWorker, incident store)      LOGGER-6
 dashboard                    oomph_top → oomph_view → oomph_term/ports; oomph_machines only
```

The rules:
- **Imports.** Leaves import nothing from oomph. `oomph_measure` imports only paths and `loads_untrusted` from `oomph`. Nothing imports `oomphd`; its moved names stay reachable through the existing PEP 562 forwarder, for old MCP servers and tests.
- **`oomph top`.** It never imports `oomph_sync`, `oomph_net`, `oomph_gpu` or `oomph_traffic`.
- **Order.** The module list must stop being hand-kept first ([ARCH-9](arch.md#arch-9)). Every split adds a file to 8 lists today.

**Dropped for now.** A full split of `oomph.py` (ledger, MCP, doctor, alerts into their own modules). About 125 test monkeypatch sites and `ledgercompat`'s in-process tag loading make it expensive for no runtime gain ([ARCH-7](arch.md#arch-7)). Do the two cuts that pay (measure, report), and stop there until a prototype shows the test cost is small.

## 5. Formats and contracts

These are the interfaces other versions depend on. Every proposal in this set keeps them, or states the migration.

| Contract | Readers outside this version | Findings that touch it |
|---|---|---|
| `ledger.json` v2, `reservations.jsonl` | older writers (1.8.1+), older readers, mirrors, the app | CLI-B-1 (write cadence), CLI-B-3 (append mechanics); no format change |
| `current.json` | the app, `oomph top`, mirrors, older viewers | [PARITY-1](parity.md#parity-1) adds an optional `view` block; [NETGPU-8](netgpu.md#netgpu-8) a `stale` hint |
| `samples-*.jsonl`, mirror day files | the app and `oomph top` tail them by inode and offset | [MACHINES-1](machines.md#machines-1) appends instead of renaming, so the inode is kept; [ARCH-10](arch.md#arch-10) adds a `points-DAY.jsonl` slim projection beside each local day, which the chart readers would prefer, with the full parse as fallback until a minimum-logger floor exists |
| the sample wire projection (slim/full) and protocol v1 | older servers and clients | [ARCH-6](arch.md#arch-6): type the 1.15 fields now; per-field ingest and `PROTO = (1, 2)` before sending new fields |
| `events.jsonl`, `incident.json` | the app, `oomph top`, reports, mirrors | LOGGER-5 and LOGGER-6 keep kinds and fields byte-identical |
| the `VERSION = "…"` line in `oomph.py` | every released app, `install.sh`, doctor, MCP self-replace | [AI-UPGRADE-5](ai-upgrade.md#ai-upgrade-5) (stamp guard), [ARCH-1](arch.md#arch-1) (the launcher carries one too) |
| `build-app.sh`'s interface | every released app's in-app upgrade | [AI-UPGRADE-1](ai-upgrade.md#ai-upgrade-1) writes it down and tests the real script |
| `remote add --json`, `remote sync --json` | the bundled app (same version) | [PARITY-3](parity.md#parity-3) adds `message` |
| `tools.list` of the MCP server | Claude sessions | [NETGPU-9](netgpu.md#netgpu-9) keeps the schema byte-identical |

The sample's wire schema is the weakest of these. It is written four times: `SAMPLE_KEYS`, the `SLIM_*`/`FULL_*` blocks, `TYPED_*` in `oomph_remote`, and `gb_ok` in `oomph_sync`. The 1.15 network fields never reached the typed reader. The cheap fix is a selftest asserting that every field named in a wire block has a type. A declarative table is the later, optional step, and it must express today's special cases before any list is deleted.

## 6. One source of truth between the app and Python

The run's decision is single-sourcing over parity, but only where it can pay. The split:

| Stays in Swift (per frame, per pointer event, or UI only) | Moves to one Python producer |
|---|---|
| `TimeAxis` mapper and columns, `multires`, gaps, calm bands, stacks, band tops, net scale, selection, hover geometry, `LinuxTab.fits` (font measurement), colours, layout, tooltips | the capsule and its thresholds, the tile facts and words, the Linux tile matrix (ids and figures), the merged and retired reservations with their row words, the connect messages |

Two channels carry the Python side:
- **Per sample: a `view` block in `current.json`** ([PARITY-1](parity.md#parity-1)). The logger computes it for this Mac. The local sync recomputes it for every mirror, overwriting whatever the remote sent, so remotes on old versions cost nothing. The menu-bar chip reads it while the popup is closed, so a child process is not an option here.
  - **Gate:** a minimum-logger policy. An older root logger can persist until the user presses "Upgrade logger", so the Swift fallback stays until the app adopts a floor. The same floor would let readers drop the full-day fallback of [ARCH-10](arch.md#arch-10); decide the two together.
- **Per load: a dedicated child, `oomph view --serve`** ([PARITY-2](parity.md#parity-2)). It is started when the popup opens. It cannot be the sync engine, which is absent for single-machine users and handles commands inline. Row words depend on the selection and the clock, so the child must answer selection commands within a frame, or Swift keeps the short assemblers.
  - **Gate:** a prototype on the rows and merge group, measured for click latency and RSS. Until then the cheap steps carry the value: one Python merge ([VIEW-7](view.md#view-7)) and a stamp cache in the app ([APP-A-5](app-a.md#app-a-5)).

Some twins cannot move yet. Fix their divergences now and pin them better:
- event words: [PARITY-4](parity.md#parity-4), a bug in `oomph top`
- connect host parsing: [PARITY-3](parity.md#parity-3), a bug in the terminal
- mirror gaps: [PARITY-5](parity.md#parity-5), no vector
- the Linux tile comparison: [PARITY-6](parity.md#parity-6), heuristic matching

The harness itself should call production code only, and the app's vector runners should live in their own Swift file ([PARITY-8](parity.md#parity-8), [APP-A-8](app-a.md#app-a-8)).

**Dropped.**
- *The logger stamping event text into each `events.jsonl` line.* The app merges events per pixel before wording them, so per-line text cannot replace its table.
- *Generating Swift constants from Python* (PARITY-7, refuted).
- *Claiming the `merge` vectors go while the app still reads raw lines* (CLI-B-9, refuted).

## 7. Things kept by hand, and what replaces each

| List | Places | Replacement |
|---|---|---|
| shipped daemon modules | 8 (both installers, `build-app.sh`, two CI lists, `selftest`, `roottest`, `brandlint`) plus `README.md` | glob or `daemon/MANIFEST` with per-list exclusions, and a guard test ([ARCH-9](arch.md#arch-9)) |
| sample wire fields and types | 4 tables | the selftest guard now; a declarative table later ([ARCH-6](arch.md#arch-6)) |
| backend contract | `selftest`, `linuxtest`, darwin's docstring | one `CONTRACT` tuple in `oomph.py` ([LINUX-4](linux.md#linux-4)) |
| Swift source files | `build-app.sh`, `brandlint`, `selftest` | `app/*.swift` in all three ([AI-UPGRADE-1](ai-upgrade.md#ai-upgrade-1), [APP-B-1](app-b.md#app-b-1)) |
| per-resource rules in the ledger | 3-5 copies per rule | `_holds_besides` now ([NETGPU-3](netgpu.md#netgpu-3)); the phase split, then a kind table for text and CLI sites ([CLI-B-5](cli-b.md#cli-b-5)) |
| reservation switches | 2 copies | one `SWITCHES` table, and no string matching ([NETGPU-6](netgpu.md#netgpu-6)) |
