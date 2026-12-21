# Tessera Project Roadmap & GitHub Projects Plan

This document defines the end-to-end execution structure for **Tessera** (Automated Rapid Electronic Development Station), organized into **4 Phases** and **24 Sub-Phases** designed to map 1-to-1 onto **GitHub Milestones, Issues, and Projects v2**.

Architecture baseline locked in [ADR-001](ADR-001-architecture-baseline.md); the design import → Sub-CCT pipeline is defined in [ADR-002](ADR-002-design-import-subcct-pipeline.md). Passive tiles, loop-local passives and project tiles are decided in [ADR-003](ADR-003-passive-tiles.md) and built in the twin and Studio (0.11). How to build the 24-bay board is [ADR-004](ADR-004-24-bay-board-build.md) (#70).

ADR-001 baseline:
- **Hardware Baseline (Rev-1.1, proof hardware):** 8-Bay Zoned Baseboard (`3D + 3A + 2P`, `12 ABUS` on `±6 V` `CH446Q`, `2` `±15 V` `ADG1414` `HV_ABUS` lanes, `3 digital bridge pins/bay`, `2 OD buses`, `4 bridge lines`, `iCE40HX4K-TQ144` FPGA @ `48 MHz`).
- **Software Baseline:** Unified Python `BenchBackend` (`FastAPI + WebSockets`) driving a `React/TypeScript` GUI (**Tessera Studio** in Phase 0 → **Tessera OS** in Phases 1–3) alongside the Phase 2 MCP server.

ADR-002 board profiles (decided 2026-12-09):
- **8 bays is proof-of-concept only.** The Rev-1 board (`rev1` profile) proves the contacts, fabric and safety chain, and stays the frozen spec behind the P0.1–P0.7 results.
- **Target board: 24 bays, `9D + 9A + 6P`** (built as three modules, `tessera-24-modular`; Studio's default is still the flat `tessera-24` placeholder), roughly two breadboards' worth. The long-term goal is 2–4 breadboards' worth.
- **Board size is a profile, never hard-coded.** Bays, pins, fabric, taps and rails come from `BoardSpec` (`spec.py` `build_board_spec()`), served by the backend and saved in each project.
- **24-bay build ([ADR-004](ADR-004-24-bay-board-build.md), #70, decided 2026-12-13): three Rev-1 modules on a backplane (option B)**, profile `tessera-24-modular`, backplane and ~92-pin module connector in #83. It scales to 2–4 breadboards' worth by adding modules, a respin costs one module or the backplane, and the analog gap to one board is small (`43 %` against `38 %` overshoot on a loop across modules). **16 global analog lanes** (decided 2026-12-12): `35` `CH446Q` with the self-test ports, `19` `ADG1414`, four golden reference resistors. The one-A4-board option (A′, profile `tessera-24-a4`, [design note](designs/one-board-24/README.md)) is **parked** as the fallback; the flat one-matrix fabric was dropped. The flat `tessera-24` profile stays Studio's default as a placeholder (Rev-1 × 3 on one matrix) until the dual-fan preset is re-seated for modules (ADR-004 follow-up 6).
- Taps (`2` AWG + `4` scope per module) probably limit partitioning before bay count does.

Workflow: one PR per stage, based directly on `main` (no stacked PRs).

---

## GitHub Projects Setup

### Milestones (1 per Phase)
1. `Phase 0: Digital Twin & Tessera Studio v0`
2. `Phase 1: Manual-Swap 8-Bay Baseboard & Blank Tiles (Rev-1)`
3. `Phase 2: Guarded MCP Bench & Sim-to-Real Fuzzing`
4. `Phase 3: Enclosed Cartesian Tile Swapper`

### Custom Fields (GitHub Projects v2)
- **`Status`**: `Backlog` · `Ready` · `In Progress` · `Verification` · `Done`
- **`Phase`**: `P0: Digital Twin` · `P1: Baseboard & Tiles` · `P2: MCP & Fuzzing` · `P3: Tile Swapper`
- **`Track`**: `sim-twin` · `gui-os` · `mechanical` · `pcb-hw` · `fpga` · `firmware` · `mcp-gateway` · `safety` · `robotics-vision`
- **`Priority`**: `P0-Blocker` · `P1-Core` · `P2-Nice`
- **`Start Date`** & **`Target Date`**: Enables the **Roadmap** timeline view.

### Recommended Views
1. **Roadmap (Timeline):** Grouped by `Phase`, displaying sub-phase spans and Milestone markers.
2. **Active Sprint Board (Kanban):** Grouped by `Status`, filtered to the current Milestone.
3. **Master Breakdown (Table):** Grouped by `Phase`, sorted by `Priority`, showing `Track`, `Milestone`, and linked PRs.

---

## Phase 0 — Digital Twin, Verification & Tessera Studio v0
**Milestone Goal:** De-risk the zoned electrical topology (on the 8-bay Rev-1 spec), switch parasitics, ERC guardrails, and FPGA crossbar in simulation, and launch the live interactive **Tessera Studio v0** GUI on top of a swappable `BenchBackend` that will grow into the final Control OS.

### Sub-Phases

- **0.1 — 8-Bay Board Spec, Tile Schema & Monte Carlo Bus Sizing** *(Done — Hardened in #5 / PR #24)*
  - **Deliverables:** `virtual_bench/spec.py`, `virtual_bench/router.py`, 13-tile JSON library, randomized bus-sizing sweep (`results/benchmark_results.json`).
  - **Goal / Exit Criteria:** Dedicated fixed Power/GND pads per bay (deferring universal per-pin rail clamps), `POWER_CONTACT` (`5 A / 40 V`), fixed crosspoint switch & `CH446Q` IC math (`596` switches / `6` ICs at `12 ABUS` / `3` bridge pins), non-bay endpoint exclusivity, working Power-bay rail routing, and true randomized `TILE_LIBRARY` Monte Carlo benchmark (`12 ABUS / 3 bridge pins = 98.72%`, zero silent net drops, `bridge_pins_per_digital_bay=3` locked).

- **0.2 — Deterministic Pre-Energize ERC Gate** *(Done — Hardened in #6 / PR #24)*
  - **Deliverables:** `virtual_bench/erc.py`, `virtual_bench/bench_api.py`, full `test_virtual_bench.py` ERC matrix (`18/18` CI tests green).
  - **Goal / Exit Criteria:** Shared `parse_endpoint()` closing JSON string-port bypass, full zone rail/polarity/span/empty-bay/`3.6 V` Digital ceiling validation, derived net voltage envelopes + active ESD/back-powering checks, analog/AWG contention & all-switch KCL limits, `VirtualBench` stale-route/hot-switch interlocks (`de_energize()`/`estop()`), and `39/39` ERC rules (`100%` coverage) + adversarial faults verified in CI.

- **0.3 — `ngspice` Parasitics Lab, 2-Port Co-Sim & Adaptive Fuzzer** *(Done — Hardened in #7)*
  - **Deliverables:** `virtual_bench/spice_sim.py`, `virtual_bench/fuzzer.py`, batched runner + `22/22` CI tests green, regenerated `results/benchmark_results.json`.
  - **Goal / Exit Criteria:** Op-Amp and I²C labs instantiate P0.5 routed `export_route_subckt()` netlists (unmasking `1.50 dB` `Rf=2 kΩ` DC gain error and `114.5 pF` summing-node peaking), I²C validates `30–70%` rise time + MCU & `3 mA`/FM+ sensor ACK `V_OL`, PSRR settles `352 µs` with `2.5 ns` PWL + `10 mA` Stage-2 load + `50 Ω` AWG/Bias-T attenuation, adaptive fuzzer removes all target leakage (verified under shifted `0.85 A` knee) and decouples `benchmark_adaptive_fuzzer()`, and batched `ngspice` + router caching cut full `run_all_experiments.py` runtime by >12× (`~5.7 s` Windows / `< 5 s` Linux). *(N-D active fuzzer & noise-robust 2-port SOLT de-embedding tracked into P2.4.)*

- **0.4 — Synthesizable FPGA Soft Crossbar RTL** *(Done — Hardened in #8; P1.3 FPGA Package Locked)*
  - **Deliverables:** `rtl/fpga_crossbar.v` (`fpga_crossbar_core`, `fpga_crossbar_spi`, 56-IO `SB_IO` top), `rtl/tb_fpga_crossbar.v`, `rtl/synth_check.ys`, and `yosys synth_ice40` verification in `.github/workflows/ci.yml`.
  - **Goal / Exit Criteria:** Synthesizes cleanly in CI (`3,297` `SB_LUT4`, `6 × SB_RAM40_4K` `1024×24` BRAM LA, `24 × SB_IO`, `56` exact user IOs, `0` combinational loops, `0` latches — locking Rev-1 FPGA to **`Lattice iCE40HX4K-TQ144`** or ≥64-IO Gowin), and passes all 8 expanded `iverilog -Wall` tests (12.5 MHz RP2040 SPI slave + CDC, atomic `cfg_commit`, tile-side contention sense + 2-cycle immunity + per-pin W1C, `safe_tristate_n`, circular pre-trigger/pattern/fault BRAM LA, pulse-counted glitch, const `0`/`1` tie-offs, OOB/self-loop guards, and half-duplex SWDIO/1-Wire turnaround).

- **0.5 — Rev-1 Spec Freeze & Route-to-SPICE Parasitic Back-Annotation** *(Done — #9)*
  - **Deliverables:** Frozen Rev-1 constants (`12 ABUS`, `3` digital bridge pins/bay, 4-layer bus trace `C`, 6-IC `CH446Q` bank mapping & off-state `C_oss`) in `virtual_bench/spec.py` and `docs/ADR-001-architecture-baseline.md`, aligned `RouteBranch`/`RouteAllocation` parasitics in `virtual_bench/router.py`, automated SPICE subcircuit exporter (`virtual_bench/spice_backannotate.py` + `VirtualBench.export_spice_netlist()`), P0.5 unit + live `ngspice` tests (`21/21` CI tests green), and regenerated `results/benchmark_results.json`.
  - **Goal / Exit Criteria:** Any routed netlist exports a back-annotated `ngspice` subcircuit automatically (symmetric π-branch star for passive fabrics, active `5 ns` delay buffer for `FPGA_CROSSBAR`); 8-bay Rev-1 spec frozen in code and ADR-001.

- **0.6 — `BenchBackend` Daemon & Tessera Studio v0 GUI** *(Done — #10; GUI superseded by the 0.8/0.9 redesign)*
  - **Deliverables:**
    - `virtual_bench/bench_api.py` lifecycle & OCP hardening (`remove_tile()`, `disconnect_net()`, `clear_rail()`, `clear_board()`, `get_state()`, per-bay OCP `current_limit_a`, simulated `INA219` telemetry).
    - `studio/backend/` (`FastAPI` + WebSocket daemon with pluggable `BenchBackend` ABC, Pydantic v2 schemas, `asyncio.Lock` + `asyncio.to_thread()` non-blocking `ngspice`/`iverilog`, `SimulatedBackend` wrapping `VirtualBench`, and pytest integration suite).
    - `studio/web/` (`React` + `TypeScript` + `Vite` + `Tailwind` workbench):
      - Interactive **8-Bay Board Canvas** (drag-and-drop tiles, per-bay rail & OCP sliders, pin-to-pin net wiring, live SVG router path & parasitic `R/C/L` overlays, live P0.5 SPICE `.subckt` viewer, clickable ERC error/warning inspector, persistent `ENERGIZE` / `E-STOP` top bar).
      - Interactive **Virtual Instrument Rack** (100% live on-demand `ngspice` Op-Amp Bode/step, I²C eyes, PSRR replay, 2-port co-sim, adaptive fuzzer + SOA trip verifier, and `iverilog` FPGA Logic Analyzer timing view).
      - Live **Event & Safety Console** streaming ERC blocks, SOA trips, E-STOP latches, and simulation logs over `/ws/events`.
  - **Goal / Exit Criteria:** Verified end-to-end live in browser (circuit build → 12V ERC fault block → fix → energize → live `ngspice`/`iverilog` captures → `E-STOP`) with zero precomputed JSON dependency and full CI coverage (`virtual-bench` + `studio-backend` + `studio-web`).

- **0.7 — Hybrid Analog Matrix, FPGA PnR Timing Gate & Scope Alignment** *(Done — #29 / PR #30)*
  - **Deliverables:**
    - `CH446Q_PASS` limit `±12 V` → **`±6 V`** (`12 V` span, within the `13.2 V` recommended / `16 V` abs-max datasheet rating); Analog `VPOS`/`VNEG` pads rated `±15 V`.
    - `ADG1414_HV` switch model + **`2` `HV_ABUS` express lanes** (`4 × ADG1414`, `16` taps: `A0`–`A2` `P1/P6/P7`, `RC0`–`RC1`, `SCOPE_CH1`–`CH2`, `AWG1`); `AutoRouter` auto-promotes `> ±6 V` / `HV_ANALOG` nets onto them; `erc.py` `CROSSPOINT_OVERVOLTAGE` / `CROSSPOINT_VNEG_LIMIT` per net.
    - `rtl/fpga_crossbar_tq144.pcf` (`56` IOs) + `rtl/pnr_timing_check.py` (`yosys` → `nextpnr-ice40 --hx4k --package tq144` → `icetime`) in CI and pytest.
    - `studio/backend` localhost origin allowlist, `Host`-header check, cross-site request / WebSocket blocking, optional `TESSERA_API_TOKEN` session token.
    - ADR-001 Rev-1.1 amendment; regenerated `results/benchmark_results.json`.
  - **Goal / Exit Criteria:** ERC rejects `> ±6 V` nets on `CH446Q_PASS` and passes `±12`–`±15 V` nets on `HV_ABUS`; `iCE40HX4K-TQ144` places and routes with `0` unrouted nets and positive slack (`61.5 MHz` Fmax, `+4.5 ns` slack at the `48 MHz` Rev-1 clock); ADR-001, this roadmap, `#13`, and `#19` agree. *(Deferred to P1.3, issue #31: packed design uses `4,484` LCs vs. the `3,520`-LC HX4K datasheet figure — see ADR-001 A2. Decide before Digital Zone schematic capture.)*

- **0.8 — Studio Front-Panel Look** *(Done — PR #32)*
  - **Deliverables:** instrument-front-panel design system in `studio/web/src/index.css`: `panel-*` neutrals and a `signal-*` accent replacing the old slate/cyan palette, bezel / readout / softkey / lamp / baseboard / graticule classes, Barlow Semi Condensed + JetBrains Mono via `@fontsource`. Screenshots in `docs/screenshots/studio-p0.8/`.
  - **Goal / Exit Criteria:** one consistent bench-instrument look that the 0.9 workflow redesign builds on.

- **0.9 — Tessera Studio Workflow Redesign** *(Done — #33–#36, PRs #37–#41; builds on the 0.8 look)*
  - **Deliverables (staged, one PR each):**
    1. **Shell & safety (#33):** safety header (E-STOP, 4-state status pill, backend mode, link), global capture-phase `Shift+Escape` E-STOP, locked `--color-safety-*` tokens that themes cannot override (E-STOP red, live green, warn amber, SOA magenta), zone colours with **analog = violet** (was amber) so a zone never reads as an ERC warning, `1 Macro` · `2 Schematic` · `3 Floorplan` document tabs, and the Place → Route → Check → Energize → Measure bring-up bar.
    2. **Floorplan (#34):** (drawn from the board profile since PR #50) per-class routing overlay (`ABUS` ±6 V, `HV_ABUS` ±15 V, `BRIDGE`, `OD_BUS`, `FPGA_CROSSBAR`, `POWER_RELAY`) with R/C/L callouts, ERC markers on the offending net, rail/OCP inspector with the ABUS-over-±6 V warning and HV_ABUS fix.
    3. **Sub-CCT Schematic (#35):** pan/zoom schematic over the same project state, lasso partitioning into Sub-CCTs, live V/mA/H-L badges, hot-switch lockout while energized.
    4. **Macro sheet, instruments & imports (#36):** read-only System Macro Sheet with boundary-port coupling badges and the Rev-1 tap budget, float-or-dock instruments on a shared timeline, 3-curve Δ audit scorecard, `*.tessera.json` open/save and SPICE/KiCad/CSV import wizard.
  - **Goal / Exit Criteria:** Studio follows the bring-up workflow end to end in SIMULATED mode at 1366×768, safety colours stay fixed under any theme, and multi-board views stay read-only until the backend supports boundary coupling. *(Desktop app, #69: Tauri shell with the daemon frozen by PyInstaller and ngspice bundled on Windows, in `studio/desktop/`; CI builds the Windows and Linux installers.)*
  - **Known limits (as shipped):** Sub-CCT assignments live in browser `localStorage` until the project is saved to `*.tessera.json`; the Δ audit **Live** column stays empty without a HYBRID/HARDWARE backend; the macro sheet is read-only; the import wizard only maps parts to catalog tiles (full import is 0.10). PR #42 fixed the `mixed_signal_buck` preset tile (`INA240_CSA` → `INA219_CSA`).

- **0.10 — Design Import, Sub-CCT Partitioning & Per-Part Evaluation** *(Done — #43–#48, stages 1–6 in PRs #56–#61; decisions in [ADR-002](ADR-002-design-import-subcct-pipeline.md), PR #49; board profiles done in PR #50)*
  - **Core intent:** import a full schematic or SPICE design, auto-partition it into Sub-CCTs sized per zone under the board profile's caps, reroute, replay boundary signals, evaluate part by part, then recombine.
  - **Deliverables (staged, one PR each):**
    1. **Simulate imported decks as-is (#43):** sandboxed `POST /api/spice/run` runs an uploaded `.cir`/`.sp` deck with its own `.subckt`/`.model`/`.param` and `.op`/`.dc`/`.ac`/`.tran` analyses in ngspice; results plot in the instrument dock and become the Δ audit "ideal" curve. *(Done: `virtual_bench/deck_runner.py`, Studio "Simulate as-is"; the import wizard now reads only the top-level circuit and maps X instances through their subcircuits.)*
    2. **Design IR & pin maps (#44):** *(Done: board profiles in PR #50; design IR, parsers, pin maps, auto placement/wiring and project save in PR #57. `virtual_bench/design_ir.py`, `pin_maps.py`, `design_map.py`, `placer.py`; Studio **Design** tab. The dual-fan deck imports with 0 errors, round-trips through the IR with identical `.meas` results, and places, routes and passes ERC on both profiles; on Rev-1 the parts that do not fit are listed for stage 3.)* one hierarchical design model for SPICE and KiCad imports, stored in `*.tessera.json`; every ngspice element type parsed; per-tile symbol-pin → tile-pin maps so imported nets wire automatically; a **board profile** (bays per zone, pins, fabric, taps) served by the backend replaces every hard-coded 8-bay layout, with the 24-bay `9D + 9A + 6P` board as Studio's default and Rev-1 (8 bays) kept as the proof-hardware profile.
    3. **Auto-partitioner (#45):** *(Done in PR #58: `virtual_bench/partitioner.py`, `POST /api/design/partition`, Studio Design tab **Sub-CCTs** panel and per-part Sub-CCT column. Fixtures `two_stage_buck.cir` and `sensor_mcu_adc.cir` split within every constraint on Rev-1 and fit whole on 24 bays; dual-fan fits in 2 Sub-CCTs / 4 boundary nets on 24 bays and is reported as not fitting Rev-1 because the INA input loop needs more than 3 analog bays.)* split a design into Sub-CCTs that each fit the board profile's bays per zone, pins per bay, zone voltage ceilings and boundary tap budget (Rev-1: `3D + 3A + 2P`, ≤ 2 AWG, ≤ 4 scope); fewest boundary nets, cuts at low-impedance driven nodes, never through a feedback loop; lasso stays the manual override.
    4. **Per-Sub-CCT place & reroute (#46):** *(Done in PR #59: `virtual_bench/subcct_deck.py`, `POST /api/design/subcct/{k}/load`, `GET /api/design/subcct/{k}/deck?mode=matrix|ideal`, Sub-CCT stepper on the floorplan, Load / Matrix / Ideal / deck buttons per Sub-CCT. Fixture Sub-CCTs route, pass ERC and run in ngspice; the second stage of `two_stage_buck.cir`, replayed with the first stage's output, matches the whole design within 2 %.)* place parts on tiles/bays, wire via pin maps, run `AutoRouter` + ERC + route-to-SPICE back-annotation per Sub-CCT.
    5. **Boundary replay & evaluation (#47):** *(Done in PR #60: `virtual_bench/subcct_eval.py`, `POST /api/design/evaluate`, "Δ audit by Sub-CCT" panel in the Design tab, report saved in the project. Replay comes from one whole-design run with ammeters at the cuts, so it is open loop and order-free; isolated `two_stage_buck.cir` Sub-CCTs match the whole design within 1 %, the board costs about 2 % on stage 2's output swing.)* PWL replay of boundary waveforms through the AWG model, 2-port loads on outputs, `SIM-ONLY` badge past the tap budget; per-Sub-CCT Δ audit.
    6. **Recombine & live macro sheet (#48):** *(Done in PR #61: `virtual_bench/recombine.py` stitches every Sub-CCT, on its own routed board, back into the whole design (cables at the boundary ports, one shared bench supply), `POST /api/design/recombine`, `GET /api/design/report` (Markdown), Recombined panel in the Design tab, and the System Macro Sheet goes live from the design partition with Δ and recombined verdicts. Sub-CCT netlists are swapped in rather than reduced behavioural models; see ADR-002 §8.)* behavioral model per Sub-CCT, whole-design re-simulation with the models swapped in, live System Macro Sheet and a report.
  - **Bench supply & expected transients (done, outside the staged list):** VIN_PWR is a CV/CC bench supply with a settable current limit (default 5 A, max 10 A) and an optional 1–20 ms soft-start ramp, saved with the project (`POST /api/supply`, Studio **Bench Supply** instrument); it never edits the imported circuit. ENERGIZE runs a power-up model over the Power tiles' input capacitance. A current-limit stretch inside an **expected-transient rule** (target SUPPLY, a net or a bay; max time in CC; time window after energize) is a warning in the Δ audit and event log; anything else trips (`SUPPLY_OCP_TRIP` / `EFUSE_TRIP`) and the bench stays off. E-STOP and the energized interlock are unchanged.
  - **Goal / Exit Criteria:** A fixture design (2-stage analog + buck) imports from SPICE, simulates as-is, splits into Sub-CCTs that each route and pass ERC, and recombines within the Δ audit limits of the original deck, all in SIMULATED mode. The same project drives hardware in P2.4.
  - **Reference design:** [`docs/designs/dual-fan-demo`](designs/dual-fan-demo/README.md), a full-capability demo (24 V → 12 V/5 V bucks, mV thermocouple INA, photodiode TIA, ADS1115 + RP2040 fan curve, 25 kHz PWM, 1.8 V I2C domain). Ships as a self-contained ngspice deck with Δ-audit reference values and as the 24-bay Studio preset `dual_fan_demo`.

- **0.11 — Passive Tiles, Loop-Local Rule & Project Tiles** *(Core done — #65, PR #71; decisions in [ADR-003](ADR-003-passive-tiles.md), PRs #62 and #64; open items below)*
  - **Deliverables:** loop finder (`virtual_bench/loop_local.py`); `PT-Q4`/`PT-S4`/`PT-G4` passive tiles and universal `OPA2172_DUAL`/`OPA4172_QUAD` IC tiles; the placer seats each amplifier loop as one project tile and its loop parts never cross the matrix; project-tile build sheet, registration and the check before ENERGIZE (`virtual_bench/project_tiles.py`, `/api/design/project-tiles`, Studio Design tab **Project tiles** panel).
  - **Goal / Exit Criteria:** the dual-fan INA reads within 1 % of ideal in matrix mode. *(Met on the first reading: gain `+0.8 %`, readings `+0.1 %` to `+0.7 %`, no oscillation, fan 2 runs. The step-1 reading was `−1.2 %` (accepted, #65 closed) until the reference dividers took 3.3 V from the bay's `VPOS` pad instead of a `130 Ω` matrix route (PR 80). Analog bays 11 → 7 on `tessera-24`; the design now fits Rev-1.)*
  - **Still open (found in the ADR-004 re-run, PR 89):** once the INA's `2.5 V` reference has settled, the lowest reading (`temp_s1`) is **`+3.2 %` high on every board**, flat and module builds alike. The INA reference pin is one `65 Ω` switch hop from the lane its buffer regulates, and the difference stage pulls current through it (ADR-004 §4). The flat board's `+0.14 %` first reading passes only because a settling error cancels it. Fix options: sense the reference at the pin (Kelvin tap) or put the reference buffer on the project tile; then re-check the exit criterion with settled readings.
  - **Done since (all merged):**
    - **Supply ripple on the board (#66, PR 75):** both ripples were model artifacts. The 12 V `+94 %` came from matrix decks that put the output caps behind the switches (now `−6 %`, WARN); the `avdd` `1 → 14 mV` was solver glitches at PWM edges (Sub-CCT decks now use a lumped FPGA delay).
    - **Progress and cancel for long runs (#67, PR 74):** simulate as-is, evaluate and recombine show progress, elapsed time and a **Cancel** that stops ngspice and leaves the project as it was; `--slow-sim` slows runs down so Cancel can be tried. Checked by hand on two Windows machines (#67 closed 2026-12-13).
    - **Frontend tests (#68, PR 73):** Vitest component tests against a fake daemon with captured fixtures, in CI.
    - **Studio fixes (PR 76):** number fields that accept typing (`NumberInput`), value ticks and units on every plot's y axis.
    - **Pin labels (PR 77):** rename tile pins for display (per design, or on a registered project tile); nets, routes and ERC keep using pin numbers.
    - **Undo / redo (PR 84):** history kept in the daemon, last 100 board and design edits, same interlocks as the edit it reverts.
    - **Errors and right-click menus (PR 86):** every refusal comes back as a structured error with a hint, the affected bays/pins/nets and fix actions; a popup explains locked actions; bay, pin, net and board menus.
    - **Desktop app (#69, PR 78):** see 0.9. The installer was checked on a clean Windows PC with no Python, Node.js or ngspice (2026-12-13).
    - **Studio audit 2026-12 ([combined report](audit/2026-12/README.md), PRs 91-99):** eight lenses, about 2.4 / 5 against industry tools, gates G0-G3. Fixes merged: daemon safety (PR 100: only Reset clears the E-STOP latch, lock-free E-STOP, preset/clear refused while energized, logging), CI and repo hygiene (PR 101: hash-pinned Python locks, SHA-pinned actions, Windows test leg, ngspice 47, one version, CHANGELOG), Studio web (PR 102: ESLint/Prettier, request lanes, error boundaries, contrast, keyboard tile placement, header title), simulation false-PASS fixes (PR 103: `4k7`, CH446Q 15 mA, missing `.meas` = FAIL, partly-simulated tags), launcher Ctrl+C and timeline labels (PR 113), plot units and unit picker (PR 114), the dual-fan 12 V ripple reading differently on ngspice 42 and 47 ([investigation](investigations/2026-12-ngspice-pulse-zero-width.md): a zero-width PULSE changed meaning in ngspice 46; decks fixed, Studio warns). Golden-circuit benchmark in PR 98. Open: Gate 1 items (firmware safe state, power state machine, config revisions, auth token, E2E tests), switch corners and the extended loop-local rule (X-09), releases and signing.
  - **Rip-up and reroute (done, [design note](designs/rip-up-reroute/README.md)):** literature-survey takeaway 4. When the router's first pass leaves a net without a lane, an exact rip-up pass moves routed nets to make room, or names the nets that compete for too few lanes; nets no lane can reach are reported as placement problems. The 16 global analog lanes are strictly non-blocking up to 16 nets that need one (`lane_budget.py`); the dual-fan needs 8. RT-04 (±12 V op-amp) still needs decision B3: its pins have no HV tap.
  - **Verdict uncertainty (done, [ADR-005](ADR-005-verdict-uncertainty.md)):** every Δ-audit and recombined row carries `Δ ± U` (k = 2) from the cut, the switch R range (datasheet typical to hot), the solver and fast spikes; bands stay 2 % / 10 %, verdicts use a guard band of `U` and a row that straddles an edge is INCONCLUSIVE. Opt-in switch-corner runs replace the estimate with a simulated range (audit X-09, part). Literature takeaway 2 ([survey](research/published-literature.md) §5.1). Next: an instrument term once hardware measures (P1/P2), and Type A repeats.
  - **Fabric rules from the research (done, [design note](designs/fabric-rules/README.md)):** ERC `FORCE_SENSE_SHARED` (current and a measurement/reference must not share crosspoint hops, with fix options), parallel path stacking (default: rails 3, DC feeds 2, signals 1; a stacked lane adds its whole capacitance), sticky re-routes (`?fresh=true` for the old behaviour), and a per-board calibration table (`~/.tessera/calibration/`) that the router and the twin route with. Hardware asks for #13/#14/#15 are listed in the note.
  - **Not yet tracked:** the INA reference-pin fix (Kelvin tap or reference buffer on the project tile) and a router hint that keeps both nets of a differential pair on the same kind of lane (ADR-004 follow-ups); the RC-bank ground return (microvolt ripple after the INA filter); the DC-only loop check (a wrong `Cf` is not caught), passive-tile load sheet and DMM check in the twin (ADR-003 §5; hardware check in 1.4), switch-selected values (§4a).

---

## Phase 1 — Manual-Swap 8-Bay Baseboard & Blank Tile Ecosystem (Hardware Rev-1)
*Rev-1 is the 8-bay proof board and module 1 of the 24-bay `9D + 9A + 6P` board. Phase 1 starts once the Studio software is finished (Roshan, 2026-12-10). The 24-bay build (three modules on a backplane, [ADR-004](ADR-004-24-bay-board-build.md)) follows once Rev-1 is proven.*

*Board outline comes last: the parts that set the module and backplane size are tracked in [parts to lock](hardware/parts-to-lock.md). Its first item is decided (2026-12-22): 20 MOSFET power switches and 2 sense switches per module, down from 48 ([power switch study](hardware/power-relay-study.md)).*

**Milestone Goal:** Fabricate, assemble, and bring up the physical manual-swap 8-bay proof station (zero robotics), proving low-resistance magnetic contacts, clean zoned signal integrity, hardware safety interlocks, and live telemetry inside Tessera OS.

### Sub-Phases

- **1.1 — Mechanical Pocket & Magnetic Contact Test Coupon**
  - **Deliverables:** 3D-printed / stacked-FR4 chamfered pocket funnel (`±0.3 mm` capture), SMT spring-leaf finger vs. short SMT pogo pin evaluation (`30–50 gf/pin`), `Ø6×2 mm N52` magnet preload (`~600+ gf`) and asymmetric/polarity keying; seating checks for taller project tiles (ADR-003 §4b); choice of the analog-bay tile control line for switch-selected passives (ADR-003 §4a).
  - **Goal / Exit Criteria:** `< 50 mΩ` contact resistance across 100+ manual seat/lift cycles; physical keying makes `180°` reverse insertion impossible; taller project tiles (IC tile + loop cell or blade) seat and keep contact.

- **1.2 — Panelized Blank Tile Library: Base, Passive & Loop Tiles, Adapter Tiles** *(tile family per [ADR-003](ADR-003-passive-tiles.md); issue #12)*
  - **Deliverables:** KiCad designs & JLCPCB/PCBA panel for:
    - **Base tiles:** `1U-Passive` (`18×18 mm`, the passive-tile blank), `1U-Small-IC` (`18×18 mm`), `2U-Med-IC` (`36×18 mm`), `1U-Power`, `2U-Proto`.
    - **Passive tiles (analog bays only):** `PT-Q4` (4 independent parts), `PT-S4` (jumpers per part: own pin / GND pad / common node), `PT-G4` (all to the GND pad), each in THT-socketed and SMT variants; built on `1U-Passive`; these supersede `PASSIVE_RC_PAIR`. Loop-local passives never go on passive tiles.
    - **Universal IC tiles** with a top stack header, plus **preset SMT loop cells** (the default) and **blades** (upright PCBs for many parts or presets) that carry each amplifier's loop passives (ADR-003 §4b). Stacked cells (≤ 4 layers, low-value parts at the bottom) and a 2U carrier are fallbacks for trials.
    - **Project tiles:** after simulation, Studio's build sheet tells the user which IC tile and loop cell or blade to assemble; the user latches and registers it, and the placer and robot treat it as one tile.
    - DIP-switch passive options on IC tiles (ADR-003 §4a).
    - `Qwiic`/`Pmod`/`mikroBUS` adapter tiles, AprilTag/DataMatrix fiducials on a tile edge or small lid, and optional `AT21CS01` 1-Wire ID EEPROM pads (holds SMT part values and the project-tile record). Every tile records its height for the Phase 3 Z axis and keeps a clear pick surface (ADR-003 §6).
  - **Goal / Exit Criteria:** All tile types pass JLC DFM/PCBA checks, seat cleanly in the P1.1 test pocket and map to the JSON tile schema; panel populated with reference DUTs (`RP2040`, `BME280`, `OPA172`, `PT-Q4`/`PT-S4`, `TPS5430`, `SHUNT_100MOHM`); every tile registered via declarative JSON.

- **1.3 — 8-Bay 4-Layer Zoned Baseboard Schematic & PCB** *(first: decide the FPGA logic-cell overflow, #31)*
  - **Deliverables:** KiCad schematics, 4-layer PCB layout, BOM/CPL, and DFM review for:
    - `RP2040` supervisory MCU + USB-C control interface
    - Digital Zone (`D0`–`D2`): **`Lattice iCE40HX4K-TQ144`** FPGA (P0.7-verified `rtl/fpga_crossbar_tq144.pcf` pinout, `48 MHz` clock from RP2040) + `100 Ω` series protection + `SN74CB3Q` open-drain switches + 3 bridge pins/bay
    - Analog Zone (`A0`–`A2`): quiet `±12 V`…`±15 V` linear rails on dedicated `VPOS`/`VNEG`/`GND` bay pads + hybrid analog fabric: `6 × CH446Q` at `±6 V` (`12 ABUS` + `4 BRIDGE`) and `4 × ADG1414` at `±15 V` (`2 HV_ABUS` lanes tapping `A0`–`A2` `P1/P6/P7`, `RC0`–`RC1`, `SCOPE_CH1`–`CH2`, `AWG1`) + onboard R/C decade banks
    - Power Zone (`P0`–`P1`): `2 oz` copper pours + 20 MOSFET power switches and 2 sense switches (decided 2026-12-22) + Kelvin shunts
    - Protection & Taps: per-bay `INA219` + `TPS229xx` eFuse on dedicated bay power pads (no per-pin rail clamps in Rev-1, per ADR-001), 4× SMA/BNC scope taps, AWG & DMM/SMU tap bus, partitioned digital/analog/power ground returns.
  - **Goal / Exit Criteria:** Zero DRC/ERC errors, JLCPCB/PCBA DFM verified, Rev-1 boards fabricated and assembled.

- **1.4 — Baseboard Firmware, FPGA Bitstream & Self-Diagnostics**
  - **Deliverables:** Synthesized `fpga_crossbar.v` bitstream built from the P0.7 `fpga_crossbar_tq144.pcf` constraints; `RP2040` firmware controlling SPI crosspoints, relays, eFuses, FPGA config, pre-power tile voltage-rating lock, and automated 4-wire/shunt contact-resistance self-test; serial/USB RPC protocol; pre-energize passive check (ADR-003 §5: DMM/SMU reads each passive-tile position) and project-tile ID check against the `AT21CS01` record (ADR-003 §4b).
  - **Goal / Exit Criteria:** Firmware blocks mismatched rails before energize, completes full bay continuity/contact-resistance sweep in `< 2 s`, and trips eFuse/FPGA contention cutoff cleanly under induced faults.

- **1.5 — Hardware Bring-Up, Sim-to-Real Calibration & OS Telemetry**
  - **Deliverables:** Bench measurements of real `R_on`, `C_gnd`, op-amp `Rf` stability, I²C `400 kHz`/`1 MHz` waveforms, and power-path drop; `HybridBackend` driver plugging real hardware telemetry (`INA219` mA/V, contact-resistance heatmap, eFuse/contention status) into **Tessera OS**.
  - **Goal / Exit Criteria:** Measured parasitics back-ported into `virtual_bench/spec.py` within `±15%` of Track A model; all 3 zones verified live from Tessera OS.

- **1.6 — 24-Bay Build: Backplane & Module Connector** *([ADR-004](ADR-004-24-bay-board-build.md) option B, chosen 2026-12-13; #83)*
  - **Deliverables:** a backplane carrying the 16 global analog lanes, the instruments, the Kelvin sense tap and a golden reference resistor, plus an about 92-pin module connector (Rev-1 is module 1 and must self-test alone with its own golden resistor), slot-ID straps and the E-stop / `SAFE_TRISTATE_N` chain across modules. Fallback if the 2-slot bring-up goes badly: the parked one-A4-board option ([design note](designs/one-board-24/README.md)).
  - **Goal / Exit Criteria:** the three-module build carries the dual-fan design with the twin's lane numbers confirmed on hardware (lane idle C, cross-module path R and C) to within the 1.5 tolerance.

---

## Phase 2 — Guarded Local MCP Bench & Live Sim-to-Real Fuzzing Loop
**Milestone Goal:** Integrate lab instruments, hardware-enforced thermal/electrical safety, and a semantic MCP gateway so an AI agent can autonomously test, characterize, and fuzz real silicon with live visibility in Tessera OS.

### Sub-Phases

- **2.1 — Bench Instrument & Debug Probe Drivers**
  - **Deliverables:** Local Linux Python drivers (`pyvisa` SCPI for programmable PSU, LAN/USB oscilloscope, AWG, DMM/SMU, e-load; `openocd` & `sigrok-cli` wrappers for DUT flashing and UART/logic capture; overhead & USB thermal camera capture).
  - **Goal / Exit Criteria:** Deterministic capture/control API with automated timeout recovery and downsampled waveform streaming to Tessera OS.

- **2.2 — Hardware-Enforced Safety Supervisor**
  - **Deliverables:** Independent safety daemon & hardware interlocks enforcing PSU OVP/OCP clamps, mandatory rail-off before relay/crosspoint/tile changes, enclosure lid interlock, and USB thermal camera (`FLIR Lepton` / `InfiRay`) **`85 °C` hard rail cutoff**.
  - **Goal / Exit Criteria:** Fault-injection tests verify safety layer kills power independently even when the AI client crashes or sends out-of-SOA commands.

- **2.3 — Semantic MCP Server & Live Agent Console**
  - **Deliverables:** Production MCP server wired to the shared `BenchBackend` daemon exposing `matrix_route`, `psu_set`, `scope_capture`, `dut_flash`, `dut_uart_exchange`, `camera_snapshot`, and `fuzz_stage`; live **MCP Agent Stream** + human pause/step/E-Stop controls in Tessera OS.
  - **Goal / Exit Criteria:** An AI agent completes a full debug session on physical hardware (catches ERC error, fixes config, flashes DUT, captures scope trace) using only semantic MCP tools while Tessera OS mirrors state in real time.
  - **Already in place:** the daemon owns every PASS/FAIL ([ADR-005, "Who decides"](ADR-005-verdict-uncertainty.md#who-decides)); no API call or project file can state one. Still to do here: compare an agent's changed design with the one it was given.

- **2.4 — Live Subcircuit Characterization & Adaptive Silicon Fuzzing**
  - **Deliverables:** Automated 2-port impedance loading sweeps, Stage-1 buck ripple capture → Stage-2 AWG+bias-T PSRR injection, SPICE parasitic back-annotation diffing, and closed-loop adaptive fuzzing on a 2-stage analog + buck converter DUT.
  - **Goal / Exit Criteria:** System autonomously identifies real silicon failure corners (inductor saturation knee, op-amp overdrive/phase reversal, PSRR feedthrough, or MLCC/LDO anomalies) and exports a calibrated behavioral digital twin. Runs on imported designs through the 0.10 pipeline (ADR-002), with hardware in place of simulation.

---

## Phase 3 — Enclosed Cartesian Tile Swapper & Unattended Runs
**Milestone Goal:** Add vision-guided robotic tile swapping inside an interlocked enclosure for fully unattended multi-stage characterization and physical Monte Carlo silicon-variance sweeps.

### Sub-Phases

- **3.1 — Enclosed Cartesian XYZ Gantry & Picker Head**
  - **Deliverables:** OpenPnP-style XYZ frame mounted over the baseboard (travel sized for the chosen board profile: about `400 mm` in X for the 24-bay board's one row of three modules, ADR-004; per-module fiducials and homing), magnetic/vacuum or parallel-jaw tile picker, axis travel + Z-force limit switches, interlocked safety enclosure, and EMI/ground-return separation from analog buses; Z travel and picker clearance for tiles of different heights (project tiles, stacked cells, blades; ADR-003 §6).
  - **Goal / Exit Criteria:** Repeatability within `±0.2 mm` (inside `±0.3 mm` chamfered bezel capture) achieving `> 99%` seat reliability across 100 automated swaps.

- **3.2 — Overhead & Toolhead Vision Pipeline**
  - **Deliverables:** AprilTag/DataMatrix detection across every bay of the active board profile and the storage trays, startup fiducial homing to null mechanical drift, and live annotated camera feeds inside Tessera OS.
  - **Goal / Exit Criteria:** Zero misidentified tiles; automatic bay/tray inventory reconciliation and coordinate recalibration on every startup.

- **3.3 — Safe Swap Orchestrator & Tray Manager**
  - **Deliverables:** Swap state machine (`power-down -> verify 0 V -> unseat -> swap -> vision verify -> contact resistance self-test -> passive check -> route -> energize`), retry/reseat recovery for high-resistance pads, and tray inventory of pre-loaded tiles (passive values and topologies, project tiles; the robot swaps whole tiles, never single parts, ADR-003 §6) + manual XYZ jog panel in Tessera OS kiosk mode.
  - **Goal / Exit Criteria:** Hot-swapping is impossible by state-machine + hardware interlock; dirty/misaligned contacts are caught and recovered automatically.

- **3.4 — Unattended Multi-Stage & Physical Monte Carlo Validation**
  - **Deliverables:** Batch job queue in Tessera OS executing multi-stage subcircuit characterization and automated 3–5 sample tile swaps (logging die temperature and part-to-part variance); value sweeps use pre-loaded passive tiles from the tray (ADR-003 §6).
  - **Goal / Exit Criteria:** Complete an unattended multi-hour run characterizing a multi-stage circuit across multiple physical IC samples and generating a verified behavioral twin report.

---

## Future Ideas (not scheduled)

- **Rack-style design library** ([concept note](concepts/rack-design-library.md), 2026-12-14): without the robot, modules become rack sleds holding seated circuits that people or agents lease and run remotely through the P2 MCP bench. A long-term fork only; the desk bench (ADR-004, three modules plus a backplane) stays the first target.
