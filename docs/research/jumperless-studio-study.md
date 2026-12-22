# Studio on a breadboard: driving a Jumperless V5

Status: study, 2026-12-22. Nothing was built into Studio and nothing was measured on hardware.
It follows [jumperless-lessons.md](jumperless-lessons.md) and [similar-projects.md](similar-projects.md).

The question: can Studio work with a standard breadboard whose rows are joined by software, like a Jumperless, and what
would have to be built? It also asks when a real board is needed, whether we should make our own, and whether this belongs
in its own repo.

**How it was done.** Twelve parallel readers covered the public firmware, hardware files, docs, desktop app and web IDE,
plus Tessera's own code. Three of them only tried to prove the others wrong. The parts that run on a PC were run: the real
Jumperless router, a fake board built from its firmware, Tessera's twin, and ngspice.

| Read | Version |
|---|---|
| JumperlOS (firmware) | 5.7.11.9, commit 948b963, 2026-12-03 |
| JumperlessV5 (hardware) | commit 743e2af |
| Jumperless-docs | commit d6d366e |
| JumperIDE (web IDE) | commit 7e37427 |
| Tessera | main at 2581655. PRs 142 and 143 have merged since, so line numbers may have moved |

Tags: **[source]** read in code or board files, **[run]** executed on a PC, **[docs]** the maker's own notes, **[web]**,
**[guess]**. Every circuit error below is a model result until a board confirms it.

Words used below: **U** is the uncertainty Studio puts on a reading (ADR-005). **DAC0 and DAC1** are the board's two
programmable voltage outputs, **ADC** its voltage inputs and **GPIO** its digital pins. The **Nano** is an optional Arduino
that plugs into the board. **"Audit X-13"** and the like are findings in the
[December 2026 audit](../audit/2026-12/README.md).

## 1. Answer

1. **It looks feasible, and no firmware change seems to be needed.** Studio can drive a V5 with Python over USB. Each step
   worked on a PC. None has been tried on a real board.
2. **Sell it as "find my mistake", not "proven right to 2 %".** In simulation, 298 of the 325 planted wrong-value parts that
   mattered showed up. That needs gain and frequency readings as well as DC. **With DC voltages alone it is 111 of 325.**
   On four simple DC circuits, DC alone caught 65 of 72 faults. With ordinary 5 % parts only 10 of 48 readings could ever
   earn a PASS in the 2 % band.
3. **Studio has something to add.** Switch paths of about 84 ohm change what a circuit does, and nothing found in the
   Jumperless tools puts that into a prediction. With an ideal-wire prediction, some healthy circuits get called FAIL.
4. **It cannot carry Tessera's power demos.** Three buck converters, a boost and a pulsed load are out. So is the dual-fan.
5. **No purchase is needed yet.** Buy one V5 only if step 0 passes (an ordinary breadboard and a multimeter) and the USB
   script works against the fake board (section 6).
6. **Do not design our own breadboard now.** The tile board is designed to do most of it, once it is built: one analog bay is
   8 rows, one module is 24. A small DIP socket tile would let loose parts plug into it (section 7).
7. **Some of the work is owed anyway.** Studio has faults that do not matter in simulation but would leave a real board
   powered (section 5, group A).

**The case against.** The whole plan is about 25 PRs and 50 working days for one person [guess], and a bit over half of that
helps only the breadboard. The roadmap starts Phase 1 when the Studio software is finished, so doing all of it pushes the tile
board back. It would settle none of the tile board's open choices (bay contacts, 2U width, the FPGA). The resistance figures
would not carry over either, because the V5 runs its switches at 17-18 V and Tessera at 12 V. Only the method would.

**Suggested order:** repair Studio, run step 0, buy a board if both checks pass, and build the breadboard screens only after
the bench session passes. Stopping after any step still leaves something useful.

## 2. What a Jumperless V5 can carry

60 rows and 12 CH446Q switch chips. The power strips are plain copper; every row reaches anything else through at least two
switches. [source: V5 r7 PCB nets]

