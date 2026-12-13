# Fabric rules from the research: force/sense, path stacking, per-board calibration

- **Status:** Implemented in the twin and Studio (this PR). Roshan asked on 2026-12-12 to update Studio from the
  research notes before board design starts.
- **Sources:** [Jumperless lessons](../../research/jumperless-lessons.md) (PR 82) §2.1, §2.3, §3 and
  [similar projects](../../research/similar-projects.md) (PR 87) top lessons 1 and 2, §4.1 (PSoC AN58827) and §4.3
  (Georgia Tech SoC FPAA).
- **Code:** `virtual_bench/calibration.py`, `router.py` (`StackPolicy`, `AutoRouter.route(previous=...)`),
  `erc.py` (`check_force_sense`), daemon endpoints in `studio/backend/app.py`, Studio **Nets** tab → *Fabric* panel.
- **Tests:** `virtual-bench/tests/test_research_lessons.py`, `studio/backend/tests/test_research_api.py`,
  `studio/web/src/components/FabricPanel.test.tsx`.

## 1. Force/sense separation (ERC `FORCE_SENSE_SHARED`)

The fabric is a star: every endpoint reaches its lane through its own crosspoint(s). A source that holds its voltage at
its own terminal (a rail, the DMM/SMU, an AWG, a tile supply pin) pushes the net current through its own hops, so every
other point on the net sits `I × R` away from it. The rule flags two cases:

| Case | Example | What the finding says |
| :-- | :-- | :-- |
| A DC source feeding a **reference leg** (a passive-tile position or an RC bank) over the matrix | dual-fan INA reference before PR 80: DMM/SMU 3.3 V → `130 Ω` → PT-S4 divider (`−1.2 %`) | shared R, the drop at the estimated current, and fixes in order: feed from the bay `VPOS`/`VNEG` pad (PT-S4 rail jumper), stack the path, Kelvin pair (hardware) |
| A source feeding a load while a **meter** (scope) reads the same lane | AWG into a DUT with `SCOPE_CH1` on the same net | the scope reads the lane, not the source: stack the path or measure at the load |
| Ground return of filter legs through the matrix | dual-fan `GND_RETURN`: RC-bank capacitors to GND over an ABUS | return the legs on a bay GND pad (PT-G4 / PT-S4 GND jumper) |

It is a warning (it does not block Energize). Thresholds: at least `1 mV`, and at least `0.1 %` of the node voltage
away from 0 V. Each finding carries `hint` (the best software fix) and `fix` (all options, each with the predicted
drop after it, and a one-click `stack_net` action). Studio shows the options under the warning and as a button.

Not flagged, on purpose:

- an op-amp/ADC input next to a passive leg: that is a loop or filter node (e.g. the SMU forcing current into a TIA
  virtual ground). Series R inside a loop is the loop-local rule's job (ADR-003);
- a source and meters with nothing else drawing current: no current flows through the shared hop.

The current is the ERC's existing estimate (pin ratings and the net's `est_current_ma`), so the drop is an upper
bound. For the old dual-fan feed it says `5 mA → 650 mV`; the real feed is about `0.55 mA` (the simulated error was
`−1.2 %`). Set the net's current to tighten it.

## 2. Parallel path stacking

After every net has its one path, spare lanes can carry parallel copies (Jumperless firmware: rails 3, signals 2;
VirtualWire: two routes halve `R_on`). The router's stacking pass:

- runs last and only uses lanes no net is on, so it never takes a lane a net needs; stacked copies are not claims,
  and a net added later takes them back;
- stacks onto lanes of the same tier as the net's own lane (local, bridge, global, HV);
- on module boards keeps the last 2 free global lanes for cross-module nets and instruments
  (`reserve_global_lanes`);
- in the twin, parallels the switch and connector part of each branch but not the pin contact (one contact per pin),
  and adds each extra lane's capacitance (trace plus every idle switch on it).

**Default preset `dc`:** rails and ground returns 3 paths, DC feeds (DMM/SMU or a tile supply pin, not touching an
op-amp/ADC input or scope) 2, signals 1. Presets `off` and `all` (Jumperless: every analog signal 2), and a per-net
override (`PUT /api/nets/{name}/stack`, the *Paths* selector on each net card).

