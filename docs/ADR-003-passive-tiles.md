# ADR-003: Passive Tiles and Loop-Local Passives

- **Status:** Accepted (PR #62); §4b stackable loop adapters added in a follow-up PR
- **Date:** 2026-12-10
- **Scope:** Tile library (Phase 1.2 hardware), virtual-bench twin (`spec.py`, `design_map.py`, `partitioner.py`, `placer.py`, `subcct_deck.py`, `erc.py`), Studio Design tab, Phase 3 swapper
- **Related:** [ADR-001](ADR-001-architecture-baseline.md) (tile schema, fabric), [ADR-002](ADR-002-design-import-subcct-pipeline.md) (import pipeline, dual-fan findings), check deck in [`designs/passive-tiles/`](designs/passive-tiles/README.md)

---

## Context

ICs become tiles, but an imported design is mostly resistors and capacitors. The dual-fan reference
design has 24 `PASSIVE` parts against 16 tiles. Today the placer puts each passive in one of two places:

- an on-board **RC bank** (`RC0`…, switched decades `100 Ω`–`100 kΩ`, `100 pF`–`100 nF`) when the value
  is a decade, or
- a **`PASSIVE_RC_PAIR`** tile (fixed `2R + 2C`, eight pins) in an analog bay.

Both reach their nets through the CH446Q matrix. Each routed node gets about `65 Ω` per switch and
`100–115 pF` of bus and switch capacitance (from the dual-fan S1 matrix deck). On the dual-fan design
that breaks the thermocouple INA: on the board the temperature reads `55–71 %` low and fan 2 never
starts (ADR-002 §8).

A reduced ngspice model of that INA ([`ina_matrix_check.cir`](designs/passive-tiles/ina_matrix_check.cir))
separates the two effects:

| Matrix effect on the INA loop | Result |
| :-- | :-- |
| Switch R only (`2 × 65 Ω` in series with `RG = 150 Ω`) | Gain `666 → ~357`, output **`46 %` low** |
| Bus C only (`~110 pF` per node) | No change |
| Both | `46 %` low **and** a sustained oscillation |
| Loop kept on one tile, only `IN±`, `REF`, `OUT` routed | Within `1 %` of ideal, quiet |

So the low reading is mostly a DC gain error from switch resistance in series with a small gain
resistor. The oscillation is a second effect that needs R and C together. Both go away when the loop's
passives sit next to the amplifier instead of on the matrix.

Roshan's proposal (2026-12-10): a 1U tile can hold four passive components, each routed out on its own
or combined; the parts should be **through-hole in sockets** so they can be changed for off-the-shelf
values; and **SMT variants** can serve precision and low-impedance needs.

## Decisions

### 1. Three homes for a passive, chosen per part

| Home | What goes there | Path to the net |
| :-- | :-- | :-- |
| **Loop-local** (on the amplifier's tile, §4) | Passives inside an amplifier's feedback loop or setting its gain | Copper on the tile; never the matrix |
| **Passive tile** (§2, §3) | Filters, dividers, pull-ups, bias, timing parts outside a loop | Bay pins through the matrix |
| **RC bank** (existing) | Decade values that tolerate the matrix | On-board switches |

A part is **loop-local** when it is in the same strongly connected component as an amplifier's
inverting input in the partitioner's signal-flow graph and touches that input, the amplifier's output,
or a node between them (summing node, gain network, compensation). The partitioner already finds these
loops (ADR-002 §5); this adds a rule about where their parts may sit.

A non-loop passive is still **matrix-sensitive** when its value is below `100 ×` the routed series
resistance (about `13 kΩ` for a two-switch ABUS route) and it sets a ratio or gain. Studio warns and
suggests a loop-local or SMT home (§3) for those.

### 2. Through-hole socketed passive tiles are the baseline

Passive tiles are `1U-Passive` (`18 × 18 mm`), analog bays only. Digital bay pins go through the FPGA's
active buffers and cannot carry a passive; power-zone passives (bulk capacitors, snubbers, load
resistors) are out of scope here and listed under open questions.

**Sockets.** Each component position is a pair of machined-pin receptacles (Mill-Max 0305-style
press-fit sleeves) that take leads of `0.38–0.64 mm`: standard `¼ W` axial resistors, ceramic and film
capacitors, small radial electrolytics. Each position has holes at `2.54`, `5.08` and `7.62 mm`
pitch so axial parts can stand or lie flat and radial parts sit at their own pitch. Positions are
numbered and polarity-marked (square pad = `A` / `+`).

**Four positions per tile.** Eight bay pins give four independent two-terminal parts, which also fits
the `18 × 18 mm` area with standing axial parts.

**Socket parasitics** (estimate: `~5 mm` lead plus sleeve per side): `~10 mΩ`, `~5–10 nH`, `~1 pF`.
These are small next to one matrix route (`130 Ω`, `>100 pF`), so the twin adds them to the tile pin
and nothing else changes.

**Value range on a THT tile.**

| | Range | Why |
| :-- | :-- | :-- |
| R | `10 Ω`–`10 MΩ` | Below `10 Ω` the matrix's `130 Ω` dominates; above `10 MΩ` leakage and bus C dominate |
| C | `100 pF`–`100 µF` | Below `~100 pF` the routed node's own `~110 pF` swamps it (parts `≤ 2 pF` are already `PARASITIC`); above `100 µF` the part is too tall |
| L | signal-level only, `≤ 25 mA` | The CH446Q limit; power inductors stay power-zone tiles |
| Voltage | caps `≥ 16 V` on ABUS (`±6 V`), `≥ 25 V` on `HV_ABUS` (`±15 V`) | Zone ceilings from ADR-001 Rev-1.1 |
| Height | `≤ 12 mm` above the tile | Robot gripper and camera clearance (§6) |

Electrolytics are polarized; Studio shows the polarity per position and ERC checks the routed DC
direction (new `CAP_POLARITY`).

**Tile variants** (same PCB family, different copper):

| Variant | Positions | Pins used | Use |
| :-- | :-- | :-- | :-- |
| **PT-Q4 Quad** | 4 independent two-terminal | 8 | Any mix of R/C/L. Supersedes `PASSIVE_RC_PAIR` (a PT-Q4 loaded `R, R, C, C`) |
| **PT-S4 Strap** | 4, each with a 3-way jumper on its `B` end: own pin, bay `GND` pad, or common node `M` (on its own pin) | 2–8 | Series, parallel, dividers, RC low-pass to ground, star networks; ground returns use the bay `GND` pad, not a matrix pin |
| **PT-G4 Ground** | 4, each from a pin to the `GND` pad | 4 | Filter caps, pull-downs, divider bottoms |

Combining parts inside the tile (PT-S4) rather than on the matrix saves pins and routes, and keeps the
internal node off the bus. Combining on the matrix (two tile pins on one bus) still works for ad-hoc
changes, at the cost of one bus and `130 Ω` plus `~110 pF` on the joined node.

Pin order keeps one `A` terminal on each of `P1`, `P6`, `P7`, so any position can reach the
`HV_ABUS` lanes.

### 3. SMT passive tiles for precision and low impedance

Fixed-value SMT tiles use the same variants with soldered parts and no sockets. Studio picks SMT
over THT when a part:

- needs tolerance `< 1 %` or matched ratios (INA difference stage, bridge, precision divider:
  `0.1 %` thin film or a matched array such as LT5400),
- is below about `100 Ω` or sits in a current path where the socket's few `nH` matters,
- is a C0G capacitor below `~1 nF` where the socket's `~1 pF` is a percent-level error, or
- sits on a loop-local tile that is itself SMT (§4).

SMT tiles carry their values in the optional `AT21CS01` 1-Wire ID EEPROM already planned for P1.2,
alongside the AprilTag, so the bench reads them instead of trusting a label. They are stocked as a
small kit: E12 decades for the common topologies, plus tiles made for a design when Studio's bill
says so. THT tiles carry the same EEPROM; Studio writes the values it asked for, and the check in §5
confirms them.

### 4. Loop-local passives live on the amplifier's tile

Passive tiles never hold loop-local parts. Instead the analog IC tiles gain passive positions wired
on the tile:

- **Op-amp loop tile** (`2U` THT, `1U` SMT): one or two op-amps, and per channel `Rf`, `Cf`,
  `Rg` (to a pin or the `GND` pad) and `Rin` positions wired to `OUT` / `IN−` / `IN+`. Only the
  circuit's inputs and outputs use bay pins. Covers inverting, non-inverting, TIA and integrator
  stages. The existing `OPA172_OPAMP` and `LM358_DUAL_OPAMP` tiles stay for buffers and for designs
  whose loop is already outside the IC.
- **INA tile** (`2U`): a quad op-amp (OPA4172 class) as a 3-op-amp INA, with `RF1`, `RF2`, `RG` in
  sockets and `RD1`–`RD4` as an SMT matched set (ratio matching sets CMRR). Pins: `IN+`, `IN−`,
  `REF`, `OUT`.

A 2U carrier spans a bay and its `span_2u_partner`, which the board profile already models, so these
need no new fabric.

### 4a. IC tiles with pre-soldered, switch-selected passives

Roshan's follow-up (2026-12-10): IC tiles carry several pre-soldered values per position and a
switch picks one. This is a variant of the loop tiles in §4, not a replacement for sockets: it
covers the common values without touching parts, and sockets stay for everything else.

**Layout.** Each switched position has up to four pre-soldered SMT parts (for example `Rf` = `1 k`,
`10 k`, `100 k`, `1 M`), each in series with one switch pole. Turning on more than one pole puts
them in parallel, so four parts give up to fifteen values. One socket position in parallel stays
free for a value the set does not have.

**Where the switch sits in the loop matters less than what it is in series with.** Checked on the
dual-fan INA with an analog switch on the tile (`9.5 Ω`, `16 pF` each side, ADG1414-class), no bus:

| Switch in series with | Gain vs ideal | Oscillation |
| :-- | --: | :-- |
| `RF1`/`RF2` (`49.9 kΩ`), output side | `0.0 %` | none |
| `RF1`/`RF2`, summing-node side | `0.0 %` | none |
| `RG` (`150 Ω`), both ends | `−11 %` | none |

On the tile there is no `~110 pF` bus, so the switch alone does not destabilize the loop; the risk is
only the series resistance against a small resistor. Rule: a switch may sit in series with a part
whose value is at least `100 ×` the switch's on-resistance; below that (gain resistors of an INA,
current shunts), use an integrated programmable-gain part (PGA or digitally set INA) instead of
switching the resistor.

**Two switch types:**

| | DIP switch (manual) | Analog switch (bench-driven) |
| :-- | :-- | :-- |
| On-resistance / C | `~50 mΩ` / `~2 pF` | `1–10 Ω` / `10–35 pF` |
| Signal range | any | its supplies (`±15 V` for ADG1414-class) |
| Who sets it | the user, from Studio's load sheet | Studio, the AI tuning loop, the fuzzer |
| Bay needs | nothing new | a control line to the tile (see below) |
| Read back | measured, not read (§5) | read from the switch's register |
| Phase | P1.2, with the first IC tiles | after the bay control line exists |

**DIP first.** It is cheap, has no on-resistance worth modelling, and needs no change to the bay.
The analog-switch version is what lets the AI loop sweep gain or bandwidth without a swap, so it is
worth doing, but analog bays have no digital control line today. The options are a shared tile
configuration bus on a spare power-pad position (I²C or the `AT21CS01` 1-Wire line the ID EEPROM
already needs) or one bridge pin per analog bay given up for it; the choice belongs to P1.1 (bay
connector) and is listed under open questions.

**Studio records and shows the setting.** Each selectable tile in a project carries a `config`
(position → chosen value and the switch bits). The placer picks the setting whose value is within the
part's tolerance, falling back to the socket. The load sheet (§5) draws the DIP switch with the levers
to set. Before ENERGIZE, the passive check measures the selected network through the tile pins (for
a feedback network, a small-signal gain from the AWG to a scope tap with the amplifier on its own rail)
and blocks if the setting reads wrong. For analog-switch tiles Studio writes the setting itself and
reads it back.

**Twin.** `TileDef` gains `options`: per position, the values and the switch model (`DIP_SWITCH` or
an analog-switch `SwitchModel`), so matrix and ideal decks include the switch's R and C.

### 4b. Stackable loop adapters keep IC tiles universal (preferred)

Roshan's follow-up (2026-12-10): putting loop passives on the IC tile (§4) makes every IC tile
design-specific, so the library would need a version per topology. Correct: on-tile sockets fix the
values problem but not the topology problem. The fix is to split the two:

- **Universal IC tile.** The IC tile has no loop passives. Besides its bay pins, it brings every IC
  pin up to a **stack header** on its top face. Used without an adapter it is the tile we have today.
- **Loop adapter.** A single-footprint board that seats on top of the IC tile and carries the loop
  passives and the topology (inverting, non-inverting, TIA, integrator, Sallen-Key, 3-op-amp INA).
  The loop's internal nodes (summing node, gain network) stay on the adapter; only the circuit's
  inputs and output go down to the bay pins and the matrix. The adapter takes no bay.

**Stacking contacts are negligible, the matrix is not.** Checked with
[`ina_stack_check.cir`](designs/passive-tiles/ina_stack_check.cir): the dual-fan INA on a universal
quad op-amp tile, all seven resistors on the adapter, each op-amp pin crossing one stacking contact,
the output still leaving through the bay and matrix to a scope tap.

| Case | Contact per pin | Gain vs as drawn | Settled ripple |
| :-- | :-- | --: | --: |
| As drawn | — | — | < 1 nV |
| Pogo stack (`POGO_CONTACT` in `spec.py`) | `30 mΩ`, `2.5 nH`, `1.5 pF` each side | `0.00 %` | < 1 nV |
| Worn spring contact | `100 mΩ`, `10 nH`, `5 pF` | `0.00 %` | < 1 nV |
| Deliberately pessimistic | `1 Ω`, `30 nH`, `15 pF` | `+0.002 %` | < 1 nV |
| Loop through the matrix (today, [`ina_matrix_check.cir`](designs/passive-tiles/ina_matrix_check.cir)) | `130 Ω`, `~110 pF` per node | `−46 %` | `6 mV pp`, sustained |

The op-amp model is the one-pole macro from the dual-fan deck. A real OPA172 has more phase lag near
`10 MHz`, so the absolute margins will be smaller, but the comparison holds: the matrix adds two orders
more series resistance and capacitance than a stack contact.

**Standard footprints.** Adapters key to a **header class**, not to a part: `OPAMP1` (single,
SOIC-8 pinout), `OPAMP2` (dual), `OPAMP4` (quad), `INA` (integrated INA with `RG` pins). Each class
fixes the top-header pinout, so one adapter works on any IC tile of that class (OPA172 or LM358 on
`OPAMP2`, OPA4172 on `OPAMP4`). The header carries every IC pin plus `GND`, `VPOS`, `VNEG` and the
ID line. A 2U adapter may span a bay and its `span_2u_partner` to join two 1U IC tiles, but the
default for multi-amp loops (the INA) is a quad op-amp tile under one adapter.

**Contacts and retention.** Spring pads on the IC tile's top face and flat gold pads under the
adapter, the same `POGO_CONTACT` part used tile-to-bay, so the twin needs no new contact model.
Retention uses the tiles' chamfered magnet scheme, sized weaker than the bay's hold, so lifting the
adapter never lifts the IC tile.

**Height and the Phase 3 robot.** Adapter board `1.6 mm` plus parts lying flat: the whole stack stays
under the `12 mm` limit from §2. The robot treats an adapter as its own pick: a vacuum or top pick on
the adapter (which the weaker magnets allow), then a separate pick for the IC tile if it also changes.
The AprilTag moves to a tile edge (already required in §6) so a seated adapter does not hide it; each
adapter has its own tag on its top face.

**ID chip.** Each adapter carries an `AT21CS01` on the stack header's ID line, shared 1-Wire with the
IC tile's own ID chip (each has a unique ROM ID). The bench reads the whole stack before ENERGIZE:
tile, adapter class, topology, and for SMT adapters the values. A missing or wrong-class adapter blocks
ENERGIZE.

**Values.** An adapter is socketed THT (§2 ranges) or SMT (§3 rules), and may use §4a switches. The
INA adapter keeps `RD1`–`RD4` as an SMT matched set with `RF1`, `RF2`, `RG` socketed.

**Studio.** The load sheet shows each stack as bay → IC tile → adapter (class, topology, ID) →
positions and values. The placer seats a loop's amplifier on a universal tile of the right header
class and its loop-local passives on an adapter on that tile; the matrix deck models each loop pin
as one `POGO_CONTACT` instead of a routed net. A design whose loop topology has no adapter gets a
generic socketed adapter for that class (positions between every pair of header pins it needs) or
is flagged for a custom adapter.

**Where this leaves §4 and §4a.** The stackable adapter is the default home for loop-local passives.
The combined loop tiles of §4 become optional (SMT-only builds where a single board is cheaper), and
§4a's switched values move onto adapters.

### 5. Studio tells the user what to insert and checks it

For every passive and loop tile, the Design tab gets a **load sheet**: bay, position, value,
tolerance, part type, polarity, jumper settings (PT-S4), and an orderable E-series value when the
design value is not one. Before ENERGIZE, Studio runs a **passive check** through the matrix with the
DMM/SMU tap: resistance per position (two-wire, matrix R subtracted) and a charge-time capacitance
estimate. A position more than tolerance + `2 %` off, or a jumper that reads wrong, blocks ENERGIZE
like an ERC error. This catches the wrong part in a socket, which is the main risk of swappable
parts.

### 6. The Phase 3 swapper moves tiles, not components

The robot picks whole tiles. It does not insert leaded parts: lead forming and alignment into
sleeves is unreliable, and part-level automation is not worth its cost at this stage. Unattended runs
use pre-loaded tiles from the storage tray (an inventory of common values and topologies in THT or
SMT); the passive check (§5) runs after each swap. Two layout rules follow for P1.2: parts stay below
`12 mm` and away from the pick surface, and the AprilTag goes on a tile edge or a small lid so parts
do not hide it.

### 7. How the twin models passive tiles

Code changes are follow-up work, not part of this ADR.

- **`spec.py`:** `PT_Q4`, `PT_S4`, `PT_G4` `TileDef`s (`1U-Passive`, `±15 V` pins), a `header_class`
  on IC tiles and `AdapterDef`s for loop adapters (§4b), optional combined loop tiles
  (`OPAMP_LOOP_2U`, `INA_3OA_2U`), and a `SOCKET_THT` parasitic model (`10 mΩ`, `1 pF`, `7 nH`).
- **`design_map.py`:** a `loop_local` flag on passives (§1 rule), and a `prefer_smt` flag from the
  §3 rules.
- **`partitioner.py`:** a loop's amplifier and its loop-local passives form one unit (already true
  for loops; this pins them to one tile rather than one Sub-CCT).