| Limit | Value | How sure |
|---|---|---|
| Resistance per switch | about 42 ohm, range 35-46, so about 84 per path | [docs] maker's bench, 108 readings, one board (`CodeDocs/DEV_PLANS_82026.md`). Other notes of his say 30 and 50-65 |
| Current per switch / per chip | 15 mA / 100 mA, both absolute maximum | [web] WCH CH446 datasheet 6.1. The maker's README says about 100 mA per connection, and says that is outside the ratings |
| Voltage on any row | keep inside about ±8 V. All 60 rows are wired to a switch chip, so hand wires do not lift this | [source] |
| Switch chip supply | nominal 18 V across the chip, about 17 V modelled. The datasheet recommends under 13.2 V and allows 16 V | [source] + [run]; needs a meter |
| Its own supplies | roughly 50 mA positive or 25 mA negative, for all four outputs together. **Worst case 15 mA and 8 mA**, so start any load test there. The shop page says 300 mA per rail | calculated from the pump chip's rating; needs a meter |
| DC voltage reading | about ±42 mV at 3.3 V as shipped, ±17 mV after our own calibration | calculated, with some assumed terms |
| Current reading | 10 % band from about 2 mA, after a correction. The 2 % band only if the board's sense resistor is calibrated too | calculated |
| Audio-band gain, phase and slow ripple | possible, through the board's USB microphone mode (two channels, 48 kHz). DC is removed from that stream, and switching it on drops the USB ports for about 2 s | [source] |
| Edges, and anything above about 20 kHz | no. There is no scope or logic analyser | [source] |

**Real circuits fit.** 27 circuits were placed on rows and routed with the real firmware router: 18 of Tessera's 23 golden
circuits, the maker's 4 guided projects and 5 common builds. All routed on the first try. [run] The other 5 golden circuits are
the power circuits.

Completely full boards of random wires are harder [run]:

- With 6 instruments, 99 % fit at the first try with hand-wired power, and 23 % with power through the switches. Sending the
  same wires in another order fitted all 200 boards tried.
- Not every instrument can be used at once. On a full board with all of them requested, about half cannot be wired at all.
- Adding one probe to a live 20-wire board briefly cuts some other wire about 70 % of the time. So Studio must wire every
  probe before power-on.

**Wiring style decides the error.** Change from the ideal circuit, at 42 ohm per switch [run]:

| Reading | Everything through switches | Supply and ground by hand wire | Also: legs that belong together share a row |
|---|---|---|---|
| Transistor amplifier gain | -74 % | -62 % | -2 % |
| Four-stage filter gain | -18 % | -17 % | -1.4 % |
| Op-amp gain of 11 | -14 % | -4 % | 0 % |
| 1 kohm RC filter gain | -5.6 % | -4.2 % | -2.2 % |
| 555 blinker frequency | +12.5 % | -1.9 % | -1.6 % |
| LM317, 3.3 V output | -36 % | -44 % | 0 % |
| *Switched links used, all circuits* | *362* | *237* | *90* |
| *Healthy readings an ideal prediction calls FAIL, of 48* | *12* | *4* | *2* |

The last two rows cut both ways. The better the user wires, the smaller the error, but also the less they need the switching
or the path model. Studio's advantage is largest for people who let the board do the wiring.

The 555 row is the least certain. The model gives +9 to +18 % through the switches, but the one sample run in the maker's own
docs went the other way (1.33 Hz read, 1.41 Hz predicted), with a coarse reading.

So Studio must do three things, or it will mislead a beginner:

- Tell the user which wires to place by hand: supply, ground, and heavy nets such as a regulator output or a motor.
- Tell the user which legs must share a row.
- Read the real path back from the board and put its resistance into the prediction.

**What the readings can prove.** The 2 % and 10 % bands are Tessera's own (ADR-005). U here includes part tolerance, which
ADR-005 leaves out today. Supply and ground are hand wires.

| Parts and board | Can PASS at 2 % | Can PASS at 10 % |
|---|---|---|
| 5 % parts, board as shipped | 10 of 48 readings | 34 of 48 |
| 1 % parts, board calibrated | 26 of 48 | 44 of 48 |

The parts are the main limit, not the switches. What the faults need to be seen, same setup, 5 % parts [run]:

| Readings Studio can take | Wrong-value parts caught, of the 325 that mattered |
|---|---|
| DC voltage and current | 111 |
| Also counting edges on a GPIO | 128 |
| Also gain, phase and frequency from the 48 kHz stream | 298 |

