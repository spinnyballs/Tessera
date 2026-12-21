# ADR-003: Passive Tiles and Loop-Local Passives

- **Status:** Accepted (PR #62); §4b loop-part options and project tiles added in PR #64; **implemented in the
  twin and Studio** (sub-phase 0.11, issue #65, see [Implementation](#implementation-011-issue-65)). One follow-up open: the settled
  dual-fan INA reading is `+3.2 %` high (reference-pin switch hop, see the end of Implementation)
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
| L | signal-level only, `≤ 15 mA` (10 mA design limit) | The CH446Q limit; power inductors stay power-zone tiles |
| Voltage | caps `≥ 16 V` on ABUS (`±6 V`), `≥ 25 V` on `HV_ABUS` (`±15 V`) | Zone ceilings from ADR-001 Rev-1.1 |
| Height | no fixed limit (the matrix can be raised and lowered); recorded per tile | Robot Z planning (§6) |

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

### 4b. Where loop parts go: options and recommendation

Roshan's follow-ups (2026-12-10) worked through this in steps. The short version: keep every IC tile
the same for every design, put the loop parts on a separate small board that sits **on top of** the IC
tile (not in another bay and not on the matrix), and have a person assemble that combination once per
project so the robot only ever sees one finished tile.

#### Primary workflow: human-assembled project tiles

Full automation starts after a short human setup step, which is fine for the goal (Roshan,
2026-12-10):

1. **Simulate.** The digital run (import, partition, Δ audit) shows which ICs need their loop parts
   kept local (§1 rule).
2. **Build sheet.** Studio prints one line per such IC: which universal IC tile, which loop cell or
   blade (options A and C below), and every part value, with low-value parts on the cell nearest the IC.
3. **Assemble once.** The user puts the IC tile and its loop board together and fixes them with a latch,
   clip or screw, so the pair cannot separate or rock. One cell or one blade, never a multi-layer stack.
4. **Register.** Studio writes a **project tile** record into the combination's ID chip and the
   project: a new tile ID, what it is made of (IC tile, loop board, topology, values), its height and
   footprint, and the date. From then on the placer, the twin and the robot treat it as **one tile**
   with that height and footprint.
5. **Check before power.** Before ENERGIZE the bench reads the ID chip and measures the combination
   through the matrix (DC gain with the AWG and a scope tap, or resistance between the loop pins). A
   result outside its recorded tolerance blocks ENERGIZE.
6. **Reuse.** A project tile can be used in later projects. Changing any part means registering it
   again, which issues a new ID, so old results never point at a changed tile.

This removes stacking from the robot's job, avoids the instability of tall stacks (the person fixes
the pair), and keeps the matrix out of every loop. The options below are the building blocks for the
loop board; multi-layer stacks and carriers become fallbacks.

#### The common base: a universal IC tile with a top header

The IC tile has no loop parts. Its IC pins go down to the bay as today, and also up to a **stack
header** on its top face (every IC pin plus `GND`, `VPOS`, `VNEG` and the ID line). With nothing on top
it is today's tile. Every option below sits on this header.

Headers come in a few **classes**, so a loop board fits any IC tile of the same class, not one part:
`OPAMP1` (single op-amp, SOIC-8 pinout), `OPAMP2` (dual), `OPAMP4` (quad), `INA` (integrated INA with
`RG` pins).

#### Why going through the header is fine and going through the matrix is not

The loop's inside nodes (the op-amp's `−` input, the gain network) stay on the loop board. Only the
circuit's inputs and output go down to the bay and the matrix. Each extra contact on the way up adds
milliohms and a few nH and pF; the matrix adds `130 Ω` and `~110 pF` per node. The checks below use the
dual-fan INA (gain `666`, set by a `150 Ω` `RG`).

**One loop board on the IC tile** ([`ina_stack_check.cir`](designs/passive-tiles/ina_stack_check.cir)):

