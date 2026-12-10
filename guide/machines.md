# Other machines

[← README](../README.md)

- [Two ways to connect](#two-ways-to-connect)
- [Sharing a Mac](#sharing-a-mac)
- [Watching](#watching)
- [How it is secured](#how-it-is-secured)
- [Tabs in the app](#tabs-in-the-app)
- [A Linux machine](#a-linux-machine)
- [In the terminal](#in-the-terminal)
- [Reading another machine](#reading-another-machine)
- [Links](#links)

A Mac can watch other machines, read-only: Macs that are shared with it over the network,
and any machine with oomph installed that it can reach over `ssh`.

## Two ways to connect

```mermaid
flowchart LR
  subgraph here["The Mac you sit at (no sudo)"]
    V["app or oomph top"] --> SYNC["oomph remote sync"]
    SYNC --> MIR[("a mirror per machine<br/>~/Library/Application Support/oomph/machines")]
  end
  subgraph shared["A shared Mac"]
    SH["local.oomph.share<br/>as _oomph, read-only"] --> LOGS1[("/Library/Logs/oomph")]
  end
  subgraph any["Any machine with oomph"]
    SS["oomph serve --stdio<br/>read-only"] --> LOGS2[("its logs")]
  end
  SYNC -- "same network, TLS,<br/>paired with a code" --> SH
  SYNC -- "ssh" --> SS
```

- **Sharing** opens a port on the shared Mac, only on the networks you turn it on for, and
  only for viewers paired with a one-time code.
- **ssh** needs nothing on the other side but oomph. A laptop is best watched over `ssh`:
  that opens no port of ours.

## Sharing a Mac

On the Mac to be watched (an administrator; off by default):

```sh
sudo oomph share on --pair        # share it on the networks it is on now, and print a pairing code
sudo oomph share pair             # a new one-time code (10 minutes, five tries) for the next viewer,
                                  # and its link, oomph://CODE@HOST (share on --pair prints both too)
oomph share status                # on which networks, who is paired, who is reading now
sudo oomph share revoke c-4f2a9d10   # end one viewer's access (its live connection ends within seconds)
sudo oomph share ai on            # let viewers send this Mac's data to their AI analysis (off by default)
sudo oomph share off [--forget]   # stop sharing (--forget: a new key, every viewer pairs again)
```

`sudo oomph share allow CIDR` adds a routed range such as a tailnet (at most a /8, or a /32 for IPv6;
`allow --remove CIDR` takes it away).

## Watching

On the Mac you sit at (no sudo):

```sh
oomph remote add studio.local    # asks for the code `share pair` showed, pairs, then mirrors its 14 days
oomph remote add 'oomph://K7QF-2M9X-D4TR@studio.local'   # or the link: code and address in one (the code is
                                  # then on the command line, where ps shows it; the address alone asks for it)
oomph remote add sam@atlas        # or over ssh: nothing to set up there but oomph
oomph remote list                 # the machines watched, and how each link is
oomph remote probe studio.local  # it doesn't connect? every address tried: TCP, TLS and the key (no code sent)
oomph remote sync                 # follow them live in this terminal (the app does this while its popup is open)
oomph remote sync --once          # catch every watched machine up once
oomph remote rename studio Studio # the tab's name
oomph remote order atlas studio   # the tabs' order (in the app: drag a tab; This Mac stays first)
oomph remote remove studio        # stop watching (forget: also its history here and its pairing there)
```

A link names the other Mac by its local hostname (System Settings › General › Sharing ›
Local hostname), the name Bonjour answers for, not by its host name, which a Mac without one
set takes from the router and nobody else can resolve. `oomph share status` there shows the
name it hands out.

Under the hood, `oomph serve --stdio` answers for a machine on its standard streams (read
only; what ssh runs), and `oomph remote sync --once [--into DIR] -- COMMAND` mirrors the
machine whose `serve --stdio` COMMAND starts into a directory that every reader understands.

## How it is secured

- Sharing is a second, optional service (`local.oomph.share`) that launchd starts once per
  connection as a role account of its own, `_oomph`: never as root and never inside the
  logger. It only reads what every user of that Mac can read in its logs.
- **Before a byte is read**, a peer must be on the same network, one that sharing was turned
  on for (or in a range added with `share allow`).
- Then **TLS** with the Mac's own key, which the viewer pins at pairing.
- **The pairing code is never sent.** Both sides prove they know it, so a machine in between
  cannot pair.
- Each viewer keeps a token in a file only it can read
  (`~/Library/Application Support/oomph/machines/secrets.json`) and its mirror of the other
  machine next to it, in the same layout as `/Library/Logs/oomph`.
- Nothing listens on the network unless sharing is on.

## Tabs in the app

The popup has a tab per machine added with `oomph remote add` or the **+**:

- the header and everything below belong to the selected tab;
- the menu-bar chip stays this Mac's;
- drag a tab to move it (This Mac stays first); the order is kept in machines.json, so
  `oomph top` shows it too;
- the popup opens on the tab it was closed on, unless this Mac is critical, has an incident
  or its logger is silent.

**The +** sits on the line under the header, at the end of the tabs once there are some. It
opens a popover:

- type an address, a name or `user@host`, or paste the link *Share this Mac* shows
  (`oomph://K7QF-2M9X-D4TR@studio.local`);
- **Recents** brings back a machine paired before with one click (the trash forgets it);
- **On this network** lists the Macs nearby that share (found through Bonjour while the
  popover is open, never in the background); a click goes straight to the code step for it,
  and a Mac paired here already is marked *paired*. A sharing Mac announces itself on every
  network it is on, by its computer name, but only the networks sharing was turned on for get
  through, and only with a code;
- a pasted link only fills in the code step: nothing is sent until **Pair**, and the pairing
  proof itself makes sure no machine in between can pair;
- a typed address is reached first, and the code step shows the key the other machine
  presented; **Pair** binds the pairing to it;
- closing the popup keeps the step for 15 minutes.

**Share this Mac…** (in the popover, and on the This Mac tab) shows the switch, the key, the
networks and the paired machines. Turning it on, a new pairing code and each revoke ask for
the administrator password, and a fresh code keeps the popup up until it is used or Done.

The app reaches a shared Mac only with macOS's **Local Network** permission. If it is off, the
popup says so, with a button to the setting (System Settings › Privacy & Security › Local
Network). A terminal is not subject to it.

If the popover misbehaves inside the popup,
`defaults write local.oomph.menubar connectSheet -bool YES` shows it as a sheet.

## A Linux machine

A Linux machine gets a tab too: add it with `oomph remote add user@host`, over ssh. Its tab
speaks Linux:

| A Mac says | A Linux tab says |
|---|---|
| Wired | *Kernel* |
| Free | *Available* |
| Compressed | left out where nothing is compressed (no zram or zswap) |
| Idle | *Stalled on memory*: the share of the last 10 s tasks waited for memory, `· fully N %` when all of them did; *Idle* on a desktop (`—` where it reports none); *of RAM available* where the kernel measures no stall time |
| Swap | *zram used / size*, where zram is the only swap |
| the RAM | the RAM with one decimal, or *Memory limit* when the logger runs in a container |
| the biggest app | the *biggest group*: a systemd unit, a container as `nginx · docker`, or a program |

- Stall time inside a container at its own limit is the container's, not the machine's: a
  quiet `+97 % ▣`.
- **Kills** read "3 killed by the OOM killer: java ×2, node", kills at a container's own limit
  after them, "(+1 at their limit)". Containers that keep hitting their own limit fold into
  one grey row, "· quiet", with "+N earlier", never news.
- A reservation says *who · project* once two accounts hold one there.
- The Memory tile says the RAM with its decimal, the biggest group and *stalled* where tasks
  wait for memory.
- The legend lists only the series the machine has, with Linux texts. The hover card shows
  what was available and one *Stalled* line (`28–35 % · fully 10–12 %`) in place of the Mac's
  peak, with at most one incident, two events and two reservations.
- The capsule's tooltip gives the level in Linux terms ("Stalled on memory 14 % (fully 3 %)
  over the last 10 s. 2.7 GB available; zram 76 % full."). The callout is *Biggest groups
  now*, and the tour explains the Linux tab.

A machine that is reached but has little to show says so in its capsule, with the command for
the other machine and a Copy button (it stands in the tiles' place):

| Capsule | Meaning | Remedy there |
|---|---|---|
| *No readings* | its logger stopped | `sudo systemctl restart oomphd` |
| *No access* | this account may not read its logs | `sudo linux/install.sh --system` opens closed logs |
| *No logger* | oomph runs from a checkout there | `sudo linux/install.sh --system` |

`oomph report`, `oomph html` and `oomph ai-report` on a Linux machine's logs speak Linux too:
what is available and the stall time per step, Kernel, groups, OOM kills, and a system prompt
for the model that explains the OOM killer, stall time and containers at their own limit
instead of jetsam (the machine must still allow it there: `sudo oomph share ai on`).

**A Linux machine is a viewer too.** `oomph remote add user@mac` there adds a Mac (or another
Linux machine) over ssh, and `oomph top` shows it as a tab, in that machine's own words. Its
mirrors are kept in `$XDG_STATE_HOME/oomph/machines` (`~/.local/state/oomph/machines`). Linux
opens no port of its own: other machines watch it over ssh (the rest of `oomph share` is
macOS's; `sudo oomph share ai on` works on both).

## In the terminal

`oomph top` has the same tabs on its first row (no Local Network question in a terminal):
this machine, then every machine added in the app or with `oomph remote add`, and `+`.

| Mark | Meaning |
|---|---|
| `●` `◐` `◆` | connected, with its pressure |
| `◦` | its logger is silent |
| `↻` | connecting or catching up |
| `⊘` | not connected |
| `▲` | needs attention |
| red `!` | an open incident |

The second row says how the selected machine is (`No answer since 10:15 · next try in 40 s`).
What claims to be now is greyed when it is not connected, what was received keeps its
colours, and stretches never received are dotted (`:`) in the chart.

| Key | Effect |
|---|---|
| `1`–`9`, `tab` (`n` `p`) | pick a tab |
| `0` | list every machine with its address |
| `+` | connect to one: a new Mac asks for the code `sudo oomph share pair` shows there, with its key; `user@host` goes over ssh after showing the command it runs |
| `x` | disconnect (`u` undoes it for six seconds) |
| `X` | forget (it asks) |
| `r` | try now |
| `R` | rename the tab |
| `enter` | on an orange capsule: explain what happened |
| `ctrl-z` | let go of the connections until `fg` |

- The dashboard keeps the machines live only while it runs, through the same `oomph remote
  sync` the app runs. With the app open both share one connection per machine, and either can
  quit without the other going stale.
- `--machine NAME` starts on that tab. Otherwise it is the tab of the last run, unless this
  machine has something to say: critical pressure, an open incident or a silent logger.
- `--no-connect` shows the mirrors without connecting (`oomph top --ssh host` always runs so
  on the far side). `oomph top --once --machine NAME` prints that tab's frame.

## Reading another machine

`check`, `status`, `reservations`, `incidents`, `incident`, `report`, `html`, `ai-report` and
`top` take `--machine NAME` (a name `oomph remote list` shows), before the command or after
it:

```sh
oomph --machine studio check [--json]    # its verdict and reservations; exit 3 when its latest sample is
                                         # old (it can't be reached, or its logger has gone silent), so a
                                         # script tells it from tight; 4 when its data is not one this
                                         # oomph reads; 64 when no machine has that name here (top too)
oomph --machine studio status | reservations | incidents | report --last 2h
oomph --machine studio html --last 6h --open          # a report of it, drawn here
oomph --machine studio incident 20261120-120000 --html
oomph --machine studio ai-report --open               # only if studio allows it: sudo oomph share ai on there
```

- **Connecting.** Unless its link is live already (or `--no-connect`), the command connects
  once first and catches up its current sample, ledger and incidents. A report always
  connects (unless `--no-connect`) to fetch the full samples of its window (its last day at
  most, its newest 48 MB of them), kept a day in its mirror's `full/`. An AI analysis also
  fetches the system logs of the latest incidents in its window.
- **Drawn here.** Reports are drawn on this machine by this machine's code: a page another
  machine wrote is never opened. Without `-o` a page goes where this machine's reports go (a
  folder of your own, new and readable by you alone).
- **Its text is marked as its text.** What came from the other machine (process names, paths,
  purposes) is said to be so: a line above the output, `"origin": "remote:studio"` and the
  list of such fields in the JSON, and a sentence in the AI analysis's prompt and tool results.
- **Nothing is measured here and nothing written there**, nor in its mirror's ledger. Its
  verdict and reservations (also the AI's `current_status`) are read from its latest sample
  and its ledger as its logger judged them. Its network line too (`net` in `check` and
  `status`, `network` in `check --json` and the AI's answers), with its line's figure and data
  cap from its own pools, never this machine's `networks.json` or `netdays.json`. Its
  network's name and key never travel: the line reads "its network".
- **Refused with `--machine`:** `reserve`, `run`, `release`, `amend`, `wait`, `hook` and the
  others, and `ps`, `resources`, `volumes`, `session` and `doctor`, which measure the machine
  they run on. They exit 64, as for a name no machine has here: never 1 or 2, which `check`
  means as tight and critical.
- In the app, Report and ✦ on a machine's tab and an incident's row do the same, and `o` in
  `oomph top`.

Two machines share only when both run the same minor version (1.16.x). An older minor is
refused with "incompatible", in words, at the handshake.

## Links

The app opens `oomph://CODE@HOST` links (from a message, a page or `open 'oomph://…'`). The
popup opens at the **+** with the link filled in, at the code step with the host shown;
nothing is sent until **Pair**. The app is the registered handler of `oomph://`, so opening a
link may launch the menu-bar app or bring it up.
