# CLI, ledger, MCP, hook (second half)

Scope: lines 4500-8916 of `daemon/oomph.py` (about 4.4k lines). This half holds:
- the ledger: validators for the v2 formats, file I/O, the evaluator, reserve, amend and release
- the root-to-user child and the history log
- the CLI commands, the hook, the MCP server and doctor

Part of the [refactor review](README.md).

The security-minded file handling is careful and well documented. The costs sit in two places.

**The hot paths do much more than they need to.**
- Every hook, `oomph check`, MCP `memory_check` and `oomph run` refresh takes the lock, scans the process table twice and rewrites `ledger.json` ([CLI-B-1](#cli-b-1)).
- Every history append re-parses, re-validates and rewrites the whole log under the lock, once per lease ([CLI-B-3](#cli-b-3)).
- Every `oomph` command recompiles the 8.9k-line script. That is now [ARCH-1](arch.md#arch-1) and [CLI-A-1](cli-a.md#cli-a-1).

**The code is organised by step rather than by resource.** CPU and disk are handled inline, while GPU and network go through 55 hand-wired `_G()`/`_T()` hooks. Rules that should be one rule are written three to five times, and they have drifted. The demonstrable drift, `amend --cpu 0` refused on a cores+GPU lease, is [NETGPU-3](netgpu.md#netgpu-3).

The order of the levers:
1. The observer path writes only when something changed (CLI-B-1).
2. Batched history appends, with numbering in the writer only (CLI-B-3).
3. A phase split of `_evaluate`, then a resource-kind table for the textual sites ([CLI-B-5](#cli-b-5)).

All measurements were taken under `oomph run --reserve 2G` with a temporary `OOMPH_LEDGER_DIR`/`OOMPH_STATE_DIR`. Some of the reviewer's runs used Homebrew `python3` 3.14 and may have left gitignored `cpython-314` files in the review worktree's `daemon/__pycache__`. Later runs used `-X pycache_prefix`.

<a id="cli-b-1"></a>
## CLI-B-1 · Observers (hook, check, `memory_check`, `oomph run`'s refresh) import the backend, scan the process table twice and rewrite `ledger.json` on every call

- **Kind:** performance
- **Impact:** high (raised from medium in the review revision: it runs on every hook call and starts a logger child per sample, which is high on the README's scale)
- **Effort:** M
- **Confidence:** confirmed (cProfile, inode changes, code). One point is unsettled: whether the hook also loads `oomph_traffic` through `_public_recs` when the ledger's history holds a network grant. CLI-A-3 saw it in an import trace against the live ledger; NETGPU-7's verifier, on a fixture without network records, did not. Settle it with `-X importtime` of `hook` against a temporary ledger whose history holds one network grant.
- **Files:** `daemon/oomph.py:92-111`, `daemon/oomph.py:1026`, `daemon/oomph.py:2794-2806`, `daemon/oomph.py:3192-3232`, `daemon/oomph.py:3797`, `daemon/oomph.py:3864`, `daemon/oomph.py:5007-5011`, `daemon/oomph.py:5092-5129`, `daemon/oomph.py:5928-5932`, `daemon/oomph.py:6165-6175`, `daemon/oomph.py:6366-6382`, `daemon/oomph.py:6888-6937`, `daemon/oomph.py:7030-7038`, `daemon/oomph.py:7628-7632`, `daemon/oomph.py:7705-7756`, `daemon/oomphd.py:807-816`, `daemon/oomphd.py:900-905`, `daemon/oomph_remote.py:437-439`, `daemon/oomph_top.py:616`, `daemon/oomph_sync.py:780-788`
- **Also covers:** CLI-A-3, ARCH-4
- **Depends on:** CLI-B-5 part (a), splitting `_summarize_state` out of `_evaluate`, for the early exit
- **See also:** MACHINES-4 (what each rewrite costs every remote viewer), ARCH-1 and CLI-A-1 (start-up cost, which dominates the hook's wall time)

**Problem.** `cmd_hook` runs after every Bash command and sets `_lock_wait=0.25`, with a comment saying "the hook only reads the ledger" (7732). The `plat()` docstring (2794-2797) says code that reads logs, the hook's ledger reads included, imports no native code. In practice the hook path, which `check` and MCP `memory_check` share, does this:
1. `checked_verdict` calls `holder_for()` (3215) before it knows whether any lease exists. `holder_for` imports the backend (`oomph_darwin`, with `ctypes`, `plistlib` and `socket`) and scans every process to find the calling session's root.
2. `coordination` then runs `_decide_inputs`, which scans every process again (6174, on every OS).
3. `with Ledger() as L:` (6908) calls `_ledger_dir(create=True)` (5103), so an observer creates shared state, and takes the exclusive lock.
4. `Ledger.__exit__` always writes `ledger.json` through `_replace` (5122): a new file renamed over the old one, so a new inode. `_replace` imports `secrets` for an 8-byte name (about 3 ms).

That rewrite has knock-on effects:
- Every Bash call in every session serialises on the lock. When a writer holds it, the hook waits 0.25 s and then drops the coordination part of its verdict.
- The root logger's `LedgerWorker` skips its `_ledger-refresh` child only while `ledger.json`'s (inode, size, mtime) is unchanged (`oomphd.py:902`). The hook changes the inode, so while any agent is busy the logger spawns that child at almost every sample. The logger's own refresh returns early without the lock when nothing is reserved (`refresh_ledger`, 7035), so the hook's write is the cause.
- The share server's ledger mark is the file stamp, so each rewrite also sends every remote viewer a ledger round trip ([MACHINES-4](machines.md#machines-4)).

`oomph.py` also imports `html` (for one `_html.escape` at 1026), `gzip`, `heapq` and `datetime` at module top, though the hook uses none of them.

**Proposal.**
1. **One lazy, memoised process table.** Share it between `holder_for` and `_evaluate`, filled on first need. The table is used only per lease (`_evaluate` 5743, 5746), so with no leases the hook never scans, and with leases it scans once instead of twice. Have `cpu_reservable` (3797) and `disk_reservable` (3864) answer from `sys.platform`, or skip when there are no leases; otherwise the backend import only moves into `coordination`. On macOS, the non-empty case can use an ancestor-only walk (`sysctl KERN_PROC_PID` per ancestor), as Linux already does with `collect_procs(only={pid})`.
2. **Early exit.** No ledger directory, or no leases in an unlocked `read_ledger()`, means no lock, no create, and an answer from the unlocked read. `coordination` must then build free_gb, margin, cpu and disk room without `_evaluate`, which needs `_summarize_state` split out first ([CLI-B-5](#cli-b-5) part a).
3. **Write only when something changed.** Keep the bytes read in `__enter__`, and in `__exit__` compare the serialised ledger with the whole `state` block masked. `state` carries `t`, free_gb, available_gb, reserved_gb and cpu_idle, which change on almost every evaluation, so masking only `state.t` would almost never skip a write. Refresh `state` on a heartbeat.
4. Use `os.urandom(8).hex()` in `_replace` and `_hook_save` instead of importing `secrets`.
5. Have the hook skip `_public_recs` and history entirely; it prints no history.
6. Move `import html, gzip, heapq` (and `datetime`, if `-X importtime` shows nothing on the hook path formats a time) into the functions that use them. Moving `threading` saves nothing on 3.9, because `subprocess` imports it.
7. Fix the comment at 7732. Add a self-test: `hook` with an empty ledger and a running logger imports no `oomph_darwin`/`oomph_linux` (`-X importtime`).

**Risk, compatibility, migration.** The observer's write is what retires dead holders, grants waiting requests and clears stale advice when no logger runs (`_advice_stale` relies on "the next oomph call"). Write-if-changed still evaluates and still writes whenever anything changed, so it keeps all of that.

The real cost is the `state` block. With no leases, `refresh_ledger` returns early, so after this change `state` would be refreshed only by writers and could be hours old. These readers rely on it:
- `oomph_remote.remote_coordination` (437-439) prefers the mirrored `st['free_gb']` and `margin_gb` over the mirror's current sample.
- `oomph_top`'s `load_reservations(with_state)` reads free_gb and margin_gb (`oomph_top.py:616`).
- The state is mirrored to other machines (`oomph_sync.py:780-788`).

These readers must prefer the current sample's figures when `state.t` is older than the sample, and older readers will keep trusting a stale free_gb. Alternatively, keep refreshing `state` from the logger tick on a slow heartbeat even with no leases. Decide which before shipping (3).

The format is unchanged. The `ledgercompat` frozen-release tests pin the format, not the write cadence. Lazy process resolution changes nothing when leases exist. A per-ancestor `sysctl` walk must give the same session root as `_session_root` on a full table; selftest fixtures cover session roots.

**Evidence.** cProfile of a cold in-process `hook` with a fresh logger sample (verifier): body 27 ms.
- `holder_for`: 17-19 ms, of which the backend import is 10 ms and one process scan about 6 ms (493 processes)
- `coordination`: 8 ms (the second scan)
- `Ledger.__exit__`: 3 ms (all of it the `secrets` import)

The inode of `ledger.json` changes on every hook (318120011 → 318120012). Wrapping `collect_procs` shows two full scans per hook (4.8 ms and 2.2 ms). Under `-X importtime` with an empty temporary ledger, `hook` loads `oomph_darwin` (18 ms cumulative) and `html` (15 ms cumulative, `html.entities` 4.4 ms).

The saving per Bash call is about 12-25 ms, plus one avoided logger child per 30 s sample while agents are active. The start-up cost ([CLI-A-1](cli-a.md#cli-a-1)) dominates the hook's wall time.

<a id="cli-b-3"></a>
## CLI-B-3 · Each history-log append re-reads, re-validates and rewrites the whole log under the lock, once per lease

- **Kind:** performance
- **Impact:** medium (lowered from high in the review revision: on the real log an append costs about 40 ms, not 0.25-0.3 s; the 8 MB cap bounds the worst case at about 0.5 s)
- **Effort:** M
- **Confidence:** confirmed in the code. The per-record cost is the reviewer's, on a synthetic 4.8 MB log, and was not re-run by the verifier. The real log's size and record count were measured in the review revision (Evidence).
- **Files:** `daemon/oomph.py:4198`, `daemon/oomph.py:5132-5138`, `daemon/oomph.py:5172-5176`, `daemon/oomph.py:5184-5207`, `daemon/oomph.py:5243-5276`, `daemon/oomph.py:5360-5395`, `daemon/oomph.py:5733-5737`, `daemon/oomph.py:5925`, `daemon/oomph.py:6618-6631`, `daemon/oomph.py:6854`, `daemon/oomph.py:6966-6983`, `daemon/oomph.py:7009-7027`
- **See also:** VIEW-7 (the merge loop readers share)

**Problem.** Because of the hard-link concern (5244-5251), `_append_history` never appends. Instead it:
1. reads the newest 8 MB (`LIMITS['history']`, 4198)
2. runs `loads_untrusted` and `_valid_finished` on every line, only to decide whether to carry each line through byte for byte
3. rewrites the whole file

It runs once per retired lease inside `_retire` (5393), in the after-boot loop (5735), for an evaluation's grant records (5925), and once per amend (6854). So `release all` with N leases rewrites the log N times, while it holds the lock that the hook waits 0.25 s for and the logger's tick 1.0 s for.

Readers pay a similar cost. `read_history` parses and validates every line for `reservation_history` (MCP, CLI), `ledger_view` (`oomph top`) and `mirror_reservations`. `reservation_history` also calls `read_ledger()` twice (6971, 6974).

When `ledger.json` is missing or invalid, every unlocked `read_ledger()` parses the whole log through `_history_max_seq`, just to continue a numbering that a reader never uses. That includes `refresh_ledger` in each logger tick and `_quietly_leases`, and `doctor`'s fix text even says `rm ledger.json`.

**Proposal.**
1. **(a) Batch.** `_retire` and `_evaluate` queue records on the held `Ledger` (`self.pending`), and `Ledger.__exit__` flushes them in one rewrite. When the log is missing, the seeding branch (5264-5268) runs once per flush, not once per record.
2. *(b), a byte-level rewrite, is dropped (see Dropped). The writer keeps validating every line it carries.*
3. **(c) Tail scan for readers.** Readers with `since` scan from the tail backwards. The scan cannot stop at the first `t < since - slack`, because `reservation_history` and `_view_records` merge first and filter after. The earlier grant and edit records of a key are what `MERGE_KEEP` exists for. So keep scanning while keys seen so far still lack their grant record, or use a slack of at least the longest lease lifetime. The gain is in `reservation_history`'s default 24 h; `ledger_view` reads the whole 14 days anyway.
4. **(d) Writer-only numbering.** Call `_history_max_seq` only in `Ledger.__enter__` (the writer), never in `read_ledger()`. Fix the double `read_ledger()` in `reservation_history`.

**Dropped.** *(b), a byte-level rewrite that parses only the head and copies the rest as bytes.* The original said that every reader validates already. That is false for the pinned 1.8.1 reader (see Risk). A variant that validates only bytes not yet validated, keyed by the `(ino, size, mtime)` of the last rewrite, was considered too. It needs a tamper-proof place for that stamp, which a `drwxrwxrwx` folder does not have. A forged or restored stamp would also leave a planted line in the log for good, where today the next append removes it. At about 40 ms per append on the real log, the gain does not pay for that.

**Risk, compatibility, migration.** No format change. The 1.8.1-1.8.3 writers, which append under the same lock, and the app, which reads the tail itself, are unaffected. Batching changes only when records reach the file within one locked section, not their content or order.

Not every reader skips a malformed line, so the writer must keep scrubbing. v1.8.1's `read_history` catches only `ValueError` and then calls `rec.get(...)`. A valid JSON line that is not an object, such as `[1]`, raises `AttributeError`, and a string `ended` raises `TypeError` in the `>= since` comparison. Anyone can plant such a line: `/Users/Shared/oomph` is `drwxrwxrwx` and `reservations.jsonl` is mode 0666. Today's writer removes it at the next append, which is why (b) is dropped.

Add a `ledgercompat` case that pins the scrub: a log with a `[1]` line and a record whose `ended` is a string, appended to by this version and then read by 1.8.1's `read_history` without an exception. Run the frozen-release tests in `ledgercompat.py`, which exercise mixed writers.

**Evidence.** Reviewer's synthetic `reservations.jsonl`: 12,000 records (6,000 grant+end pairs, 4.8 MB) in a temporary ledger, `/usr/bin/python3` 3.9.
- `release all` of one lease: 0.41-0.51 s, against 0.17 s with a 700-byte log. That is about 0.25-0.3 s per append, about 25 µs per record.
- `release all` of 3 leases: 0.94 s.
- cProfile: `_append_history` 0.58 s, of which `loads_untrusted` 0.31 s and `_valid_finished` 0.23 s.
- `reservations --history`: `read_history` 0.57 s.
- With `ledger.json` missing, `reserve` spent 0.577 s of 0.675 s in `_history_max_seq`.

The real log on this Mac (review revision, by `stat` and a count): `/Users/Shared/oomph/reservations.jsonl` holds 842 records, 314 KB, over 7.1 days. At the 14-day window that is about 1,700 records and about 0.6 MB. At about 25 µs per record, an append costs about 40 ms under the lock, and `release all` of N leases about N × 40 ms. The 8 MB `LIMITS['history']` cap bounds the worst case at about 20,000 records, about 0.5 s.

<a id="cli-b-5"></a>
## CLI-B-5 · Split `_evaluate` (230 lines) into phases, then drive the per-kind text sites from a resource-kind table

- **Kind:** architecture
- **Impact:** medium
- **Effort:** M (phase split); L (kind table for text and CLI sites); XL (admission through the table, optional)
- **Confidence:** confirmed for the problem. The phase split is a safe, behaviour-preserving refactor. Admission through a shared fit/grant contract is unproven: write the GPU and network fit/grant calls side by side in the proposed signatures first. If either needs extra arguments or another order, keep admission hand-wired.
- **Files:** `daemon/oomph.py:4069-4106`, `daemon/oomph.py:4809-4864`, `daemon/oomph.py:5487-5525`, `daemon/oomph.py:5689-5701`, `daemon/oomph.py:5711-5942`, `daemon/oomph.py:6208-6364`, `daemon/oomph.py:6478-6597`, `daemon/oomph.py:6790-6823`, `daemon/oomph.py:7201-7220`, `daemon/oomph.py:7333-7348`, `daemon/oomph.py:7557-7572`, `daemon/oomph_gpu.py:25-879`, `daemon/oomph_traffic.py:2023-3186`
- **Also covers:** NETGPU-2
- **See also:** NETGPU-3 (the amend drift this structure caused), CLI-B-1 (needs part a), CLI-B-8

**Problem.** Every function that touches a lease has its own branch per resource. CPU and disk are inline. GPU and network are reached through lazy module hooks: 31 distinct `_T()` and 24 distinct `_G()` functions at 66 call sites from line 4500 on.

The two modules expose about 20 mirrored hooks under different names, for example:

| Hook | GPU | Network |
|---|---|---|
| switch text | `oomph_gpu.py:25` | `oomph_traffic.py:2043` |
| parts | 131 | 2160 |
| fit | 214 | 2359, 2390 |
| grant | 255 | 2410 |
| charge | 307 | 2531 |
| amend | 661 | 2885 |
| record text | 732 | 2773 |
| flag text | 769 | 2754, 3069 |

`lease_need`, `weighable`, `advice_flags`, `flag_advice`, `_record_vector`, `_brief`, `_available`, `_status`, `reserve`, `amend`, `_fmt_brief`, `cmd_release`, `cmd_reservation_history` and `cmd_run`'s end line each repeat the "is there a cpu / disk / gpu / net part" chain. Adding the network (1.15) meant touching about 30 places, and nothing checks that all of them were made.

`_evaluate` (5711-5942) mixes seven phases in one function:
1. boot retirement
2. holder and expiry retirement
3. normalisation and slots
4. usage charging
5. admission per pool
6. grant bookkeeping
7. the state summary

**Proposal.**
1. **(a) Phase split, M, no behaviour change.** Cut `_evaluate` into `_retire_gone(L, procs, now)`, `_charge(L, s, procs, rated, now)`, `_admit(L, s, now)` and `_summarize_state(L, ...)`, each under 60 lines. This is where most of the value per cost lies, and it is a prerequisite for [CLI-B-1](#cli-b-1)'s early exit.
2. **(b) Kind table for the textual and CLI sites, L.** Add `KINDS = (("gpu", _G, has_gpu, "gpu_reservations"), ("net", _T, has_net, "net_reservations"))`, and give both modules the same fixed hook names: `parts`, `need`, `opts`, `mcp_args`, `switch`, `rec_text`, `brief`, `brief_text`, `flag_text`, `wait_text`, `run_env`, `status`, `amend`. Turn `_fmt_brief`, `flag_advice`, the history line, `run`'s env, MCP arg checks, the switch refusals and `oomph resources` into loops over the kinds present. A kind's module is still imported only when a lease or flag has that kind.
3. **(c) Admission, optional, XL.** Only if the side-by-side check above works out. GPU fit picks a card before the `_behind` check, `net_prepare` runs before `lease_need`, and `net_rehome` re-homes. That ordering is load-bearing, so a loop over kinds may end up with per-kind branches inside the loop.

**Dropped.** Moving the ledger (lines about 4490-7220) into `oomph_ledger.py` now. Tests rebind module globals on `oomph` (`oomph.LEDGER_DIR = …` 28×, `oomph._sample_override = …` 31×), and the bound modules copy the host's globals at import ([ARCH-5](arch.md#arch-5)). Re-exporting names would not carry those rebinds. Deferred to [ARCH-7](arch.md#arch-7).

**Risk, compatibility, migration.** No format change: the same `res` entries are read and written. The risk is regression in admission order and in the blocked/hold semantics (02 §6.4). Do (a) under the existing tests, then (b) hook by hook, with `ledgercompat.py`, the selftest ledger sections, `gputest`, `netrestest` and `quotatest` (which pin the wording) as the safety net. Frozen-release compatibility is unaffected, because it runs old tags' code.

**Evidence.** `awk 'NR>=4500' daemon/oomph.py | grep -o "_T()\.[a-z_]*" | sort -u | wc -l` gives 31, and 24 for `_G()`. `_status` 6279-6280: `nm, c, dk, need, gp = no_memory(r), _cpu_of(r), _disk_of(r), lease_need(r), _gpu_parts(r) or None; np_ = _net_parts(r) or None`, then `if c or dk or gp or np_:` three times.

<a id="cli-b-6"></a>
## CLI-B-6 · One process-tree walker and one definition of a lease's watched trees, instead of five walkers

- **Kind:** code-quality
- **Impact:** low
- **Effort:** S
- **Confidence:** confirmed for the duplication. The disagreement between kinds is latent: no writer sets `watch_also` or `watch_names` today.
- **Files:** `daemon/oomph.py:4530`, `daemon/oomph.py:4638`, `daemon/oomph.py:4673`, `daemon/oomph.py:5341-5409`, `daemon/oomph.py:5528-5604`, `daemon/oomph.py:5766-5781`, `daemon/oomph_gpu.py:290-304`, `daemon/oomph_gpu.py:350-373`, `daemon/oomph_traffic.py:2493-2506`, `daemon/oomph_traffic.py:2560-2584`, `tools/ledgercompat.py:238-239`
- **Also covers:** NETGPU-5

**Problem.** Five identical stack-and-seen depth-first walks over `children` exist: `_tree_gb` (sums `fp`), `_tree_cpu` (sums `cpu`), `_tree_w` (sums `w`), `oomph_gpu._tree_pids` and `oomph_traffic._trees`. `find_session` (3128-3135) and `oomphd.py:150-157` have another shape (no seen-set, member lists) and stay as they are. "Grants watching the same tree share its load in grant order, the last takes the rest" is written for memory (5774-5781), cores (5539-5549) and GPU utilisation and memory (`oomph_gpu.py:354-355`, `366-367`). Disk uses a different rule per pool (`u = min(got, own writes, the pool's drop, what is left)`).

The roots also differ by kind. Memory, cores and disk walk only `watch`. GPU walks `watch` plus `watch_also`. The network also walks processes named in `watch_names`. The schema comment (4530) calls those fields "more trees charged to it". No code in `daemon/`, `app/` or `tools/` writes them (only the validator and `ledgercompat`'s fixtures), so every kind charges the same trees in practice today.

**Proposal.** Add `lease_roots(r, procs)` (one definition of watch, `watch_also` and `watch_names`), `tree_pids(procs, children, roots) -> set` and `tree_sum(procs, pids, field, hi)`, and compute each grant's pid set once per evaluation. `_charge_cpu`, the memory loop, `_charge_disk`, `_charge_gpu` and `charge_net` use them; `charge_net` keeps its per-pid version. A `share_in_order` helper is optional: it saves about two lines per site and must keep memory's growth-over-baseline and GPU's per-field rounding.

Write down whether `watch_also` and `watch_names` apply to every resource. That decision can be made now, before any writer sets the fields, at no compatibility cost.

**Risk, compatibility, migration.** The walk is pure, so the refactor is safe under the existing tests. No format change. No performance gain worth noting, since the trees are small.

**Evidence.** `_tree_gb`, `_tree_cpu` and `_tree_w` differ only in the summed field (`stack, seen, tot = [root], set(), 0` … `stack.extend(children.get(x, []))`). `oomph_gpu.py:304`: `return [r.get("watch")] + [w["pid"] for w in r.get("watch_also") or () if ...]`. `oomph_traffic.py:2495-2498` adds `watch_names`. `oomph.py` 5538, 5587 and 5773 use only `r.get("watch")`.

<a id="cli-b-7"></a>
## CLI-B-7 · Two different `_ids` functions share one module namespace; record and segment shapes are built in several places

- **Kind:** code-quality
- **Impact:** low
- **Effort:** S
- **Confidence:** confirmed. Nothing is broken today; the shadowing is a trap.
- **Files:** `daemon/oomph.py:4627-4629`, `daemon/oomph.py:4672-4673`, `daemon/oomph.py:4903-4931`, `daemon/oomph.py:5228-5240`, `daemon/oomph.py:5360-5395`, `daemon/oomph.py:5913-5916`, `daemon/oomph.py:5965-5991`, `daemon/oomph.py:6565-6567`, `daemon/oomph.py:6828-6837`, `daemon/oomph_net.py:1121`
- **See also:** MACHINES-7 (`_hook_save` and the shared atomic writer)

**Problem.**
1. `_ids` is defined twice. Line 4627 is the pool-id-list validator, captured into `V2_LEASE` at import (`"waiting_on": _ids, "hold": _ids`, 4672-4673). Line 5965 is the uid/gid resolver, which silently rebinds the name. `oomph_net.py:1121` calls `oomph._ids(*oomph._child_user())` and gets the resolver only because of definition order. Any later `_ids(x)` validator call below 5965, or a reorder, breaks quietly.
2. `_retire` hand-builds the ledger.json history entry (5377-5387) and then calls `_record(r, 'end', ...)`, which builds the same eleven fields again (5230-5238).
3. The segment-amounts comprehension appears in `reserve`, `_evaluate`'s grant and `amend`.
4. `_valid_lease` and `_valid_finished` carry identical segment blocks.

**Proposal.** Rename the validator to `_pool_ids` and the resolver to `_uid_gid`, and update `oomph_net.py:1121` (or keep an `_ids = _uid_gid` alias for one release). This is the part with real value. Optionally: let `_retire` derive its entry from one `_finished(r, outcome, end)` builder, and add `_seg_amounts(res)` and `_valid_segments(src, out)`. `_hook_save` is not a drop-in for `_replace` (it uses a path in `/tmp` and mode 0600, while `_replace` writes into the ledger directory at 0666); it belongs to [MACHINES-7](machines.md#machines-7)'s shared writer.

**Risk, compatibility, migration.** Pure refactors with no format change. `ledgercompat.py` pins the record shapes and catches a missing field.

**Evidence.** `grep -n "_ids(" daemon/oomph.py`: definitions at 4627 and 5965 and one call at 5991; a grep for `\b_ids\b` finds no other use.

<a id="cli-b-10"></a>
## CLI-B-10 · Command dispatch and sibling loading are hand-rolled several times

- **Kind:** simplification
- **Impact:** low
- **Effort:** S
- **Confidence:** confirmed
- **Files:** `daemon/oomph.py:2809-2817`, `daemon/oomph.py:4069-4094`, `daemon/oomph.py:4426-4456`, `daemon/oomph.py:5083-5089`, `daemon/oomph.py:8085-8113`, `daemon/oomph.py:8809-8912`
- **See also:** ARCH-3 (the `__main__` alias), ARCH-1 (after which most `sys.path` inserts go)

**Problem.** `_main` is a 30-branch if-chain. `if HERE not in sys.path: sys.path.insert(0, HERE)` appears 11 times. It is needed because `-I` keeps the script's directory out of `sys.path`. `_rmod`, `_daemon_module`, `_G` and `_T` each carry their own cache variable (`_oomphd`, the one-element lists `_GPU_MOD` and `_TRAFFIC_MOD`) and their own `sys.modules` alias. `read_config` and `_stamped` both open the directory with `O_NOFOLLOW`, open the file at that dir fd, and fstat both for owner and mode.

**Proposal.**
- One `_sibling(name, host=None)` with a single cache dict. It inserts `HERE` once, applies [ARCH-3](arch.md#arch-3)'s `__main__` alias, and sets the `*_host` alias before importing when asked; `oomph_gpu` and `oomph_traffic` need that alias until [ARCH-5](arch.md#arch-5) lands.
- A dispatch table, `COMMANDS = {"check": cmd_check, ..., "top": ("oomph_top", "cmd_top"), "serve": ("oomph_net", "cmd_serve")}`, keeping the special cases (top's re-exec, `--machine`, version) explicit. It holds names, not modules, so `oomph top`'s 40 MB budget still never imports `oomph_gpu` or `oomph_traffic` eagerly.
- One `_open_owned(path, owner, cap, nlink1=False)`, returning bytes or None. `read_config` also requires `st_nlink == 1` and a size cap, while `_stamped` reads a head of `MCP_HEAD_CAP` bytes, so these are parameters.

**Risk, compatibility, migration.** Pure refactor. Import order and aliases matter for the top budget. No format change.

**Evidence.** `grep -c "if HERE not in sys.path" daemon/oomph.py` gives 11. `read_config` 4432-4454 and `_stamped` 8091-8111 share the same open/fstat/owner/mode sequence.

<a id="cli-b-8"></a>
## CLI-B-8 · The reservation-history filter is a five-way if-chain, and the GPU/network kwargs splat is pasted three times

- **Kind:** simplification
- **Impact:** low
- **Effort:** S
- **Confidence:** plausible. To settle the printer part, diff the part rendering of `cmd_release` (7382-7393), `cmd_run`'s end line (7638-7651), `cmd_reservation_history` (7448-7458) and `cmd_reservations` (7490-7493). If they differ only in separators and order, one `_parts_words` is worth it; if they differ in which fields they show, it is not.
- **Files:** `daemon/oomph.py:7326-7363`, `daemon/oomph.py:7366-7396`, `daemon/oomph.py:7399-7436`, `daemon/oomph.py:7439-7493`, `daemon/oomph.py:7544-7652`, `daemon/oomph.py:7943-7993`
- **See also:** CLI-B-5 (b), after which both become loops over kinds

**Problem.** The pattern `**dict({"gpu": gpu, "vram": vram, "gpu_device": card} if gpu is not None or vram is not None else {}, **net)` is pasted at 7353 and 7600, with an amend variant at 7970-7974. The `reservation_history` resource filter is a five-way if-chain (7981-7991). Four printers put a finished reservation's parts into words, and each new kind must be added to all four.

**Proposal.** A `RES_FILTER = {"cpu": ..., ...}` table for the history filter. One helper for the GPU/network kwargs used by `cmd_reserve` and `cmd_run`. One `_parts_words(h, short)` only if the settle step above shows the printers differ only in layout.

**Dropped.** The rounding point: `round(float(x), 2) or float(x)` sits inside `reserve()` (6503) and `amend()` (6731, 6737), so it is already normalised once per entry point. Also dropped: schema-driven MCP type checks. `_mcp_args` already drives `required` and `additionalProperties` from the schema, and the rest saves about five lines.

**Risk, compatibility, migration.** CLI output strings are pinned by selftest text assertions; keep the words identical. No format change.

**Evidence.** The same dict-splat at 7353 and 7600; the history filter at 7981-7991.

## Merged into other findings

| Id | Title | Verdict | Now part of |
|---|---|---|---|
| CLI-B-2 | Every oomph command, the hook and each ledger child recompile the 8.9k-line oomph.py, because it runs as a script | confirmed | [ARCH-1](arch.md#arch-1) (launcher); the missing install bytecode is [LOGGER-9](logger.md#logger-9) |
| CLI-B-4 | The amend rule is implemented five times and the copies have drifted: `amend --cpu 0` is refused on a cores+GPU lease | confirmed | [NETGPU-3](netgpu.md#netgpu-3) |

## Refuted

- CLI-B-9: Reservation history is merged in three places (oomph, oomph_view, Swift); one source would retire the `merge` parity vectors
