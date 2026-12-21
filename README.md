# Tessera — Automated Rapid Electronic Development Station

**Tessera** is a **zoned programmable circuit matrix** with self-aligning magnetic spring-contact tiles, built-in instrument taps, hardware-enforced safety guardrails, and an AI-driven subcircuit characterization & adaptive hardware fuzzing loop.

Instead of wiring an entire 50-chip PCB on a high-parasitic breadboard or relying on manual probing, Tessera characterizes designs **one functional subcircuit at a time** under real impedance loading and power-rail ripple, builds a calibrated behavioral digital twin, and actively fuzzes real silicon to catch failure modes SPICE macromodels miss.

**Core workflow ([ADR-002](docs/ADR-002-design-import-subcct-pipeline.md), roadmap 0.10):** import a fully drawn schematic or SPICE design → simulate it as-is as the reference → auto-partition it into **Sub-CCTs** sized per zone under the board profile's caps → place and reroute each Sub-CCT → replay boundary signals and evaluate part by part → recombine into a verdict on the whole design.

**Board size is a profile, never a constant.** The 8-bay `3D + 3A + 2P` **Rev-1** board is proof-of-concept hardware. The target board is **24 bays (`9D + 9A + 6P`)**, roughly two breadboards' worth, and the long-term goal is 2–4 breadboards' worth. Studio defaults to the 24-bay `tessera-24` profile; `rev1` stays selectable.

---

## Core Architecture

- **Rev-1 Proof Baseboard, 8 bays in 3 zones (`3D + 3A + 2P`)** — the module the 24-bay board is planned around:
  - **Digital Zone (`D0`–`D2`, 8 pins/bay):** Lattice `iCE40HX4K-TQ144` FPGA soft crossbar (`48 MHz` system clock, `~61 MHz` post-route Fmax, inline glitch injection, 3-cycle hardware contention cutoff, built-in BRAM logic analyzer) + `SN74CB3Q` low-capacitance open-drain bus switches (`I2C`/`1-Wire`) + 3 bridge pins per bay.
  - **Analog Zone (`A0`–`A2`, 8 pins/bay):** Quiet `±12 V`…`±15 V` linear rails on dedicated bay pads + hybrid analog fabric: `±6 V` `CH446Q` crosspoints (`12 ABUS` + `4 BRIDGE` lines) and `2` `±15 V` `ADG1414` `HV_ABUS` express lanes for high-swing / low-`R_on` nets + onboard programmable R/C decade banks.
  - **Power Zone (`P0`–`P1`, 6 pins/bay):** `2 oz` copper pours + milliohm MOSFET switches (`3 A` continuous) + Kelvin shunts to PSU/e-load + 2 bridged `CTRL_FB` pins.
  - **Safety & Instrument Taps:** Dedicated fixed Power & GND pads per bay with per-bay `INA219` + eFuse load switches, SMA/BNC scope & AWG taps (`2` AWG + `4` scope per module), deterministic pre-energize ERC (`39/39` rules verified), and independent `85 °C` thermal auto-cutoff.