| Contact per pin | Gain error | Ringing |
| :-- | --: | :-- |
| `30 mΩ`, `2.5 nH`, `1.5 pF` (`POGO_CONTACT` in `spec.py`) | `0.00 %` | none |
| `100 mΩ`, `10 nH`, `5 pF` (worn contact) | `0.00 %` | none |
| `1 Ω`, `30 nH`, `15 pF` (deliberately bad) | `+0.002 %` | none |
| Loop through the matrix (today) | `−46 %` | sustained |

**Several loop boards stacked** ([`stack_sweep/`](designs/passive-tiles/stack_sweep/)): a pass-through
header carries every pin up; each layer adds contact R and L, trace L, C to ground, coupling to the
neighbouring pin, and a jumper at each end of every part. Worst case on purpose: `RG` on the top layer,
the INA output next to an op-amp `+` input. Two op-amp models: the one-pole macro from the dual-fan
deck, and the same with a second pole at `15 MHz` (closer to a real OPA172).

| Layers, contacts | Gain error | Ringing (two-pole model) |
| :-- | --: | :-- |
| 2–5, typical (`30 mΩ`, `2.5 nH`, `1.5 pF` per layer) | `−0.07` to `−0.09 %` | none |
| 8, typical | `−0.12 %` | none |
| 2–5, pessimistic (`100 mΩ`, `10 nH`, `5 pF`) | `−0.26` to `−0.33 %` | none |
| 8, pessimistic | `−0.46 %` | none |
| 2–5, extreme (`1 Ω`, `30 nH`, `15 pF`) | `−1.3` to `−1.9 %` | none |
| 8, extreme | `−3.2 %` | `13 %` overshoot, starts to ring |
| Through the matrix | `−46 %` (one-pole) / `−92 %` (two-pole) | rail-to-rail oscillation (two-pole) |

What this says:

- **The error comes from resistance in front of small resistors**, not from the number of layers.
  With `RG` on the bottom layer, 8 typical layers stay at `−0.07 %`. **Rule: low-value parts go on the
  layer nearest the IC.**
- **Ringing needs about `1 Ω` and `30 nH` per contact over 8 layers**, far worse than a healthy pogo
  contact.
- With the more realistic op-amp model the matrix case swings rail to rail, which matches the dual-fan
  board result better than the one-pole model did.

#### Option A: stacked loop cells (same footprint as the IC tile)

A loop cell is a small SMT board with the IC tile's footprint and a pass-through header. One cell
holds one topology (a **preset cell**, the common case), or a few general positions with jumpers that
pick which header pins each part bridges (a **general cell**). Cells can be stacked to build a loop
from standard pieces instead of a custom board per design.

- **SMT only.** Through-hole parts stay on the standalone passive tiles (§2). Sockets and leads do not
  fit a pass-through cell.
- **Does it fit 1U (`18 × 18 mm`)?** A 14-pin pass-through header at `1.27 mm` pitch (`~9 × 2.5 mm`)
  fits, and so do a handful of `0603` parts. A preset cell (fixed topology, for example a 7-resistor
  INA) fits. A general cell does not have room for jumper rows to every pin: on 1U it can reach about
  4–6 loop pins, with solder jumpers, not DIP switches.
- **2U cells** only on 2U IC tiles (INA, quad op-amp), so a cell never overhangs the neighbouring bay.
  2U has room for any-pin jumpers or a small DIP.
- **Keep stacks short.** Up to about 4 cells is well inside the numbers above; past that, use the
  blade (option C).

#### Option B: 2U carrier with the IC on top

A 2U carrier sits in two analog bays and the 1U IC tile seats on top of it. The carrier holds the
loop parts and does the routing, so it has room for two or three presets picked by DIP or rotary
switch. The IC pins reach the matrix through the carrier (one more contact, which the numbers above
show is harmless). The cost is one extra analog bay per loop. Useful when bays are spare and a design
wants to try several gains or bandwidths without swapping.

