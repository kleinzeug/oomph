# In the terminal

[← README](../README.md)

- [The `oomph` command](#the-oomph-command)
- [`oomph top`](#oomph-top)
- [Keys](#keys)
- [Glyphs, colours and settings](#glyphs-colours-and-settings)
- [On Linux](#on-linux)

## The `oomph` command

Everything the app shows is also available in the terminal, without `sudo`:

```sh
oomph status                    # current memory, swap, disk, idle state, top apps, agent sessions
oomph report --last 2h          # timeline, biggest risers, other resources (cores, GPU, disks, writers), kills and events
oomph report --since 2026-11-13T18:00 --until 2026-11-13T20:00
oomph incidents                 # list of incidents
oomph incident latest --html    # open the latest incident's report
oomph html --open               # HTML report of the last 24 h (switch to 6 h / 1 h on the page; --last 3d for longer)
oomph top                       # the popup's dashboard, full screen in the terminal (see below)
oomph doctor                    # what works here and what to fix: logger, versions, ledger, Claude setup (--json)
oomph ps --cpu                  # the busiest processes now (--gpu, --io: writing to disk, --memory, --net: internet)
oomph net                       # this network, its line's figure and the internet traffic now (test, set, name, metered, list)
oomph net metered --cap 20G/month --from 14   # a data cap: this machine's internet bytes counted from the 14th (--off)
oomph volumes --all             # the disks oomph records, and the ones it ignores and why
oomph resources                 # memory, cores, GPU, disks and the network of this Mac, and which can be reserved
```

- An HTML report (`html`, `incident … --html`, `ai-report`) goes to the file named with
  `-o`, else to a new file of your own each time (`oomph-report-<random>.html` in `$TMPDIR`,
  mode 0600, removed after a week), whose path it prints.
- For scripts and agents there are also `oomph check`, `oomph session`, `oomph wait`,
  `oomph run --reserve`, `oomph reserve` / `amend` / `release` / `reservations`,
  `oomph status --json`, `oomph hook` and `oomph mcp`: see [agents.md](agents.md).
- `oomph net`: see [network.md](network.md). `oomph share`, `oomph remote` and
  `--machine NAME`: see [machines.md](machines.md). `oomph ai-report`: see
  [app.md](app.md#ai-analysis). `oomph upgrade check | log | build | install | status`: see
  [app.md](app.md#upgrading).
- `oomph help` lists every command; every command refuses an unknown flag or a missing
  value with exit 2 and its usage line.

## `oomph top`

`oomph top` is the popup in a terminal window: the tiles, the chart with its four spans,
the reservations agents hold and wait for, and the incidents. It is driven by the keyboard
and only reads.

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
oomph top                       # this Mac
oomph top --ssh build-mac       # another Mac, over ssh: needs oomph there, nothing else
ssh -t build-mac /usr/local/bin/oomph top   # the same by hand: sshd's PATH lacks /usr/local/bin
oomph top --once                # one frame as text (--span, --size 100x30, --glyphs cells|ascii|cp437)
```

- It fits 80 × 24 and uses the room of a bigger window. It works in tmux.
- `--bell` rings the terminal's bell when an incident opens, at most every 15 minutes.
- Other machines are tabs in it ([machines.md](machines.md#in-the-terminal)).
- `--ssh` needs oomph on the other machine and says so when it is missing or too old.

## Keys

| Key | Effect |
|---|---|
| `←` `→` | change the span (∞, 24 h, 6 h, 1 h) |
| `↓` / `↑` | step into the reservations / the incidents |
| `space` | switch between the two lists |
| `enter` | show a row's details |
| `esc` | let go |
| `a` `s` `e` | show the biggest apps, the Claude sessions or the events in place of the lists |
| `m` `c` `g` `d` `w` | show one resource alone with the plot (again: its biggest apps) |
| `M` `C` `G` `D` `W` | add or remove a resource |
| `o` | open the report |
| `i` | inspect a moment ([below](#inspecting-a-moment)) |
| `ctrl-o` | turn the mouse on (or start with `--mouse`) |
| `?` | list every key and explain every mark |
| `q` | quit |

Keys for machine tabs (`1`–`9`, `tab`, `n`, `p`, `0`, `+`, `x`, `X`, `r`, `R`) are in
[machines.md](machines.md#in-the-terminal).

### The resources

The tiles are Memory, CPU, GPU, Disk and, with traffic data, Network. From 30 rows each other
resource shown gets a row of its own under the plot. The capsule says oomph's verdict and the
reservations wear their agents' colours. The strip has a band per reserved resource shown (the
plot's first; the others a row each, named at the right), and the list the same words as the
app's: every amount, *over* and *idle*, what a request waits for, and a line for what holds
nothing shown. The Network plot has the download above the axis and the upload below, its band
and rows the rates and volumes agents reserved, and `a` lists the busiest names on the line.

### Inspecting a moment

`i` puts a cursor on the chart and the strip:

- move it with `←` `→`, ten columns with `shift`, `home` and `end` for the oldest and now;
- in the place of the lists it shows everything in that column, as the popup's hover card has
  it: the readings, their peak against the RAM, stretches without data, incidents, events and
  reservations;
- `enter` selects the incident or reservation there, `esc` goes back.

### The mouse

With `ctrl-o` (or `--mouse`):

- a click in the chart inspects that column;
- a click on a span or a row chooses it (a second click opens the row);
- the wheel changes the span over the chart and scrolls a list;
- while it is on, the terminal selects text with `shift` (iTerm2: `option`).

## Glyphs, colours and settings

- `--glyphs cells` draws the chart with whole cells only, for a font or line spacing that shows
  thin lines between block characters.
- `--glyphs ascii` uses no Unicode at all.
- `--glyphs cp437` is the Linux console's (`TERM=linux` picks it, with 16 colours): blocks to
  the half cell, square corners.

The span, `--bell`, the mouse and a `--glyphs`, `--color` or `--theme` you give are remembered
in `top.json` (`--glyphs auto` forgets the glyph set):

- on a Mac: `~/Library/Application Support/oomph/top.json`;
- on Linux: `$XDG_STATE_HOME/oomph/top.json` (`~/.local/state/oomph/top.json`).

The resource selection is remembered there too (`"selection"`, `"focus"`), apart from the
app's.

Under `sudo` the dashboard writes nothing, its reservations lag by up to 30 seconds, and it
refuses `--ssh`.

## On Linux

`oomph top` speaks the machine's words, as a Linux tab in the app does:

| A Mac says | Linux says |
|---|---|
| Wired | *Kernel* |
| Free | *Available* |
| Compressed | left out where nothing is compressed |
| Idle | *Stalled* (the stall time of the last 10 s), on a server |
| Swap | *zram / size*, where zram is the only swap |
| the RAM | the RAM with its decimal, or a container's *Memory limit* |
| the biggest app | the biggest *group* |

- The legend lists only the series the machine has: no Compressed without zram or zswap, no
  Swap without swap, no *away* on a server.
- The header says how much is *avail*able, and the inspect readout gives what was available
  in place of the peak.
- A remote Linux tab is drawn the same way, from wherever `oomph top` runs.
