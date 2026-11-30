# *oomph*

[![Build](https://github.com/kleinzeug/oomph/actions/workflows/build.yml/badge.svg)](https://github.com/kleinzeug/oomph/actions/workflows/build.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
![Platform: macOS 14+](https://img.shields.io/badge/platform-macOS%2014%2B-lightgrey.svg)
![Linux: agents and logger](https://img.shields.io/badge/linux-agents%20%2B%20logger-lightgrey.svg)

***oomph*** does two things for a Mac (or a Linux box) that runs heavy work:

- **It watches memory for you.** A menu-bar monitor keeps a papertrail of what happened
  to your RAM, swap and disk while you were away. The next *"Your system has run out
  of application memory"* dialog comes with an explanation.
- **It lets agents share RAM.** Claude sessions and other agents reserve the memory a
  heavy step needs before they start it (a Gradle build, a Playwright run, a model
  download). They take turns through one shared ledger instead of crashing each other,
  and you see every reservation over time, right under the memory chart.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="guide/images/popup-dark.png">
    <img src="guide/images/popup-light.png" width="576" alt="The oomph popup: memory, CPU, GPU and disk tiles, a 24-hour memory chart with away periods and incidents, and the reservations agents hold">
  </picture>
</p>

A [Kleinzeug](https://github.com/kleinzeug) tool: small tools, properly made.
Home: [kleinzeug.github.io/oomph](https://kleinzeug.github.io/oomph/) · Source: [github.com/kleinzeug/oomph](https://github.com/kleinzeug/oomph)

The name: **oom** (out of memory) + *oomph*, and the trailing **ph** is the author's initials.

## Contents

- [Why it exists](#why-it-exists)
- [Get it](#get-it): build on a Mac, activate the logger, Linux
- [How it works](#how-it-works)
- [The menu bar](#the-menu-bar)
- [Agents taking turns](#agents-taking-turns)
- [In the terminal](#in-the-terminal)
- [Privacy](#privacy)
- [The guides](#the-guides): everything in detail

## Why it exists

You leave the Mac alone for an hour with a few long-running jobs. You come back to the
Force Quit window, some processes are gone, and Activity Monitor says everything is fine.

***oomph*** was built for exactly that:

- A tiny root daemon, the **logger**, samples memory, swap, disk space and per-process
  footprints around the clock.
- It watches the system log for memory kills.
- It turns every **incident** into a report with charts of the minutes leading up to it.
- It never kills, pauses or throttles anything. It only keeps the record.

The incident that started it was a disk problem, not a memory leak. macOS grows swap in
1 GB files on the startup disk, and stops when the disk is nearly full:

```mermaid
flowchart LR
  A["You walk away"] --> B["macOS starts held-back work:<br/>Spotlight, Photos, AI models, backups"]
  B --> C["The memory compressor fills up"]
  C --> D["Swap needs to grow"]
  D --> E{"Room on the<br/>startup disk?"}
  E -- yes --> F["New 1 GB swapfile"]
  E -- no --> G["Kernel declares low swap"]
  G --> H["Jetsam kills processes,<br/>Force Quit dialog"]
```

On the author's machine, with about 10 GB of disk free, the log showed 60,850 jetsam kills
with reason `low-swap` in a single hour. Freeing about 50 GB fixed it.

> [!TIP]
> **Keep at least 20 GB free** and most of these dialogs never happen. oomph warns you when
> you drop below that. The full story, and every design decision, is in [DESIGN.md](DESIGN.md).

## Get it

Build it yourself: it is free, the source here is complete, and it takes about a minute.
There are no binaries.

### On a Mac

You need **macOS 14+** and **Xcode 16+**. Only its Swift compiler and SDK are used (there
is no Xcode project), so the Command Line Tools alone may suffice. The daemon uses the
system's `/usr/bin/python3` and only the Python standard library.

```sh
git clone https://github.com/kleinzeug/oomph.git
cd oomph

./build-app.sh               # builds ~/Applications/oomph.app
open ~/Applications/oomph.app
```

- `./build-app.sh /Applications` installs to `/Applications` instead.
- The app is ad-hoc signed; no Apple account is needed.
- It is developed on Apple silicon. `build-app.sh` targets the machine's own architecture,
  so Intel should work but is untested.

### Activate the logger

The app is only the viewer. The logging is done by a small daemon that runs as root,
because only root can see the memory footprint of *every* process, including the system
daemons that are often the ones growing.

Click the chip in the menu bar → **Activate** and enter your administrator password once.
Or from the terminal:

```sh
sudo ./install.sh            # again to update; sudo ./uninstall.sh removes it
```

What the installer puts where, how upgrades work and how to remove everything:
[guide/app.md](guide/app.md#activating-the-logger).

### On Linux

On Ubuntu 22.04+, Debian 12 and the RHEL 9 family, agents get the same commands, MCP tools
and skill as on a Mac, without root. The logger is an optional system service.

```sh
git clone https://github.com/kleinzeug/oomph.git
oomph/linux/install.sh                   # for you: ~/.local/bin/oomph, the skill and MCP server
sudo oomph/linux/install.sh --system     # for the machine: the logger oomphd (root once)
oomph doctor                             # what this machine offers, and what to fix
```

Details, alerts and containers: [guide/linux.md](guide/linux.md).

### Make Claude sessions memory-aware

Paste this into a Claude Code session. The popup's link button (🔗) copies it for you:

```
Add the oomph skill to this project: run `mkdir -p .claude/skills/oomph && cp /usr/local/libexec/oomph/skills/oomph/SKILL.md .claude/skills/oomph/SKILL.md`, then read .claude/skills/oomph/SKILL.md and follow it for the rest of this session.
```

Or once for every session: `oomph setup-claude`. More ways, and what a session gets:
[guide/agents.md](guide/agents.md).

## How it works

```mermaid
flowchart LR
  subgraph root["runs as root"]
    L["logger<br/>(oomphd)"]
  end
  L -- "a sample every 30 s,<br/>5 s when tight" --> LOGS[("/Library/Logs/oomph<br/>samples, events, incidents")]
  LOGS --> APP["menu-bar app"]
  LOGS --> CLI["oomph command<br/>and oomph top"]
  CLI --- MCP["MCP server, hook, skill"]
  MCP --- A1["Claude session A"]
  MCP --- A2["Claude session B"]
  CLI <-- "reserve, release" --> LEDGER[("/Users/Shared/oomph<br/>reservation ledger")]
  L -. "checks every sample,<br/>as nobody" .-> LEDGER
  APP -. "reads" .-> LEDGER
```

- The **logger** samples, detects incidents, writes reports and keeps 14 days of history
  (incidents 90 days). It uses about 25 MB of memory and no measurable CPU.
- The **app**, the **`oomph` command** and **`oomph top`** only read what the logger wrote.
  The agent commands (`check`, `reserve`, `run`, the MCP server) also work without the
  logger: they then measure live.
- Agents **reserve** through the CLI or the MCP server. The ledger is a shared file locked
  with `flock`; no daemon is needed for it.

## The menu bar

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="guide/images/chip-dark.png">
  <img src="guide/images/chip-light.png" width="368" alt="The menu-bar chip: green 18G, yellow 4.2G, red 0.6G, a hollow chip with ×, and the same chips with a red disc">
</picture>

The chip shows how much physical memory is free right now, the same figure Activity Monitor
arrives at (Physical Memory − Memory Used): `12G`, `4.2G`.

| Chip | Meaning |
|---|---|
| green | memory is fine |
| yellow | memory is *tight* (pressure *warning*) |
| red | memory is *critical* |
| hollow with **×** | logging is off: click to activate |
| red disc | a disk is critical |

Click it for the popup:

- **Tiles** for memory, CPU, GPU, disk and the network, each with its figure, a meter, the
  biggest consumer and one flag. Click a tile to chart that resource; **⌘-click** adds
  another below it.
- **A chart** of all history (∞, on a logarithmic axis), 24 h, 6 h or 1 h. Periods you were
  away are shaded, gaps are hatched, incidents are marked in red. Hover for the readings.
- **Bookings and "Reserved by agents":** every reservation over time, in its agent's colour.
- **Incidents:** click one to open its report.
- **Report** writes an HTML report of the range; **✦** adds an AI analysis of it.

New to it? Hover the chip in the popup's top-left corner and click the **?** for a tour.
Everything else, including the keyboard and the AI analysis:
[guide/app.md](guide/app.md).

## Agents taking turns

Two sessions that each see "8 GB free" and each start a 6 GB build at the same moment are
how a Mac runs out. So heavy steps are announced first, in a shared queue:

```mermaid
sequenceDiagram
  participant A as Session A
  participant O as oomph ledger
  participant B as Session B
  A->>O: oomph run --reserve 6G -- ./gradlew assembleDebug
  O-->>A: granted r7, the build runs
  B->>O: reserve_memory(gb: 4, purpose: "jest full suite")
  O-->>B: queued first in line: only 1.9 GB available, r7 is ahead
  Note over B: keeps working on light things,<br/>asks again with its ticket
  A->>O: the build exits: r7 released, peak 4.8 GB recorded
  B->>O: asks again
  O-->>B: granted r8, the tests start
```

- **Fair:** a request is granted when it fits into free memory minus a safety margin,
  first come, first served.
- **Not only memory:** cores, disk space and, behind switches, GPU memory and the internet
  line can be reserved the same way.
- **Self-cleaning:** a reservation ends when its holder exits or stops asking.
- **Advisory:** oomph never stops anything. Taking turns is something the sessions agree on
  through the skill.

```sh
oomph check                                                   # ok / tight / critical; exit 0 / 1 / 2
oomph run --reserve 6G --for "gradle build" -- ./gradlew assembleDebug
oomph run --cpu 4..12 -- make -j{cpu}                         # cores: {cpu} becomes the number granted
oomph reservations                                            # who holds or waits for how much
```

The rules, every command and the MCP tools: [guide/agents.md](guide/agents.md).

## In the terminal

Everything the app shows is also available in the terminal, without `sudo`.
`oomph top` is the popup in a terminal window, driven by the keyboard:

```text
 oomph  studio                                         3.3G free  Normal  13:27
  Memory  1 waiting CPU                GPU                Disk
 32.7 / 36 GB       –                  –                  63 GB free
╭─ ∞  24h  6h  1h ──── ■ Wired 7.2 ■ App 15.2 ■ Compressed 10.3 ■ Swap 0.0 GB ─╮
│  ┃▆▁         ┊    ╱╱╱╱         ┊  ╱╱╱╱╱╱╱╱╱╱╱╱╱╱╱╱╱           ┃     ┊     48G│
│_ ┃▅▂▄_ _ _ _ ▁ _ _╱╱╱╱ _ _ _ _ ┊ _╱╱╱╱╱╱╱╱╱╱╱╱╱╱╱╱╱_ _ _ _ _ _┃▃▁_ _┊_ _  36G│
│▅▅┃███▇▅▅▄▅▅▅▆███▄▁╱╱╱╱   ▁     ┊  ╱╱╱╱╱╱╱╱╱╱╱╱╱╱╱╱╱      ▃▇▆▆▅┃█▇▇▆▇▇▇█▇     │
│█▁┃█▃▁▁▁██▁▁▁▁▅▃▃██╱╱╱╱████████▄▃▄▃╱╱╱╱╱╱╱╱╱╱╱╱╱╱╱╱╱▃▃▃▃▃▂▂▄▃▁▂┃▄▃▂▂▃▂▂▃▃  24G│
│██┃███████████████▆╱╱╱╱▄▅▆▆▅▅▅▅▃▂▃▂╱╱╱╱╱╱╱╱╱╱╱╱╱╱╱╱╱▂▃▃▃▃▂█████┃█████████     │
│██┃████████████████╱╱╱╱████████████╱╱╱╱╱╱╱╱╱╱╱╱╱╱╱╱╱██████▁████┃██▁▁▁▁█▁█     │
│▇▇┃▇▇▇▇▇▇▇▇▇▇▇▇▇▇▇▇╱╱╱╱▇███████████╱╱╱╱╱╱╱╱╱╱╱╱╱╱╱╱╱███████████┃█████████     │
│            18:00            Fri 20             06:00              12:00      │
├─ Reserved by agents ───────────────────────── 12.0 GB · 39 in the last 24 h ─┤
│           ▄  ┊                 ┊                 ┊               ▃ ▁┊  ▒  24G│
│▃▄ ▃▂▁▁  ▁▆▄▃▃▅▁▁               ┊                 ┊             ▁▁▅▃▄▄ ▄▅     │
│  □ 8G     docker build api        atlas            waiting 40 s · for memory │
│  ■ 6G     gradle assembleDebug    atlas                using 4.1G · 18m left │
│  ■ 4G     pytest -n 8             ml-eval              using 1.3G · 26m left │
│  ■ 2G     pnpm check              webshop              using 0.3G · 29m left │
├─ Incidents ────────────────────────────────────────── 1–2 of 3 in 90 days ▾ ─┤
│  ○ Fri 20 10:29  memory pressure critical                              7 min │
│  ○ Thu 19 14:22  14 processes killed for memory in 60 s    14 kills · 28 min │
╰──────────────────────────────────────────────────────────────────────────────╯
 q quit  ? help  a apps  ←→ span  ↑↓ select  s sessions      Logging every 30 s
```

```sh
oomph status                    # memory, swap, disk, idle state, top apps, agent sessions
oomph report --last 2h          # timeline, biggest risers, kills and events
oomph incident latest --html    # open the latest incident's report
oomph doctor                    # what works here and what to fix
oomph top --ssh build-mac       # the dashboard of another machine, over ssh
```

Every command and every key: [guide/terminal.md](guide/terminal.md).

## Privacy

- The logs hold process names, working directories and resource figures, never
  command-line arguments or file contents. Every user on the Mac can read them.
- **No telemetry.** oomph talks to the network only when you ask it to: an AI analysis
  with a cloud provider, the upgrade check, `oomph net test`, or sharing with your own
  machines.
- Shared data goes directly between your machines, encrypted, and nowhere else.

The details: [guide/reference.md](guide/reference.md#privacy).

## The guides

| Guide | What is in it |
|---|---|
| [The app](guide/app.md) | the chip, the popup and its keys, the tour, reports, AI analysis, activating and upgrading |
| [What gets recorded](guide/recording.md) | every reading, when an incident opens, its report, the warnings, CPU and GPU |
| [Agents](guide/agents.md) | the skill, the MCP server and the hook, every command, the rules of taking turns |
| [In the terminal](guide/terminal.md) | the `oomph` command and `oomph top` |
| [The internet line](guide/network.md) | traffic per process, the line's speed, data caps, reserving bandwidth |
| [Other machines](guide/machines.md) | sharing a Mac, watching over ssh, tabs, reading another machine |
| [Linux](guide/linux.md) | the per-user install, the logger, alerts, Linux in its own words |
| [Files, settings and privacy](guide/reference.md) | every path, the settings file, what is kept and what leaves the machine |
| [DESIGN.md](DESIGN.md) | the investigation and the design decisions |
| [CHANGELOG.md](CHANGELOG.md) | what changed in each release |
| [CONTRIBUTING.md](CONTRIBUTING.md) | the release branch, the tests, the source layout |

## Contributing

Pull requests are welcome and appreciated; [CONTRIBUTING.md](CONTRIBUTING.md) has the
workflow and the tests. Bug reports and feature ideas go in
[Issues](https://github.com/kleinzeug/oomph/issues). If it is about a memory incident,
attaching the incident's `report.html` (check it for anything private first) helps a lot.

## License

[MIT](LICENSE): clone it, build it, change it, ship your fork. If you improve
***oomph***, sending the change back upstream as a pull request is appreciated
(a request, not a condition).

## Support the work

If ***oomph*** saved you from staring at the Force Quit window wondering what just
happened:

<a href="https://www.buymeacoffee.com/holzschneider" target="_blank"><img src="https://cdn.buymeacoffee.com/buttons/v2/default-yellow.png" alt="Buy Me A Coffee" height="50" width="180"></a>
