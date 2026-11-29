# Tests and fixtures

Scope: `tools/` (about 21k lines across 23 files) and `.github/workflows/build.yml`. Part of the [refactor review](README.md).

The tests pin a great deal: frozen releases, golden frames, Swift-to-Python parity vectors, real root and real installs. The harness around them has grown by copy and paste:
- 14 definitions of `check()`/`ok()` in two line formats
- 14 near-identical suite blocks in `selftest.py`
- three vector tools with three file shapes
- the shipped module list copied by hand ([ARCH-9](arch.md#arch-9))

**Run time.** Most of the run time sits outside the test logic. The macOS job runs every step in series for 1,596 s ([TESTS-2](#tests-2)): the self-test 615 s, 112 app renders 253 s, the old-upgrader builds 186 s. `toptest.py` takes 187 s of the self-test, much of it fixed waits in the pseudo-terminal ([TESTS-6](#tests-6)). Each release also runs the whole pipeline twice on the same commit ([TESTS-1](#tests-1)). The repo is public, so that costs no money, only noise.

**Robustness.** This matters as much as speed:
- selftest's output reaches the CI log in about ten bursts, including 4 minutes of silence at the start.
- Only `ledgercompat`'s block catches a timeout. A hung or crashing suite aborts selftest, and every later suite's results and the summary are lost ([TESTS-3](#tests-3), [TESTS-5](#tests-5)).

**Blind spot.** `toptest --minute` holds `oomph top` to 40 MB on a copy it compiles itself as a normal user, so it passes in CI while no real install has bytecode. CI's `sudo ./install.sh` step does not check the bytecode either. Both fixes are part of [LOGGER-9](logger.md#logger-9), in wave 0.

**Drift.** `linux.json` has drifted from `cases()`: its machine blocks lack the `net` key the Linux backend has reported since 1.15. The app ignores that key, so nothing breaks today. The Linux backend's `ss_path()` also reads the host even under `OOMPH_SYSROOT` ([TESTS-7](#tests-7)).

Measured locally under `oomph run`, in temporary directories:
- `topfixture.py` drops from 12.0 s to 7.4 s, with byte-identical frames, by caching one helper ([TESTS-8](#tests-8)).
- `ledgercompat.py` spends 3.8 of its 5.8 s compiling tagged releases' `oomph.py`, each tag twice ([TESTS-9](#tests-9)).

<a id="tests-3"></a>
## TESTS-3 · A shared runner and harness (`tools/testkit.py`): selftest's 14 suite blocks have no timeout handling and buffered output

- **Kind:** code-quality
- **Impact:** medium
- **Effort:** M
- **Confidence:** confirmed. A hang still fails CI through the job timeout, so this loses results and visibility rather than letting a failure through.
- **Files:** `tools/selftest.py:47-50`, `tools/selftest.py:912-925`, `tools/selftest.py:1270-1278`, `tools/selftest.py:3819-3990`, `tools/toptest.py:58-61`, `tools/topfixture.py:735-770`, `tools/gputest.py:22-28`

**Problem.** Each sub-suite runs through a hand-copied block: `subprocess.run([sys.executable, "-I", "-B", <suite>], capture_output=True, timeout=300, env={... minus a different list each time})`, a per-line prefix loop, then `check(r.returncode == 0, ...)`. Problems follow from the copying:
1. **Timeouts.** Only `ledgercompat`'s block (912-918) catches `subprocess.TimeoutExpired`. A hung `gputest`, `traffictest`, `netrestest`, `quotatest`, `netviewtest`, `nettest`, `sharetest`, `reporttest`, `linuxtest`, or one of the `chartvectors`/`topfixture`/`toptest` loop (1270-1278), raises out of the module and aborts selftest. Every later suite's results and the summary are lost, and so is the hung suite's own captured output.
2. **Env strip lists.** They differ per block, although most suites already pin their own directories (e.g. `gputest.py:22-25`).
3. **Two line formats.** There are 14 definitions of `check`/`ok`. `toptest` and `topfixture` print `ok   `/`FAIL `; the others print `ok    `/`FAIL  `. That is why selftest forwards some suites' lines by prefix and greps others for "FAIL"/"DIFFER".
4. **Skips.** `ledgercompat`'s skips collapse into its last line. `linuxtest` already forwards skip and info lines (3985).
5. **Buffering.** Nothing flushes, so under CI the 615 s self-test reaches the log in about ten bursts. Only `toptest` (187 s) and `netviewtest` (16.1 s) report their own time.

**Proposal.** Add `tools/testkit.py` (stdlib, 3.9) and use it everywhere:
- `ROOT`, plus `check(cond, what)` with one format, flushing and returning `cond`
- `isolate(prefix, ...)`: the prologue that makes TMP and pins `OOMPH_DIR`, `OOMPH_LEDGER_DIR`, `OOMPH_STATE_DIR` and `TMPDIR`
- `run_suite(file, label, timeout, args=())`
  - env is `os.environ` minus `OOMPH_*`, keeping `OOMPH_LINUXTEST_STRICT` and `CI`
  - streams the suite's output through `Popen` line by line, so per-suite progress reaches the log
  - catches `TimeoutExpired` and returns a failing result with the partial output. `TimeoutExpired.stdout` is bytes (or None) even with `text=True`; measured on 3.9.6, so decode it.
  - forwards ok/FAIL/skip lines with a label prefix, and prints `label: N ok, M skip, K FAIL in T s`

selftest's tail then becomes a table, `SUITES = [("gputest.py", "gpu", 300), ...]`, plus a loop. Also put `sys.stdout.reconfigure(line_buffering=True)` at the top of each suite. Migrate one suite at a time; the printed check texts stay.

**Risk, compatibility, migration.** Pins weaken only if the uniform env rule drops a variable a suite relied on inheriting: `connectvectors`, `linuxvectors` and `mirrorfixture` inherit everything today. Diff each suite's environment under the old and new rule before switching. `quotatest` and `netviewtest` point `TMPDIR` at their own directory and must keep doing so. CI reads only exit codes, which stay the same.

**Evidence.** `grep -n TimeoutExpired tools/selftest.py`: only 916, 951 and 2333. The self-test step's CI log in run 46215582565 has output timestamps 02:24:17 (1 line), then 02:28:18 (203 lines), 02:30:17, 02:33:41 (314 lines) and 02:34:19.

<a id="tests-2"></a>
## TESTS-2 · The macOS job runs 26.6 minutes serially: split it into a Python job and an app job

- **Kind:** performance
- **Impact:** medium
- **Effort:** M
- **Confidence:** confirmed for the split. Parallel renders are plausible: run `--resources` with a 3-worker pool on a macos-15 runner several times, and check that every PNG appears and the `--app` pairs stay byte-identical.
- **Files:** `.github/workflows/build.yml:17-260`, `tools/renderfixture.py:334-433`, `app/oomph.swift:2399`, `app/oomph.swift:2404`, `app/oomph.swift:3417`

**Problem.** One macOS job runs everything in sequence. The steps of run 46215582565:

| Step | Seconds |
|---|---|
| Daemon + CLI self-test | 615 |
| `oomph top` for a minute | 137 |
| Root test | 61 |
| Install over 1.8.4 | 12 |
| Sharing as real root | 47 |
| Old upgraders (two full app builds) | 186 |
| Build `oomph.app` | 103 |
| Renders repeat themselves | 69 |
| The four resources renders | 253 |
| The popup draws a mirror | 80 |
| **Whole job** | **1,596** |

About half the steps never touch the built app. `renderfixture`'s `resources()` launches 56 states × 2 themes, 112 app processes, one after another, at about 2.2 s each.

**Proposal.**
1. Split into parallel jobs on the same commit:
   - `python` (about 890 s): self-test, top minute, root test, install over 1.8.4, sharing as root
   - `app` (about 700 s): build, vectors with `--app`, renders, bundle check, package
   - optionally a third job for the old upgraders, which build on their own

   Wall time drops from about 1,596 s to about 900 s, at the cost of one more runner setup.
2. Parallel renders through a `ThreadPoolExecutor` save runner time but no wall time after the split, because the `python` job stays the critical path. They save wall time only once [TESTS-4](#tests-4) and [TESTS-6](#tests-6) shorten that job below about 700 s. Renders are independent subprocesses, and persistent state is guarded by `renderMode` (`app/oomph.swift:2399`, 2404, 3417), so parallel renders should not race on `UserDefaults`. The macos-15 runner has 3 vCPUs, so expect at most about 2.5×. Keep `--against` serial until the parallel `--resources` has proven stable.

**Risk, compatibility, migration.** Two macOS jobs cost more runner setup. The root, install and sharing steps mutate the runner (launchd, the `_oomph` role account), so they stay together, in their current order. Parallel renders might expose nondeterminism under CPU contention, which would be a real finding for the byte-identity pin but could flake at first. Nothing pinned changes.

**Evidence.** Step durations from `gh run view --json jobs`. `renderfixture` counts: `STATES` 8, `ALL` 95, `RESOURCES` 56.

<a id="tests-4"></a>
## TESTS-4 · Run the independent sub-suites concurrently, keeping the timing-sensitive ones serial

- **Kind:** performance
- **Impact:** medium
- **Effort:** M
- **Confidence:** plausible. The saving depends on the per-suite split, which today's buffered log cannot show. To settle it: land [TESTS-3](#tests-3)'s elapsed lines and read one macOS and one Linux CI run, then pool the non-timing suites (longest first) and require 5 green repeats on macos-15 before making it the default.
- **Files:** `tools/selftest.py:1270-1278`, `tools/selftest.py:3819-3990`, `tools/toptest.py:315`, `tools/toptest.py:1362-1365`, `daemon/oomph.py:2706`, `daemon/oomph.py:3913`, `daemon/oomph.py:7673`
- **Depends on:** TESTS-3

**Problem.** selftest runs about 14 subprocess suites one after another: `chartvectors`, `topfixture`, `toptest`, `ledgercompat`, `gputest`, `traffictest`, `netrestest`, `quotatest`, `netviewtest`, `nettest`, `connectvectors`, `linuxvectors`, `sharetest`, `reporttest`, `linuxtest`, and `mirrorfixture` ×2. Each has its own `mkdtemp`, pins its own directories and binds only ephemeral ports. The CI runners have 3 (macos-15) or 4 (ubuntu) cores, mostly idle while suites wait on pseudo-terminals, sockets and sleeps.

**Proposal.** After TESTS-3, start the suites through a `ThreadPoolExecutor(max_workers=min(4, os.cpu_count()))`, each worker blocking on its subprocess. Print each suite's block whole, in table order, when it finishes. Keep these serial, after the pool:
- all of `toptest`, alone: its pty tests pace themselves with fixed 0.25 s key waits and first-frame deadlines (1362-1365), and contention on a 3-vCPU runner is what would make them flake
- selftest's own inline timing checks (held lock 5.1 s, first frame < 5 s)
- `sharetest`'s deadline checks

Consider starting the pool in the background while selftest's own inline sections run; that is likely the larger overlap, though it puts the inline timing checks under contention.

**Risk, compatibility, migration.** Before pooling, audit shared state. The per-user hook state lives under `$TMPDIR` (`oomph.py:2706`, 3913, 7673), and only `quotatest` and `netviewtest` redirect `TMPDIR` (`linuxtest` does it only in part). `toptest`'s tmux uses its own `-L` socket (315), which is fine. Grep each suite for `expanduser` and `/tmp`. The pins themselves are unchanged.

**Evidence.** Every `bind` in `tools/` uses port 0 (e.g. `sharetest.py:395`, 1060, 1081, 1238, 1339, 1386). Each suite has its own `mkdtemp`: `gputest:22`, `netrestest:25`, `quotatest:27`, `netviewtest:23`, `nettest:33`, `linuxtest:45`, `sharetest:552`, `reporttest:845`.

<a id="tests-5"></a>
## TESTS-5 · `selftest.py` is a 4,000-line module-level script: one exception ends the run, and no section can run alone

- **Kind:** architecture
- **Impact:** medium
- **Effort:** L
- **Confidence:** confirmed
- **Files:** `tools/selftest.py:1-3997`, `tools/selftest.py:93-101`, `tools/selftest.py:3096-3098`, `tools/selftest.py:3345-3352`

**Problem.** `selftest.py` has 1,279 top-level statements and 31 top-level functions, across 28 `# ---` sections. The largest are M2 (614 lines), H0 (521), B2 (337), L0b (275) and B1 (253). Module-level names (`r`, `s`, `d`, `lfx`, `rr` and others) are reused from section to section.

Sections hand state to each other through monkeypatched globals, restored only on the normal path: `oomphd.run = lambda ...` (93-101), `oomph.LEDGER_DIR = os.environ["OOMPH_LEDGER_DIR"] = b1_dir` (3098, with B2 at 3352), and `oomph._plat` swaps. There are 27 top-level try/except blocks, none around a whole section. So:
- An unexpected exception still exits non-zero, so there is no false pass. But it loses every later section's and suite's results and the `FAILED (n)` summary, and a skipped restore would poison later sections if the run continued.
- Nobody can run "just B2" while working on it. The other suites were split out for exactly that reason, as their docstrings say.
- Ordering dependencies are implicit.

**Proposal.** Turn each `# ---` section into a `def section_<name>():` registered in an ordered list, with a small driver: `selftest.py [section ...]` runs all sections or the named ones, wraps each so that an exception counts as one FAIL with its traceback, and restores patched globals in a `finally`. Restoring in `finally` is required once sections are wrapped, not optional. Give the shared fixtures (the sampled `LOG`, the daemon `d`, the MCP stamp) their own helpers. Move the largest self-contained blocks (H0's race tests at 479-880, M2, B1/B2) into their own files, run through [TESTS-3](#tests-3)'s runner. Migrate a few sections per commit.

**Risk, compatibility, migration.** Turning globals into locals can break a later section that silently read an earlier one's variable; exposing those dependencies is the point. Compare the old and new runs by the multiset of ok/FAIL/skip lines, with measured numbers masked, since some check texts embed them. Nothing outside `tools/` changes.

**Evidence.** An AST pass over `tools/selftest.py`: 1,279 top-level statements, 31 top-level functions (58 counting nested ones), 681 module-level names.

<a id="tests-1"></a>
## TESTS-1 · Every release runs the full CI twice on the same commit (main push and tag push)

- **Kind:** performance
- **Impact:** low
- **Effort:** S
- **Confidence:** confirmed. The repo is public, so Actions minutes are free, and the two runs are parallel, so dropping one saves no wall time. The gain is half the runner use, half the log noise, and one red run instead of two.
- **Files:** `.github/workflows/build.yml:5-15`

**Problem.** The workflow triggers on `push: branches [main]` and on `tags ["v*"]`, with a per-ref concurrency group (`build-${{ github.ref }}`). The release flow pushes main and the tag together (`git push origin main vX.Y.Z`), so both runs start in the same second and neither cancels the other. Both run the 1,596 s macOS job and four Linux jobs on an identical SHA. No code reads CI artifacts: `oomph_upgrade` builds from git.

**Proposal.** Drop `tags: ["v*"]` from `on:`. The main run is the release evidence, and the tag points at the same SHA. The tag already exists when main's checkout runs `git describe` with `fetch-depth: 0`, so versioning is unaffected.

**Dropped.** Keying the concurrency group on `github.sha`. With `cancel-in-progress: true` it would cancel one run of every release pair, and it would stop a newer main push from superseding an older one. Also dropped: a tag job that copies main's artifact, which nothing needs.

**Risk, compatibility, migration.** A tag pushed on a commit that never went through main would go untested; the release flow never does that. One reversible workflow edit.

**Evidence.** `gh run list --workflow build.yml`: 46215582565 (main, 26m41s) and 46215582571 (v1.15.7, 24m13s) are the same commit, 6911615. Each of the last six releases shows the same pair. A grep of `daemon/` and `app/` for `api.github.com`, `check-runs` and `actions/runs` finds nothing.

<a id="tests-8"></a>
## TESTS-8 · `topfixture.synth` calls `time.mktime` about 2 million times; the golden fixtures are rebuilt about 30 times per self-test

- **Kind:** performance
- **Impact:** low
- **Effort:** S
- **Confidence:** confirmed. Verified with identical output.
- **Files:** `tools/topfixture.py:32-114`, `tools/topfixture.py:670-719`, `tools/toptest.py:248-253`

**Problem.** `synth()` evaluates about 25 `T(day, hh, mm)` constants, each one a `time.mktime`, inside its per-30-s loop over a week of samples. `main()` renders every fixture twice, now and 40 days later, which is 21 `synth` calls; toptest's `golden_frames` renders them a third time. `write_fixture` is also called by `chartvectors`, `nettest`, `netviewtest`, `sharetest`, `mirrorfixture`, `renderfixture` and `toptest` (×5). The fixture is deterministic: no wall clock is read, and gzip's mtime is 0.

**Proposal.**
1. Wrap `T` in `functools.lru_cache`, or hoist the constants out of the loop. The output is byte-identical.
2. Let `frames()` (and `machine_frame`'s `write_machines`) take a `dirs` cache, so the "40 days later" pass reuses the first pass's fixture directories, and only the rendering sees the shifted clock.

**Dropped.** Memoising `synth`'s return value with `deepcopy`. Measured, it is slower than (1).

**Risk, compatibility, migration.** Small win. The golden files do not change. Reusing the directories is equivalent, because the fixture writers derive every time from `NOW` and read no wall clock.

**Evidence.** cProfile of `topfixture.py`: `2009315 4.632 {built-in method time.mktime}`. Wall clock under `oomph run`: `topfixture` main took 12.02 s as it is and 7.39 s with `tf.T = lru_cache(tf.T)` (rc 0, all 36 frames match). Verifier: `synth()` plus `synth(res, net)` took 0.845 s as is and 0.242 s cached.

<a id="tests-9"></a>
## TESTS-9 · Frozen-release tests: `ledgercompat` loads each of 53 tags twice, and its docstring is stale

- **Kind:** simplification
- **Impact:** low
- **Effort:** S
- **Confidence:** confirmed
- **Files:** `tools/ledgercompat.py:20-22`, `tools/ledgercompat.py:89-136`, `tools/ledgercompat.py:927-1028`, `tools/selftest.py:886-892`, `tools/selftest.py:932-935`, `.github/workflows/build.yml:24`, `.github/workflows/build.yml:72-133`

**Problem.** Parts S (930-994) and N (1006-1028) each loop over every tag from v1.8.1 on (53 today) plus this checkout, with `old_module(tag)`. Each call runs `git show`, writes the file, compiles an 8-9k-line `oomph.py` and then pops the module. There are 112 calls in all, and the cost grows by two compiles with every release.

The docstring (20-22) says CI clones have tags only up to v1.8.4, so A2 runs only locally. All four CI checkouts use `fetch-depth: 0` (`build.yml:24`, 299, 358, 397), and CI ran 241 checks, as many as a local run.

**Proposal.**
- Load each tag once, and run S and N on the same module in one loop. Run N's pure readers (`summarize`, `slim_sample`, `full_sample`) before S patches `_plat`, `_sample_override` and `LEDGER_DIR`; then no reset is needed.
- Add `tools/tags.py` with `tag_module(tag)` and `tag_tree(tag, files)`, shared by `ledgercompat` and selftest's `git show v1.8.3`/`v1.8.4` blocks (886-892, 932-935). CI's `git worktree add v1.8.4` and `git archive v1.6.2/v1.8.1` need real trees (an `install.sh` run as root, an upgrade build), so they stay.
- Fix the docstring.
- Optionally, fail under CI when an optional tag is missing, as v1.8.1 already does.

**Risk, compatibility, migration.** None of the checks change. Saves about 2-3 s of a 5.8 s run, growing with every release.

**Evidence.** `git tag -l 'v*'` from v1.8.1 on gives 53. cProfile of `ledgercompat.py`: 112 calls to `old_module` (4.6 s cumulative) and 3.77 s in `compile`, out of 5.84 s in total.

<a id="tests-6"></a>
## TESTS-6 · `toptest.py` (187 s, the biggest suite) waits fixed times in its pseudo-terminal

- **Kind:** performance
- **Impact:** low
- **Effort:** M
- **Confidence:** confirmed for 3 of the 13 pty tests in one local run. Stability on a 3-vCPU runner is plausible: run toptest with the settle `send()` 10 times on macos-15 and on ubuntu with zero flakes, and compare against 187 s.
- **Files:** `tools/toptest.py:248-253`, `tools/toptest.py:1312-1404`, `tools/toptest.py:1426-1555`, `tools/toptest.py:2729-2770`
- **See also:** TESTS-8 (fixture synthesis inside `golden_frames`)

**Problem.** `Pty.send(*keys, wait=0.25)` pumps a fixed 0.25 s after every key, whatever the program did (1362-1365), and `pump(secs)` without `until` always waits the full time. There are 75 `send` call sites (76 explicit `wait=` values summing to 24 s) and 17 fixed pumps (about 18 s outside `--minute`). The 13 pty tests run one after another. `golden_frames()` re-renders all 36 golden frames (248-253), taking 5.6 s.

**Proposal.**
1. `Pty.settle(quiet=0.06, cap=wait)`: return once output has been idle for 60 ms after at least one read, and use it in `send()` by default. Keep fixed pumps only where a test asserts that nothing is written (`test_budget`'s 11 s, the 10 s redraw checks). Use `pump(cap, until=...)` where the frame text is known.
2. Optionally, a pool of 2-3 processes for the pty tests, keeping `test_budget` alone at the end.
3. For `golden_frames`, [TESTS-8](#tests-8)'s cached `T` cuts fixture synthesis about 3.5×. Reusing `topfixture`'s rendered frames across processes would need a cache directory passed in an environment variable.

**Risk, compatibility, migration.** A settle wait can return between two bursts of one redraw (a resize followed by a deferred full redraw), so assertions would see a half-drawn frame. The cap equal to today's wait, and fixed waits where the program deliberately defers, mitigate this. The pool must keep the CPU/RSS budget test serial, so the 58 MB and 2.0 s pins keep their meaning.

**Evidence.** Verifier's prototype (`oomph run`, temporary directories): `test_pty` went from 16.9 to 13.2 s, `test_pty_inspect` from 3.8 to 1.9 s and `test_pty_resources` from 5.1 to 1.9 s, 25.7 to 16.9 s in all, with no failures. The realistic estimate is 20-25 % of toptest, about 40 s of CI.

<a id="tests-7"></a>
## TESTS-7 · Three parity-vector tools duplicate one harness; `linux.json` has drifted from `cases()`, and the Linux measurement is host-dependent

- **Kind:** tests
- **Impact:** low
- **Effort:** M
- **Confidence:** confirmed. The drift has no consequence today: the app's `Measures` struct (`app/oomph.swift:252-253`) decodes only `psi`, `kills`, `zram`, `zswap` and `all_procs`, never `net`.
- **Files:** `tools/chartvectors.py:617-716`, `tools/connectvectors.py:124-175`, `tools/linuxvectors.py:395`, `tools/linuxvectors.py:414-472`, `tools/vectors/linux.json`, `daemon/oomph_linux.py:382-384`, `daemon/oomph_linux.py:876`, `daemon/oomph_linux.py:1056-1060`
- **See also:** PARITY-8 (which vector groups stay), LINUX-8

**Problem.** `chartvectors`, `connectvectors` and `linuxvectors` each carry their own `app_answers`/`run_app` (a temp file, `[binary, "--X-vectors", f]`, `json.loads`), `compare`, a `main` with `--app`/`--write` parsing, and a writer. `connectvectors.py:124-175` and `linuxvectors.py:414-472` are near-verbatim copies of each other, differing only in the flag, the "who" text and the rules check.

The file shapes differ:
- `chart.json` is `{v, tolerance, about, <group>: [{...inputs, out}]}`.
- `connect.json` and `linux.json` are `{inputs, expected}`.

`chart.json` and `connect.json` match `cases()` today. `linux.json` does not: its `legend` cases 7-9 and `tiles` cases 0-4 lack `measures.net`, which the Linux backend has reported since 1.15.

`linuxvectors`' `remeasured()` (about line 395) already re-measures two scenarios and holds their memory keys to the file. But a full `cases() == inputs` check would fail on every machine, because some fields depend on the host:
- `disk_free_gb` comes from `statvfs` of the host disk even under `OOMPH_SYSROOT` (`oomph_linux.py:382-384`; 63.7 here against 37.2 in the file).
- `measures.net` depends on whether `/usr/bin/ss` exists, because `ss_path()` ignores `OOMPH_SYSROOT`.

**Proposal.**
1. A `tools/vectorkit.py` with `run_app(binary, flag, inputs)`, `compare(got, want, groups, who, tol=0)` (`chartvectors`' tolerant `same()` covers both cases), one `write()` pretty-printer and `main(argv, spec)`. Each tool keeps only its `cases()`, its Python answers and its rule checks. Leave the file shapes as they are: the app's `--chart-vectors` reads `chart.json` whole.
2. First pin the host-dependent fields in `measure()`, as `INVENTED` already does for host name, kernel and cores: make `ss_path()` honour `OOMPH_SYSROOT` (or pass `OOMPH_SS=none`), and fix `disk_free_gb` for recorded scenarios. Then add a staleness check to each tool's Python mode: `cases() == file inputs`, or FAIL with "inputs drifted from cases(): run --app BIN --write". This forces one reviewed `linuxvectors.py --app BIN --write` with a built app.

**Risk, compatibility, migration.** No release compatibility cost. If [PARITY-1](parity.md#parity-1)/[PARITY-2](parity.md#parity-2) move computations from Swift to Python, the matching vector groups can go, and the harness only shrinks.

**Evidence.** In temporary directories, `{g: file_inputs == cases()}` gives `chart` all 20 True, `connect` True, `linux` False. `chart.json` is 900 KB, 84 % of it inputs.

## Merged into other findings

| Id | Title | Verdict | Now part of |
|---|---|---|---|
| TESTS-10 | The shipped module list is hand-maintained in 8 places, 4 of them in tests and CI | confirmed | [ARCH-9](arch.md#arch-9) |