**Why signals are not stacked by default.** A parallel lane halves R but adds a whole lane's capacitance, so `R·C`
stays about the same while the node gets heavier. On the two-stage buck fixture, stacking every signal took the S1
switching-node ripple from `+0.8 %` to `+181 %` of the whole design (`test_two_stage_subccts_match_the_whole_design`
fails with `all`, passes with `dc`). On the dual-fan S2 the `all` preset stacks 16 nets and leaves no bridge line free.

### Dual-fan S2 (INA Sub-CCT), matrix mode vs the whole design

Δ % from `evaluate_partition(..., modes=("matrix",))`. "Old feed" = the reference dividers fed over the matrix, as
before PR 80 (placer `_rail_pad` disabled). About 4 min per run.

| Reading | 24 flat, off | 24 flat, `dc` | 24 flat old feed, off | 24 flat old feed, `dc` | modular, off / `dc` | A4, off / `dc` |
| :-- | --: | --: | --: | --: | --: | --: |
| `temp_s1` | `+0.14` | `+0.14` | **`−1.23`** | **`−0.55`** | `+5.00` / `+5.00` | `+4.40` / `+4.40` |
| `temp_s2` | `+0.70` | `+0.70` | `+0.30` | `+0.50` | `+1.23` / `+1.23` | `+1.16` / `+1.16` |
| `temp_s4` | `+0.65` | `+0.65` | `+0.43` | `+0.54` | `+0.69` / `+0.69` | `+0.69` / `+0.69` |
| `temp_out_pp_s4` (ripple) | `+13 920` | **`+6 081`** | `+13 951` | `+6 074` | `+500` / `+500` | `+301` / `+301` |
| `duty2_s2` | `+4.64` | `+2.99` | `+3.48` | `+2.42` | `+3.53` / `+3.52` | `+3.34` / `+3.33` |
| `v(pwm2)` waveform | `+7.74` | `+6.64` | `+6.87` | `+6.16` | `+7.19` / `+7.18` | `+7.04` / `+7.03` |

Routing (same Sub-CCT, no SPICE):

| Profile | Lanes used off → `dc` → `all` | Stacked by `dc` | `GND_RETURN` R, C (off → `dc`) | Spare after `dc` |
| :-- | :-- | :-- | :-- | :-- |
| `tessera-24` | 23 → 25 → 40 | `GND_RETURN` ×3 | `130 → 43 Ω`, `156 → 468 pF` | 22 local, 4 bridge |
| `tessera-24-modular` | 22 → 24 → 32 | `GND_RETURN` ×3 | `130 → 43 Ω`, `86 → 258 pF` | 27 local, 8 bridge, **0 global** |
| `tessera-24-a4` | 22 → 24 → 32 | `GND_RETURN` ×3 | `130 → 43 Ω`, `86 → 258 pF` | 27 local, 8 bridge, **0 global** |

What this shows:

- Stacking does what the research says for DC: the old-feed INA offset halves (`−1.23 → −0.55 %`), in line with the
  force/sense rule's prediction (shared R `130 → 65 Ω`). The pad feed (PR 80) is still the better fix (`+0.14 %`).
- The RC-bank ground return on three paths cuts the `temp_out` ripple error 2.3× on the flat board. It is still far
  off; the rule now names the fix (return the filter caps on a bay GND pad). The placer now does this
  itself when an analog bay is left over (step 4: grounded RC-bank parts move to a PT-G4), so on
  `tessera-24` S2 has no `GND_RETURN` lane; the RC bank stays the fallback when no bay is free.
