# AI analysis and upgrades

Scope: `daemon/oomph_ai.py` (1,125 lines), `daemon/oomph_upgrade.py` (235 lines) and `build-app.sh` (41 lines). Part of the [refactor review](README.md).

The area is small and works. It is off every hot path, except where the app starts the bundled CLI. The biggest levers are at its edges:
- **`build-app.sh` is a frozen interface.** Every released app's `oomph_upgrade.build()` runs the newest `build-app.sh`. Only a fake script in the selftest pins it, and it is the gate for splitting the Swift app into several files ([AI-UPGRADE-1](#ai-upgrade-1)).
- **Failures lose their reason.** A read timeout, a non-JSON body or a date-form `Retry-After` escapes as a traceback into the app's `/dev/null` ([AI-UPGRADE-2](#ai-upgrade-2)).
- **The kill counts are wrong on older kernels.** The AI's syslog tool counts container-limit kills as machine kills on RHEL-8-class kernels ([AI-UPGRADE-9](#ai-upgrade-9)).
- **Version handling exists three or four times and has drifted.** In a git worktree `oomph.py` reports `0.0.0-nogit` while `tools/version.sh` reports 1.15.7 ([AI-UPGRADE-5](#ai-upgrade-5)).

The app-started `upgrade`/`ai-*` commands load a second copy of `oomph.py`. That is now [ARCH-3](arch.md#arch-3). The bundle ships no bytecode, which is now [ARCH-2](arch.md#arch-2).

Measured wins, all on `/usr/bin/python3` 3.9.6 `-I -B` under `oomph run --reserve 2G`:
- `upgrade log` falls from 0.75 s to 0.01 s with one batched `git describe` ([AI-UPGRADE-4](#ai-upgrade-4)).

The rest is code quality: five per-tool tables, Linux/Mac wording repeated, and provider plumbing that is dead or leaky. No parity vectors cover this area. The worktree stayed clean (no `__pycache__` left behind).

Note on line numbers: the reviewer's `build-app.sh` citations were off by 3. The `cp` of the modules is at 30-32 and the version `sed` at 34; they are corrected here.

<a id="ai-upgrade-2"></a>
## AI-UPGRADE-2 · AI report and upgrade lose the reason for a failure: timeouts, non-JSON bodies and a date-form `Retry-After` escape as tracebacks into `/dev/null`

- **Kind:** code-quality
- **Impact:** medium
- **Effort:** S
- **Confidence:** confirmed. Probed against a local server on `/usr/bin/python3` 3.9.6.
- **Files:** `daemon/oomph_ai.py:641-669`, `daemon/oomph_ai.py:798-805`, `daemon/oomph_ai.py:1088-1113`, `daemon/oomph_upgrade.py:194-235`, `app/oomph.swift:3229`, `app/oomph.swift:3318`, `app/oomph.swift:3448-3474`

**Problem.** `http_json` maps only `HTTPError` and `URLError` to `AIError`, and `cmd_ai_report` catches only `AIError` and `KeyboardInterrupt`. The app starts `ai-report`, `ai-check` and the upgrade check/log/tools runs with stderr sent to `FileHandle.nullDevice` (`oomph.swift:3318`, 3450). So any other exception reaches the user only as "AI report failed (exit 1).", often after minutes of paid model turns. Escaping exceptions include:
- a response that stalls past the timeout raises `socket.timeout`, which on 3.9 is an `OSError`, not a `URLError` (a timeout during connect is wrapped as `URLError` and handled)
- `http.client.RemoteDisconnected` and `ConnectionResetError`, both `OSError`
- a 200 with an HTML body (a proxy or captive portal) raises `JSONDecodeError`
- a 429 with `Retry-After: <HTTP-date>` raises `ValueError` at `float(e.headers.get("retry-after"))` (654), inside the retry path itself

The 600 s timeout (900 s for Ollama) is exactly the long-run case. Ollama's no-tools fallback decides on `"tool" in str(e).lower()` (801), which flips on any message that contains "tool".

`cmd_upgrade` has the same shape for `check`, `log` and `tools`. `upgrade build` is already partly visible, because `upgradeNow` pipes the build's stderr into the build lines (3229).

**Proposal.**
- In `http_json`, after the HTTP and URL branches, catch `(OSError, ValueError)` and map them to `AIError` ("no answer from host within Ns" / "host answered with something that isn't JSON").
- Parse `Retry-After` as seconds or as an HTTP date (`email.utils.parsedate_to_datetime`), clamped to 0-60 s.
- Give `cmd_ai_report` and `cmd_upgrade` a last `except Exception as e: emit(error="%s: %s" % (type(e).__name__, e)); return 1`, so the app's existing `j["error"]` path always shows a reason.
- Make the Ollama fallback check the HTTP status (400) together with a narrower phrase ("does not support tools").
- Optionally, have the app keep the last stderr line instead of discarding it.

**Risk, compatibility, migration.** Very low. Only the failure paths change. The JSON-lines protocol the app reads (`{"error": ...}`) is unchanged. Keep exit code 3 for `AIError` and use 1 for unexpected errors, as today.

**Evidence.** The probe (`/usr/bin/python3 -I -B`, a local `ThreadingHTTPServer`, `timeout=1`) printed:
- `/slow UNCAUGHT timeout timed out`
- `/html UNCAUGHT JSONDecodeError Expecting value`
- `/date UNCAUGHT ValueError could not convert string to float: 'Wed, 21 Oct 2026 07:28:00 GMT'`

`issubclass(socket.timeout, URLError)` is `False`.

<a id="ai-upgrade-9"></a>
## AI-UPGRADE-9 · The syslog tool re-implements the logger's kill-line parsing, and on RHEL-8-class kernels reports container-limit kills as the machine's

- **Kind:** architecture (correctness bug)
- **Impact:** medium
- **Effort:** S
- **Confidence:** confirmed. The verifier ran `oomph_ai.linux_kills` on representative lines and found the misclassification.
- **Files:** `daemon/oomph_ai.py:277-284`, `daemon/oomph_ai.py:364-399`, `daemon/oomph_linux.py:1666-1681`, `daemon/oomph_linux.py:1952-1968`, `daemon/oomphd.py:1023`, `daemon/oomph.py:229-233`
- **See also:** LOGGER-5 (macOS kill reading moving into the backend)

**Problem.** `linux_kills()`'s docstring promises to count "as the logger's KillWatcher counts", but it uses its own patterns, `LINUX_KILL`/`LINUX_EARLY`/`LINUX_OOMD`.

On a 4.18-era kernel a container-limit kill is logged in two lines:
1. `Memory cgroup out of memory: Kill process 4242 (java) score 900 or sacrifice child`
2. a bare `Killed process 4242 (java) total-vm:…`

The AI counts this as the machine's own kill (`oom_kills: 2, kills_at_a_limit: 0`). The logger's `KillWatcher` (`oomph_linux.py:1952-1968`) carries the `KILL_OLD` prefix, or the `SUMMARY` line's `CONSTRAINT_MEMCG`, over to the next line, and classes the kill as `cgroup`, at a limit. So on those machines the report tells the model about machine OOM kills that were really container-limit kills. That breaks the rule that a container at its own limit is never the machine's news (03 §5.6).

A name containing `)` is also cut: `Web Content (x)` becomes `Web Content (x`, where the logger's `(?P<name>.+)\)` keeps it whole. The macOS branch's inline jetsam regex accepts any `label/` domain, while `oomphd`'s `JETSAM_EXIT_RE` accepts only system/gui/user/pid; that difference is minor. No test covers `linux_kills`, and `tools/vectors/linux.json` has no "Killed process" lines.

**Proposal.** The simplest authoritative fix: have the syslog tool count kills from the incident's recorded kill events, and use `syslog.txt` only for the `contains` search. The alternative is to expose a stateful `oomph_linux.kills_in(lines)` that reuses `KillWatcher`'s line logic, including its carry-over. Sharing only the per-line regexes does not fix the two-line case. Separately, move `JETSAM_EXIT_RE` next to `JETSAM_EXIT_PREDICATE` in `oomph.py` (229-233), so `oomphd` and `oomph_ai` share it. Add a test over the `syslog.txt` fixtures that `linuxtest` uses.

**Risk, compatibility, migration.** The report's `most_killed` and kill counts change on affected machines, which is the fix. `oomph_linux` is pure stdlib and already in the Mac bundle, so a Mac viewer reading a Linux mirror can import it.

**Evidence.** `oomph_ai.py:367`: `LINUX_KILL = re.compile(r"(Memory cgroup out of memory: )?Killed process (\d+) \(([^)]{1,64})\)")`. `oomph_linux.py:1671-1672` anchors `KILLED` with a `total-vm:` tail. The `KILL_OLD` omission in the AI is deliberate (comment at 364-366); the lost carry-over is the defect.

<a id="ai-upgrade-1"></a>
## AI-UPGRADE-1 · `build-app.sh` is an interface frozen by every released app: pin the real script and make it ready for several Swift files

- **Kind:** architecture
- **Impact:** medium
- **Effort:** M
- **Confidence:** confirmed. The upgrade call has been unchanged since 1.5.0 (69a2ad8). The owner runs the real script on every release; only the upgrade-only parts are never exercised.
- **Files:** `build-app.sh:1-41`, `daemon/oomph_upgrade.py:48-66`, `daemon/oomph_upgrade.py:157-183`, `tools/selftest.py:1895-1925`, `tools/selftest.py:3004`, `tools/brandlint.py:39`, `app/oomph.swift:3215-3300`, `app/Info.plist:12`
- **See also:** APP-B-1 (the Swift file split this unblocks), ARCH-2 (adds a `compileall` step to the script)

**Problem.** In-app upgrade runs the installed app's own `oomph_upgrade.build()`. That clones main and runs the new tree's `build-app.sh` with `OOMPH_NO_KILL=1` (157-183). So this interface is frozen by every released app:
- the path `build-app.sh` at the repo root
- `$1` = DEST
- `OOMPH_NO_KILL=1` suppresses `pkill -x oomph`
- progress arrives as lines starting `==> `
- the result is at `DEST/oomph.app/Contents/MacOS/oomph`, with the bundle directory named exactly `oomph.app` directly under DEST, because `installUpgrade` moves it over `Bundle.main.bundleURL`
- the script uses only the tools the old `tools()` checks (git, swiftc, a SwiftUI SDK, codesign, plutil)
- the new app accepts `--after-upgrade` (`oomph.swift:3300`)

Nothing documents this. The only test (`selftest.py:1895-1897`) writes a 4-line fake `build-app.sh`, so the real script's side is never run.

Every build change proposed in this review (several Swift files, bundled bytecode, a module manifest) changes this script without a safety net. The single `app/oomph.swift` on the `swiftc` line, plus `tools/brandlint.py:39` (`SWIFT = ("app/oomph.swift",)`) and `tools/selftest.py:3004`, block the Swift split. The deployment target is also written twice: `-target ...-macos14.0` in the script and `LSMinimumSystemVersion 14.0` in `Info.plist`.

**Proposal.**
1. A contract header in `build-app.sh` listing the frozen items above, saying `oomph_upgrade.build` of every release since in-app upgrades began reads them. Calling `tools/version.sh` from the same tree is internal, not frozen.
2. Make the expensive tools overridable: `SWIFTC=${SWIFTC:-swiftc}`, `CODESIGN=${CODESIGN:-codesign}`. Then a macOS-only selftest can run the real `build-app.sh` into a temp DEST with a stub compiler that touches `-o`'s path, under `OOMPH_NO_KILL=1`, with a `PATH` whose `pkill` fails loudly. It asserts:
   - the `==> ` lines and the layout
   - `Info.plist`'s `CFBundleShortVersionString` and `OOMPHCommit`
   - the `VERSION = "…"` stamp in `Resources/oomph.py`
   - the shipped modules and `SKILL.md`

   It runs in seconds and builds no app.
3. Compile `app/*.swift` (a sorted glob, still one `swiftc` call) now, and make `brandlint` and `selftest` read the same glob. Then splitting the app later needs no edit here.
4. Take the target from `Info.plist` (`plutil -extract LSMinimumSystemVersion raw app/Info.plist`), so there is one source.

**Risk, compatibility, migration.** Low. Old apps always run the newest `build-app.sh`, so changing its internals costs nothing as long as the listed interface holds, and the new test guards exactly that. The overrides are no-ops when unset. The glob changes nothing while `app/` holds one file. Add the header and the test first, then the glob.

**Evidence.** `oomph_upgrade.py:167-169`: `subprocess.Popen(["/bin/bash", os.path.join(SRC, "build-app.sh"), out], cwd=SRC, ..., env=dict(os.environ, OOMPH_NO_KILL="1"))`. Line 174: `if line.startswith("==> ")`. Line 181: `os.path.isfile(os.path.join(app, "Contents", "MacOS", oomph.CMD))`. `build-app.sh:16-17`: `swiftc ... -target "$(uname -m)-apple-macos14.0" -o "$BUILD/oomph" app/oomph.swift`.

<a id="ai-upgrade-4"></a>
## AI-UPGRADE-4 · `oomph upgrade log` spawns one `git describe` per changelog entry; one batched call gives identical versions 70x faster

- **Kind:** performance
- **Impact:** low
- **Effort:** S
- **Confidence:** confirmed. A user-visible spinner on a rare action.
- **Files:** `daemon/oomph_upgrade.py:35-44`, `daemon/oomph_upgrade.py:80-84`, `daemon/oomph_upgrade.py:101-109`, `daemon/oomph_upgrade.py:129-150`, `app/oomph.swift:3186`, `tools/selftest.py:1913-1915`

**Problem.** `log()` calls `describe(sha)` for each of up to 60 first-parent commits (143). Each call is an `xcrun git describe` subprocess, so opening the changelog in the app (`runUpgradeCLI(["log", "--json"])`, `oomph.swift:3186`) costs about 60 process spawns behind a spinner.

**Proposal.** `git describe --tags --match 'v*' --always --first-parent <sha1> … <shaN>` accepts many revisions and prints one line per revision, in order. Call it once with every sha from the log, then zip. Route `_known` and `_is_ancestor` through `_run` too (give it an `rc=True` mode), for consistency of timeout and env. Their operations are local and take no lock, so this is not a hang fix.

**Risk, compatibility, migration.** Very low. With `--always` no line fails, and every sha comes from the same log, so all of them exist. `selftest.py:1913-1915` pins the versions and statuses. The output format of `upgrade log --json` is unchanged.

**Evidence.** A local clone (64 first-parent commits, 64 `v*` tags), `/usr/bin/python3` 3.9.6 `-B`: `log()` took 0.75 s for 60 entries, and one describe for all took 0.01 s, with identical versions. The verifier confirmed one-line-per-revision ordering on git 2.53.

<a id="ai-upgrade-8"></a>
## AI-UPGRADE-8 · `Logs` re-reads whole day files for every sub-window and caches a second copy of the samples

- **Kind:** performance
- **Impact:** low
- **Effort:** S
- **Confidence:** confirmed for the mechanism. The RSS figures are the reviewer's and were not re-measured.
- **Files:** `daemon/oomph_ai.py:81-85`, `daemon/oomph_ai.py:97`, `daemon/oomph_ai.py:151-159`, `daemon/oomph_ai.py:215`, `daemon/oomph_ai.py:1091-1100`, `daemon/oomph.py:396-408`

**Problem.** `Logs.samples()` caches by the exact `(int(a), int(b))` pair. So every tool call with its own `since`/`until`, and every `top_at` (±15 min, then ±2 h), goes through `load_samples` again. That decompresses and parses every line of the day files, then keeps a fresh list of new dicts for samples the report window already holds. Speed is not the problem (≤0.15 s against model turns of seconds); memory grows with each call within one report. Events are read three times: `overview` (97), `events` through `briefing` (215), and `cmd_ai_report` (1092).

**Proposal.** Load the report window once, sorted, with a parallel list of `t`. Serve any sub-window inside it by `bisect` slicing, which shares the dict objects and copies nothing. Windows reaching outside it read from disk with a one-entry cache. Take the slice from the same source list the window was loaded from: `load_samples` can return typed samples from another machine's mirror. Read events once per report.

**Risk, compatibility, migration.** Slices share sample dicts, so no tool may mutate one. A grep found none that does: tools build new dicts, `pop`/`setdefault` act only on their own result dicts, and `summarize` reads only. Keep the window boundaries inclusive (`a <= t <= b`).

**Evidence.** Reviewer, a synthetic 24 h log (2,868 samples at 30 s, 3.8 MB on disk), under `oomph run`: loading 24 h took 0.15 s at 154 MB max RSS. After four `top_at`, a timeline, a `process_history` and a `claude_sessions` call: 250 MB max RSS, with 8 cache entries holding 5,592 samples (against 2,868 distinct).

<a id="ai-upgrade-5"></a>
## AI-UPGRADE-5 · Version derivation and stamping exist three or four times; in a git worktree `oomph.py` reports `0.0.0-nogit`

- **Kind:** architecture (small bug)
- **Impact:** low
- **Effort:** M
- **Confidence:** confirmed. In the review worktree, `.git` is an 82-byte file, and `oomph.VERSION` gives `0.0.0-nogit` while `tools/version.sh` gives 1.15.7.
- **Files:** `tools/version.sh:7-14`, `daemon/oomph.py:110-128`, `daemon/oomph.py:8285-8289`, `daemon/oomph_upgrade.py:74-84`, `app/oomph.swift:2885-2893`, `app/oomph.swift:3088-3103`, `build-app.sh:34`, `install.sh:79`, `install.sh:120-123`, `linux/install.sh:120-125`, `tools/renderfixture.py:241`

**Problem.** Three copies map `git describe` output to a version: `tools/version.sh:10-14`, `oomph._checkout_version` (123) and `oomph_upgrade.describe` (84). Three stampers rewrite the `VERSION = "dev"` line: BSD `sed` in `build-app.sh:34`, `sed` in `install.sh:121`, and `re.sub` in `linux/install.sh:123`. `selftest`'s `flat_source` does it a fourth way.

If the line's shape ever changes, all of them no-op silently. The bundle would then fall back to `_checkout_version`, and `upgrade check` would offer an upgrade forever. That failure is hypothetical today.

The present bug: `_checkout_version` tests `os.path.isdir(root/.git)` (113). In a git worktree `.git` is a file, so a dev checkout reports `0.0.0-nogit`.

The `VERSION = "…"` line is itself a cross-process format. The Swift app reads it (installed and bundled copies, to decide whether to offer Update), and so do `install.sh:79`, `oomph._version_in` (doctor) and `renderfixture`.

**Proposal.** Keep the line format; every released app reads it.
1. `_checkout_version` checks `os.path.exists(.git)`, or simply runs git and treats failure as nogit. Add one helper, `oomph.version_of_describe(d)`, used by `_checkout_version` and `oomph_upgrade.describe`.
2. Add a guard to every stamper that fails the build if the line did not change: `grep -q '^VERSION = "'"$VER"'"' FILE || exit 1`. A shared `tools/version.sh --stamp FILE` must not use BSD-only `sed -i ''`; use `sed … > tmp && mv`. `linux/install.sh` stamps in Python on purpose ("sed -i differs between systems"), and it also rewrites the shebang, so it keeps its own code plus the guard.
3. Optional: a small `tools/vectors/versions.json` of `(a, b, newer)` cases for Python's `parse_version` and Swift's `versionKey`. The verifier found the two agree on every shape `tools/version.sh` can produce (X.Y.Z, X.Y.Z-N-gSHA, either with `-dirty`, 0.0.0-gSHA, 0.0.0-nogit). The vector would guard against future drift, not fix a present bug.

**Risk, compatibility, migration.** The stamped line and its readers stay unchanged. The stamp must stay byte-identical, which [AI-UPGRADE-1](#ai-upgrade-1)'s contract test and the selftest's install tests cover. The `_checkout_version` fix changes only the dev-checkout and worktree case.

**Evidence.** `oomph.py:113`: `if not os.path.isdir(os.path.join(root, ".git")): return "0.0.0-nogit", ""`. `oomph.py:123` and `oomph_upgrade.py:84` both read `d[1:] if d.startswith("v") else "0.0.0-g" + d`.

<a id="ai-upgrade-6"></a>
## AI-UPGRADE-6 · Linux and Mac wording is written out several times in `oomph_ai`: summary rewording, two near-identical prompts

- **Kind:** code-quality
- **Impact:** low
- **Effort:** M
- **Confidence:** confirmed
- **Files:** `daemon/oomph_ai.py:107-111`, `daemon/oomph_ai.py:120-140`, `daemon/oomph_ai.py:177-185`, `daemon/oomph_ai.py:229-238`, `daemon/oomph_ai.py:248-254`, `daemon/oomph_ai.py:431-502`, `daemon/oomph_ai.py:537-622`, `tools/linuxtest.py:1283-1288`

**Problem.** The rule "speak the data's system" (roadmap 03 §3.9) is applied by hand in several places. `overview()` (107-111) and `incident()` (249-253) carry the same four-line rewording (`jetsam_kills` → `kills`, drop `jetsam_reasons`/`max_unowned_gb`, `cgroup_kills` → `kills_at_a_limit`), and `incidents()` has a third inline variant (229-238).

The prompts `SYSTEM` (2,437 chars) and `SYSTEM_LINUX` (3,240 chars) are separate literals with 1,756 matching characters. The report-format block from `## Verdict` on differs only in "(apps," against "(groups,". The tool docs are `TOOLS` plus a `LINUX_TOOLS` override and `ARG_DOC` plus `LINUX_ARG_DOC`. One wording fix (a new report section, say) must be made twice.

**Proposal.**
- One edge translator, `_in_words(summary, os)`, used by `overview`, `incident` and `incidents`.
- Compose the prompts: `PROMPT = HEAD[os] + PRIMER[os] + METHOD % words + REPORT_FORMAT % {"who": ...}`. Keep `SYSTEM` and `SYSTEM_LINUX` as the composed module constants, so `linuxtest.py:1283` (`sysp == oomph_ai.SYSTEM_LINUX`) still holds. First assert the composed strings are byte-identical to today's; then change wording in one place.
- A per-OS row table for `timeline`/`top_at` is optional. The Linux row has 13 keys and the Mac row 14, sharing 9, and they differ in meaning (`stalled_pct` against `stall_s`, `top_group` against `top_app`, `kernel` against `wired`). If the dicts are rebuilt, keep their key order, because JSON key order reaches the model.

**Risk, compatibility, migration.** `incident.json`'s summary keys (`jetsam_kills`, `cgroup_kills`, `max_unowned_gb`) are persisted and mirrored, so they stay; translation stays at the edge, now in one function. A byte-level prompt change changes model behaviour, which is why the first step is an identity refactor. `linuxtest.py:1284-1288` checks which keys are present or absent.

**Evidence.** `oomph_ai.py:108-111` and `250-253` contain the same statements (`summ["kills"] = summ.pop("jetsam_kills", 0)`, …). Character counts come from `difflib` over the two prompts.

<a id="ai-upgrade-7"></a>
## AI-UPGRADE-7 · Provider plumbing: dead per-provider tool lists, an `isinstance(Ollama)` leak into the loop, inconsistent token lookup, copied helpers

- **Kind:** code-quality
- **Impact:** low
- **Effort:** M
- **Confidence:** confirmed
- **Files:** `daemon/oomph_ai.py:35-36`, `daemon/oomph_ai.py:431-533`, `daemon/oomph_ai.py:673-821`, `daemon/oomph_ai.py:840-870`, `daemon/oomph_ai.py:981-1031`, `daemon/oomph_ai.py:1084-1085`, `daemon/oomph_upgrade.py:153-154`, `daemon/oomph.py:7223-7224`, `tools/selftest.py:1820-1880`, `tools/linuxtest.py:1226-1235`

**Problem.**
- **Dead tool lists.** Every provider's `__init__` builds `self.tools = [... tools_for(None)]` (691, 735, 784), and `investigate()` always overwrites it (842-843). Every provider has `tool`, including `linuxtest`'s stand-in `Model`, so those lines are dead.
- **`isinstance` leak.** Ollama needs tool names in its results, so `investigate()` assigns `provider._names` through `isinstance(provider, Ollama)` (859-860). That is a provider detail leaking into the loop.
- **Token lookup.** `ai-report` falls back to `ANTHROPIC_API_KEY`/`OPENAI_API_KEY`/`OLLAMA_API_KEY` (1084-1085), while `ai-check` reads only `OOMPH_AI_TOKEN` (1023).
- **Copied helpers.** `emit()` is duplicated in `oomph_ai` and `oomph_upgrade`. `_opt()` (981) is a verbatim copy of `oomph._opt` (7223).

A new tool needs a `Logs` method and a `TOOLS` entry, plus optionally `LINUX_TOOLS` and a `describe()` entry. `run_tool`'s name set is derived from `TOOLS`.

**Proposal.**
- Delete the constructors' tool lists.
- Give providers a `results(outs)` that takes `(call_id, name, output, is_error)`, so Ollama keeps names from its own tuples and the `isinstance` goes.
- One `token_for(pk)` for both commands.
- Use `oomph._opt`, and give `oomph` one `emit_json(**kw)`, the JSON-lines protocol both modules speak to the app.
- A `check()` method per provider is optional and must keep today's differences: Claude's model GET sends only the OAuth beta, and Ollama's check also verifies that the requested model is in the list. Any base class must keep accepting `linuxtest`'s duck-typed stand-in, which has only `tool`, `start`, `turn`, `results` and `model`.

**Risk, compatibility, migration.** Low. The request shapes stay as they are; `selftest`'s mock server pins them for all three providers plus `ai-check`. `ai-check` accepting `ANTHROPIC_API_KEY` is a behaviour change, but harmless, because the app always passes `OOMPH_AI_TOKEN`. This review does not judge the API constants (model ids, versions, betas).

**Evidence.** `oomph_ai.py:691`: `self.tools = [self.tool(*t) for t in tools_for(None)]`, then 842-843: `if hasattr(provider, "tool"): provider.tools = [...]`.

## Merged into other findings

| Id | Title | Verdict | Now part of |
|---|---|---|---|
| AI-UPGRADE-3 | App-started `upgrade` / `ai-check` / `ai-report` compile and hold a second copy of oomph.py, and the bundle ships no bytecode | confirmed | [ARCH-3](arch.md#arch-3) (part 1, the alias), [ARCH-2](arch.md#arch-2) (part 2, bundle bytecode) |
| AI-UPGRADE-10 | The list of shipped modules is kept by hand in four places; adding oomph_traffic.py took four edits | confirmed | [ARCH-9](arch.md#arch-9) |
