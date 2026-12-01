# Agents: making Claude sessions oom-aware

[← README](../README.md)

- [Setting it up](#setting-it-up)
- [What a session gets](#what-a-session-gets)
- [The verdict](#the-verdict)
- [Taking turns](#taking-turns)
- [Reserving more than memory](#reserving-more-than-memory): cores, disk space, a GPU, the internet line
- [The life of a reservation](#the-life-of-a-reservation)
- [The shared folder is not trusted](#the-shared-folder-is-not-trusted)

Long-running coding agents are exactly the kind of workload that tips a Mac into "out of
application memory": a build here, a container there, three sub-agents running test suites
in parallel.

***oomph*** ships a [Claude skill](../skills/oomph/SKILL.md) that teaches a session to check
memory before heavy work and to back off when it is tight: lower parallelism, no new
containers or sub-agents, stop what it started, wait, and tell you. With several sessions
on one Mac they also **take turns**: each reserves the memory a heavy step will need, and
***oomph*** grants the reservations in order, side by side while they fit and one after
another when they don't.

## Setting it up

### Per project

Paste this into a Claude Code session. The popup's link button (🔗, next to Report and the
AI star) copies it for you, or the all-projects variant with `~/.claude/skills/oomph`:

```
Add the oomph skill to this project: run `mkdir -p .claude/skills/oomph && cp /usr/local/libexec/oomph/skills/oomph/SKILL.md .claude/skills/oomph/SKILL.md`, then read .claude/skills/oomph/SKILL.md and follow it for the rest of this session.
```

The skill travels with the command: the prompt copies the one installed with the logger, so
it describes exactly the `oomph` the session will run.

Without an installed logger, download the skill on `main` verbatim with `curl` instead (a
web fetch would hand the model a summary of the page, not the file):

```
Add the oomph skill to this project: run `mkdir -p .claude/skills/oomph && curl -fsSL https://raw.githubusercontent.com/kleinzeug/oomph/main/skills/oomph/SKILL.md -o .claude/skills/oomph/SKILL.md`, then read .claude/skills/oomph/SKILL.md and follow it for the rest of this session.
```

Commit `.claude/skills/oomph/` and every session in that repo has it. The raw skill is also
at [raw.githubusercontent.com/kleinzeug/oomph/main/skills/oomph/SKILL.md](https://raw.githubusercontent.com/kleinzeug/oomph/main/skills/oomph/SKILL.md),
for pasting its link into any agent.

### For every session, once

```sh
oomph setup-claude            # installs the skill to ~/.claude/skills/oomph and
                              # registers the oomph MCP server for all sessions
oomph setup-claude --hook     # …and adds a PostToolUse hook (see below)
oomph setup-claude --remove   # undo all of it
```

## What a session gets

| | |
|---|---|
| `oomph check` | one-line verdict **ok / tight / critical** with reasons, advice and other sessions' reservations, then a line each for CPU, GPU, disks and the network (internet traffic now against the line's stored figure); exit code 0 / 1 / 2; `--json` (with a `network` object); `--measure` reads CPU and GPU for a quarter second when the logger is off |
| `oomph resources` | this Mac's memory, cores, GPU, disks and the network, and which of them can be reserved, with what is reserved and left |
| `oomph run --reserve 6G --for "gradle build" -- ./gradlew assembleDebug` | waits its turn for 6 GB, runs the command, releases when it exits and records the peak it really added; exit 75 if it never got a turn |
| `oomph run --cpu 4..12 -- make -j{cpu}` | the same for cores: `{cpu}` becomes the number granted, which also goes to `OOMPH_CPU_CORES` and, where not already set, to `MAKEFLAGS`, `CARGO_BUILD_JOBS`, `GOMAXPROCS` and friends |
| `oomph run --disk 30G@/Volumes/Scratch -- ./fetch-dataset.sh` | the same for disk space on a volume: any path on it names it (default: the temporary folder's disk); the grant goes to `OOMPH_DISK_GB` |
| `oomph run --net 40G --for "model weights" -- curl -LO https://…` | the same for the internet line (switched off for now): waits for its share of the line and adds curl's `--limit-rate` with the rate granted (also wget's, rsync's and aria2c's, never when the command sets one); `{net}`, `{net_limit}` and `OOMPH_NET_LIMIT` hand the rate to any other tool |
| `oomph reserve 6G [--cpu 8] [--disk 20G[@PATH]] [--gpu-mem 16G[@CARD]] [--net 40G] [--net-rate 200M[/20M]] --for "…"` · `oomph release <id\|all>` | the same for multi-step work: reserve, start once granted, release when the heavy part is over |
| `oomph amend r7 --gb 2G [--cpu 4] [--disk 10G] [--net-rate 100M] [--ttl 20m] [--for "…"]` | change a reservation in place: shrink it once the heaviest part is over, grow it, extend or shorten it, rename it |
| `oomph reservations` | who holds or waits for how much (project, purpose, memory actually used), what's available, and the measured peaks of recent work |
| `oomph reservations --history --last 3d` | every reservation of the last 14 days, also of sessions that are gone: span, size changes, reserved vs. peak, how it ended |
| `oomph session` | the memory of the Claude session it runs in: its whole process tree and the biggest children |
| `oomph wait --timeout 10m --free 4G` | blocks until memory is ok again |
| `oomph status --json` | the full latest sample, with the internet traffic; the network named by its label or a hash of its identity, never the router's MAC |
| `oomph hook` | optional `PostToolUse` hook on Bash: silent while memory is fine, tells the model once when it turns tight or critical (and again only if it changes or after 10 minutes); about the network only one line, once per session and period, while a metered network has less than 10 % of its cap left |

### The MCP server

`oomph mcp` offers the same as tools:

- `memory_check`, `memory_status`, `my_session`, `wait_for_memory`
- `reserve_memory`, `update_reservation`, `release_memory`, `reservations`,
  `reservation_history`
- `incidents`, `incident`

`memory_check` and `memory_status` also answer with a `network` object, and `reserve_memory`
and `update_reservation` take the line's `net_gb`, `net_up_gb`, `net_mbps`, `net_min_mbps`,
`net_up_mbps` and `net_up_min_mbps`.

A server that outlives an update takes the installed new version at its next request, once
the new code has passed a self-check, when the install is root's (a Mac, or Linux's system
mode; a Linux user install is restarted with its session). The session keeps the tools it
was shown at its start.

## The verdict

| Verdict | When |
|---|---|
| **tight** | macOS memory pressure *warning*, under 5 % physical memory free, under 20 GB free disk, right after jetsam kills, when a large amount of memory belongs to no process, or when other sessions' reservations exceed what's free |
| **critical** | pressure *critical*, under 5 GB free disk, or full swap on a nearly full disk |

`oomph check` exits 0, 1 or 2 for ok, tight and critical.

All of these commands work without the background logger too: they measure live, so the
skill is useful even before you click Activate.

These are a Mac's rules. On Linux the verdict comes from what is available and the stall time
(PSI), and the margin and the largest request follow the machine's RAM and swap
([below](#taking-turns)).

## Taking turns

Two sessions that each see "8 GB free" and each start a 6 GB build at the same moment are
how a Mac runs out. So heavy steps are announced first, in a shared queue
(`/Users/Shared/oomph/ledger.json`, locked with `flock`, no daemon needed):

```mermaid
sequenceDiagram
  participant A as Session A
  participant O as oomph ledger
  participant B as Session B
  A->>O: oomph run --reserve 6G --for "gradle assembleDebug" -- ./gradlew assembleDebug
  O-->>A: granted r7, the build runs
  B->>O: reserve_memory(gb: 4, purpose: "jest full suite")
  O-->>B: queued first in line, only 1.9 GB available, ahead: r7 6.0G gradle assembleDebug (IREngine)
  Note over B: keeps working on light things,<br/>asks again with its ticket
  A->>O: the build exits: r7 released, peak 4.8 GB recorded
  B->>O: asks again with its ticket
  O-->>B: granted r8, the tests start
```

**Admission.** A request is granted when it fits into:

> free memory − what earlier grants haven't used yet − a safety margin (5 % of RAM, at least 1.5 GB)

- Strictly first-come-first-served, so a small request can't overtake a big one that's
  waiting.
- Nothing is granted while memory pressure is critical.
- A request bigger than what's free is granted only when nothing else holds a reservation,
  so it runs alone instead of waiting forever.
- One bigger than 90 % of RAM is refused.

On Linux the margin is 15 % of RAM, at most 8 GB, and the largest request granted when nothing
else is, is what RAM and swap can hold less a floor below which stalls turn critical.

**No double counting.** As a granted job's processes grow, the growth is taken off its
reservation, so memory is never counted once as used and again as reserved. That growth is
also how the real peak gets measured, and `oomph reservations` shows it next to what was
reserved, so the next estimate is better.

**Advisory.** ***oomph*** still never stops or kills anything. Taking turns is something the
sessions agree on through the skill.

## Reserving more than memory

| Resource | Flag (MCP) | Where | Status |
|---|---|---|---|
| Memory | `6G` (`gb`) | everywhere | on |
| Cores | `--cpu 8` (`cpu_cores`) | everywhere | on |
| Disk space | `--disk 20G@PATH` (`disk_gb`, `disk_path`) | everywhere | on |
| GPU memory and time | `--gpu-mem 16G`, `--gpu 60` (`gpu_mem_gb`, `gpu_pct`) | a Mac, NVIDIA on Linux | switched off for now |
| The internet line | `--net 40G`, `--net-up 5G`, `--net-rate 200M` (`net_gb`, `net_up_gb`, `net_mbps`) | everywhere | switched off for now |

A request waiting for one resource holds up only that resource, so requests for the others
pass it.

### Cores

- `--cpu 8` asks for logical cores and is granted **between half and all of them**: all
  while that many are idle, fewer while the machine is busy with work nobody reserved, never
  fewer than half.
- It waits only when other reservations leave less than its minimum; `--cpu 8..8` means
  exactly eight.
- A grant names the number to run with (`run_with`).
- A core or two (one in eight) always stays with the person at the machine.
- **On Linux** a request never asks for more cores than the process may use: its CPU affinity
  (`taskset`, a container's cpuset) and its cgroup's CPU quota (a container's `--cpus`, a
  systemd slice's `CPUQuota=`).

### Disk space

- `--disk 20G@/Volumes/Scratch` asks for space on the volume that path is on; without a
  path, the temporary folder's: `$TMPDIR`, on Linux else `/var/tmp`, then `/tmp`.
- A path that does not exist yet counts on the disk of the folder above it, but never on `/`,
  `/Volumes`, `/mnt` or `/media`: a mistyped disk name is refused, not taken for the system disk.
- A path on a RAM disk (tmpfs, such as `/dev/shm`) is reserved as memory: what is written
  there takes RAM.
- The reservation names the volume by its UUID (`oomph volumes --json` shows it), so it
  follows the disk through a remount at another mount point. It ends (`volume_gone`) when the
  disk has been gone for two minutes.
- It is granted in full when the space fits next to what other reservations have not written
  yet, keeping the disk's low mark plus a margin free (25 GB on the startup disk).
- Asking for more than that is refused, as is a disk oomph ignores (a disk image, a memory
  card, a network volume).
- With the logger installed, what a holder's processes write counts against its
  reservation, shared out so that a disk never counts as filled twice.

### A GPU (switched off for now)

`--gpu-mem 16G` (MCP `gpu_mem_gb`) reserves GPU memory and `--gpu 60` (`gpu_pct`) a share
of a GPU's time.

- **On a Mac** the GPU's memory is the Mac's own: it is counted as memory (the
  reservation's GB include it). More than the GPU may address (`iogpu.wired_limit_mb`) is
  refused, or waits while other reservations hold the rest of it.
- **On Linux** each NVIDIA card is a pool of its own, by its UUID:
  - a request lands on the card with room (the least committed one) or on the one it names
    (`--gpu-mem 16G@1`, `@GPU-6ab19ebf`);
  - the driver's own memory and 5 % of the rest stay free;
  - the grant says which card (`run_with.gpu`). Jobs are not pinned: run them with
    `CUDA_DEVICE_ORDER=PCI_BUS_ID CUDA_VISIBLE_DEVICES=<index>`, or `oomph run --pin-gpu`,
    which sets both. `oomph run` always hands `OOMPH_GPU_INDEX`, `OOMPH_GPU_UUID` and
    `OOMPH_GPU_MEM_GB` to the job.
- What a job's processes add on its card after the grant counts against its reservation
  (from `nvidia-smi`, any account's). A job found on another card is flagged *elsewhere*
  (never for a card where the same job holds a reservation of its own).
- A model served by another account's process (an Ollama or ComfyUI service) is not
  measured against the reservation: the grant then counts in full.
- A card that is gone for two minutes ends its reservations (`gpu_gone`).

It ships switched off until it has been measured with real model runs. Without the switch a
GPU flag is refused (exit 75) and says how to switch it on: `"gpu_reservations": true` in the
[settings file](reference.md#settings) (`/etc/oomph/config.json` on Linux), or
`OOMPH_GPU_RESERVATIONS=1` for one command.

### The internet line (switched off for now)

`--net 40G` (MCP `net_gb`) says how much a step will download, `--net-up 5G` (`net_up_gb`)
upload, and `--net-rate 200M` (`net_mbps`, Mbit/s; `200M/20M` down and up, `100M..200M` a
range) the rate it wants. The rules are in [network.md](network.md#reserving-the-line).

## The life of a reservation

```mermaid
stateDiagram-v2
  [*] --> queued: reserve
  queued --> granted: it fits, its turn
  queued --> [*]: lapses after 3 min without asking
  granted --> granted: amend (shrink, grow, extend)
  granted --> [*]: release, the holder exits, or the TTL expires
```

**Edits.** A session changes its reservation as the work changes (`oomph amend`, MCP
`update_reservation`).

- **Shrinking** applies at once and hands the room to whoever waits.
- **Growing** a grant applies only when the extra memory would be granted to a new request
  right now: it fits, and nobody is queued. Otherwise it is *refused*, nothing changes, and
  the session reserves the extra separately, which queues fairly behind the others.
- Growing a queued request moves it to the back of the queue.
- A new `--ttl` counts from now, shorter or longer.

**Nothing gets stuck.**

- A reservation disappears when the process or session holding it exits.
- A session's grant expires after 30 minutes unless extended.
- A queued request lapses if its session stops asking for 3 minutes.
- The logger checks the ledger every sample, so a reservation of a session that died ends
  within half a minute.

**Advice on a grant** (with the logger):

- A grant whose processes keep more cores busy than 1.25 × what it got, two samples in a
  row, or that wrote more than the disk space it reserved, is *over*.
- One that has used less than a tenth of its cores for ten minutes is *idle*.
- The holder's next answer leads with it (`flags`, and the advice to lower its parallelism,
  amend or release), `oomph reservations` names it, and both front ends show it.
- It is advice: nothing is taken away.

**A history that outlives the agents.** Every edit and every finished reservation is
recorded in `/Users/Shared/oomph/reservations.jsonl` (14 days kept):

- its span from request and grant to its *actual* end: the release, the expiry, the
  holder's exit;
- its size over time, the peak it really used and how it ended;
- ids carry the request time, so they stay unique even if the ledger is reset;
- a short agent key, the same for every reservation of one Claude session, so a session's
  reservations can later be told apart from another's after it is gone;
- the agent's place in a palette of six colours, chosen once when the agent first reserves,
  so every view draws one session in one colour.

`oomph reservations --history` and MCP `reservation_history` read it.

**Visible everywhere.** `oomph check` turns *tight* when other sessions' reservations exceed
what's free, and the logger records them in each sample, so an incident report shows what was
planned at the time. The popup shows every reservation under the memory chart
([app.md](app.md#reservations)).

## The shared folder is not trusted

Every user can write to `/Users/Shared/oomph`, so anyone could plant a link, a FIFO or a huge
file there. So oomph:

- never follows a link there, not even when the folder itself was replaced by one;
- takes only plain files of bounded size;
- writes every file as a new one renamed into place;
- gives up with "busy" instead of hanging on a held lock.

Nothing running as root ever opens anything in it. The logger's ledger work runs in a child
as `nobody` that the sampler never waits for, and `sudo oomph reserve` (any root caller) runs
its ledger operation as the user who ran sudo.
