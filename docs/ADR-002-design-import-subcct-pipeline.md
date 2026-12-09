# ADR-002: Design Import → Sub-CCT Partition → Reroute → Evaluate Pipeline

- **Status:** Proposed
- **Date:** 2026-12-09
- **Scope:** Tessera Studio (`studio/`) and `virtual-bench`, Phase 0.10 → Phase 2.4
- **Issues:** #43–#48 (sub-phase 0.10, stages 1–6)

---

## Context

Tessera exists to characterize a design **one functional subcircuit at a time** (README). The intended Studio workflow is:

1. Import a fully drawn design (SPICE `.cir`/`.subckt`, KiCad `.net`), drawn in an external tool.
2. Split it automatically into **Sub-CCTs** that each fit one 8-bay board (`3D + 3A + 2P`).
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
- Wall-clock timeout, memory and output-size caps, and one run at a time behind the existing sim lock.

### 3. One design model ("design IR") for every importer
SPICE and KiCad imports parse into one hierarchical design model (#44): instances, pins, nets, models, params and analyses. It is stored in `*.tessera.json` and can be written back to a SPICE deck that simulates the same as the original. Tiles gain **pin maps** (symbol pin → tile pin, plus pin role) so imported nets can be wired automatically. Any element that cannot be represented produces an error or warning in the import report; nothing is dropped silently.

### 4. Partitioning is automatic, constrained and editable
The partitioner (#45) proposes Sub-CCTs that meet hard per-board constraints:
- Bay budget: 3 digital, 3 analog, 2 power; pins per bay (8/8/6).
- Zone voltage ceilings: ±6 V on `ABUS` (`CH446Q`), ±15 V on `HV_ABUS` (`ADG1414`), 3.3 V digital.
- Rails per board, and the boundary tap budget: ≤ 2 AWG inputs and ≤ 4 scope outputs.

Within those constraints it minimizes boundary nets and prefers to cut at low-impedance driven nodes (op-amp, regulator or buffer outputs). It never cuts a feedback loop: a loop stays inside one Sub-CCT, or the design is reported as not fitting. The Sub-CCT schematic's lasso remains the manual override, re-checked against the same constraints.

### 5. Each Sub-CCT is placed and routed like a preset
Each Sub-CCT is placed onto tiles and bays, wired through the pin maps and run through the existing `AutoRouter`, ERC and route-to-SPICE back-annotation (#46). Boundary ports land on instrument taps. Failures are reported in terms of the imported part and net names.

### 6. Boundary ports are replayed and loaded
Sub-CCTs are evaluated upstream first, in dependency order (#47):
- **Inputs:** PWL replay of the boundary waveform, from the whole-design run or from the measured upstream Sub-CCT, through the AWG tap model.
- **Outputs:** loaded with a 2-port model of the downstream input impedance and observed on scope taps.
- Ports beyond the physical tap budget are allowed in simulation but marked `SIM-ONLY`.

### 7. Recombination through behavioral models
Each evaluated Sub-CCT yields a behavioral model (port transfer, output impedance, ripple, limits). The whole design is re-simulated with those models swapped in and compared with the original deck (#48). This makes the System Macro Sheet live. The same project format drives real hardware in P2.4.

## Consequences

- **Positive:**
  - Any design that can be drawn in a standard tool can enter Tessera, and the simulation-only path is useful from stage 1, before hardware exists.
  - The reference, the partition, the per-board results and the recombined verdict all live in one project file and can be reproduced.
  - The P2.4 sim-to-real loop reuses the same pipeline with hardware in place of simulation.
- **Trade-offs:**
  - Designs that only fit when a feedback loop is cut, or that need more boundary ports than the taps provide, cannot be evaluated on hardware as a whole. They are reported, not forced.
  - Pin maps must be maintained per tile, and unmapped parts still need blank tiles (P1.2).
  - Running uploaded decks adds an attack surface that the sandbox in Decision 2 must keep closed.

## Alternatives Considered

- **Built-in free-form schematic editor:** a large project that duplicates mature tools, and that still needs the same partitioner to reach the board. Deferred.
- **Manual partitioning only:** works for small designs but does not scale to the "50-chip PCB" case the project targets.
- **Simulating only the board-mapped fragment:** gives no whole-design reference, so per-Sub-CCT results cannot be judged against intended behaviour.
