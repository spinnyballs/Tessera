# Audit 2026-12: simulation and EDA correctness

Lens: does what Studio's twin simulates, checks and reports match what the hardware will do, and how
does the method compare with established EDA practice? Scope: `virtual-bench` (`spec.py` switch models,
`router.py`, `erc.py`, `spice_sim.py`, `spice_backannotate.py`, `calibration.py`, path stacking) and the
0.10 import pipeline (`design_ir.py`, `design_map.py`, `deck_runner.py`, `partitioner.py`,
`subcct_deck.py`, `subcct_eval.py`, `recombine.py`; ADR-002/003/004).

Read-only audit of `main` at `4f945d4` (after PR 90). No product code was changed. The probe scripts
are in [`simulation-eda-probes/`](simulation-eda-probes/) and run from a checkout with `numpy scipy
networkx` and ngspice 42 on the path.

Baseline: `pytest` in `virtual-bench` gives **171 passed, 5 skipped**; the two failures are only the
missing `iverilog`/`yosys` in the audit container (CI installs them).

## 1. Summary

The simulation core is better engineered than most hobby or lab tools: the deck runner is sandboxed,
every Sub-CCT is run ideal and on-board for an A/B delta, unit tests check against analytic answers
(INA gain, filter corners, buck set points), solver workarounds are reported instead of hidden, and the
calibration store is designed the right way (per board, never in projects). The weak points are the
step from *one number* to *a trustworthy number*:

1. **The model is a single point.** Every switch has one `R_on` (CH446Q `65 Ω`, which is the datasheet
   25 °C **maximum** at 12 V; typical is `45 Ω`, hot maximum `80 Ω`). There are no corners, no Monte
   Carlo, no temperature, no leakage, charge injection or crosstalk. Results such as the INA `+3.2 %`
   are therefore one sample of a spread the tool does not show.
2. **Some checks can pass when they should not.** A measurement that runs in the whole design but fails
   on the board is shown as `N/A` and does not affect the Sub-CCT verdict; ERC checks imported nets
   against a default `1 mA`, not the simulated current, so a 100 Ω load driven through the CH446Q
   matrix passes ERC; and the CH446Q current limit in `spec.py` (`25 mA`) is above the datasheet
   absolute maximum (`15 mA`).
3. **The parser and the simulator can disagree.** `4k7` is read as `4700 Ω` by Tessera's IR (and the
   build sheet), but ngspice simulates it as `4000 Ω`. A unit test asserts the IR behaviour.
4. **Numerical accuracy is never measured.** Changing the integration method moves a buck's output by
   `0.3 %`, a sizeable share of the `2 %` PASS band, and fixes are currently judged on differences of
   `0.1-0.3 %`.

None of this is unusual for a project at this stage, and all of it is fixable in small steps (§5).

## 2. Maturity by sub-area

Scale: 1 = ad hoc, 2 = works for the reference design, 3 = systematic but with known gaps,
4 = matches common industry practice, 5 = best in class (Spectre/ADE, Altium, KiCad 8+ level).