- **`placer.py`:** replace the fixed `_PAIR_SLOTS` with per-variant position tables; pack
  ground-referenced parts onto `GND`-pad positions; seat loop-local passives on a loop tile; keep RC
  banks for decade values that are not loop-local or matrix-sensitive.
- **`subcct_deck.py`:** in `matrix` mode, nodes inside a tile are plain nodes with socket parasitics,
  not back-annotated routes.
- **`erc.py`:** `LOOP_PASSIVE_ROUTED` (warning: a loop-local passive on the matrix),
  `PASSIVE_MATRIX_RATIO` (warning: §1 sensitivity), `CAP_POLARITY`, `PASSIVE_VALUE_RANGE`.
- **Studio:** load sheet and passive check (§5).

## Dual-fan check (`tessera-24`)

Today, from `partition_design` and the placer on `main`:

| Sub-CCT | Analog bays | What uses them | RC banks | Loop passives on the matrix |
| :-- | :-- | :-- | :-- | :-- |
| S1 | 8 | 3 × OPA172, LM358, 4 × `PASSIVE_RC_PAIR` | 6 | INA `RF1`, `RF2`, `RG`, `RD1`–`RD4` |
| S2 | 3 | current-sense amp, OPA172, `PASSIVE_RC_PAIR` | 6 | TIA `Rf`, `Cf` |

