# One-board 24-bay build (ADR-004 option A′)

- **Status:** **Parked (2026-12-13).** Roshan chose the three-module build (ADR-004 option B); see
  [ADR-004 Decision](../../ADR-004-24-bay-board-build.md#decision-2026-12-13). This note, `one_board_a4.py` and the
  `tessera-24-a4` profile stay as the fallback if #15's backplane bring-up goes badly. No more A′-only work until then.
  Before the pick, both builds were developed in parallel (2026-12-11 to 2026-12-13); the figures below are from that
  work.
- **Issue:** #70. **Decision record:** [ADR-004](../../ADR-004-24-bay-board-build.md).
- **Numbers:** `python virtual-bench/scripts/one_board_a4.py --png floorplan.png` (from the repo root; `--no-spice`
  skips ngspice). Every figure below comes from that script. The assumptions sit at the top of the script.

## What option A′ is

The same hierarchical fabric as option B, on one A4 PCB:

- three Rev-1 module regions, each with its own local fabric (12 ABUS, 4 BRIDGE, 2 HV_ABUS, 2 OD, its own 24-pin
  FPGA crossbar, 2 RC banks), unchanged from Rev-1;
- global lanes joining the regions: 16 analog `GBUS` (8 before the ADR-004 re-run) (CH446Q, `±6 V`), 2 `HV_GBUS` (ADG1414, `±15 V`), 2 open-drain
  lanes (CB3Q) and the 6 shared `5 A` power relay buses;
- the bench instruments (4 scope, 2 AWG, DMM) on the global lanes only.

The module region is one KiCad hierarchical sheet placed three times. That sheet is the Rev-1 sheet (#13), so the
schematic, firmware and twin model are shared with option B. What differs is copper instead of connectors.

## 1. Floorplan

![A4 floorplan](a4-floorplan.png)

| Item | Value |
| :-- | :-- |
| Board | `297 × 210 mm` (A4 landscape), 4 layers, `6 mm` edge keep-out |
| Module regions | Rev-1 bay frame copied 3×, side by side, `95 mm` pitch (backplane build: about `120 mm`) |
| Bay area | top `111 mm` of the board: D row, A row, P row, the same rows as Rev-1 |
| Gap between regions | `19 mm` (standoffs, local vertical routing) |
| Support strip | bottom `85 mm`: per-region RP2040 + INA219 I2C + analog rails; centre: USB hub, E-stop, watchdog, instrument SMA taps, 24 V entry, eFuses, relay drivers |
| Fabric placement | bottom side, under the bays: FPGA under the D row, CH446Q / ADG1414 / RC banks under the A row |

Bay pockets are assumed `22 × 30 mm` (signal) and `30 × 30 mm` (power), which fit Rev-1's bay pitch. 24 bays and
the support strip fit A4 with room to spare. The widest the pitch can go is about `104 mm` (`--pitch` to try it).

**Fabric on the bottom side.** Putting the switch ICs under their own bays keeps local ABUS runs as short as Rev-1's
and keeps the top surface flat for the gantry. It needs double-sided assembly and has to be checked against the
bay contact chosen in P1.1 (#11): through-hole contact tails would collide with bottom-side parts. If the contact is
through-hole, the fabric moves into the support strip and local buses get about `60–90 mm` longer. Whichever
placement Rev-1 (#13) uses, A′ should copy it, so that the module sheet's layout can be replicated too.

## 2. Global lanes on one PCB

**Routing.** The 16 `GBUS` and 2 `HV_GBUS` lanes run as a spine on an inner layer, in the gap between the A row and
the P row, and pass under every analog bay. Each module region taps the spine with its own switches, so there are no
stubs and no connector. The 2 OD lanes run the same way along the D/A gap. Recommended stack-up: L1 bays and signals,
L2 solid ground, L3 spine and local buses, L4 bottom-side fabric and power. Keep a ground guard trace or `3W`
spacing between `HV_GBUS` (`±15 V`) and the `GBUS` lanes.

**Instruments sit at the centre of the spine**, under module region 1, so the farthest tap is about `115 mm`
away instead of the full `240 mm`.

| Lane | Length | Trace term in the twin |
| :-- | ---: | ---: |
| Rev-1 local ABUS | – | `8 pF` |
| Global lane, one A4 board | `240 mm` spine | **`40.8 pF`** (`240 mm × 0.12 pF/mm` + `3 × 4 pF` taps) |
| Global lane, backplane (ADR-004 §3 estimate) | stubs + backplane + connector | `55 pF` |

Sweep of the trace capacitance per mm (it depends on width and stack-up): `0.08 → 31 pF`, `0.10 → 35 pF`,
`0.12 → 41 pF`, `0.14 → 44 pF`. The OD lanes come out at about `28 pF`, far below I2C's `400 pF` limit.

**What it does to the op-amp test** (`sim_opamp_matrix_parasitics`, 10× non-inverting stage, `Rf = 10 kΩ`):

| Net | Summing-node C | Peaking | Step overshoot |
| :-- | ---: | ---: | ---: |
| Local net (Rev-1 module) | 114.5 pF | 3.1 dB | 28 % |
| Cross-module, backplane | 161.5 pF | 5.1 dB | 43 % |
| **Cross-module, one A4 board** | **147.3 pF** | **4.5 dB** | **38 %** |

The one-board lane is a little better than the backplane lane (about 5 points less overshoot), because there are no
stubs from the taps out to a connector. It is still much worse than a local net. The conclusion of ADR-004 holds for
both builds: the extra length, not the connector, is the main cost, and keeping a Sub-CCT inside one module region is
what matters. The placer work in option B's thread applies to A′ unchanged.

## 3. Power and ground without connectors

- **One 24 V entry** in the support strip, with the input eFuse and the relay drivers next to the P row.
- **The 6 shared power relay buses** are `6 mm` 2 oz pours along the bottom edge of the P row. Over `225 mm` that is
  about `9 mΩ` and `46 mV` at `5 A`. A backplane needs 2 contacts per bus per crossing (12 power pins per connector)
  and its worst path is about `20 mΩ`, `99 mV`.
- **Analog rails:** one `±15 V` converter for the board, then a per-region LC filter and LDOs in each module
  region (the Rev-1 sheet's local rails), so regions do not share ripple.
- **Ground:** one solid L2 plane, no splits. The 5 A return current flows in the PGND pour between the P row and
  the support strip, away from the analog spine, which runs on the far side of the P row. Separation comes from
  placement, as on Rev-1.

## 4. Safety and E-stop on one board

There is no daisy chain to break, so the safety path is simpler than option B's:

- **`SAFE_TRISTATE_N` is one copper net** to all three FPGAs, the ADG1414 and CH446Q reset pins, the relay driver
  enables and the bay eFuse enables. A pull-down makes it fail safe: a cut trace, an unpowered supervisor or a pressed
  E-stop all read as "safe".
- **The E-stop button** connects with one 2-pin connector, a normally-closed loop. Any of the three RP2040s, the
  watchdog or the host (through the USB hub) can pull the net.
- **`FAULT` is one wired-OR net.** There are no slot-ID straps. Each copy of the module sheet gets its index from
  two resistor straps on sheet pins, so all three regions run identical firmware, the same as in option B.
- **Keep three RP2040s**, one per module region, behind an on-board USB hub. One bigger MCU (for example an
  RP2350B with 48 GPIO) could run the whole board, but that breaks sheet and firmware reuse with Rev-1 and option B.
  It is not worth it for a few dollars.

## 5. Surface for the robot gantry (P3)

- **One flat surface and one fiducial frame**: three fiducials on the board corners, plus one per module region for
  local correction. Gantry travel is `297 × 210 mm` instead of about `400 mm` in X for option B.
- **Board sag** under a tile insertion (about `6 N`, modelled conservatively as a point load on a one-bay-wide
  strip):

  | Board | 40 mm span | 60 mm | 100 mm | Largest standoff spacing for ≤ `0.05 mm` sag |
  | :-- | ---: | ---: | ---: | ---: |
  | 1.6 mm FR4 | 0.048 mm | 0.163 mm | 0.757 mm | 40 mm |
  | 2.0 mm FR4 | 0.025 mm | 0.084 mm | 0.387 mm | 51 mm |
  | 2.4 mm FR4 | 0.014 mm | 0.048 mm | 0.224 mm | 61 mm |

  An unsupported A4 board would eat the whole `±0.2 mm` repeatability budget (#20). **Use a 2.0 mm board on
  standoffs at about a 50 mm grid, in the gaps between bay rows and module regions,** to a machined baseplate that
  also carries the gantry. Bottom-side parts must stay under the standoff height. Option B has the same sag problem
  per module, but over shorter spans.

## 6. Bring-up plan

A′ does not have to bring up all 24 bays at once. Two ways, recommended one first:

1. **Rev-1 first, then A4 (recommended).** Build Rev-1 (#13) as planned. It proves the contacts, the module sheet and
   its layout on a small board, and a mistake costs a small board. Then copy the sheet and its layout three times onto
   the A4 board.
2. **A4 first, staged population.** Order the A4 board with only module region 0, the support strip and the global
   lanes populated. Regions 1 and 2 stay unpopulated (left out of the PCBA BOM). Region 0 then *is* Rev-1. This saves
   one board spin, but a layout mistake in region 0 costs an A4 re-spin.

Either way, the A4 bring-up steps are:

1. Power entry, eFuses, rails; E-stop and `SAFE_TRISTATE_N` reach every region (all three regions read safe with the
   button pressed, the supervisor unpowered and the watchdog expired).
2. Module region 0 = the Rev-1 bring-up checks (#15).
3. Global lanes with only region 0 populated: measure lane C and crosstalk on the bare spine, and calibrate the
   twin's on-board lane model (the `0.12 pF/mm` assumption).
4. Populate region 1: cross-region checks (R, C, crosstalk, op-amp step through a global lane against the 38 %
   twin figure).
5. Populate region 2: all 24 bays, run the dual-fan design across regions.

## 7. Cost compared with option B

These are relative figures. Check a JLCPCB quote at P1 time, because prices move.

- **Saved:** the backplane PCB, three ~80-pin connector pairs and the module mounting (ADR-004 estimate: about
  `$30–60` per 24-bay build), plus the 12 power contacts per connector.
- **Same:** switch ICs (34 CH446Q and 19 ADG1414 at 16 global lanes, 25 at the original 8, from the shared twin model), three FPGAs, three RP2040s, the bays. The PCB area is about
  the same (`0.062 m²` for A4 against three ~`120 × 160 mm` modules).
- **Added:** double-sided assembly if the fabric goes on the bottom; a thicker 2.0 mm board; and the risk that any
  re-spin is a whole A4 board with 44 fabric ICs on it. Staged population (§6) limits how many ICs are lost on a
  bad first spin.
- **Scaling:** 48 or 96 bays need a new, larger board (about A3 for 48 bays, with a tighter support strip), where option B adds modules.

## 8. How A′ differs in the twin

The shared hierarchical fabric model is built in option B's thread (`GlobalLaneModel`,
`build_hierarchical_board_spec`). A′ becomes one more profile on it:

| Twin item | `tessera-24-a4` (A′) | `tessera-24-modular` (B) |
| :-- | :-- | :-- |
| Fabric | hierarchical, 3 module regions, 34 CH446Q + 19 ADG1414 (16 global lanes) | same |
| Global lane model | `A4_LANES` (from `ONBOARD_LANES`): no connector; stub `50 mm × 0.12 = 6.0 pF` per region, run `45 mm × 0.12 = 5.4 pF` per pitch, so **`28.8 pF`** of trace per lane | `BACKPLANE_LANES`: 8 pF stub, 8 pF run, 1 pF / 20 mΩ / 5 nH connector per module, `43 pF` per lane |
| A routed A0 → A6 net | `239.8 pF` total | `256.0 pF` total |
| Bay positions | `95 mm` module pitch | `100 mm` |
| Instruments | on the global lanes, at the spine centre | on the global lanes, on the backplane |
| E-stop / safety | single net (the twin already models one E-stop) | chain across modules (same in the twin) |
| Placer / partitioner | same module preference; the cross-region lane is slightly cheaper | same |

The shared model counts the tap switch capacitance per switch, so its lane figures differ from the hand estimate in §2
(which folds `4 pF` per tap into the trace term); the comparison between the builds is the same.

Select it in Studio or with `TESSERA_BOARD_PROFILE=tessera-24-a4`; it is built by `build_tessera24_a4_board_spec()`
in `spec.py` (`A4_LANES`, `A4_MODULE_PITCH_MM`).
The profile stays selectable but is not the default. Studio's default is still the flat provisional `tessera-24`
until it moves to the chosen `tessera-24-modular` (ADR-004 follow-up 6).

## Open questions

1. Bay contact (#11): through-hole tails decide whether the fabric can go on the bottom side.
2. Rev-1 layout (#13): A′ copies it, so it should be laid out as a replicable block (fabric under its own bays,
   power entry and control at one edge).
3. The `0.12 pF/mm` lane figure is an estimate; measure it in bring-up step 3.
4. JLCPCB PCBA size and double-sided assembly limits for a `297 × 210 mm` board: check at P1 quote time.
