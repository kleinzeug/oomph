# The menu-bar app

[← README](../README.md)

- [The chip](#the-chip)
- [The popup](#the-popup)
- [The tiles](#the-tiles)
- [The chart](#the-chart)
- [Reservations](#reservations)
- [The network tile](#the-network-tile)
- [The tour](#the-tour)
- [Reports](#reports)
- [AI analysis](#ai-analysis)
- [Activating the logger](#activating-the-logger)
- [Upgrading](#upgrading)
- [Removing it](#removing-it)

## The chip

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="images/chip-dark.png">
  <img src="images/chip-light.png" width="368" alt="The menu-bar chip in its states">
</picture>

The chip in the menu bar shows how much physical memory is free right now. It is the same
figure Activity Monitor arrives at (Physical Memory − Memory Used), abbreviated so it fits:
`12G`, `4.2G`. The digits are cut out of the chip, so they look right on light and dark menu
bars alike.

| Chip | Meaning |
|---|---|
| pastel green | normal |
| yellow | memory is *tight* (pressure *warning*) |
| red | memory is *critical* |
| hollow with **×** | logging is off: click to activate |
| red disc with **!** | a disk is critical |

The chip's colour follows oomph's verdict on memory, the same as `oomph check`. A disk that is
merely low shows on the capsule and the tile and leaves the chip as it is. Neither a low disk
nor memory that stays tight moves the popup; only what is critical does.

## The popup

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="images/popup-dark.png">
  <img src="images/popup-light.png" width="576" alt="The oomph popup">
</picture>

Click the chip for the popup. From top to bottom:

- **The header** reads "oomph: resource monitor", with the version and a **capsule** that
  names oomph's verdict: *Normal*, *Memory tight*, *Memory critical*, *Disk low*, *Disk
  critical*. A **+** under it adds another machine ([machines.md](machines.md)).
- **The tiles**, one per resource ([below](#the-tiles)).
- **The chart** of the selected resources over time ([below](#the-chart)).
- **Bookings and "Reserved by agents"**, the reservations ([below](#reservations)).
- **Incidents.** Click one to open its report; right-click to copy its path or reveal it
  in Finder.
- **The buttons:** **Activate / Deactivate**, **Report** (an HTML report of the selected
  range), **✦** (AI analysis), **🔗** (copies the prompt that makes a Claude session
  memory-aware), **Check / Upgrade**, **Launch at login**, and Quit. Each button explains
  itself in a tooltip.

Only what is critical asks for more: the popup opens on the resource that is critical.

With a logger of an older minor version the popup shows a basic view (memory and disk) and
the button **Logger 1.15 — upgrade**. A button **Upgrade logger** beside the chart's time
ranges means the app carries a different logger than the one installed; click it to update
(its tooltip names both versions).

## The tiles

Memory, CPU, GPU, disk and, with traffic data, the network. Each tile shows:

- its figure and a meter,
- the biggest consumer,
- one flag: *critical*, *tight*, *low*, *throttled*, *2 waiting*.

The tiles work like tabs:

| Action | Keys | Effect |
|---|---|---|
| click | `m` `c` `g` `d` `w` | show that resource alone in the big chart |
| **⌘-click** | `M` `C` `G` `D` `W` | add another as a small chart under it, on the same time axis (or remove it) |
| **⇧-click** | | add the run from the one with the big chart |
| click the one shown alone | | list its twelve biggest consumers |

## The chart

- **Spans:** all history (**∞**), **24 h**, **6 h** and **1 h**. ∞ uses a logarithmic time
  axis, so the last hour stays readable next to two weeks of context.
- **Memory** is drawn as wired, app, compressed and swap, stacked against your RAM.
- Periods you were **away** are shaded, stretches **without data** are hatched (never
  bridged), and **incidents** are red lines.
- Switching spans morphs the chart in half a second, so you can follow where each stretch
  of time goes.
- **Hover** for a line that follows the pointer and a card with the readings, gaps,
  incidents, events and reservations under it. On the log axis one pixel can hold hours, so
  the card shows each value's range.

## Reservations

What agents reserve ([agents.md](agents.md)) shows under the chart:

- **Bookings:** a block chart with a band per reserved resource (memory, cores, disk space,
  the line), each on its own scale: the big chart's first and tall, the others thin. A block
  is one reservation, its height the amount, stacked when they overlap and hatched while
  queued. It is aligned with the chart in every span. A machine whose ledger holds no
  booking from the last 14 days shows one empty band: "No reservations".
- **Every reservation wears its agent's colour.** All reservations of one Claude session
  share one colour from a palette of six.
- Hovering a block or a row outlines that reservation in every band.
- **"Reserved by agents"** lists the active ones:
  - every amount: "6G · 6 cores", "40G Scratch";
  - what a waiting one waits for: "waiting 40 s · for CPU";
  - first, a grant that uses more than it got (*over*) or has sat idle for ten minutes
    (*idle*); then waiting ones, then grants by the time they have left;
  - up to five lines; with more, the last reads "+N more" and opens the full list;
  - what holds nothing shown is summed up in one line: "On other resources: 40 GB disk
    reserved · 1 waiting for CPU".

## The network tile

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="images/network-dark.png">
  <img src="images/network-light.png" width="576" alt="The network tile and its chart: download above the axis, upload mirrored below">
</picture>

The **Network** tile shows what this Mac moves through the internet now:

- download and upload in Mbit/s, against the line's figure once you have measured or set it
  ("line not tested" before);
- the busiest name;
- "seen 940 > 500" when this Mac alone was faster than the stored figure: the line was
  upgraded, so test it again.

Its chart draws the download above the axis and the upload mirrored below it, with the
line's figure dashed and what agents hold as a thin line. Its band and rows show what agents
reserved of the line ("150 Mbit/s · 40 GB … 12.3 of 40 GB · ≈ 24 min left").

On a network with a data cap the tile says "metered · 12/20 GB" and turns amber under 10 %
left. Where macOS marks the network expensive or Low Data Mode is on and no cap is set, it
says "metered?" with the command to set one. More in [network.md](network.md).

## The tour

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="images/tour-dark.png">
  <img src="images/tour-light.png" width="576" alt="The first step of the tour: notes on the badge and the resource tiles">
</picture>

Hover the chip in the popup's top-left corner: it turns into a **?**. Click it for a tour in
five steps (*Right now*, *History*, *Incidents*, *Machines*, *Actions*). It lights up one
part of the dashboard at a time, with notes on what each control does. Move through it with
the bar at the bottom or with ← / →, and close it with Esc.

## Reports

**Report** writes an HTML report of the selected range: the timeline, the biggest risers,
cores, GPU, disks and who wrote to them, kills and events. Incident reports are described in
[recording.md](recording.md#incidents).

An HTML report goes to a new file of your own each time (`oomph-report-<random>.html` in
`$TMPDIR`, mode 0600, removed after a week). From the terminal, `-o FILE` names the file.

## AI analysis

Click the **✦** next to **Report**, pick **Claude**, **OpenAI Codex** or a local **Ollama**,
paste an access token (Ollama needs none) and click **Connect**.

1. oomph first confirms that the provider accepts the token and knows the model: one cheap
   request, no tokens spent. A spinner stands in place of ✦ meanwhile. `oomph ai-check`
   does the same from a terminal.
2. Once connected, ✦ shows the provider's mark. From then on **Report** asks the model to
   investigate the last 24 hours before writing the page. Through read-only tools it reads
   the timeline, follows the processes that rose, their parents and Claude sessions, the
   events and the incidents' system-log excerpts.
3. The analysis goes above the usual charts: verdict, timeline, root cause, evidence, who
   was involved, risk now and recommendations, with the list of tool calls it made.

While it works, Report shows a spinner whose tooltip says what it is looking at, and the
mark turns into a stop button. Click the mark to see which provider and model are
connected. **Disconnect** there goes back to plain reports and forgets the token, so
connecting again takes it pasted again.

**The token** is kept in the login keychain and passed to the harness through the
environment, never on a command line. It is read only when a report needs it, never when
oomph starts or the dialog opens.

- A self-built app is signed ad hoc, so the keychain knows each build only by its hash.
  After every upgrade, the first AI report asks once for access to the token: choose
  **Always Allow** and that build won't ask again.
- A token saved by an earlier version of the app can't be deleted by a later one without
  asking. It may stay in the login keychain under `local.oomph.ai` until you delete it in
  Keychain Access.

```sh
OOMPH_AI_TOKEN=sk-ant-… oomph ai-report --open                     # Claude (claude-opus-5-5)
oomph ai-report --provider ollama --model qwen3 --open             # local, nothing leaves the Mac
oomph ai-report --provider openai --model gpt-5-codex --last 6h --open
```

The harness is `daemon/oomph_ai.py`, standard library only like the rest. What it sends to a
cloud provider is listed under [Privacy](reference.md#privacy).

## Activating the logger

The app is only the viewer. The logging is done by a small daemon that runs as root, because
only root can see the memory footprint of *every* process, including the system daemons that
are often the ones growing.

Click the chip → **Activate** and enter your administrator password once. That runs the
bundled `install.sh`, which:

- copies `oomphd.py`, `oomph.py` and the rest to `/usr/local/libexec/oomph-<version>/`
  (root-owned, so nothing user-writable ever runs as root);
- once that is complete, points the link `/usr/local/libexec/oomph` at it in one step;
- makes `/usr/local/libexec` and `/usr/local/bin` root's (755) if they weren't, so nobody
  else can swap what the daemon runs (a tool that wrote there as your user then needs `sudo`);
- installs and starts the LaunchDaemon `local.oomph.daemon`;
- links the `oomph` command into `/usr/local/bin`.

```mermaid
flowchart LR
  LINK["/usr/local/libexec/oomph"] -- "one atomic switch" --> NEW["the new version:<br/>oomph-VERSION/"]
  LINK -. "before" .-> OLD["the old version:<br/>removed 7 days later"]
  BIN["/usr/local/bin/oomph"] --> LINK
  LD["LaunchDaemon<br/>local.oomph.daemon"] --> LINK
```

A process that is running keeps the version it started with. Versions replaced more than
7 days ago are removed, so restart an MCP server that has been running for longer than that.

Prefer the terminal:

```sh
sudo ./install.sh
```

Re-running it updates an existing installation.

## Upgrading

If the Xcode Command Line Tools are installed (`xcode-select --install`), the popup shows a
**Check** button next to Deactivate.

- Once a day, when you open the popup, oomph asks GitHub whether `main` has moved on to a newer release.
  There is no background timer: it only checks while you look. **Check** does the same right
  away; either way the button spins while it asks.
- If there's something newer, the button turns into **Upgrade** (its tooltip names both
  versions). If not, it says **Up to date** until you open the popup again.
- **Upgrade** shows the changelog, every release since yours from the release commits, with
  **Cancel**, **Skip This Version** (the daily check won't offer it again; **Check** still
  does) and **Upgrade Now**.
- **Upgrade Now** builds the new version from source on your Mac: a clone with the full
  history in `~/Library/Application Support/oomph/upgrade.noindex/src`, then its own
  `build-app.sh`, with the build's progress in a drawer. Building locally means no download
  quarantine and no developer certificate.
- Before anything is replaced, the new build is checked: its signature, the commit it was
  built from, and that it starts far enough to say so. If an AI report, a password prompt or a
  pairing is under way, the swap waits for it.
- Then oomph replaces `~/Applications/oomph.app`, starts the new version and waits until it
  says it's up. **If the new version doesn't start** (it quits, or says nothing for a minute),
  the old one puts itself back, skips that version and says what happened. Once it's up, it
  goes straight on to updating the logger (one password prompt).
- If the app is signed with your own developer certificate, upgrades keep signing with it, so
  the AI token isn't asked for again after each upgrade.

*Upgrade* replaces the app; *Update* installs the logger the app carries. Right-click
**Check** to turn the daily check off. `oomph upgrade check | log | build` is the same from
the terminal. `oomph upgrade install --wait` asks the running app to upgrade itself and
follows it, so another Mac can be upgraded over ssh; `oomph upgrade status` shows how the last
upgrade went.

Releases are the tagged commits on `main` ([CONTRIBUTING.md](../CONTRIBUTING.md)), so
**Upgrade** offers only releases. A minor version is a format line: install the same minor
(1.16.x) on every machine you use together ([CHANGELOG.md](../CHANGELOG.md)).

## Removing it

- **Deactivate** in the popup, or `sudo ./uninstall.sh`, removes the daemon and every
  installed version and keeps the logs.
- `sudo ./uninstall.sh --purge` removes the logs and the settings too.
- To remove the app, quit it and delete `oomph.app`, and
  `~/Library/LaunchAgents/local.oomph.menubar.plist` if you turned on launch at login.