So the stream is not an extra. A DC-only first version suits bias, LED, regulator and logic-level circuits, and misses most
faults in filters and amplifiers. Faults such as a wrong I2C pull-up are missed either way.

## 3. What already exists

| Studio idea | Already there? |
|---|---|
| Say what is plugged in | Yes. A 118-part library and an Auto Scan that identifies parts. Reuse it |
| Guided build with lights | Yes, four projects. Reuse it |
| Schematic and simulation | Partly. JumperIDE exports the live wiring to KiCad and to Falstad (a browser circuit simulator) since 2026-09-25. No chips simulate and the switch resistance is ignored. Its README says capture was "Never run against a board" |
| Import a KiCad or SPICE design | Not from the maker, who lists it as deferred. A small third-party KiCad plugin appeared on 2026-12-07 |
| Check for unsafe wiring | Power polarity and a display over-voltage check. It warns, and does not refuse by default |
| Predict with the real path, measure, and judge in code | Not found on any programmable breadboard. The idea is not new: Simpoint (Stanford, 2021), and JARVIS (arXiv 2611.26503) on printed boards |

The honest claim is narrow: it would be the first open tool **we found** for a programmable breadboard that predicts with the
board's real route and judges the readings in code. Discord and closed products were not searched. The closest rivals:

- **Crouton**, a sensing breadboard due in early 2027. It reads every row and compares it with your KiCad design. It does no
  switching, and its page mentions no simulation.
- **smart-board**, a student project (November 2026) that solves each row's voltage and compares it with the reading. Sensing
  only, and its firmware is "Not written yet".