#### Option C: tower and blade

Roshan (2026-12-10): the matrix can be raised and lowered, so tiles have **no fixed height limit**. Two
shapes use that:

- **Tower:** a stack of cells (option A) taller than a few layers.
- **Blade:** one upright PCB plugged into the IC tile's header. It gives a lot of board area without
  a bay and without a stack of contacts (one connector), so it can carry several presets on a DIP or
  rotary switch, and a general any-pin jumper field.

Things a tall tile needs:

- **Stability:** keyed alignment pins and a shroud around the header, so a tall stack or blade cannot
  rock on the pogo pads; magnets alone are not enough sideways.
- **Heat:** a stack covers the IC. Op-amps and INAs dissipate milliwatts, so this is fine; power ICs
  never get a stack. A blade leaves the IC's top open.
- **Probing:** test pads for every loop pin on the IC tile's edge, reachable with the stack on.
- **Wear:** pogo contacts are rated for thousands of cycles; the ID check before each ENERGIZE (below)
  catches a stack that has lost a contact.
- **Robot:** each layer or blade is its own pick, top-down; the tile's recorded height tells the Z
  axis where to go.

#### Shared by all options

- **ID chip:** every cell, carrier or blade carries an `AT21CS01` on the header's ID line, shared
  1-Wire with the IC tile's own. Before ENERGIZE the bench reads the whole stack (tile, class, cells
  in order, topology, values) and blocks on a missing or wrong-class part.
- **Retention:** chamfered magnets like the tiles, weaker than the bay's hold, so lifting the top part
  never lifts what is under it.
- **Studio's load sheet** lists each bay from the bottom up: IC tile, then each cell or the blade, its
  topology or preset setting, and each part's value; low-value parts are placed on the bottom cell
  automatically.

#### Comparison

| | Bays per loop | Presets without a swap | Contacts in the loop | Fits 1U | Best for |
| :-- | :-- | :-- | :-- | :-- | :-- |
| On-tile parts (§4) | 1 | §4a switches | none | yes | high-volume tiles; not universal |
| **Project tile** (IC + preset cell or blade, latched, registered) | 1 | per blade | 1 | yes (taller) | the default |
| A. Preset cell, loose | 1 (IC only) | no | 1 | yes | quick trials before registering |
| A. General cells, stacked | 1 (IC only) | jumpers | 1 per layer | 4–6 pins | fallback: odd topologies, ≤ 4 layers |
| B. 2U carrier, IC on top | 2 | 2–3 by DIP/rotary | 1 | carrier is 2U | fallback: spare bays, gain/bandwidth trials |
| **C. Blade** | 1 (IC only) | several by DIP/rotary | 1 | yes (stands up) | many parts or presets |
| Through the matrix (today) | 1 + passive bays | — | `130 Ω`, `~110 pF` per node | — | never for loop parts |

#### Recommendation

1. Build every analog IC tile as a **universal tile with a top header** (classes above). Nothing else
   works without it.
2. **Project tiles are the default:** after simulation, the user assembles each loop IC with one
   **preset cell** (common topologies: inverting, non-inverting, TIA, integrator, 3-op-amp INA) or one
   **blade** (many parts or switchable presets), latches it and registers it.
3. **Fallbacks:** loose preset cells for quick trials before registering; general stacked cells, at
   most about 4 layers with low-value parts at the bottom, for odd topologies; the 2U carrier when bays
   are spare and a design wants gain or bandwidth trials.
4. The combined loop tiles of §4 become optional, and §4a's switched values move onto cells and
   blades.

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
SMT); the passive check (§5) runs after each swap. Two layout rules follow for P1.2: each tile records
its height for the robot's Z axis and keeps a clear pick surface, and the AprilTag goes on a tile edge
or a small lid so parts and stacked cells do not hide it.

### 7. How the twin models passive tiles