- **24-Bay Target Board (`9D + 9A + 6P`, `tessera-24` profile)**:
  - Same `3:3:2` zone mix as Rev-1. **Build ([ADR-004](docs/ADR-004-24-bay-board-build.md), #70):** **three Rev-1 modules on a backplane** (chosen 2026-12-13; `tessera-24-modular` profile, backplane and connector #83). The flat one-matrix fabric was dropped, and the one-A4-board option (`tessera-24-a4` profile, [design note](docs/designs/one-board-24/README.md)) is parked as the fallback.
  - Both use a **hierarchical fabric**: each module keeps its own Rev-1 crossbar and local buses, joined by **16 global analog lanes** (decided 2026-12-12): `35` `CH446Q` (with the Kelvin-sense and golden-reference self-test ports) and `19` `ADG1414`, against `44` and `36` for a flat 24-bay matrix. Instruments sit on the global lanes.
  - The `tessera-24` profile (Studio default) is still the flat Rev-1 × 3 placeholder; the two ADR-004 profiles are selectable on the floorplan.
  - Taps (`2` AWG + `4` scope per module) will probably limit how a design is partitioned before the bay count does, so taps should grow with bays.
- **Five-Piece Standardized Blank Tile Library (`1U = 18×18 mm`, `2U = 36×18 mm`)**:
  - `1U-Passive`, `1U-Small-IC`, `2U-Med-IC`, `1U-Power`, `2U-Proto` (plus `Qwiic`/`Pmod`/`mikroBUS` adapters), with chamfered magnetic self-alignment (`±0.3 mm`), polarity keying, AprilTag optical ID, and declarative JSON pinouts.
- **Unified Control Stack (`BenchBackend` → `Tessera OS` + MCP Gateway)**:
  - One local Python daemon serves both the **Tessera Studio / OS** web GUI (Phase 0 simulation workbench → Phase 3 kiosk Control OS) and the **semantic MCP server** for AI agents.

---

## Project Roadmap & Status

Full phase breakdown, sub-phase exit criteria, and GitHub Projects structure live in [docs/ROADMAP.md](docs/ROADMAP.md). Key architecture decisions are recorded in [ADR-001](docs/ADR-001-architecture-baseline.md) (Rev-1 hardware + software stack, Rev-1.1 amendment from P0.7), [ADR-002](docs/ADR-002-design-import-subcct-pipeline.md) (design import → Sub-CCT pipeline, board profiles), [ADR-003](docs/ADR-003-passive-tiles.md) (passive tiles, loop-local passives, project tiles) and [ADR-004](docs/ADR-004-24-bay-board-build.md) (how to build the 24-bay board, global lane count).

Pull requests are based directly on `main`, one per stage; PRs are not stacked.

| Phase | Milestone | Status |
| :--- | :--- | :--- |
| **Phase 0** | Digital Twin, Simulation Suite & Tessera Studio | **0.1–0.10 Done** (0.10: design import → Sub-CCT split → Δ audit → recombine) · **0.11 core done** (passive and project tiles, fabric rules, progress/cancel, undo/redo, error popups, pin labels, desktop app; Windows cancel and installer checked by hand, #67 closed) · **Studio audit 2026-12** ([report](docs/audit/2026-12/README.md), about 2.4 / 5): first fixes merged (E-STOP latch and lock, false-PASS verdicts, switch ratings, locked deps, lint, Windows CI), Gate 1 items open |
| **Phase 1** | Manual-Swap 8-Bay Rev-1 Proof Baseboard & Blank Tiles | Ready to start once Studio software is finished. Rev-1 is module 1 of the 24-bay board, built as three modules on a backplane (ADR-004, decided 2026-12-13; backplane #83); FPGA logic-cell decision #31 due before P1.3 |
| **Phase 2** | Guarded Local MCP Bench & Live Sim-to-Real Fuzzing Loop | Planned |
| **Phase 3** | Enclosed Cartesian Tile Swapper & Unattended Monte Carlo Runs | Planned |

### Key Track A Simulation Findings (Already Verified)
- **Bus Sizing Sweet Spot:** `12 ABUS` + `3 digital bridge pins/bay` achieves **98.72% routability** across 1,250 randomized `TILE_LIBRARY` Monte Carlo trials (`596` crosspoint switches / `6` `CH446Q` ICs, zero silent net drops — vs. `48.88%` with 2 bridge pins and `92.80%` with `10 ABUS`).
- **Deterministic Pre-Energize ERC & Interlocks:** `39/39` ERC error/warning rules (`100%` test coverage) enforce zone voltage ceilings, polarity/span, derived net voltage envelopes, active ESD clamp & unpowered back-powering blocks, all-switch KCL limits, and mandatory `VirtualBench` power-down interlocks.
- **Route-to-SPICE Parasitic Back-Annotation (Rev-1 Spec Frozen):** Any routed net or full board exports an `ngspice`-verified `.subckt` netlist (`virtual_bench/spice_backannotate.py`) uniting switch `R`/`C`/`L`, 6-chip `CH446Q` / `SN74CB3Q` / `POWER_RELAY` off-state `C_oss`, 4-layer bus trace capacitance, and active `5 ns` `FPGA_CROSSBAR` delay buffers.
- **Op-Amp Matrix Design Rule:** With P0.5 back-annotated `130 Ω` `CH446Q` `R_on` and `114.5 pF` multi-chip summing-node capacitance, low `Rf` (`2 kΩ`) fails `±0.5 dB` DC gain accuracy (`1.50 dB` error) while high `Rf` (`10–100 kΩ`) hits `2.94–18.88 dB` peaking—proving precision `Rf`/`Rg` feedback dividers should remain local on the op-amp tile.
- **I²C Switch Selection (NXP 30%–70% + Sensor ACK):** Dedicated `SN74CB3Q` (`OD_BUS0`) switches pass `400 kHz` (`129.9 ns`) and `1 MHz` Fast-Mode Plus (`39.9 ns`, `V_OL_ack = 0.204 V`), whereas `CH446Q` fails `1 MHz` sensor ACK `V_OL` (`0.408 V > 0.40 V`).
- **Settled PSRR Ripple Replay:** Stage-1 buck settled past its `23 kHz` LC resonance (`352 µs`, `87.3 mVpp` steady ripple, `2.5 ns` PWL) quantifies `~24 dB` attenuation on unbuffered `50 Ω` AWG + Bias-T injection (requiring a low-Z buffer) and `~52 dB` ripple rejection (`~100 mV` IR drop at `10 mA`) with a `10 Ω / 10 µF` RC filter.
- **2-Port Impedance Co-Sim:** Reduces inter-stage loading error from `~101%` (naive capture-and-replay) to `0.00%` in a single batched `.ac` run.
- **Target-Agnostic Adaptive Fuzzer:** Pure curvature/gradient acquisition (zero target leakage, verified under shifted `0.85 A` knee) concentrates `62.5%` of zoom samples around the saturation knee (`0.37 mA` `I_crit` error vs `2.13 mA` uniform) under hard SOA clamps.
- **Synthesizable FPGA Soft Crossbar (P1.3 Package Locked):** Verified via `yosys synth_ice40` (`3,297` `SB_LUT4`, `6 × SB_RAM40_4K` `1024×24` circular pre-trigger BRAM LA, `24 × SB_IO`, `56` exact user IOs, `0` combinational loops, `0` latches — locking Rev-1 Digital Zone to `iCE40HX4K-TQ144` or ≥64-IO Gowin) with 8/8 `iverilog` tests passing (SPI at 8 system clocks per `SCLK`).
- **FPGA Place-and-Route Timing Gate (P0.7):** `nextpnr-ice40 --hx4k --package tq144` + `icetime` in CI: `0` unrouted nets, post-route Fmax `~61.5 MHz`, `+4.5 ns` slack at the locked **`48 MHz`** clock (`100 MHz` does not close; SPI ceiling `~6 MHz`, BRAM LA `48 MS/s`). **Open for P1.3 (#31):** the packed design uses `4,484` logic cells vs. the `3,520`-LC HX4K datasheet figure.
- **Loop-Local Passives (ADR-003, 0.11):** an instrumentation amplifier whose `150 Ω` gain resistor crosses the matrix reads `46 %` low and oscillates (dual-fan reference design). Keeping each amplifier's loop parts on one **project tile**, with only its inputs, reference and output on the matrix, brings the gain within `0.8 %`. **Still open:** once its reference has settled, the dual-fan INA's lowest reading is **`+3.2 %` high on every board**, because the INA reference pin is one `65 Ω` switch hop from the lane its buffer regulates (ADR-004 §4); the fix (a Kelvin tap or the reference on the tile) is not built yet.
- **Hierarchical 24-Bay Fabric (ADR-004):** a flat 24-bay crossbar needs `5,364` crosspoints and `46 %` op-amp overshoot in the `Rf = 10 kΩ` check; three Rev-1 crossbars joined by `16` global lanes need `3,564` (`3,644–3,836` with the self-test ports), keep local loops at `22 %`, and scale linearly to 96 bays. Path stacking is for DC nets only (signals stacked: `48–79 %` overshoot).
- **Hybrid Analog Fabric (P0.7):** `CH446Q` matrix limited to `±6 V` (datasheet `13.2 V` span), plus `2` `±15 V` `ADG1414` `HV_ABUS` lanes; the router promotes `> ±6 V` / `HV_ANALOG` nets onto them and ERC blocks `> ±6 V` on the matrix.

---

## Repository Layout

```text
Tessera/
├── docs/                        # Roadmap, Architecture Decision Records (ADRs), design specs
├── virtual-bench/               # Phase 0 Track A digital twin (ERC, router, ngspice, fuzzer, Verilog RTL)
├── virtual_bench_explorer.html  # Standalone interactive Track A simulation results viewer
├── studio/                      # FastAPI BenchBackend daemon + React/TS Tessera Studio (→ Tessera OS) GUI
├── fpga/                        # [Phase 1] Target FPGA project, constraints & bitstream build
├── hardware/                    # [Phase 1] KiCad baseboard, blank tile panel & mechanical CAD
├── firmware/                    # [Phase 1] RP2040 baseboard controller & self-diagnostics
├── gateway/                     # [Phase 2] SCPI drivers, safety supervisor, thermal cutoff & MCP server
└── robotics/                    # [Phase 3] Cartesian XYZ gantry, AprilTag vision & swap orchestrator
```

*(Directories marked with future phases are added as those phases begin.)*

---

## Quick Start (Phase 0 — Digital Twin & Tessera Studio)

Requires Python `≥ 3.10`, `ngspice`, `iverilog` (Icarus Verilog), `yosys`, and Node.js `≥ 20` on `PATH`. The FPGA place-and-route timing test also needs `nextpnr-ice40` and `icetime` (IceStorm) and is skipped without them. CI uses Ubuntu packages; on older distros whose `yosys` is too old, `pip install yowasp-yosys yowasp-nextpnr-ice40` works instead.

```bash
# 1. Run Track A digital twin verification suite (Python + ngspice + iverilog + yosys)
cd virtual-bench
pip install -r ../requirements/dev.txt   # hash-pinned lock: numpy, scipy, networkx, pytest + daemon deps
pytest -v

# 2. Launch Tessera Studio (one command; see below)
cd ..
./tessera-studio.sh          # Windows: tessera-studio.bat (or double-click it)
```

The launcher checks for Python 3.10+, Node.js 20+ and ngspice (a missing ngspice or iverilog only warns, since only the instruments need them), creates `.venv` and installs the backend dependencies on first run, runs `npm ci` and rebuilds the web UI whenever `studio/web` sources are newer than the build, starts the daemon on port 8000, and opens Studio in your browser. Press Ctrl+C to stop it. Options: `--port N`, `--no-browser`, `--rebuild` (force a web build) and `--check` (set up only), plus `--slow-sim` (a test aid that slows long simulations down so Cancel can be tried). Running it again while Studio is up just opens the browser. Manual steps and dev mode (hot reload) are in [studio/README.md](studio/README.md).

Prefer an installer? The **Studio desktop app** (Windows `.exe`, Linux `.deb` / AppImage, with ngspice bundled on Windows) is built by CI; see [studio/desktop/README.md](studio/desktop/README.md).

New to Studio? Start with the plain-language **[Studio user guide](docs/USER_GUIDE.md)** (concepts, step-by-step walkthroughs, glossary) and its [demo video](docs/user-guide/tessera-studio-demo.mp4).

Open **http://127.0.0.1:8000** for the live interactive **Tessera Studio** workbench (24-bay profile by default; set `TESSERA_BOARD_PROFILE=rev1` or switch on the floorplan for the 8-bay Rev-1 board; see [studio/README.md](studio/README.md) for dev mode and API details). To inspect static precomputed Track A results without installing simulators, open `virtual_bench_explorer.html` directly in a browser.

---

## License & Security

- **Software & FPGA RTL** (`virtual-bench/`, `studio/`, `scripts/`): [MIT License](LICENSE)
- **Documentation & media** (`docs/`, screenshots, guides): [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)
- **Hardware designs** (`hardware/`, arriving in Phase 1): [CERN-OHL-P-2.0](https://ohwr.org/cern_ohl_p_v2.txt) (CERN Open Hardware Licence Version 2 — Permissive)
- **Security & hardware-safety reporting:** see [SECURITY.md](SECURITY.md)
