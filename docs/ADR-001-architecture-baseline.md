# ADR-001: Rev-1 8-Bay Hardware Baseline & Unified BenchBackend / Tessera OS Stack

- **Status:** Accepted (Rev-1 Electrical Baseline Frozen in P0.5; amended to **Rev-1.1** in P0.7 — see [Amendment](#amendment-rev-11-p07-29))
- **Date:** 2026-12-07 (Rev-1.1 amendment: 2026-12-09)
- **Scope:** Phase 0 → Phase 3 architecture alignment
- **Board size note (2026-12-09):** The 8-bay board below is the **Rev-1 proof hardware** (`rev1` board profile), not the final design. The target is a 24-bay `9D + 9A + 6P` board, and board size is a profile parameter. See [ADR-002 Decision 4](ADR-002-design-import-subcct-pipeline.md#4-board-size-is-a-parameter-board-profile).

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
  - `2` Power bays with `5 A / 40 V` power contacts, `3 A` MOSFET switches onto the power buses + 2 bridged `CTRL_FB` pins each

#### Frozen Rev-1 Electrical & Parasitic Specification (`virtual_bench/spec.py`)

| Parameter / Fabric Element | Frozen Rev-1 Value | Notes |
| :--- | :--- | :--- |
| **Digital Zone (`D0`–`D2`)** | `-0.3 V` to `+3.6 V`, `VDD_DIG` + `GND` pads | `8` signal pins (`P1`–`P2` OD+FPGA, `P3`–`P5` FPGA, `P6`–`P8` FPGA+Bridge) |
| **Analog Zone (`A0`–`A2`)** | `VPOS`/`VNEG` pads `-15.0 V` to `+15.0 V` (Rev-1.1; was `±12 V`), `GND` pad | `8` signal pins (`P1`–`P8` on `12 ABUS` + `4 BRIDGE`); `P1`/`P6`/`P7` also tap `2 HV_ABUS` |
| **Power Zone (`P0`–`P1`)** | `-40.0 V` to `+40.0 V`, `VIN_PWR` + `PGND` pads | `P1`–`P2` MOSFET switches (`3 A` continuous, `40 V`); `P3` wired to `PGND`; `P4` senses the partner bay's `P2`; `P5`–`P6` bridged `CTRL_FB` (amended 2026-12-22, [study](hardware/power-relay-study.md)) |
| **`POGO_CONTACT`** | `30 mΩ`, `1.5 pF`, `2.5 nH`, `3 A / ±36 V` | Signal bay spring-leaf / pogo contact |
| **`POWER_CONTACT`** | `12 mΩ`, `2.5 pF`, `1.5 nH`, `5 A / ±40 V` | Paired heavy Power Zone `P1`–`P4` contact |
| **`CH446Q_PASS`** | `65 Ω`, `22 pF` (`C_gnd`), `12 pF` (`C_oss`), `3.0 nH`, `15 mA / ±6 V` (Rev-1.1; was `±12 V`). 15 mA per switch is the datasheet absolute maximum (was 25 mA until the 2026-12 audit, SIM-02); ERC warns above a 10 mA design limit and checks the 100 mA per-chip total | `6` `8×16` ICs (`5` full-plane + `1` bridge-only, `596` crosspoints), `VDD/VEE = +6 V/−6 V` |
| **`ADG1414_HV`** (Rev-1.1) | `9.5 Ω`, `32 pF` (`C_on`), `8 pF` (`C_off`), `2.0 nH`, `67 mA / ±15 V` | `4` SPI daisy-chained octal SPST ICs, `2` lanes (`HV_ABUS0`–`HV_ABUS1`) × `16` taps = `32` switches |
| **`CB3Q_FET_BUS`** | `5 Ω`, `6 pF` (`C_gnd`), `3.5 pF` (`C_oss`), `1.8 nH`, `0.25 ns`, `64 mA / 0..5 V` | Dedicated `OD_BUS0`–`OD_BUS1` for I²C / 1-Wire |
| **`FPGA_IO_BUFFER`** | `100 Ω`, `8 pF` (`C_gnd`), `6 pF` (`C_oss`), `3.5 nH`, `5.0 ns`, `24 mA / -0.3..3.6 V` | Active 1:N buffered crossbar + `100 Ω` series protection |
| **`POWER_RELAY`** | `25 mΩ`, `5 pF` (`C_gnd`), `133 pF` (`C_oss`), `4.0 nH`, `3 A` continuous / `5 A` peak, `±40 V` | `CSD88537ND` MOSFET pair, `10` per power bay onto `PWR_VIN`/`VOUT`/`LOAD`/`AUX0..1` and the partner link; `PWR_PGND` is copper (amended 2026-12-22, was `15 mΩ` / `5 pF` / `5 A` and `24` per bay) |
| **`POWER_SENSE`** | `1 Ω`, `5 pF` (`C_gnd`), `20 pF` (`C_oss`), `0.5 A / ±40 V` | `TLP172AM` photorelay: `P4` output sense and the scope taps on the power buses |
| **4-Layer PCB Bus Trace `C`** | `ABUS = 8 pF`, `BRIDGE = 10 pF`, `OD_BUS = 5 pF`, `PWR_BUS = 12 pF`, `HV_ABUS = 6 pF` (estimate) | Combined with inactive bus `C_oss` and pin off-fabric `C_oss` in router & SPICE back-annotation |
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

---

## Amendment: Rev-1.1 (P0.7, #29)

### A1. Hybrid analog fabric: `±6 V` `CH446Q` matrix + `±15 V` `ADG1414` `HV_ABUS` express lanes
- **Finding:** Rev-1 modelled `CH446Q_PASS` at `±12 V` (`24 V` span). The WCH CH446Q datasheet allows `VDD−VEE ≤ 13.2 V` recommended and `16 V` absolute maximum (VDD `≤ 16 V` with VEE = GND, VEE `≥ −16 V` with VDD = GND), and lists `+6 V / 0 / −6 V` as a recommended supply combination. A `24 V` span is out of rating.
- **Decision:** Run all `6` CH446Q ICs from `VDD = +6 V / VEE = −6 V` and limit every signal routed through `CH446Q_PASS` to **`±6.0 V`** (`12 V` span). Analog bay `VPOS`/`VNEG` **power pads stay rated for dual-supply op-amps (`±12 V` … `±15 V`)** because they are delivered on dedicated pads, not through the matrix.
- **High-swing / low-`R_on` path:** Add **`2` sparse `HV_ABUS` express lanes** built from **`4 × ADG1414`** (SPI daisy-chained octal SPST, `±15 V` supplies; datasheet: `9.5 Ω` typ `R_on`, `8 pF` `C_D/C_S(off)`, `32 pF` `C_D/C_S(on)`, `±4.5 … ±16.5 V` dual supply, `67 mA`/channel with all 8 on in TSSOP at 25 °C). Each lane taps the same `16` analog-critical endpoints:
  - `A0`–`A2` output-capable primary pins `P1`, `P6`, `P7` (OPA172 `OUT=P6`, LM358 `OUT_A/OUT_B=P1/P7`, INA180 `OUT=P1`, RC-pair `R1_A=P1`) — `9`
  - `RC0`–`RC1` terminals `T1`/`T2` — `4`
  - `SCOPE_CH1`, `SCOPE_CH2`, `AWG1` — `3`
  - `16 taps × 2 lanes = 32 SPST = 4` ICs, keeping per-lane off-state capacitance at `6 pF` trace `+ ≤ 15 × 8 pF`.
- **Routing policy (`AutoRouter`):** `AUTO` analog nets whose estimated swing (declared `min/max_voltage_v`, widened by the bay rails of any powered driving pin) stays within `±6 V` use `ABUS0`–`ABUS11` / `BRIDGE*` as before. Nets that exceed `±6 V`, and nets explicitly classed `HV_ANALOG` (e.g. low-`R_on` paths), route **only** over `HV_ABUS0`–`HV_ABUS1`; they never fall back onto the CH446Q matrix. Nets with an untapped endpoint or with both lanes busy fail routing with an explicit reason.
- **ERC:** `CROSSPOINT_OVERVOLTAGE` (`> +6 V`) and `CROSSPOINT_VNEG_LIMIT` (`< −6 V`) now fire per routed net on `CH446Q_PASS`; `HV_ABUS` nets are checked against the `ADG1414_HV` `±15 V` / `67 mA` ratings (`SWITCH_OVERVOLTAGE` / `SWITCH_OVERCURRENT`). Analog bay pad limits moved from the CH446Q-specific `CROSSPOINT_HEADROOM`/`CROSSPOINT_VNEG_LIMIT` bay checks to the common `ZONE_VOLTAGE_LIMIT` check at `±15 V`.
- **Tiles:** `OPA172_OPAMP` supply span raised to its `36 V` rating (pins `±15 V`); `PASSIVE_RC_PAIR` re-rated to `±15 V` for `HV_ABUS` use.

### A2. FPGA physical implementation verified (`nextpnr-ice40` + `icetime`)
- **Pin constraints:** `virtual-bench/rtl/fpga_crossbar_tq144.pcf` assigns all `56` user IOs on `iCE40HX4K-TQ144` (`24 × bay_drive`, `24 × tile_sense`, `6 ×` RP2040 SPI/safety, `clk` on GBIN pin `129`, `rst_n`). GBIN pins `20/21/49/52` are left free for P1.3.
- **CI gate:** `virtual-bench/rtl/pnr_timing_check.py` runs `yosys synth_ice40` → `nextpnr-ice40 --hx4k --package tq144 --pcf … --freq 48` → `icetime -d hx4k -P tq144 -c 48` and fails on any unrouted net, Fmax miss, or non-positive slack.
- **Verified metrics (seed 1, P0.7):** `0` unrouted nets; post-route Fmax **`61.5 MHz`** (nextpnr) / critical path **`16.30 ns` (`61.35 MHz`)** (icetime, `10` logic levels); **`+4.53 ns`** slack at `48 MHz`; `56/56` SB_IO, `6` `SB_RAM40_4K`, `3` global buffers. Fmax across seeds 1–3: `59.0`–`61.5 MHz`.
- **Clock decision:** The P0.4 RTL/testbench assumed a `100 MHz` system clock, which does **not** close timing (`61.5 MHz` Fmax). Rev-1 locks the FPGA system clock to **`48 MHz`** (RP2040 `clk_usb`/`GPOUT`, synchronous to the supervisor), giving `>20%` margin. The RTL is cycle-based, so behaviour is unchanged; the SPI slave ceiling scales to `~6 MHz` (`8` system clocks per `SCLK`) and the BRAM logic analyzer's maximum sample rate to `48 MS/s`.
- **Open capacity risk for P1.3:** `SB_LUT4 = 3,297` (`93.7%` of the `3,520`-LC datasheet capacity), but after packing the design occupies **`4,484` logic cells** (LUT+DFF pairs; `1,358` DFFs do not all pack with LUTs). That is **`127%` of the iCE40HX4K datasheet's `3,520` LCs**; it only fits because `nextpnr --hx4k` exposes the full `7,680`-LC HX8K die that the HX4K is binned from. This is a known open-toolchain behaviour, not a vendor-supported configuration. Before P1.3 freezes the BOM, either (a) accept the open-toolchain dependency explicitly, (b) trim FF-only cells (per-pin glitch/blank/mismatch counters, shadow config registers) below `3,520` LCs, or (c) move to a larger part. The CI gate reports `lc_used` and `lc_pct_of_hx4k_datasheet` so this stays visible.

- **Status (2026-12-09):** deferred by decision until P1.3 starts; tracked in issue #31 (options A/B/C). The P0.4 synthesis figures in Decision 1 (`3,297` `SB_LUT4`) are unchanged, but the clock is `48 MHz`, not `100 MHz`.

### A3. `BenchBackend` localhost hardening (ahead of P1.5 live rails)
- `allow_origins=["*"]` + `allow_credentials=True` replaced by a strict local-Studio CORS allowlist (`http://127.0.0.1:5173`, `http://localhost:5173`, `http://127.0.0.1:8000`, `http://localhost:8000`; no credentials, wildcard rejected).
- A pure-ASGI `LocalOriginGuard` rejects non-localhost `Host` headers (DNS rebinding), any state-changing request or WebSocket upgrade with a foreign `Origin` or `Sec-Fetch-Site: cross-site` (CSRF / cross-site WebSocket hijacking), and — when `TESSERA_API_TOKEN` is set — any `/api`/`/ws` call without the matching `X-Tessera-Token` header / `?token=` (health check exempt).
- Overrides: `TESSERA_ALLOWED_ORIGINS`, `TESSERA_ALLOWED_HOSTS` (comma-separated), `TESSERA_API_TOKEN`; the Studio build forwards `VITE_TESSERA_API_TOKEN`.

