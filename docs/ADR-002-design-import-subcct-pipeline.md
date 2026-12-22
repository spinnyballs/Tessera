# ADR-002: Design Import → Sub-CCT Partition → Reroute → Evaluate Pipeline

- **Status:** Accepted (merged in PR #49; board profiles implemented in PR #50)
- **Date:** 2026-12-09
- **Scope:** Tessera Studio (`studio/`) and `virtual-bench`, Phase 0.10 → Phase 2.4
- **Issues:** #43–#48 (sub-phase 0.10, stages 1–6)

---

## Context

Tessera exists to characterize a design **one functional subcircuit at a time** (README). The intended Studio workflow is:

1. Import a fully drawn design (SPICE `.cir`/`.subckt`, KiCad `.net`), drawn in an external tool.
2. Split it automatically into **Sub-CCTs** that each fit one board. The target board is 24 bays (`9D + 9A + 6P`); Rev-1 hardware is 8 bays (`3D + 3A + 2P`) to prove the concept.
3. Reroute each Sub-CCT onto the board's tiles and fabric.
4. Evaluate each Sub-CCT on its own, with the rest of the design represented at its boundary ports.
5. Recombine the per-Sub-CCT results into a verdict on the whole design.

Until now this flow was not written down. As of PR #42 the code covers only parts of it:

- The import wizard (`studio/web/src/lib/importers.ts`) maps part values to the 13 catalog tiles through an alias list. It drops all dot-commands (`.model`, `.param`, `.include`, analyses), flattens `.subckt` bodies into the top level, ignores E/B/G/F/H/J/S/W elements and does not wire nets.
- Sub-CCT partitioning (#35) is a manual lasso over tiles that are already seated.
- ngspice only runs on the board's own routed nets (`spice_backannotate.py`), never on an imported deck.
- The System Macro Sheet (#36) is read-only until the backend supports boundary coupling.

## Decisions

### 1. Schematics are drawn outside Tessera
Studio does not become a free-form schematic editor. Designs are drawn in KiCad, LTspice, ngspice decks or similar and imported. Studio's Schematic tab stays a view of Sub-CCTs mapped onto the board. A built-in editor can be revisited later if the import path proves too limiting.

### 2. The imported deck is the whole-design reference
The first step after import is to run the deck **as it is** in ngspice (#43). Its waveforms become the "ideal" curve for every later comparison (Δ audit), so each Sub-CCT is judged against the behaviour of the full design, not against an idealized fragment.

Running user-supplied decks needs a sandbox, because ngspice `.control` blocks can execute `shell` commands:
- Batch mode only; `.control`/`.endc`, `shell` and `system` are rejected.
- `.include`/`.lib` resolve only to files uploaded with the deck.
- The rules follow how ngspice reads a deck, not only how its manual writes one (2026-12-22). `*#` comments, which ngspice runs as commands, are made plain comments. Code models that start a program or load a library (`d_process`, `d_cosim`) are rejected. The file parameters of the other models must name uploaded files, in every spelling ngspice takes, and `.options` cannot name a file.
- Wall-clock timeout, memory and output-size caps, and one run at a time behind the existing sim lock.

### 3. One design model ("design IR") for every importer
SPICE and KiCad imports parse into one hierarchical design model (#44): instances, pins, nets, models, params and analyses. It is stored in `*.tessera.json` and can be written back to a SPICE deck that simulates the same as the original. Tiles gain **pin maps** (symbol pin → tile pin, plus pin role) so imported nets can be wired automatically. Any element that cannot be represented produces an error or warning in the import report; nothing is dropped silently.

**Implemented in the stage-2 PR (#44):** `design_ir.py` (parser, flattening with ngspice-compatible hierarchical names, `tessera.design` JSON v1), `spice_expr.py` (safe parameter evaluator), `pin_maps.py` (per-tile pin maps with aliases, SPICE pin order, MCU GPIO pool and parts a tile already carries), `design_map.py` (part classes and electrical nets) and `placer.py` (bays, RC banks, taps, rails; then `AutoRouter` + ERC). Two rules came out of the dual-fan design: a part is only treated as "on the board" if a tile or the fabric can build it (ESR/DCR, stray capacitance and behavioural stimuli become `PARASITIC`/`SIM_ONLY`, never silently dropped), and every class can be overridden per part in the Design tab. The `TPS5430_BUCK` `VOUT_SENSE` pin's estimated current was corrected from 3000 mA to 1 mA (it is a sense pin), which removes a false 6.5 A KCL error.

**Update (2026-12-14, PR 130): tiles are matched by part identity.** Matching a part to a tile by a
substring of its name put a bare RP2040 (KEY_N_DOCK) on the XIAO RP2040 module tile and wired its
IOVDD to SCK. Tiles now record what they carry (`TileDef.form`, `part` = manufacturer / MPN /
package / SKUs, `core_chip`), the KiCad importer keeps footprint, description, fields and pin
types, and `pin_maps.rank_tile` ranks a match as `EXACT` (SKU or manufacturer + MPN), `EQUIVALENT`
(an MPN the tile serves, compared as whole identifiers), `CORE` (a SPICE model named after a module
tile's core chip) or `CORE_SUBSTITUTE` (a bare chip, or another module, whose chip a module tile
carries). A `CORE_SUBSTITUTE` stays off the board until the user sets it to Tile. Pin assignment
drops the `NAME_<number>` suffix of converted libraries, falls back to package pin tables
(`pad_maps`), and never gives a supply or not-connected pin a general-purpose pin. Background and
the survey of other EDA tools: [`research/part-identity-in-eda.md`](research/part-identity-in-eda.md).

**Update (2026-12-14): the import is staged.** Stage 1 of this ADR is split in three: the import
only reads the netlist (workspace `stage = "read"`, Simulate as-is works), the user confirms it
(`POST /api/design/confirm`), then `POST /api/design/tiles` runs the part mapping (`stage =
"tiled"`). Stages 2-6 refuse with `DESIGN_NOT_TILED` until then. A part with no tile is now class
`SKIPPED` (warned about, no bay, still simulated); `BLANK` (a reserved bay) is a per-part override.
Workspaces saved before this load as `tiled`. See section 6 of the research note.

### 4. Board size is a parameter (board profile)
Rev-1's 8 bays (`3D + 3A + 2P`) prove the concept; the target board is 24 bays. No stage of the pipeline may hard-code 8 bays, the zone mix, bay names, pins per bay, bus counts or tap counts. They come from one **board profile**:
- Bays per zone and their names, signal pins per bay, power pads.
- Fabric: `ABUS`/`HV_ABUS` lane counts, bridge lines and bridge pins, `OD_BUS` count, switch models.
- Instrument taps (AWG, scope, DMM/SMU) and rails.

The profile is generated by `virtual-bench/spec.py` (`BoardSpec`), served by the backend in `/api/catalog`, and saved in each `*.tessera.json`. The partitioner, placer, router, ERC, boundary replay and macro sheet all read it. Existing hard-codes (`_build_default_bays()` in `spec.py`, `ZONE_BAYS` in `ImportWizard.tsx`, the digital bay list in `BoardCanvas.tsx`, `ZONE_BUDGET` in `SchematicView.tsx`) move onto the profile in #44. A project can be re-partitioned for a different profile, so a design split for Rev-1 can be re-split with fewer cuts on a larger board.


**Profiles (decided 2026-12-09):**
- **`tessera-24` (Studio default):** 24 bays, 9 digital / 9 analog / 6 power (`9D + 9A + 6P`, the same 3:3:2 mix as Rev-1). Studio defaults to the board that will be built.
- **`rev1` (proof hardware):** the 8-bay `3D + 3A + 2P` board from ADR-001. It stays available in Studio and remains the frozen spec for Rev-1 hardware and the P0.1–P0.7 benchmark results.

Rev-1 is proof-of-concept only. The 24-bay board is about two breadboards' worth; the long-term goal is 2–4 breadboards' worth, reached by adding profiles, not by changing the pipeline.

**Update (2026-12-12):** how to build the 24-bay board is now [ADR-004](ADR-004-24-bay-board-build.md). The flat one-matrix fabric is dropped; both module-style builds (three modules on a backplane, profile `tessera-24-modular`, and one A4 board with module-style wiring, profile `tessera-24-a4`) stay open, with 16 global analog lanes joining the modules. The text below is the original decision.

How the 24-bay board is built was open when this was written: one board (estimated about A4), or three Rev-1 modules joined by a backplane (estimated about `180 × 400 mm` stacked). *[ADR-004](ADR-004-24-bay-board-build.md) chose the three modules on a backplane on 2026-12-13 (profile `tessera-24-modular`).* Until that is chosen, the `tessera-24` fabric (bus, lane and tap counts) is a provisional estimate, and the profile keeps a module grouping for its bays so either build can be modelled. If the modular build is chosen, cross-module nets become a fabric class with their own lane count and parasitics, and the router and partitioner can prefer keeping a Sub-CCT inside one module.

**Implemented in PR #50:** `build_board_spec(profile)` in `spec.py` (bays built from repeated Rev-1 module groups, IDs continuing per zone: `D0`–`D8`, `A0`–`A8`, `P0`–`P5`); `SimulatedBackend` defaults to `tessera-24`, overridable with `TESSERA_BOARD_PROFILE=rev1`; `POST /api/board-profile` switches profiles (blocked while energized, clears the board); `/api/catalog` serves the profile, and Studio's bay lists, zone budget, tap budget and import bay search read it. The `tessera-24` fabric is provisional: Rev-1 × 3 on one shared matrix (`36` ABUS, `12` BRIDGE, `6` OD_BUS, `6` HV_ABUS, `12` scope, `6` AWG, `6` RC banks; `5,364` crosspoints). Rev-1 is unchanged (`596` crosspoints, `6 × CH446Q`, `4 × ADG1414`).

### 5. Partitioning is automatic, constrained and editable
The partitioner (#45) proposes Sub-CCTs that meet hard per-board constraints taken from the board profile (Rev-1 values in brackets):
- Bay budget per zone [3 digital, 3 analog, 2 power] and pins per bay [8/8/6].
- Zone voltage ceilings [±6 V on `ABUS` (`CH446Q`), ±15 V on `HV_ABUS` (`ADG1414`), 3.3 V digital].
- Rails per board, and the boundary tap budget [≤ 2 AWG inputs, ≤ 4 scope outputs].

Each Sub-CCT is sized per zone (section) under the profile's caps, so on the 24-bay board a Sub-CCT can use up to `9D + 9A + 6P` and its tap budget. Within those constraints it minimizes boundary nets and prefers to cut at low-impedance driven nodes (op-amp, regulator or buffer outputs). It never cuts a feedback loop: a loop stays inside one Sub-CCT, or the design is reported as not fitting. The Sub-CCT schematic's lasso remains the manual override, re-checked against the same constraints.

**Implemented in the stage-3 PR (#45):** `virtual_bench/partitioner.py`. Feedback loops are the strongly connected components of a signal-flow graph: `out` pins drive their net, `in` pins read it, bidirectional tile pins (I2C) go both ways, and a passive conducts both ways except out of a net that a low-impedance output already drives, so a divider under an op-amp output never closes a false loop. Loops, RC filters and Kelvin pairs (a current-sense amp on both terminals of a shunt tile) move as one unit. Units are merged most-strongly-connected first while the placer still seats the group on the board profile, then single moves and group merges run while the cost drops. Cut weights: driven output 1, regulated power net 2, instrument-driven net 0.5, high-impedance node 8, bidirectional bus 20 (always SIM-ONLY), simulation-only data 0.25; plus 3 per port past the tap budget. Every Sub-CCT is then placed with its boundary ports on AWG/scope/E-load/supply taps, routed and ERC-checked. A manual move in Studio re-checks the same constraints; moving one part of a loop moves the whole loop. The partition is saved in the project workspace. The board-level lasso in the Sub-CCT Schematic stays the override for presets; imported designs are reassigned per part in the Design tab.

### 6. Each Sub-CCT is placed and routed like a preset
Each Sub-CCT is placed onto tiles and bays, wired through the pin maps and run through the existing `AutoRouter`, ERC and route-to-SPICE back-annotation (#46). Boundary ports land on instrument taps. Failures are reported in terms of the imported part and net names.

**Implemented in the stage-4 PR (#46):** `virtual_bench/subcct_deck.py` writes one deck per Sub-CCT in two modes that share a netlist, so their difference is only the board. In `matrix` mode every tile or passive pin is its own endpoint node and reaches its net through the back-annotated routed interconnect (switch R and C, bus and pin capacitance, instrument loads; series inductance is left out because nH branches with pF nodes push ngspice into sub-ns steps on switching designs). AWG taps drive through 50 Ohm, scope taps add 1 MOhm, Kelvin sense pins are tied inside the shunt tile. In `ideal` mode the endpoints of a net are one node. Members a net merged across ESR/DCR and 0 V ammeters become one node in both modes, and `.meas` lines that read nodes or currents outside the Sub-CCT are dropped with a reason. Instruments and simulation-only parts go with every Sub-CCT that touches them, including the stimuli their behavioural expressions read. An off-board model spanning several nets (a fan) stands in once, in the Sub-CCT holding most of its nets, and its outputs (tach) become driven ports elsewhere. Boundary sources default to `DC 0` (signals) or the net voltage (power) until stage 5 replays them. Loading a Sub-CCT seats it on the live board like a preset (`active_design` = `name · Sk`).

### 7. Boundary ports are replayed and loaded
Sub-CCTs are evaluated upstream first, in dependency order (#47):
- **Inputs:** PWL replay of the boundary waveform, from the whole-design run or from the measured upstream Sub-CCT, through the AWG tap model.
- **Outputs:** loaded with a 2-port model of the downstream input impedance and observed on scope taps.
- Ports beyond the profile's tap budget are allowed in simulation but marked `SIM-ONLY`.

**Implemented in the stage-5 PR (#47):** `virtual_bench/subcct_eval.py`. One run of the flattened whole design, with a 0 V ammeter wherever an observed boundary net reaches parts of another Sub-CCT, captures at full resolution (compressed to PWL within 0.1 % of each signal's swing) the voltage of every replayed net and the current every observed net hands on. Each Sub-CCT then runs twice: isolated (`ideal` deck) and on the board (`matrix` deck). Inputs are PWL replays from the whole run, so evaluation is open loop and needs no order: Sub-CCTs that feed each other across a cut (dual-fan S1 ⇄ S2) are each evaluated alone, and chaining from a measured upstream Sub-CCT is left for hardware runs. Outputs are loaded with `i + τ di/dt = G v + k₁ dv/dt + I₀` fitted on the integrated equation (shunt R, series R–C, bias I); power nets, and signal fits worse than 10 %, replay the captured current instead. In matrix mode the load sits beyond the scope tap, where the next Sub-CCT would be. Rails whose regulator is in another Sub-CCT are held at their level by the bench rail. The scorecard compares every kept `.meas` and the RMS error of every handed-on waveform (as % of its swing, or of its level when larger) with the whole design: |Δ| ≤ 2 % PASS, ≤ 10 % WARN, else FAIL; the isolated Δ shows how good the cut itself is.
Supply nets that are not boundary ports but feed several Sub-CCTs (a shared 24 V input, LDO rails, a filtered analog rail) are replayed from the whole run into each Sub-CCT that does not regulate them itself. A `.meas` that reads only replayed inputs, or a source shared by several Sub-CCTs (total input current), is a whole-design quantity and scores N/A with that reason.

First results (dual-fan on `tessera-24`, full 32 ms run, about 15 min): isolated, every Sub-CCT matches the whole design within a few percent (buck ripple included, once ESR was kept; see §8); on the board, S1's INA output (`temp_amp`) oscillates (≈0.9 V pp against 1.6 mV) through the routed feedback path, and S2's 12 V ripple doubles. These are the board effects this audit is for.

**Amended 2026-12-15 by [ADR-005](ADR-005-verdict-uncertainty.md):** the 2 % / 10 % bands stay, but a row's
verdict now counts the uncertainty of its Δ (cut, switch R range, solver, fast spikes): PASS needs `|Δ| + U ≤ 2 %`,
FAIL needs `|Δ| − U > 10 %`, and a row whose `Δ ± U` crosses an edge is INCONCLUSIVE. The same rule scores the
recombined design (§8).

**Checked 2026-12-22: the replay stays a single pass.** Repeating it with what the other Sub-CCTs really produced
(waveform relaxation) settles on what Recombine (§8) gives in one run, costs several times more, and on supply nets it
runs away unless the loads are modelled with care. A row that depends on another Sub-CCT's board error, such as the
output of a filter cut into stages, therefore reads right only in Recombine
([write-up](investigations/2026-12-waveform-relaxation/README.md), with the rules for chaining Sub-CCTs on the bench).

### 8. Recombination through behavioral models
Each evaluated Sub-CCT yields a behavioral model (port transfer, output impedance, ripple, limits). The whole design is re-simulated with those models swapped in and compared with the original deck (#48). This makes the System Macro Sheet live. The same project format drives real hardware in P2.4.

**Implemented in the stage-6 PR (#48), with one change of plan:** the models swapped in are the Sub-CCT netlists themselves, each on its own routed, back-annotated board (`virtual_bench/recombine.py`), not reduced behavioural models. They keep every nonlinearity (pulse-skip bucks, fan models, MCU code paths) and need no fitting; reduced models can come later if runs get too slow. Each Sub-CCT's `matrix` deck becomes one subcircuit; boards are cabled at their boundary ports (driven ports at the AWG tap without the AWG's 50 Ω, observed ports at the scope tap), so loops across cuts are closed again. Supply rails that feed several Sub-CCTs are cabled too, and the sources every Sub-CCT carried a copy of (the 24 V bench model, a rail source) stay on one board: one bench supply for the stack. The design's `.meas` lines are rewritten to the Sub-CCT that owns each node (`v(x_s2.out)`) and scored like stage 5. Running the same with `ideal` decks checks the method: for dual-fan it matches the whole design (ripple within 4 %), while the board run shows the system-level effect of S1's INA oscillation (temperature reads 55 to 71 % low, so fan 2 never starts). `GET /api/design/report` writes a Markdown report of import, partition, Δ audit and recombination.

Fixed on the way: ESR/DCR resistors to ground touched no signal net, so no Sub-CCT carried them and every Sub-CCT deck lost its capacitors' ESR (buck output ripple came out 80 % low). They now go with their capacitor or inductor, and decks keep the capacitor's inner node so the ESR stays in series. An ESR or DCR on a net that several Sub-CCTs share stays with that part when Recombine merges the shared supply parts (2026-12-22; the dual-fan's 12 V inductor had lost its DCR there).

Fixed for #66 (dual-fan S2: 12 V ripple +93 %, 5 V analog ripple 1 → 14 mV on the board, neither real):
- **12 V.** A matrix deck tied the outer end of the inductor's DCR to the routed net's anchor node (the E-load), so the buck's ripple current went straight into the load node and the output caps sat behind the power switches. The DCR (and any ESR) now ends where its host's pin lands, the inductor carrier's output pin, next to the caps. Board ripple is now 46.8 mV against 49.8 mV (−6 %, WARN): the fan load sits 42 mΩ of power switches from the caps and the TPS5430 senses on the bus, which is a real board difference.
- **5 V analog.** The FPGA crossbar delay was a 50 Ω transmission line. Fed by an ideal logic step (the behavioural MCU's PWM), it made ngspice take femtosecond steps at every PWM edge, and the ill-conditioned solve glitched the 47 µF filter cap by up to 14 mV for less than a picosecond (`.meas PP` caught it). Sub-CCT decks now use a lumped RC delay with the same t_pd (`delay_model="lumped"`); the line stays the default elsewhere. `avdd_pp` matches the whole design.
- **Fixed later (INA reference offset):** the zero-input temperature offset (−1.2 %, −3.1 mV) came from the 3.3 V feed to the reference dividers on passive tiles, which ran through two CH446Q switches (≈130 Ω in series with the 12.1 kΩ top resistor), not from ripple. The placer now jumpers a divider's top resistor to the bay's own `VPOS` pad at the rail voltage when its far end is a supply rail (ADR-003, `PT-S4` rail pad), so no matrix route carries the divider current. `temp_s1` on the board: 0.2513 V against 0.2510 V (+0.14 %, was −1.2 %). **Still open:** that `+0.14 %` is a first reading taken before the INA's `2.5 V` reference has settled. Settled, `temp_s1` reads `+3.2 %` high on every board, because the INA reference pin is one `65 Ω` switch hop from the lane its buffer regulates ([ADR-004 §4](ADR-004-24-bay-board-build.md#4-the-dual-fan-ina-reading-on-the-module-builds)); fix with a Kelvin tap at the pin or the reference buffer on the project tile.
- **Not fixed here (follow-up):** the RC filter caps on the RC bank return to ground through 130 Ω of switches, which most likely explains why `temp_out` keeps about 1.2 mV of PWM ripple (8 µV in the design); not checked in isolation.

## Consequences

- **Positive:**
  - Any design that can be drawn in a standard tool can enter Tessera, and the simulation-only path is useful from stage 1, before hardware exists.
  - The reference, the partition, the per-board results and the recombined verdict all live in one project file and can be reproduced.
  - The P2.4 sim-to-real loop reuses the same pipeline with hardware in place of simulation.
- **Trade-offs:**
  - Designs that only fit when a feedback loop is cut, or that need more boundary ports than the taps provide, cannot be evaluated on hardware as a whole. They are reported, not forced.
  - Pin maps must be maintained per tile, and unmapped parts still need blank tiles (P1.2).
  - Running uploaded decks adds an attack surface that the sandbox in Decision 2 must keep closed.
  - Making the board a parameter costs some up-front refactoring (#44), but larger boards then need a new profile, not changes to the pipeline.
- **Sizing note:** For proving the pipeline, 8 bays is enough: the fixture designs (2-stage analog + buck, sensor + MCU + ADC) are expected to need only a few Sub-CCTs (to be confirmed by #45). Larger designs on Rev-1 mean more cuts, more boundary ports and more replay error. The tap budget (2 AWG, 4 scope) is likely to limit a cut before the bay count does, so a larger board should grow taps along with bays.

## Alternatives Considered

- **Built-in free-form schematic editor:** a large project that duplicates mature tools, and that still needs the same partitioner to reach the board. Deferred.
- **Manual partitioning only:** works for small designs but does not scale to the "50-chip PCB" case the project targets.
- **Simulating only the board-mapped fragment:** gives no whole-design reference, so per-Sub-CCT results cannot be judged against intended behaviour.
