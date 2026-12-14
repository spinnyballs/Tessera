# What Tessera can learn from projects like Jumperless

Status: research note, 2026-12-12. Read-only survey of public pages, papers and datasheets; no code or hardware
files were copied. Companion to [jumperless-lessons.md](jumperless-lessons.md) (PR 82), which covers Jumperless
itself and is not repeated here. See also [io-dock-lessons.md](io-dock-lessons.md) for the
IO Dock RP2040 USB board (protocol, SDK and agent-tooling lessons for #14/#18). For published papers and standards (methods
rather than projects), see [published-literature.md](published-literature.md).

Tessera sits where several older ideas meet: programmable breadboards, instrumented "smart" breadboards from HCI
research, relay-matrix remote labs, on-chip analog routing (PSoC, FPAAs), ATE switching matrices, and, more
recently, LLM agents and lab robots that run real benches. This note looks at each family, says what it did and
where it stopped, and turns that into concrete actions against Tessera's open items: the 24-bay builds (ADR-004,
#70, #83), Phase 1 hardware (#11-15), the P2 MCP bench (#16-19) and the P3 tile robot (#20-23).

## Top lessons

1. **Keep force and sense on separate switch paths.** PSoC's own app note shows an on-chip current source and an
   ADC sharing ~78 ohm of analog switches, which put a ~35 °C error on a temperature reading; the fix is a
   dedicated pin or a dedicated high-current connection so current and measurement meet only at the pad. This is
   the same failure as the dual-fan INA reference offset (PR 80). **Action:** an ERC/router rule that a net
   carrying stimulus current (PSU, AWG, IDAC, reference feed) and a measurement tap on the same node must not
   share a crosspoint hop; give #13's instrument taps Kelvin (force + sense) pairs where a tap measures a
   current-carrying node. ([§4.1](#41-cypress-psoc-analog-routing))
2. **Store calibration per board and compile it into every route.** Georgia Tech's SoC FPAA measures each chip
   once (DACs, ADC, a per-device mismatch map, using "golden" on-chip reference devices) and the compiler folds
   those tables into every design it programs; mismatch fell from 14.3 mV to 1.04 mV. **Action:** #14/#15
   calibration store (already suggested in PR 82) should be consumed by the router and the twin, not only by
   telemetry; and #13 should put one or two precision reference resistors on reserved fabric positions so the
   fabric self-test needs no external meter. ([§4.3](#43-georgia-tech-soc-fpaa))
3. **Judge switch and contact health by measured resistance over time, not cycle counts.** Pickering's BIRST
   measures every relay path through a dedicated test path, flags welded, open and *drifting* contacts, and
   treats rising path resistance as the early warning. **Action:** #14's contact sweep and fabric self-test should
   append results to a per-bay / per-pocket / per-lane history; Studio shows the trend and #22's swap orchestrator
   uses it to retire a pocket or tile before it fails. ([§5.1](#51-pickering-birst-and-ate-matrices))
4. **Validate against an allow-list before anything connects.** VISIR, a relay-matrix remote lab that lets up to
   16 students wire real breadboard circuits at once, never closes a relay until a "virtual instructor" has
   checked the netlist against per-experiment "max lists" (allowed components, maximum source voltages and
   instrument settings). **Action:** for #17/#18, give every agent session a policy file (allowed tiles, max
   rail voltages and currents, allowed instruments and ranges) that the daemon enforces on top of ERC, so an
   agent's envelope is narrower than the board's. ([§3.1](#31-visir-relay-matrix-remote-lab))
5. **Agents do much better with the bench in the loop, but must be made to prove claims.** LoopHIL gave LLM
   agents a real RF bench and completion rose from 54 % to 79 % (17 % to 83 % on the hardest task), yet small
   models still reported unverified results. JARVIS (a 2026 agent that designs, builds and tests boards) logged
   goal, plan, expected result and stop condition before every physical action, rehearsed the whole run in a
   digital twin (which caught five defects first), and refused to measure when scope settings differed from the
   record. **Action:** for #18/#19, add an attempt ledger to the MCP server (each mutating call states its
   expected result and stop condition; the daemon compares and records), require a twin rehearsal before a
   hardware run, and have the agent's conclusions cite measurement ids. ([§6](#6-agents-that-run-real-benches))
6. **Give agents structured state, never photos of wiring.** In a 2026 classroom study, ChatGPT and Gemini
   debugging real breadboards made most of their factual errors when reading photos (which rail, which row) and
   stayed overconfident. Tessera already has a netlist, routes and measurements; **action:** keep the camera
   (#21) for tile identity and seating only, and expose everything else to agents as data.
7. **Use run-engine semantics for long and unattended runs.** Bluesky (the synchrotron experiment
   orchestrator) separates pause, resume, stop, abort and halt, rewinds to checkpoints, and has "suspenders"
   that pause a run automatically when a condition goes out of band and resume when it recovers. **Action:**
   model #19/#23 runs as plans with checkpoints; let the #17 supervisor *suspend* (rail off, wait, re-verify,
   resume) for recoverable conditions and *halt* only for hard faults; reuse the same states for Studio's
   cancel (#67). ([§7.3](#72-bluesky-run-engine))
8. **Treat tiles like labware: typed definitions plus per-slot offsets, checked before every run.** Opentrons
   and Science Jubilee describe each labware item in a JSON definition and store fine position offsets keyed to
   labware type + deck slot; Opentrons recommends a position check before every run, and treats a
   multi-centimetre offset as a defect, not a calibration. **Action:** #20-22 should store gantry offsets keyed
   to tile type + bay, run a quick seat/position check before each swap batch, and reject offsets beyond the
   ±0.3 mm bezel capture as faults. ([§7.1](#71-opentrons-and-science-jubilee))
9. **Programmable analog that tries to put the circuit *inside* the switch fabric has not survived.** FPAAs
   (Anadigm, RASP, Lattice ispPAC, Zetex TRAC) stayed niche: few vendors, small resources, switch parasitics and
   sample-rate bandwidth. Hobby programmable breadboards with one class of switch (breadWare/MT8816,
   MetaBoard, Breadboard++) stalled or never published R_on. Tessera's choice (real parts on tiles, loop-local
   passives off the fabric, lane classes by voltage and speed) is the right one; keep publishing measured R_on
   and limits, because it is the first thing every reviewer asks. ([§2](#2-programmable-breadboards-beyond-jumperless), [§4.2](#42-fpaas-anadigm-and-friends))
10. **Instrument the whole board at once, then let software diagnose.** Toastboard (2016) and CircuitSense
    (2017) read every breadboard row and run automatic checks; CircuitSense identifies parts by probing every
    pin pair with a square wave. **Action:** a Studio "node voltage overlay" fed by a background ADC scan of
    lanes (with the instrument lease from PR 82 §2.6), and extend ADR-003 §5's pre-energize passive check to
    flag a wrong value or missing part before energize. ([§3.2](#32-instrumented-breadboards-hci-research))

## 1. Landscape at a glance

| Project | Family | Switch / tech | Status | Most useful lesson for Tessera |
|---|---|---|---|---|
| breadWare (Jumperless precursor) | Programmable breadboard | MT8816 8x16, ±12 V, ~45 ohm, 15 mA | Became Jumperless | Reviewers ask for R_on and current limits first |
| MetaBoard | Programmable breadboard | Unnamed switch array, USB, browser UI, ADC | Stalled 2017 at beta | Hardware without published specs and software dies |
| Breadboard++ | Programmable breadboard | 6 x MT8816, Teensy 4.1, serial commands | "Completed", no data | Same: no R_on, current or fault data |
| VirtualWire (KAIST, TEI '21) | Programmable breadboard | 3 x AD75019 16x16, Fritzing import | Research | Parallel routes halve R_on (150 → 75 ohm); ~65 pF between rows; 16-net cap |
| Toastboard (Berkeley, 2016) | Instrumented breadboard | Per-row voltage sensing + LEDs | Research | Whole-board visibility + automatic error checks |
| CircuitSense (NTU, UIST '17) | Instrumented breadboard | Strain gauges per clip, mux + square-wave probing | Research | Identify parts and values by probing pin pairs |
| SchemaBoard (KAIST, UIST '20) | Guided assembly | One LED per row, KiCad netlist → layout solver | Research | Guidance without sensing cannot catch mistakes |
| Wire Your Way (CHI '26) | Guided + in-situ tests | Circuit-aware augmented breadboard | Research | Tests the user can run mid-build, per user's own order |
| VISIR | Remote lab | Stacked relay boards, PXI instruments, allow-lists | Deployed in many universities | Validate before connecting; stacked boards with per-board MCU |
| NI ELVIS | Teaching workstation | Instruments + removable prototyping board | Commercial | Instruments and board as one product, one software stack |
| Digilent Analog Discovery 3 | USB instrument | 2-ch 125 MS/s scope, 2-ch AWG, ±5 V supplies, 16 DIO | Commercial, $379 | Cheap, scriptable first P2 instrument |
| Cypress/Infineon PSoC | On-chip analog routing | Analog switches 50-700 ohm, buses, AMUX | Commercial | Force/sense separation; route tool shows path R |
| Anadigm and other FPAAs | Programmable analog IC | Switched-capacitor CABs, dynamic reconfig | Niche | Don't put the circuit inside the fabric |
| Georgia Tech SoC FPAA | Programmable analog IC | Floating-gate switches + MSP430 | Research | Per-chip calibration compiled into designs |
| Pickering BIRST | ATE switching | Relay matrices with built-in path test | Commercial | Condition-based health from path resistance |
| Roma Tre relay platform (2025) | Open relay matrix | Bistable relays, SCPI-like, 4x4 cascadable | Open hardware | Validate a matrix by reconstructing a known network |
| ICT / flying probe | Board test | Bed of nails, guarded and Kelvin measurement | Industry standard | Test access and guarding decide coverage |
| JARVIS (2026) | Agent + robot bench | LLM + arm + PCB printer + P&P + scope | Research | Attempt ledger, twin rehearsal, code-enforced limits |
| LoopHIL (2026) | Agent + bench | LLM agents + RF instruments | Research | HIL raises success; verify agent claims |
| Chat Debugging (2026) | LLM in a lab course | Photos of breadboards to ChatGPT/Gemini | Study | Photos are where LLMs fail |
| Opentrons / Science Jubilee | Lab robots | Labware JSON + slot offsets; open toolchanger | Commercial / open | Typed fixtures + per-slot offsets + pre-run check |
| Bluesky | Experiment orchestration | RunEngine, plans, checkpoints, suspenders | Open source, synchrotrons | Pause/suspend/halt semantics for unattended runs |

## 2. Programmable breadboards beyond Jumperless

**breadWare** (2021) was Kevin Santo Cappuccio's first attempt, using MT8816 crosspoints (128 switches each,
±12 V). The Hackaday comments went straight to the datasheet: ~45 ohm typical, 15 mA max, "huge" caveats; others
answered that it is fine for kilo-ohm small-signal work. **MetaBoard** (2017) promised a browser UI, API and an
onboard ADC, plus later variants under 1 ohm and above 12 V; it stopped at a beta with specs "coming next week".
**Breadboard++** (2024) is six MT8816 chips under a 170-point board driven by typed serial commands, with no
resistance, current or fault data.

**VirtualWire** (KAIST, TEI '21) is the most measured of the group: three AD75019 16x16 chips, Fritzing designs
pushed to the board on save, ~150 ohm per path, two parallel routes per wire to reach 75 ohm (measured ~88 ohm),
and ~65 pF between adjacent rows. It is limited to 16 nets and cannot tell whether the parts are in the right place.

Lessons:
- Two independent groups (Jumperless and VirtualWire) converged on **parallel path stacking**. That strengthens
  PR 82's recommendation for an AutoRouter `stack` pass.
- **Row-to-row capacitance is the quiet cost.** VirtualWire's 65 pF is the same order as Tessera's modelled idle
  bus C (ADR-004 table). Keep C in the twin's back-annotation and include it in #15's ±15 % calibration target, not
  only R.
- **Publish limits up front.** Every one of these projects was judged in the first comment on R_on, current and
  voltage. Tessera's Studio product page and README should carry a measured-limits table as soon as #11/#15
  numbers exist.

## 3. Remote labs and instrumented breadboards

### 3.1 VISIR relay-matrix remote lab

VISIR (Virtual Instrument Systems in Reality, BTH Sweden, later adopted by Deusto, ISEP, UNED and others) lets
students wire a circuit on a virtual breadboard in the browser; the client turns it into a SPICE-like netlist; a
"virtual instructor" checks it against per-experiment max lists (allowed components and loops, maximum source
voltages and instrument settings); only then does a circuit builder close the relays. Up to 16 users share one
rig (time-multiplexed), and kHz exercises have served 100+ students at once with ≤5 s latency.

The matrix is a stack of PC/104-sized boards with no backplane: a source board (function generator, triple
supply, and the USB matrix controller), an oscilloscope board, a DMM board, and up to 15 component boards. Each
board has its own small MCU on an I2C bus. All boards share 10 visible nodes (A-I and 0, where 0 is earthed
when the scope or generator is attached) plus 7 concealed nodes (X1-X6, COM) that only sources may reach.

Lessons:
- **Allow-lists on top of rules** (top lesson 4). VISIR's safety is not "no bad circuit is possible" but "only
  pre-approved circuits are possible". Tessera's ERC checks physics; a per-session policy adds intent. This is
  also how an educational or shared Tessera could be run safely.
- **Shared-node stacks with a controller per board work** at 15+ boards. For #83, a small MCU per module on an
  addressable bus (VISIR uses I2C at low speed; Tessera's fabric needs more) and a fixed set of global nodes is a
  proven shape, close to ADR-004 option B. VISIR's "concealed nodes only sources can reach" maps to reserving some
  GBUS lanes for instruments and supplies so user nets can never block an instrument.
- **Instrument boards are just boards.** VISIR treats the scope and DMM as stack members with their own node
  taps. Tessera's instrument taps (#13) could likewise be a "virtual bay" in the board profile, so the router and
  twin treat instruments with the same code as tiles.
- **Limits:** VISIR only allows pre-wired component sets, tops out at ~4 MHz, and (in the 2011 evaluation) did not
  save measurements. Tessera's twin, tiles and logging already go further.

### 3.2 Instrumented breadboards (HCI research)

- **Toastboard** (Drew, McGrath, Hartmann, Mellis, Newcomb; Berkeley, 2016) instruments every row so the whole
  board's state is visible at once: connectivity on LEDs on the board, numbers in a web UI, and software tests that
  diagnose classes of errors automatically.
- **CircuitSense** (Wu et al., NTU, UIST '17) senses where leads are inserted (strain gauges on each clip) and
  identifies parts by probing every pin pair with a 50 Hz square wave through muxes: 100 % type accuracy on 22
  part kinds, resistance within 5 %, capacitance within 15 %, then regenerates the circuit in Fritzing. LEDs were
  often read as diodes, and parts that need higher voltage were missed.
- **SchemaBoard** (Kim et al., KAIST, UIST '20) lights the rows for each step from a KiCad netlist (assembly
  ~40 % faster) but, with no sensing, cannot catch a wrong placement.
- **Wire Your Way** (Lertjaturaphat et al., CHI '26) adds in-situ tests the maker can run mid-build, in their own
  build order rather than a fixed tutorial order.

Lessons:
- **Probe-to-identify fits ADR-003 §5.** CircuitSense's pin-pair probing is the pre-energize passive check done
  generally. Tessera can do it better (known tile positions, DMM/SMU through the fabric): measure each passive-tile
  position and each project tile's key nodes, compare with the design and the AT21CS01 record, and block energize
  on a mismatch. Watch CircuitSense's own failures: low-voltage probing cannot see parts that need higher voltage,
  so the probe level should be per tile type.
- **Whole-board visibility** (top lesson 10). Jumperless (PR 82) and Toastboard both show live row state; Studio
  has the twin's numbers but not a live measured overlay. Add one after #15.
- **Guidance without sensing does not reduce errors** (SchemaBoard). For the manual-swap Phase 1, the per-bay RGB
  lamp from PR 82 should be paired with the tile ID check, so "put tile X in bay 4" is confirmed, not just shown.
- **In-situ tests during a build** (Wire Your Way): Studio's split pipeline already has Sub-CCTs; offering a
  "test this Sub-CCT now" step after each one is placed matches how people actually build.

### 3.3 NI ELVIS and Digilent Analog Discovery

NI ELVIS pairs a set of bench instruments with a removable prototyping board and one software stack, which is
the product shape Tessera's baseboard + Studio is heading toward. The Analog Discovery 3 ($379) packs a 2-channel
14-bit 125 MS/s scope (±25 V, 30 MHz+), a 2-channel AWG (±5 V, 12 MHz), 16 DIO and ±0.5-5 V supplies (up to 800 mA
with aux power), with an SDK for Python/C on Windows, Linux, macOS and Raspberry Pi.

Lessons for #16:
- **Write the first P2 driver for an AD3-class USB instrument**, not only SCPI bench gear. It covers scope, AWG,
  logic and small supplies in one device, works on Linux, and is common enough that other users can reproduce
  results. Keep the driver behind the same instrument interface as pyvisa devices.
- AD3's ±5 V AWG/supply range sits inside the CH446Q ±6 V lanes, so it can drive ABUS lanes directly; the
  HV_ABUS lanes still need bench gear.

## 4. Programmable analog on silicon

### 4.1 Cypress PSoC analog routing

PSoC 3/5LP route analog signals through on-chip switches and buses. Infineon's AN58827 gives worst-case values:
small switches 500-700 ohm, large 200-350 ohm, extra-large ~50 ohm, global buses ~200 ohm, AMUX and local buses
~100 ohm. Path R is harmless into >100 Mohm buffered inputs (~7 ppm) but gives ~0.7 % error into an unbuffered
delta-sigma ADC and 1.7-3.5 % gain error in an inverting PGA. The worst case is an IDAC and the ADC sharing
switches: ~78 ohm of shared path turned into a ~35 °C temperature error. The fix is to separate the current path
and the measurement path until the pad. PSoC Creator's analog device editor shows each route, its switches, its
resistance, and lets the user lock a route.

Lessons:
- **Force/sense separation** (top lesson 1), as an ERC rule and in #13's tap design.
- **Path R matters only against the load impedance.** Tessera's ERC could warn by *ratio*: path R divided by the
  input or feedback impedance at that node, rather than by absolute ohms. Low-impedance nodes (inverting-amp
  inputs, reference feeds, shunts) get the warning; high-impedance buffered inputs do not.
- **Route locking and a path-R view.** Studio should show per-net path R and let the user pin a net to its lanes
  (pairs with PR 82's "sticky rerouting").

### 4.2 FPAAs (Anadigm and friends)

FPAAs put op-amp/capacitor blocks and their routing on one chip (Anadigm's switched-capacitor parts could even be
reconfigured on the fly; Lattice ispPAC, Zetex TRAC and Georgia Tech's RASP chips are other examples). They have
stayed niche: very few vendors, far fewer resources than an FPGA, and either switched-capacitor sampling limits
(aliasing, clock noise, sample-rate bandwidth) or continuous-time switch parasitics.

Lesson: the switch fabric should **connect** real circuits, not **be** the circuit. This supports ADR-003's
loop-local rule (feedback passives never cross the fabric) and argues against later ideas such as building
filters out of fabric R and C banks beyond simple trims.

### 4.3 Georgia Tech SoC FPAA

Hasler's group pairs a floating-gate FPAA with an on-chip MSP430, SRAM and programming DACs/ADC. Their 2017
calibration paper characterises each chip once, using golden reference transistors placed at fixed locations
so no external ammeter is needed later, and stores DAC, ADC, pulse-width and per-device mismatch tables. The
compiler applies those tables to every design it programs; mismatch σ dropped from 14.3 mV to 1.04 mV and an
XOR classifier that failed uncalibrated worked on all three test chips.

Lessons (top lesson 2):
- **Calibration is consumed by the compiler.** In Tessera terms: the router should choose lanes using the board's
  measured per-hop R_on (prefer the better lanes for low-impedance nets) and the twin should simulate with the
  board's own values.
- **Golden references on the board** let self-test run with no bench gear: a 0.1 % resistor and a known open on
  reserved crosspoints in #13 give the fabric self-test (PR 82 §2.2) a built-in standard.
- **One general calibration flow**, not per-design tuning: the paper notes per-application routines do not scale.

## 5. ATE switching and board test

### 5.1 Pickering BIRST and ATE matrices

Pickering's high-density PXI/LXI matrices include BIRST: a small added circuit that measures every relay path
with milliohm repeatability through a dedicated test path (bypassing the front panel), in tens of milliseconds
per relay. It reports welded, open and drifting contacts relay-by-relay, so a fault is localised to one device.
Pickering's guidance is condition-based maintenance: relay life varies about 1000x with load (hot switching and
capacitive inrush do most of the damage), so counting cycles is a poor proxy; rising path resistance is the
early warning.

Lessons (top lesson 3):
- **A self-test path that does not depend on the user's wiring.** The fabric self-test should run with tiles
  removed or with a known test tile, through a dedicated path, so it measures the fabric and not the DUT.
- **Trend, don't just pass/fail.** Keep history per lane, per crosspoint group, per bay pocket (magnetic contacts
  wear too; #11 already targets 100+ cycles) and alert on drift.
- **Count hot-switch events.** Tessera already forbids switching while energized; the supervisor (#17) should
  still log any relay or crosspoint change made with a rail above a threshold (e.g. from a fault path), because
  those are the events that age contacts.

### 5.2 Open relay matrix (Roma Tre, 2025)

An open 4x4 bistable-relay matrix for DC resistance work (STM32, SCPI-like commands, cascadable to 8 channels)
was validated by building a known 12-resistor cube, taking all 420 four-terminal measurements through the matrix,
and reconstructing every resistor with a regularised least-squares fit. Its authors chose a single board over
modules to cut connectors and noise.

Lessons:
- **Validate the fabric by reconstructing a known network.** A "calibration tile" with a known resistor network,
  measured through many routes and fitted, gives per-hop R_on for #15 and a regression test for firmware changes.
- **Every module connector costs noise and resistance.** A data point for ADR-004 B vs A′: budget the backplane
  connector's contact R and C into the twin's GBUS lanes before choosing.
- **Bistable latching** (state held with no coil power) is worth considering for #13's power relays, so a supply
  brown-out does not change routing; but the paper warns never to energise both coils at once, which the
  firmware must guarantee.

### 5.3 In-circuit test (bed of nails, flying probe)

ICT checks shorts, opens and component values in a powered-down board through fixed pogo-pin fixtures or moving
flying probes. Coverage depends on test access, identical parallel parts can only be tested as one, and
capacitors must be discharged first.

Lessons:
- **Test access is a design rule.** Tessera's bay pads are its test points; ADR-003 project tiles should keep at
  least one accessible node per loop so #14's pre-energize check can see them.
- **Discharge before measuring and before swapping.** Add an explicit "bleed + verify 0 V" step to the pre-energize
  check and to #22's swap state machine (the roadmap already has "verify 0 V"; make it include tile-side
  capacitance, not only rails).

## 6. Agents that run real benches

- **JARVIS** (Zhou, Hong, Yan, Yang; University of Georgia, 2026 preprint): an LLM agent with a six-axis arm, PCB
  printer, pick-and-place, OPAL-RT simulator and scope designed, built and tested a 60 Hz notch filter in 42 steps
  and 2 h 39 min with no human action after one approval. Mechanisms: an *attempt ledger* (goal, plan, expected
  result, stop condition recorded before each physical action), a *twin rehearsal* of the whole build that caught
  five defects first (one a test sweep that would have failed a correct board), and code-enforced limits (keep-out
  boxes, heater cut-off, a ±2 V output limiter, stop if gain exceeds +3 dB, refuse to measure if scope settings
  differ from the record). Failures: a scope capture that only got 6 of 96 points because the test program did not
  wait, and a passband miss traced to output impedance. Single run, single circuit.
- **LoopHIL** (Shah et al., 2026): giving agents a real RF bench raised task completion from 54 % to 79 % across six
  models (17 % to 83 % on the hardest task), roughly halved time and tokens, but small models still reported
  unverified claims.
- **Chat Debugging** (Hu and Ash, Oklahoma State, 2026): students used ChatGPT/Gemini on real buggy circuits in a
  timed lab final. Useful hypotheses came zero-shot, but most factual errors came from reading photos, with
  overconfident tone ("99 %").

Lessons for #18/#19 (top lessons 5 and 6):
- **Attempt ledger in the MCP server.** Each mutating tool call carries `expected` and `stop_if`; the daemon logs
  the actual result beside it. This becomes the audit trail for Studio's MCP Agent Stream and the dataset for
  improving the loop.
- **Rehearse in the twin first, always.** Tessera's twin is already the strongest part of the project; make a
  passing twin rehearsal of the exact plan a precondition for a hardware run (the daemon can check the plan hash).
- **Guard the measurement, not just the stimulus.** JARVIS's scope bug is the classic agent failure. Instrument
  tools should return completeness (points requested vs captured, settled or not) and refuse to report a result
  whose settings differ from the plan.
- **Claims must cite data.** The agent's summary should link to measurement ids; Studio can flag a claim without one.
- **Structured state, not pixels.** Expose netlist, routes, ERC and measurements to the agent; keep the camera for
  tile identity.

## 7. Lab automation and orchestration (P3)

### 7.1 Opentrons and Science Jubilee

Opentrons describes every piece of labware in a JSON definition and stores fine position offsets for each exact
labware + slot combination, measured by a guided "Labware Position Check" that it recommends before every run;
offsets of several centimetres are treated as a defect. Science Jubilee (Machine Agency, on the open Jubilee
toolchanging motion platform) reuses Opentrons labware JSON, calibrates the deck once and labware per item with a
probe tool.

Lessons (top lesson 8):
- Tessera's tile JSON schema (#12) is the labware definition; add the mechanical fields a robot needs (pick point,
  height, seating force) next to the electrical ones (ADR-003 §6 already asks for height).
- Store gantry offsets per tile type + bay, re-check before each batch, and treat large offsets as faults.
- Science Jubilee reuses Opentrons' labware format rather than inventing one; writing Tessera's tray and bay
  geometry in a similar JSON style makes such tools easier to borrow.
- Jubilee is an open, toolchanging gantry with a lab-automation software stack; it is worth evaluating as the #20
  frame (picker head, camera and probe as swappable tools) before designing one from scratch.

### 7.2 Bluesky run engine

Bluesky (NSLS-II) runs experiments as plans on a RunEngine with idle/running/paused states. A pause waits for the
next checkpoint (or stops immediately on a second request); from paused you can resume (rewinding to the
checkpoint), stop (cleanup, success), abort (cleanup, failure) or halt (no cleanup, emergency). Suspenders pause a
run automatically when a signal leaves its band (beam loss, temperature) and resume when it returns. Plans that
cannot be resumed clear their checkpoint so a pause aborts instead.

Lessons (top lesson 7):
- Model #19 characterization and #23 batch runs as plans with checkpoints at each swap and each sweep point.
- Map supervisor actions onto these states: soft limits *suspend*, E-stop *halts*, user cancel *stops* (#67).
- Record which steps are not resumable (a part that was stressed past a corner) so an interrupted run is not
  silently repeated.

## 8. Where Tessera is already ahead

- **A twin with back-annotated parasitics.** None of the breadboard projects (VirtualWire, Toastboard,
  CircuitSense, VISIR) simulate before connecting; VISIR validates by allow-list only.
- **Lane classes.** Every hobby programmable breadboard uses one switch type for everything; Tessera splits ±6 V
  CH446Q, ±15 V ADG1414, FPGA/CB3Q digital and relays for power.
- **Design import and split.** VirtualWire and SchemaBoard read one small Fritzing or KiCad sheet; Tessera imports
  a full SPICE design and splits it into Sub-CCTs.
- **Blocking safety.** ERC, eFuses, E-stop and the energized lock are enforced, matching ATE practice rather than
  hobby practice.

## 9. Suggested follow-ups (not filed)

| Item | Where |
|---|---|
| ERC/router rule: stimulus current and measurement must not share a hop; Kelvin pairs on instrument taps | router/ERC, #13 |
| ERC warning by path R / node impedance ratio instead of absolute ohms | ERC |
| Router and twin consume per-board calibration (prefer low-R lanes for low-impedance nets) | router, #14, #15 |
| On-board golden references (precision R, known open) on reserved crosspoints | #13, #14 |
| Self-test history per lane / bay pocket with drift alerts; log hot-switch events | #14, #15, #17, #22 |
| Calibration tile with a known resistor network, fitted for per-hop R_on | #12, #15 |
| Per-session agent policy (allowed tiles, rail and instrument limits) enforced by the daemon | #17, #18 |
| MCP attempt ledger (`expected`, `stop_if`, actual), twin rehearsal required, claims cite measurement ids | #18, #19 |
| Instrument results report completeness and settings match | #16, #19 |
| Reserve some global lanes for instruments/sources; per-module MCU on an addressable bus; connector R/C in twin | ADR-004, #83 |
| Instrument taps as a "virtual bay" in the board profile | #13, board profiles |
| AD3-class USB instrument as the first #16 driver | #16 |
| Live measured node-voltage overlay in Studio | Studio, after #15 |
| Pre-energize probe-to-identify (passive values, missing parts), per-tile probe level; bleed and verify 0 V | #14, ADR-003 §5, #22 |
| Plans with checkpoints; suspend vs halt vs stop states shared by supervisor and Studio cancel | #17, #19, #23, #67 |
| Tile JSON gains pick point / seat force; gantry offsets per tile type + bay; evaluate Jubilee for #20 | #12, #20-22 |
| Measured-limits table on the README and product page once #11/#15 data exists | docs, personal site |

## Sources

Programmable breadboards
- breadWare (Hackaday article and comments): https://hackaday.com/2021/06/23/silicon-jumpers-make-this-wire-free-breadboard-programmable ; project: https://hackaday.io/project/180394-breadware
- MetaBoard: https://hackaday.io/project/18755-the-metaboard
- Breadboard++: https://hackaday.io/project/197195-autoroute-breadboard-breadboard
- VirtualWire (Lee et al., TEI '21): https://make.kaist.ac.kr/files/2021/Lee_VirtualWire_TEI21.pdf

Instrumented breadboards and remote labs
- Toastboard (Drew et al., 2016): https://ptolemy.berkeley.edu/projects/terraswarm/pubs/887.html
- CircuitSense (Wu et al., UIST '17): https://www.dgp.toronto.edu/~bryanw/pdf/circuitsense.pdf
- SchemaBoard (Kim et al., UIST '20): https://make.kaist.ac.kr/files/2020/Kim_SchemaBoard_UIST20.pdf
- Wire Your Way (Lertjaturaphat et al., CHI '26): https://arxiv.org/abs/2603.05085
- VISIR, how it works (Deusto/OLAREX): https://weblab.deusto.es/olarex/cd/kaernten/VISIR_EN_new_27.09.2013/how_it_works.html
- VISIR academic effectiveness (García-Zubía et al.): https://core.ac.uk/download/47139789.pdf
- VISIR hardware description (PUC-Rio thesis): https://www.maxwell.vrac.puc-rio.br/27652/27652.PDF
- NI ELVIS: https://www.ni.com/en/shop/engineering-education/engineering-lab-stations/ni-elvis-engineering-lab-workstation/what-is-ni-elvis.html
- Analog Discovery 3 (CNX Software summary of specs): https://www.cnx-software.com/2023/06/05/analog-discovery-3-a-125-ms-s-usb-oscilloscope-waveform-generator-logic-analyzer-and-variable-power-supply/

Programmable analog
- Infineon AN58827, PSoC 3/5LP internal analog routing: https://dtsheet.com/doc/1587168/an58827-psoc-3-and-psoc-5lp-internal-analog-routing-consi...
- Field-programmable analog array overview: https://en.wikipedia.org/wiki/Field-programmable_analog_array
- Georgia Tech SoC FPAA calibration (TVLSI 2017): https://hasler.ece.gatech.edu/CalibrationSoCFPAA_TVLSI_2017.pdf

ATE and board test
- Pickering BIRST background: https://www.pickeringtest.com/kb/hardware-topics/relay-reliability/birst-background
- Scalable relay switching platform (Boretti et al., 2025): https://arxiv.org/html/2512.20419v1
- In-circuit testing: https://en.wikipedia.org/wiki/In-circuit_testing

Agents and lab automation
- JARVIS (Zhou et al., 2026): https://arxiv.org/pdf/2611.26503
- LoopHIL (Shah et al., 2026): https://arxivsignals.io/papers/2610.24231
- Chat Debugging (Hu and Ash, 2026): https://arxiv.org/pdf/2608.02955
- Opentrons labware offsets: https://docs.opentrons.com/ot-2/calibration/labware-offsets/
- Science Jubilee deck guide: https://science-jubilee.readthedocs.io/en/latest/getting_started/deck_guide.html
- Bluesky RunEngine state machine: https://nsls-ii.github.io/bluesky/state-machine.html