- One Hacker News commenter is [doing something similar with a Jumperless](https://news.ycombinator.com/item?id=47801255). For
  now it only measures.

The project has one main developer, moves fast (456 commits in August 2026), and has a V6 with different wiring in progress.
Keep the switch map in a data file and support one exact firmware version at a time.

## 4. How Studio would drive it

The V5 shows four USB serial ports. Studio needs two: port 3 (MicroPython) to command and port 4 to watch. Port 4 refuses
changes in this version. [source: `include/usb_interface_config.h`, `src/tubes/Ser3Backchannel.cpp`]

**Traps found in the firmware** [source]

| Trap | Where | What Studio must do |
|---|---|---|
| Opening port 2 can reset the Nano and rewire its D0 and D1. Opening port 1 without reading it can hang the board | `src/tubes/AsyncPassthrough.cpp:2343`, `src/tubes/usb_descriptors.cpp:609` | Never try every port to find the board. Pick ports by their USB interface number |
| `connect()` returns nothing, even when it refuses | `modules/jumperless/modjumperless.c:2522` | Read back after every change |
| `is_connected()` says yes for a wire that got no path | `src/JumperlessMicroPythonAPI.cpp:1431` | Use `get_all_paths()`. A wire is good only if it is in the list **and** its first switch is not -1. Refused wires are missing from the list, and the list stops at about 72 wires |
| `set_state()` returns 0 when it drops wires, and sets voltages before wiring | `src/routing/JsonState.cpp:772-824` | Send wires only, then compare with the request |
| Connecting a grounded row to a supply can remove the ground wire | `src/remembering/FileParsing.cpp:305-365` | Check for the clash before sending |
| A host cannot choose exact switches | `src/CH446Q.cpp:1540-1556` | Predict with the firmware's own router, then read back |
| `dac_set()` ignores the configured voltage limits | `src/JumperlessMicroPythonAPI.cpp:347` | Clamp in Studio |
| After a reset it re-applies the last wires and the saved voltages, with no PC | `src/routing/States.cpp:3246`, `src/main.cpp:1660` | Use `dac_set(ch, v, False)` so the saved file keeps 0 V |
| Nothing acts when the PC program dies. No watchdog, rail current sensor or trip | `src/selfreflection/KickGap.cpp:29` | See below |
| A long capture on port 4 holds the whole board, up to 10 s | `src/tubes/Ser3Backchannel.cpp:1073` | Keep captures short. All-off cannot get in while one runs |
| The docs draw DIP chips mirrored | `07.5-automation.md:302-321` against `src/routing/States.h:509-527` | Follow the firmware rule |

**Order for power-on:** outputs to 0 V, send wires and probes, read back, compare, raise outputs, measure. Refuse on any
missing wire. That covers the two rails. DAC0 sits near 3.3 V by default to feed the probe, and DAC1, GPIO, PWM (pulsed)
outputs and a fitted Nano also need their own off step.

**E-STOP is a request here, not a cut-off.** It asks the firmware over USB. The Nano socket's 5 V pin is copper to USB and
software cannot switch it off. A lost link must show "unknown", never "off". The screen must say that the sure way is to pull
the Jumperless's USB plug, **and the Nano's own cable if it has one**. This is below the bar the 2026-12 audit sets for
Tessera's own board, so it is only acceptable for low voltage work with someone present.

A fake board already works: the firmware's MicroPython, bindings and router compiled for a PC, with a 122-line Python client.
It passed the maker's own 5 routing tests and 19 of 19 must-route netlists. [run]

## 5. What has to be built

Sizes include tests and use the audit's scale, in working days for one person: S under 1, M 1 to 3, L over 3. They are guesses.

### A. Owed to Tessera anyway

| # | Work | Where | Size |
|---|---|---|---|
| A1 | Power off on every exit. Closing the desktop app calls `os._exit(0)`, so `safe_shutdown()` never runs [run]. On Linux, closing the terminal skips it too. Power-off must be the first step: the shell kills after 3 s | `studio/desktop/backend_entry.py`, `src-tauri/src/main.rs`, `studio/launch.py`, `app.py` | S |
| A2 | A lost link shows as unknown. Label every number SIM, SET or MEASURED: the floorplan prints a simulated set-point as "LIVE" | `BoardCanvas.tsx`, `DeltaAudit.tsx`, `App.tsx` | S-M |
| A3 | One power state machine (audit X-13) | `simulated.py`, `schemas.py` | M |
| A4 | A `BoardDriver` seam, with the simulator as its first driver (audit X-14). The obvious subclass of `SimulatedBackend` reported "off" while a fake board was still live [run] | `studio/backend/` | L |
| A5 | Twin: a small `Board` / `Bench` interface, and routes as plain data instead of "one net, one lane" | `placer.py`, `router.py`, `spice_backannotate.py`, `subcct_deck.py`, `subcct_eval.py` | 2 x M |
| A6 | ADR-005: add part tolerance and instrument error to U, and a rule for a measurement reopened on another PC | `uncertainty.py`, ADR-005 | S |

### B. The experiment. No Studio screens

| # | Work | Size | Real Jumperless? |
|---|---|---|---|
| B1 | One script: circuit file, predicted voltages with a band, typed-in readings, verdict | S-M | no |
| B2 | Step 0: try B1 on an ordinary breadboard with a multimeter (section 6) | two evenings | no |
| B3 | The USB client, tested against the fake board | M | no |
| B4 | Step 1: the bench session (section 6) | two evenings | **yes** |

### C. Breadboard in Studio, only if B4 passes

| # | Work | Size | Real Jumperless? |
|---|---|---|---|
| C1 | Part library with real pinouts. Tessera has a complete package pinout for 1 of its 18 parts. The Jumperless library (MIT) has 118 parts, 74 of them DIP, but no pin directions or voltage limits | M | no |
| C2 | Breadboard model: rows, holes, hand wires, manual placement, path prediction, SPICE export | L | no |
| C3 | Breadboard ERC. Of 43 codes, 17 keep their meaning, 15 need new facts and 11 drop. About 10 are new: wrong row, two nets in one row, supply polarity, over-voltage on any row | M | no |
| C4 | Board state, API and project file version 2 | M | no |
| C5 | Breadboard screen, guided placement, hand-wire list. `BoardCanvas.tsx` is 1,811 lines built around bays, so this is new | L + M | no |
| C6 | Read-only connection and a connection panel | M | to sign off |
| C7 | Apply wiring, read back, energize, all-off, notice changes made on the board | M-L | **yes** |
| C8 | Measured rows in the ledger: DC first, then gain and frequency from the 48 kHz stream, which section 2 shows is needed for most faults. The LIVE column has no code behind it today | 2 x M | **yes** |
| C9 | Windows installer with serial support | S | **yes** |
| C10 | Automatic placement and splitting by rows | M-L | no |

**A breadboard is not a board profile.** `BoardSpec(bays={})` turns into the 8-bay Rev-1 board, and faking rows as bays
left 8 of 32 nets unrouted. It needs a sibling behind the A5 interface. The splitter, Δ audit and recombine carry over well: a
throwaway 248-line breadboard ran through them without editing those modules, by swapping 5 names at 9 import points in 3 of
them. It skipped ERC, automatic placement, the API and the screens, which are most of the remaining work. [run]

**An open twin question for C2.** ngspice ties any subcircuit port named `gnd` to ideal ground. On the breadboard model that
hid part of the 555's ground error (-8.7 % shown, -14.3 % with the port renamed). Whether it hides anything on Tessera's own
boards is not settled. Renaming the port changed nothing in the 555, counter and buck decks on either 24-bay profile, but
only the buck chip is really on the board there: the 555 and the counter have no tile yet and are skipped. Check it again when
such a chip gets a tile. [run]

## 6. When a real board is needed

| Finish without one | Write, but do not trust | Cannot start |
|---|---|---|
| Group A, B1 to B3, C1 to C5, path prediction, automated tests against the fake | Windows port handling, timing, resistance spread, supply limits, all-off | Calibration, any measured verdict, real unplug behaviour |

**Step 0. Ordinary breadboard and a multimeter, two evenings.** Four small DC circuits: an LED, a transistor bias, a
transistor switch and an op-amp with a gain of 3. Build four healthy and eight with one planted fault. Someone else plants the
faults, or they come from a sealed list, so the tester does not know. Time both methods: the script, and the meter alone.

It passes if the script flags at least 6 of 8 faults, fails at most 1 of 4 healthy builds, and beats the meter alone in at
least 4 of 8.

The script, the wiring lists and the instructions are in [`breadboard-check/`](../../breadboard-check/README.md).

**When to buy.** One rule: buy one V5 only when step 0 passes **and** the USB client (B3) works against the fake board.

**Step 1. One Jumperless V5, two evenings.** Tests 3, 4, 7 and 9 decide the result. The others can be dropped if time runs out,
but do test 1 before connecting any part you care about.

| Test | | Required |
|---|---|---|
| 1 | Scope on a rail hole from plug-in until the firmware runs. It may sit near -8 V for a moment (not confirmed), and a meter is too slow to see it | first |
| 2 | Self-test, firmware version, and port order on Windows | |
| 3 | Send 20 wire lists. Does the PC router match the board's paths? | **yes** |
| 4 | Resistance of ten paths at about 1 and 10 mA, then again after reconnecting | **yes** |
| 5 | ADC against the meter at five voltages, positive and negative | |
| 6 | Rail sag under load. Start at 8 mA and stay inside the limits in section 2 | |
| 7 | The step 0 circuits, healthy and faulty, with the real path in the prediction | **yes** |
| 8 | The 555 both ways: through switches (+9 to +18 % expected) and with hand wires (about -2 %) | |
| 9 | Kill the program, pull the cable, replug. Does it come back at 0 V? | **yes** |

Stop if test 7 misses the step 0 score, if a path moves more than 15 % on reconnect after allowing for its number of switches,
or if the two evenings go on ports and firmware instead of circuits.

**What to buy.** One Jumperless V5, about US$349-369. On 21 December Mouser showed 117 of revision 5 at US$369, by far
the clearest stock found. Revision 7 is newer at US$349, with few or none in stock. As far as we can tell from the board
files the two are the same electrically. The original Jumperless is cheaper but cannot scan or measure parts. V6 has no
date, so waiting for it makes no sense for a small test.

## 7. A board of our own

All prices and times are guesses. Times are part-time work.

| Shape | What it is | Per board at 5 / 100 | First run | View |
|---|---|---|---|---|
| **Socket tile** | DIP-8 (1U) and DIP-16 (2U) sockets on a Tessera tile | US$4 / 2 | US$260 for 50, 1-2 days | **Yes, add to #12.** Loose parts then work on the tile bench, once a bay exists |
| Rail pod | Two metered supplies with a trip and a hard stop, beside any breadboard | US$67 / 29 | US$425 for 5, expect two runs, 2-3 weeks | Only if a real session shows the missing trip holds us back |
| Switch card | A card for the maker's coming Barnacle breadboard (MIT, not on sale yet) | US$167 / 95 plus the breadboard | US$1,030 for 5, expect two runs, 2-3 months | Later, if at all |
| Standalone | Our own Jumperless | US$223 / 129 | US$1,370 for 5, expect two runs, 3-4 months | Not now. It would compete with V6 |
| Breadboard module | A fourth module on the Tessera backplane | about the same as standalone | not estimated | The long-term form, after module 1 works |

- One analog bay gives 8 rows. Tessera's router wired 24 rows on one module 500 times out of 500 in the worst pairing. [run]
- A socket tile brings one new hazard: a loose wire could put ±15 V on a ±6 V switch. The tile's ID chip must cap that bay (#14).
- Resistance is physics. Inside its rating, a CH446Q path is 90 ohm typical and 130 maximum, no better than the Jumperless.
- Metering, a trip, a watchdog, safe boot and protected GPIO are cheap to add. 15 switch chips instead of 12 remove the
  instrument limit (without the Nano socket), at the cost of bandwidth.

## 8. One repo or two

Input for a later decision. Nothing here needs it settled now.

| Option | For | Against | Right when |
|---|---|---|---|
| All in Tessera | One set of safety rules. 27 of 58 commits to the twin or Studio touched both, so a split would double many PRs | A second board type in every screen. Jumperless changes land in our CI | The breadboard becomes a lasting board type |
| Full second product | Its own pace, name and promise | Highest cost. The twin and daemon are not installable packages today, and the web app is not a library | It has its own users |
| **Small driver repo**, model and screens in Tessera | Cheap to start and cheap to delete. Keeps fast firmware changes out of Tessera | One more interface to pin | The experiment starts |
| Send fixes to the maker | Removes workarounds from Studio | His pace decides | Always, for his bugs |

**Suggestion:** group A in Tessera, the experiment in a small separate repo, and model and screens in Tessera once the
experiment passes. The driver must return readings only. Verdicts stay in Studio's daemon (ADR-005).

## 9. Licences

Not legal advice.

| Thing | Licence | Means for us |
|---|---|---|
| JumperlOS, including the switch map and router | MIT | Can be used in Tessera or shipped, with the copyright line and MIT text. Tessera has no third-party notices file yet |
| V5 hardware files | CERN-OHL-W v2 | Nothing to do when talking to a bought board. A board started from these files must be published under the same licence |
| Desktop app / Wokwi bridge | **GPL-3** | Do not copy its code into Studio |
| Docs repo, Large-Breadboard-Model | Unlicense | Free to use |

A few firmware files are LGPL (`src/remembering/USBfs.*`, parts of `lib/`). The router and switch map are not among them.

## 10. Not confirmed

- Every resistance, accuracy and error figure, on a real V5.
- Whether the PC router matches a board on 5.7.11.9. Seven captures from a real board were on hand. The router of that date
  matched 7 of 7, and today's matches 5 of 7, so the PC router must be the same version as the board's firmware.
- Rail voltage between plug-in and boot. Time from all-off to 0 V.
- Whether a heartbeat script on the board (one that goes safe when the PC stops talking) survives menus, the probe and flash
  saves.
- Anything on Windows, including whether closing the console skips power-off.
- Whether the firmware runs in an RP2350 emulator. That was not run.
- What users really struggle with. Most support is on Discord, which was not read.

## Sources

- https://github.com/Architeuthis-Flux/JumperlOS, https://github.com/Architeuthis-Flux/JumperlessV5,
  https://github.com/Architeuthis-Flux/Jumperless-docs, https://github.com/Architeuthis-Flux/Jumperless-App,
  https://github.com/Architeuthis-Flux/Barnacle_Board, https://ide.jumperless.org
- CH446 datasheet: https://bitsavers.mirrorservice.org/components/wch/_dataSheets/CH446DS1.PDF. LM2660 and INA219: ti.com
- Shop page: https://www.crowdsupply.com/architeuthis-flux/jumperless-v5
- V6 plans: https://embedded.fm/transcripts/532
- Simpoint: https://hci.stanford.edu/publications/paper.php?id=430. JARVIS: https://arxiv.org/abs/2611.26503
- Third-party KiCad plugin: https://github.com/AidenCastillo/jumperless_kicad
