# Changelog

[← README](README.md)

Every release is a tagged commit on `main` whose message, `oomph X.Y.Z: …`, says what changed.
The app's **Upgrade** shows the same text for every release since yours.

**Versions** come from git history, `git describe` style: the `v1.5.0` tag builds `1.5.0`,
three commits later builds `1.5.0-3-g<sha>`, and uncommitted changes add `-dirty`
(`tools/version.sh`). The build stamps it into the app, the CLI and the logger.

**A minor version is a format line.** Programs of one minor (1.16.x) work together; mixed
minors refuse loudly instead of guessing. Install the same minor on every machine you use
together.

## 1.16.7

No format change.

- **An upgrade that doesn't start is undone.** The old app waits until the new one says it's
  up. If it quits, or says nothing for a minute, the old app puts itself back, skips that
  version and says what happened. This protects upgrades *from* 1.16.7 on; the upgrade to
  1.16.7 itself still runs the old way.
- **The new build is checked before anything is replaced:** its signature, the commit it was
  built from, and that it starts far enough to answer `--version`. A release whose
  `build-app.sh` doesn't declare the upgrade contract is refused instead of being run.
- The swap waits while an AI report, a password prompt or a pairing is under way.
- An app signed with a developer certificate stays signed with it across upgrades, so the AI
  token isn't asked for again (`./build-app.sh` takes `CODESIGN_IDENTITY`, or `auto`).
- `oomph upgrade install [--wait] [--force]` asks the running app to upgrade itself (over ssh
  too), and `oomph upgrade status` shows how the last upgrade went.
- The upgrade's files live in `~/Library/Application Support/oomph/upgrade.noindex` (moved
  there once), out of Spotlight, and staged or replaced copies are taken out of LaunchServices,
  so Open With never offers a stale oomph. `CFBundleVersion` is the commit count.

## 1.16.6

No format change.

