# Contributing

[← README](README.md)

Pull requests are welcome and appreciated. Bug reports and feature ideas go in
[Issues](https://github.com/kleinzeug/oomph/issues). If it is about a memory incident,
attaching the incident's `report.html` (check it for anything private first) helps a lot.

- [`main` is the release branch](#main-is-the-release-branch)
- [Building](#building)
- [Tests](#tests)
- [Layout](#layout)

## `main` is the release branch

Work happens on `feature/…` branches, each with a pull request, so CI runs on it before it
reaches anyone. `main` moves only by a release:

1. the work is merged;
2. a release commit `oomph X.Y.Z: …` names what changed;
3. `main` is pushed together with its tag `vX.Y.Z`.

```mermaid
gitGraph
  commit id: "oomph 1.16.3" tag: "v1.16.3"
  branch feature/something
  checkout feature/something
  commit id: "the change"
  commit id: "its tests"
  checkout main
  merge feature/something
  commit id: "oomph 1.16.4" tag: "v1.16.4"
```

So a clone of `main` builds a tagged version, and **Upgrade** offers only releases. A pull
request whose CI is red is not merged.

- Push tags one push at a time: GitHub starts no workflow for more than three tags pushed at
  once.
- A minor version (1.16) is a format line: anything that changes a file's or the wire's
  format starts a new minor ([CHANGELOG.md](CHANGELOG.md)).

## Building

```sh
./build-app.sh               # builds ~/Applications/oomph.app (needs macOS 14+, Xcode 16+ or its Command Line Tools)
./build-app.sh /some/dir     # builds into another folder
sudo ./install.sh            # installs the logger this checkout carries
```

The version comes from `git describe` ([CHANGELOG.md](CHANGELOG.md)). The daemon and the CLI
are Python 3.9 with the standard library only, run by the system's `/usr/bin/python3`.

## Tests

Before sending a change, `/usr/bin/python3 -I tools/selftest.py` runs the same end-to-end
check of the daemon and CLI as CI: no `sudo`, nothing installed.

```sh
/usr/bin/python3 -I -B tools/selftest.py               # the end-to-end check (CI runs it too)
/usr/bin/python3 -I -B tools/selftest.py --list        # its sections, numbered
/usr/bin/python3 -I -B tools/selftest.py top ledger    # only the sections whose title has one of the words
OOMPH_SELFTEST_PORTABLE=1 /usr/bin/python3 -I -B tools/selftest.py   # the Linux half, tried on a Mac
/usr/bin/python3 -I -B tools/roottest.py               # what only root may not do: a dry run as you
                                                       # (CI runs it with sudo)
```

The tests never touch the installed logger's files, the real ledger or `networks.json`, and
they ignore the machine's settings file. CI also builds the app, renders the popup from
fixtures, runs the Linux tests on Ubuntu, Debian and Rocky Linux, and checks that a fresh
clone builds with one command.

## Layout

```
daemon/oomph                      the command: imports oomph.py from its bytecode (installed as /usr/local/bin/oomph)
daemon/oomphd.py                  the sampler daemon (root)
daemon/oomph_proc.py              children read with a cap and a deadline, always reaped; nobody's ids (both backends)
daemon/oomph_measure.py           what measures apart from the logger: rates, the GPU at full speed, disks, process summaries
daemon/oomph.py                   the CLI, the ledger, the hook and the MCP server, the path table
daemon/oomph_report.py            the summaries and the HTML reports (the report, html and incident pages; the logger's)
daemon/oomph_alert.py             Linux: the alert hooks in /etc/oomph/alert.d (`oomph alert`)
daemon/oomph_darwin.py            everything that measures a Mac (the backend the daemon and CLI call)
daemon/oomph_jetsam.py            a Mac's kill watcher: the unified log streamed, launchd's jetsam exits polled
daemon/oomph_linux.py             everything that measures a Linux machine, from /proc and /sys (no root); kills
                                  from the journal, NVIDIA cards through nvidia-smi
daemon/oomph_ioreport.py          the IOReport helper: the GPU's performance states, as nobody (never root)
daemon/oomph_gpu.py               GPU reservations: the NVIDIA pools per card, a Mac's GPU; loaded only when a
                                  request or lease has a GPU part
daemon/oomph_top.py               `oomph top`: the keys, the dialogs, the loop, settings, `--once` and `--ssh`'s programs
daemon/oomph_topdata.py           `oomph top`'s data: the logger's files read (bounded), the days, the history, the model
daemon/oomph_topmachines.py       `oomph top`'s machines: machines.json and the mirrors, the sync child, the worker thread
daemon/oomph_topterm.py           `oomph top`'s terminal: capabilities, the input decoder, raw mode, the probes, --ssh
daemon/oomph_view.py              `oomph top`: draws the frame (pure: no I/O, no clock)
daemon/oomph_term.py              `oomph top`'s terminal layer: themes, capabilities, safe text, the frame, the writer
daemon/oomph_ports.py             what `oomph top` shares with the app, held by the vector files (the parity surface)
daemon/oomph_records.py           the reservation history's merge rules, shared by the CLI and `oomph top` (no imports)
daemon/oomph_traffic.py           internet traffic: parsing nettop and ss, the deltas, the network's identity,
                                  networks.json and `oomph net`; loaded only where a network is shown
daemon/oomph_netres.py            network reservations: the line's part of a lease, the logger's pools
daemon/oomph_net.py               the wire protocol and `oomph serve --stdio` (read only)
daemon/oomph_share.py             sharing this Mac (`oomph share`): the share folders, TLS, the peer gate, the front ends
daemon/oomph_sync.py              `oomph remote sync`: the client, coverage and the mirror writer
daemon/oomph_machines.py          another machine's address, machines.json entry and name (what `oomph top` reads them by)
daemon/oomph_remote.py            `oomph --machine NAME …`: another machine read here, its reports drawn here
daemon/oomph_ai.py                AI reports: a model reads the logs with read-only tools (`oomph ai-report`)
daemon/oomph_upgrade.py           upgrades from GitHub: check, changelog, build and its checks, install (`oomph upgrade`)
daemon/local.oomph.daemon.plist   the LaunchDaemon job
app/oomph.swift                   the menu-bar app (AppKit + SwiftUI + Swift Charts): its globals, the brand, main
app/Model.swift, Rules.swift      what the logs say and the rules over them (Foundation only); Fmt.swift, how times read
app/MachineStore.swift, Store.swift   a machine's files and the app's state
app/Tiles.swift, TimeAxis.swift, MemoryChart.swift, Palette.swift   the tiles, the time axis, the chart, the colours
app/PopoverView.swift, Connect.swift, AppDelegate.swift   the popup, connecting and sharing, the menu-bar shell
app/Discovery.swift               the Macs that share on this network (Bonjour), listed in the connect popover
app/PopupFrame.swift              the popup panel's frame under the icon and its animation (pure)
app/ConnectLog.swift              connect.log: connecting, pairing and sharing as they went, redacted (Foundation only)
app/Upgrade.swift                 the upgrade's swap: signing kept, the watchdog and rollback, `oomph upgrade install`
app/Render.swift, Vectors.swift   the renders and the vector harness the tools drive
app/Info.plist
build-app.sh                      builds oomph.app and bundles the daemon + scripts into it
install.sh / uninstall.sh         install or remove the daemon (run as root)
linux/install.sh, uninstall.sh    install or remove oomph for one Linux user, in ~/.local (no root), or with
                                  --system the machine's logger (root once; linux/system.sh)
linux/oomphd.service              the logger's unit: no capability, no network, no devices
linux/oomph-alert.path, .service  the alert hooks of /etc/oomph/alert.d (examples: linux/alert.d.examples)
skills/oomph/SKILL.md             the Claude skill
tools/selftest.py                 unprivileged end-to-end check of daemon + CLI (also run by CI)
tools/linuxtest.py                Linux: the backend on recorded machines, the CLI's exit codes, the installer
tools/linuxfixture.py             recorded Linux machines (/proc and /sys trees) for those tests
tools/roottest.py                 the same for what only root can show (CI runs it with sudo)
tools/brandlint.py                keeps the product's name (BRAND) apart from the command and paths
tools/chartvectors.py             holds `oomph top`'s chart maths to the app's (tools/vectors/chart.json)
tools/topfixture.py               the golden frames of `oomph top` (tools/golden/top), from fixed data
tools/toptest.py                  `oomph top` in a pseudo-terminal: keys, signals, --ssh; tmux as the oracle
tools/nettest.py                  the protocol's tests: serve, sync through a pipe, coverage, hostile input
tools/traffictest.py              the internet line: nettop's and ss's rows as hostile input (tools/fixtures/net),
                                  LAN or internet, the deltas, the identity, networks.json, `oomph net`; netrestest.py
                                  its reservations, quotatest.py metered networks, netviewtest.py the tile and top
tools/mirrorfixture.py            another machine's mirror, for `oomph.app --render-popup … --mirror DIR`
tools/renderfixture.py            renders that repeat themselves: `--render-popup … --fixture DIR --now T --no-liveness`
                                  and, with `--against OLD`, every state byte for byte against an older build
tools/spike_role_account.sh       a CI spike: a launchd job under a role account, time to first frame
tools/measure.py                  the release gates, measured on this machine's installed oomph
tools/ledgercompat.py             the ledger code of a frozen older release run against this checkout's, on one ledger
tools/sharetest.py                sharing this Mac: the share service, pairing and the peer gate (also as root on CI)
tools/gputest.py, reporttest.py   GPU reservations; another machine's reports drawn here
tools/connectvectors.py, linuxvectors.py   the connect popover's and a Linux tab's words, held to the app's
tools/popupframetest.swift        app/PopupFrame.swift on its own: the top stays put, only the bottom edge moves
tools/tabvectors.py               a tab's link (as `oomph top` judges it) and the strip's drag, held to the app's
tools/testkit.py, vectorkit.py, fixtureplat.py   what the tests share: checks, vector files, a stand-in Mac backend
tools/version.sh                  the version, from `git describe`
tools/social-preview.html         the website's social preview, rendered to docs/social-preview.jpg by render-card.swift
DESIGN.md                         the investigation and the design decisions
guide/                            the user guides the README links to; guide/images: renders of the popup
docs/index.html                   the website (GitHub Pages, served from /docs)
refactor/README.md                the 1.15.9–1.16.3 refactor: its plan, its gates and its decision log
```
