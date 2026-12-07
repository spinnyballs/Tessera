# ADR-001: Rev-1 8-Bay Hardware Baseline & Unified BenchBackend / Tessera OS Stack

- **Status:** Accepted (Rev-1 Electrical Baseline Frozen in P0.5)
- **Date:** 2026-12-07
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
  - `3` Bridge Pins per Digital Bay (`P6`–`P8`, isolated/clamped to `3.3 V` Digital domain ceiling) — **validated** on the randomized `TILE_LIBRARY` Monte Carlo benchmark (`98.72%` routability across `1,250` trials, `596` crosspoint switches / `6` `CH446Q` ICs; vs. `48.88%` with `2` bridge pins and `92.80%` with `10 ABUS`)
  - `2` Dedicated Open-Drain Buses (`OD_BUS0`–`OD_BUS1`) via `SN74CB3Q` passive FET switches
  - `24`-pin FPGA soft crossbar (`D0`–`D2`) **verified synthesizable in P0.4** (`yosys synth_ice40`: `3,297` `SB_LUT4`, `1,358` DFFs, `6 × SB_RAM40_4K` `1024×24` circular pre-trigger BRAM LA, `24 × SB_IO` tristate pads, `0` combinational loops, `0` latches):
    - **Exact IO Lock = `56` user IOs** (`2` clk/rst + `24` `bay_drive` + `24` dedicated `tile_sense` inputs past the `100 Ω` series protection resistors + `6` RP2040 SPI/safety pins `SCLK`/`MOSI`/`MISO`/`CS_N`/`SAFE_TRISTATE_N`/`FAULT_IRQ`).
    - **Package Lock for P1.3:** Rules out 48-pin `iCE40UP5K-SG48` (`39` user IOs); locks Rev-1 Digital Zone FPGA to **`Lattice iCE40HX4K-TQ144`** (`96` IOs, `3,520` LUTs, `20` BRAMs, 100% open-source toolchain) or **`Gowin GW1N-LV4QN88` / `GW2A`**.
  - `2` Power bays with `5 A / 40 V` power contacts & relay buses + 2 bridged `CTRL_FB` pins each

#### Frozen Rev-1 Electrical & Parasitic Specification (`virtual_bench/spec.py`)

| Parameter / Fabric Element | Frozen Rev-1 Value | Notes |
| :--- | :--- | :--- |
| **Digital Zone (`D0`–`D2`)** | `-0.3 V` to `+3.6 V`, `VDD_DIG` + `GND` pads | `8` signal pins (`P1`–`P2` OD+FPGA, `P3`–`P5` FPGA, `P6`–`P8` FPGA+Bridge) |
| **Analog Zone (`A0`–`A2`)** | `-12.0 V` to `+12.0 V`, `VPOS` + `VNEG` + `GND` pads | `8` signal pins (`P1`–`P8` on `12 ABUS` + `4 BRIDGE`) |
| **Power Zone (`P0`–`P1`)** | `-40.0 V` to `+40.0 V`, `VIN_PWR` + `PGND` pads | `P1`–`P4` `5 A / 40 V` relay contacts; `P5`–`P6` bridged `CTRL_FB` |
| **`POGO_CONTACT`** | `30 mΩ`, `1.5 pF`, `2.5 nH`, `3 A / ±36 V` | Signal bay spring-leaf / pogo contact |
| **`POWER_CONTACT`** | `12 mΩ`, `2.5 pF`, `1.5 nH`, `5 A / ±40 V` | Paired heavy Power Zone `P1`–`P4` contact |
| **`CH446Q_PASS`** | `65 Ω`, `22 pF` (`C_gnd`), `12 pF` (`C_oss`), `3.0 nH`, `25 mA / ±12 V` | `6` `8×16` ICs (`5` full-plane + `1` bridge-only, `596` crosspoints) |
| **`CB3Q_FET_BUS`** | `5 Ω`, `6 pF` (`C_gnd`), `3.5 pF` (`C_oss`), `1.8 nH`, `0.25 ns`, `64 mA / 0..5 V` | Dedicated `OD_BUS0`–`OD_BUS1` for I²C / 1-Wire |
| **`FPGA_IO_BUFFER`** | `100 Ω`, `8 pF` (`C_gnd`), `6 pF` (`C_oss`), `3.5 nH`, `5.0 ns`, `24 mA / -0.3..3.6 V` | Active 1:N buffered crossbar + `100 Ω` series protection |
| **`POWER_RELAY`** | `15 mΩ`, `5 pF` (`C_gnd`), `5 pF` (`C_oss`), `4.0 nH`, `5 A / ±40 V` | `6` Power Zone relay buses (`PWR_VIN`/`VOUT`/`PGND`/`LOAD`/`AUX0..1`) |
| **4-Layer PCB Bus Trace `C`** | `ABUS = 8 pF`, `BRIDGE = 10 pF`, `OD_BUS = 5 pF`, `PWR_BUS = 12 pF` | Combined with inactive bus `C_oss` and pin off-fabric `C_oss` in router & SPICE back-annotation |
| **Route-to-SPICE Contract** | `virtual_bench/spice_backannotate.py` | Passive nets export symmetric π-branch star `.subckt`s (`C_pin`/`R`/`L`/`C_hub`); `FPGA_CROSSBAR` nets export active buffered `5 ns` delay `.subckt`s with `gnd_ref` substrate port |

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
