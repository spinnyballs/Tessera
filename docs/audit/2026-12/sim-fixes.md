# Audit 2026-12: simulation false-PASS fixes

*Follows the combined report (README.md, PR 99), items X-05, X-06, X-07, X-08, X-10 and the RT-04 hint.
Each fix has a test; the golden suite's strict xfails for G-1, G-2 and G-6 are now passing tests.*

| Finding | What was wrong | What Studio does now | Test |
|---|---|---|---|
| SIM-01 / X-10 | `4k7` was 4,700 Ω in the IR and build sheet but 4,000 Ω in ngspice 42 (it stops at the letter) | Import rewrites RKM values on R/C/L lines (`4k7` → `4.7k`, `2R2` → `2.2`, KiCad values too) and warns; every deck Tessera runs, including simulate-as-is and include files, gets the same rewrite, with a run warning. IR, build sheet and simulation now agree on 4.7 k | `test_audit_sim_fixes.py::test_ngspice_op_matches_ir_values` and the RKM tests |
| SIM-02 / X-05 | CH446Q limit 25 mA, above the 15 mA datasheet absolute maximum; no per-chip total | `CH446Q_PASS.i_max = 15 mA` (ERC error above it), `CROSSPOINT_DERATING` warning above a 10 mA design limit on declared currents, `CROSSPOINT_CHIP_OVERCURRENT` error when one IC's switches add up past 100 mA. ADR-001 and ADR-003 tables updated | `test_ch446q_current_limits`, `test_ch446q_chip_total_is_checked` |
| SIM-03, G-2 / X-06 | Imported nets were ERC'd at a nominal 1 mA, so a 5 Ω (1 A) load through CH446Q passed | **Before a run:** the placer bounds each signal net's current from resistors to ground or a rail (V/R over the net's voltage range) and ERC compares it with the route's switches: more than 10x the rating is `SWITCH_OVERCURRENT_RISK` (error, the partition is infeasible), above the rating is `SWITCH_CURRENT_UNVERIFIED` (warning). **In the board run:** the matrix deck measures every rated switch branch's peak and RMS current (through a B-source probe node per branch, not `par()`: ngspice stops at the 101st `par()` in a deck); RMS over the rating FAILs the Sub-CCT, a peak over it or a CH446Q over 10 mA WARNs, a chip over 100 mA FAILs. The worst switch is reported as `switch_current` | `test_power_net_through_signal_switches_is_refused`, `test_switch_stress_rows`, `test_board_run_reports_switch_currents` |
| SIM-04, RT-07 / X-07 | A `.meas` that ran in the whole design but got no value on the board was `N/A` and ranked below PASS; one that failed in the whole design was `N/A` too, so a design could PASS with its headline numbers missing | Both are FAIL, with ngspice's reason in the note. `N/A` is kept only for rows a Sub-CCT cannot judge by design (shared supplies, replayed inputs). A board run that did not finish fails the rows it should have measured. Recombine rows follow the same rule | `test_measurement_missing_on_the_board_fails_the_subcct`, `test_measurement_failed_in_the_whole_design_blocks_pass` |
| RT-06 / X-07 | ngspice evaluates `.meas` only for the last analysis, so `.ac` + `.tran` decks lost their AC numbers | When a deck measures in an analysis that is not the last, `run_deck` runs each analysis kind on its own pass and merges measurements, plots and captures, with a warning that says so. Applies to simulate-as-is, whole-design, Sub-CCT and recombined runs | `test_ac_and_tran_measurements_both_come_back` |
| RT-08, G-11 | A failed `.meas` gave no reason | `run_deck` returns `meas_errors` (ngspice's own message, e.g. "out of interval", "no such vector as 'v(in,out)'") and the warning lists it next to the name; evaluation and recombine notes carry it | same |
| G-6 / X-07 | Recombine kept `.meas … i(L1)` after L1 moved into `X_S1` | Element currents are rewritten to ngspice's path form, `i(L1)` → `i(l.x_s1.l1)`, `i(XB.L1)` → `i(l.x_s1.xb.l1)`. buck_openloop recombined: `il_pp` 0.663 A, equal to the whole design | `test_recombine_rewrites_current_measurements` |
| G-1 / X-08 | A third AWG source on a 2-AWG board was wired ideally with no issue | The placer raises a warning and a correct `sim_link` reason ("no free AWG"); the partition lists it; evaluation notes carry it and rows that read the net are tagged "partly simulated" | `test_instrument_oversubscription_is_reported` |
| G-3 / X-08 | Blank parts were simulated but not wired, silently | Every placement `sim_link` goes into the Sub-CCT's evaluation notes, and each `.meas` row that reads a net a blank part touches says "partly simulated: D1 is simulated with its model, not wired on the bench" | `test_rows_reading_blank_parts_say_partly_simulated` |
| RT-04 (hint only) | A ±12 V op-amp output on a pin with no HV tap showed "the fabric ran out of lanes" | The routing banner reads the router's reasons: no HV tap → says so and suggests an HV-tapped pin or ±6 V supplies; lane exhaustion keeps the old hint; anything else shows the router's text. HV tap coverage itself is decision D4 | `studio/web/src/lib/issues.test.ts` |

## Golden suite changes

- `buck_openloop` is now refused on every profile (`BOARD_REFUSES`, G-2): its 5 Ω load is a power
  load and cannot go through signal switches. Its board metrics test the refusal instead.
- `buck_ripple` `il_pp` now survives recombination (G-6 fixed); it stays a strict xfail, now under
  G-7 (the TPS5430 macro pulse-skips, so the inductor ripple is about 2.3x the PWM value).
- G-1, G-2 and G-6 bug tests are ordinary tests now.

## Not done here (left for decisions or other threads)

- **G-5 / D3** (lead with the recombined verdict, relabel per-Sub-CCT rows): Roshan's decision.
- **RT-04 / D4** (HV taps, HV-aware placer): decision D4; only the misleading hint was fixed.
- **Simulated currents into ERC at Energize** (the rest of SIM-03): the board run now FAILs on an
  overstressed switch, and ERC blocks the obvious power loads, but Energize does not yet read the
  evaluation's simulated currents. That needs the backend to keep the evaluation with the loaded
  Sub-CCT (backend thread, state-revision work in X-15).
- **ADG1414 per-chip totals**: only the per-channel 67 mA rating is checked.
- **G-4, G-7..G-10, SIM-05..16**: accuracy and model items, not false-PASS bugs.