- **Linux reserves cores and disk space**, as a Mac does ([agents.md](guide/agents.md#reserving-more-than-memory)).
  A request for cores never asks for more than the process may use: its CPU affinity
  (`taskset`, a container's cpuset) and its cgroup's CPU quota. `"cpu_reservations": false`
  or `"disk_reservations": false` in the settings file switches either off.
- `--disk` without a path reserves on the temporary folder's disk: on Linux `$TMPDIR`, else
  `/var/tmp`, then `/tmp`. A path on a RAM disk (tmpfs) is reserved as memory. A mistyped
  path under `/mnt` or `/media` is refused instead of landing on the system disk.
- `tools/roottest.py` runs on Linux too (CI runs it there, also as root).
- A simpler social preview: the chip and the name, readable as a small square too.

## 1.16.5

No format change.

- **Upgrade offers only releases:** the newest commit on `main` with a `v*` tag. A docs commit
  after a release is never offered, an app built from one counts as up to date, and the
  changelog in the Upgrade dialog lists releases only. (Apps before 1.16.5 still offer
  `main`'s newest commit, so the first upgrade to 1.16.5 can show a docs commit's version.)
- A command that ends before oomph's hello reaches it (ssh refusing a login) is reported as
  such, with its last line of stderr, not as a dropped connection.
- The README is short, with screenshots and diagrams; the details moved to `guide/`.
- CI runs nothing for a change to the docs alone; two tests that read the screen or a log too
  early on a slow runner wait for what they check.

## 1.16.4

No code. The first release under the rule that `main` is the release branch
([CONTRIBUTING.md](CONTRIBUTING.md)), so a clone of `main` builds a tagged version. The
refactor's history from 1.15.9 on is one commit per release; its individual commits, which
`refactor/README.md` cites, are on the branch `archive/refactor-commits`.

## 1.16.3

No format change.

- The logger starts nettop (ss on Linux) first thing in a sample, so its wait overlaps the
  rest of the sample: about 20 ms less a sample with internet traffic on.
- `OOMPH_CONFIG` names another root-owned configuration file to read (the tests point it at
  none).

## 1.16.2

No format change.

- `current.json`'s `top_net` (`oomph ps --net`, who moves the most) names the processes
  again: since 1.16.0 the logger computed it from the day file's process row instead of the
  process list.
- The reservation child reads the logger's folder its parent reads, so a metered quota's
  `used` is the one the logger counts.
- `oomph top` no longer grows by a few MB with every sample: since 1.16.1 its plots kept up
  to 16 generations of the loaded days alive.

## 1.16.1

No format change.

- On a Mac the logger reads the idle time, the screen lock, the console user, the power
  assertions and the GPU's registry in-process through IOKit, so a steady sample starts three
  system tools instead of five and takes about 20 ms less (ioreg and pmset answer only where
  IOKit fails).
- `oomph remote add --json` adds `message`, the popover's words for a failure, which the app
  shows and `oomph top`'s dialog shares; `oomph top` names the port when something else
  answers.
- The share service, restarted when sharing is turned on or installed over, waits for
  launchd to let go of the old one first.

## 1.16.0: the format release

1.16 is a format release: its files and its wire are new, and it does not read along with an
older oomph. Install it on every machine you use together.

- **A minor version is a format line.** Programs of one minor (1.16.x) work together; mixed
  minors refuse loudly instead of guessing. `ledger.json` and `current.json` carry
  `"fmt": 2`, and a program that meets a newer format says so and stops. Two machines share
  only when both run the same minor: a 1.15 machine is refused with "incompatible", in words,
  at the handshake.
- **The app goes with its logger.** The app calls only a CLI of its own minor. With an older
  logger the popup shows a basic view (memory and disk) and the button
  **Logger 1.15 — upgrade**.
- **The capsule's and the tiles' words are the logger's.** `current.json` carries a `view`
  block, computed once per sample; the app, `oomph top` and every mirror show the same words.
- **The day files are split.** `samples-DAY.jsonl` keeps every chart figure; the process lists
  (`top`, `groups`, `claude`, `gone` and the per-resource lists) go to `procs-DAY.jsonl`
  beside it, joined by `t`. The chart readers no longer parse them; the report and the AI's
  process tools read both.
- **`ledger.json` has no `state` block.** What it held (free, reserved and the margin) is in
  `current.json`; an observer writes the ledger only when something really changed.
- **The history log is append-only**, checked line by line when it is pruned (the 14-day
  window, the size cap).
- **Strict flags.** Every command refuses an unknown flag or a missing value with exit 2 and
  its usage line (the hook stays lenient).
- **The resources and the machines are always on.** The popup and `oomph top` show the
  resource tiles, and the app the machine tabs and the **+**, without a switch.
- **Removed:** the popup and `oomph top` view without the resources (the `resourcesUI` and
  `machinesUI` switches and `top.json`'s `"resourcesUI": false`), the lease fields
  `watch_also` and `watch_names`, and the event kind `limit_stall` (1.15.10).

## Earlier releases

Each line is the release commit's own summary.

- **1.15.12** (2026-11-29): refactor wave 3, hot paths: the ledger's evaluation is four phases and writes the history log once per session; a mirror appends a live tick's rows in place instead of rewriting the day (3.4 GB a day per followed machine), a samples page parses only the rows it sends (a 30-minute page 1.9 s → 0.19 s), the share server sends a ledger note only when the leases or the history changed; the app merges the reservation history again only when the file changed, reloads only the tab on show and redraws the chip only when it changed; oomph top thins straight from its columns; CI's macOS job is two, the self-test runs its independent suites side by side and toptest's keys wait only until the answer settled
- **1.15.11** (2026-11-29): refactor wave 2, start-up: every installed command runs from a root-owned bytecode prefix named on its command line, with -S, filled once at install with the interpreter's own library (as root, Apple's Python had kept its bytecode in root's cache: no install had any), and the command is a small launcher that imports oomph.py from bytecode instead of compiling it as a script; the app bundle carries its bytecode and runs its CLI through the bundled launcher; oomph.py is one module however it is started. A hook 238 → 72 ms, an MCP server 49 → 9 MB; install.sh waits for launchd to let go of the old logger before starting the new one (a bootstrap right after the bootout failed with "5: Input/output error")
- **1.15.10** (2026-11-29): refactor wave 1, bugs and cheap wins: amend drops cores or disk from a lease that keeps a GPU or network part, Linux labels a container's process alike in every list and tells the ledger's child which process is an agent, oomph top says the app's words for kills at a container's limit and for every event, incidents open from every row on every tab, connect messages keep an IP address whole, span clicks land under a resource's title, ASCII frames say their punctuation, 5.97 GB reads 6G, AI reports and upgrades fail with a reason and count container kills apart, a worktree knows its version, --once --machine draws every day; the share server's live mark reads only what was appended (a viewer cost 61 ms a second), jetsam is polled every 10 s only while memory is critical, away_state and the GPU registry are read at most once a minute while nothing changes (a steady sample forks 5 children), the changelog describes in one call; the tests run faster and hold the app and the terminal to each other more strictly
- **1.15.9** (2026-11-29): refactor wave 0, make things visible: the installer compiles the bytecode file by file and says so (no install on a Mac had any: every command compiled itself), doctor notes an install without it, and the logger is stopped only right before it is started again; CI asserts the bytecode of its real install and measures oomph top there; one suite runner with timeouts, streamed lines and timings; a guard over the eight module lists; build-app.sh's contract with every released app, tested on the real script, and every app/*.swift compiled
- **1.15.8** (2026-11-29): the website introduces oomph anew: your agents share one machine and oomph keeps the books, a ledger for memory, cores, disk space and (opt-in) GPU memory and bandwidth, plus a crash-safe record; the O·O·M·P·H name, other machines, Linux and AI analysis as what lies beyond one Mac, a new social preview, and the skill introduces itself as that resource ledger
- **1.15.7** (2026-11-29): the resources popup, the machine tabs and oomph top's resources are on by default: a switch never set reads on (a new Mac showed neither), `defaults write local.oomph.menubar resourcesUI -bool NO` (or "resourcesUI": false in top.json) still switches one off
- **1.15.6** (2026-11-29): oomph resources lists the internet line as reservable while no network grant is held (it counted the line's pools only once one was), and the test of the switch's paste line passes where the configuration folder exists
- **1.15.5** (2026-11-28): the bookings strip shows every booking on every resource, GPU included, under a "Bookings" separator; the chart is equally wide on every resource; the popup grows only at its bottom, no jump; the + sits on the divider with tabs too; another machine's tab draws its badge and tiles at the same size as This Mac's; an "Upgrade logger" button beside the ranges; the chosen range survives restarts and upgrades
- **1.15.4** (2026-11-28): another machine's reservations travel with their resources: its GPU grants read "18G VRAM gpu1" and "GPU 60 %" in its tab and in oomph top, its cores, disk and network grants and what a queued one waits for too; a network's key never leaves
- **1.15.3** (2026-11-28): the Linux logger measures the machine, not its own service: it took the unit's MemoryMax=256M for the machine's RAM (0.25 GB), called the machine a container, and every viewer dropped its samples
- **1.15.2** (2026-11-27): the popup is 20 % wider (576 pt) so five tiles fit with the network, and a selected tile's border is thicker: 2 pt the focus, 1.5 pt the others shown
- **1.15.1** (2026-11-27): the frozen-release compatibility test passes again with the v1.15.0 tag (CI builds again)
- **1.15.0** (2026-11-26): oomph measures what each process moves through the internet line, oomph net with net test, net set, net metered and ps --net, a network line in check, status, resources and reports (another machine's from its own figures under --machine), a data cap's warning in the hook and the capsule, and agents reserve the line, switched off for now
- **1.14.2** (2026-11-26): reports and incident reports of another machine drawn on this one, oomph --machine NAME check, status, reservations, incidents, report, html, ai-report and top, report and ✦ on a machine's tab and oomph:// links behind the machines switch, and nothing written into a mirror's ledger
- **1.14.1** (2026-11-26): sharing fails closed and tells a full house only to the right code, share ai off reaches ssh sessions at once, share on puts its key right again, linux reads no linked incident folder and waits for no hung fuse disk, and the popup shows machine names as plain text
- **1.14.0** (2026-11-25): agents reserve a gpu too, switched off for now: --gpu-mem 16G and --gpu 60, a mac's gpu memory counted as memory, on linux one pool per nvidia card by uuid with the grant naming the card to run on, and oomph run --pin-gpu to pin the job there
- **1.13.5** (2026-11-25): the self-test passes just after midnight again
- **1.13.4** (2026-11-24): a linux machine speaks linux in the hover card, the capsule's tooltip, the legend, the biggest groups, the tour, oomph top, the reports and the ai analysis, and a linux box can watch a mac as a tab
- **1.13.3** (2026-11-24): the app labels a linux machine's tab in linux words: kernel, available, stall time, zram, a container's limit, the biggest group, the oom killer's kills, quiet incidents folded into one row, who holds a reservation, and what to run there when its logger is stopped, closed or missing, behind the machines switch
- **1.13.2** (2026-11-24): the Linux service test's shared-ledger check passes again (CI builds again)
- **1.13.1** (2026-11-24): the Linux service test runs to the end again (CI builds again)
- **1.13.0** (2026-11-24): linux gets a logger, a systemd service without capabilities or network that records kills by name from the journal, incidents and reports, cpu, disks, i/o and nvidia cards, runs alert hooks, and keeps one ledger for every account
- **1.12.4** (2026-11-24): the popup grows and shrinks smoothly when another resource is shown
- **1.12.3** (2026-11-24): the popup and oomph top draw a band per resource agents reserve, list every amount, what a request waits for, and flag a grant that is over or idle, behind the resources switch
- **1.12.2** (2026-11-24): oomph top stays small without bytecode too (CI builds again)
- **1.12.1** (2026-11-24): agents reserve disk space on a volume too: --disk 20G@/Volumes/Scratch, by the volume's UUID, ended when the disk is unplugged
- **1.12.0** (2026-11-24): agents reserve cores too: --cpu 8 gets four to eight logical cores, oomph run hands the number to the job, and memory and cores take turns pool by pool
- **1.11.2** (2026-11-24): the app builds again on CI's older Swift
- **1.11.1** (2026-11-24): oomph top stays under its 40 MB budget again (CI builds again)
- **1.11.0** (2026-11-24): the popup can show memory, cpu, gpu and disk as tiles that work like tabs, with small charts below, each agent's reservations in its own colour and the capsule on oomph's verdict, behind a switch
- **1.10.7** (2026-11-23): the app's chart is drawn on one time axis that more resources can share, and every picture stays byte for byte the same
- **1.10.6** (2026-11-23): an mcp server takes the installed new version after an update, and the app's renders repeat themselves byte for byte
- **1.10.5** (2026-11-23): forgetting the machine on screen in oomph top no longer crashes it (CI builds again)
- **1.10.4** (2026-11-23): the Linux self-test on Rocky 9 passes again (CI builds again)
- **1.10.3** (2026-11-23): other machines are tabs in oomph top, connected, paired, disconnected with undo and forgotten from the keyboard, with what was not received dotted
- **1.10.2** (2026-11-23): the app connects to another mac or shares this one from a +, with a popover for recents, links, codes and ssh, behind the machines switch
- **1.10.1** (2026-11-23): pairing with the right code works again on the first try, and CI builds again
- **1.10.0** (2026-11-23): another mac can be watched from the terminal, shared over tls with a pairing code or reached over ssh, and the app can show it as a tab
- **1.9.9** (2026-11-23): the app asks for the keychain only when a report needs the ai token, and reports name the busiest by name with a count
- **1.9.8** (2026-11-23): holding option turns Check into Upgrade, and the changelog wraps its paragraphs
- **1.9.7** (2026-11-23): the app offers an upgrade only when GitHub has something newer than itself
- **1.9.6** (2026-11-22): space moves between the lists in oomph top, and an install from the password dialog knows its version
- **1.9.5** (2026-11-22): the logger notes when the cores saturate, the thermal level changes, a disk runs low, fills fast or comes and goes; incidents and reports show cpu, gpu and disks; oomph top inspects a moment and takes the mouse
- **1.9.4** (2026-11-22): claude sessions on linux take turns too, with check, reserve, run, the mcp server, the hook and oomph top, installed per user without root
- **1.9.3** (2026-11-22): the logger can record how much of the GPU's capacity was used at full speed, opt-in
- **1.9.2** (2026-11-22): every reader understands the next ledger format before anything writes it, and reservations remember which agent made them
- **1.9.1** (2026-11-22): the logger records cpu, gpu, disk i/o and the free space of each disk, and oomph check, status, resources, ps and volumes show them
- **1.9.0** (2026-11-22): oomph top is a full-screen dashboard in the terminal, and oomph top --ssh shows another Mac
- **1.8.10** (2026-11-22): a planted link can no longer carry someone's private file into the shared reservation log, and oomph top keeps its name beside a long host name
- **1.8.9** (2026-11-22): other machines can be mirrored over a pipe, and the popup lists at most five reservations
- **1.8.8** (2026-11-22): oomph doctor says what works here, and the code that measures a Mac has a module of its own
- **1.8.7** (2026-11-22): oomph top --once prints the dashboard in the terminal
- **1.8.6** (2026-11-22): an incident is named after its worst cause, and a kill after pressure is announced
- **1.8.5** (2026-11-22): updates switch the logger in one step, and the skill comes with the command
- **1.8.4** (2026-11-22): root never opens the shared ledger folder
- **1.8.3** (2026-11-21): the app builds again with the Xcode on macOS 15
- **1.8.2** (2026-11-21): connect an AI provider, see which one is connected
- **1.8.1** (2026-11-20): the website and README lead with agents sharing RAM
- **1.8.0** (2026-11-20): reservations over time in the popup, a calmer chart
- **1.7.0** (2026-11-20): agents amend reservations; their history outlives them
- **1.6.2** (2026-11-20): a guided tour of the dashboard, tooltips on the bottom bar
- **1.6.1** (2026-11-19): the popup opens at once; history loads in the background
- **1.6.0** (2026-11-19): a chart for all history, with a log time scale and live readings
- **1.5.0** (2026-11-19): in-app upgrades from GitHub; versions from git history
- **1.4.0** (2026-11-19): AI analysis of memory incidents
- **1.3.0** (2026-11-19): accurate kill counts, leak detection, an interactive report
- **1.2.0** (2026-11-13): sessions take turns instead of competing for RAM
- **1.1.0** (2026-11-13): Claude sessions become memory-aware
- **1.0.0** (2026-11-13): a menu-bar memory monitor that keeps a papertrail
