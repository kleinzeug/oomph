# Network line and GPU

Scope: `daemon/oomph_traffic.py` (3,186 lines) and `daemon/oomph_gpu.py` (882 lines), the two lazily loaded parts of `oomph.py`. Part of the [refactor review](README.md).

`oomph_traffic.py` covers eight concerns:
- nettop/ss parsing, deltas and identity
- the `networks.json` store
- the metered quota
- readers' lines
- the `oomph net` CLI
- reservations
- MCP and run hooks

`oomph_gpu.py` covers GPU reservations only. Both copy `oomph.py`'s globals into themselves at import; that is now [ARCH-5](arch.md#arch-5).

The parsers and the measuring side are careful and fast enough. `nettop_flows` takes 13 ms for 2,100 synthetic flows, and this Mac has 89 live flows, so it costs under 1 ms per sample. Importing `oomph_traffic` takes about 6 ms from bytecode, 4.3 ms of which is `ipaddress`. It is loaded by `oomph check`, the MCP server and the logger.

Whether the hook loads it is unsettled. It does not on an empty fixture ledger. It may through `_public_recs` when the ledger's history holds a network grant. See [CLI-B-1](cli-b.md#cli-b-1)'s confidence note.

The levers are structural, not raw speed:
- GPU and network are each a hand-copied resource kind ([CLI-B-5](cli-b.md#cli-b-5)).
- The amend rules exist four times, and three of the four copies refuse wrongly when a lease also holds a GPU or network part ([NETGPU-3](#netgpu-3)).
- The elastic grant, the process-tree walk ([CLI-B-6](cli-b.md#cli-b-6)) and the switch texts are copied.
- A switch refusal is detected by matching the start of its own sentence ([NETGPU-6](#netgpu-6)).

Splitting the traffic module costs no on-disk compatibility. Its costs are the module list ([ARCH-9](arch.md#arch-9)) and `tools/ledgercompat.py`'s `<helper>_host` loader for frozen tags.

<a id="netgpu-3"></a>
## NETGPU-3 · `amend` refuses to drop cores or disk from a lease that also holds a GPU or network part: four hand-written copies of "anything else held?"

- **Kind:** code-quality (bug)
- **Impact:** medium
- **Effort:** S (predicate fix), M (shared amend helper)
- **Confidence:** confirmed. Reproduced by one reviewer and two verifiers on fixture ledgers with `OOMPH_GPU_RESERVATIONS=1`.
- **Files:** `daemon/oomph.py:6634-6668`, `daemon/oomph.py:6671-6710`, `daemon/oomph.py:6749-6752`, `daemon/oomph.py:6790-6823`, `daemon/oomph_gpu.py:661-727`, `daemon/oomph_traffic.py:2885-2984`
- **Also covers:** CLI-B-4
- **See also:** CLI-B-5 (the per-kind structure that let this drift)

**Problem.** The policy "amend per resource" (02 §6.4) says a part at 0 is dropped unless it is the lease's only one; then the answer is "release it instead". Each of four places writes its own test for "is anything else held?", and the tests have drifted:

| Site | Test | Ignores |
|---|---|---|
| `_amend_cpu` (6644-6645) | `if no_memory(r) and _disk_of(r) is None` | GPU and network parts |
| `_amend_disk` (6685-6687) | `if no_memory(r) and _cpu_of(r) is None` | GPU and network parts |
| `_amend_gpu` (`oomph_gpu.py:681`) | `"ram" in r["res"] or _cpu_of(r) or _disk_of(r) or other` | network parts |
| `amend_net` (`oomph_traffic.py:2916`) | checks every kind | nothing |

So `oomph amend rN --cpu 0` on a lease holding cores and a GPU share is refused with "rN holds nothing but cores: release it instead", although the lease still holds the GPU part. The same happens for `--disk 0` on a disk+VRAM lease, and for both on a lease with a network part.

The grow guard (`waiting = [q for q in L["leases"] if q["state"] == "queued" and (pool in lease_need(q) or not weighable(q))]`) and the "Can't grow … it queues fairly" sentence are repeated in all four copies. `amend()` repeats the change/requeued/"Nothing was changed" bookkeeping four times (6792-6821).

Impact is rated medium, not high, because the case is narrow: GPU and network reservations ship switched off, and the bug needs a lease without memory that drops its cores or disk while keeping a GPU or network part.

**Proposal.**
1. **(S, first, with the fixture below as its test.)** One `_holds_besides(r, keys)` helper, used by all four kinds. Base it on `"ram" in r["res"]` plus every other part, as `_amend_gpu` and `amend_net` do, not on `no_memory(r)`. On a Mac, unified VRAM lifts `gb` above `NO_MEM_GB`, so `not no_memory(r)` would count a Mac lease of VRAM alone as holding memory. That is why `_amend_cpu` works by accident on a Mac. `amend` already computes nearly this set as `rest` (6749-6752).
2. **(M.)** Fold the change, requeued and "Nothing was changed" bookkeeping in `amend` (6792-6821) into one loop over the requested kinds.
3. Share only the requeue step and the waiting list between kinds. The grow rules really differ:
   - GPU: unified-memory room capped by the card's wire limit, the critical level, an unknown-UUID refusal, `_vram_cap_refusal`
   - network: the switch, `auto`, unmanaged parts, `net.quota` waiting
   - memory: the 0.9×RAM and critical checks

   A fully generic `_amend_part` would need so many parameters that it would read worse than today.

**Risk, compatibility, migration.** Fixing the predicate changes behaviour only in the buggy case: a drop that was refused is now applied. No test pins the "holds nothing but" text. The other refusal sentences are pinned by tests; keep them byte-identical. No ledger change.

**Evidence.** Fixture ledger (gputest's setup, NVIDIA fixture cards, `OOMPH_GPU_RESERVATIONS=1`):
- `reserve(0, cpu=4, gpu=50, gpu_device="0")` is granted with `res={cpu, gpu}` and `gb=0.01`. `amend(cpu=0)` then returns "r1 holds nothing but cores: release it instead".
- `reserve(0, disk=1, vram=2)` on the discrete card, then `amend(disk=0)`, returns "r2 holds nothing but disk space".
- The CLI repro: `oomph.py reserve --cpu 2 --gpu 20 --for t`, then `amend r1 --cpu 0`, is refused the same way. The reverse, `amend r1 --gpu 0`, is applied, because `oomph_gpu.py:681` does count cores.

<a id="netgpu-4"></a>
## NETGPU-4 · The elastic rate-pool grant is copied for cores and both network directions

- **Kind:** simplification
- **Impact:** low
- **Effort:** S
- **Confidence:** confirmed
- **Files:** `daemon/oomph.py:5883-5902`, `daemon/oomph_traffic.py:2410-2450`, `daemon/oomph_traffic.py:2453-2490`

**Problem.** The cores pool and the network pools have the same shape: `{cap, margin, reserved, room, others, idle}`. The `got` formula is word for word the same in the cores grant (`oomph.py:5886`) and in `net_grant` (`oomph_traffic.py:2427`). The room/reserved/idle bookkeeping is repeated three times (`oomph.py:5897-5900`, `oomph_traffic.py:2441-2444`, `2479-2482`). `net_rehome` computes `got` differently (no idle term, a floor of 1), and the cores and network notes use different wording.

**Proposal.** Add `_take(P, lo, hi) -> got` (the shared formula, for the cores grant and `net_grant`) and `_book(P, got)` (room−, reserved+, idle−, for all three sites) to `oomph.py`. This saves about 12 lines.

**Dropped.** A formatter-parameterised `_short_note` helper. It would be harder to read than the two sentences it replaces.

**Risk, compatibility, migration.** Pure refactor. No format change.

**Evidence.** `oomph.py:5886`: `got = _cn(max(lo, _cores(top if cpu["idle"] is None else min(max(0.0, cpu["idle"]), top), hi)))`. `oomph_traffic.py:2427` has the same with `P`.

<a id="netgpu-6"></a>
## NETGPU-6 · Unify the reservation switches, and stop detecting a switch refusal by matching the start of its own text

- **Kind:** code-quality
- **Impact:** low
- **Effort:** S
- **Confidence:** confirmed
- **Files:** `daemon/oomph_gpu.py:25-41`, `daemon/oomph_gpu.py:859-863`, `daemon/oomph_traffic.py:2043-2058`, `daemon/oomph_traffic.py:3035-3044`, `daemon/oomph_traffic.py:3085-3089`, `daemon/oomph_traffic.py:3127-3131`, `daemon/oomph.py:4108-4121`, `daemon/oomph.py:6490-6492`, `daemon/oomph.py:6755`, `daemon/oomph.py:6866-6871`

**Problem.** `gpu_switch_text` and `net_switch_text` are the same 15 lines apart from four words: the noun, the version, the reason, and the env var or config key. `_gpu_off` and `net_off` are identical, and `_gpu_off` ignores its `o` parameter. `gpu_reservations_on` and `net_reservations_on` differ only in their key. The refused-JSON dict is built in three places.

Worse, `amend` finds out which switch refused it by the refusal's opening words: `if refused.startswith("GPU reservations are switched off"): out["switch"] = "gpu_reservations"` (6868). `net_refused` does the same (`oomph_traffic.py:3088`). Rewording either sentence would silently drop the machine-readable `switch` field from `amend`'s JSON and MCP answer, which agents read.

**Proposal.**
1. One table, `SWITCHES = {"gpu_reservations": ("GPU", "1.14", "measured with real model runs", "OOMPH_GPU_RESERVATIONS"), "net_reservations": ("Network", "1.15", "tried on real lines", "OOMPH_NET_RESERVATIONS")}`.
2. On it: `reservations_on(name)`, `switch_text(name, plain=None)`, `switch_refusal(name, **extra) -> dict` and `switch_off(name, as_json) -> 75`.
3. Set the switch where the refusal is produced. A local `switch = "gpu_reservations"` at the GPU refusal (6755). `amend_net` returns the switch as a third value, or sets it in `out` itself.

**Dropped.** A `str` subclass carrying `.switch`. `amend` appends " Nothing was changed." before line 6868, and that concatenation returns a plain `str`.

**Risk, compatibility, migration.** Both sentences must stay byte-identical; tests pin them. The `switch` field values do not change.

**Evidence.** `oomph_gpu.py:29`: `head = ("GPU reservations are switched off on this machine (%s 1.14 ships them off until ...`. `oomph_traffic.py:2047` has the same with "Network" and 1.15.

<a id="netgpu-9"></a>
## NETGPU-9 · Put the network's MCP arguments in `MCP_TOOLS` statically, as the GPU's already are; drop `mcp_merge`

- **Kind:** simplification
- **Impact:** low
- **Effort:** S
- **Confidence:** confirmed
- **Files:** `daemon/oomph.py:7793`, `daemon/oomph.py:7825`, `daemon/oomph.py:7872-7880`, `daemon/oomph_traffic.py:3146-3186`, `tools/selftest.py:1248`, `tools/netrestest.py:536`

**Problem.** The GPU arguments (`gpu_pct`, `gpu_mem_gb`, `gpu_device`) are written directly in `oomph.py`'s `MCP_TOOLS`. The network arguments live in `oomph_traffic.MCP_NET` and are merged in at the first `tools/list`. The merge mutates the global list, splices the properties in before `purpose`, appends to the description, and extends `reservation_history`'s `resource` enum.

The laziness saves nothing, because the MCP server loads `oomph_traffic` anyway for `memory_check`/`memory_status`. It also creates an order dependence. Tests that read `oomph.MCP_TOOLS` directly (`selftest.py:1248`, `1623`, `3281`, `3615`; `netrestest.py:536`) see a different schema depending on whether `_mcp_tools` ran first.

**Proposal.** Move `MCP_NET`'s 12 property schemas and `MCP_NET_WORDS` into `MCP_TOOLS`, keeping the merged order exactly:
- the network properties go right before `purpose`, after the GPU ones
- `MCP_NET_WORDS` is appended to `reserve_memory`'s description
- `'net'` goes at the end of `reservation_history`'s enum

Delete `mcp_merge`, and reduce `_mcp_tools()` to `return MCP_TOOLS`. Validation (`net_mcp_args`) stays in the network module, called only when a `net_*` argument is present.

**Risk, compatibility, migration.** The `tools/list` output must stay identical, including property order. No cost for ledgers or mirrors.

**Evidence.** `oomph.py:7872-7880`: `if not any("net_gb" in t["inputSchema"].get("properties", {}) for t in MCP_TOOLS): try: _T().mcp_merge(MCP_TOOLS) except Exception: pass`.

<a id="netgpu-10"></a>
## NETGPU-10 · `Traffic.day` duplicates `NetDays`: keep one day counter

- **Kind:** simplification
- **Impact:** low
- **Effort:** S
- **Confidence:** confirmed
- **Files:** `daemon/oomph_traffic.py:296-300`, `daemon/oomph_traffic.py:369-407`, `daemon/oomph_traffic.py:524-529`, `daemon/oomph_traffic.py:1004-1079`, `daemon/oomphd.py:1200`, `tools/quotatest.py:198`, `tools/traffictest.py:620-647`

**Problem.** `Traffic` keeps today's per-network bytes in `self.day` and also writes them to `self.book`, the logger's `NetDays`. `step()` reads the figures from the book when it has them, but reads `day_src` from `self.day`, and `rename()` renames in both through two different merge routines. The logger always attaches the book (`oomphd.py:1200`), so `self.day` only matters for a live `Sampler`, plus `day_src`. That gives two sources of truth for today's bytes.

**Proposal.** Give `Traffic` a `NetDays` every time: `self.book = book or NetDays(None)`, which is in-memory because path `None` is never written. Delete `self.day`, `_add`'s day bookkeeping and `Traffic.rename`'s second merge. `step()` reads `self.book.get(network, today)` and `self.book.lan(network, today, today)`. About 35 lines go.

**Risk, compatibility, migration.** In-memory only, so no format change. There are three small semantic differences:
- After a logger restart, `day_src: "if"` becomes true when an earlier run that day counted totals only. That is arguably more correct.
- At `NETWORKS_MAX`, `NetDays` evicts the network seen longest ago, while `self.day` refuses the new one.
- `NetDays.add` drops a network that fails `valid_key`; `self.day` keeps it.

Tests that poke `.day` directly (`quotatest.py:198`, `traffictest.py:620-647`) must be rewritten against the book.

**Evidence.** `oomph_traffic.py:298`: `self.day = {}      # network -> [date, in bytes, out bytes, an interval of totals only ...]`. The double write is at 382-393; the double rename at 395-407 and `NetDays.rename` 1043-1053.

<a id="netgpu-11"></a>
## NETGPU-11 · Small duplicates in the network and GPU wording: number formatters, the metered-entry check, an alias

- **Kind:** code-quality
- **Impact:** low
- **Effort:** S
- **Confidence:** confirmed
- **Files:** `daemon/oomph_traffic.py:657-680`, `daemon/oomph_traffic.py:1134-1141`, `daemon/oomph_traffic.py:1177-1190`, `daemon/oomph_traffic.py:1204-1206`, `daemon/oomph_traffic.py:1368-1370`, `daemon/oomph_traffic.py:1426-1498`, `daemon/oomph_traffic.py:1621-1622`, `daemon/oomph_traffic.py:3092-3095`, `daemon/oomph_view.py:1431-1433`, `daemon/oomph_view.py:1496-1497`, `daemon/oomph_gpu.py:20-22`, `daemon/oomph_gpu.py:729-730`, `daemon/oomph.py:6921`
- **See also:** VIEW-9 (`mbps` and `_q` in the view), CLI-A-9 (validators), APP-A-10 (the Swift twins)

**Problem.**
1. `_mb` reads `"%.0f" % x if x >= 100 else "%.1f" % x if x < 10 else "%.0f" % x`. Its first branch is redundant: the function equals `oomph_view`'s `mbps` and `_q`.
2. Seven GB/rate formatters exist with slightly different rounding: `_gbv`, `_gb1`, `_gpu_gb`, `_gpu_amount`, `oomph._gb`, the view's `net_num`, and `cores_text`, which is also used for Mbit/s and GPU %.
3. Traffic's `_when` (1621) and `when_text` (1204) format the same way. They differ only in the guard (`_num` against `_t`), which matters only for absurd timestamps.
4. The metered-period rule (`period in PERIOD_WORDS` and `_num(cap, 0.1, 100000)`) appears in three places (`valid_entry`, `quota_view`, `quota_block`). `valid_entry` (675) spells the periods as a literal tuple instead of `PERIOD_WORDS`. `mirror_net` (1436) checks a mirrored pool's `cap`/`period`, which is another input.
5. `coord_net` only calls `net_coordination` with its arguments in another order.
6. `_gpu_off` ignores its `o` parameter.

**Proposal.**
- Delete `_mb` and `_q` in favour of `mbps`. The formatters must live where `oomph_view` can use them: `oomph_view` imports nothing from the daemon (its stated rule, and `oomph top`'s 40 MB layering depends on it). So put them in `oomph_view` or a tiny shared module, and have `oomph` and traffic import them from there.
- Keep the precision per use as a parameter.
- Add `_metered_rule(m)` for the three entry sites, using `PERIOD_WORDS`.
- Inline `coord_net`, swapping the arguments at `oomph.py:6921`.
- Drop the unused parameter.

**Risk, compatibility, migration.** Output must stay identical where tests pin it. `_mb` and `mbps` already match, so that merge is free. Unifying the GB formatters may change a rounding (`_gbv` uses 2 places under 10 GB, `_gb1` uses 1), so keep the precision per use. No format change.

**Evidence.** `oomph_traffic.py:1370` against `oomph_view.py:1433`: `return "%.0f" % x if x >= 10 else "%.1f" % x`. `oomph_traffic.py:3092-3095`: `def coord_net(leases, s, now): return net_coordination(s, leases, now)`.

<a id="netgpu-7"></a>
## NETGPU-7 · Split `oomph_traffic.py` by audience: measuring (the root logger), the network store and readers, network reservations

- **Kind:** architecture
- **Impact:** low
- **Effort:** M
- **Confidence:** confirmed. The case is about boundaries, not memory or speed.
- **Files:** `daemon/oomph_traffic.py:59-585`, `daemon/oomph_traffic.py:586-1313`, `daemon/oomph_traffic.py:1314-2022`, `daemon/oomph_traffic.py:2023-3186`, `daemon/oomphd.py:901`, `daemon/oomphd.py:1184-1210`, `daemon/oomphd.py:1576-1599`, `tools/ledgercompat.py:105-135`, `tools/netrestest.py:309`, `tools/traffictest.py:1023`
- **Depends on:** ARCH-9 (module list), ARCH-5 (explicit host binding)

**Problem.** One 3,186-line file serves three audiences:

| Audience | Code | Size |
|---|---|---|
| the root logger | parsers, `Traffic`, `Identity`, `Sampler`, `NetDays`, `by_name`, `pool_blocks`/`quota_block`, `networks_signature`, `answer_entry` | about 900 lines |
| readers and the CLI | the `networks.json` store, `quota_view`, `resource_line`/`network_info`, `oomph net` | about 1,100 lines |
| admission | the reservation part, which is to the network what `oomph_gpu.py` is to the GPU | 1,164 lines |

The parsers, which are the safety-critical untrusted-input code, sit beside UI wording, and the file's docstring has to explain a dozen concerns. The root logger already holds all of `oomph.py` (CLI and MCP included), so the memory argument is weak.

**Proposal.** Three modules:
- `oomph_netmeter.py`: the measuring side. It cannot be host-free while `Identity`/`Sampler` call `read_networks` and `resolve`, so either pass the store in or move `NetDays` and the key validators along with it.
- `oomph_traffic.py`: the store, split `networks_edit` into per-op functions under one locked read-modify-write helper; metered periods and quota; readers' lines; `oomph net`; `ps --net`; doctor.
- `oomph_netres.py`: the reservation hooks ([CLI-B-5](cli-b.md#cli-b-5) part b).

`oomphd` imports `oomph_netmeter` directly. `_T()` returns a facade that re-exports all three for one release.

**Risk, compatibility, migration.** Nothing changes on disk (`networks.json` v1, `netdays.json` v1, the pools in `current.json`). Tests monkeypatch module attributes, e.g. `netrestest.py:309` `T._ident_live = ...` and `traffictest.py:1023` `T.NQ = ...`. A re-export facade makes such patches silently ineffective, because the moved code reads its own module's name, so repoint them to the defining module. `tools/ledgercompat.py:105` loads frozen tags' helpers by name: add the new names for tags that have them, and keep the old ones for old tags. An upgrade runs the new tree's installers, so this is a one-release change.

**Evidence.** Section sizes from the file's own markers: measuring 59-585 (527 lines), `networks.json` 586-932, metered 933-1266, command parsing 1267-1313, readers 1314-1562, `oomph net` 1563-1946, `ps --net` and doctor 1947-2022, reservations 2023-3186. The logger uses `oomph._T().Sampler(P)`, `.NetDays(path)`, `.by_name`, `.pool_blocks` and `.networks_signature()`.

<a id="netgpu-8"></a>
## NETGPU-8 · The stale-figure and quota-low rules are derived by four readers; at least name the constants once

- **Kind:** architecture
- **Impact:** low
- **Effort:** S (shared constants); M (logger publishes the stale hint)
- **Confidence:** plausible. To settle the performance case, time `recent_samples()` and `stale()` inside `memory_check` on a realistic samples file (a full day at 30 s, and at 5 s). Under about 1 ms per call, only the duplication case is left. Also check whether `chart.json`'s stale cases are generated from `oomph_view.net_stale`.
- **Files:** `daemon/oomph.py:533-535`, `daemon/oomph.py:2990-3007`, `daemon/oomph_traffic.py:941`, `daemon/oomph_traffic.py:1123-1125`, `daemon/oomph_traffic.py:1321-1349`, `daemon/oomph_traffic.py:2845-2882`, `daemon/oomph_view.py:1427-1428`, `daemon/oomph_view.py:1464-1482`, `daemon/oomph_view.py:1520-1527`, `app/oomph.swift:1329-1337`, `app/oomph.swift:1387`
- **See also:** PARITY-1 (the capsule and tiles block, which would carry the stale hint)

**Problem.** The stale-figure rule ("the mean of the last 3 per-connection samples on this network > 1.1 × figure") lives in four places:
- `oomph_traffic.stale`, for CLI lines, check, status and MCP; it re-reads the last 256 KB of today's samples file on every call
- `oomph_view.net_stale`, for `oomph top`
- the app's `netStale`
- the chart-point variants in the app and top, which depend on the range

The quota-low rule (under 10 % of the cap left) lives in `oomph.quota_low` (`QUOTA_LOW_X`), traffic's `quota_low` (`QUOTA_X`), the view's `NET_QUOTA_X` and Swift's `0.1 * q.cap`. The constants are spelled out separately: 1.1 three times, 0.1 four times. `oomph.py:2995` explains one copy: the hook and the capsule never load the traffic module.

**Proposal.**
1. **(S.)** One named constant per language for each rule. `oomph_traffic` and `oomph_view` read Python's, with `oomph_view` taking it from its caller if it must stay free of `oomph`.
2. **(M, optional.)** The logger computes the stale hint once, with `oomph_traffic.stale`'s rule, and writes `stale` into the `net.down`/`net.up` pools. That makes the traffic rule the single truth for the hook, the CLI and the tile, and the hint stops depending on the chart's range. It needs a 3-sample ring in `oomphd`, and the `FULL_POOLS` whitelist (`oomph.py:533-535`) must grow, or mirrors strip the field. Better: fold it into [PARITY-1](parity.md#parity-1)'s `view` block.

**Dropped.** Publishing a `low: true` on `net.quota`. The hook already checks the quota from `current.json` without loading traffic, so it saves one multiplication.

**Risk, compatibility, migration.** For (2):
- An older logger writes no `stale`, so all readers keep their own derivation as a fallback.
- A 1.15 sender strips the field from mirrors, so the remote-tab gain needs both ends upgraded.
- The parity vectors can shrink only after the fallback is removed, which takes at least two releases.
- `net set` changes the figure between samples, so the hint can lag one sample (≤30 s).

**Evidence.** `oomph_traffic.py:1323-1324` reads `samples-*.jsonl` with `read_bounded(path, cap, tail=True)` from `resource_line` and `network_info` on each check, status and MCP answer. `oomph_view.py:1427`: `NET_STALE_X = 1.1`. `app/oomph.swift:1337`: `if mean > 1.1 * P.cap`.

## Merged into other findings

| Id | Title | Verdict | Now part of |
|---|---|---|---|
| NETGPU-1 | Replace the copy-all-host-globals binding with an explicit, checked import list (and remove 7 shadowed names) | confirmed | [ARCH-5](arch.md#arch-5) |
| NETGPU-2 | GPU and network are two hand-copied 'resource kinds': ~20 mirrored function pairs and ~80 scattered call sites in oomph.py | confirmed | [CLI-B-5](cli-b.md#cli-b-5) (part b; admission optional) |
| NETGPU-5 | One process-tree walker and one grant-order sharer instead of seven and five copies; settle what watch_also/watch_names mean | confirmed | [CLI-B-6](cli-b.md#cli-b-6) |

## Refuted

- NETGPU-12: Cache the LAN test per remote address in the sampler (and parse ss's peer address once)
