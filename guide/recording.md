# What gets recorded

[← README](../README.md)

- [Every sample](#every-sample)
- [Incidents](#incidents)
- [Warnings and events](#warnings-and-events)
- [CPU, GPU and disks](#cpu-gpu-and-disks)
- [Why your Mac runs out of memory when you walk away](#why-your-mac-runs-out-of-memory-when-you-walk-away)

The logger never kills, pauses or throttles anything. It only keeps the record.

## Every sample

Every 30 seconds, and every 5 seconds while things are getting tight:

| | |
|---|---|
| System memory | pressure level, app memory, wired, compressed, file cache, free |
| Swap | used, total, number of swapfiles |
| Disk | free space on the data volume (swap lives there too) |
| You | seconds since the last keyboard/mouse input, display on/off, screen locked, who is keeping the Mac awake |
| Processes | the 25 biggest by physical footprint, and the 15 biggest apps with all their helper processes added up |
| Agent sessions | every `claude` process with its whole process tree: project directory, total memory, biggest child |
| Memory kills | jetsam kills from the system log, aggregated per sample with their reasons |
| Unowned memory | memory no running process accounts for: normally a few GB; a large, lasting amount is a leak outside the processes (e.g. in the GPU driver) that only a restart frees |
| CPU, GPU, disks | cores busy (per process too), the thermal level, the GPU and its memory, reads and writes, free space per disk ([below](#cpu-gpu-and-disks)) |
| Internet traffic | download and upload through the internet line in Mbit/s, the busiest processes by name, this machine's bytes per network and day; traffic to the LAN (a NAS, another Mac) is told apart and left out; never with whom ([network.md](network.md)) |
| Reservations | what agents hold and wait for, so an incident report shows what was planned at the time |

Samples are kept 14 days; where they go is in [reference.md](reference.md#files).

## Incidents

An **incident** opens when:

- memory pressure goes critical;
- macOS starts killing processes for memory (≥ 10 jetsam kills in a minute);
- it reports kills for `low-swap` or similar reasons;
- the out-of-memory dialog appears;
- more than 40 % of RAM (at least 16 GB) belongs to no process for a minute;
- the Mac is awake but so starved that oomph itself can't run for a minute.

It is named after its most severe cause, so a kill that follows critical pressure becomes
the headline. You get one notification, and one more if such a kill joins later. An
incident longer than two hours is closed and continues in a new one.

Once it is over, the incident folder holds:

- **`report.html`**, a self-contained page with charts and tables:
  - memory vs. RAM with away periods, critical-pressure stretches and kills;
  - the top five apps stacked;
  - free disk vs. swap size (gaps without data are hatched);
  - the biggest risers as a list, or as a tree by owner, parent process and app;
  - the agent sessions at the peak and the most-killed services;
  - the events newest-first, with a text and time filter;
  - the cores busy, the GPU (at full speed or busy time), GPU memory and the free space of
    each recorded disk; who was busiest on the CPU and the GPU at their peaks and who wrote
    most to disk; peak-cores and peak-GPU columns for the risers.

  Click any row to highlight that process (or app) in every table.
- **`incident.json`**, the same summary as data.
- **`syslog.txt`**, the relevant 15 minutes of the system log.

Incidents are kept 90 days. `oomph incidents` lists them, `oomph incident latest --html`
opens the newest report.

## Warnings and events

- **Low disk.** oomph warns you once (every six hours at most) when free disk space drops
  below **20 GB** ([why that matters](#why-your-mac-runs-out-of-memory-when-you-walk-away)),
  and, per disk, when a disk it watches (`oomph volumes`) runs low.
- **A disk filling up.** When a watched disk loses 2 GB or more within two minutes, at a
  rate that reaches its critical floor within 30 minutes, the logger records it with the
  processes writing most. It notifies you (once in 30 minutes) when that is less than ten
  minutes away.
- **Events** are also recorded when the thermal level changes, when the cores stay 90 %
  busy for ten minutes (and when that is over), and when a disk is mounted, unmounted,
  watched or no longer watched.

## CPU, GPU and disks

The logger also records the CPU (cores busy, per process too), the thermal level, the GPU
(how busy, from the IO registry, and its memory), reads and writes to disk, and the free
space of the system's disk and of other fixed disks (an external SSD; not memory cards, disk
images, backup or network volumes). `oomph status`, `oomph check` and the popup's tiles show
them.

`oomph volumes watch /Volumes/Scratch` pins such a disk for you: its free space then counts
in your `oomph check` and hook like the system disk's (`unwatch`, `hide`, `unhide` likewise).
`oomph volumes --all` lists the disks oomph records, and the ones it ignores and why.

### The GPU at full speed

How busy the GPU is says little on its own: an idle desktop keeps it busy half the time, at
its lowest speed. So the logger can also record how much of the GPU's capacity **at full
speed** was used, from the system's IOReport library.

- Only a helper process running as `nobody` loads that library, never the logger itself,
  which runs as root.
- `oomph doctor` says whether it is on by default in your version and whether it works.
- Where it is not on, add `"ioreport": true` to the [settings file](reference.md#settings)
  and restart the logger: `sudo launchctl kickstart -k system/local.oomph.daemon`.
  `"no_ioreport": true` keeps it off either way.
- `oomph status` then says "% of full speed" instead of "busy … of the time".
- A helper that crashes four times, or whose readings do not fit the Mac, is switched off
  until the Mac restarts or macOS is updated (`/Library/Logs/oomph/ioreport.json` keeps the
  count).

## Why your Mac runs out of memory when you walk away

The incident that led to ***oomph*** turned out to be a disk problem, not a memory leak.

macOS swap is not a fixed partition: it grows in 1 GB swapfiles on your startup disk, and
macOS stops adding them when free space runs low. When you are idle, macOS starts the work
it holds back while you are busy: Spotlight indexing, Siri and Apple Intelligence models,
Photos analysis, backups. Add that to a heavy workload and:

```mermaid
flowchart TD
  A["The memory compressor fills up"] --> B["Swap needs to grow"]
  B --> C{"Room on the<br/>startup disk?"}
  C -- yes --> D["New 1 GB swapfile:<br/>slow, but nothing dies"]
  C -- no --> E["The kernel declares low swap"]
  E --> F["Jetsam starts killing processes"]
  F --> G["The Force Quit dialog appears"]
```

On the author's machine, with ~10 GB of disk free, the log showed 60,850 jetsam kills with
reason `low-swap` in a single hour. Freeing ~50 GB fixed it.

**Keep at least 20 GB free** and most of these dialogs never happen. The full story, and
every design decision, is in [DESIGN.md](../DESIGN.md).