This was the plan when the ADR was written; [Implementation](#implementation-011-issue-65) below says what
was built and where it differs.

- **`spec.py`:** `PT_Q4`, `PT_S4`, `PT_G4` `TileDef`s (`1U-Passive`, `±15 V` pins), a `header_class`
  on IC tiles, `LoopCellDef`s for preset cells, general cells, blades and carriers (§4b) with their
  stack order and height, optional combined loop tiles
  (`OPAMP_LOOP_2U`, `INA_3OA_2U`), and a `SOCKET_THT` parasitic model (`10 mΩ`, `1 pF`, `7 nH`).
- **`design_map.py`:** a `loop_local` flag on passives (§1 rule), and a `prefer_smt` flag from the
  §3 rules.
- **`partitioner.py`:** a loop's amplifier and its loop-local passives form one unit (already true
  for loops; this pins them to one tile rather than one Sub-CCT).
- **`placer.py`:** replace the fixed `_PAIR_SLOTS` with per-variant position tables; pack
  ground-referenced parts onto `GND`-pad positions; seat loop-local passives on a loop cell or blade on the amplifier's tile, low-value parts on the
  bottom cell; keep RC
  banks for decade values that are not loop-local or matrix-sensitive.
- **`subcct_deck.py`:** in `matrix` mode, nodes inside a tile or stack are plain nodes with socket or
  `POGO_CONTACT` parasitics per layer, not back-annotated routes.
- **`erc.py`:** `LOOP_PASSIVE_ROUTED` (warning: a loop-local passive on the matrix),
  `PASSIVE_MATRIX_RATIO` (warning: §1 sensitivity), `CAP_POLARITY`, `PASSIVE_VALUE_RANGE`.
- **Studio:** load sheet and passive check (§5); the **build sheet** for loop ICs (§4b); a
  **project-tile record** (tile ID, parent IC tile and header class, loop board and topology, part
  values and tolerances, height, footprint, expected check result, registration date) stored in the
  ID chip and the project file and served in the catalog like any tile; registration and
  re-registration in the Design tab; the pre-energize check against the record.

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

With the recommended option (§4b: universal IC tiles assembled into project tiles; hand count):

| Sub-CCT | Analog bays | What uses them | RC banks | Loop passives on the matrix |
| :-- | :-- | :-- | :-- | :-- |
| S1 | 4 | INA project tile (quad op-amp + INA preset cell), LM358, 2 × PT-S4 | 3 | none |
| S2 | 2 | current-sense amp, TIA project tile (OPA172 + TIA preset cell) | 6 | none |

With 2U carriers (§4b option B) instead, each loop costs one more bay: S1 5, S2 3, total 8.

With combined loop tiles or carriers analog bays drop from 11 to 8; with preset cells or blades, to 6. In both cases the Sub-CCTs still fit the `9A` budget, leaving room for the
anti-alias filters to move from banks to two PT-S4 tiles if bank values turn out too coarse. The
PASSIVE_RC_PAIR tiles today are mostly half-empty because their R and C slots are fixed; any-part
positions and `GND`-pad returns account for most of the saving.

## Implementation (0.11, issue #65)

What the twin and Studio do now:

