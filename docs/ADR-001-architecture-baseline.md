# ADR-001: Rev-1 8-Bay Hardware Baseline & Unified BenchBackend / Tessera OS Stack

- **Status:** Accepted
- **Date:** 2026-12-06
- **Scope:** Phase 0 → Phase 3 architecture alignment

---

## Context

Two key architectural questions needed to be resolved before transitioning from Track A simulation (`virtual-bench`) to interactive tooling and Rev-1 hardware design:

1. **Baseboard Bay Count & Bridge Sizing:** The initial WIP concept note (`tessera.md`) sketched a 6-bay (`~100×100 mm`) manual prototype, whereas Track A Monte Carlo benchmarking (`virtual_bench/router.py`) modeled an 8-bay (`3D + 3A + 2P`) zoned baseboard and showed that wiring only 2 digital bridge pins caps routability at 88%.
2. **Phase 0 Visualization vs. Final Control UI:** Track A currently exports a static HTML file (`virtual_bench_explorer.html`) from precomputed JSON. Rather than building throwaway Phase 0 plotting scripts and later rewriting a separate hardware control UI, we want a GUI that begins as a live Phase 0 simulation workbench and evolves directly into the station's Control OS.

---

## Decisions

### 1. Lock Rev-1 Hardware Baseline to 8 Bays (`3D + 3A + 2P`) with Dedicated Power/GND Pads
- **Zones:** 3 Digital bays (`D0`–`D2`, 8 signal pins each), 3 Analog bays (`A0`–`A2`, 8 signal pins each), 2 Power bays (`P0`–`P1`, 4 high-current power pins + 2 bridged `CTRL_FB` pins each).
- **Dedicated Fixed Power & Ground Pads (Rev-1 Decision):**
  - Each bay provides **dedicated fixed power and ground pads** outside the signal-routing pin bank (`VDD_DIG` + `GND` in Digital bays; `VPOS`, `VNEG`, `GND` in Analog bays; `VIN_PWR` + `PGND` in Power bays), metered via per-bay `INA219` + eFuse load switches.
  - This eliminates the unphysical 5-rail clamp FET capacitance bomb (`~90 pF` off-state `C_oss` per pin), keeps Digital `P6`–`P8` free for bridge routing instead of colliding with IC `VDD`/`GND` pins, and keeps Analog summing-node capacitance clean.
  - *Deferred to a future revision:* Fully universal per-pin programmable power clamps (where any pin can be dynamically clamped to any rail) are deferred until after Rev-1 hardware bring-up is proven.
- **Routing Fabric:**
  - `12` Analog Buses (`ABUS0`–`ABUS11`)
  - `4` Inter-Zone Bridge Lines (`BRIDGE0`–`BRIDGE3`)
  - `3` Bridge Pins per Digital Bay (`P6`–`P8`, isolated/clamped to `3.3 V` Digital domain ceiling) — to be re-validated on a true randomized `TILE_LIBRARY` Monte Carlo benchmark
  - `2` Dedicated Open-Drain Buses (`OD_BUS0`–`OD_BUS1`) via `SN74CB3Q` passive FET switches
  - `24`-pin FPGA soft crossbar (`D0`–`D2`) redesigned for real synthesis (explicit `SB_IO`/`IOBUF` wrapper, SPI slave config + CDC, tile-side contention sense, and no-reset BRAM logic analyzer)
  - `2` Power bays with `5 A / 40 V` power contacts & relay buses + 2 bridged `CTRL_FB` pins each

### 2. Unified `BenchBackend` Daemon + Local Web GUI (`Tessera Studio` → `Tessera OS`)
- **Backend:** Local Python `FastAPI` + WebSocket daemon exposing a single pluggable `BenchBackend` contract:
  - **Phase 0 (`SimulatedBackend`):** Wraps `VirtualBench` (`AutoRouter`, `ERC`, on-demand `ngspice` & `iverilog`).
  - **Phase 1 (`HybridBackend`):** Connects to real `RP2040`/FPGA Rev-1 baseboard telemetry & switching alongside simulated instruments.
  - **Phase 2–3 (`HardwareBackend`):** Connects to full physical baseboard, `pyvisa` SCPI instruments, USB thermal cutoff, vision cameras, and Cartesian gantry.
- **Frontend:** `React` + `TypeScript` + `Vite` + `Tailwind` single-page application:
  - Runs locally in browser on dev machines during Phase 0.
  - Runs as a full-screen touchscreen kiosk ("Tessera OS") on the bench Linux host (mini-PC / Raspberry Pi) and over LAN in Phases 1–3.
- **Shared Daemon with MCP Gateway:** In Phase 2, the semantic MCP server connects to the exact same `BenchBackend` daemon so every AI tool call updates the Tessera OS GUI in real time, behind a persistent hardware-backed Rail Kill / E-Stop bar.

---

## Consequences

- **Positive:**
  - Zero throwaway UI work between Phase 0 simulation and Phase 3 autonomous hardware operation.
  - Real-time human observability of AI agent MCP actions for safe closed-loop hardware debugging.
  - Rev-1 PCB routing capacity is already proven against 25 realistic subcircuit templates before schematic capture begins.
- **Trade-offs:**
  - 8 bays requires slightly more board area and crosspoint switch count than a minimal 6-bay board, but eliminates premature bus/bay bottlenecks on mixed-signal + closed-loop power circuits.
  - Maintaining clean API contracts between `BenchBackend`, GUI, and MCP adds modest upfront discipline in Phase 0.6 in exchange for smooth Phase 1–3 integration.
