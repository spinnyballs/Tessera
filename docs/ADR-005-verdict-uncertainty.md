# ADR-005: Verdict Uncertainty and the Decision Rule

- **Status:** Proposed (2026-12-15), implemented in the PR that adds this file. Roshan asked for it on 2026-12-14
  ("1 I think is more important than any other finds and should definitely be included").
- **Date:** 2026-12-15
- **Related:** [ADR-002 §7](ADR-002-design-import-subcct-pipeline.md#7-boundary-ports-are-replayed-and-loaded)
  (Δ audit bands), [literature survey §5](research/published-literature.md#5-verdicts-uncertainty-and-model-credibility)
  (takeaway 2), [audit 2026-12](audit/2026-12/README.md) X-07 and X-09 (switch corners, SIM-05), the ripple band
  decision of 2026-12-13 (bands stay 2 % / 10 %).
- **Code:** `virtual-bench/virtual_bench/uncertainty.py` (budget, rule), `subcct_eval.py` and `recombine.py`
  (scoring), `design_report.py`; `studio/backend/result_ledger.py` (who decides); Studio `lib/verdict.ts`, `EvaluationPanel`, `RecombinePanel`, `DesignMacroSheet`.
- **Check:** `python virtual-bench/scripts/uncertainty_report.py` runs the golden circuits with switch corners and
  checks the estimate against them; results in [Validation](#validation).

---

## Context

Until now a Δ-audit row was PASS when `|Δ| ≤ 2 %`, WARN when `|Δ| ≤ 10 %`, FAIL beyond, however sure Studio was of
Δ itself. It often is not very sure:

- **Switch resistance.** The board model uses one value per switch. For the CH446Q that is 65 Ω, its 25 °C
  *maximum*; the datasheet gives 45 Ω typical and 80 Ω maximum at 85 °C (VDD − VEE = 12 V). The ADG1414 is modelled
  at its 9.5 Ω typical; its maximum is 11.5 Ω at 25 °C and 14 Ω over −40 to +85 °C. A row 1.8 % off at 65 Ω can be
  0.9 % or 2.7 % off on a real board (golden `rc_lowpass`, `tdelay`).
- **The cut.** Each Sub-CCT is run alone with its boundary replayed. When the isolated run already differs from the
  whole design, the board run carries the same error.
- **The solver.** ngspice's RELTOL (0.1 % by default, 0.2 % in the dual-fan deck) is its relative error tolerance.
- **Fast spikes.** A full-band PP row can be set by a nanosecond event the board model cannot represent (no trace
  inductance). The ⚡ flag (PR 122) said "check on the real board" but left the verdict a confident FAIL or PASS.

The standards say what to do about it. GUM (JCGM 100) combines the sources into one expanded uncertainty `U`.
JCGM 106 and ILAC-G8:09/2019 say a PASS/FAIL statement near a limit needs a stated decision rule with a guard band.
ASME V&V 20 builds the uncertainty of a simulation-vs-reference difference from numerical and input parts (and,
later, measurement). NASA-STD-7009B asks that every result carry its uncertainty, how it was obtained, and an
explicit note where something could not be estimated.

Roshan's constraints: keep the 2 % / 10 % bands (decided 2026-12-13, not to be widened), and add "inconclusive"
when a result sits within its uncertainty of a band edge.

## Decision

### 1. Every scored row carries `Δ ± U`

Each `.meas` row a Sub-CCT keeps, each waveform it hands on (Δ = NRMSE) and each recombined `.meas` row gets an
`uncertainty` block: `U_pct` (expanded, k = 2, about 95 %), `u_c_pct`, and its components. Each component is a
rectangular range of half-width `a` in percentage points of Δ, so `u = a / √3`; `u_c = √Σu²`; `U = 2 u_c`.

| Source | Half-width `a` | Applies to |
|---|---|---|
| `cut` | `|Δ_isolated|`: what the cut and replay miss is inside the board run too | board rows with an isolated run |
| `switch_r` | `|Δ_board − Δ_isolated| × spread × 1.5`, spread = the routed switch's datasheet range around its model value (CH446Q ±31 %, ADG1414 +47 %); or, with corner runs, the largest move of the board Δ at the corners | board rows (recombine: the whole Δ, nothing is cut) |
| `solver` | RELTOL of the loosest deck, once for each of the two runs | every row |
| `spike` | full-band minus below-20 MHz value of a ⚡ spike, relative to the reference, unless the row's band removes it | PP rows with a spike flag |

The 1.5 on the switch term is a model-form allowance: part of the board's Δ does not move with R (pin and bus C,
the AWG's 50 Ω) and can cancel the part that does, so scaling the whole Δ with R underestimates the spread. It was set
on the golden benchmark ([Validation](#validation)). On a board with a measured calibration only the 25 → 85 °C
drift is left (CH446Q +23 %, ADG1414 +22 %).

Sources that apply but cannot be estimated are named under `missing` (a board run without an isolated run has no
`cut` term; a row that reads an ideal, unwired part gets `idealised parts`).

**Not in U, on purpose:** the design's own part tolerances. The whole design and the board run use the same part
values, so a 1 % resistor moves both and Δ compares the two. Also not yet in U: switch leakage, `R_on(V)`, charge
injection (SIM-06), and the instrument's own accuracy, which arrives with hardware (Phase 1/2: a Type B term from the
instrument spec and Type A from repeated measurements).

### 2. The decision rule: guard band `w = U` on both edges

The non-binary rule of ILAC-G8:09/2019 §4.2.3, with the bands unchanged:

| Verdict | When |
|---|---|
| **PASS** | `|Δ| + U ≤ 2 %` |
| **WARN** | `|Δ| − U > 2 %` and `|Δ| + U ≤ 10 %` |
| **FAIL** | `|Δ| − U > 10 %` |
| **INCONCLUSIVE** | otherwise; `verdict_range` names the verdicts either side, e.g. `["PASS", "WARN"]` |

With `U = 0` this is exactly the old band. ILAC-G8 calls the two straddling zones "conditional pass" and
"conditional fail"; Studio shows both as INCONCLUSIVE with the range (`PASS/WARN?`, `WARN/FAIL?`) because a person
reads "which two could it be" faster than which side of the edge the nominal value fell. The bare-band verdict is
kept on the row as `nominal_verdict`.

Rows whose verdict comes from something missing rather than from Δ keep their rules from PR 103: a value nobody got
is FAIL, a row this Sub-CCT cannot judge is N/A, a run that failed is a FAIL row. Switch-current rows (`stress`)
compare against a current rating and keep their own rule.

### 3. Overall verdicts carry the range

A Sub-CCT (and the whole evaluation, and a recombination) is as bad as its worst row, with uncertainty carried
through: the worst row lies between the worst lower end and the worst upper end of the rows' ranges. So FAIL anywhere
is FAIL; a WARN next to a `PASS/WARN?` is WARN; a PASS next to one is `INCONCLUSIVE (PASS–WARN)`.

### 4. Switch corners as an option

`corners: true` on `POST /api/design/evaluate` (Studio: **Switch corners** above Evaluate) runs every board deck twice
more, with every CH446Q and ADG1414 at its 25 °C typical and its 85 °C maximum (a corner calibration through the
same routes), and uses the simulated range for the switch term. Each row then shows its Δ at both corners
(`corners.typ`, `corners.hot`), which is the min/typ/max the audit asked for (X-09). It costs two board runs per
Sub-CCT, so it is off by default. On a board with a measured calibration it is skipped with a note.

### 5. Where it shows

- **Daemon API:** `uncertainty`, `nominal_verdict`, `verdict_range` (and `corners`) on rows; `verdict_range` and an
  `uncertainty` provenance block (switch, basis, RELTOL, corners run) on each Sub-CCT; `decision_rule` (name, k,
  bands, text) on the evaluation and recombination reports. The event log names the range.
- **Studio:** `Δ ± U` column, `PASS/WARN?` cells in the accent colour (not a safety colour), the budget in the Δ
  tooltip, inconclusive rows listed with WARN and FAIL in collapsed cards, a line explaining the zone.
- **Design report:** a `U (k=2)` column, the decision rule in words, and one line per Sub-CCT on where U came from.

## Validation

`scripts/uncertainty_report.py` runs each golden circuit with switch corners, recomputes the `U` Studio would give
*without* them, and checks two things: that both corner results fall inside `Δ ± U` (coverage), and that no row the
rule calls a confident PASS, WARN or FAIL reads differently at either corner on the bare band (a contradiction).

| Run | Rows with a board run | Covered | Contradicted | INCONCLUSIVE without corners | INCONCLUSIVE with corners |
|---|---|---|---|---|---|
| rev1 + tessera-24, quick circuits, plain linear estimate (no allowance) | 163 | 149 (91 %) | 2 | — | — |
| same, with the 1.5 allowance (this ADR) | 163 | 158 (97 %) | 0 | 49 (30 %) | 27 (17 %) |
| held out: tessera-24-modular + tessera-24-a4, 1.5 allowance | 162 | 154 (95 %) | 0 | 50 (31 %) | 30 (19 %) |

The allowance was chosen on the first two boards and then checked, unchanged, on the two held-out ones.

The rows the estimate does not cover all keep their verdict at the corners:

- `ne555_astable` period, frequency and high time (3 rows on rev1, 6 on the held-out boards): they move about
  ±0.4 % at the corners while their board Δ is +0.03 %, because two switch effects cancel at 65 Ω. PASS either way.
- `opamp_inverting` gain at the bandwidth edge on tessera-24: −3.45 ± 1.85 %, typical corner −1.35 % (0.25 points
  outside). INCONCLUSIVE either way.
- `opamp_slew` rise time, which is not monotonic in R (tessera-24: −9.2 % at 45 Ω, −3.4 % at 65 Ω, +1.0 % at 80 Ω;
  similar on the held-out boards). INCONCLUSIVE either way.

Corner runs are the answer for rows like these. The full tables are in
[`docs/testing/verdict-uncertainty-validation.md`](testing/verdict-uncertainty-validation.md).

Dual-fan demo (tessera-24, ngspice 47, 20 MHz band as Studio's default, details in the
[validation note](testing/verdict-uncertainty-validation.md#dual-fan-demo)): S2's 34 scored rows read 28 PASS,
3 WARN, 3 FAIL on the bare band. With the estimate, three become INCONCLUSIVE (`PASS/WARN?`): `v12_pp`
(−5.4 ± 3.9 %), `duty2_s2` (+1.79 ± 1.07 %, a confident PASS before) and `duty2_s3` (+2.46 ± 1.49 %). With switch
corners, `v12_pp` settles as a WARN (−5.27 % / −5.24 %), while `duty2_s2` (+1.15 % / +2.26 %) and `duty2_s3` (+1.64 % /
+3.10 %) really do land on either side of 2 %. The corners stay inside the estimate on all 34 rows. In the full band,
`v12_pp` (+29.9 %, FAIL) becomes `INCONCLUSIVE (PASS–FAIL)`, with U = 44 %, mostly the 1 ns ⚡ spike. S1 does not
converge on ngspice 47 on `main` either (see the validation note), so it has no rows.

## Who decides

*Added 2026-12-22, for [survey takeaway 6](research/published-literature.md): agents game the metric and grade
themselves badly, so the daemon must own the verdict.*

A PASS, WARN, FAIL or INCONCLUSIVE exists only because the daemon ran the simulation and applied the rule above.
No endpoint, WebSocket message or project file can state one. The rule, the bands and U are unchanged.

A saved project is the one place where results leave the daemon and come back, and it comes back through a client.
So opening one splits its content in two:

- **What the user decides is taken as it is:** the design, part classes, rail levels, which part goes in which
  Sub-CCT, project-tile records (what was built).
- **What the daemon found is not.**
  - *The split:* whether each Sub-CCT fits, routes and passes ERC is computed again from the saved assignment.
  - *The Δ audit and the recombined run:* kept only if this Studio computed exactly that result for exactly this
    design. The daemon keeps a **results ledger** (`studio/backend/result_ledger.py`), one SHA-256 fingerprint per
    result over the result, the design, the part classes, the rail levels, the board profile and the split. One
    changed digit, in the result or in the design under it, and the result is left out. Studio says so and asks for
    a new run.
  - *A project tile's check before power:* the gain is computed from the as-built part values and the limits come
    from the daemon. A record used to be able to bring its own gain and tolerance.

An overall verdict covers the whole design or says that it does not. A Sub-CCT that was not evaluated (left out of
the request, or it does not fit the board) counts as unknown, `INCONCLUSIVE (PASS–FAIL)`, so a partial run can FAIL
a design but never PASS it. `not_evaluated` names what is missing. A split that changes while a run is going drops
that run's result instead of attaching it to the new split.

**Why a ledger and not a signature.** A signed result needs a secret key on the same disk as the agent; whoever reads
the key can sign anything. The ledger holds no secret: reading it does not help, and no API call adds to it except by
running the simulation.

**What it costs.** Results saved before this change, or on another computer, are left out when the project is opened
and need Evaluate and Recombine again. The design and the split are kept.

**What it does not cover:**

- Someone who can write files on the same computer can edit the ledger, or the daemon itself. The boundary is the API.
- A client still chooses *what* is simulated: the design, part classes, analysis line, ripple band, calibration table.
  Nothing here compares an agent's changed design with the one it was given. That comparison is the other half of
  takeaway 6 and belongs to the MCP server (#18) and the fuzzer (#19).
- The bench Δ audit for lab presets (`studio/web/src/hooks/useDeltaAudit.ts`) still applies the bands in the browser
  to numbers from the daemon. It is not stored, exported or sent back.

`studio/backend/tests/test_verdict_ownership.py` plays an agent that only has the API and tries each of these paths.
It also sends forged verdicts to every endpoint that changes something, so a new endpoint is covered when it is added.

## Consequences

- **Positive:** a PASS now means "inside 2 % even at the far end of what Studio knows it does not know"; a row near
  an edge says so instead of flipping between runs, ngspice versions or boards. The ⚡ spike flag has a number. The
  report says how every U was obtained, which is what V&V 20 and NASA-STD-7009B ask for.
- **Trade-offs:** more rows read INCONCLUSIVE: about three in ten on the golden set with the estimate, one in six
  with switch corners (the golden set leans on switch-path effects on purpose). A design that passed before can read `PASS/WARN?` now. That is the honest reading of a 65 Ω model of a 45-80 Ω switch; Switch corners or the
  real board settle it.
- **Limits:** the switch term is an estimate unless corners are run; the solver term takes RELTOL relative to the
  row's value, so for a small ripple on a large DC level it can understate the numerics (the cut term, a second
  independent solve, is what catches that in practice); a ⚡ spike in the board run is counted twice, once in its
  own term and once inside the board's Δ that the switch term scales, so U is on the safe (wide) side for those rows;
  nothing here models the instrument yet.

## Alternatives considered

- **Widen the bands.** Rejected by Roshan on 2026-12-13; the bands say what the product needs, U says how sure Studio
  is.
- **Shrink only PASS (guarded acceptance), keep FAIL binary.** Simpler, but a nominal FAIL at 10.4 % ± 0.5 % would stay
  a confident FAIL; the survey's rule asks for the guard band on both edges.
- **Always run corners.** Exact for the switch term but triples the board runs (the dual-fan S2 board run alone is
  minutes). Kept as an option; the estimate is checked against it.
- **Monte Carlo over switch R and passives.** The audit's G3 item; heavier still, and needs mismatch data. Later.