| Piece | Where | What it does |
| :-- | :-- | :-- |
| Loop finder | `virtual_bench/loop_local.py` | Groups each amplifier with its loop-local passives (§1): every passive on an op-amp's `IN-`; a passive from a group amplifier's output or `IN-` to another group amplifier pin (an INA's `RD3`); a passive on a node where every other part is already in the group (`RD4`). Passives that join two amplifiers' loop nodes put both in one group. Filters between two `IN+` pins and after an output stay out. Also finds matrix-sensitive dividers (§1). |
| New tiles | `spec.py`, `pin_maps.py` | `PT_Q4`, `PT_S4`, `PT_G4` (§2), `SOCKET_THT` model, universal `OPA2172_DUAL` and `OPA4172_QUAD` tiles, `header_class` on op-amp tiles (`OPAMP1`/`2`/`4`). `PASSIVE_RC_PAIR` stays in the catalog for presets but the placer no longer uses it. |
| Placer | `placer.py` | Each loop group becomes **one project tile** in one analog bay: the universal IC tile for its op-amp count, with its loop passives on the loop board. Only the nets the loop shares with the rest of the design get bay pins (outputs on `P6`, `P1`, `P7` first). Then: matrix-sensitive dividers with everything on their tap node go on a `PT-S4`; decade values that tolerate the matrix stay on the RC banks; the rest go on `PT-G4` (one end on ground) or `PT-Q4`. Warnings `LOOP_PASSIVE_ROUTED`, `PASSIVE_MATRIX_RATIO`, `PASSIVE_VALUE_RANGE`. `loop_local=False` keeps the old behaviour for comparison. |
| Partitioner | `partitioner.py` | A loop group moves as one unit; `partition_design(..., loop_local=...)`. |
| Matrix decks | `subcct_deck.py` | Nodes inside a project tile are plain nodes; only its pins go through the back-annotated matrix. |
| Project tiles | `virtual_bench/project_tiles.py` | Build sheet (§4b step 2), registration with a new ID per build (step 4, `PRJ-xxxxxx`, `supersedes` the last one), catalog entry so the bench and router see one tile, and the check before power (step 5). |
| Studio | Design tab, **Project tiles** panel | Lists the loop ICs, prints the build sheet (`GET /api/design/project-tiles/build-sheet`), registers the assembled tile with its as-built values and height (`POST /api/design/project-tiles`), and saves the records in the project. ENERGIZE is blocked (`PROJECT_TILE_UNREGISTERED`, `PROJECT_TILE_UNKNOWN`, `PROJECT_TILE_MISMATCH`) while a seated project tile is not registered or its loop gain is off, and with `PROJECT_TILE_UNCHECKED` while the design is back at the netlist check and has no loops to compare with. A "keep loops on the tile" switch splits again with project tiles off. |

Differences from the plan above:

- **`PT-S4` strap wiring.** Every position's `A` end is strapped to the common node `M` (on `P6`) and its `B` end
  is jumpered to its own pin or the bay `GND` pad. That covers dividers with their filter caps (the dual-fan
  references) without routing the tap twice; §2 described the jumper on the `B` end only.
- **`PT-S4` rail pad.** The `B` jumper has a third position: the bay's `VPOS` (or `VNEG`) rail pad. When a divider
  resistor's far end is a supply rail of `±15 V` or less (the dual-fan `v3v3`), the placer jumpers it there and sets
  that bay's rail to the net's voltage, as it already does for IC supply pins, so the divider current never
  crosses the matrix. Through a `130 Ω` route the dual-fan INA reference read `1 %` low. On the bench the bay rail
  is a backplane supply, not the design's own regulator; that is the same trade the bench makes for every other
  load on that rail.
- **Quad op-amp tile is 1U.** `OPA4172_QUAD` has 14 IC pins and 8 bay pins. Without a top board it behaves like a
  dual (channels A and B on the bay); with a loop cell or blade, the top board decides what the bay pins carry. A
  3-op-amp INA needs only four.
- **The check measures DC gain only.** It solves the loop alone with ideal op-amps (capacitors open), from each
  input pin to the output; an input that is an `IN-` (a TIA's) is driven through a `100 kΩ` test resistor from an RC
  bank. A wrong `Cf` is not caught yet. Limit: part tolerance plus `2 %` (§5). In SIMULATED mode the bench
  "measures" the gains of the as-built values entered at registration.
- **Contacts inside a project tile are not modelled** (§4b showed `0.00 %` for one healthy header). Passive tile
  sockets are not added to decks either.
- **Not built yet:** `CAP_POLARITY` (SPICE capacitors carry no polarity), the §4a switch-selected values, stacks
  and carriers (fallbacks), the passive-tile load sheet and DMM check of §5 (the project-tile check covers loops).

### Dual-fan result (`tessera-24`, evaluated with `evaluate_partition`)

The placer now puts the whole analog side and the MCU in S2 (6 D + **7 A** + 4 P) and the 5 V buck, LDOs and
fan-2 driver in S1 (6 P). Analog bays: **7** (11 before). The INA and TIA are one project tile each, the two
reference dividers are on `PT-S4` tiles, and one `PT-Q4` takes the filter parts the six RC banks could not.

| Measurement | Reference | Before (matrix) | Now (on the board) |
| :-- | --: | --: | --: |
| Temperature, segment 1 (`temp_s1`) | 0.2510 V | 55–71 % low | 0.2513 V (`+0.1 %`; `−1.2 %` before the rail-pad fix) |
| Temperature, segment 4 (`temp_s4`) | 1.3437 V | 0.384 V (`−71 %`) | 1.3525 V (`+0.7 %`) |
| INA gain (`temp_s4 − temp_s1`) | 1.0927 V | | 1.1011 V (`+0.8 %`) |
| INA output ripple (`temp_amp_pp_s1`) | 1.6 mV | **856 mV** (oscillating) | 2.3 mV |
| Fan 2 duty, segment 4 (`duty2_s4`) | 40.0 % | 0 % (never starts) | 40.0 % |
| ADC temperature code, segment 4 | 10749 | | 10819 (`+0.7 %`) |

The INA no longer oscillates and every reading is within `1 %` of the reference. At first segment 1 read `3 mV`
(`1.2 %`) low: the 3.3 V feed to the reference divider (`12.1 kΩ` over `1 kΩ`, about `250 µA`) crossed two
CH446Q switches, and `130 Ω` in series with the top resistor pulls the `0.25 V` INA reference down by `1 %`. The
divider's top resistor is now jumpered to the bay's `VPOS` pad, set to 3.3 V (see *`PT-S4` rail pad* above), and
segment 1 reads `+0.14 %`. The `avdd` and 12 V ripple seen in the first runs were simulation artifacts, fixed for
#66 (ADR-002 §8).

**Open (found 2026-12-12 in the ADR-004 re-run, PR 89):** the `+0.14 %` is the first reading, taken 6–8 ms after
power-up while the INA's `2.5 V` common-mode reference is still charging. Once it has settled, `temp_s1` reads
**`+3.2 %` high on every board** (flat, B and A′ alike, `258.99 mV`). The INA reference pin is one `65 Ω` switch hop
from the lane its buffer regulates, and the difference stage pulls `(VCM − VREF) / 20 kΩ` through it, `+7 to 8 mV` at
the output; on the flat board a settling error of the opposite sign hides it in the first reading. So the exit check
(INA within 1 %) passes on a cancellation. Fixes, not yet built: sense the reference at the pin (Kelvin tap), or put
the reference buffer on the project tile so the pin never crosses the matrix; then re-check with settled readings.
Details in [ADR-004 §4](ADR-004-24-bay-board-build.md#4-the-dual-fan-ina-reading-on-the-module-builds).

On **Rev-1** the dual-fan design now fits (5 Sub-CCTs); with loop parts on the matrix it did not.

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

1. How tall can a tower or blade be before the Phase 3 camera loses sight of neighbouring bays? Depends on P3.1.
2. Power-zone passive tile (bulk capacitors, snubbers, load resistors through the `5 A` relay pins)?
3. FPGA- or switch-programmable passive banks (option 3 from the project chat) for sweeps without
   swaps. Revisit after the RC banks have hardware data.
4. Bench control line for analog-switch tiles (§4a): a shared tile configuration bus on a spare
   power-pad position, or a bridge pin per analog bay? Decide in P1.1 with the bay connector.
5. Should the 24-bay board give each analog `span_2u_partner` pair a few direct tile-to-tile pins, so
   a separate passive tile next to an amplifier could be loop-local without a combined carrier?
