# Studio manual test checklist (Roshan, uwu-lap)

Things CI and the cloud threads can't check: Windows browsers, the installed desktop app, real keyboards, and
(later) real hardware. Tick each box; if a result differs, note what you saw next to it.

Written 2026-12-13 against `main` at `4f945d4` plus open PRs 98 and 100-103. Sources: combined audit report
(PR 99, `docs/audit/2026-12/README.md`), issue #67, PR 78, and the "for you to check" notes in PRs 100-103.

**Suggested order:** sections 1-3 work on today's `main`, so they can come first. Then merge the PRs below
and do section 4 on the updated `main` (or test each PR branch first, see below).

## 0. PRs to merge

State checked 2026-12-13 00:30 UTC: all 13 are open, not drafts, based on `main`, and each merges cleanly
on its own. Merging them one after another in this order was tried in a scratch copy; the only clashes are
the two marked below.

**Audit reports (docs only, no code; any order, all merge cleanly together):**

- [ ] [#91](https://github.com/spinnyballs/Tessera/pull/91) build, release and docs
- [ ] [#92](https://github.com/spinnyballs/Tessera/pull/92) safety, interlocks, hardware and agent readiness
- [ ] [#93](https://github.com/spinnyballs/Tessera/pull/93) frontend code quality
- [ ] [#94](https://github.com/spinnyballs/Tessera/pull/94) backend and API
- [ ] [#95](https://github.com/spinnyballs/Tessera/pull/95) UX and accessibility
- [ ] [#96](https://github.com/spinnyballs/Tessera/pull/96) simulation and EDA
- [ ] [#97](https://github.com/spinnyballs/Tessera/pull/97) new-user and red-team
- [ ] [#98](https://github.com/spinnyballs/Tessera/pull/98) golden circuits (adds tests too; **must go before #103**)
- [ ] [#99](https://github.com/spinnyballs/Tessera/pull/99) combined report: last of the reports, it links to all of the above

**Fixes (merge after the reports, in this order):**

- [ ] [#100](https://github.com/spinnyballs/Tessera/pull/100) daemon safety (backend only, clean)
- [ ] [#101](https://github.com/spinnyballs/Tessera/pull/101) CI and build (clean)
- [ ] [#102](https://github.com/spinnyballs/Tessera/pull/102) frontend: **conflicts with #101** in
      `studio/web/package.json` / `package-lock.json` (both add dev tooling). Needs a rebase on `main`
      after #101 merges; ask its thread to do it.
- [ ] [#103](https://github.com/spinnyballs/Tessera/pull/103) simulation fixes: **conflicts with #102** in
      `studio/web/src/App.tsx` and `lib/issues.ts` (Prettier reformat). Rebase after #102 merges.
      It already contains #98's commits, so its diff shrinks once #98 is in.

Wait for CI to go green after each rebase before merging the next one.

To test a PR before merging instead:

```bat
cd C:\Users\spinn\Desktop\Tessera
git fetch origin <branch> && git checkout FETCH_HEAD
tessera-studio.bat --rebuild
```

(Branches: 100 `claude/project-thread-98bp6w`, 101 `claude/project-thread-pchy7q`,
102 `claude/project-thread-fkq4kw`, 103 `claude/project-thread-2qa0k6`.) Go back with `git checkout main`.

---

## 1. E-STOP hotkey on Windows (audit X-03 / UX-01, critical, about 5 minutes)

Shift+Esc is also the Task Manager shortcut in Chrome and Edge, and a browser accelerator in WebView2 (the
desktop app). Nobody has tried it on Windows yet. Do this in each of **Chrome**, **Edge** and the
**desktop app** (section 3 installs it).

Setup: `tessera-studio.bat`, Load preset → `dual_fan_demo`, Route, Energize (status pill says
`ENERGIZED — RAILS LIVE`).

| # | Step | Expected | Chrome | Edge | App |
|---|---|---|---|---|---|
| 1.1 | Click an empty part of the board, press **Shift+Esc** | Pill turns `E-STOP LATCHED`, rails off. Browser Task Manager does **not** open | ☐ | ☐ | ☐ |
| 1.2 | Clear E-STOP, Energize again, click into a rail voltage input, press Shift+Esc | Latches (the listener runs before the input) | ☐ | ☐ | ☐ |
| 1.3 | Same with a floating window (e.g. Δ Audit) focused | Latches | ☐ | ☐ | ☐ |
| 1.4 | Click the **E-STOP** button with the mouse | Latches every time (baseline) | ☐ | ☐ | ☐ |

**Result 2026-12-13 (Roshan, uwu-lap): all of 1.1-1.4 passed as expected in Chrome, Edge and the desktop
app.** Shift+Esc reaches Studio and latches E-STOP; Task Manager does not open. UX-01 / X-03 is not a
problem on Windows.

If 1.1 opens Task Manager instead, the hotkey doesn't work there: tell a thread which browsers failed so it
can move E-STOP to an unreserved key (issue I-2 in the report).

## 2. Cancel a long evaluation on Windows (issue #67, PR 74)

The only open item on #67. Use the launcher with an artificial delay so the run is long enough to cancel:
`tessera-studio.bat --slow-sim 10`.

Cancel only appears in the **bottom bar** while one of three long jobs runs: Import → **Simulate as-is**,
Design tab → Δ audit by Sub-CCT → **Evaluate**, or **Recombine**. Instrument Run buttons and Route have none.
If Studio was already running, the launcher ignores `--slow-sim` (max 60 s); restart it.

- [ ] 2.1 Import `docs/designs/dual-fan-demo/dual_fan_demo.cir`, split, then **Evaluate**. Expected: progress
      bar advances per Sub-CCT / deck, the event log says slow-sim is on.
- [ ] 2.2 Press **Cancel** mid-run. Expected: stops within a few seconds, says "cancelled", and the project
      (split, plans, earlier results) is unchanged.
- [ ] 2.3 Open Windows Task Manager → Details. Expected: no `ngspice_con.exe` left running.
- [ ] 2.4 Evaluate again straight after. Expected: runs normally (nothing stuck busy).
- [ ] 2.5 Repeat 2.1-2.3 with **Recombine** and with Import → **Simulate as-is**.
- [ ] 2.6 Optional: one real run without `--slow-sim`, cancel after ~1 minute. Same results.
- [ ] 2.7 Ctrl+C in the launcher window. Expected: daemon stops (any answer to "Terminate batch job" is fine)
      and no `ngspice_con.exe` stays behind.

If all pass, #67 can be closed.

**Result 2026-12-13 (Roshan, uwu-lap and main PC):** Cancel works on Windows with `--slow-sim`.

## 3. Windows desktop installer (PR 78)

Get `tessera-studio-windows` from the latest green **Full CI** run, or start **Studio desktop app** by hand
on `main` (Actions > Studio desktop app > Run workflow) and take it from that run (artifacts expire after
90 days), unzip it.

- [ ] 3.1 Run `Tessera Studio_<version>_x64-setup.exe`. Expected: SmartScreen "Windows protected your PC"
      (unsigned) → More info → Run anyway; installs without admin; Start menu entry appears.
- [ ] 3.2 Launch from Start. Expected: splash, then Studio in its own window within ~10 s.
- [ ] 3.3 Load preset `dual_fan_demo` → Route → Energize → E-STOP → Clear E-STOP. Expected: same as in the browser.
- [ ] 3.4 Import → `dual_fan_demo.cir` → **Simulate as-is**. Expected: plots and `.meas` values appear (this
      uses the bundled ngspice 47; no ngspice install needed).
- [ ] 3.5 Split → Evaluate (or with a short design) → Δ audit shows results.
- [ ] 3.6 Save the project. Expected: file lands in Downloads, toast at the bottom says where.
- [ ] 3.7 Start the app a second time from Start. Expected: the open window comes to the front, no second copy.
- [ ] 3.8 Close the app. Expected: no `tessera-backend.exe` or `ngspice_con.exe` in Task Manager.
- [ ] 3.9 Reopen. Expected: plans/import queue from before are still there (fixed port 47821 keeps them).
- [ ] 3.10 Log exists at `%LOCALAPPDATA%\io.github.spinnyballs.tessera-studio\logs\backend.log`.
- [ ] 3.11 Shift+Esc in the app (the "App" column of section 1).
- [ ] 3.12 Optional: Settings → Apps → uninstall Tessera Studio. Expected: removed cleanly.

**Result 2026-12-13 (Roshan):** part 3 all passed, no issues, including on his main PC, which has no ngspice, Python or Node installed: the standalone app works on a clean machine with its bundled ngspice.

## 4. Smoke tests for the audit-fix PRs

**Must do (about 10 minutes): 4.1, 4.4, 4.15, 4.16, 4.21.** The rest are optional: automated tests
already cover them (PR 100: 15 tests, PR 102: 16, PR 103: 24). All four PRs are merged; pull `main` and
run `tessera-studio.bat --rebuild` first.

### PR 98 (golden circuits) — docs and tests only
- [ ] 4.0 Nothing to click. CI green is enough.

### PR 100 (daemon safety: E-STOP latch, interlocks, logging)
- [ ] **★** 4.1 Energize the dual-fan preset, press E-STOP, then **Load preset** (any). Expected: the preset loads
      but the pill still says `E-STOP LATCHED` and Energize is refused until **Clear E-STOP**.
      (Before this PR, loading a preset silently cleared the latch.)
- [ ] 4.2 Same with **Clear board**, with placing an imported design, and with loading a Sub-CCT. Expected:
      latch stays every time.
- [ ] 4.3 Edits while latched (move a tile, change a rail). Expected: allowed, latch stays (decision D1 a).
- [ ] **★** 4.4 Energize, then **Load preset**. Expected: refused with an interlock popup offering
      **De-energize and retry**; that button works. Same for **Clear board** (decision D2 a).
- [ ] 4.5 Start an Evaluate, then try Split or Import in the Design tab. Expected: refused as "simulation busy"
      until the run ends or is cancelled.
- [ ] 4.6 Open Studio in two tabs; undo in tab A. Expected: no error in tab B. (Tab B only updates itself
      after the frontend follow-up; for now just check nothing breaks.)
- [ ] 4.7 Start a long place/route, press E-STOP during it. Expected: latches within a second.
- [ ] 4.8 Close the launcher window while energized, restart. Expected: comes back de-energized.
- [ ] 4.9 Optional: `set TESSERA_LOG_FILE=%TEMP%\tessera.log` before launching; the file gets one line per request.

### PR 101 (CI and build: locked deps, Windows tests, one version)
- [ ] 4.10 On the PR, the new **windows-tests** job is green.
- [ ] 4.11 On uwu-lap: `tessera-studio.bat --check` still sets up and exits cleanly; then a normal start works.
- [ ] 4.12 Optional: `.venv\Scripts\python scripts\bump_version.py --check` prints that all versions are 0.11.0.
- [ ] 4.13 After merge, the desktop installer from `main` still installs and starts (repeat 3.1-3.2).

### PR 102 (frontend: boundaries, keyboard, contrast, header)
- [ ] 4.14 Header shows `dual_fan_demo` after loading the preset, and `dual_fan_demo › S1` with a Sub-CCT
      loaded (not "Untitled bench"), at your normal window width.
- [ ] **★** 4.15 Text is easier to read: grey labels and small text are larger/brighter. Nothing overflows at
      1366×768 or 125-150 % Windows scaling.
- [ ] **★** 4.16 Keyboard only: Tab to a tile card, Enter, Tab to a bay header, Enter. Expected: tile placed in that
      bay. First Tab on page load shows "Skip to E-STOP and safety controls".
- [ ] 4.17 Type a new rail voltage but don't press Apply; wait for other updates (e.g. move a tile). Expected:
      typed value stays, field has an amber border and "Apply •".
- [ ] 4.18 With a preset on the board, load a Sub-CCT. Expected: asks first, says Undo brings the board back;
      Undo does.
- [ ] 4.19 Stop the daemon (close the launcher window) while the page is open, press E-STOP. Expected: within
      ~5 s a banner "E-STOP not confirmed" tells you to switch the supply off by hand.
- [ ] 4.20 With the daemon stopped, click an ordinary action. Expected: after ~30 s "The daemon did not answer".

### PR 103 (simulation false-PASS fixes)
- [ ] **★** 4.21 Save this as `rkm.cir` and Import → Simulate as-is:
      ```
      * 4k7 test
      V1 in 0 DC 5
      R1 in out 4k7
      R2 out 0 10k
      .tran 1u 1m
      .meas tran vout AVG v(out)
      .meas tran bogus FIND v(nothere) AT=0.5m
      .end
      ```
      Expected: a warning that `4k7` was rewritten to `4.7k`; `vout` ≈ **3.40 V** (3.57 V would mean 4 k was
      used); `bogus` shown as failed with ngspice's reason, not silently blank.
- [ ] 4.22 Place it and Evaluate. Expected: the Sub-CCT with the failed `.meas` is **FAIL**, not PASS; build
      sheet lists R1 as 4.7 k.
- [ ] 4.23 Dual-fan design: import → split → Evaluate. Expected: still passes as before (no new switch-current
      failures; maybe new warnings, which are fine to note).
- [ ] 4.24 Import `virtual-bench/tests/fixtures/golden/buck_openloop.cir` → Place. Expected: refused with a
      switch-overcurrent error (5 Ω / 1 A load can't go through signal switches).
- [ ] 4.25 Optional: hover an ERC card for a new code (`SWITCH_OVERCURRENT_RISK`, `SWITCH_CURRENT_UNVERIFIED`).
      Expected: a hint, not a raw code.

**Result 2026-12-13 (Roshan, uwu-lap):** section 4 must-do checks passed, no issues.

Bugs found during this pass and fixed: launcher Ctrl+C hang with a tab open (2.7) and overlapping
Δ audit labels on the timeline, PR #113; plot ticks without units plus a bigger-only unit picker, PR #114.

## 5. Optional, when you have time

- [ ] 5.1 Screen reader: 10 minutes with NVDA (free) in Chrome on the dual-fan preset. Can you find E-STOP,
      hear the status pill change, and place a tile? (The audit only inferred this; X-22.)
- [ ] 5.2 Second monitor / high DPI: drag the app between screens; layout and plots redraw correctly.

## 6. Hardware (not possible yet)

No Phase 1 board exists, so nothing here can be ticked today. When P1 starts, these become the first
bench tests (audit X-04, X-13, I-9): physical E-STOP button cuts rails; rails come up off at power-on;
unplugging USB / killing the daemon turns rails off (watchdog); CH446Q per-switch and per-chip currents
measured against 15 mA / 100 mA; switch R_on measured per board and stored as calibration (INA offset);
Shift+Esc / replacement hotkey works with real rails live.

---

## Decisions still open (not test steps)

From §9 of the combined report:

- **D1** Edits while E-STOP latched: PR 100 implements (a) allowed, latch stays. Confirm or change.
- **D2** Preset / Clear board while energized: PR 100 implements (a) refuse with 409. Confirm or pick (b).
- **D3** Δ-audit: per-Sub-CCT verdicts first, or recombined verdict first.
- **D4** HV tap coverage: more taps on the board, HV-aware placer, or narrower HV promotion.
- **D5** Licence for software and hardware.
- **D6** Which of the 14 drafted issues to file.
