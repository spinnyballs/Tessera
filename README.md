# Tessera — Automated Rapid Electronic Development Station

**Tessera** is a compact, **8-bay zoned programmable circuit matrix** with self-aligning magnetic spring-contact tiles, built-in instrument taps, hardware-enforced safety guardrails, and an AI-driven subcircuit characterization & adaptive hardware fuzzing loop.

Instead of wiring an entire 50-chip PCB on a high-parasitic breadboard or relying on manual probing, Tessera characterizes designs **one functional subcircuit at a time** under real impedance loading and power-rail ripple, builds a calibrated behavioral digital twin, and actively fuzzes real silicon to catch failure modes SPICE macromodels miss.

---

## Core Architecture

- **8-Bay 3-Zone Baseboard (`3D + 3A + 2P`)**:
  - **Digital Zone (`D0`–`D2`, 8 pins/bay):** Lattice `iCE40`/Gowin FPGA soft crossbar (`100 MHz` routing, inline glitch injection, 3-cycle hardware contention cutoff, built-in BRAM logic analyzer) + `SN74CB3Q` low-capacitance open-drain bus switches (`I2C`/`1-Wire`) + 3 bridge pins per bay.
  - **Analog Zone (`A0`–`A2`, 8 pins/bay):** Quiet `±12 V`…`±15 V` linear rails on dedicated bay pads + hybrid analog fabric: `±6 V` `CH446Q` crosspoints (`12 ABUS` + `4 BRIDGE` lines) and `2` `±15 V` `ADG1414` `HV_ABUS` express lanes for high-swing / low-`R_on` nets + onboard programmable R/C decade banks.
  - **Power Zone (`P0`–`P1`, 6 pins/bay):** `2 oz` copper pours + milliohm relays/MOSFETs (`5 A` capable) + Kelvin shunts to PSU/e-load + 2 bridged `CTRL_FB` pins.
  - **Safety & Instrument Taps:** Dedicated fixed Power & GND pads per bay with per-bay `INA219` + eFuse load switches, SMA/BNC scope & AWG taps, deterministic pre-energize ERC (`39/39` rules verified), and independent `85 °C` thermal auto-cutoff.
- **Five-Piece Standardized Blank Tile Library (`1U = 18×18 mm`, `2U = 36×18 mm`)**:
  - `1U-Passive`, `1U-Small-IC`, `2U-Med-IC`, `1U-Power`, `2U-Proto` (plus `Qwiic`/`Pmod`/`mikroBUS` adapters), with chamfered magnetic self-alignment (`±0.3 mm`), polarity keying, AprilTag optical ID, and declarative JSON pinouts.
- **Unified Control Stack (`BenchBackend` → `Tessera OS` + MCP Gateway)**:
  - One local Python daemon serves both the **Tessera Studio / OS** web GUI (Phase 0 simulation workbench → Phase 3 kiosk Control OS) and the **semantic MCP server** for AI agents.

---

## Project Roadmap & Status

Full phase breakdown, sub-phase exit criteria, and GitHub Projects structure live in [docs/ROADMAP.md](docs/ROADMAP.md). Key architecture decisions are recorded in [docs/ADR-001-architecture-baseline.md](docs/ADR-001-architecture-baseline.md).

| Phase | Milestone | Status |
| :--- | :--- | :--- |
| **Phase 0** | Digital Twin, Simulation Suite & Tessera Studio v0 GUI | **Complete (0.1–0.6 Done)** |
| **Phase 1** | Manual-Swap 8-Bay Zoned Baseboard & 5 Blank Tiles (Rev-1 HW) | Ready to Start |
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
- **Synthesizable FPGA Soft Crossbar (P1.3 Package Locked):** Verified via `yosys synth_ice40` (`3,297` `SB_LUT4`, `6 × SB_RAM40_4K` `1024×24` circular pre-trigger BRAM LA, `24 × SB_IO`, `56` exact user IOs, `0` combinational loops, `0` latches — locking Rev-1 Digital Zone to `iCE40HX4K-TQ144` or ≥64-IO Gowin) with 8/8 `iverilog` tests passing over 12.5 MHz SPI.

---

## Repository Layout

```text
Tessera/
├── docs/                        # Roadmap, Architecture Decision Records (ADRs), design specs
├── virtual-bench/               # Phase 0 Track A digital twin (ERC, router, ngspice, fuzzer, Verilog RTL)
├── virtual_bench_explorer.html  # Standalone interactive Track A simulation results viewer
├── studio/                      # FastAPI BenchBackend daemon + React/TS Tessera Studio v0 / OS GUI
├── fpga/                        # [Phase 1] Target FPGA project, constraints & bitstream build
├── hardware/                    # [Phase 1] KiCad baseboard, blank tile panel & mechanical CAD
├── firmware/                    # [Phase 1] RP2040 baseboard controller & self-diagnostics
├── gateway/                     # [Phase 2] SCPI drivers, safety supervisor, thermal cutoff & MCP server
└── robotics/                    # [Phase 3] Cartesian XYZ gantry, AprilTag vision & swap orchestrator
```

*(Directories marked with future phases are added as those phases begin.)*

---

## Quick Start (Phase 0 — Digital Twin & Tessera Studio v0)

Requires Python `≥ 3.10`, `ngspice`, `iverilog` (Icarus Verilog), `yosys`, and Node.js `≥ 20` on `PATH`:

```bash
# 1. Run Track A digital twin verification suite (Python + ngspice + iverilog + yosys)
cd virtual-bench
pip install numpy scipy networkx pytest
pytest -v

# 2. Launch Tessera Studio v0 (BenchBackend FastAPI/WS daemon + React/TS GUI)
cd ..
pip install -r studio/backend/requirements.txt
cd studio/web && npm install && npm run build && cd ../..
python -m uvicorn studio.backend.app:app --host 127.0.0.1 --port 8000
```

Open **http://127.0.0.1:8000** for the live interactive **Tessera Studio v0** workbench (see [studio/README.md](studio/README.md) for dev mode and API details). To inspect static precomputed Track A results without installing simulators, open `virtual_bench_explorer.html` directly in a browser.