With this ADR (hand count, not yet run through the placer):

| Sub-CCT | Analog bays | What uses them | RC banks | Loop passives on the matrix |
| :-- | :-- | :-- | :-- | :-- |
| S1 | 5 | INA tile (2U), LM358, 2 × PT-S4 (the two reference dividers with their `1 µF` caps on `GND`) | 3 (thermocouple filter) | none |
| S2 | 3 | current-sense amp, op-amp loop tile (2U) for the TIA | 6 (anti-alias filters) | none |

With stackable adapters (§4b, hand count):

| Sub-CCT | Analog bays | What uses them | RC banks | Loop passives on the matrix |
| :-- | :-- | :-- | :-- | :-- |
| S1 | 4 | quad op-amp tile + INA adapter, LM358, 2 × PT-S4 | 3 | none |
| S2 | 2 | current-sense amp, OPA172 tile + TIA adapter | 6 | none |

With combined loop tiles analog bays drop from 11 to 8; with adapters, to 6. In both cases the Sub-CCTs still fit the `9A` budget, leaving room for the
anti-alias filters to move from banks to two PT-S4 tiles if bank values turn out too coarse. The
PASSIVE_RC_PAIR tiles today are mostly half-empty because their R and C slots are fixed; any-part
positions and `GND`-pad returns account for most of the saving.

