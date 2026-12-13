# Tessera Studio audit, December 2026: combined report

*Baseline: `main` at `4f945d4` (after PR 90), 2026-12-12. Read-only audit: no product code was changed.*
*This report merges eight lens reports. Every claim here points to a finding ID in one of them; the
evidence (file and line, probe, measurement) is in the lens report.*

| Lens | Report | PR | Finding IDs |
|---|---|---|---|
| Safety, interlocks, hardware and agent readiness | [safety-hardware.md](safety-hardware.md) | [#92](https://github.com/spinnyballs/Tessera/pull/92) | SAFE-01..21 |
| Backend and API | [backend-api.md](backend-api.md) | [#94](https://github.com/spinnyballs/Tessera/pull/94) | BE-01..25 |
| Frontend code | [frontend-code.md](frontend-code.md) | [#93](https://github.com/spinnyballs/Tessera/pull/93) | FE-01..22 |
| UX, interaction design and accessibility | [ux-accessibility.md](ux-accessibility.md) | [#95](https://github.com/spinnyballs/Tessera/pull/95) | UX-01..27 |
| Simulation and EDA correctness | [simulation-eda.md](simulation-eda.md) | [#96](https://github.com/spinnyballs/Tessera/pull/96) | SIM-01..16 |
| Golden-reference circuits (hand vs ngspice vs board) | [golden-circuits.md](golden-circuits.md) | [#98](https://github.com/spinnyballs/Tessera/pull/98) | G-1..11 |
| New user and red team | [new-user-redteam.md](new-user-redteam.md) | [#97](https://github.com/spinnyballs/Tessera/pull/97) | RT-01..29 |
| Build, release and docs | [build-release-docs.md](build-release-docs.md) | [#91](https://github.com/spinnyballs/Tessera/pull/91) | OPS-01..24 |

The links to the lens reports resolve once PRs 91 to 98 are merged.

Added 2026-12-13, after this report: [ripple-stress.md](ripple-stress.md) (findings RS-1..14) extends the
golden benchmark with switching-ripple circuits, reproducers for the dual-fan 12 V ripple readings and a
stress layer. Its findings are not merged into the ranking below.

## Contents

1. [Executive summary](#1-executive-summary)
2. [Scorecard](#2-scorecard)
3. [Cross-cutting findings](#3-cross-cutting-findings-found-by-more-than-one-lens)
4. [All combined findings, ranked](#4-all-combined-findings-ranked-by-severity)
5. [What this means for the board design](#5-what-this-means-for-the-board-design)
6. [Phased roadmap](#6-phased-roadmap)
7. [Quick wins](#7-quick-wins-each-under-a-day)
8. [What is already at industry level](#8-what-is-already-at-or-near-industry-level)
9. [Decisions for Roshan](#9-decisions-for-roshan)
10. [Proposed GitHub issues](#10-proposed-github-issues-not-filed)
11. [Method and limits](#11-method-and-limits)
12. [Appendix: every source finding](#appendix-every-source-finding-mapped-to-its-combined-item)

---

## 1. Executive summary

**Overall maturity: about 2.4 / 5 against industry tools** (1 = ad hoc, 3 = solid hobby or early
startup, 5 = what a test-equipment or EDA vendor ships: KiCad/Altium for design, Spectre/LTspice for
simulation, NI TestStand or Keysight PathWave for bench control). The six lenses that gave a score
landed within 0.4 of each other (2.3 to 2.7), which suggests the number is fair.

Studio is **uneven, not uniformly immature**. It is at 3.5 to 4 in a few places that most projects at
this stage don't have at all: a blocking, self-explaining pre-energize gate; a sandboxed ngspice
runner; a localhost guard against browser attacks; real simulators in CI with an installed-app smoke
test; captured-fixture frontend tests; and a split/evaluate/recombine method whose cuts are clean to
0.02 % (G "what held up"). Its unique value, predicting what a programmable matrix does to a circuit
before it is built, is real: nothing in a KiCad + LTspice + Analog Discovery toolchain does it (RT §4).

It is at 1 to 2 in three groups, and those decide what to do next:

1. **The E-STOP is not yet a safety function.** Three lenses found, and probed, that loading a preset,
   clearing the board, placing a design or loading a Sub-CCT silently clears a latched E-STOP, after
   which Energize succeeds (X-01). The E-STOP also waits behind the same lock as normal edits; a
   20 k-part place froze the daemon, E-STOP included, for about 70 s (X-02). The hotkey Shift+Esc is
   Chrome's and Edge's Task Manager shortcut, so on Windows it may never reach Studio (X-03). Nothing
   puts the board in a safe state if the daemon dies or the USB link drops (X-04). None of this hurts
   the twin today; all of it must be fixed before Phase 1 drives a relay.
2. **Studio can say PASS when it should not.** A measurement that fails on the board shows `N/A` and
   does not fail the verdict (X-07). ERC checks guessed currents, so a 100 Ω load or a 1 A converter
   load routed through CH446Q signal switches passes (X-06), and the CH446Q limit in the model is
   25 mA where the datasheet absolute maximum is 15 mA (X-05). A third AWG source is wired ideally
   with no warning (X-08). `4k7` is 4,700 Ω in the build sheet but 4,000 Ω in every simulation (X-10).
3. **The board-accuracy story has a known hole.** Project tiles make feedback loops accurate
   (INA gain and CMRR exact; with them off the INA oscillates at a gain of 361). But low-impedance
   parts *outside* loops lose 4 to 85 % through switch resistance: inverting gain −11.5 %, 1 k RC −11 %,
   RLC Q 10 → 1.6, CE-stage gain −70 % (X-09). The single 65 Ω `R_on` is the datasheet 25 °C
   maximum, so every board number is one corner of a spread Studio does not show.

The rest is the expected backlog of a tool that grew one feature at a time: no structured logging or
durable state (X-17), an untyped API with blocking long jobs (X-21, X-24), no lint or coverage gates
(X-19), no releases (X-31), and accessibility at 1 to 2 (X-22, X-23).

**Verdicts.** Ready to keep developing against the twin: **yes**. Ready to resume board design:
**yes, after a short Gate 0** of model fixes that change board-design inputs (§5, §6). Ready to drive
Rev-1 hardware: **no**, Gate 1 first (about 5 to 7 weeks of work, mostly small items plus a firmware
safety spec in #14). Ready for MCP agents on hardware: **no**, Gate 2 after that.

**The five things to do first:**

1. Only `POST /api/estop/clear` may clear the E-STOP latch, preset/Clear board refuse while energized,
   and a test walks every mutating endpoint in each safety state (X-01, X-12). About 1 day.
2. Check Shift+Esc on uwu-lap in Chrome, Edge and the desktop app; pick a binding no browser reserves
   (X-03). Minutes to check, under a day to fix.
3. Close the false-PASS holes: failed measurement = FAIL, CH446Q 15 mA plus a 100 mA per-chip sum,
   `4k7` read the way ngspice reads it, instrument over-subscription reported (X-05, X-07, X-08, X-10).
   About 2 to 3 days, and they should land before more board numbers are quoted.
4. Make E-STOP independent of the lock and the event loop, and write the firmware safe-state contract
   (heartbeat watchdog, USB-loss and power-on default off, hardware E-stop) into #14 before the
   schematic in #13 is drawn (X-02, X-04, X-13).
5. Extend the loop-local rule to summing-node resistors, bypass caps and series L-C, add a
   path-impedance warning, and add typ/max/hot switch corners so board numbers become ranges (X-09).

---

## 2. Scorecard

### 2.1 By lens

| Lens | Overall | Strongest sub-area | Weakest sub-area |
|---|:-:|---|---|
| Safety and hardware readiness | 2.4 | Pre-energize ERC gate 4, undo/interlock 4 | Fail-safe on crash 1, agent interface 1 |
| Backend and API | 2.4 | Tests and coverage 4 | Logging and observability 1 |
| Frontend code | 2.4 | Type safety, error handling, tests 3 | Lint and formatting 1 |
| UX and accessibility | 2.3 | Safety interaction 4, error recovery 4 | Screen reader 1, keyboard 1.5 |
| Simulation and EDA | 2.4 | ERC, import, verification, split/recombine 3 | Corners, Monte Carlo, temperature 1 |
| Golden circuits | n/a (benchmark) | ngspice matches hand calc on 14 of 16 circuits; loops on project tiles exact | Low-impedance parts outside loops −4 to −85 % |
| New user and red team | n/a (journey) | Install in 21 s, sandbox and Cancel held up | First ±12 V op-amp circuit does not route |
| Build, release and docs | 2.7 | User docs 4, CI 3.5 | Releases and versioning 1, supply chain 1.5 |

Lens overalls are the lens's own figure, or the mean of its sub-area scores where it gave none
(backend, simulation, safety).

### 2.2 By capability (all lenses combined)

Scale: 1 = ad hoc, 2 = works on the happy path, 3 = defined and consistent, 4 = enforced and
measured, 5 = industry-grade. "Industry reference" is what a 5 looks like.

| Capability | Score | Industry reference | Evidence |
|---|:-:|---|---|
| Pre-energize protection (ERC, OCP, inrush, interlocks) | **3** | KiCad/Altium ERC + bench supply protection | Broad and blocking (SAFE 4, UX 4) but fed guessed values (SIM-03, SAFE-18, G-2) |
| Emergency stop and fail-safe | **1.5** | ISO 13850 / IEC 60204-1 E-stop; MCU watchdog | X-01..X-04 |
| Simulation method (split, replay, recombine) | **3** | Spectre/ADE hierarchical sign-off | Cuts clean to 0.02 % (golden); verdict holes (SIM-04, RT-07) |
| Simulation confidence (corners, numerics, specs) | **1.5** | Spectre corners/MC, `errpreset`, ADE spec sheets | SIM-05..09 |
| Board-accuracy prediction | **2.5** | Characterised switch-matrix cards (Keithley, NI) | Exact in loops, −4..−85 % outside (G-4); single corner (SIM-05) |
| Import and pipeline robustness | **3** | LTspice/KiCad import | SIM-11..15, RT-04..10 |
| API contract and HAL architecture | **2** | OpenAPI 3.1 contract-first; OpenHTF plugs, PyVISA | BE-07..10, BE-15 |
| Concurrency and state consistency | **2.5** | Revisioned state, copy-on-write job inputs | BE-03, RT-11..13, SAFE-06 |
| Observability and persistence | **1.5** | Structured logs, request IDs, autosave, safety log | BE-11..13, SAFE-10 |
| Local security | **3** | Jupyter-style per-launch token, Host/Origin guard | Guard good; token optional (BE-04, SAFE-12) |
| Hardware readiness (HAL, power state machine) | **2** | IVI drivers, SCPI status model, defined safe states | SAFE-04/05/08, BE-15 |
| Agent readiness | **1.5** | OWASP LLM06, MCP tool annotations, dry-run, jobs API | SAFE-12/13/15, BE-09 |
| Frontend engineering | **2.4** | Lint, error boundaries, generated client, store | FE lens |
| UX workflows and information architecture | **2.5** | Altium/KiCad project model, PathWave plots | UX lens |
| Accessibility | **1.5** | WCAG 2.2 AA | UX-02..07, 15..19 |
| Tests and CI | **3.5** | Test pyramid, coverage gates, platform matrix | OPS 3.5, BE 4, FE 3; no E2E, no Windows unit tests |
| Build reproducibility and supply chain | **2** | SLSA L1+, lockfiles, pinned actions, Dependabot | OPS-05..08 |
| Release and distribution | **1** | Tags, changelog, signed installers, updater | OPS-01..03, OPS-12 |
| Documentation | **3.5** | Docs-as-code with link checks | User guide 4, developer docs 2.5 |
| **Overall** | **≈ 2.4** | | |

### 2.3 Finding counts

173 findings across the eight lenses, merged into 33 combined items (X-01..X-33).

| Lens severity | Count | Combined items at that severity |
|---|:-:|:-:|
| Critical | 4 | 4 |
| High | 42 | 19 |
| Medium | 74 | 8 |
| Low | 53 | 2 |

Severity was normalised when merging (§4 says how), so a combined item takes the highest severity any
lens gave one of its parts, adjusted for the phase it blocks.

---

## 3. Cross-cutting findings (found by more than one lens)

These are the strongest findings: separate threads with different methods reached them on their own.

| Combined item | What was found | Lenses that found it | Source IDs | Agreement |
|---|---|---|---|---|
| **X-01** E-STOP latch cleared by ordinary actions | Preset load, Clear board, place design and load Sub-CCT set `_estop_latched = False`; Energize then succeeds | Safety, Backend, Red team | SAFE-01, BE-01, RT-01 | All three reproduced it with a probe, at the same four lines of `simulated.py` (~669, ~1195, ~1667, ~1799) |
| **X-02** E-STOP behind the edit lock and the event loop | `estop()` takes `_state_lock`; holders await un-timed WS sends; `place` runs synchronously on the loop (68.6 s health latency on a 20 k-part deck); UI E-STOP is a plain `fetch` with no timeout competing with long sim requests | Safety, Backend, Red team, Frontend | SAFE-02, BE-02, RT-03, FE-03 | Safety measured 3-7 ms on today's board; red team measured 70 s on a big import. Both are right: the delay is bounded only by the slowest lock holder |
| **X-12** Preset and Clear board silently de-energize | Every other board edit refuses with 409 while energized; these two power down and carry on | Safety, Backend, Red team | SAFE-03, BE-16, RT-02 | Same fix proposed by all: refuse with `INTERLOCK_ENERGIZED` |
| **X-16** No authentication by default | Any local process can `POST /api/energize`; the optional token is compiled into the JS bundle | Safety, Backend, Frontend | SAFE-12, BE-04, FE-15 | All three recommend a per-launch token from the launcher and the desktop shell |
| **X-17** Nothing durable | No logging (500s vanish), events in a 250-entry memory deque, board/design/history lost on restart, Save is a browser download | Backend, Safety, Red team, UX | BE-11, BE-12, BE-13, SAFE-10, RT-13, UX-21 | Red team showed the UI does not even notice a restart |
| **X-15** No state revision | Energize not bound to what was checked; second tab shows a stale design; re-import or partition during Evaluate; REST and WS snapshots can arrive out of order | Safety, Backend, Red team, Frontend | SAFE-06, BE-03, RT-11, RT-12, FE-10, BE-23 | One monotonically increasing revision on board and design state fixes all of them |
| **X-06** ERC trusts declared, not simulated, currents | Imported nets get `est_current_ma = 1.0`; a 100 Ω load through the matrix and a 1 A buck load through CH446Q both pass ERC | Simulation, Golden, Safety, Backend | SIM-03, G-2, SAFE-18, BE-05 | Simulation and golden lenses built different circuits and hit the same gap |
| **X-07** Missing measurement does not fail the verdict | `N/A` ranks below PASS; multi-analysis decks lose `.meas`; recombine drops `i()` measurements | Simulation, Red team, Golden | SIM-04, RT-06, RT-07, G-6, G-11 | Same code path (`subcct_eval.py` ~526-565) |
| **X-09** Switch resistance accuracy | Single 65 Ω corner (the 25 °C max); low-impedance parts outside loops lose 4-85 %; INA +3.2 % is really about +2.2 to +3.9 % | Simulation, Golden | SIM-05, SIM-06, G-4, SIM-16 | Golden attribution runs show switch R causes almost all of the error; pin and bus C add 1-2 % |
| **X-25** Simulator not pinned, numbers not locked | CI uses apt ngspice 42, the desktop app ships 47; board-level numbers live in docs, not tests | Simulation, Build, Golden | SIM-10, OPS-06, G "next steps" | Golden suite (PR 98) is the start of the fix |
| **X-19** No lint, static analysis or coverage gates | No ESLint/Prettier/ruff/mypy/clippy, no coverage, no Dependabot | Frontend, Build, Backend | FE-01, FE-13, OPS-08, OPS-09, OPS-10, BE-25 | Ad hoc ESLint already found 17 hook and 20 a11y problems |
| **X-26** No browser end-to-end tests | All UI tests run in jsdom with a fake daemon | Frontend, Build, Red team | FE-14, OPS-11 | All propose turning the user-guide recording script into Playwright tests |
| **X-24** Untyped, drifting contract | 2 of 55 routes typed; hand-written TS types; `sim_job` sent but missing from `WSMessage` | Backend, Frontend | BE-07, BE-23, FE-09 | Both found the same `sim_job` drift independently |
| **X-04** Stale or ambiguous live state in the UI | Status pill keeps ENERGIZED/SAFE when the link drops; "rails live" is a small pill only; E-STOP announced politely | Safety, UX, Red team | SAFE-09, UX-14, UX-15, RT-13 | |
| **X-33** Small web hardening | No CSP (web and Tauri `csp: null`); CORS omits PUT | Frontend, Build, Backend, Red team | FE-21, OPS-14, BE-18, RT-29 | |
| **X-32** Docs leak a personal path | User guide names the author's own Windows folder; the PDF build contains a local Windows path | Red team, Build | RT-27, OPS-21 | |

Where lenses **disagreed**, the combined view is:

- *Pre-energize gate: 4 (safety, UX) vs 3 (simulation).* Both are right. The gate is broad, blocking
  and well explained, but its inputs are guessed (X-06). Combined score 3 until ERC sees simulated
  currents.
- *1 GV rail setting: "held up" (red team) vs Medium (backend BE-05).* Fine in simulation because ERC
  blocks Energize; not fine once a hardware backend receives the setpoint first. Fix before
  `HybridBackend`.
- *E-STOP across tabs: works (red team) vs hotkey at risk (UX-01).* The red team tested headless
  Chrome on Linux, which has no Task Manager; UX-01 is about Windows Chrome/Edge/WebView2. Still
  unverified: needs a 5-minute check on uwu-lap.
- *Tests: 4 (backend) vs 3 (frontend, build).* The backend is well covered (94 % on `simulated.py`),
  the frontend is at 55 % with `InstrumentRack` at 0 %, and no lens found a test for the safety
  invariants (SAFE-21).
- *Effort scales differ* between lenses (S is "< 2 h" in one and "< 1 day" in others). This report
  uses S ≤ 1 day, M 1-5 days, L > 1 week.

---

## 4. All combined findings, ranked by severity

**Severity** (normalised): **Critical** = could leave hardware powered in an unsafe state, or defeat a
safety function. **High** = gives a wrong answer that looks right, blocks a core task, or blocks the
next phase. **Medium** = a real gap against standard practice that costs time later. **Low** = hygiene.

**Gate** = the latest point it must be fixed by: **G0** before resuming board design (it changes a
board-design input or a number decisions rest on), **G1** before Phase 1 hardware, **G2** before
Phase 2 MCP agents, **G3** toward industry level / before other people use Studio.

**Effort**: S ≤ 1 day, M 1-5 days, L > 1 week (lens estimates, normalised; agent PRs have been landing
faster than these human-day figures).

| # | Sev | Gate | Combined finding | Source IDs | Fix in one line | Effort |
|---|---|---|---|---|---|---|
| X-01 | Critical | G1 (do now) | **E-STOP latch is cleared by ordinary actions**; reset is one click with no reason; the reason field is unbounded free text | SAFE-01, BE-01, RT-01, SAFE-11, SAFE-20 | Only `clear_estop` clears the latch; edits keep it latched; reset needs a short acknowledgement; reason becomes an enum + bounded note; one test per path | S |
| X-02 | Critical | G1 | **E-STOP is not independent of normal work.** It waits for `_state_lock`; lock holders await WS sends; `place` blocks the event loop (~70 s on 20 k parts); the UI sends E-STOP as a plain `fetch` with no timeout; a render error blanks the whole UI including E-STOP; one global busy flag | SAFE-02, BE-02, RT-03, FE-03, FE-02, FE-04 | Set a kill flag and call `kill_power()` before any lock; never await I/O under the lock; place/route in `to_thread`; size cap on import; E-STOP over WS and HTTP with a timeout; root error boundary that keeps E-STOP; per-operation busy state | M |
| X-03 | Critical (unverified) | G1 (check now) | **E-STOP hotkey Shift+Esc is the Chrome/Edge Task Manager shortcut** and a WebView2 browser accelerator, so it may never reach Studio on Windows | UX-01 | Verify on uwu-lap; choose an unreserved binding plus a second one; disable browser accelerators in Tauri or register a native shortcut; hotkey self-test at start; physical button in P1 | S |
| X-04 | Critical (for P1) | G1 | **No fail-safe when the daemon, link or UI fails, and live state is easy to miss.** No heartbeat, watchdog or shutdown hook; UI shows the last state as live after disconnect and does not notice a restart; "rails live" is only a small pill; E-STOP and refusals are announced politely | SAFE-07, SAFE-09, UX-14, UX-15 | Firmware requirements in #14 (heartbeat watchdog ~250 ms, USB-loss and brown-out safe state, power-on default off, hardware E-stop input to eFuse enables); daemon lifespan hook calls `kill_power()`; STALE styling on disconnect; app-wide RAILS LIVE frame; `role="alert"` for E-STOP | M + firmware spec |
| X-05 | High | G0 | **CH446Q current limit is above the datasheet absolute maximum** (25 mA vs 15 mA per switch); the 100 mA per-chip total is never checked | SIM-02 | Hard limit 15 mA, design limit ~10 mA, per-chip sum check (CH446Q 100 mA; ADG1414 67 mA at 25 °C, 46 mA at 85 °C); fix ADR-001 table | S |
| X-06 | High | G0 | **ERC checks declared or guessed currents, not simulated ones.** A 100 Ω load via the matrix and a 1 A converter load via CH446Q both pass; rail limits only checked at Energize; fuzzer SOA limit is a request field | SIM-03, G-2, SAFE-18, BE-05, SAFE-16 | After any run, re-check switch/pin/contact rules against simulated peak current and voltage and block Energize on overstress; class >50 mA nets as power; validate setpoints at request time; limits from config, request may only narrow | M |
| X-07 | High | G0 | **A missing measurement does not fail the verdict.** Board `N/A` ranks below PASS; ngspice measures only the last analysis in `.ac`+`.tran` decks and the design still PASSes; failed `.meas` give no reason; recombine drops `i()` measurements; `PP v(a,b)` fails silently | SIM-04, RT-06, RT-07, RT-08, G-6, G-11 | Failed-on-board = FAIL; separate "N/A by design" from "N/A failed"; run one analysis per ngspice pass or warn; surface ngspice's message; rewrite `i(L1)` to `i(l.x_s1.l1)`; flag differential `.meas` at import | S-M |
| X-08 | High | G0 | **Studio silently idealises parts of the circuit.** A third AWG source on a 2-AWG board is wired ideally with a PASS; blank parts are simulated but not wired and no verdict says so; per-Sub-CCT rows hide compounded error (S3 PASS while the output is −8.1 %) | G-1, G-3, G-5 | Count instrument channels per kind and raise a partition issue; copy `sim_links` into evaluation notes and tag affected rows "partly simulated"; lead with the recombined verdict and relabel per-Sub-CCT rows | S-M |
| X-09 | High | G0 (rule, warning), G3 (MC) | **Switch resistance accuracy.** One 65 Ω corner (25 °C max; typ 45, hot 80); no leakage, crosstalk, charge injection or `R_on(V)`; low-impedance parts outside loops lose 4-85 %; results don't say which model values they used | SIM-05, SIM-06, G-4, SIM-16 | Loop-local rule for summing-node R, bypass caps and series L-C; warning when path R > ~1 % of series impedance; typ/max/hot corners and an `R_on` mismatch MC; min/typ/max in the Δ audit; model provenance block in reports | M (L with MC) |
| X-10 | High | G0 | **`4k7` is 4,700 Ω in the IR and build sheet but 4,000 Ω in ngspice**; a unit test asserts the IR behaviour | SIM-01 | Rewrite to `4.7k` in every generated deck and warn at import, or match ngspice; test IR vs ngspice `.op` values | S |
| X-11 | High | G0 (HV taps), G3 | **A newcomer's first circuit fails.** A ±12 V op-amp filter does not route (OUT lands on a pin with no HV tap) and the banner wrongly blames lane exhaustion; parts map to tiles only by subckt-name substring, with no UI override; the placer trips its own `FORCE_SENSE_SHARED` warning; a bias network is called a "feedback loop" | RT-04, RT-05, RT-14, G-9 | HV-aware placement (or promote only nets that swing past ±6 V); show `failed_nets` reasons; "use tile…" column with pin preview; prefer `PT-G4` for grounded passives; reword the grouping message; add a ±12 V Sallen-Key E2E test | M |
| X-12 | High | G1 (do now) | **Interlock policy is inconsistent.** Preset load and Clear board silently de-energize instead of refusing; an Energize refusal is HTTP 200 | SAFE-03, BE-16, RT-02, RT-16 | Refuse with 409 `INTERLOCK_ENERGIZED` (UI already offers "De-energize and retry"); Energize refusal returns 409 with the structured error | S |
| X-13 | High | G1 | **No power state machine.** Safety state is a bool plus flags over two layers; no FAULT state, trips not latched; the latch exists only in Studio, not in the twin; E-STOP covers bay rails only; no power sequencing; edits during a latch not shown at the next Energize | SAFE-04, SAFE-05, SAFE-17, SAFE-19, SAFE-14 | One enum in the twin (`SAFE_OFF → ARMED(rev) → ENERGIZING → LIVE → FAULT_LATCHED / ESTOP_LATCHED`) with a transition table and one owner; E-STOP = rails off, fabric tri-stated, instrument outputs off, jobs aborted; sequence plan in the energize result; show edits since the trip | M |
| X-14 | High | G1 | **The hardware abstraction is shaped like the UI.** `BenchBackend` mirrors ~45 buttons with untyped dicts; no `kill_power`, `self_test`, readback, fault events or capabilities; telemetry is `v_meas = v_set`; process-global calibration/stacking; 1,940-line `SimulatedBackend`; no fault-injection or concurrency tests | SAFE-08, BE-15, BE-14, SAFE-21 | Before `HybridBackend`: extend the contract (`kill_power`, `self_test`, `readback`, `faults`, limits, `sync_from_hardware`), add a fault-injecting simulated backend and `test_safety_invariants.py`; later split into typed HAL protocols + Studio service with `GET /api/capabilities` | M (contract), L (split) |
| X-15 | High | G1 | **No state revision, so clients and jobs race.** Energize isn't bound to the config the user reviewed; a second tab shows a stale design; re-import or partition during Evaluate is allowed; REST and WS snapshots can apply out of order; profile switch keeps a stale evaluation; WS has no sequence numbers | SAFE-06, BE-03, RT-11, RT-12, RT-15, RT-26, FE-10, BE-23 | `config_rev` on board and design state; Energize takes `expected_rev`; `design_changed` WS push; one `applySnapshot()` that drops older revisions; refuse design edits while a design sim runs (or snapshot job inputs) | M |
| X-16 | High (for P1/P2) | G1 token, G2 scopes | **No authentication by default and no per-caller limits.** Token optional, never set by the launchers, compiled into the bundle and sent in a WS query string; no read-only role or energize scope | SAFE-12, BE-04, FE-15, SAFE-13 | Per-launch token from launcher and Tauri, injected at runtime; mandatory outside SIMULATED; scoped tokens (`observe`, `edit`, `energize`, `instrument`) and a per-session policy file; agents never get `clear_estop` | M |
| X-17 | High | G1 (logs), G2 | **Nothing is durable.** No `logging` anywhere, 500s vanish; events are a 250-entry memory deque with no actor; board, design and undo history are memory-only; daemon restart loses everything and the UI doesn't notice; Save is a browser download with no autosave or unsaved-changes guard | BE-11, BE-12, BE-13, SAFE-10, RT-13, UX-21 | Structured logging with request IDs; append-only JSONL safety log with actor and `config_rev`; atomic autosave of board + design with restore on start; boot id in `/api/health`; native Save/Save As in Tauri and a dirty guard | M |
| X-18 | High | G1 | **Builds are not reproducible and Windows is untested.** Python deps unlocked; runner images, Rust, apt tools float; tests run on Python 3.11 and ngspice 42, the app ships 3.12 and ngspice 47; actions pinned by tag with no `permissions:`; unit tests never run on Windows | OPS-04, OPS-05, OPS-06, OPS-07 | `uv lock` (hash-pinned) used by CI, PyInstaller and the launcher; pinned runner images and `rust-toolchain.toml`; one ngspice version everywhere; SHA-pinned actions, `permissions: contents: read`; Windows legs for backend and web tests | M |
| X-19 | High | G1 | **No lint, static analysis, coverage gates or dependency monitoring.** No ESLint/Prettier/ruff/mypy/clippy (ad hoc ESLint: 17 hook + 20 a11y issues); frontend coverage 55 % with `InstrumentRack` 0 %; silent `catch`es and one unhandled promise; no Dependabot or scheduled audit; majors drifting | FE-01, FE-13, FE-16, FE-18, FE-20, OPS-08, OPS-09, OPS-10, BE-25 | ESLint (typescript-eslint, react-hooks, jsx-a11y) + Prettier; ruff + `cargo clippy`; coverage with thresholds at today's numbers; Dependabot for npm, pip, cargo, actions; weekly `pip-audit`/`npm audit`/`cargo audit` | M |
| X-20 | High (FE-05) | G1 (FE-05), G3 | **Frontend state and render architecture.** Unsaved rail edits are wiped by any WS snapshot; every snapshot re-renders the floorplan with ~214 layout reads; all state in one 771-line `App.tsx`, two 1,000+ line components; project open = 50-150 sequential REST calls; untrusted files cast, not validated; index keys; one 514 kB chunk | FE-05, FE-06, FE-07, FE-08, FE-11, FE-12, FE-17, FE-19, FE-22 | Keep only dirty drafts; pin coordinates from geometry + `memo`; WS-fed store, mutations in hooks; split by feature folder; atomic `POST /api/project`; Zod schemas per file format; lazy views and a size budget | S (FE-05), L (rest) |
| X-21 | High (for P2) | G2 | **The API is not ready for agents.** No dry-run; evaluate/recombine/deck runs hold one HTTP request for up to 30 min; scope, fuzzer and logic analyzer queue instead of refusing; place and split have no progress, cancel or size cap; no idempotency keys | SAFE-15, BE-09, BE-17, RT-24 | `?dry_run=true` on energize/rails/nets returning ERC + power-up + `config_rev`; 202 + `/api/jobs/{id}` with cancel; one busy policy; jobs for place/split; idempotency keys on mutations | M |
| X-22 | High | G3 | **Keyboard and screen-reader access.** Placing tiles and selecting bays is mouse-only; ~250 Tabs to Energize; no skip links or shortcut list; pins named "1 —"; unlabeled rail inputs; tabs without panels; import dialog doesn't trap focus | UX-02, UX-07, UX-10, UX-16, UX-17, UX-19, UX-22, UX-24, UX-27 | Buttons for tiles and bays in a roving-tabindex grid; skip links; real `aria-label`s; `<label>`s; APG tabs; one `Modal` primitive; shortcut sheet and Ctrl+K palette | M |
| X-23 | High | G3 (contrast now) | **The board is hard to read.** No zoom, pan, fit or minimap; wires drawn over pin labels; secondary text 3.5:1 contrast; 572 text runs under 11 px; 235 of 270 buttons under 24 px; ~150 px board at 200 % zoom; dark theme only, no forced-colors | UX-03, UX-04, UX-05, UX-06, UX-18, UX-20, UX-23 | Zoomable viewport with Fit and minimap, fit to occupied bays on load; wires under labels, dim unselected nets; `panel-500` → ~#7f8378; 12/13/15 px type scale and UI scale; 24 px targets; axe in CI; light and forced-colors palettes | M |
| X-24 | Medium | G2 | **The API contract is implicit.** 2 of 55 routes typed; no `/api/v1`, stale `version="0.7.0"`; error codes from 23 regexes over message text; 422s use a second error shape; `extra` fields ignored, unbounded strings; malformed workspace → 500; WS protocol undocumented; app built at import time | BE-06, BE-07, BE-08, BE-10, BE-22, BE-24, FE-09 | `response_model` everywhere, `/api/v1`, typed exceptions with one envelope (RFC 9457 style), `extra="forbid"` and `max_length`, generated TS client with a spec diff in CI, AsyncAPI doc for `/ws/events` | M |
| X-25 | Medium | G0 (lock numbers), G3 | **Numerical confidence is never measured.** `method=gear` moves a buck output 0.29 % (a seventh of the 2 % PASS band); one global relative band breaks near zero; no settled-window check (the old +0.14 % INA pass was a settling artefact); ngspice not pinned and board numbers not regression-locked; ripple needs a small TMAX; A4 converter run 13x slower; no metric trend tracking | SIM-07, SIM-08, SIM-09, SIM-10, G-8, G-10, OPS-24 | Accuracy-check rerun → per-measurement noise floor, "inconclusive" below it; per-`.meas` abs/rel tolerance; settled-window warning; golden Δ audit per profile in a nightly job with the `--run-slow` golden suite; TMAX warning for switching decks; look at A4 lane C | M |
| X-26 | Medium | G1 | **No browser end-to-end tests**; screenshots and the user-guide video are recorded by hand | FE-14, OPS-11 | 3-5 Playwright tests against the simulated daemon (preset → route → energize → E-STOP; import → split → evaluate; undo) on PRs touching `studio/`; reuse them to regenerate guide screenshots | M |
| X-27 | Medium | G3 | **Which design is on the bench is ambiguous.** Header says "Untitled bench" with a Sub-CCT loaded; Design tab always badged "imported"; Sub-CCT load silently replaces the board; two Energize controls; import is one long panel with implementation-language warnings; unexplained codes (`0/9D 0/9A 6/6P`, SIM-ONLY); mode strip looks like a switch; macro sheet labels pile up | UX-09, UX-11, UX-12, UX-13, UX-26, RT-21 | Project › Design › Sub-CCT breadcrumb with dirty dot; state-aware badge; confirm or toast on replace; one Energize button; 3-step import; glossary and tooltips; show only the active mode | M |
| X-28 | Medium | G3 | **Plots are pictures, not instruments.** Hover-only, no zoom, cursors, trace toggle, CSV/PNG export or text alternative; no ETA or percent for deck runs | UX-08, UX-25 | Drag-zoom, A/B cursors with Δ, legend toggles, CSV/PNG export, text summary; parse ngspice progress | M |
| X-29 | Medium | G0 (TPS5430), G3 | **Model fidelity and library.** The TPS5430 macro pulse-skips (about 7x the real ripple), so ripple/PSRR conclusions from it are about the macro; no starter model library; `.step` unsupported; LTspice/HSPICE dialects not detected | G-7, RT-25, SIM-12 | Replace or annotate the TPS5430 macro (`model_fidelity` note) before more ripple work; bundle generic and tile models; expand `.step param` server-side; detect dialect and set `ngbehavior` | M |
| X-30 | Medium | G3 | **Import robustness and messages.** Duplicate refs, single-pin nets and floating nodes not reported; line 1 silently becomes the title; empty or binary files import "successfully" and replace the design; recursive subckt → `RecursionError`; bogus second error for missing includes; wrong timeout hint; internal text in errors; KiCad XML rejected; bad profile env var → traceback; no ERC waivers | SIM-11, SIM-13, SIM-14, SIM-15, RT-09, RT-10, RT-17, RT-18, RT-19, RT-20 | Three netlist lint checks; refuse element-less or non-text uploads; warn when line 1 parses as an element; cycle detection; reword messages; accept KiCad XML; validate profile in the launcher; project-level waiver list (hardware-protecting errors stay non-waivable) | S each |
| X-31 | Medium | G3 | **No releases.** No tags, releases or changelog; four version strings (0.1.0, 0.6.0, 0.7.0, 0.11.0); installers are CI artifacts that expire 2027-03-12; unsigned, no updater; no SBOM, licence notices, `LICENSE` or `SECURITY.md`; `main` installer runs get cancelled | OPS-01, OPS-02, OPS-03, OPS-12, OPS-13, OPS-16, OPS-17, OPS-19, OPS-23 | One `VERSION` + bump script + CI check; `CHANGELOG.md`; `release.yml` on `v*` tags attaching installers + `SHA256SUMS`; tag `v0.11.0`; never cancel `main`; licence decision; signing + Tauri updater when Studio goes to others | M (L with signing) |
| X-32 | Low | G3 | **Docs and contributor knowledge.** No `AGENTS.md`/`CONTRIBUTING.md` though 60 of 109 commits are by agents; manual docs refreshes, no link check; personal path in the guide and PDF; README leads with 60 lines of specs; ADRs have no index and have grown into design logs; 6.3 MB video in git; no branch protection on this plan | OPS-15, OPS-18, OPS-20, OPS-21, OPS-22, RT-27, RT-28 | `AGENTS.md` with house rules; lychee link check; generic paths; README "what it is → install" first; `docs/adr/` with index and template; video to a release asset | S |
| X-33 | Low | G2 | **Small web and process hardening.** No CSP in the web app or Tauri; CORS omits PUT; 403 body hand-built JSON; `preexec_fn` from a worker thread; Windows reserved names accepted in uploads | FE-21, OPS-14, BE-18, RT-29, BE-19, BE-20, BE-21 | Strict CSP header + Tauri CSP; add PUT; `json.dumps`; rlimits via a shim or `prlimit`; reject reserved stems and case-insensitive duplicates | S |

---

## 5. What this means for the board design

Roshan paused board design for this audit, so these are the findings that change a board-design input
or a number ADR-003/ADR-004 rest on. All are Gate 0 or need to be in the schematic.

| # | Board-design input | Finding | What to do before #13 schematic capture |
|---|---|---|---|
| B1 | **CH446Q current budget** | X-05: model allows 25 mA per switch; datasheet abs-max is 15 mA per switch and 100 mA per chip | Re-check the 16-lane / 35-chip plan (4 chips per pin) against a 10 mA design limit per switch and the 100 mA chip total; any net that needs more is a power net on its own path |
| B2 | **Passive tile positions per analog bay** | X-09 / G-4: summing-node resistors, bypass caps, series L-C and low-R networks lose 4-85 % through the matrix and need to sit on a tile with their partner | Extending the loop-local rule will put more parts on passive/project tiles. Re-run the dual-fan and golden decks with the extended rule and check that the analog bay count and the passive tile positions (ADR-003) still fit |
| B3 | **HV tap coverage** | X-11 / RT-04: on Rev-1, HV taps are only on A0-A2 P1/P6/P7, so a ±12 V op-amp OUT pin often has none | Decide between more HV taps per analog bay, a placer that steers HV pins onto taps, or narrower HV-net promotion (only nets that swing past ±6 V); the first is a board change |
| B4 | **INA reference hop** | X-09 / SIM-05: the +3.2 % is one corner; across 45-80 Ω it is about +2.2 to +3.9 % | Keep the hardware fix (Kelvin tap or reference buffer on the tile) and state the exit criterion as "within X % at the hot corner, settled" |
| B5 | **Modular vs A4 (#70, both kept open)** | Golden: all four profiles agree within ~2 % on every circuit; G-10: one converter deck is 13x slower on A4 (lane C suspect) | Analog accuracy does not decide #70. Check the A4 lane C values before quoting converter results on that profile |
| B6 | **Safety hardware in the schematic** | X-04, X-13, X-14: the PC must not be trusted for safety (IEC 61010-1 / 61508 practice) | Put into #14 and the #13 BOM: RP2040 heartbeat watchdog to safe state, USB-loss and brown-out safe state, power-on default all off, hardware E-stop input that reaches the eFuse enables without the MCU's software path, physical mushroom button, a "rails live" LED, rail readback and a fabric self-test path |
| B7 | **Power sequencing** | SAFE-19: all rails switch in one step today | Decide whether eFuse enables are per rail and sequenced (negative/positive per bay, fabric before signals); this affects the enable topology in the schematic |
| B8 | **Converter numbers** | X-29 / G-7: the TPS5430 macro pulse-skips (~7x ripple) | Treat existing ripple/PSRR numbers (dual-fan v5/v12, #66) as macro behaviour until the model is replaced; board-vs-whole deltas stay valid |

---

## 6. Phased roadmap

Effort is the sum of the lens estimates for the listed items, normalised to person-days. AI-agent
PRs in this repo have been landing faster than that, so read these as relative sizes.

### Gate 0: before resuming board design (about 1.5 to 2.5 weeks; minimum set about 4 days)

Fixes that change what Studio tells you about a circuit, so board decisions are made on honest numbers.

| Item | Work | Effort |
|---|---|---|
| X-05 | CH446Q 15 mA hard / ~10 mA design limit, per-chip totals, ADR-001 table | S |
| X-07 | Failed-on-board = FAIL; multi-analysis warning or split runs; ngspice `.meas` reasons; `i()` rewrite in recombine | S-M |
| X-08 | Instrument channel count per kind; "partly simulated" tags; recombined verdict first | S-M |
| X-10 | `4k7` handled like ngspice | S |
| X-09 (part) | Extended loop-local rule + path-impedance warning; typ/max/hot switch corners; restate ADR-004 numbers as ranges | M |
| X-06 | Simulation-backed ERC (simulated peak I/V re-checked against switch, pin and contact ratings) | M |
| X-11 (part) | Decide the HV tap question (B3) | S (decision) |
| X-25 (part) | Golden suite `--run-slow` nightly; pin one ngspice version; settled-window warning | S-M |
| X-29 (part) | Annotate or replace the TPS5430 macro | S-M |

*Minimum before the next board decision:* X-05, X-07 (FAIL rule), X-08 (instrument count), X-10, and
the X-09 path-impedance warning. About 4 days.

### Gate 1: before Phase 1 hardware (about 5 to 7 weeks of software, plus the firmware spec)

| Item | Work | Effort |
|---|---|---|
| X-01, X-12 | Latch and interlock semantics, 409 refusals, invariant tests | S (do this week) |
| X-03 | Verify and replace the E-STOP hotkey; self-test | S (check now) |
| X-02 | Lock-free E-STOP, no I/O under the lock, place/route off the event loop, import size cap, E-STOP over WS + HTTP, error boundary, per-op busy | M |
| X-04 | Firmware safe-state requirements in #14; lifespan `kill_power()`; STALE UI; RAILS LIVE frame; assertive alerts | M + spec |
| X-13 | Power state machine in the twin, E-STOP scope, sequencing plan | M |
| X-14 | Extended `BenchBackend` contract, fault-injecting backend, safety-invariant tests | M |
| X-15 | `config_rev` on board and design; `expected_rev` on Energize; ordered snapshots; design lock during sims | M |
| X-16 (part) | Per-launch token, mandatory outside SIMULATED | M |
| X-17 (part) | Structured logging, request IDs, append-only safety log, autosave + boot id | M |
| X-18 | Locked Python deps, pinned toolchains and ngspice, Windows test legs, SHA-pinned actions | M |
| X-19 | Lint/format/type/coverage gates, Dependabot, scheduled audits | M |
| X-20 (part) | FE-05 rail drafts survive snapshots | S |
| X-26 | 3-5 Playwright E2E tests in CI | M |

### Gate 2: before Phase 2 MCP agents (about 2 to 3 weeks)

| Item | Work | Effort |
|---|---|---|
| X-16 (rest) | Scoped tokens and per-session policy file | M |
| X-21 | Dry-run endpoints, `/api/jobs`, one busy policy, idempotency keys | M |
| X-24 | `/api/v1`, typed responses, one error envelope, generated client, AsyncAPI | M |
| X-17 (rest) | Actor on every event; attempt ledger for the MCP server (#18) | S-M |
| X-33 | CSP, CORS, small hardening | S |

Recommended MCP shape (safety and backend lenses agree): a thin client of the typed v1 API; observe
tools marked `readOnlyHint`; edit tools run on the twin by default; a separate Energize tool that needs
a passing dry-run for the same `config_rev` and, for the first hardware sessions, a human approval
click in Studio.

### Gate 3: toward industry level, and before other people use Studio (about 2 to 3 months, can run alongside Phase 1)

| Theme | Items | Effort |
|---|---|---|
| Accessibility and readability | X-22, X-23 (contrast fix can go now) | M + M |
| Workflow clarity | X-27, X-11 (part→tile mapping, honest routing banner) | M + M |
| Instrument-grade plots | X-28 | M |
| Simulation depth | X-09 Monte Carlo and leakage, X-25 accuracy presets and per-`.meas` tolerances, X-29 model library and `.step` | L |
| Import polish | X-30 | S each |
| Frontend architecture | X-20 (store, splits, atomic project open, perf at 48/96 bays) | L |
| Release and distribution | X-31 (tags + changelog early; signing and updater when shared) | M (L) |
| Docs and contributor guide | X-32 | S |
| HAL split | X-14 (typed protocols + Studio service) | L |

---

## 7. Quick wins (each under a day)

Ordered by value. Most are a few lines; together they move several scores by a full point.

| # | Quick win | Item | Why it is worth it now |
|---|---|---|---|
| 1 | Only `clear_estop` clears the latch; test per path | X-01 | Closes the critical finding three lenses reproduced |
| 2 | Preset/Clear board refuse with 409 while energized; Energize refusal returns 409 | X-12 | One interlock rule everywhere |
| 3 | Check Shift+Esc on uwu-lap (Chrome, Edge, desktop app) | X-03 | 5 minutes; decides whether the E-STOP hotkey works at all on Windows |
| 4 | Failed-on-board measurement = FAIL | X-07 | Removes the most misleading PASS |
| 5 | CH446Q limit 15 mA + per-chip sum | X-05 | Board-design input |
| 6 | `4k7` handled like ngspice, with a test | X-10 | Build sheet and simulation agree again |
| 7 | Refuse empty or binary imports; warn when line 1 is an element | X-30 | Stops silent design loss |
| 8 | React error boundary that keeps E-STOP; keep only dirty rail drafts | X-02, X-20 | A render error can no longer hide E-STOP; typed values stop disappearing |
| 9 | `logging` with every 5xx recorded and an `ERROR` event | X-17 | The "see the event console" hint becomes true |
| 10 | `extra="forbid"`, `max_length` on free text, enum E-STOP source | X-24, X-01 | Kills a 404 KB snapshot and typo'd fields |
| 11 | ESLint + Prettier + jsx-a11y in CI; `noUnusedLocals` | X-19 | 1 → 4 on lint in a day |
| 12 | `panel-500` → ~#7f8378; wires under pin labels | X-23 | Fixes most contrast failures; routed boards readable |
| 13 | `permissions: contents: read`, SHA-pinned actions, Dependabot | X-18, X-19 | Standard supply-chain hygiene |
| 14 | One `VERSION`, `CHANGELOG.md`, `cancel-in-progress` only for PRs | X-31 | Bug reports can name a build |
| 15 | `AGENTS.md` with the house rules from project memory | X-32 | Every agent and human follows the same rules |
| 16 | CORS `PUT`, CSP header, generic paths in the user guide | X-33, X-32 | Found by two lenses each, trivial |

---

## 8. What is already at or near industry level

Every lens listed things to keep. These came up more than once:

- **Pre-energize gate**: about 45 blocking ERC rules, OCP estimate, inrush model, project-tile ID check,
  every board edit refused while live (SAFE, UX, RT).
- **Explained refusals**: the issue popup with cause, hint, show-on-board chips and Undo is clearer than
  KiCad's ERC marker list (UX, FE, BE).
- **Daemon-side undo that respects interlocks** (SAFE, BE, UX).
- **ngspice sandbox**: `.control`/`shell` refused, uploaded-files-only includes, time/size/memory caps;
  held up under red-team attack (BE, SIM, RT).
- **Localhost guard**: Host allowlist, Origin and Fetch-Metadata checks, no wildcard CORS (BE, SAFE).
- **Real simulators in CI** and an **installed-app smoke test** on Windows (OPS).
- **Captured-fixture frontend tests** with a drift check against the live backend (FE, OPS).
- **Split/evaluate/recombine**: cuts clean to 0.02 %; project tiles keep loops exact (SIM, G).
- **Calibration store design**: per board, never in projects (SIM).
- **User guide**: concept-first, real screenshots, demo video (OPS, RT).
- **Install**: clean checkout to running Studio in 21 s with clear messages about missing tools (RT).

---

## 9. Decisions for Roshan

These change behaviour or scope, so they are yours. Each has a recommendation.

| # | Decision | Options | Recommendation |
|---|---|---|---|
| D1 | Board edits while the E-STOP is latched | (a) allowed, latch stays set; (b) refused | (a): matches today's UX and lets you fix the fault; show the edits since the trip at the next Energize (SAFE-14) |
| D2 | Preset load / Clear board while energized | (a) refuse with 409; (b) allow only with an explicit `?de_energize=true` | (a): the UI already offers "De-energize and retry" |
| D3 | Δ-audit semantics (G-5) | (a) keep per-Sub-CCT verdicts first; (b) lead with the recombined verdict and relabel rows | (b): small ADR-002 amendment |
| D4 | HV tap coverage (B3) | (a) more HV taps on the board; (b) HV-aware placer; (c) narrower HV promotion | Decide before #13; (b) + (c) in software either way |
| D5 | Licence (OPS-16) | MIT/Apache-2.0 for software, CERN-OHL-S/-W for hardware | Decide before the first shared build |
| D6 | Filing the issues in §10 | File all, file Gate 0/1 only, or none | File Gate 0 and Gate 1 now |

UX-01 also needs a check on uwu-lap: press Shift+Esc with Studio focused in Chrome, Edge and the
desktop app, and see whether the E-STOP latches or the browser Task Manager opens.

---

## 10. Proposed GitHub issues (not filed)

Drafted for the must-fix items. None have been filed; they need Roshan's ok.

| # | Proposed title | Covers | Milestone |
|---|---|---|---|
| I-1 | [Studio] E-STOP latch: only explicit reset clears it; one interlock rule for every mutating endpoint | X-01, X-12 | Phase 0 |
| I-2 | [Studio] E-STOP hotkey: verify Shift+Esc on Windows and move to an unreserved binding | X-03 | Phase 0 |
| I-3 | [Studio] Lock-free E-STOP path; no I/O under `_state_lock`; place/route off the event loop | X-02 | Phase 0 |
| I-4 | [Sim] Verdicts: a failed measurement fails; multi-analysis decks; recombine `i()` rewrite | X-07 | Phase 0 |
| I-5 | [Sim] Switch ratings: CH446Q 15 mA, per-chip totals, simulation-backed ERC | X-05, X-06 | Phase 0 |
| I-6 | [Sim] Disclose idealised parts: instrument over-subscription, blank parts, compounded error | X-08 | Phase 0 |
| I-7 | [Sim] Switch corners + extended loop-local rule + path-impedance warning; restate ADR-004 as ranges | X-09 | Phase 0 |
| I-8 | [Import] `4k7` value parsing matches ngspice | X-10 | Phase 0 |
| I-9 | [P1.4] Firmware safe-state contract: heartbeat watchdog, USB loss, power-on off, hardware E-stop, sequencing | X-04, X-13, B6, B7 (add to #14) | Phase 1 |
| I-10 | [Studio] Power state machine in the twin + extended `BenchBackend` contract + fault injection | X-13, X-14 | Phase 1 |
| I-11 | [Studio] State revision (`config_rev`), design lock during sims, ordered snapshots | X-15 | Phase 1 |
| I-12 | [Studio] Logging, safety log, autosave and restart detection | X-17 | Phase 1 |
| I-13 | [CI] Locked Python deps, pinned toolchains, Windows test legs, lint and coverage gates | X-18, X-19 | Phase 1 |
| I-14 | [Studio] Per-launch token, then scoped tokens and dry-run for agents | X-16, X-21 | Phase 2 (#18) |

---

## 11. Method and limits

- Eight threads audited `main` at `4f945d4` in parallel on 2026-12-12, each from one lens, read-only.
  The red-team thread overlapped the others on purpose. The golden-circuit thread built 16 circuits with
  hand-calculated answers and a pytest suite (PR 98); the simulation thread added probe scripts (PR 96).
- This report was written from the eight lens reports only. Merging rules: findings with the same root
  cause or the same fix became one combined item; the combined severity is the highest a lens gave,
  adjusted for the phase it blocks; source IDs are kept so nothing is lost (appendix).
- Not covered by any lens: hardware schematics (none exist yet, #13), thermal hazards, P3 robot
  interlocks, a screen-reader pass with NVDA/JAWS, and behaviour on Windows (UX-01 and OPS-04 both
  depend on a check on uwu-lap).
- Scores are judgement against the named references, not certification. A formal SIL/PL target is
  probably overkill for a personal bench; the standards are used as a checklist.

---

## Appendix: every source finding, mapped to its combined item

Severity is as the lens reported it. Sorted by lens, then ID.

| ID | Lens severity | Finding | Combined item |
|---|---|---|---|
| SAFE-01 | Critical | E-STOP latch is cleared by ordinary actions | X-01 |
| SAFE-02 | High | E-STOP queues behind `_state_lock` and the event loop | X-02 |
| SAFE-03 | High | Inconsistent interlock policy for destructive edits while energized | X-12 |
| SAFE-04 | High | No explicit power state machine and no FAULT state | X-13 |
| SAFE-05 | High | The latch lives in the wrong layer | X-13 |
| SAFE-06 | High | Time-of-check / time-of-use: energize is not bound to what was checked | X-15 |
| SAFE-07 | Critical (for P1) | No fail-safe on daemon crash, hang or disconnect | X-04 |
| SAFE-08 | High | `BenchBackend` contract has no hardware-facing safety surface | X-14 |
| SAFE-09 | Medium | UI keeps showing the last state when the link drops | X-04 |
| SAFE-10 | Medium | No durable audit trail | X-17 |
| SAFE-11 | Medium | E-STOP reset is one click with no reason or acknowledgement | X-01 |
| SAFE-12 | High (for P2) | Any local process can drive the bench | X-16 |
| SAFE-13 | High (for P2) | No per-caller capabilities or allow-list | X-16 |
| SAFE-14 | Low | Edits during an E-STOP latch are not distinguished | X-13 |
| SAFE-15 | High (for P2) | No dry-run / rehearsal endpoint | X-21 |
| SAFE-16 | Medium | Safety limits supplied by the caller | X-06 |
| SAFE-17 | Medium | E-STOP scope is "bay rails" only | X-13 |
| SAFE-18 | Medium | ERC trusts declared values | X-06 |
| SAFE-19 | Medium | No power sequencing model | X-13 |
| SAFE-20 | Low | Free-text, unbounded E-STOP reason | X-01 |
| SAFE-21 | Low | No fault-injection or concurrency tests | X-14 |
| BE-01 | High | E-STOP latch is cleared implicitly | X-01 |
| BE-02 | High | E-STOP queues behind normal work | X-02 |
| BE-03 | High | Design workspace is mutated while a simulation reads it | X-15 |
| BE-04 | High (for P1) | No authentication by default | X-16 |
| BE-05 | Medium | Physical limits are checked only at Energize | X-06 |
| BE-06 | Medium | Unbounded and untyped inputs | X-24 |
| BE-07 | Medium | Response contracts are untyped | X-24 |
| BE-08 | Medium | No API versioning | X-24 |
| BE-09 | Medium | Long-running work is a blocking HTTP call | X-21 |
| BE-10 | Medium | Error codes are derived by regex over message text | X-24 |
| BE-11 | Medium | No logging at all; 500s vanish | X-17 |
| BE-12 | Medium | No traceability or audit trail | X-17 |
| BE-13 | Medium | Board state and undo history are memory-only | X-17 |
| BE-14 | Medium | Process-global state in `virtual_bench` | X-14 |
| BE-15 | Medium | The HAL is shaped like the UI | X-14 |
| BE-16 | Medium | Interlock policy is inconsistent | X-12 |
| BE-17 | Medium | Simulation queueing is inconsistent | X-21 |
| BE-18 | Low | CORS omits PUT | X-33 |
| BE-19 | Low | 403 body is hand-built JSON | X-33 |
| BE-20 | Low | `preexec_fn` from a worker thread | X-33 |
| BE-21 | Low | Windows file-name edge cases in uploads | X-33 |
| BE-22 | Low | Malformed workspace restore → 500 | X-24 |
| BE-23 | Low | WebSocket protocol is undocumented and lossy | X-15 |
| BE-24 | Low | Import-time side effects and default docs | X-24 |
| BE-25 | Low | No static analysis or dependency hygiene in CI | X-19 |
| FE-01 | High | No ESLint or Prettier (ad hoc run: 17 hook, 20 jsx-a11y issues) | X-19 |
| FE-02 | High | No React error boundary; a render error unmounts everything including E-STOP | X-02 |
| FE-03 | High | No request timeout or cancellation; E-STOP is a plain `fetch` | X-02 |
| FE-04 | Medium | Single global `busyAction` slot | X-02 |
| FE-05 | High | Unsaved rail edits wiped by every `state_snapshot` | X-20 |
| FE-06 | Medium | Every snapshot re-renders the floorplan (~214 layout reads per snapshot) | X-20 |
| FE-07 | Medium | All state in one 771-line `App.tsx`; two mutation paths | X-20 |
| FE-08 | Medium | God components (`BoardCanvas` 1,719 lines, `InstrumentRack` 1,028) | X-20 |
| FE-09 | Medium | Client/daemon contract duplicated by hand; `sim_job` missing from `WSMessage` | X-24 |
| FE-10 | Medium | Minimal WS client: fixed reconnect, no revision, older snapshot can win | X-15 |
| FE-11 | Medium | Project open = 50-150 sequential REST calls; partial bench on failure | X-20 |
| FE-12 | Medium | Untrusted files validated by hand then cast | X-20 |
| FE-13 | Medium | Coverage 55 %, no gate; `InstrumentRack` 0 % | X-19 |
| FE-14 | Medium | No browser end-to-end test | X-26 |
| FE-15 | Medium | Session token compiled into the bundle and sent in a WS query string | X-16 |
| FE-16 | Low | Stricter TS flags off (`noUncheckedIndexedAccess` 93 errors) | X-19 |
| FE-17 | Low | One 514 kB chunk, no size budget | X-20 |
| FE-18 | Low | Manual dependency hygiene; 5 packages a major behind | X-19 |
| FE-19 | Low | Array-index keys in 15 lists | X-20 |
| FE-20 | Low | Silent error swallowing; one unhandled promise | X-19 |
| FE-21 | Low | No Content-Security-Policy in `index.html` | X-33 |
| FE-22 | Low | No component catalogue or visual regression | X-20 |
| UX-01 | Critical | E-STOP hotkey Shift+Esc is the Chrome/Edge Task Manager shortcut (unverified on Windows) | X-03 |
| UX-02 | High | Tile placement and bay selection are mouse-only | X-22 |
| UX-03 | High | Floorplan has no zoom, pan, fit or overview | X-23 |
| UX-04 | High | Net wires drawn over pin labels | X-23 |
| UX-05 | High | Text contrast fails WCAG AA (3.5:1) | X-23 |
| UX-06 | High | Most text very small (572 runs under 11 px) | X-23 |
| UX-07 | High | ~250 Tab presses to reach Energize; no skip links | X-22 |
| UX-08 | High | Plots are hover-only: no zoom, cursors, export or text alternative | X-28 |
| UX-09 | High | Which design is on the bench is ambiguous ("Untitled bench") | X-27 |
| UX-10 | Medium | Import dialog focus not trapped, no accessible name | X-22 |
| UX-11 | Medium | Import step is one long panel with jargon warnings | X-27 |
| UX-12 | Medium | Jargon and codes unexplained | X-27 |
| UX-13 | Medium | Two Energize controls with different states | X-27 |
| UX-14 | Medium | "Rails live" shown only by a small pill | X-04 |
| UX-15 | Medium | Status changes announced politely; no `role="alert"` | X-04 |
| UX-16 | Medium | Pins and taps have poor accessible names | X-22 |
| UX-17 | Medium | Rail controls unlabeled; per-rail Apply, no dirty marker | X-22 |
| UX-18 | Medium | 235 of 270 buttons under 24 px | X-23 |
| UX-19 | Medium | Tabs without `tabpanel` or arrow keys | X-22 |
| UX-20 | Medium | 200 % zoom leaves a ~150 px board; header reflows | X-23 |
| UX-21 | Medium | Save is a browser download; no autosave or unsaved-changes guard | X-17 |
| UX-22 | Medium | Few shortcuts, no shortcut list or command palette | X-22 |
| UX-23 | Medium | Dark theme only, no high-contrast or forced-colors | X-23 |
| UX-24 | Low | Scrollable regions not keyboard-focusable | X-22 |
| UX-25 | Low | No ETA or percent for long runs | X-28 |
| UX-26 | Low | Macro sheet labels pile up; blocks not movable | X-27 |
| UX-27 | Low | Icon-only schematic tools with `title` tooltips | X-22 |
| SIM-01 | High | IR and ngspice read values differently | X-10 |
| SIM-02 | High | CH446Q current limit above the datasheet absolute maximum | X-05 |
| SIM-03 | High | ERC on imported designs uses guessed, not simulated, currents and voltages | X-06 |
| SIM-04 | High | A measurement that fails on the board does not fail the Sub-CCT | X-07 |
| SIM-05 | Medium | Single-corner switch model; no corners, Monte Carlo or temperature | X-09 |
| SIM-06 | Medium | Switch non-idealities missing | X-09 |
| SIM-07 | Medium | No numerical-accuracy check | X-25 |
| SIM-08 | Medium | Verdict bands are relative-only and global | X-25 |
| SIM-09 | Medium | Readings can be taken before the circuit settles | X-25 |
| SIM-10 | Medium | Board-level results are not regression-locked, and ngspice is not pinned | X-25 |
| SIM-11 | Medium | Import lint is missing basic netlist checks | X-30 |
| SIM-12 | Low | Simulator dialects are not detected | X-29 |
| SIM-13 | Low | ERC has no severity matrix or waivers | X-30 |
| SIM-14 | Low | `flatten()` recurses forever on a recursive subcircuit | X-30 |
| SIM-15 | Low | A missing include gives a second, bogus error | X-30 |
| SIM-16 | Low | Results do not say which model values they used | X-09 |
| G-1 | High | Instrument over-subscription is silent | X-08 |
| G-2 | High | A 1 A load net goes through CH446Q signal switches, and ERC passes | X-06 |
| G-3 | Medium | Blank parts are simulated but not wired, and no verdict says so | X-08 |
| G-4 | High | Low-impedance parts outside loops lose 4-85 % | X-09 |
| G-5 | Medium | The per-Sub-CCT Δ audit understates compounded error | X-08 |
| G-6 | Medium | Recombine drops `i()` measurements | X-07 |
| G-7 | Medium | The TPS5430 macro pulse-skips instead of running fixed-frequency PWM | X-29 |
| G-8 | Low | Ripple needs a small max step, and Studio reuses the design's | X-25 |
| G-9 | Low | A one-transistor CE stage does not fit Rev-1, and the message calls it a feedback loop | X-11 |
| G-10 | Low | One converter run on the A4 profile is 13x slower | X-25 |
| G-11 | Low | `.meas PP v(a,b)` fails silently in ngspice | X-07 |
| RT-01 | Critical | Place / preset / Sub-CCT load clear a latched E-STOP | X-01 |
| RT-02 | High | Preset load while energized silently de-energizes | X-12 |
| RT-03 | High | Large import freezes the daemon, E-STOP included | X-02 |
| RT-04 | High | ±12 V op-amp circuits don't route, and the hint is wrong | X-11 |
| RT-05 | High | No way to map your own part to a tile | X-11 |
| RT-06 | High | `.meas` lost in multi-analysis decks | X-07 |
| RT-07 | High | Verdict PASS with the headline numbers missing | X-07 |
| RT-08 | Medium | `.meas` failures give no reason | X-07 |
| RT-09 | Medium | First line is silently the title | X-30 |
| RT-10 | Medium | Empty or garbage files import "successfully" | X-30 |
| RT-11 | Medium | A second tab shows a stale design | X-15 |
| RT-12 | Medium | Re-import during Evaluate | X-15 |
| RT-13 | Medium | A daemon restart loses everything, and the UI does not notice | X-17 |
| RT-14 | Low | The placer causes its own ERC warning | X-11 |
| RT-15 | Low | Profile switch keeps a stale evaluation | X-15 |
| RT-16 | Low | Energize refusal is HTTP 200 | X-12 |
| RT-17 | Low | Timeout hint is wrong | X-30 |
| RT-18 | Low | Internal text leaks into errors | X-30 |
| RT-19 | Low | `TESSERA_BOARD_PROFILE=bogus` gives a Python traceback at start | X-30 |
| RT-20 | Low | KiCad XML netlists rejected | X-30 |
| RT-21 | Low | Mode strip looks like a switch; `/ws/events` label is jargon | X-27 |
| RT-24 | Medium | No progress, cancel or size cap for place and split | X-21 |
| RT-25 | Medium | `.step` is not supported, and nothing replaces it | X-29 |
| RT-26 | Low | Ctrl+Z in a second tab while energized showed no popup | X-15 |
| RT-27 | Low | User guide names the author's own folder | X-32 |
| RT-28 | Low | README leads with 60 lines of specs; tool requirements unclear | X-32 |
| RT-29 | Low | CORS `allow_methods` omits PUT | X-33 |
| OPS-01 | High | No releases: no tags or GitHub Releases; installers are CI artifacts that expire | X-31 |
| OPS-02 | High | Four unrelated version numbers, no single source of truth | X-31 |
| OPS-03 | Medium | No changelog | X-31 |
| OPS-04 | High | Unit tests never run on Windows (only a frozen-app smoke test) | X-18 |
| OPS-05 | High | Python dependencies not locked; CI and desktop build install unpinned packages | X-18 |
| OPS-06 | Medium | Toolchain drift between jobs (runner images, Python 3.11 vs 3.12, ngspice 42 vs 47, yosys) | X-18 |
| OPS-07 | Medium | Actions pinned by mutable tag; no workflow `permissions:` | X-18 |
| OPS-08 | Medium | No automated dependency or vulnerability monitoring | X-19 |
| OPS-09 | Medium | No lint, format or Python type check (Python, Rust, ESLint) | X-19 |
| OPS-10 | Medium | No coverage measurement | X-19 |
| OPS-11 | Medium | No browser-level E2E test of the real UI against the real daemon | X-26 |
| OPS-12 | Medium | Windows installer unsigned, no updater | X-31 |
| OPS-13 | Low | No SBOM, build provenance or third-party licence notices | X-31 |
| OPS-14 | Low | Tauri window has `csp: null` | X-33 |
| OPS-15 | Medium | No `AGENTS.md`/`CONTRIBUTING.md`; house rules live in project memory | X-32 |
| OPS-16 | Low | No `LICENSE` | X-31 |
| OPS-17 | Low | No `SECURITY.md` | X-31 |
| OPS-18 | Low | Branch protection unavailable on the current plan; green-before-merge is habit | X-32 |
| OPS-19 | Low | `cancel-in-progress` also cancels `main` installer runs | X-31 |
| OPS-20 | Low | Large binaries in git (6.3 MB video, ~15 MB PNGs) | X-32 |
| OPS-21 | Medium | Docs freshness relies on manual refresh PRs; no link check; PDF contains a local path | X-32 |
| OPS-22 | Low | ADRs have no index or template; ADR-003/004 have grown into design logs | X-32 |
| OPS-23 | Low | Roadmap synced by hand; phase labels double as version numbers | X-31 |
| OPS-24 | Low | FPGA and simulation run-time metrics not tracked over time | X-25 |

173 source findings, 33 combined items. Lens reports: [safety-hardware.md](safety-hardware.md), [backend-api.md](backend-api.md), [frontend-code.md](frontend-code.md), [ux-accessibility.md](ux-accessibility.md), [simulation-eda.md](simulation-eda.md), [golden-circuits.md](golden-circuits.md), [new-user-redteam.md](new-user-redteam.md), [build-release-docs.md](build-release-docs.md).
