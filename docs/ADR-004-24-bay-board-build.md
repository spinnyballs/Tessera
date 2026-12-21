# ADR-004: How to Build the 24-Bay Board (One Board vs. Three Modules on a Backplane)

- **Status:** **Accepted (2026-12-13). Option B is chosen: three Rev-1 modules on a backplane** (profile
  `tessera-24-modular`). Option A′ (one A4 board with module-style wiring) is **parked**, not deleted. The flat fabric
  (A) was dropped on 2026-12-12. See [Decision](#decision-2026-12-13).
- **Date:** 2026-12-11 (updated 2026-12-12, decided 2026-12-13)
- **Issue:** #70 (also touches #13, #14, #15, #20, #31)
- **Related:** [ADR-001](ADR-001-architecture-baseline.md) (Rev-1 fabric, FPGA A2), [ADR-002 §4](ADR-002-design-import-subcct-pipeline.md#4-board-size-is-a-parameter-board-profile) (board profiles), [ADR-003](ADR-003-passive-tiles.md) (loop-local passives, open question 5)
- **Numbers:** `python virtual-bench/scripts/adr004_board_build.py --fpga --ina` reproduces every twin figure below.
- **Re-run (2026-12-12):** the numbers were redone with the research rules (path stacking, force/sense, per-board
  calibration, PR 88); see [Research re-run](#research-re-run-2026-12-12). The choice between B and A′ does not flip.
  **Roshan set the global lane count to 16** (was 8); both lane presets in the twin now say 16. Sections before the
  re-run keep their original 8-lane figures as the record of the first study.
- **Twin:** the shared hierarchical fabric is implemented (`GlobalLaneModel`, `build_hierarchical_board_spec`,
  profile `tessera-24-modular`); see [Twin implementation](#twin-implementation-2026-12-12).

---

## Decision (2026-12-13)

**Roshan chose option B: three Rev-1 modules on a backplane, with the hierarchical fabric and 16 global analog
lanes.** Option A′ is parked.

Why B:

- **It matches the end goal.** The long-term target is 2–4 breadboards' worth (48–96 bays). With modules, going past
  24 bays means more modules and a longer backplane (segmented lanes past 48 bays, §[Twin implementation](#twin-implementation-2026-12-12)).
  With one A4 board it means a whole new board each time.
- **Respins are cheaper.** A mistake costs one small Rev-1 module design or the 2-layer backplane, not a large 4-layer
  A4 board. Rev-1 hardware is module 1, so nothing from bring-up is thrown away.
- **The analog gap is small.** A′ is a little cleaner on the global lane (`38 %` against `43 %` overshoot on a loop
  across modules, about 10 % less lane capacitance: `149` against `163 pF` idle). Loops that stay inside one module do
  better on B (`22 %`), and the placer already keeps loops local. Both gaps are inside the uncertainty that #15 will
  measure.

Costs accepted:

- The **~92-pin backplane connector** (16 analog lanes, 2 HV, 2 OD, instrument lanes, power-bus pins, input power,
  interleaved grounds, control), the backplane itself, the slot-ID straps and the E-stop / `SAFE_TRISTATE_N` chain
  across modules (#83).
- **Four golden reference resistors** for calibration (one per module and one on the backplane) instead of one.

What "parked" means for A′:

- The [one-board design note](designs/one-board-24/README.md), `scripts/one_board_a4.py` and the `tessera-24-a4`
  profile stay in the repo and keep their tests, so A′ can be picked up again without redoing the study. The profile
  stays selectable in Studio; it is not the default.
- A′ is the fallback if #15's 2-slot backplane bring-up shows the connector, backplane mechanics or the E-stop chain
  are worse than the twin assumes. The module schematic carries over unchanged, because both builds share it.
- No more A′-only work (A4 floorplan, on-board lane spine, double-sided assembly checks) until then.

## Context

The target board is 24 bays, `9D + 9A + 6P`, about two breadboards' worth. The long-term goal is 2–4 breadboards'
worth, so this ADR also checks 48 and 96 bays. Rev-1 (8 bays, `3D + 3A + 2P`) is the proof board. Bay count stays a
board-profile parameter (ADR-002 §4).

Issue #70 asks for one of two builds:

- **A. One 24-bay board** (about A4).
- **B. Three Rev-1 modules on a backplane** (about `180 × 400 mm` stacked).

Today's `tessera-24` profile is neither. It is Rev-1 × 3 on **one shared matrix**: every analog pin can reach every
one of `36` ABUS, `12` BRIDGE and `6` HV_ABUS lanes. This ADR calls that the **flat** fabric. The study below shows that the
real choice comes in two parts:

1. **Fabric topology:** flat (one big crossbar) or **hierarchical** (three Rev-1 crossbars plus a few global lanes
   between them).
2. **Physical build:** one PCB or modules on a backplane.

A hierarchical fabric can be built on one PCB (call it **A′**) or as modules (B). A flat fabric only makes sense on one
PCB (A).

## What the twin shows

### 1. A flat fabric grows with the square of the board

From `BoardSpec` (crosspoint and IC packing, idle bus capacitance as modelled in `spec.py`):

| Bays (flat) | Crosspoints | CH446Q | ADG1414 | ABUS idle C | BRIDGE idle C | HV_ABUS idle C | Pin off-state C |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 8 (Rev-1) | 596 | 6 | 4 | 68 pF | 82 pF | 134 pF | 28 pF |
| **24** | **5,364** | **44** | **36** | 92 pF | 154 pF | **390 pF** | 60 pF |
| 48 | 21,456 | 171 | 144 | 164 pF | 286 pF | 774 pF | 108 pF |
| 96 | 85,824 | 672 | 576 | 320 pF | 562 pF | 1,542 pF | 204 pF |

The trace term is still Rev-1's `8 pF` at every size, so the flat numbers are **optimistic**. Real ABUS traces across an
A4 board are 3–4× longer.

A hierarchical 24-bay board with 8 global lanes needs **25 CH446Q** and **19 ADG1414** (twin model,
`tessera-24-modular`; **34** CH446Q at the 16 lanes chosen later, 35 with the self-test ports). Every module keeps its own short local buses. The fabric grows linearly: at 96 bays it needs 97
CH446Q (133 at 16 lanes), against 672 for a flat board.

### 2. The FPGA crossbar does not scale flat

`fpga_crossbar.v` synthesized at several widths (`synth_ice40`, `chparam N_PINS`):

| Crossbar pins | SB_LUT4 | DFF | BRAM |
| ---: | ---: | ---: | ---: |
| 8 | 1,053 | 567 | 2 |
| 16 | 2,052 | 959 | 4 |
| 24 (Rev-1) | 3,342 | 1,358 | 6 |
| 72 (flat 24-bay, extrapolated) | **~17,200** | ~3,700 | 18 |
| 144 (flat 48-bay, extrapolated) | ~57,600 | ~7,200 | 36 |

The LUT count fits `a + bN + cN²` (the N:1 source mux per pin). A flat 24-bay crossbar needs about 17k LUTs before a
7-bit select is added, and `2 × 72 + 8 = 152` user IOs. The largest iCE40 has `7,680` LCs, and TQ144 packages have at
most 107 IOs. A flat 24-bay board would need an ECP5-25/45-class part in a `caBGA256` package. That means BGA assembly,
probably a 6-layer stack under the BGA, and a new toolchain target, all to drive one crossbar.

The Rev-1 HX4K is already over its datasheet capacity: the packed design is `4,484` LCs against `3,520`
([ADR-001 A2](ADR-001-architecture-baseline.md#a2-fpga-physical-implementation-verified-nextpnr-ice40--icetime), #31).
A hierarchical board keeps **one 24-pin crossbar per module**. #31 is then decided once and copied three times, and the
FPGA problem never grows with the board.

### 3. Signal integrity: flat makes every net a long net

The existing `sim_opamp_matrix_parasitics` ngspice check (10× non-inverting stage with its loop routed through the
matrix, `Rf = 10 kΩ`):

| Fabric | Summing-node C | Output-node C | Peaking | Step overshoot |
| :-- | ---: | ---: | ---: | ---: |
| Rev-1 module (local net) | 114.5 pF | 264 pF | 3.1 dB | 28 % |
| Flat `tessera-24` (every net) | 150.5 pF | 584 pF | 5.6 dB | 46 % |
| Cross-module lane, estimated | 161.5 pF | 264 pF | 5.1 dB | 43 % |

The cross-module estimate adds three module stubs, about `16 pF` of backplane trace and about `3 pF` of connector contacts to
a Rev-1 bus. The results:

- **On a flat board, every analog net pays the long-net penalty**, and the HV_ABUS lanes that tap op-amp outputs
  carry `390 pF` idle. That is the kind of capacitive load that made the dual-fan INA oscillate before ADR-003.
- **On a hierarchical board, only cross-module nets pay it**, and they pay about the same as every net on the flat
  board. Local nets keep Rev-1 parasitics, which the twin and (after #15) the hardware have calibrated.
- A backplane connector adds only a few pF and mΩ to a path that is already `130 Ω` and `~150 pF` of switches. The
  connector is not what limits analog cross-module nets; the extra bus length is, and A′ pays that too.

ADR-003's loop-local rule (feedback passives ride on the IC tile) keeps the worst case, a loop routed through the
matrix, off the fabric entirely. What crosses modules is mostly driven stage outputs, which tolerate the extra
capacitance best.

### 4. How many nets have to cross a module

Reference designs, placed with today's placer on `tessera-24`, and re-partitioned into Rev-1-sized pieces:

| Design | Nets crossing modules, today's placer | Boundary nets if each piece fits one module |
| :-- | ---: | :-- |
| dual-fan | 20 of 27 | 15 (8 signal, 4 data, 3 power; one is the I2C bus) |
| sensor + MCU + ADC | 6 of 8 | 3 (1 signal, 2 data) |
| two-stage + buck | 2 of 7 | 0 |
| buck + op-amp | 1 of 2 | 0 |

Today's placer does not know about modules. It spreads parts one per module (for example `A2`, `A5`, `A8`), so on a
modular board most nets would cross. Once it prefers keeping a Sub-CCT inside one module, which ADR-002 §4 already
anticipates, the demand drops to the right-hand column. **About 8 analog global lanes, 2 open-drain lanes and the
shared power buses cover the dual-fan design**, the largest one in the repo. Two of the four reference designs need no
cross-module nets at all.

## Options compared

| | **A. One board, flat fabric** | **A′. One board, hierarchical fabric** | **B. Three modules + backplane (hierarchical)** |
| :-- | :-- | :-- | :-- |
| Crosspoints / switch ICs (24 bays) | 5,364 / 44 CH446Q + 36 ADG1414 | 2,532 / 25 CH446Q + 19 ADG1414 (8 global lanes) | same as A′ |
| FPGA | One ~17k-LUT, 152-IO part (ECP5 BGA) | 3 × Rev-1 crossbar (HX4K/HX8K, #31) | 3 × Rev-1 crossbar, one per module |
| Analog SI | Every net gets the long-bus penalty; HV lanes 390 pF | Local nets at Rev-1 parasitics; global lanes about like flat | Same as A′, plus a few pF and mΩ per connector |
| Power distribution | One board, simplest; one ground plane | One board; zones can be laid out freely | Backplane carries input power, 5 A relay buses and ground; local analog rails on each module |
| Safety / E-stop | One supervisor | One supervisor | Hard-wired E-stop and `SAFE_TRISTATE` daisy chain across the backplane; per-module RP2040 |
| Bring-up | New A4 board; all 24 bays at once; Rev-1 is throwaway learning | New A4 board; same | Rev-1 **is** module 1; add a backplane and two more copies |
| Re-spin cost | Whole A4 4–6 layer board with BGA | Whole A4 4-layer board | One module design (still built ×3) or the cheap backplane alone |
| 48–96 bays | Not workable (table §1, §2) | New, larger board each time | More slots, or a second backplane row; lanes segment per row |
| Robotics (P3) | Flattest surface, one fiducial frame | Same | Modules dowelled to one baseplate; one AprilTag per module, per-module homing (P3.2) absorbs offsets |
| Unit size | about A4 | about A4 | about `180 × 400 mm` (3 × ~120 mm modules + backplane) |

Rough cost, IC counts only (prices move, check at BOM time): an `iCE40HX4K-TQ144` is about $11 at qty 1, and ADG1414s
are several dollars each. The flat fabric's extra 14 CH446Q and ~21 ADG1414 cost roughly $100–150 per board. A BGA ECP5 also
needs BGA assembly. Modular adds a 2-layer backplane, three 80-pin connector pairs and a baseplate, roughly $30–60. Over
a 24-bay build A′ and B cost about the same; B's advantage is that a mistake costs one module or a backplane, not a
whole A4 board.

## Recommendation

*Original recommendation (2026-12-11). See [Decision state](#decision-state) for where it stands.*

**Choose B: three Rev-1 modules on a backplane, with a hierarchical fabric. Design Rev-1 as module 1 from the
start.**

- Drop **A (flat)**. Quadratic crosspoints, a BGA FPGA and the long-net penalty on every net rule it out, and it
  cannot reach 48–96 bays.
- **A′ and B** have the same electrical design. B wins on bring-up risk (Rev-1 hardware is not thrown away, and the
  24-bay board arrives one module at a time), on re-spin cost, and on scaling to 48–96 bays, which needs only more
  slots. A′ wins only on mechanical flatness and one fewer connector per cross-module path, and the twin says the
  connector is not the limit.

If B is chosen, the module and backplane look like this (to be confirmed in the twin, see Follow-ups):

- **Global lanes on the backplane:** 8 analog `GBUS` lanes (`ABUS_G*` in the twin) (CH446Q, `±6 V`, tapped directly by module pins so a
  cross-module path is still 2 switches, `130 Ω`), 2 `HV_GBUS` lanes (ADG1414, `±15 V`, instrument and output taps),
  2 open-drain lanes (CB3Q) for I2C/1-Wire across modules, and the power buses (since 2026-12-22 five of them, at `3 A`, with
  ground as plain connector pins: [power switch study](hardware/power-relay-study.md)).
- **Instruments sit on the backplane, not per module.** The bench has one scope and one AWG; the provisional
  `tessera-24` count of 12 scope and 6 AWG taps is not physical. Instrument taps reach any module through the
  global lanes. This also matches ADR-002's note that taps limit partitioning before bays do.
- **Digital nets across modules** use the analog global lanes or the OD lanes (fine for I2C, SPI and UART to a few MHz).
  There are no FPGA-to-FPGA links in Rev-1, so each module's crossbar stays at 24 pins and #31 is not made worse.
- **Power:** the backplane distributes 24 V input and the power relay buses; each module makes its own quiet analog
  rails. Ground pins are interleaved with the lanes (about 1 ground per 2 signals).
- **Control and safety:** each module keeps its RP2040 and INA219 I2C segment (the profile already repeats INA219
  addresses per module). The backplane carries a shared SPI or UART control bus, slot-ID straps, a wired-OR `FAULT`
  line, and a hard-wired E-stop / `SAFE_TRISTATE_N` chain that any module or the host can pull.
- **Connector:** about 80 pins, or about 92 with the 16 analog lanes chosen later (8 + 2 + 2 lanes, 7 instrument lanes, ~18 power-bus pins, 4 input-power pins, ~16
  ground pins, ~10 control pins). A 2-row 2.54 mm gold box header or a card edge both fit; choose in P1.1 alongside the bay contact.
- **2U tiles** cannot span two modules. Bay partners (`span_2u_partner`) are already inside one module, so
  ADR-003 open question 5 (direct tile-to-tile pins) is answered the same way in A′ and B.

## Impact on Phase 1 and Phase 3

| Issue | With B |
| :-- | :-- |
| #11 contact coupon | Unchanged. Add the backplane connector choice next to the bay contact choice. |
| #12 tile library | Unchanged. |
| #13 Rev-1 baseboard | Rev-1 becomes **module 1**: add the backplane connector, `GBUS`/`HV_GBUS`/OD global-lane taps (5 more CH446Q at 16 lanes, ~1 more ADG1414), slot-ID straps, E-stop/`SAFE_TRISTATE` chain, power entry through the backplane, and dowel holes. Rev-1 must still work alone (a stand-alone jumper or terminator). |
| #31 FPGA capacity | Decided once per module and never grows with bay count. Under A it would become a BGA ECP5 problem. |
| #14 firmware | Module addressing on the backplane bus; the host sees N modules; the E-stop chain is tested across modules. |
| #15 bring-up | Bring up one module as now, then a 2-slot backplane with a loopback module to measure cross-module R, C and crosstalk and calibrate the twin's lane model. |
| #20–23 robotics | Gantry travel covers about `400 mm` in X (one row of three) instead of A4. A one-row layout keeps 48 bays in one axis; 96 bays need two rows or a longer axis. Per-module fiducials make module-to-module placement error a calibration problem, not a tolerance stack. |

## Decision state

- **2026-12-11:** proposed B (above).
- **2026-12-12 (Roshan):** keep **both B and A′** and develop them in parallel; A (flat) is out. They share one
  electrical design (the hierarchical fabric), so the twin models both with one builder and differs only in the
  global-lane parameters. B's work (backplane, connector, module changes to #13) and A′'s work (A4 floorplan, on-board
  lanes) go on side by side until Roshan picks.
- **2026-12-13 (Roshan): B is chosen, A′ is parked.** See [Decision](#decision-2026-12-13).
- **Studio default profile:** still the flat provisional `tessera-24` for now; switching it is a
  [follow-up](#follow-ups). The dual-fan preset is hand-seated for the flat board. Loaded on `tessera-24-modular` it
  routes with no ERC errors, but its INA spreads across all three modules and takes 15 of the 16 global lanes, so the
  demo's numbers (INA reading, user guide, captured test fixtures, golden-circuit Studio column) would all move.
  Switching needs the preset re-seated module-locally first.

## Twin implementation (2026-12-12)

The hierarchical fabric is in `virtual-bench` and serves both builds:

- **`GlobalLaneModel`** (`spec.py`): lane counts (`num_abus` = 16 since the re-run, 8 before; `num_hv` = 2, `num_od` = 2), the lane trace inside
  each module and between modules, and the connector R/C/L per module crossing (zero for one board). Presets
  `BACKPLANE_LANES` (B) and `ONBOARD_LANES` (A′; its trace values are placeholders until the A4 floorplan sets them).
- **`build_hierarchical_board_spec(num_modules, lanes, profile_id=...)`**: N Rev-1 modules, each with its own
  12 ABUS, 4 BRIDGE, 2 HV_ABUS, 2 OD_BUS, FPGA crossbar and 2 RC banks, plus the global lanes `ABUS_G*`,
  `HV_ABUS_G*` and `OD_BUS_G*`. One bench's instruments (4 scope, 2 AWG, DMM) sit on the global lanes only.
  Profile **`tessera-24-modular`** is option B; option A′ adds its own profile with `ONBOARD_LANES`.
- **Router:** a pin reaches only its module's local lanes and the global lanes. Local lanes are tried first. A
  module's branch onto a global lane carries the connector. One FPGA per module: a digital net across modules rides a
  global lane from bridge pins `P6`–`P8`, because there are no FPGA-to-FPGA links.
- **Placer:** fills one module before the next, prefers the module that already holds a part's nets (also for RC
  banks), then swaps 1U bays between modules while that cuts fewer signal nets.
- **Studio:** the profile is selectable; the catalog serves `fabric`, `global_lanes` and `bay_modules`.

Results on the reference designs (`tessera-24-modular`, with the original 8 lanes; the 16-lane figures are in the
[re-run](#research-re-run-2026-12-12)):

| Design | Nets on local lanes | Nets on global lanes (instrument taps) | Fits with 6 / 8 / 12 lanes |
| :-- | ---: | :-- | :-- |
| dual-fan (2 Sub-CCTs) | 18 | 8 (3) | no / yes / yes |
| sensor + MCU + ADC | 5 | 3 (1) | yes / yes / yes |
| two-stage + buck | 6 | 1 (1) | yes / yes / yes |
| buck + op-amp | 2 | 0 | yes / yes / yes |

What this changes:

- **8 global analog lanes is the minimum, with no spare for the dual-fan design.** Three of its eight are the bench
  instruments, which can only reach the board through global lanes. 12 lanes (31 CH446Q instead of 25) would leave
  headroom; decide with #15's lane measurements.
- **A global lane is a long net.** It passes every module's switch banks: `199 pF` idle on the backplane model, more
  than a flat board's ABUS in the optimistic flat model. Cross-module nets, and every instrument tap, pay this.
  A module-local bus idles at `32 pF` in the same model.
- **Beyond 48 bays the global lanes must be segmented.** With one lane set across 12 modules the idle capacitance
  reaches `784 pF`. A 96-bay board needs lanes per row of modules plus a few row-to-row switches, the same hierarchy
  one level up.
- The op-amp check on `tessera-24-modular` (loop local, scope on a global lane): `22 %` overshoot at `Rf = 10 kΩ`,
  against `28 %` on Rev-1 and `46 %` on the flat board.

## Research re-run (2026-12-12)

The numbers above were redone after the research notes ([Jumperless](research/jumperless-lessons.md),
[similar projects](research/similar-projects.md)) became twin rules in PR 88
([fabric rules](designs/fabric-rules/README.md)): parallel path stacking (default preset `dc`: rails and DC feeds
only), the force/sense ERC rule and the per-board calibration table. Both builds, `tessera-24-modular` (B) and
`tessera-24-a4` (A′), were run through the same script sections ("Research re-run 1–6").

### Before and after

The re-run first recommended 12 lanes. Roshan then asked about more and chose **16** (2026-12-12); the "after"
columns are for 16.

| Quantity (24 bays) | Before (8 lanes) | After, B (modules + backplane) | After, A′ (one A4 board) |
| :-- | :-- | :-- | :-- |
| Global analog lanes | 8 (12 "for headroom") | **16** | **16** |
| CH446Q | 25 | 34, or **35** with the self-test ports | 34, or **35** with the self-test ports |
| Crosspoints | 2,532 | 3,564, or 3,836 with the self-test ports | 3,564, or 3,644 with the self-test ports |
| ADG1414 | 19 | 19 | 19 |
| Dual-fan: global lanes used (instrument taps) | 8 of 8 (3) | 8 of 16 (3); 8 spare, 2 of them reserved | same |
| Dual-fan INA Sub-CCT: lanes used | 22 | 24 (`GND_RETURN` on 3 paths) | 24 |
| Cross-module path R, 1 / 2 / 3 paths | `130 Ω` | `130 / 65 / 43 Ω` | `130 / 65 / 43 Ω` |
| Cross-module node C, 1 / 2 / 3 paths | `256 pF` (B), `240 pF` (A′), one path | `220 / 405 / 590 pF` | `204 / 373 / 541 pF` |
| Local path R and node C, 1 / 2 / 3 paths | `130 Ω`, `99 pF` | `130 / 65 / 43 Ω`, `99 / 163 / 227 pF` | same |
| Global lane idle C | `199 pF` (B), `185 pF` (A′) | `163 pF` | `149 pF` |
| Op-amp overshoot, loop local, scope on a global lane | `22 %` | `22.5 %` (`49 %` if signals were stacked) | `22.2 %` (`48 %`) |
| Op-amp overshoot, loop across modules (estimate) | `43 %` | `43 %` (`79 %` if signals were stacked) | `38 %` (`73 %`) |
| Golden reference resistors for the self-test | none | 4 (backplane + one per module) | 1 |
| Module connector (B only) | about 80 pins | about 92 pins | none |
| Dual-fan INA, first reading on the board | `+5.0 %` / `+4.4 %`, unexplained | `+3.8 %`, explained below; `+3.2 %` once settled | `+3.2 %`, explained below; `+3.2 %` once settled |

The flat board reads `28 %` (Rev-1 module) and `46 %` (flat 24) in the same op-amp check, unchanged. The lane idle C
falls at 16 lanes because the twin packs the chips the other way round there, so 10 chip banks hang on a lane instead
of 13; #15 has to confirm that on hardware.

### 1. Lane count: 16

| Global lanes | CH446Q (with self-test ports) | CH446Q on each analog pin | Spare lanes after the dual-fan | Connector, B |
| ---: | ---: | ---: | ---: | :-- |
| 8 | 25 (25) | 3 | 0 | about 80 pins |
| 12 | 31 (32) | 4 | 4 | about 86 |
| **16** | **34 (35)** | **4** | **8** | **about 92** |
| 20 | 41 (42) | 5 | 12 | about 98 |
| 24 | 44 (45) | 5 | 16 | about 104 |

- CH446Q chips are 8 × 16, and each module already has 16 local lanes (12 ABUS + 4 BRIDGE). The chip count steps at
  9, 13, 17 and 21 global lanes. From 12 to 16 costs one more chip per module; from 16 to 20 costs seven more.
- The dual-fan INA Sub-CCT uses 8 global lanes. With 8 on the board nothing is left to stack a cross-module net, to
  keep the router's two reserved lanes (`reserve_global_lanes`), or to put both inputs of a differential pair on the
  same kind of lane (see the INA finding). With 16, 8 are spare: 2 reserved, 6 usable.
- **Why not 20:** every analog pin of a module hangs on one chip per 8 lanes it can reach. 12 and 16 global lanes both
  mean four chips per pin; 20 means a fifth, which loads every net, local ones included. The twin does not model that
  pin loading, so its overshoot figures would be optimistic above 16. Nothing in the repo needs more than 16.
- Per module that is 11 CH446Q instead of Rev-1's 6, so #13's global-lane taps cost 5 more CH446Q (the first study
  said about 4).
- B's connector grows by 8 lane pins and 4 grounds, from about 80 to about 92 pins. A′ pays only spine width
  (16 traces instead of 8).
- The flat fabric's 44 CH446Q and 36 ADG1414 compare with 35 and 19 now, not 25 and 19. The hierarchical fabric still
  wins on the FPGA, on local-net parasitics and on scaling, which were the reasons to drop the flat one.
- 48 and 96 bays at 16 lanes: 67 and 133 CH446Q, with one lane set idling at `322 pF` and `640 pF`. Segmenting the
  lanes beyond 48 bays still applies.

### 2. Path stacking: for DC only, and it needs spare lanes

- Stacking divides R by the number of paths and adds one whole lane of capacitance per path, so `R·C` stays about
  the same (`29 → 26 → 26 ns` for a cross-module net on B). It fixes DC drops, not bandwidth.
- The default `dc` preset stacks only rails, ground returns and DC feeds. On the dual-fan it stacks `GND_RETURN` on 3
  local lanes (`130 → 43 Ω`, `86 → 258 pF`) and uses 2 more local lanes; 27 local and 8 bridge lanes stay free on
  either build, well over the 25 % spare the Jumperless note asks for.
- Signals must stay on one path. With every signal on two paths the op-amp check goes from `22 %` to `48 %`
  overshoot on a local loop and to `73–79 %` on a loop across modules.
- A stacked cross-module net costs two or three global lanes and `373–590 pF`. That is acceptable for a DC feed and
  is one reason for the spare lanes.

### 3. Force/sense taps and the golden reference resistor

Hardware asks from the fabric rules (§5), counted on the instrument plane (scope ×4, AWG ×2, plus the DMM force and
GND taps the router already uses, which the twin's chip count leaves out):

| Addition | Ports | Extra CH446Q at 8 lanes | Extra CH446Q at 12 or 16 lanes |
| :-- | :-- | :-- | :-- |
| Kelvin sense tap for the DMM/SMU | 1 on the instrument plane | 0 | 1 |
| Golden reference resistor (two terminals on reserved crosspoints) | 2 on the instrument plane | 0 | 1 |
| Both, with the DMM and GND taps counted | 11 instrument ports | 0 (25 in all) | 1 (32 at 12 lanes, **35** at 16) |
| B only: a golden resistor on each module, so a module can self-test alone | 2 per module | 0 | 0 |

- Above 8 lanes the instrument plane grows from one CH446Q to two. That is the only extra chip, on either build.
- B needs four reference resistors (Rev-1 is module 1 and must test itself without a backplane); A′ needs one. The
  two module ports fit in the chips a module already has.
- The Kelvin sense tap stays on the backplane or the spine with the instruments, so it adds no connector pins.

### 4. The dual-fan INA reading on the module builds

PR 88 found that the first INA reading (`temp_s1`, averaged 6–8 ms after power-up) is `+5.0 %` high on B and `+4.4 %`
on A′ with 8 lanes, against `+0.14 %` on the flat board, with or without stacking. With 16 lanes the twin's global
lane is lighter and the same readings are `+3.8 %` and `+3.2 %`. The figures below are the 8-lane ones the finding
was traced with; the 16-lane ones are in brackets. Two effects add up, and only the second differs
between boards:

1. **Static, the same on every board.** The INA reference pin is one switch hop (`65 Ω`) away from the lane its
   buffer regulates, and the difference stage pulls `(VCM − VREF) / 20 kΩ` through that hop. That is `+4 mV` at 6–8 ms
   and `+7 to 8 mV` once the `2.5 V` common-mode reference has settled: `+3.2 %` of the smallest reading (`251 mV`) and
   `+0.6 %` of the largest (`1.34 V`).
2. **Settling, module builds only.** The two INA inputs sit behind `1 kΩ` filter resistors. The common-mode reference
   charges with `τ = 7.6 ms`, so at 6–8 ms it is still rising at about `130 V/s`, and each input lane draws `C·dV/dt`
   through its resistor. On a module build the placer puts one filter leg next to the reference buffer in another
   module, so one input stays on a local lane (`110 pF`) and the other rides a global lane (`236 pF` on B, `219 pF` on
   A′; [`200` and `183 pF`]). The drops differ by about `16 µV`, times the INA gain of 666: about `+11 mV` on B and
   `+9.5 mV` on A′ [`+7.9` and `+6.4 mV`], which is the whole difference between the builds. It decays with the reference (`+3.8 mV` at 15 ms, `+0.5 mV` at 31 ms),
   which matches the later readings (`+1.2 %`, then `+0.7 %`, the same as the flat board).

Checked in ngspice (`--ina`): with the reference's `1 µF` cut to `10 nF` so it settles before the reading, the flat
board, B and A′ all read `258.99 mV` (`+3.19 %`), identical to four digits. Balancing the two input lanes by hand
(a one-off edit of the deck) brings B from `+5.0 %` to `−0.8 %`.

What it means:

- It is not a difference between B and A′, and not a reason against the module-style fabric. Any hierarchical fabric
  has two kinds of lane, and a differential pair split across them sees unequal capacitance.
- **The flat board's `+0.14 %` is partly luck.** There the settling term is about `−4 mV` (the thermocouple tap net
  loads the positive side) and cancels the static `+4 mV` in the first reading. The ADR-003 exit check (INA within
  1 %) passes on that cancellation for `temp_s1`.
- Fixes, in order: keep both nets of a differential pair on the same kind of lane (a router rule, which needs spare
  global lanes, which 16 lanes provide); stack the reference-pin net or sense it at the pin (halves or removes the
  static term); and take the first reading after the reference has settled.

### 5. Does the choice between B and A′ change?

No. Both builds share every switch count, the lane count and the stacking behaviour. A′ comes out slightly ahead on
the lane itself (`149` against `163 pF` idle, `38 %` against `43 %` overshoot on a loop across modules, one golden
resistor instead of four, no 92-pin connector), and all of that is inside the uncertainty of the lane estimates that
#15 will measure. B's case (Rev-1 is module 1, cheap re-spins, more slots for 48–96 bays) is unchanged.

Follow-ups from the re-run (not filed):

- Router: a matched-pair hint so a differential pair's nets take lanes of the same kind.
- Fabric rules: flag an op-amp-driven reference pin that feeds a resistive load through a switch hop (the static term
  above is not caught by `FORCE_SENSE_SHARED`).
- Dual-fan: re-check the ADR-003 INA criterion with the reference settled.
- Count the DMM, GND, Kelvin and golden-reference ports in the twin's instrument plane, and model the pin loading
  of several CH446Q on one pin.
- #83: size the backplane connector for 16 analog lanes (about 92 pins).

## Follow-ups

Shared (both builds):

1. ~~Twin: module-aware fabric~~ and ~~placer module preference~~: done (above).
2. Measure a cross-module lane on hardware (#15: 2-slot backplane or on-board lane test) and replace the
   `GlobalLaneModel` estimates.
3. ~~Decide the global lane count~~: **16**, Roshan, 2026-12-12 (see [Research re-run](#research-re-run-2026-12-12)). Revisit only if
   #15's lane measurements or a design larger than the dual-fan say otherwise.

Option B (three modules on a backplane):

4. Backplane and module connector: #83 (pinout, lane count, E-stop chain, power entry, loopback test module).
5. #13 now designs Rev-1 as module 1 (global-lane taps for both builds; connector footprint, slot ID and E-stop chain for B).

Option A′ (one board): **parked** (2026-12-13). The design note, script and `tessera-24-a4` profile stay as the fallback.

After the pick (B, 2026-12-13):

6. Make `tessera-24-modular` Studio's default 24-bay profile: re-seat the dual-fan preset so each amplifier loop
   stays inside one module (or seat it with the import placer), re-check the INA reading on the modular board,
   re-capture the web test fixtures and the user-guide screenshots, then switch `DEFAULT_STUDIO_PROFILE`. Keep the flat
   `tessera-24` selectable as the record of the first study.
7. #20 (gantry): size X travel for one row of three modules (about `400 mm`), per the Phase 3 row of the table in
   [Impact on Phase 1 and Phase 3](#impact-on-phase-1-and-phase-3).

## Global-lane budget check (2026-12-15)

The 16 global analog lanes are shared buses that every global-capable module endpoint (41 per module) and every
instrument reaches, so they are strictly non-blocking up to 16 nets that need one, board-wide, and no routing can
fit a 17th. The worst case is 65 such nets (Clos's per-module conditions would ask for 81 or 41 lanes); the
dual-fan needs 8. With the router's new rip-up pass a sticky net no longer holds a global lane it does not need, so
the 16 are reachable in practice. The lanes do not grow with the module count while cross-module demand does: at
the dual-fan's density 16 lanes cover about 5 to 8 modules, which keeps the existing "segment the lanes beyond 48
bays" follow-up. Details and the check (`virtual_bench/lane_budget.py`): [rip-up and reroute](designs/rip-up-reroute/README.md).

## Alternatives considered

- **A. One board, flat fabric:** rejected above.
- **A′. One board, hierarchical fabric:** a good electrical design. **Parked on 2026-12-13** as the fallback if
  backplane mechanics or the E-stop chain turn out worse than expected in #15. The module schematic carries over
  unchanged.
- **Cables instead of a backplane** (ribbon between modules): no backplane PCB, but uncontrolled ground return and
  crosstalk on analog lanes, and nothing to register the modules mechanically for the gantry. Not recommended past a
  bench test.
