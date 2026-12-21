# Dual-fan demo: thermal + light PWM fan controller

A small design that exercises every Tessera zone at once. It is the reference "fully drawn" design for the 0.10 import → partition → evaluate pipeline ([ADR-002](../../ADR-002-design-import-subcct-pipeline.md), issues #43-#48).

**What it does:** a 24 V supply feeds two fans. A thermocouple and a photodiode are amplified into an ADC, and an RP2040 turns the readings into two 25 kHz PWM duties. Fan 1 runs on 5 V and fan 2 on 12 V. The MCU reads both fans' tach signals back.

| File | What it is |
|---|---|
| [`dual_fan_demo.cir`](dual_fan_demo.cir) | Whole-design transient deck. Self-contained: one `.subckt` per functional block, no `.control`, every result is a `.meas`. Runs as-is in the stage-1 sandbox. About 3 min in ngspice-42. |
| [`dual_fan_frontend_ac.cir`](dual_fan_frontend_ac.cir) | Small-signal bench for the analog front end (gain and bandwidth). Runs in under a second. Its subcircuits are verbatim copies from the main deck, and a test keeps them in sync. |
| `studio/backend/presets_dual_fan.py` | Studio preset `dual_fan_demo`: the design seated on the 24-bay board. |
| `virtual-bench/tests/test_dual_fan_reference_deck.py` | Deck checks. The full transient run is opt-in: `TESSERA_SLOW_SPICE=1`. |

```
ngspice -b dual_fan_demo.cir          # transient, all Δ-audit reference values
ngspice -b dual_fan_frontend_ac.cir   # INA / TIA gain and bandwidth
```

## Block diagram

```mermaid
flowchart LR
  VIN[24 V in] --> B12[TPS5430 buck<br/>12 V]
  VIN --> B5[TPS5430 buck<br/>5 V]
  B5 --> LDO3[TLV755 LDO<br/>3.3 V]
  LDO3 --> LDO18[TLV755 LDO<br/>1.8 V]
  B5 --> AF[10 Ω / 47 µF<br/>AVDD 5 V]

  TC[K thermocouple<br/>41 µV/°C] --> FIL[RC filter<br/>2×1k, 100n] --> INA[3-op-amp INA<br/>OPA172 ×3, G = 666]
  REF[LM358 refs<br/>VCM 2.5 V, REF 0.25 V] --> INA
  PD[Photodiode<br/>50 nA/lux] --> TIA[OPA172 TIA<br/>47k ∥ 10n]
  SH1[0.1 Ω shunt] --> CSA[INA180A2<br/>50 V/V]

  INA --> ADC[ADS1115<br/>16 bit]
  TIA --> ADC
  CSA --> ADC
  ADC -- I2C --> MCU[RP2040<br/>fan curve]
  SHT[SHT40 @ 1.8 V<br/>cold junction] -- I2C --> LS[NMOS level shifter] -- I2C --> MCU
  MCU -- EN12 --> B12
  MCU -- PWM1 25 kHz --> D1[gate drive 5 V<br/>AO3400 + SS14] --> F1[Fan 1, 5 V]
  MCU -- PWM2 25 kHz --> D2[gate drive 5 V<br/>AO3400 + SS14] --> F2[Fan 2, 12 V]
  F1 -- tach --> MCU
  F2 -- tach --> MCU
  B5 --> SH1 --> F1
  B12 --> SH2[0.1 Ω shunt] --> F2
```

**Sequencing:** the 5 V buck starts with the 24 V input, using a 3 ms soft start. The 3.3 V and 1.8 V LDOs follow. The MCU enables the 12 V buck 2 ms after 3.3 V is good.

**Bench supply (CV/CC) and soft start:** the 24 V input is a bench supply model, not an ideal source. It regulates voltage (CV) until the load asks for more than its current limit, then holds the limit (CC) and lets the output sag until the capacitors catch up. Deck parameters:

| `.param` | Default | Meaning |
|---|---|---|
| `ILIM` | 5 | Supply current limit (A) |
| `SOFTSTART` | 0 | 1 = ramp the output setpoint over `T_SS` |
| `T_SS` | 5m | Soft-start ramp (Studio allows 1-20 ms) |
| `T_HARD` | 0.5m | Output slew with soft start off |

`.meas cc_time` integrates the time the supply spends in CC. Studio's **Bench Supply** instrument exposes the same settings (`POST /api/supply`), saves them in the `.tessera.json` project, and never edits the imported circuit. The preset ships with soft start off and one expected-transient rule: "Buck input-cap inrush", target SUPPLY, up to 1 ms in CC within 0-5 ms of energize. See risk 1 for the numbers.

**Fan curve** (in the `RP2040` subcircuit), where T is the hot-junction temperature: T = T<sub>cj</sub> + (code·125 µV − 0.2519 V) / 666.33 / 41 µV/°C, with T<sub>cj</sub> from the SHT40.

- Fan 1 runs at 25 % below 30 °C, rising linearly to 100 % at 60 °C.
- Fan 2 is off below 35 °C and rises linearly to 100 % at 60 °C. That duty is then multiplied by a light factor: 0.4 in the dark (≤ 100 lux, quiet mode), rising to 1.0 at ≥ 500 lux.

**Time base:** the electrical behaviour runs in real time: 500 kHz bucks, 25 kHz PWM and real tach frequencies. The temperature and light stimuli and the fan rotor inertia are time-compressed (rotor τ = 2 ms; a real fan is about 0.5 s), so four operating points fit in 32 ms:

| Segment | Time | Hot junction | Light | Fan 1 duty | Fan 2 duty |
|---|---|---|---|---|---|
| S1 | 0-8 ms | 25 °C | 800 lux | 25 % | 0 % |
| S2 | 8-16 ms | 45 °C | 800 lux | 62.5 % | 40 % |
| S3 | 16-24 ms | 45 °C | 50 lux | 62.5 % | 16 % |
| S4 | 24-32 ms | 65 °C | 50 lux | 100 % | 40 % |

## Bays on the 24-bay board (preset `dual_fan_demo`)

The preset uses **20 of 24 bays** (5 D, 9 A, 6 P; D5-D8 are free). It wires 30 nets, and they all route:

| Resource | Used | Note |
|---|---|---|
| Shared power buses | **4 / 4** | Full: V12, V5 and the two fan loads. Both switch nodes run on the direct link between partner bays, which costs no bus. The VIN and ground buses are tied to live rails and closed to other nets. |
| ABUS lanes | 15 / 36 | |
| Bridge lines | 6 / 12 | |
| OD buses | 2 / 6 | |

| Bay | Tile | Role in the design |
|---|---|---|
| D0+D1 | RP2040_XIAO (2U) | MCU: P1/P2 I2C, P3 PWM1, P4 PWM2, P5/P6 tach, P8 EN12 |
| D2 | SHT40_I2C @ **1.8 V** | Cold-junction sensor (the 1.8 V domain) |
| D3+D4 | ADS1115_ADC (2U) | AIN0 temperature, AIN1 light, AIN2 fan-1 current |
| A0, A1, A2 | OPA172_OPAMP | INA U1, U2 (input buffers), U3 (difference stage) |
| A3 | PASSIVE_RC_PAIR | Thermocouple filter: R1, R2 = 1k, C1 = 100n differential |
| A4 | OPA172_OPAMP | Photodiode TIA |
| A5 | PASSIVE_RC_PAIR | TIA Rf/Cf (47k / 10n), R2 = 1k series into the ADC |
| A6 | LM358_DUAL_OPAMP | VCM 2.5 V and REF 0.25 V buffers |
| A7 | PASSIVE_RC_PAIR | INA stage-1 feedback resistors (2 × 49.9k) |
| A8 | INA219_CSA (INA180) @ 3.3 V | Fan-1 current sense |
| P0 / P1 | TPS5430_BUCK / INDUCTOR_10UH | 12 V stage |
| P2 / P3 | TPS5430_BUCK / INDUCTOR_10UH | 5 V stage |
| P4 / P5 | SHUNT_100MOHM | Fan-2 / fan-1 shunts |
| RC0 | RC bank | Rg (the bank's nearest decade is 100 Ω, not 150 Ω: see risks) |
| RC1-RC4 | RC banks | Difference-stage 10k resistors |
| RC5 | RC bank | 1k / 100n anti-alias into AIN0, which also limits current into the ADC's clamp |

Instruments stand in for the parts that are off the board:

- AWG1 and AWG2 drive the thermocouple leads at 2.5 V ± mV.
- DMM_SMU forces the photodiode current.
- ELOAD is fan 2.
- VOUT_PWR is fan 1's terminal.
- LOGIC_ANALYZER taps PWM1.
- SCOPE_CH1 and SCOPE_CH2 probe the INA and TIA outputs.

**Parts with no tile yet:**

| Part | Why it matters | Suggested tile |
|---|---|---|
| TLV755 LDOs (3.3 V, 1.8 V) | The baseboard's VDD_DIG pads stand in, so the rail sequencing isn't exercised on the board | 1U LDO tile (D or P zone) |
| I2C level shifter (2 × NMOS + pull-ups) | Without it, ERC correctly blocks the 3.3 V bus driving the 1.8 V SHT40 | 1U level-shift tile (PCA9306 / NMOS pair) |
| Gate drivers + AO3400 low-side MOSFETs + SS14 flyback diodes | The PWM lines have nothing to drive. The 2 spare P bays are gone, and so are all 6 power buses | 1U-Power fan-driver tile (driver + FET + diode + shunt) |
| Fans, thermocouple, photodiode | Off-board, replaced by instruments | – |
| Precision INA (in place of 3 × OPA172 + 7 resistors) | Takes 5 A bays and 5 RC banks; 150 Ω Rg isn't available | 1U INA tile (INA333 / AD8237, one gain resistor) |
| TPS5430 FB divider and VOUT_SENSE | Not wired (see risks) | – |

**ERC result (expected):** two errors, both intentional, the same "fault → fix → energize" pattern as `erc_fault_demo`:

- `PIN_ESD_OVERVOLTAGE` D2 I2C_SDA, and the same on I2C_SCL. The 3.3 V I2C bus swings past the SHT40's clamp rating at VDD = 1.8 V (VDD + 0.3 = 2.1 V). This is the mixed-voltage check working: the level shifter that fixes it in the deck has no tile.
- **Fix in Studio:** set D2 `VDD_DIG` to 3.3 V, which stands in for the level shifter. ERC then passes with 0 errors and 0 warnings, and the bench energizes with one `EXPECTED_TRANSIENT` warning from the supply (0.58 ms in CC at 5 A). Turning soft start on clears the warning; deleting the rule makes energize abort with `SUPPLY_OCP_TRIP`. A backend test covers both states.

## Natural Sub-CCT split on Rev-1 (8 bays: 3D + 3A + 2P)

Demand against one Rev-1 board:

| Block | D | A | P | RC banks |
|---|---|---|---|---|
| 12 V buck | | | 2 | |
| 5 V buck | | | 2 | |
| Fan shunts + INA180 | | 1 | 2 | |
| Thermocouple INA (3 op-amps, filter, feedback) | | 5 | | 5 |
| References (LM358) | | 1 | | |
| Light TIA | | 2 | | |
| MCU + SHT40 + ADC | 5 | | | |
| **Total** | **5** | **9** | **6** | **6** |
| Rev-1 budget | 3 (one 2U pair) | 3 | 2 | 2 |

The whole design fits the 24-bay board in one run. On Rev-1 it needs about 7 runs:

| # | Sub-CCT | Rev-1 bays | Boundary ports (replayed by) |
|---|---|---|---|
| 1 | 12 V buck | P0 TPS5430, P1 L | VIN bay pad; EN12 from a D-bay GPIO; V12 → ELOAD with the fan-2 load profile |
| 2 | 5 V buck | P0 TPS5430, P1 L | V5 → ELOAD with the 5 V rail load profile |
| 3 | Fan sense + light | P0/P1 shunts; A0 INA180, A1 TIA, A2 RC pair | Rails from bay pads; fan 1 → ELOAD; PD current from DMM_SMU; IMON and LIGHT → scope |
| 4 | INA stage 1 | A0 U1, A1 U2, A2 RC pair (RF1/RF2); RC0 = Rg | Filtered TC± from AWG1/AWG2 (2.5 V ± mV); S1± → scope |
| 5 | INA stage 2 + refs | A0 U3, A1 LM358, A2 RC pair (TC filter); RC0/RC1 = 2 of the 4 difference resistors | S1± from AWG1/AWG2 (±1.4 V around 2.5 V); TEMP_AMP → scope |
| 6 | MCU + cold junction | D0+D1 RP2040, D2 SHT40 | I2C to the ADC crosses the boundary |
| 7 | ADC | D0+D1 ADS1115 | AIN0-2 from AWGs (only 2 for 3 inputs) |

What this shows the partitioner (#45) will hit:

- **The thermocouple INA can't be cut cleanly on Rev-1.** Every cut puts a precision node on a boundary that the AWGs must replay: either the mV input or the INA's internal ±1.4 V differential. Sub-CCT 5 also runs out of RC banks. A one-bay INA tile collapses the front end to filter + INA + refs in A0-A2.
- **The MCU and ADC can't share a Rev-1 board.** Both are 2U, and a Rev-1 module has only one 2U-capable pair (D0+D1). The I2C link becomes a bidirectional open-drain boundary, which AWG replay can't drive. Sub-CCTs 6 and 7 need a digital-boundary mechanism, or a 1U ADC.
- Boundary taps, not bays, limit Sub-CCTs 4, 5 and 7 (2 AWGs on Rev-1), as ADR-002 predicted.

## Reference values for the Δ audit

All values come from ngspice-42 with nominal parts and zero op-amp offset. Δ-audit limits are suggestions.

**Power** (S2 steady state, both fans running, from `dual_fan_demo.cir`):

| Quantity | `.meas` | Reference | Hand calc | Suggested Δ limit |
|---|---|---|---|---|
| 12 V rail | `v12_avg` | 12.058 V | 1.221 × (1 + 88.7/10) = 12.05 V | ±2 % |
| 12 V ripple | `v12_pp` | 49.6 mV pp | | ≤ 2× (model is approximate) |
| 5 V rail | `v5_avg` | 5.001 V | 1.221 × (1 + 30.9/10) = 4.994 V | ±2 % |
| 5 V ripple | `v5_pp` | 30.9 mV pp | | ≤ 2× |
| AVDD ripple after 10 Ω / 47 µF | `avdd_pp` | 0.85 mV pp | | ≤ 2× |
| 3.3 V / 1.8 V LDOs | `v3v3_avg`, `v1v8_avg` | 3.299 V / 1.800 V | | ±2 % |
| 5 V good (4.75 V) / 12 V good (11.4 V) | `t_v5_good`, `t_v12_good` | 2.99 ms / 4.93 ms | | ±20 % |
| Peak output during start-up | `v5_max`, `v12_max` | 5.03 V / 12.10 V | no overshoot | < 5 % over |
| Input current peak (CV/CC supply, `ILIM=5`, soft start off) | `iin_peak` | 5.00 A (clamped) | demand 120 µF × 24 V / 0.5 ms + load = 5.8 A | ≤ `ILIM` |
| Time in current limit (soft start off / on) | `cc_time` | 0.54 ms / 0 | 120 µF × 24 V / 5 A = 0.58 ms | ≤ expected-transient `max_cc_ms` (1 ms) |
| 24 V good (22.8 V), soft start off / on | `t_v24_good` | 0.57 ms / 4.78 ms | | ±20 % |

**Thermocouple chain** (G<sub>INA</sub> = 1 + 2 × 49.9k / 150 = 666.33; REF = 0.2519 V):

| Quantity | `.meas` | S1 (25 °C) | S2 (45 °C) | S4 (65 °C) | Hand calc |
|---|---|---|---|---|---|
| ADC input voltage | `temp_s*` | 0.2511 V | 0.7978 V | 1.3437 V | 0.2519 + 666.33 × 41 µV × ΔT |
| ADS1115 code (125 µV LSB) | `code_t_s*` | 2008 | 6382 | 10749 | 2015 / 6386 / 10757 |
| MCU temperature | `tc_s*` | – | 44.98 °C | 64.96 °C | 45 / 65 °C |

**Light chain** (TIA 47 kΩ, 50 nA/lux):

| Quantity | `.meas` | S2 (800 lux) | S3 (50 lux) | Hand calc |
|---|---|---|---|---|
| ADC input voltage | `light_s*` | 1.8797 V | 0.1175 V | 1.880 / 0.1175 V |
| ADS1115 code | `code_l_s*` | 15037 | 939 | 15040 / 940 |

**Front-end small signal** (`dual_fan_frontend_ac.cir`):

| Quantity | `.meas` | Reference | Hand calc |
|---|---|---|---|
| INA gain at 10 Hz | `ina_gain` | 665.8 V/V | 666.3 |
| INA −3 dB (set by the 2 × 1k / 100 nF input filter) | `ina_f3db` | 789 Hz | 1 / (2π · 2k · 100n) = 796 Hz |
| −3 dB at the ADC input (adds the 1k / 100n anti-alias) | `adc_in_f3db` | 662 Hz | |
| INA gain at 25 kHz (PWM frequency) | `ina_db_25k` | +20.7 dB (35.8 dB below DC) | |
| TIA gain at 10 Hz | `tia_gain` | 46.98 kΩ | 47 kΩ |
| TIA −3 dB | `tia_f3db` | 339 Hz | 1 / (2π · 47k · 10n) = 339 Hz |

**PWM duty vs temperature and light** (fraction of 3.3 V):

| `.meas` | S1 | S2 | S3 | S4 |
|---|---|---|---|---|
| Fan 1 `duty1_s*` | 0.250 | 0.625 | – | 1.000 |
| Fan 2 `duty2_s*` | 0.000 | 0.399 | 0.160 | 0.400 |
| Expected | 0.25 / 0 | 0.625 / 0.40 | 0.625 / 0.16 | 1.0 / 0.40 |

**Fans, current sense, I2C:**

| Quantity | `.meas` | Reference |
|---|---|---|
| Fan 1 supply current, S2 / S4 | `ifan1_s2`, `ifan1_s4` | 54 mA / 199 mA |
| Fan 2 supply current, S2 / S4 (40 %) | `ifan2_s2`, `ifan2_s4` | 20.6 mA / 20.6 mA |
| Fan 2 peak current | `ifan2_peak` | 0.77 A (includes a 1.5 ns diode-charge spike at each PWM turn-on; 0.64 A without it) |
| INA180 output / ADC code, S4 | `imon_s4`, `code_i_s4` | 0.993 V / 7943 (0.1 Ω × 50 × 199 mA) |
| Fan speed, S4 (1 = rated) | `w1_s4`, `w2_s4` | 0.997 / 0.450 |
| Fan 1 tach period at 62.5 % | `tach1_per` | 9.93 ms (≈ 3020 rpm, 2 pulses per revolution) |
| 1.8 V side SCL high / 3.3 V side SDA low | `scl_l_max`, `sda_h_min` | 1.827 V / 22 mV |
| PWM coupling at INA output, S4 (C_PWM_TC = 0.5 pF) | `temp_amp_pp_s4` | 0.17 mV pp (≈ 0.25 µV at the input, 0.006 °C) |

## Open risks

1. **Fan current vs the per-bay eFuse limits.** The running currents are small against the POWER zone's 3 A default (5 A max): 0.02-0.2 A average and 0.77 A peak. A stalled or starting fan 2 draws about 1 A (12 V across its 12 Ω winding) for a moment. The fans are **not** the power-up problem. An earlier revision of this README reported an 8.0 A inrush; that came from the stimulus (an ideal 24 V source stepped in 0.5 ms into a 100 µF bulk cap plus the buck input caps), not from the fans, and no real bench supply delivers it. The deck now uses a CV/CC bench supply model instead:
   - With `ILIM=5` and soft start off, the supply holds the 5 A limit for 0.54 ms while it charges the 2 × 60 µF buck input capacitance (50 µF bulk + 10 µF ceramic per TPS5430 tile), then returns to CV. Each P bay sees 2.5 A, under its 3 A eFuse. The preset marks this as an **expected transient** (SUPPLY, ≤ 1 ms in CC, inside 0-5 ms after energize), so Studio energizes with a warning in the Δ audit and event log. Without the rule, energize aborts with `SUPPLY_OCP_TRIP`.
   - With soft start on (`SOFTSTART=1`, `T_SS=5m`), the peak stays under the limit: about 0.65 A in Studio's lumped model and 1.17 A in the deck, which also includes the 5 V buck starting up. No warning.
   - On hardware, a real eFuse dv/dt setting or staged P-bay enable does the same job.

   The analog bays (≈ 12 mA from AVDD) and the digital bays (≈ 50 mA) are far under their limits.
2. **PWM noise coupling into the mV path.** With 0.5 pF from the fan-2 switch node onto the thermocouple's + lead, the INA output carries 0.17 mV pp. The input filter gives 36 dB of attenuation at 25 kHz, so this is ≈ 0.006 °C, and it scales linearly with the coupling capacitance. The deck does **not** model the paths the board adds:
   - Crosspoint off-capacitance and adjacent ABUS lanes next to PWM routes (PWM runs on the FPGA crossbar, the thermocouple on ABUS).
   - A shared ground return carrying fan current (the deck has one ideal ground).
   - Fan current pulses on the 5 V rail reaching AVDD. The simulated 31 mV pp on 5 V becomes 0.85 mV pp on AVDD.

   This is the main thing the Δ audit should expose: compare `temp_amp_pp_s1` (fan 2 off) with `temp_amp_pp_s4` on the board. Set `C_PWM_TC` to sweep the sensitivity.
3. **Op-amp offset dominates the mV path.** OPA172 offset is 0.2 mV typical and 1 mV max. Multiplied by 666 that is 0.13 V (≈ 5 °C) typical and 0.67 V (≈ 24 °C) worst case. The reference deck uses zero offset (`VOS_U1..U4`). The board needs firmware offset calibration (for example, against the SHT40 at ambient), an auto-zero amp, or an INA tile.
4. **INA gain on the RC bank.** RC0 offers only decade values, so Rg = 100 Ω instead of 150 Ω. That makes G = 999, not 666, and the Δ audit will show a 1.5× gain error until the bank or an INA tile supports 150 Ω.
5. **The preset leaves the TPS5430's `VOUT_SENSE` pin unwired.** It used to need a 7th power bus, which didn't exist. Since the power matrix was trimmed (2026-12-22), `P4` has its own small switch that reads the partner bay's `P2`, so adding `P0.P4` to V12 and `P2.P4` to V5 routes and passes ERC. The preset and its reference numbers don't use it yet. On hardware, the tile must either sense that way or close its feedback on the carrier.
6. **The power-bus budget is the binding fabric limit on 24 bays.** All 4 shared power buses are used. The 24-bay fabric scales ABUS, bridge and OD by 3, but not the power buses. A converter seated beside its inductor costs only its output bus.
7. **Low-side PWM with 3-wire fans corrupts tach.** The tach is referenced to the fan's ground, which the MOSFET chops. The deck's fan model keeps an ideal tach, so a real 3-wire fan will read wrong during the off-time. Use 4-wire PWM fans or sample tach only during on-time (pulse stretching).
8. **The level shifter is marginal at 1.8 V.** The gate sits at 1.8 V, so the NMOS needs V<sub>th</sub> well under 1 V. The deck uses a DMG1012T-class part (0.75 V); a BSS138 (up to 1.5 V) may not switch.
9. **Model limits.** The TPS5430 is behavioural (fixed-frequency PWM with feed-forward duty and pulse skipping). It doesn't include TI's internal compensation, so ripple shape and load-step recovery are approximate. The ADS1115 is an ideal quantizer with no 860 SPS sampling. The fan rotor and the stimuli are time-compressed.
