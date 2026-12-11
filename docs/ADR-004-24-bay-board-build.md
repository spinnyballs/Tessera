# ADR-004: How to Build the 24-Bay Board (One Board vs. Three Modules on a Backplane)

- **Status:** Proposed. **Decision owner: Roshan.** This ADR recommends an option; it becomes Accepted once Roshan picks one.
- **Date:** 2026-12-11
- **Issue:** #70 (also touches #13, #14, #15, #20, #31)
- **Related:** [ADR-001](ADR-001-architecture-baseline.md) (Rev-1 fabric, FPGA A2), [ADR-002 §4](ADR-002-design-import-subcct-pipeline.md#4-board-size-is-a-parameter-board-profile) (board profiles), [ADR-003](ADR-003-passive-tiles.md) (loop-local passives, open question 5)
- **Numbers:** `python virtual-bench/scripts/adr004_board_build.py --fpga` reproduces every twin figure below.

---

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

A hierarchical 24-bay board needs about **30 CH446Q** (3 × (6 Rev-1 + ~4 for the global-lane taps)) and about **15
ADG1414**. Every module keeps Rev-1's local bus capacitance. The fabric grows linearly: at 96 bays it needs about 120
CH446Q, against 672 for a flat board.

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
| dual-fan | 20 of 28 | 15 (8 signal, 4 data, 3 power; one is the I2C bus) |
| sensor + MCU + ADC | 6 of 9 | 3 (1 signal, 2 data) |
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
| Crosspoints / switch ICs (24 bays) | 5,364 / 44 CH446Q + 36 ADG1414 | ~870 per module, ~30 CH446Q + ~15 ADG1414 total | same as A′ |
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

**Choose B: three Rev-1 modules on a backplane, with a hierarchical fabric. Design Rev-1 as module 1 from the
start.**

- Drop **A (flat)**. Quadratic crosspoints, a BGA FPGA and the long-net penalty on every net rule it out, and it
  cannot reach 48–96 bays.
- **A′ and B** have the same electrical design. B wins on bring-up risk (Rev-1 hardware is not thrown away, and the
  24-bay board arrives one module at a time), on re-spin cost, and on scaling to 48–96 bays, which needs only more
  slots. A′ wins only on mechanical flatness and one fewer connector per cross-module path, and the twin says the
  connector is not the limit.

If B is chosen, the module and backplane look like this (to be confirmed in the twin, see Follow-ups):

- **Global lanes on the backplane:** 8 analog `GBUS` lanes (CH446Q, `±6 V`, tapped directly by module pins so a
  cross-module path is still 2 switches, `130 Ω`), 2 `HV_GBUS` lanes (ADG1414, `±15 V`, instrument and output taps),
  2 open-drain lanes (CB3Q) for I2C/1-Wire across modules, and the 6 power relay buses at `5 A`.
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
- **Connector:** about 80 pins (8 + 2 + 2 lanes, 7 instrument lanes, ~18 power-bus pins, 4 input-power pins, ~16
  ground pins, ~10 control pins). A 2-row 2.54 mm gold box header or a card edge both fit; choose in P1.1 alongside the bay contact.
- **2U tiles** cannot span two modules. Bay partners (`span_2u_partner`) are already inside one module, so
  ADR-003 open question 5 (direct tile-to-tile pins) is answered the same way in A′ and B.

## Impact on Phase 1 and Phase 3

| Issue | With B |
| :-- | :-- |
| #11 contact coupon | Unchanged. Add the backplane connector choice next to the bay contact choice. |
| #12 tile library | Unchanged. |
| #13 Rev-1 baseboard | Rev-1 becomes **module 1**: add the backplane connector, `GBUS`/`HV_GBUS`/OD global-lane taps (~4 more CH446Q, ~1 more ADG1414), slot-ID straps, E-stop/`SAFE_TRISTATE` chain, power entry through the backplane, and dowel holes. Rev-1 must still work alone (a stand-alone jumper or terminator). |
| #31 FPGA capacity | Decided once per module and never grows with bay count. Under A it would become a BGA ECP5 problem. |
| #14 firmware | Module addressing on the backplane bus; the host sees N modules; the E-stop chain is tested across modules. |
| #15 bring-up | Bring up one module as now, then a 2-slot backplane with a loopback module to measure cross-module R, C and crosstalk and calibrate the twin's lane model. |
| #20–23 robotics | Gantry travel covers about `400 mm` in X (one row of three) instead of A4. A one-row layout keeps 48 bays in one axis; 96 bays need two rows or a longer axis. Per-module fiducials make module-to-module placement error a calibration problem, not a tolerance stack. |

## Follow-ups (if B is accepted)

1. **Twin: module-aware fabric** (`spec.py`, `router.py`): per-module ABUS/BRIDGE/HV/OD, a `GBUS` fabric class with
   connector parasitics, and instruments on the global lanes. Then update the `tessera-24` profile to the real fabric
   and taps (#70 exit criterion).
2. **Placer and partitioner:** prefer keeping a Sub-CCT inside one module, and charge a cost per global lane. Re-run
   the table in §4 and fix the lane count (8 is the current estimate).
3. **New P1 issue: backplane and module connector** (pinout, lane count, E-stop chain, power entry, loopback test
   module), after #13's schematic has the connector footprint.
4. Update ROADMAP Phase 1/3 and #13/#20 text to the module build.

## Alternatives considered

- **A. One board, flat fabric:** rejected above.
- **A′. One board, hierarchical fabric:** a good electrical design. Keep it as the fallback if backplane mechanics or
  the E-stop chain turn out worse than expected in #15. The module schematic carries over unchanged.
- **Cables instead of a backplane** (ribbon between modules): no backplane PCB, but uncontrolled ground return and
  crosstalk on analog lanes, and nothing to register the modules mechanically for the gantry. Not recommended past a
  bench test.
