# Linux

[← README](../README.md)

- [For agents: the per-user install](#for-agents-the-per-user-install)
- [For the machine: the logger](#for-the-machine-the-logger)
- [Alerts](#alerts)
- [Updating and removing](#updating-and-removing)

oomph runs on **Ubuntu 22.04 and newer, Debian 12 and the RHEL 9 family** (Python 3.9+,
cgroup v2). There are two installs, and you can have both:

| | Per user | For the machine (`--system`) |
|---|---|---|
| needs root | no | once, to install |
| installs into | `~/.local` | `/usr/local/bin/oomph`, the service `oomphd` |
| readings | live | live, plus history, incidents and kills by name |
| reservation ledger | your own, shared by your own sessions | the machine's, `/var/lib/oomph/ledger`, shared by every local account |

## For agents: the per-user install

Agents get the same commands, MCP tools, skill and exit codes as on a Mac: `check`,
`reserve`, `run`, `mcp`, `hook`, `doctor` and `oomph top`. No root, nothing system-wide.
Inside a container or a limited cgroup it speaks about that cgroup. Memory, cores and disk
space can be reserved as on a Mac (cores and disk from 1.16.6; [agents.md](agents.md#reserving-more-than-memory)),
an NVIDIA card's memory and time once GPU reservations are switched on.

```sh
git clone https://github.com/kleinzeug/oomph.git
oomph/linux/install.sh       # ~/.local/bin/oomph; the skill and MCP server if Claude Code is set up
oomph doctor                 # what this machine offers; on RHEL 9 how to turn PSI on
```

- **In a container where the agent is root,** run `install.sh` and `uninstall.sh` as root: root gets its own
  `~/.local` and its own ledger, as any user does. Under `sudo` the installers refuse:
  install as yourself.
- **`sudo oomph run …`** reserves in the ledger of the user who ran sudo. If your sessions set
  `XDG_STATE_HOME`, keep it for sudo (`sudo --preserve-env=XDG_STATE_HOME`), or it uses the
  default `~/.local/state` and does not meet them.

## For the machine: the logger

```sh
sudo oomph/linux/install.sh --system     # the service oomphd, /usr/local/bin/oomph, the machine's ledger
oomph doctor                             # logger, kills, alerts, who may use the ledger
journalctl -u oomphd -p crit             # incidents as they open, and kills in them
```

```mermaid
flowchart LR
  J["the journal:<br/>OOM killer, systemd-oomd, earlyoom"] --> L
  P["/proc and /sys"] --> L
  N["nvidia-smi<br/>(a program of its own)"] --> L
  L["oomphd<br/>no capability, no network, no devices"] --> LOG[("/var/log/oomph<br/>readable by every account")]
  L --> LED[("/var/lib/oomph/ledger")]
  LOG --> ALERT["oomph-alert.path<br/>runs /etc/oomph/alert.d"]
```

**Locked down.** The logger runs as the systemd service `oomphd`, as the system user
`oomphd`, with **no capability, no network and no devices**. `systemd-analyze security
oomphd` rates it 0.8 (1.0 with the NVIDIA drop-in).

**What it records.**

- Every 30 s (5 s under pressure) into `/var/log/oomph`, readable by every local account as on
  a Mac. It keeps 14 days, with incidents (90 days) and their reports.
- **Kills** from the journal (the service is in group `systemd-journal`): the kernel's OOM
  killer, systemd-oomd and earlyoom, each victim counted once and named. `--no-journal` counts
  them without names.
- A **machine-wide kill** opens an incident at once, headlined by it. A container that keeps
  hitting its own memory limit makes one quiet incident a day, which `oomph incidents` leaves
  out (`--all` lists it).
- **CPU, disks, I/O and NVIDIA cards:** utilisation and memory per card and per process,
  through `nvidia-smi`, a program of its own. No GPU library is loaded into the logger; the
  installer lets the service open the cards.
- **The internet line:** the interface's totals only, since the logger has no network access
  ([network.md](network.md#on-linux)).

**The ledger** becomes the machine's, `/var/lib/oomph/ledger`, open to every local account as
`/Users/Shared/oomph` is on a Mac. `oomph doctor` says how to keep it to a group.

**Settings** go into `/etc/oomph/config.json`, as on a Mac
([reference.md](reference.md#settings)).

How Linux readings are named (Kernel, Available, Stalled, zram, groups) is in
[terminal.md](terminal.md#on-linux) and [machines.md](machines.md#a-linux-machine).

## Alerts

To hear of incidents elsewhere:

1. Put a script into `/etc/oomph/alert.d`. Examples for ntfy, a Slack webhook and mail are
   in `/usr/local/libexec/oomph/alert.d.examples`.
2. `sudo systemctl enable --now oomph-alert.path`.
3. `sudo oomph alert --test` tries it the way the unit runs it.

- Scripts run as a throwaway account that may reach the network, which the logger may not,
  with variables cut to a safe alphabet.
- They stay readable by every account (mode 755), so **secrets** (a topic, a webhook's URL, a
  password) go into `/etc/oomph/alert.secret` (root's, 0600). The unit hands it to them as
  `$CREDENTIALS_DIRECTORY/alert`.

## Updating and removing

| | Per user | For the machine |
|---|---|---|
| update (after a `git pull`) | `linux/install.sh` | `sudo linux/install.sh --system` |
| remove | `linux/uninstall.sh` | `sudo linux/uninstall.sh --system` |
| remove the logs, the ledger and the account too | | `sudo linux/uninstall.sh --system --purge` |