## Consequences

- **Positive:**
  - The dual-fan INA should behave on the board as it does in simulation; the matrix check deck
    shows loop-local placement within `1 %` of ideal, against `46 %` low today.
  - Off-the-shelf THT parts make value changes a minute's work without new PCBs; SMT tiles cover the
    cases where sockets are not good enough.
  - Fewer analog bays per design, and fewer matrix nets.
- **Trade-offs:**
  - More tile types to design in P1.2 (three passive variants in THT and SMT, two loop tiles).
  - Swappable parts can be the wrong part; the pre-energize passive check is required, not optional.
  - The robot cannot change a value on its own; unattended sweeps need pre-loaded tiles.
  - The loop rule moves tile choice for op-amp stages into the importer, which needs testing on more
    designs than the dual-fan.

## Deferred: passive side-strip bays

Kept as an idea, not implemented (Roshan, 2026-12-10). A board could add **passive-only bays**: a
strip of simpler, cheaper bays beside the analog bays, with no rails, no INA219/eFuse and no FPGA
buffering, each joined to its neighbouring analog bay by a few short direct pins that bypass the
matrix. A passive tile seated there would be loop-local to the amplifier next to it without a combined
carrier (§4), and would not use up an analog bay. Revisit once real imported designs show how many
passive tiles they use per Sub-CCT. Until then passive tiles stay in analog bays, on Rev-1 and on
`tessera-24`.

## Open questions

1. Is `12 mm` part height compatible with the Phase 3 gripper and camera? Depends on P3.1.
2. Power-zone passive tile (bulk capacitors, snubbers, load resistors through the `5 A` relay pins)?
3. FPGA- or switch-programmable passive banks (option 3 from the project chat) for sweeps without
   swaps. Revisit after the RC banks have hardware data.
4. Bench control line for analog-switch tiles (§4a): a shared tile configuration bus on a spare
   power-pad position, or a bridge pin per analog bay? Decide in P1.1 with the bay connector.
5. Should the 24-bay board give each analog `span_2u_partner` pair a few direct tile-to-tile pins, so
   a separate passive tile next to an amplifier could be loop-local without a combined carrier?