- On both module builds the dual-fan uses **all 8 global analog lanes**, so the old feed (a global net there) cannot
  stack at all. Stacking on module boards needs global-lane headroom (see #13 below).
- Not caused by this change (same with stacking off): on both module builds `temp_s1` reads `+4.4 %` (A4) and
  `+5.0 %` (modular), against `+0.14 %` on the flat 24. Explained in
  [ADR-004, research re-run §4](../../ADR-004-24-bay-board-build.md#4-the-dual-fan-ina-reading-on-the-module-builds):
  a settling effect on unequal input lanes, on top of a static reference-pin drop that every board has.

## 3. Sticky re-routes

`POST /api/route` now keeps every net on the lane it had while that lane still reaches its endpoints, and takes a
lane held by another net only when nothing else fits. Nets that had to move are listed (`routing.moved_nets`, event
log, Fabric panel). `POST /api/route?fresh=true` (*Re-route from scratch*) is the old behaviour. Jumperless re-routes
from scratch on every change, so the same LED drew `8 mA` in one wiring and `23 mA` in the next; sticky routes keep the
Δ audit comparing like with like.

## 4. Per-board calibration

A table of measured switch resistance per board, kept apart from user settings:

```json
{"format": "tessera.calibration", "version": 1, "profile_id": "tessera-24", "board_serial": "T24-0001",
 "revision": "rev1", "source": "measured", "measured_at": "2027-02-01T10:00:00Z",
 "switch_r_on": {"CH446Q_PASS": 58.0, "POGO_CONTACT": 0.04},
 "lane_r_on": {"ABUS3": 71.0},
 "hop_r_on": {"A1.P4|ABUS3": 92.5}}
```

- Resolution per fabric switch: one crosspoint (`hop_r_on`) → its lane (`lane_r_on`) → its switch model
  (`switch_r_on`) → the datasheet value in `spec.SWITCH_MODELS`. Contacts take `switch_r_on` only.
- Stored as one file per profile in `$TESSERA_CALIBRATION_DIR` (default `~/.tessera/calibration/`), never in project
  files or board state. Reset and opening a project leave it alone. A table for another profile is refused
  (`CALIBRATION_WRONG_BOARD`), and so is a lane or crosspoint the board does not have.
- Consumed by the router (every branch R; on a measured board it picks the lowest-R lane within a tier) and therefore
  by the twin: SPICE back-annotation, the Sub-CCT evaluator and the partitioner all route with it.
- Studio: *Load calibration…* / *Use datasheet* in the Fabric panel; `GET/PUT/DELETE /api/calibration`.
- Undo: loading or clearing a table is one undo step (history domain `calibration`) and rewrites the stored file.
  Path stacking, per-net paths and calibration changes are refused while energized, like other board edits.

## 5. What this asks of the hardware (#13 board, #14 firmware, #15 calibration)

| Item | Issue | Why |
| :-- | :-- | :-- |
| **Kelvin (force + sense) pairs on the DMM/SMU tap**, and a sense return to the bay pads | #13 | The force/sense rule's hardware fix for any source that must hold a voltage at a load over the matrix. Rev-1 taps are force-only. |
| **Global-lane headroom on module builds**: decided, 16 lanes (ADR-004 re-run), and 2 kept free (`reserve_global_lanes`) | #13, #83, ADR-004 | The dual-fan uses all 8 global analog lanes on both module builds, so no cross-module net can stack. |
| **~25 % spare local crosspoints per module** (Jumperless lesson 2.1) | #13 | Stacking only uses free lanes; the flat 24 has 22 local spare for the dual-fan S2. |
| **Filter-cap returns on bay GND pads** (PT-G4 next to the RC banks, or RC-bank ground on a pad) | #13 | The RC-bank ground return over an ABUS is the biggest remaining dual-fan ripple error. The placer uses a spare bay's PT-G4 when it has one; an RC-bank ground on a pad would fix the no-spare-bay case. |
| **Fabric self-test that writes the calibration table**: per lane and per crosspoint `R_on`, inject from a DAC, read with an ADC, fit; store per board (serial + revision) apart from user state, untouched by reset | #14 | The table format above is what the self-test should produce. |
| **Golden reference resistor on reserved crosspoints** so the self-test needs no external meter | #13, #14 | Georgia Tech SoC FPAA lesson. |
| **Back-port measured `R_on` within ±15 %** through this table rather than by editing `spec.py` | #15 | Keeps the datasheet model and each board's numbers separate. |

## Screenshots

| Fabric panel (Nets tab) | Force/sense warning (ERC tab) |
| :-- | :-- |
| ![Fabric panel](../../screenshots/fabric-rules/fabric-panel.png) | ![Force/sense warning](../../screenshots/fabric-rules/force-sense-warning.png) |
