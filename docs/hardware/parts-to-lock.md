# Parts to lock before sizing the module and backplane

- **Date:** 2026-12-14
- **Scope:** the 24-bay build of [ADR-004](../ADR-004-24-bay-board-build.md) option B: three Rev-1 modules
  (`3D + 3A + 2P` each) on a backplane, profile `tessera-24-modular`.
- **Rule (Roshan, 2026-12-14):** the board outline comes last. Every part that sets a dimension is fixed first, and
  the module and backplane size falls out of them.
- **What this is:** a checklist pulled from the ADRs, the roadmap, `spec.py`, the router, issues #11-#17, #31 and
  #83, the MCU slot study ([PR 131](../research/mcu-sub-board.md)) and the board concept render. It changes no
  decision. Items marked *estimate* are this note's own rough numbers, to be replaced by datasheets or the coupon.

## How to read the table

Each part or group says which dimension it drives:

| Code | Dimension |
| :-- | :-- |
| **W** | Module width, along the backplane (the module's power-zone and digital-zone edges) |
| **D** | Module depth, from the digital-zone edge (MCU slot) to the power-zone edge (backplane) |
| **E** | Length needed along one edge (a connector or a row of panel parts) |
| **L** | Layer count and stack-up |
| **Z** | Height: above the board (tiles, relays, gantry clearance) or below it (bottom-side parts, contact tails, standoffs) |
| **BP** | Backplane length or depth |

Status is **Decided** (Roshan's decision, recorded in a doc), **Direction** (chosen but not yet written into the ADR or
issue that owns it), or **Open**.

## The parts

### Bays and tiles (set the bay grid, which sets most of W and D)

| Part / group | Status | Current choice or options | Source | Drives |
| :-- | :-- | :-- | :-- | :-- |
| Bay count and zones per module | Decided | `3D + 3A + 2P` per module, 3 modules; count stays a profile parameter | ADR-001 §1, ADR-004 | W, D |
| Bay pitch and rows | Decided in the twin, not on hardware | Signal bays 25 mm apart, power bays 35 mm, rows 35 mm apart (`_MODULE_*_LAYOUT` in `spec.py`). Pockets 22 × 30 mm (signal) and 30 × 30 mm (power) incl. bezel, so the bay grid is about **76 × 100 mm** | `spec.py`, `scripts/one_board_a4.py` | W, D |
| 1U tile size | Decided | 18 × 18 mm | ROADMAP 1.2, #12 | W, D |
| **2U tile size** | **Open (conflict)** | ROADMAP says 36 × 18 mm, but partner bays are 25 mm apart, so a 2U tile that reaches both bays' contacts needs about **43 mm** (25 + 18). Either 2U grows to 43 mm, or partner bays move closer | ROADMAP 1.2, board concept finding | W (pocket and bezel layout of partner pairs) |
| **Bay contact** (spring leaf vs short pogo) | **Open** | SMT spring-leaf fingers or short SMT pogo pins, 30-50 gf/pin, < 50 mΩ over 100+ cycles; picked on the P1.1 coupon | #11, ROADMAP 1.1 | Z (contact height, tails under the board), D/W (contact pattern inside 18 mm) |
| **Contacts per bay** | **Open** | Signal pins: 8 per signal bay, 6 per power bay. Fixed pads: D = `VDD_DIG`, `GND`; A = `VPOS`, `VNEG`, `GND`; P = `VIN_PWR`, `PGND`. Still undecided: a contact for the tile ID chip (`AT21CS01` 1-Wire) and the analog-bay tile config line (ADR-003 open question 4). Each adds a contact to the pattern | ADR-001 §1, ADR-003 §4a, #11, #14 | Pocket size, so W and D |
| Power-bay contacts | Decided (rating) | `POWER_CONTACT` 5 A / ±40 V, 12 mΩ; part not chosen | ADR-001 table | Power pocket size, D |
| Tile retention magnet | Direction | Ø6 × 2 mm N52, about 600 gf preload; magnets per tile and position not set | ROADMAP 1.1, #11 | Z (magnet depth in the pocket), pocket layout |
| Keying | Open (part of #11) | Asymmetric/polarity keying, 180° reversal impossible | #11 | Pocket shape |
| Tile height | Decided: no fixed limit | Each tile records its height; project tiles and blades are tallest; "the matrix can be raised and lowered" | ADR-003 §4b, §6 | Z (gantry, rack-sled height later) |
| Tile ID chip | Decided (part) | `AT21CS01` 1-Wire EEPROM on tiles, cells, blades and MCU cards | ROADMAP 1.2, ADR-003 | Needs one contact per bay (see "Contacts per bay") |

### Fabric and logic (set the support area, bottom-side load and layer count)

| Part / group | Status | Current choice or options | Source | Drives |
| :-- | :-- | :-- | :-- | :-- |
| Analog crosspoints | Decided | `CH446Q` (8 × 16, LQFP-44, 10 × 10 mm body), ±6 V. **12 per module**: 6 Rev-1 local + 5 for the 16 global lanes + 1 for the MCU slot's 8 analog lines. 2 more on the backplane for the instrument plane (38 in all) | ADR-001 A1, ADR-004 §1/§3, PR 131 | W/D (support area or bottom side under the analog zone), Z (bottom side) |
| Global analog lanes | Decided | 16 `ABUS_G` + 2 `HV_ABUS_G` + 2 `OD_BUS_G` | ADR-004 (2026-12-12) | Connector pin count, so E and BP |
| HV lanes | Decided | `ADG1414` (octal SPST, ±15 V; TSSOP-24 or 4 × 4 mm LFCSP). About 5 per module, 19 in the build | ADR-001 A1, ADR-004 | Small area |
| Open-drain switches | Decided (family) | `SN74CB3Q` FET switches for `OD_BUS0-1` and the OD global lanes; exact part not chosen | ADR-001 §1 | Small area |
| **FPGA** | **Direction** | `LFE5U-25F` caBGA-256 (14 × 14 mm, 0.8 mm), 24 bay pins + 32 slot lines, about 120 of 197 IO. **#31 is still open on GitHub and ADR-001 still names the iCE40HX4K-TQ144**; neither has been updated | PR 131, #31, ADR-001 A2 | L (6 layers), W/D (BGA plus escape keep-out next to the digital zone) |
| Supervisor MCU | Decided | One `RP2040` per module (QFN-56, 7 × 7 mm, plus QSPI flash and crystal); also the debug probe for the MCU slot | ROADMAP 1.3, ADR-004, PR 131 | Small area |
| Layer count | Direction | Module: **6 layers** (BGA escape, second clean analog ground). Backplane: 2 layers. **#13's title still says 4-layer** | PR 131, ADR-004 | L, cost |
| On-board R/C decade banks | Decided (values), parts open | `RC0`, `RC1`, each 4 R (100 Ω-100 kΩ) × 4 C (100 pF-100 nF), 1 %; switching parts not chosen | ROADMAP 1.3, `spec.py` | Area in the analog zone |
| Golden reference resistor | Decided | One per module (self-test alone) and one on the backplane | ADR-004 §3 | Tiny |

### Power, protection and telemetry (the least settled group, and the biggest area unknown)

| Part / group | Status | Current choice or options | Source | Drives |
| :-- | :-- | :-- | :-- | :-- |
| **Power relays** | **Decided** (Roshan, 2026-12-22, [study](power-relay-study.md)) | **20 MOSFET switches + 2 sense switches per module**: back-to-back `CSD88537ND` with a `VOM1271` driver, ±40 V, 3 A continuous / 5 A short peaks, about 2,000 mm², about 2.3 mm tall. Fallback: TE Axicom IM relay. The twin still models 48 crosspoints (2 bays × 4 pins × 6 buses) until its own PR lands | ADR-001 table, `router.py` (`POWER_BUSES`) | W/D (likely the single largest area item), Z (relay height) |
| Relay drivers | Decided (part) | `VOM1271` photovoltaic driver per switch, LED drive not chosen; gate hold-off to be measured on the P1.1 coupon | ROADMAP 1.3 | Area |
| **Per-bay eFuse** | **Open (part family needs a check)** | Docs say `TPS229xx`. *Check:* the TPS229xx parts are low-voltage load switches (about 5.5 V max), which fit `VDD_DIG` only. Analog bays need +15 V and **−15 V** switching, power bays up to 40 V. A negative-rail switch and a 40 V eFuse family are still to pick | ADR-001 §1, ROADMAP 1.3, #13 | Area per bay (up to 2 per analog bay) |
| **Per-bay current monitor** | **Open (part check)** | Docs say `INA219`. *Check:* INA219's bus input is 0-26 V, so it cannot sit on the −15 V rail or a 40 V power bay; analog bays need two channels or a different sense scheme, power bays a higher-voltage part (INA226/INA228 class). Jumperless users also report a low-current offset (calibrate in #15) | ADR-001 §1, jumperless-lessons | Area, I2C addresses per module |
| Power entry | Decided (architecture) | 24 V into the backplane, distributed to each module through the backplane connector; each module makes its own rails | ADR-004 | BP (input connector, input eFuse) |
| **Module regulators** | **Open (parts)** | Needed per module: quiet linear ±12-15 V for the analog pads (`VPOS`/`VNEG`), ±6 V for the CH446Q, ±15 V for the ADG1414, 3.3 V for digital bays, FPGA 1.1 V core + 2.5 V aux + 3.3 V IO, RP2040 3.3 V, 3.3 V and 5 V for the MCU slot (through an eFuse), relay coil or gate supply. The A′ note sketched one ±15 V converter, then per-region LC filters and LDOs | ADR-001 A1, PR 131, one-board-24 note | W/D (support area), Z (inductors), thermal |
| Power relay buses on the backplane | Decided | 6 buses at 5 A (`PWR_VIN/VOUT/PGND/LOAD/AUX0/AUX1`) | ADR-004, #83 | BP (copper width), connector pins (about 18) |

### Connectors, instruments and mechanics (set the edges and the backplane)

| Part / group | Status | Current choice or options | Source | Drives |
| :-- | :-- | :-- | :-- | :-- |
| MCU slot header | Decided | 2 × 32 right-angle shrouded 2.54 mm box header, keyed, on the digital-zone edge: about 81 mm of pins, 89 mm with the shroud, plus 10-15 mm of card keep-out in depth (or none if the card overhangs the baseplate) | PR 131 §7 | E (digital edge ≥ ~90 mm), D (+10-15 mm) |
| **Backplane signal connector** | **Open** | About 92 contacts (16 + 2 + 2 lanes, 7 instrument lanes, ~18 power-bus pins, 4 input-power pins, ~16 grounds, ~10 control). As a 2-row 2.54 mm box header it is 117 mm of pins, ~124 mm with the shroud: **too long for a 120 mm edge**. Options: 3-row 2.54 mm (DIN 41612 type C, 96 contacts), 2.0 mm pitch 2-row (~92 mm), card edge, two IDC ribbon headers, or a ~130 mm module | ADR-004, #83, board concept, rack concept | E (power edge), D, BP |
| **Backplane power connector** | **Open** | Either inside the signal connector (2 A contacts, 3 per 5 A bus) or separate (Mini-Fit class or screw terminals), which Roshan is open to if the lanes go on ribbon | #83, rack concept | E, BP |
| **Mating style** | **Open** | Coplanar right-angle pair with all boards flat on one baseplate (drawn in the concept render), backplane under the modules, or ribbon + power cable. ADR-004 advises against cables past a bench test (crosstalk, no mechanical registration) | ADR-004 alternatives, board concept, #83 | D, Z, BP, baseplate |
| **Host link** | **Open** | One USB-C per module (as Rev-1) or one hub on the backplane | board concept, #14 | E (a USB-C on each module edge or none), BP |
| **Instrument connectors** | **Open** | 4 scope + 2 AWG + DMM (with Kelvin sense) tap once on the backplane. SMA or BNC not chosen. BNC needs about 15 mm per jack, SMA about 8-10 mm | ROADMAP 1.3, ADR-004, #83 | BP (edge length and depth) |
| E-stop / `SAFE_TRISTATE_N` chain | Decided (function) | Hard-wired, fail-safe pull-down through every module and the host; switch part and where it sits not chosen | ADR-004, #83 | BP (small) |
| Slot-ID straps | Decided | Straps on the backplane per slot | ADR-004, #83 | Connector pins (in the ~10 control) |
| **Board thickness and standoffs** | **Open** | Flatness for the gantry's ±0.2 mm: 1.6 mm FR4 sags ≤ 0.05 mm only with supports ≤ 40 mm apart; 2.0 mm allows ~51 mm. The A′ note picked 2.0 mm on a ~50 mm grid; nothing chosen for modules | one-board-24 note, #20 | Mounting-hole grid inside the module (holes must fall between bay rows), Z |
| Baseplate and dowels | Decided (function) | Rigid baseplate, dowels per module, one AprilTag per module; material and dowel size open | ADR-004, #83 | Hole positions, Z |
| Twin module pitch | Placeholder | `MODULE_PITCH_MM = 100` in `spec.py` sets the backplane lane length (8 pF per pitch); the concept render used 120-128 mm | `spec.py`, board concept | Must be updated once W is known |

## What the outline looks like with today's numbers

A rough stack-up of what is fixed, so the open items have something to move:

- **Width (W):** the bay grid is about 76 mm wide. The FPGA, supervisor and the CH446Q column need to sit beside it
  (short wires to the bays), which the concept render put at about 120 mm in all. The backplane connector then has to
  fit inside W: a DIN 41612 C96 or a 2.0 mm 2-row header fits 120 mm, a 2-row 2.54 mm header does not.
- **Depth (D):** the bay grid is about 100 mm deep. Add the MCU slot header and card keep-out (10-15 mm) on the digital
  edge and the backplane connector (roughly 10-15 mm for a right-angle part) on the power edge, so **about 130-140 mm**.
- **The unknown that could move both:** the 48 power relays per module. As an *estimate*, 48 sealed 5 A
  electromechanical relays take roughly 200 mm² each with drivers, about 9,600 mm²: more than the whole bay grid
  (about 7,600 mm²) and 15 mm tall. Back-to-back MOSFET switches would take roughly a third of that and lie flat.
  This one choice could add 30-60 mm to a module.

## What to lock next, in order

1. **Power relay technology and matrix size.** It is the biggest area and height unknown and nothing else depends on
   it, so it can be settled now in the twin. *Recommendation:* first check in the twin whether every power pin really
   needs all 6 buses (run the dual-fan, KEY_N_DOCK power sheet and the golden circuits with each pin limited to, say,
   VIN/VOUT/PGND/LOAD and see what stops routing). Then choose back-to-back MOSFET switches with isolated gate drive
   over electromechanical relays: flatter, smaller, no coil power, and they fit the gantry. Keep relays only if the
   ±40 V bidirectional blocking or the 15 mΩ target cannot be met. **Decided 2026-12-22** after the
   [power switch study](power-relay-study.md): the four-bus limit breaks the dual-fan demo, but a direct link between
   partner bays cuts 48 switches to 20 + 2 and still routes everything. `CSD88537ND` pairs at 3 A continuous, about
   2,000 mm² per module.
2. **Bay contact, contacts per bay and the 2U width (#11).** They set the pocket, so the grid. *Recommendation:*
   keep the 25 / 35 mm grid (every preset and the twin use it), set **2U = 43 × 18 mm** and design partner pairs as one
   long pocket that also registers a 1U tile at each end; add one contact per signal bay for the `AT21CS01` ID line
   and use it as the shared tile config line too (answers ADR-003 open question 4). Pick spring leaf or pogo on the
   coupon, and record the contact's height and tail depth.
3. **Backplane connector and mating style (#83, with #11).** *Recommendation:* a **DIN 41612 type C, 96-way,
   3-row 2.54 mm** right-angle plug on the module and a straight socket on a coplanar backplane. It takes all ~92 pins
   with 4 spare, its pin row is about 79 mm (about 95 mm overall with fixing flanges; check the vendor drawing), and
   its contacts are rated about 2 A and 20 mΩ, so 3 per 5 A bus matches the ~18 power-bus pins already counted. It
   is a standard backplane part, registers the modules mechanically, and stays the same 2.54 mm family as the MCU
   slot header so #11 can qualify both. Keep ribbon for a bench test only, as ADR-004 says.
4. **Protection, telemetry and regulator parts.** *Recommendation:* replace the `TPS229xx` / `INA219` placeholders
   with parts that cover each rail: a low-voltage load switch for `VDD_DIG`, a positive and a negative switch for
   the analog `VPOS`/`VNEG` pads, a 40 V-class eFuse for the power bays, and a monitor that can read the −15 V rail
   and 40 V (INA226/INA228 class, or one monitor per rail). Then pick the regulator chain (one ±15-18 V converter per
   module, LC filter, LDOs for ±15 V and ±6 V; 1.1 / 2.5 / 3.3 V for the ECP5). This sets the support column's area
   and the tallest parts after the relays.
5. **Formalise the FPGA (#31) and the layer count (#13).** Already chosen in PR 131, so this is paperwork:
   *Recommendation:* close #31 with "option C: `LFE5U-25F` caBGA-256" in an ADR-001 amendment, and update #13's title
   and body from "4-layer, iCE40HX4K" to "6-layer, ECP5".
6. **Host link and instrument jacks.** *Recommendation:* one USB hub on the backplane with one upstream USB-C (the
   host sees three supervisors; no USB-C on module edges, which keeps the edges for the two connectors), and SMA
   jacks on the backplane for the 7 instrument taps (half the edge of BNC; SMA-to-BNC leads are cheap).
7. **Board thickness, standoff grid and dowels.** *Recommendation:* 1.6 mm modules with supports at most 40 mm
   apart, placed in the gaps between bay rows (or 2.0 mm if the grid cannot reach that), and two dowels per module
   on the baseplate.
8. **Then the outline:** module W and D, the backplane length (3 × module pitch plus the instrument and power-entry
   area), and update `MODULE_PITCH_MM` and the `BACKPLANE_LANES` trace values in `spec.py` so the twin's lane
   capacitance matches the real pitch.

Items 1, 4 and 5 need no hardware and can start now. Items 2 and 3 are the P1.1 coupon (#11) and go together.

## Sources

- [ADR-001](../ADR-001-architecture-baseline.md) (Rev-1 baseline, A1 hybrid fabric, A2 FPGA),
  [ADR-003](../ADR-003-passive-tiles.md) (tile heights, ID chip, open questions),
  [ADR-004](../ADR-004-24-bay-board-build.md) (option B, 16 lanes, connector, power, mechanics),
  [ROADMAP](../ROADMAP.md) 1.1-1.6.
- [MCU slot study](../research/mcu-sub-board.md) (slot header, ECP5, 6 layers),
  [Jumperless lessons](../research/jumperless-lessons.md) (CH446Q and INA219 notes),
  [one-board note](../designs/one-board-24/README.md) (pocket sizes, flatness table),
  [rack concept](../concepts/rack-design-library.md) (ribbon and power cable).
- `virtual-bench/virtual_bench/spec.py` (bay layout, `MODULE_PITCH_MM`, `BACKPLANE_LANES`, RC banks) and
  `virtual-bench/virtual_bench/router.py` (`POWER_BUSES`, power pin to bus edges).
- Issues #11, #12, #13, #14, #15, #17, #31, #83.
- CH446Q package: [LCSC C109471](https://www.lcsc.com/product-detail/C109471.html). DIN 41612 type C 96-way
  ratings (2 A, 20 mΩ): [RS 251-419](https://uk.rs-online.com/web/p/din-41612-connectors/0251419).
  ADG1414 packages: [Analog Devices](https://www.analog.com/en/products/adg1414).
