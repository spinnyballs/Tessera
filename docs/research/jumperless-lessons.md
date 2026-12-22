# What Tessera can learn from Jumperless

Status: research note, 2026-12-12. Read-only survey; no Jumperless code or hardware files were copied.

Jumperless (Kevin Santo Cappuccio / Architeuthis Flux) was Tessera's original inspiration: a breadboard
whose rows are joined by CH446Q analog crosspoint switches instead of wires. V5 (RP2350B, Crowd Supply,
2024-25) is the current generation and has a few hundred users. Firmware/software is MIT, hardware is
CERN-OHL-W v2. This note reads its public repos, docs and community threads and turns them into
concrete actions for Tessera's open decisions: the 24-bay fabric (ADR-004, PRs 79/81), Rev-1 hardware
(#11-15) and the P2 agent/instrument work (#16-19).

**Corrections, 2026-12-22.** A closer read of the firmware (5.7.11.9) and the board files for
[jumperless-studio-study.md](jumperless-studio-study.md) changed these points. The text below is as first written.

| This note says | Now |
|---|---|
| Firmware/software is MIT | The firmware is. The desktop app / Wokwi bridge is **GPL-3**: do not copy its code |
| LT1054 charge pump | The fitted pump is an LM2660. The LT1054 footprint is empty on r6 to r8 |
| ~45 ohm per hop, ~90 for two | The maker's bench gives about 42 (108 readings, one board), so about 84 for two. Other notes of his say 30 to 65 |
| "~100 mA per connection" (vendor) | The maker's hardware README does say this, and says it is outside the chip's ratings. The datasheet's absolute maximum is 15 mA per switch and 100 mA per chip |
| ~5 V sag at 100 mA | The comment states it but does not say it was measured. A pump model gives about 0.7 V on + and 2.5 V on - |
| Logic analyzer (JulseView/sigrok) | Removed from the firmware in August 2026 |
| Polarity warnings off by default (section 3) | Warnings are on. Refusing is what is off by default |
| `is_connected()` says "connected" at 300 ohm | It also says so for a wire that got no path at all |
| Read-only telemetry next to the MCP server | The read-only side is USB port 4. The MCP server can run any Python on the board |
| INA219 reads ~0.76 mA per volt with no load | Very likely the 470 ohm resistors in its sense lines (0.73 calculated). Keep series resistance at Tessera's INA inputs small (#13) |
| (missing) | After a reset the board re-applies the last wires and saved voltages with no PC, and nothing goes safe if the PC dies |

See also [similar-projects.md](similar-projects.md) for programmable breadboards, remote labs, FPAAs, ATE matrices and
agent benches beyond Jumperless.

## 1. Jumperless V5 in one page

| Area | Jumperless V5 | Tessera Rev-1 (today) |
|---|---|---|
| Switch fabric | 12 x CH446Q (8x16). Chips A-H each own ~7 breadboard rows; their X pins are 1-2 direct lanes to every other breadboard chip; chips I-L are "special function" hubs (Nano header, GPIO, ADC/DAC, rails) that every breadboard chip reaches | 6 x CH446Q (596 xpts) on ABUS0-11 + BRIDGE planes, FPGA crossbar + CB3Q for digital, 2 ADG1414 HV_ABUS lanes, relays for power |
| CH446Q supply | ~+/-9 V from an LT1054 charge pump, deliberately past the datasheet (16 V abs-max span, 10 mA/switch) because R_on falls with supply | +/-6 V, inside the 13.2 V recommended span (ADR-001 A1) |
| Path R | ~45 ohm per hop at +/-9 V, ~90 ohm for a 2-hop bridge; firmware stacks parallel duplicate paths (default 2, rails 3) to reach ~20-40 ohm. Users measure 25-300 ohm depending on how a net got routed | 65 ohm/hop modelled, ~130 ohm 2-hop; one path per net, R back-annotated into SPICE |
| Signal range | +/-9 V, "~100 mA per connection" (vendor); community says ~15 mA/switch is safer | +/-6 V on CH446Q, +/-15 V / 67 mA on HV_ABUS, power on relays |
| Supplies | 4 x 12-bit DAC channels (MCP4728) through L272D power op-amps to +/-8 V: two rails + DAC0/DAC1, all from USB 5 V | Per-bay power pads, INA219 telemetry + eFuse per bay, external bench supply |
| Instruments | 5 ADC channels (+/-8 V and 0-5 V), 2 INA219, 10 routable GPIO, logic analyzer (JulseView/sigrok), UART/I2C/SPI sniffing | Instrument taps on the baseboard (#13), P2 drivers (#16) |
| Safety | A printed card ("never above +/-9 V", "don't use unpowered") plus 220 ohm on chip supply lines; part-polarity checks that only warn by default | ERC gate before energize, E-stop, eFuses, pre-power lock (#14), zone voltage limits |
| UX | RGB LED under every hole, resistor-ladder probe to pick rows, click wheel + OLED, 8 YAML "slots", Wokwi live import, MicroPython on-board, MCP server + agent skill | Studio digital twin (React), SPICE/schematic import pipeline, delta audit, energized lock |
| Scaling | 14-pin daisy-chain headers (8 analog lanes + SPI + power) on the PCB; docs say "no firmware for that yet" | ADR-004: three modules + backplane (~8 GBUS lanes) vs one A4 board |

## 2. Copy these

### 2.1 Parallel path stacking in the router (fabric, ADR-004, router)
Jumperless's single biggest analog fix is not silicon, it is routing: after every net has one path, spare
crosspoints are used to add parallel duplicate paths, per net class (power/rails 3, signals 2, GPIO/ADC/DAC 0,
per-net override). That halves or thirds R_on for free on a lightly loaded fabric.
Tessera's AutoRouter places one path per net. The dual-fan INA reference (~130 ohm through switches) was
exactly the case stacking addresses; PR 80 fixed it by moving the feed to a bay pad, which works only when
a pad is free.
**Action:** add an optional `stack` pass to `AutoRouter` (after all nets route, never stealing a lane a
later net needs), with per-class defaults and a per-net override in the design IR. Measure the win in the
twin on the dual-fan preset and on `tessera-24-modular` / `tessera-24-a4`, since spare global lanes are
scarcer than local ones. Feed the result into ADR-004's lane count: if stacking matters, budget ~25 %
spare local crosspoints per module.

### 2.2 Prove every crosspoint closed, because CH446Q has no readback (#14)
Jumperless's `Xbar Route` self-test drives a known voltage through every row, GPIO and rail via the
fabric and measures it on the far side, because the chips cannot be read back. Tessera has the same
blind spot (CH446Q, ADG1414 SPI chain, relays).
**Action:** extend #14's contact self-test to a fabric self-test: for each lane and each bay tap, close
one path, inject from an instrument DAC, read with an ADC, and fit R_on per hop. That gives the
per-hop numbers #15 needs to calibrate `spec.py` (within +/-15 %) and a per-pin heatmap for Studio.

### 2.3 Self-calibration that survives resets (#14, #15)
Jumperless runs DAC/ADC calibration on first boot (sweep DACs, read back with the INA219, solve
zero/spread), stores it in a config file that `reset` does not touch, and keys it to a hardware
generation so a stale table is never applied to the wrong board.
**Action:** #14 firmware should store per-board calibration (instrument zero/gain, per-hop R_on, INA219
offsets) separately from user state, tagged with board serial + revision, and Studio's HybridBackend
should load it into the twin so twin numbers are per-board, not per-design.

### 2.4 Hierarchy plus a few shared lanes is what a real CH446Q product converged on (ADR-004)
Jumperless is not a flat crossbar either: 8 local chips with 1-2 lanes between each pair, 4 hub chips,
and "bounces" through an intermediate chip when a direct lane is taken. Its board-to-board plan is 8
analog lanes on a connector. That is the same shape as ADR-004 option B (local Rev-1 crossbars + ~8 GBUS
lanes), and it supports rejecting flat option A. Note the cautionary half: the daisy chain shipped in
copper but never in firmware, so the inter-module router is the hard part.
**Action:** whichever of B or A' wins, land the module-aware router and placer *before* the backplane or
A4 layout is frozen, so the lane count is set by twin routability numbers, not guessed.

### 2.5 Machine-readable "twin" for every UI action, and a read-only telemetry channel (#18)
Jumperless ships an MCP server and an agent skill, and the firmware exposes a separate read-only
USB channel for telemetry next to the mutating REPL. Every menu action also prints a parseable line so
scripts can follow along.
**Action:** for #18, keep Tessera's MCP tools split the same way: read-only observe tools (state,
telemetry, ERC) that never need the energize lock, and mutating tools that go through the same ERC gate
as Studio. Log every Studio action as a structured event so agents and tests can replay it.

### 2.6 Arbitrate instruments between background scans and user measurements (#16, #19)
Jumperless's background net scan (for its LED display) used to land ADC samples in the middle of user
scripts, so it grew a `pause_net_scan` option.
**Action:** give the P2 instrument layer an explicit lease: the characterization loop or an MCP call
takes an instrument, and background telemetry yields until it is released.

### 2.7 Small hardware habits for #13
- Series resistors (Jumperless uses 220 ohm) in each CH446Q VDD/VEE supply pin, to limit latch-up
  current when a signal arrives before the chip is powered.
- "Crossbars need power to block voltage": a CH446Q with no supply passes current through its body
  diodes. Rev-1 needs a sequencing rule (switch supplies up first, down last; RST held until the
  RP2040 has loaded a known-open state) enforced by #14's pre-power lock, and an ERC/supervisor fault
  if a bay rail is up while the fabric supply is not.
- Show state on the hardware itself. One RGB lamp per bay (energized / fault / selected / tile ID
  mismatch) is cheap and matches the Studio lamps; it is the Tessera-sized version of the LED-per-row idea.

### 2.8 Live import from the editor the user already has (Studio)
The Jumperless app polls up to 8 Wokwi projects and pushes a change to the board within half a second of
Save. Tessera's import pipeline is one-shot.
**Action (small):** a "watch this file" mode in the import wizard that re-imports a SPICE deck or
KiCad netlist when it changes on disk and reruns split + delta audit (only while de-energized).

## 3. Avoid these

- **Overdriving the CH446Q.** Running at ~+/-9 V and ~100 mA/connection works for many users, but the
  maker concedes chips still fail and ships spares. Tessera's value is that ERC limits are datasheet
  limits; keep +/-6 V. If R_on is too high, use stacking (2.1) or HV_ABUS lanes, or measure R_on at
  +6.5/-6.5 V (still inside 13.2 V) on the #11 coupon before considering a supply change.
- **Rerouting from scratch on every change.** Jumperless recomputes all paths on every `connect()`, so
  an LED drew 8 mA in one wiring and 23 mA in the next on the same rail, and `is_connected()` reports
  "connected" at 300 ohm. Tessera already forbids net edits while energized; also make re-routes sticky
  (keep existing nets on their lanes unless forced) so the delta audit compares like with like.
- **Ground through the matrix.** Users see the crossbar GND node lift 0.16 V at 15 mA (10-30 ohm). Tessera
  already puts supply and ground on bay pads and relays; keep that rule in the 24-bay fabric and have
  ERC warn when a net carrying more than a few mA (or a reference node, see PR 80) routes through
  CH446Q.
- **Analog supplies from a charge pump off USB.** A Hackaday reader measured ~5 V sag at 100 mA on the
  LT1054 rails that feed the op-amps; the same thread criticizes too few stitching vias and decoupling
  caps next to the LED switching. #13 should spec load regulation for the fabric and instrument rails
  and keep LED/digital return currents away from the analog plane.
- **Safety by instruction card.** Jumperless's limits are a printed card and part-polarity warnings that
  are off by default. Tessera's ERC gate, eFuses and E-stop are the better model; keep them blocking.
- **Trusting the INA219 at low current.** Jumperless users found the INA219 channel reads ~0.76 mA per
  volt of bus voltage with nothing flowing, so they measure current across a known resistor with two
  ADCs instead. Tessera's per-bay INA219s need a zero-load offset-vs-bus-voltage calibration in #15
  before their mA readings are trusted for the characterization loop.

## 4. Where Tessera is already ahead

- **Twin first.** Jumperless has no simulator; users learn path R from a multimeter. Tessera routes,
  back-annotates R_on and C into ngspice, and shows a delta audit before anything is powered.
- **Import and split.** Jumperless imports one Wokwi breadboard drawing at a time. Tessera imports a
  full SPICE design, splits it into 8-bay Sub-CCTs, and recombines.
- **Lane classes.** CH446Q for +/-6 V analog, ADG1414 HV lanes for +/-15 V, FPGA/CB3Q for fast digital
  (48 MHz), relays for power. Jumperless runs everything, including GPIO and rails, through CH446Q, and
  the maker quotes ~8 MHz useful bandwidth after the crossbar.
- **Enforced safety.** ERC blocks energize; Jumperless warns.
- **Scale as a parameter.** Bay count is a board profile; Jumperless's board size is fixed and its
  multi-board path never got firmware.

## 5. Suggested follow-ups (not filed)

| Item | Where |
|---|---|
| Parallel path stacking in AutoRouter, measured on dual-fan and both 24-bay profiles | router, ADR-004 lane budget |
| Fabric self-test (inject + measure every lane/tap) and per-hop R_on fit | #14, #15 |
| Per-board calibration store keyed to serial/revision, loaded into the twin | #14, #15 |
| CH446Q supply series resistors + power-sequencing rule and fault | #13, #14 |
| INA219 zero-load offset calibration | #15 |
| Sticky re-routing (keep existing lanes) | router |
| Read-only vs mutating MCP tools; instrument lease | #16, #18, #19 |
| Watch-file live re-import | Studio import wizard |

## Sources

- Jumperless V5 repo (README, schematic BOMs, firmware `NetsToChipConnections.cpp` structure only):
  https://github.com/Architeuthis-Flux/JumperlessV5 (MIT firmware, CERN-OHL-W hardware)
- Original Jumperless repo: https://github.com/Architeuthis-Flux/Jumperless
- Jumperless docs (debug views, glossary, config, calibration, parts, measuring a part, automation,
  odds and ends): https://jumperless-docs.readthedocs.io/en/latest/ (source:
  https://github.com/Architeuthis-Flux/Jumperless-docs)
- Crowd Supply campaign and updates: https://www.crowdsupply.com/architeuthis-flux/jumperless-v5
- Hackaday launch article and comments:
  https://hackaday.com/2024/09/21/jumperless-breadboard-v5-readies-for-launch
- All About Circuits forum thread: https://forum.allaboutcircuits.com/threads/jumperless-breadboard.210722/