| Sub-area | Maturity | Why |
|---|---|---|
| Fabric / switch models (CH446Q, ADG1414, contacts, lanes) | **2** | Datasheet single values, linear `R`+`C`+`L`; no corners, leakage, `R_on(V)`, charge injection or feed-through. 24-bay lane/connector values are estimates. |
| Model calibration | **2** | Store and resolution order are well designed (`calibration.py`); no measured data yet (hardware #14/#15). Results do not say whether they used calibrated or datasheet values. |
| Numerical settings and solver robustness | **2** | Deck options are kept; recombine retries on "breakpoint in the past" and says so. No tolerance/step convergence check, no `gear` cross-check, no noise floor per measurement. |
| Verification against references | **3** | Unit tests use analytic references with sensible tolerances; ideal vs matrix A/B is built in. Board-level headline numbers (ADR-004) are not locked by a regression test; ngspice version is not pinned. |
| ERC | **3** | Broad rule set (≈45 codes: voltage, rails, back-power, contention, OD/push-pull, switch limits, force/sense). Static only (declared V/I), no single-pin or floating-net checks, no waivers or severity matrix. |
| SPICE / KiCad import robustness | **3** | Handles params, `.func`, nested subckts, includes, XSPICE, B/E/G sources, CRLF and Unicode. Dialect gaps (LTspice/HSPICE), a value-parsing divergence, duplicate refs accepted. |
| Sub-CCT split / evaluate / recombine | **3** | Sound method (cut ammeters, PWL replay, load fit, ideal vs matrix). Verdict logic has an `N/A` hole and relative-only bands. |
| Variability (corners, Monte Carlo, temperature) | **1** | None. ("Monte Carlo" in ADR-001 is routability, not electrical.) |

## 3. Findings

Severity: **High** = can report a wrong PASS or a wrong value without warning; **Medium** = reduces
confidence or hides a spread; **Low** = robustness or usability. Effort: S ≤ 1 day, M ≤ 1 week, L > 1 week.

| ID | Severity | Finding | Evidence | Reference practice | Fix | Effort |
|---|---|---|---|---|---|---|
| SIM-01 | High | **IR and ngspice read values differently.** `4k7`/`2R2` style values are parsed as `4700`/`2.2` by `spice_expr.parse_number`, but ngspice 42 reads them as `4000`/`2` (it stops at the first letter). The IR value feeds placement, the project-tile build sheet and the pre-energize part check, so the board is built with `4.7 k` while every simulation used `4 k`. | Probe `value_suffix_divergence.py`: divider sims at `2.000 V` (4 k) while the IR records `R1 = 4700`, which would give `1.754 V` (−12 %). `tests/test_design_import.py:64` asserts `parse_number("4k7") == 4700`. | A tool that imports a netlist must read values the same way as the simulator it runs (KiCad's simulator rewrites values to SPICE syntax before handing them to ngspice). | Match ngspice for decks, or keep `4k7` support but rewrite the value to `4.7k` in every deck Tessera writes and warn in the import report. Add a test that IR values equal ngspice `.op` values on a sample deck. | S |
| SIM-02 | High | **CH446Q current limit above the datasheet absolute maximum.** `CH446Q_PASS.i_max = 0.025` (25 mA, also in ADR-001 §table). The WCH datasheet gives **15 mA continuous per switch (absolute maximum)** and **100 mA total per chip**; the chip total is not checked anywhere. | `spec.py:200`; ADR-001 line 46; [CH446 datasheet](https://bitsavers.mirrorservice.org/components/wch/_dataSheets/CH446DS1.PDF) §6. | ERC/SOA limits use a derated *operating* limit, not the absolute maximum (typical derating 50-80 %). | Set the hard limit to 15 mA and a design (warning) limit around 10 mA; add a per-chip sum check (`CH446Q` 100 mA, ADG1414 67 mA all-on TSSOP at 25 °C, 46 mA at 85 °C). | S |
| SIM-03 | High | **ERC on imported designs uses guessed, not simulated, currents and voltages.** The placer gives every signal net `est_current_ma = 1.0` and a rail-derived `max_voltage_v`; simulate-as-is and the Sub-CCT runs know the real peak currents but never feed them back to ERC. | Probe `erc_declared_current.py`: the KiCad op-amp test design with an extra `100 Ω` load on `OUT` (up to ~50 mA through CH446Q hops) places, routes and **passes ERC** (only a `FORCE_SENSE_SHARED` warning). `placer.py:700-715, 875-882`. | Simulation-backed safe-operating-area checks: PSpice "Smoke" analysis, Spectre `assert`/SOA checks, LTspice users' `.meas` limit checks. | After any run, take per-route peak `|I|` (the cut ammeters already exist) and min/max `V`, and re-run the switch, pin and contact rules against them; block ENERGIZE on a simulated overstress. | M |
| SIM-04 | High | **A measurement that fails on the board does not fail the Sub-CCT.** In `evaluate_partition`, if the whole design has the `.meas` value but the matrix run returns none (e.g. a `WHEN`/`TRIG` that never fires because the circuit oscillates or a fan never starts), the delta is `None`, the row verdict is `N/A` with no note, and `_worst` ranks `N/A` below `PASS`. | `subcct_eval.py:526-565` (`verdict(None) -> "N/A"`, `_RANK["N/A"] = 0`). This is exactly the "fan 2 never starts" failure mode seen before PR 71. | Regression frameworks treat a missing result as a failure (Cadence ADE Assembler marks a spec with no value as *fail*; pytest fails on `None`). | Row verdict `FAIL` with note "ran in the whole design, no value on the board"; same for a matrix run that crashed while the ideal run passed (today the isolated delta is used). | S |
| SIM-05 | Medium | **Single-corner switch model; no corners, Monte Carlo or temperature.** `R_on` 65 Ω is the 25 °C *max* at 12 V. Datasheet: typ 45 Ω, 85 °C max 80 Ω, channel match ΔR_on 5/10 Ω. ADG1414: 9.5 Ω typ, 14 Ω max at 85 °C. No `.temp`, no tolerance on passives, no mismatch. | `spec.py:196-226`; grep finds no corner/MC code. Probe on `docs/designs/passive-tiles/ina_matrix_check.cir` (R only, legacy loop-on-matrix case): INA gain error **−37 % / −46 % / −51 %** at 45 / 65 / 80 Ω. The settled INA `+3.2 %` (ADR-004 §4) is set by the reference-pin hop, so by linear scaling it is roughly `+2.2 %` typ to `+3.9 %` hot (an estimate, not simulated). | Corner + Monte Carlo runs with a yield/spread report are standard in analog sign-off (Spectre/ADE corners and MC, LTspice `.step` + `mc()`/`gauss()`). | Add `typ`/`max`/`hot` switch corners and a small MC (R_on mismatch, passive tolerances from the project-tile record) to `export_route_subckt`; show min/typ/max in the Δ audit; restate ADR-004 numbers as ranges. | M |
| SIM-06 | Medium | **Switch non-idealities missing.** No off-state leakage (CH446Q up to ±500 nA max), no `R_on` vs signal level (not in the CH446Q datasheet, needs measurement), no feed-through or crosstalk between lanes (open switches are C to ground only; CH446Q `C_FT` 0.5 pF), no charge injection (ADG1414 10 pC), no switch current limiting. | `spice_backannotate.py` emits only R, L, C to ground. 500 nA into a 1 MΩ divider node is up to 0.5 V of error, which the twin cannot show. | Switch-matrix vendors (Keithley 707x/7072 cards, NI PXI matrices) specify and model offset current, crosstalk and thermal EMF for exactly this reason. | Worst-case leakage sources and feed-through caps behind a flag (`--worst-case`), and `R_on(V)` tables once the self-test (#14) and calibration (#15) can measure them. | M |
| SIM-07 | Medium | **No numerical-accuracy check.** Tessera never measures how much a result moves with solver settings, but verdicts and fixes are judged on small differences (`+0.14 %`, `−1.2 %`, `0.8 %`). | Probe `solver_sensitivity.py` on `tests/fixtures/two_stage_buck.cir`: `v5_avg` moves **−0.29 %** with `method=gear` and **−0.13 %** with `reltol=3e-4`; `reltol=1e-4` did not finish in 300 s (default run 4 s). Earlier, the `avdd` "ripple" was a solver glitch (PR 75). | Spectre `errpreset` (liberal/moderate/conservative) and the usual practice of re-running with tighter `reltol`/`maxstep` and `gear` to prove a result is converged. | An "accuracy check" option that re-runs the Sub-CCT (or just its matrix run) with `gear` and tighter tolerances, stores the spread as a per-measurement noise floor, and marks deltas below it as *inconclusive*. | M |
| SIM-08 | Medium | **Verdict bands are relative-only and global.** `|Δ| ≤ 2 %` PASS, `≤ 10 %` WARN for every measurement; `_pct` divides by `max(|ref|, 1e-9)`, so near-zero quantities (offsets, ripple, phase, a current that should be zero) produce huge or meaningless percentages. | `subcct_eval.py:23, 46-47, 339-349`. | Per-measurement specs with absolute and relative tolerance (ADE spec sheets, `pytest.approx(rel, abs)` already used in the tests). | Allow per-`.meas` tolerance (a `* tessera: tol=...` comment or a sidecar in the project) with an absolute floor; default floor from SIM-07. | S-M |
| SIM-09 | Medium | **Readings can be taken before the circuit settles.** The dual-fan exit criterion passed at `+0.14 %` only because a settling error cancelled the real `+3.2 %` offset (ADR-002 line 102, ROADMAP line 117). Nothing checks that a `.meas` window is in steady state. | ADR-004 §4; `subcct_eval.py` compares whatever the deck's windows give. | Steady-state detection (Spectre `pss`, or simply comparing the last two windows) before reporting a DC figure. | Warn when the same measurement over the previous window differs by more than the band; offer to extend `.tran`. | S |
| SIM-10 | Medium | **Board-level results are not regression-locked, and ngspice is not pinned.** The numbers decisions rest on (ADR-004 table, S2 ripple −6 %, INA gain within 0.8 %) live in docs; the full dual-fan runs are opt-in (`TESSERA_SLOW_SPICE`). CI installs whatever `apt` ngspice the runner has, while the desktop app bundles its own. | `.github/workflows/ci.yml:20-23, 60-63`; `tests/test_dual_fan_reference_deck.py` skips without the flag. | Golden-reference regression with versioned simulator (ngspice's own regression suite; foundry PDK QA decks). | Store a golden JSON of the dual-fan Δ audit per board profile with tolerances; run it nightly; pin the ngspice version in CI and record it in every report. | M |
| SIM-11 | Medium | **Import lint is missing basic netlist checks.** Duplicate reference names (`R1`, `R1`, `r1`) are accepted silently (ngspice is case-insensitive and keeps one); single-pin nets (an unconnected op-amp input) are not reported; nodes with no DC path to ground are simulated without warning (a capacitor-only node reads 0.5 V). | Probe `odd_spice_decks.py` (`dup_names`, `no_ground`) and `erc_declared_current.py` (net `in` has one pin, no issue). | KiCad ERC "pin not connected"/"net has a single pin"; Altium "Nets with only one pin", "Floating input pins"; LTspice warns on floating nodes. | Add those three checks to the import report (warnings, overridable). | S |
| SIM-12 | Low | **Simulator dialects are not detected.** LTspice decks (`Rser=` on capacitors, `.step`, `.backanno`, `4k7`) and HSPICE decks (`.alter`, `sweep`) are imported with warnings and then fail or run differently; ngspice prints "No compatibility mode selected!". | Probe `odd_spice_decks.py`; simulate-as-is stops on `unknown parameter (rser)`. | ngspice compatibility modes (`set ngbehavior=lt`, `ps`, `hs` in `.spiceinit`), as used by KiCad and Qucs-S. | Detect the dialect (keywords, `.backanno`, `Rser`) and run with the matching `ngbehavior`; say so in the report. | S-M |
| SIM-13 | Low | **ERC has no severity matrix or waivers.** Every rule's severity is fixed in code and there is no way to acknowledge a reviewed warning (e.g. `FORCE_SENSE_SHARED` on a net the user accepts). | `erc.py` `add_error`/`add_warning`; no waiver code in `erc.py` or `studio/backend`. | KiCad ERC pin-conflict matrix with per-violation exclusions and comments; Altium connection matrix and "No ERC" directives. | Project-level waiver list (rule code + net/bay + reason + who/when), shown in the report; errors that protect hardware stay non-waivable. | S-M |
| SIM-14 | Low | **`flatten()` recurses forever on a recursive subcircuit.** `design_map` has a depth guard, but the library function raises `RecursionError`, and the guard's message repeats `X1: X1: X1: ...`. | Probe in `odd_spice_decks.py` notes; `design_ir.py:1012`; `design_map.py:234`. | — | Cycle detection in `flatten()` with one clear message. | S |
| SIM-15 | Low | **A missing include gives a second, bogus error** ("Unknown element letter '*' in '* missing include: ...'"). | Probe `odd_spice_decks.py` (`pspice_style`, `include_missing`). | — | Do not re-parse the placeholder comment. | S |
| SIM-16 | Low | **Results do not say which model values they used.** 24-bay lane and backplane parasitics are estimates (`spec.py` ~1062-1083, 1707: "calibrate in bring-up"); calibrated vs datasheet `R_on` is not recorded with a result. | `spec.py`; `calibration.py` resolution order. | Simulation reports carry model provenance (PDK/model version, corner, temperature). | Add a "model provenance" block (switch values source, calibration id, ngspice version, options) to the design report and Δ audit. | S |

### The known open issue: INA `+3.2 %` from the 65 Ω reference hop

The finding in ADR-004 §4 holds up: the INA reference pin is one CH446Q hop from the lane its buffer
regulates, the difference stage draws current through that hop, and the fix belongs in hardware
(Kelvin tap at the pin, or the reference buffer on the project tile). Two caveats from this audit:

- The number is a single-corner value at `65 Ω`; across the datasheet range it is roughly `+2.2 %` to
  `+3.9 %` (SIM-05). After the fix, re-check at the hot corner, not only at 65 Ω.
- The earlier `+0.14 %` pass shows why settled-window checks (SIM-09) and a noise floor (SIM-07)
  matter: the exit criterion should be stated as "within X % at all switch corners, settled".

### What is already good (keep it)

- `deck_runner.py` sandbox (no `.control`, uploaded-files-only includes, time/size/memory caps).
- Ideal vs matrix A/B on every Sub-CCT, cut ammeters and PWL replay (`subcct_eval.py`).
- Analytic references in unit tests (`test_dual_fan_reference_deck.py:88-106`).
- Solver workarounds are reported (`recombine.py:296-302` "ran again with `.options trtol=1`").
- `delay_model="lumped"` for Sub-CCT decks after the PR 75 T-line glitch.
- Calibration store design (per board, tagged, never in projects; `calibration.py`).
- Static ERC breadth (rails, back-power, push-pull/OD conflicts, switch limits, force/sense).

## 4. Comparison with industry practice

| Practice | Industry reference | Tessera today | Gap |
|---|---|---|---|
| Pin/net ERC with conflict matrix and waivers | KiCad ERC, Altium connection matrix | Rich rule set, fixed severities, no waivers | SIM-11, SIM-13 |
| Simulation-driven stress / SOA checks | PSpice Smoke, Spectre asserts | Declared values only | SIM-03 |
| Corners, Monte Carlo, temperature | Spectre/ADE corners + MC, LTspice `.step`/`mc()` | Single point | SIM-05, SIM-06 |
| Accuracy presets and convergence proof | Spectre `errpreset`, gmin/source stepping, `gear` cross-check | Deck defaults; ad hoc fixes after glitches | SIM-07 |
| Spec-driven pass/fail | ADE spec sheets (abs/rel limits per output) | One global relative band | SIM-04, SIM-08 |
| Golden-reference regression, pinned simulator | Simulator vendors' and PDK QA suites | Analytic unit tests; board numbers in docs; apt ngspice | SIM-10 |
| Netlist dialect handling | ngspice `ngbehavior`, KiCad/Qucs-S model translation | Warn and keep | SIM-01, SIM-12 |
| Measured model calibration | ATE/switch-matrix cards ship calibration data | Store ready, no data | SIM-16, hardware #14/#15 |

## 5. Top-5 roadmap

1. **Close the false-PASS holes (1-2 days, before more board decisions).** SIM-04 (`N/A` → `FAIL`),
   SIM-02 (15 mA limit + chip totals), SIM-01 (value parsing), SIM-11 (import lint). All small, all
   change what Studio tells the user.
2. **Simulation-backed ERC (about a week).** SIM-03: re-run switch/pin/contact rules on the simulated
   peak currents and voltages after simulate-as-is and Sub-CCT runs; block ENERGIZE on overstress.
3. **Corners and Monte Carlo for the fabric (about a week).** SIM-05/06: `typ`/`max`/`hot` switch
   corners, R_on mismatch MC, worst-case leakage; Δ audit shows min/typ/max; restate ADR-004 numbers
   (including the INA offset) as ranges and use the hot corner as the exit criterion.
4. **Trustworthy deltas (3-5 days).** SIM-07/08/09: accuracy-check rerun and noise floor, per-meas
   abs/rel tolerances, settled-window check.
5. **Lock the numbers (3-5 days).** SIM-10/16: golden dual-fan Δ audit per profile in a nightly job,
   pinned ngspice in CI and the desktop bundle, model provenance in every report.

## Sources

- WCH CH446 datasheet: https://bitsavers.mirrorservice.org/components/wch/_dataSheets/CH446DS1.PDF
- ADI ADG1414 datasheet: https://www.analog.com/ADG1414
- ngspice manual (compatibility modes, options): https://ngspice.sourceforge.io/docs/ngspice-html-manual/manual.xhtml
- KiCad ERC settings (pin conflict matrix, exclusions): https://docs.kicad.org/doxygen/erc__settings_8h_source.html
- Altium connection matrix: https://www.altium.com/documentation/altium-designer/project-options-connection-matrix
- Cadence Spectre accuracy (`errpreset`): https://community.cadence.com/cadence_blogs_8/b/cic/posts/spectre-tech-tips-accuracy-101
