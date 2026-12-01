# Files, settings and privacy

[← README](../README.md)

- [Files](#files)
- [Settings](#settings)
- [Privacy](#privacy)

## Files

### On a Mac

| Path | What |
|---|---|
| `/Library/Logs/oomph/current.json` | the latest sample plus daemon status |
| `/Library/Logs/oomph/samples-YYYY-MM-DD.jsonl[.gz]` | one sample per line, every figure the charts read; older days compressed; kept 14 days |
| `/Library/Logs/oomph/procs-YYYY-MM-DD.jsonl[.gz]` | each sample's process lists (the biggest processes, groups, Claude sessions, the busiest per resource), joined to the day's samples by `t`; compressed and kept with them |
| `/Library/Logs/oomph/events.jsonl` | memory kills, pressure changes (flapping batched), sleep gaps vs. stalls, unowned memory, notifications, `thermal`, `cpu_saturated` (and `_cleared`), `disk_low` per disk, `disk_filling` and `volume` |
| `/Library/Logs/oomph/incidents/<id>/` | `report.html`, `incident.json`, `syslog.txt`; kept 90 days |
| `/Library/Logs/oomph/netdays.json` | this machine's internet bytes per network and day (62 days), what a metered network's cap is counted from |
| `/Library/Logs/oomph/ioreport.json` | how often the IOReport helper crashed since the Mac started (only when it is switched on) |
| `/usr/local/libexec/oomph/` | a link to the installed daemon and CLI, `/usr/local/libexec/oomph-<version>/` |
| `/usr/local/bin/oomph` | the command |
| `/Library/LaunchDaemons/local.oomph.daemon.plist` | the daemon's launchd job (replaced by every install) |
| `/Library/Application Support/oomph/config.json` | settings that survive updates (optional, [below](#settings)) |
| `/Library/Application Support/oomph/share/` | sharing (only once turned on): its settings, certificate and key (root's), and `run/` (the `_oomph` account's: pairings, the active code, who is reading) |
| `/Library/LaunchDaemons/local.oomph.share.plist` | the share service's launchd job (only while sharing is on) |
| `~/Library/Application Support/oomph/machines/` | the machines you watch (`machines.json`, tokens in `secrets.json`) and a mirror of each |
| `~/Library/Application Support/oomph/top.json` | `oomph top`'s remembered span, glyphs, colours and selection |
| `~/Library/Application Support/oomph/src` | the clone that **Upgrade** builds from |
| `/Users/Shared/oomph/ledger.json` | the sessions' reservations and the last 100 finished ones (shared by all users; advisory) |
| `/Users/Shared/oomph/reservations.jsonl` | every reservation edit and finished reservation, one JSON record per line; kept 14 days |
| `/Users/Shared/oomph/networks.json` | each network's line figure, label and data cap, with who set them and when (`oomph net`) |

All in, that is roughly 50–150 MB of logs. The daemon itself uses about 25 MB of memory and
no measurable CPU.

### On Linux

| Path | What |
|---|---|
| `/var/log/oomph/` | the logger's samples, events and incidents, as `/Library/Logs/oomph` on a Mac |
| `/var/lib/oomph/ledger/` | the machine's reservation ledger (with the logger installed) |
| `$XDG_STATE_HOME/oomph/ledger/<machine>/` | a user's own ledger, without the machine's logger |
| `$XDG_STATE_HOME/oomph/` | `top.json`, and the mirrors of watched machines in `machines/` (`~/.local/state/oomph`) |
| `/etc/oomph/config.json` | settings ([below](#settings)) |
| `/etc/oomph/alert.d/`, `/etc/oomph/alert.secret` | alert scripts and their secrets ([linux.md](linux.md#alerts)) |
| `/etc/systemd/system/oomphd.service` | the logger's unit |
| `/usr/local/libexec/oomph/` | a link to the installed daemon and CLI, `/usr/local/libexec/oomph-<version>/`; the alert examples in `alert.d.examples` |
| `/usr/local/bin/oomph` | the command (system install) |
| `/var/lib/oomph/daemon/` | the logger's own state |
| `~/.local/bin/oomph`, `~/.local/lib/oomph` | the per-user install |

## Settings

Switches that should survive updates go into the settings file:

- on a Mac: `/Library/Application Support/oomph/config.json`;
- on Linux: `/etc/oomph/config.json`.

It is a JSON object that no install or upgrade writes: `{"<switch>": value}`, the switch's
name without `OOMPH_` and in lower case. An `OOMPH_<SWITCH>` variable in the environment takes
precedence.

The file is read only if it and its folder belong to root and nobody else can write them
(`sudo mkdir -p "/Library/Application Support/oomph"`, then edit the file with `sudo`);
otherwise it is ignored.

| Switch | Effect |
|---|---|
| `"ioreport": true` | the GPU's figure at full speed, from the IOReport helper (`false` switches it off; [recording.md](recording.md#the-gpu-at-full-speed)) |
| `"no_ioreport": true` | never start the IOReport helper, also once it is on by default |
| `"gpu_reservations": true` | GPU reservations, `--gpu` and `--gpu-mem` (off by default; read per request, no restart) |
| `"net_reservations": true` | reservations of the internet line, `--net`, `--net-up` and `--net-rate` (off by default; read per request, no restart) |
| `"cpu_reservations": false` | no reservations of cores, `--cpu` (on by default) |
| `"disk_reservations": false` | no reservations of disk space, `--disk` (on by default) |

The app has one switch of its own:
`defaults write local.oomph.menubar connectSheet -bool YES` shows the connect popover as a
sheet ([machines.md](machines.md#tabs-in-the-app)).

## Privacy

**What the logs hold.** Process names and working directories, never command-line arguments
or file contents. They are readable by every user on the Mac. They also hold:

- how much CPU, GPU time and disk writing each process used;
- the names and mount points of the disks oomph records (a volume's name can say something:
  `oomph volumes hide` keeps it out of your own lists, not out of the logs);
- how much each process moved to and from the internet, never with whom (remote addresses are
  not kept);
- the network's identity: its router's MAC address, or its gateway and subnet.

**The network's identity stays on the Mac.** What goes to a watching machine leaves it out,
and the answers to Claude (MCP, `oomph check --json`, `oomph status --json`, and `oomph net`'s
text) name the network by its label or by a hash of it. Only `oomph net list` and the `--json`
answers of `oomph net` show the key itself, for your own tools.

**No telemetry.** oomph does not talk to the network unless you ask it to:

| When | What leaves the machine |
|---|---|
| you turn on the AI analysis with Claude or OpenAI | for each AI report: figures, process names, project paths and the names and mount points of recorded disks from the logs, to that provider (Ollama keeps it local) |
| you check for upgrades | a request to GitHub |
| you run `oomph net test` | Apple's networkQuality moves a few hundred MB to and from Apple's test servers |
| you **share this Mac** (off by default, needs an administrator, only on the networks you turn it on for) | its logs, to the viewers you paired |
| you **watch one that was shared with you** | a connection to that machine |

- Shared data goes directly between your machines, encrypted, and nowhere else.
- A watching machine only connects while its popup is open (and a minute after), or while you
  run `oomph remote add`, `oomph remote sync` or `oomph top` (with another machine as a tab) in
  a terminal.
- `oomph top --ssh host` shows that account's machines there as they were last received, and
  never makes that host connect to them.
- Another machine's data goes to an AI provider only if its owner allowed it there
  (`sudo oomph share ai on`; off by default).
