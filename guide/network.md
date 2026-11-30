# The internet line

[← README](../README.md)

- [What is measured](#what-is-measured)
- [The line's figure](#the-lines-figure)
- [Data caps](#data-caps)
- [On Linux](#on-linux)
- [Reserving the line](#reserving-the-line) (switched off for now)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="images/network-dark.png">
  <img src="images/network-light.png" width="576" alt="The network tile and its chart">
</picture>

## What is measured

The logger measures what this machine moves through the internet, per process:

- **on a Mac** with `nettop` (per connection, without looking names up) and the interface's
  own counters;
- **on Linux** with `/proc/net/dev` and, where it may, `ss` (TCP).

What counts and what does not:

- Traffic to the **LAN** does not count: private and link-local addresses, and the
  interface's own prefixes, so a NAS reached by its global IPv6 address doesn't either.
- A **VPN** belongs to the network under it, so tunnelled traffic is not counted twice.
- Remote addresses are read to tell the LAN from the internet and **dropped at once**.
- **Measuring sends nothing.**

A network is known by its router's MAC address, else by its gateway and subnet, so Wi-Fi and
Ethernet to one router are one network.

## The line's figure

How fast the line is cannot be measured by watching, so oomph keeps a figure per network
only when someone stands behind it:

```sh
oomph net                       # this network: its figure and who set it, traffic now, the busiest, reservations
oomph net test                  # a Mac: Apple's networkQuality (about 30 s, a few hundred MB), then asks to store it
oomph net set 250/40            # the figure by hand, down/up in Mbit/s (Linux has no speed test: use one you trust)
oomph net name home             # a label for this network
oomph net metered --cap 20G/month --from 14   # a data cap from the 14th (a week: --from 1–7; a day); --off removes it
oomph net list                  # every network stored here, * on this one
oomph net forget home           # remove one
oomph ps --net                  # the biggest internet users now
```

- The figures are kept in `networks.json` in the shared ledger folder: any local user may
  test or set them, and `oomph net` says who did and when.
- A figure is never changed by itself. When this machine alone has been faster than it for
  three samples, `oomph net` and the tile say so and ask for a new test.
- `oomph net test` is the only part of the network measuring that causes traffic (the logger
  sends nothing):
  - without `--yes` it runs only in a terminal (`--yes` is for a person's own scripts; the
    skill tells agents never to run it);
  - it runs as the user, never as root;
  - it wants `--yes` on a metered network or a busy line (the result would read low).
- `oomph check`, `oomph status` and `oomph resources` print a network line
  (`net  ↓212 ↑8.1 of 194/48 Mbit/s (home)`, or "line not tested"); `oomph report` the peaks
  and the busiest.
- Nothing else about the network raises a verdict: a full line is not an emergency.

## Data caps

On a metered network the cap counts this machine's internet bytes since the period began
(other devices on a hotspot are not seen). Under 10 % left:

- the capsule turns amber,
- `oomph check` says so,
- and the hook tells a session once per period.

This machine's internet bytes per network and day are kept in
`/Library/Logs/oomph/netdays.json` (62 days).

## On Linux

- `ss` names another user's processes only to root: a per-user install names your own
  processes and counts the rest as others.
- The machine's logger (`--system`) runs without network access and records the interface's
  totals alone, the LAN included (`oomph doctor` says which).
- Where `ss` is missing, totals only. QUIC and other UDP traffic is never named per process
  there.

## Reserving the line

`--net 40G` (MCP `net_gb`) says how much a step will download, `--net-up 5G` (`net_up_gb`)
upload, and `--net-rate 200M` (`net_mbps`, Mbit/s; `200M/20M` down and up, `100M..200M` a
range) the rate it wants.

```mermaid
pie showData
  title A 200 Mbit/s download, shared
  "kept for the household (25 %)" : 50
  "shared out to grants" : 150
```

- **Only with a figure.** The line is shared out only on a network with a figure
  (`oomph net test` or `set`).
- **The household keeps its part:** max(10 Mbit/s, 25 %) of the download and
  max(5 Mbit/s, 30 %) of the upload, since a video call breaks on the uplink first.
- **Grants share the rest like cores.** A rate is granted between half of it and all of it;
  a volume alone half of what the line can share, so two pulls run side by side and a third
  waits. An exact range (`200M..200M`) waits for its turn; a minimum the line can never give
  is refused.
- **The answer** names the rate to run at and how long the volume takes
  (`run_with.net_mbps`, `run_with.limit` in bytes per second: curl, wget and aria2c read `M`
  as MiB). `oomph run --net` adds curl's `--limit-rate` (also wget's, rsync's and aria2c's,
  never when the command sets one).
- **Without a figure,** on a line too slow to share, or offline, the request is granted at
  once without a rate (exit 0), with a note saying how to measure the line. Its volume is
  still counted.
- **When a laptop moves,** its grants are granted again on the new network.
- **Use.** What a grant's processes move to and from the internet counts as its use (never
  the LAN's). It is *over* above 1.25 × its rate or past its volume, and *idle* under a tenth
  of its rate for ten minutes. Where no process can be named (Linux's logger) the line's
  totals are shared out and no grant is called idle.
- **A metered network.** A volume is charged against the cap in full, with or without a
  figure (`oomph resources` lists the network as reservable there either way). It is
  refused, with what is left and when it resets, if it can never fit.
- **Nothing is shaped:** it is advice, like the rest.

It ships switched off until it has been tried on real lines. Without the switch a network
flag is refused (exit 75) with how to switch it on: `"net_reservations": true` in the
[settings file](reference.md#settings), or `OOMPH_NET_RESERVATIONS=1` for one command.
Measuring, `oomph net` and the metered warning are not behind it.
