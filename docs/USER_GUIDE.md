# Tessera Studio user guide

This guide explains what Tessera Studio does and how to use it, in plain words. It is written for someone who knows circuits and breadboards, not the code. Every screenshot in it comes from a real run of Studio on `main` (2026-12-13, after PR 117) with ngspice 47, the version the desktop app bundles, on the 24-bay board, using the dual-fan reference design.

There is also a short captioned demo video of the same flows: [`user-guide/tessera-studio-demo.mp4`](user-guide/tessera-studio-demo.mp4). The long simulation waits are cut out of it.

**Contents**

1. [The big idea in one page](#1-the-big-idea-in-one-page)
2. [The parts of the board](#2-the-parts-of-the-board)
3. [Starting Studio](#3-starting-studio)
4. [A tour of the screen](#4-a-tour-of-the-screen)
5. [Task 1: run the dual-fan preset](#5-task-1-run-the-dual-fan-preset)
6. [Task 2: import a design and evaluate it piece by piece](#6-task-2-import-a-design-and-evaluate-it-piece-by-piece)
7. [What the dual-fan results mean](#7-what-the-dual-fan-results-mean)
8. [Saving and opening work](#8-saving-and-opening-work)
9. [Glossary](#9-glossary)
10. [What is not in Studio yet](#10-what-is-not-in-studio-yet)

---

## 1. The big idea in one page

**Tessera is a breadboard that wires itself.** Instead of pushing jumper wires into holes, you snap chips (mounted on small carriers called **tiles**) into slots called **bays**. The board then connects the pins to each other through electronic switches. Which pin connects to which is decided in software, so a circuit can be rewired without touching it.

**Studio is the software that drives that board.** You use it to:

- place tiles and connect them (or let Studio do it from a schematic you drew elsewhere),
- check the wiring for mistakes before any power is applied,
- switch the power on and measure what happens,
- compare the circuit on the board with how it "should" behave.

**There is no hardware yet.** Today Studio runs against a **digital twin**: a simulated Tessera board, where the measurements come from ngspice. That is what `SIMULATED` in the top bar means. The screens and the workflow are the ones that will drive the real board in Phase 1; only the backend changes.

**Why the comparison matters.** The switches are not perfect wires. Each one adds some resistance (about 65 to 130 Ω for the analog switches) and the shared buses add capacitance (about 100 to 115 pF per node). A circuit that works on a PCB can behave differently on the matrix. Most of what Studio reports is the answer to one question: *how different is my circuit on the Tessera board from the ideal circuit, and why?*

**Big designs are tested in pieces.** A full design usually does not fit on one board. Studio cuts it into pieces that do fit (called **Sub-CCTs**, short for sub-circuits), tests each piece on the board while bench instruments stand in for the missing pieces, and then puts the pieces back together to judge the whole design. Section 6 walks through that.

```
 draw it elsewhere      Studio                                                     verdict
 (SPICE / KiCad)  ──►  import ──► simulate as-is ──► split into ──► test each ──► recombine ──► report
                                  (the reference)    Sub-CCTs       piece          the pieces
```

---

## 2. The parts of the board

### Bays and zones

A **bay** is one slot for a tile. Bays come in three kinds, called **zones**, because digital logic, analog signals and power need very different wiring:

| Zone | Colour in Studio | What it carries | How pins are connected | Limits |
| :-- | :-- | :-- | :-- | :-- |
| **Digital** (`D0`, `D1`, …) | blue | logic, I²C, SPI, PWM | through an FPGA (a programmable chip that acts as a switchboard) and low-capacitance bus switches for I²C | -0.3 to +3.6 V |
| **Analog** (`A0`, …) | violet | sensor signals, op-amps, references | through `CH446Q` crosspoint switches on 12 shared analog buses (`ABUS`), plus 2 high-voltage lanes (`HV_ABUS`) | ±6 V on ABUS, ±15 V on HV_ABUS |
| **Power** (`P0`, …) | rose | bucks, inductors, shunts, fan drivers | through MOSFET switches and thick copper; `P3` is wired to power ground | 3 A per path, 5 A in short peaks |

Each bay also has its own fixed power pads (its **rails**, for example `VDD_DIG = 3.3 V`), a current monitor (INA219) and an electronic fuse.

### Board profiles: 8 bays or 24 bays

How many bays the board has is a setting, called the **board profile**:

| Profile | Bays | Mix | What it is |
| :-- | :-- | :-- | :-- |
| `rev1` | 8 | 3 digital, 3 analog, 2 power | The Rev-1 proof-of-concept board for Phase 1, and module 1 of the 24-bay board |
| `tessera-24` (default) | 24 | 9 digital, 9 analog, 6 power | The target board as one big switch matrix (three Rev-1 boards' worth of switches, all on one fabric). A placeholder |
| `tessera-24-modular` | 24 | 9 digital, 9 analog, 6 power | The chosen build: three Rev-1 modules on a backplane |
| `tessera-24-a4` | 24 | 9 digital, 9 analog, 6 power | Parked fallback: one A4 board wired like three modules |

Studio starts on the 24-bay board. You can switch with the board dropdown at the top of the Floorplan. Switching clears the board, and it is blocked while the board is powered.

**Which 24-bay board?** One big switch matrix grows with the square of the board and slows every net down, so it was dropped ([ADR-004](ADR-004-24-bay-board-build.md)). The chosen build, **three Rev-1 modules on a backplane** (`tessera-24-modular`), keeps each module's own Rev-1 switches for nets inside the module, and joins the three modules with **16 global analog lanes** on the backplane for nets that cross between them. The instruments sit on those global lanes. It won over one A4 board (`tessera-24-a4`, parked) because it grows by adding modules and a mistake costs one small board; the analog numbers are close. The default `tessera-24` profile stays for now, because the dual-fan demo preset is laid out for it.

![The three-module 24-bay profile](user-guide/img/18-board-profile-modular.png)

### Tiles

A **tile** is a chip on a small carrier that snaps into a bay: `1U` is 18 × 18 mm, `2U` is 36 × 18 mm. Each tile has a pinout file, so Studio knows that pin 3 of the `OPA172_OPAMP` tile is `IN_POS`, what voltage it tolerates, and so on. The **Tile library** on the left of the Floorplan lists them. Parts that have no tile yet go into the **blank-tile queue** (a list of tiles to design in Phase 1).

### Routing: nets, buses and switches

A **net** is a set of pins that should be connected, like one wire on a schematic. **Routing** is Studio picking which switches to close to make each net. Each net gets a **route class** depending on what it carries:

| Route class | Used for |
| :-- | :-- |
| `ABUS` | normal analog signals within ±6 V |
| `HV_ABUS` | analog signals beyond ±6 V (up to ±15 V) |
| `BRIDGE` | signals that cross between zones |
| `OD_BUS` | open-drain buses like I²C |
| `FPGA_XBAR` | digital signals through the FPGA |
| `POWER_RELAY` | power paths up to 3 A (MOSFET switches). Two neighbouring power bays (`P0`/`P1`, `P2`/`P3`, …) also have a direct link, so seat a converter and its inductor side by side: the noisy node stays off the shared buses, and the converter can sense its output |

The coloured curves drawn over the Floorplan are those routes. Studio also knows the resistance and capacitance each route adds, and puts them into the simulation (this is called **back-annotation**). That is how it can predict what the matrix does to a circuit.

The **Fabric** panel at the top of the **Nets** tab has three more controls:

- **Path stacking.** Spare lanes can carry a second or third copy of a net in parallel, which cuts its switch resistance. The default (*Rails + DC feeds*) gives ground returns and supply rails 3 paths and DC feeds 2. Signals keep 1 path, because each extra lane also adds its capacitance. *All analog* stacks every analog signal, like the Jumperless breadboard does. Each net card shows its paths and has a selector to set them for that net.
- **Switch resistance.** Until the board is measured, Studio uses the datasheet resistance. *Load calibration…* takes the board's measured table (JSON); routes and simulations then use the board's own numbers. The table belongs to the board, not to a project: opening a project or clearing the board keeps it.
- **Re-route from scratch.** Routing is sticky: when you add or change a net, the other nets keep their lanes, so before/after comparisons stay fair. This button routes every net again from nothing.

When a net finds every lane it could use already taken, the router moves other nets to free one (rip-up and reroute) before it gives up, and the event log names the nets it moved. If a net still does not route, the banner says which of two problems it is: **no lane reaches all its pins** (a placement problem: move a part, freeing lanes will not help), or **more nets than lanes** (the reason lists the nets that compete and the lanes they compete for).

![Fabric panel](user-guide/img/23-fabric-panel.png)

ERC also warns when a current and a measurement share switches (**Current and measurement share switches**). Example: a 3.3 V feed into a reference divider over the matrix reads low, because the feed current drops voltage across the switches. The warning lists fixes in order (feed from the bay pad, stack the path, or a Kelvin pair on the hardware) and has a button to stack the net.

![Force/sense warning](screenshots/fabric-rules/force-sense-warning.png)

### Instrument taps

The board has built-in connections for bench instruments: function generators (`AWG1`…), scope channels (`SCOPE_CH1`…), a DMM/SMU, an electronic load (`ELOAD`) and a logic analyzer. They show as small buttons above the bays. When a design is split into pieces, these taps are what stand in for the missing pieces, so the number of taps limits how a design can be split.

### Safety: ERC, energize and E-STOP

- **ERC** (electrical rule check) runs automatically whenever the board changes. It catches things like a 3.3 V signal wired into a 1.8 V chip, a net above a switch's voltage rating, or more current than a path allows. An ERC **error** blocks power-up until it is fixed; a **warning** does not.
- **Switch currents** are checked against the datasheets: a `CH446Q` analog switch is rated 15 mA (a warning from 10 mA) and one chip's switches 100 mA together. A low-ohm load on a signal net, such as a converter's output load, is refused, because power belongs on the power switches. Those carry 3 A continuously and 5 A in short peaks.
- **Live rails:** the shared `VIN` and ground power buses are wired to the supply and to power ground, so no other net may use them. `P3` on a power bay is power ground only.
- **Energize** means switching the bench supply and the bay rails on. While the board is energized, it is locked: you cannot move tiles, reroute or load presets.
- **E-STOP** (the red button at the top left, or `Shift+Esc` anywhere) cuts all power at once and latches. Nothing can be energized again until you press **Reset to de-energized**. Loading a preset, clearing the board or placing a design does not clear the latch; only that button does. E-STOP does not wait for other work: it gets through even while a long simulation or a big placement is running.
- **Loading a preset or Clear board while energized** is refused like any other edit; Studio offers **De-energize and retry**.

The pill next to E-STOP always shows the state: `DE-ENERGIZED`, `ERC BLOCKED`, `ENERGIZED — RAILS LIVE` or `E-STOP LATCHED`.

If Studio's page loses its link to the daemon, the pill says `STATE UNKNOWN`, a banner says what was seen last, and all rail readings disappear. Studio does not guess whether the bench is on or off. E-STOP stays available, Energize does not. The page reconnects by itself.

**Closing Studio switches the bench off first**, whichever way you close it: the desktop window, `Ctrl+C`, or the terminal window. That is a software step. It cannot run if the computer crashes or loses power, so a real board still needs its own watchdog.

![E-STOP latched](user-guide/img/15-estop-latched.png)

### The bench supply and soft start

Power enters the board from a bench supply model (`VIN_PWR`), like a lab supply with a voltage set point and a current limit. At switch-on, the input capacitors of the power tiles (for example the buck converters) pull a big current spike. If the spike is above the current limit, the supply goes into constant-current mode for a moment (**CC**), then recovers.

- **Soft start** ramps the supply voltage up slowly (1 to 20 ms) so the spike never reaches the limit.
- An **expected-transient rule** says "a short time in current limit here is fine" (for example: up to 1 ms in the first 5 ms). Time in current limit that a rule covers is a warning. Time no rule covers trips the supply or a bay's fuse, and the bench stays off.

These are bench settings. They are saved with the project but never change the circuit.

---

## 3. Starting Studio

### The desktop app

Install Tessera Studio from the `tessera-studio-windows` artifact of the latest **Studio desktop app** run on GitHub Actions (run `Tessera Studio_<version>_x64-setup.exe`; SmartScreen asks once because the installer is not signed yet: **More info → Run anyway**). Then start it from the Start menu like any app. It brings its own Python and ngspice, so nothing else needs installing (this was checked on a clean Windows PC with no Python, Node.js or ngspice), and closing the window stops everything. Saved projects and reports go to your Downloads folder. Details, Linux packages and how to build it: [`studio/desktop/README.md`](../studio/desktop/README.md).

### From the repository (the launcher)

From the repository folder (on your Windows machine, `C:\Users\spinn\Desktop\Tessera`):

```bat
tessera-studio.bat
```

Double-clicking it in Explorer works too. On macOS/Linux use `./tessera-studio.sh`.

The first run takes a few minutes: it creates a Python environment (`.venv`), installs the backend packages and builds the web interface. Later runs start in seconds. When it says `Studio is running`, your browser opens at **http://127.0.0.1:8000**. To stop Studio, press `Ctrl+C` in the terminal; it stops within about 3 seconds even with a browser tab open, and a second `Ctrl+C` stops it at once (if Windows asks "Terminate batch job (Y/N)?", either answer is fine).

You need Python 3.10+, Node.js 20+ and ngspice installed. Without ngspice, Studio still opens, but the instruments and the import pipeline cannot simulate.

To try **Cancel** on a fast machine, start it with `tessera-studio.bat --slow-sim` (or `--slow-sim 10`): every ngspice run of a long job then waits a few seconds first, and the event log says so.

---

## 4. A tour of the screen

![Empty 24-bay floorplan](user-guide/img/01-empty-24-bay-floorplan.png)

**Top bar, left to right:** E-STOP, the safety state pill, the backend mode (`SIMULATED` today; `HYBRID` and `HARDWARE` come with the real board), the live-link dot, the bench name (the preset, or the design and Sub-CCT on the board, such as `dual_fan_demo › S1`), **Undo** / **Redo** and the history list, **Open** / **Save** project, **Import…**, **Lab presets…** and reset.

**Document tabs:**

| Tab | What it shows |
| :-- | :-- |
| **0 Design** | The imported design: every part, its class, where it sits, the Sub-CCT split and all results. Empty until you import something. |
| **1 System Macro Sheet** | A one-page overview of the Sub-CCTs as blocks, the cables between them and their verdicts. |
| **2 Sub-CCT Schematic** | An auto-drawn schematic of what is on the board now. You can view and lasso parts into Sub-CCTs here, but it is not a schematic editor. |
| **3 Floorplan** | The board from above: bays, tiles, routes, rails and ERC markers. Where you place and fix things. |
| **Instruments** (right) | The simulated lab instruments and the Δ audit. |

**Bottom bar (the bring-up steps):** `Place → Route → Check → Energize → Measure`. Each step turns green when done, and a locked step tells you why it is locked. The buttons on the right are **Route all**, **Run bench Δ audit** and **Energize** / **De-energize**.

**Event log (bottom):** everything that happens, with a time stamp. Filter by ERC, SOA, E-STOP, Sim, Warn or Info.

**Keyboard:** the first `Tab` offers skip links to the E-STOP and safety controls, the main view, and Route / Energize / Run. Tiles can be placed without a mouse: pick a tile card in the Tile library (`Enter`), then press the header button of a bay (*Place … in bay D2*).

### Undo and redo

**Undo** (`Ctrl+Z`) and **Redo** (`Ctrl+Y` or `Ctrl+Shift+Z`; `⌘` on macOS) step through the last 100 board and design edits: tiles, rails, nets, pin names, the bench supply, presets, clearing the board, the board profile, and the design import, split and placement. The arrow next to Redo opens the history; click a line to go back to it.

![Undo history](user-guide/img/22-undo-history.png)

An undo passes the same safety checks as the edit it reverts. While the board is energized, board edits can't be undone (the Undo button shows a lock and says why); pin names and design-only edits can (*ok while live*). Energize, de-energize, E-STOP and simulations are never undo steps. Inside a text field, `Ctrl+Z` undoes your typing first.

### Right-click menus and "why can't I?"

Right-click a bay, a pin, a net or the empty board for what you can do there: rails and current limits, ERC errors, rename pins, show the tiles that fit this zone, highlight or inspect a net, clear rails, remove the tile, undo and redo. Actions that are locked right now show a padlock.

![Bay menu while energized](user-guide/img/20-context-menu-energized.png)

Studio never just ignores a click. A locked control, or an action the bench refuses, opens a popup that says what happened, why, and how to fix it, with buttons for the fix (here: de-energize, or de-energize and carry on). Errors that point at something on the board have **Show on board**, which jumps to and highlights the bay, pin or net.

![Blocked-action popup](user-guide/img/21-blocked-popup.png)

### Long runs: progress and Cancel

Simulate as-is, Δ audit by Sub-CCT and Recombine take minutes. While one runs, the bottom bar shows what it is doing (for example *Sub-CCT 2 of 2, board*), the elapsed time and **Cancel**. Cancel stops ngspice within a second and leaves the project as it was before the run. Only one simulation runs at a time.

![Progress and Cancel](user-guide/img/24-progress-cancel.png)

### Numbers and plots

Number fields keep what you type: you can clear a field and type a new value without a stray `0` appearing in front of it. If you leave a field empty or half-typed, it goes back to the last good value.

Every plot shows the unit on every tick (`400 ns`, `1.2 µs`, `10 kHz`), with one prefix per axis. The small **X** and **Y** menus above a plot switch an axis to a bigger unit (for example kHz → MHz); **Auto** picks one for you. On the shared timeline, Δ audit marks that would overlap become one label with a count (`▲ Δ audit ×3`).

---

## 5. Task 1: run the dual-fan preset

The **dual-fan demo** is a small but complete product: a 24 V input feeds a 12 V and a 5 V buck; a thermocouple amplifier and a light sensor feed an ADC; an RP2040 sets two fan speeds by PWM and reads their tach signals back. It uses all three zones. The preset puts it on the 24-bay board, already placed and wired.

### Step 1: load it

Open **Lab presets…** and pick **Demo: Dual-Fan Thermal + Light PWM Controller (24-bay)**.

![Dual-fan preset loaded, ERC blocked](user-guide/img/02-dual-fan-preset-erc-blocked.png)

What you see:

- **Place · 18 tiles** and **Route · 30 nets** are green: every tile is in a bay and every connection found a path.
- **Check · 2 errors** is red, and the state pill says `ERC BLOCKED · 2 ERRORS`.
- The right panel lists the errors: `PIN_ESD_OVERVOLTAGE` on `I2C_SDA` and `I2C_SCL` in bay **D2**. In words: the I²C bus swings to 3.3 V, but the SHT40 sensor in D2 is powered at 1.8 V, so its pins would be driven 1.5 V above its own supply. On real hardware that would push current through its protection diodes.

This fault is in the preset on purpose, to show ERC doing its job.

### Step 2: fix it

Click bay **D2**. In the right panel, set its `VDD_DIG` rail to `3.3`, and press **Apply**. ERC runs again and passes (the SHT40 runs from 1.1 to 3.6 V, so 3.3 V is allowed).

### Step 3: energize

Press **Energize** (bottom right).

![Energized](user-guide/img/03-energized.png)

- The pill turns green: `ENERGIZED — RAILS LIVE`. Each bay now shows its rail voltage and current, e.g. `3.30 V · 2mA`, and a `SIM` tag at the bottom right of the bay. `SIM` means simulated: the voltage you set and the typical supply current of the tile. A real board's readings will say `MEAS`.
- The yellow **EXPECTED_TRANSIENT** note says the supply spent **0.58 ms** in current limit right after switch-on (peak demand 5.83 A against a 5 A limit). That is the buck converters' input capacitors charging. The preset carries a rule that allows up to 1 ms of this in the first 5 ms, so it is a warning and not a trip.
- The board is now locked against changes. To change anything, press **De-energize** first.

### Step 3b: rename pins (optional)

Pin names like `NC1` or `P5` say little about your circuit. Click a bay and use **Pin names** in its panel (or right-click a pin → **Rename pins…**) to give pins your own names. Here D2's I²C pins are now `SHT_SDA` and `SHT_SCL`, and the bay card shows the new names. Names are only labels: nets, routes and ERC keep using pin numbers, so renaming is allowed even while energized. **This design** stores the name in the project; on a registered project tile you can store it **on the tile** instead, so it follows the tile into other projects.

![Renamed pins](user-guide/img/19-pin-names.png)

### Step 4: look at the bench supply

Open **Instruments → Bench Supply**.

![Bench supply instrument](user-guide/img/04-bench-supply.png)

The **Last power-up** box shows the same event in numbers: peak 5.00 A, demand 5.83 A, 0.58 ms in limit, and the supply was back at 95 % of its set voltage after 0.55 ms. The mode light reads `CV (was CC at power-up)`: it is regulating voltage now, but it was in current limit at the start.

Try it: de-energize, switch **Soft start** on with a 5 ms ramp, energize again. The current-limit stretch goes away, because the supply now rises slowly enough that the capacitors never ask for more than 5 A.

### Step 5: run the instrument labs and the bench Δ audit

The other instrument tabs are ready-made experiments that show what the matrix does to typical circuits:

| Instrument | What it answers |
| :-- | :-- |
| **Op-Amp Bode / Step** | How a 10× op-amp behaves when its feedback goes through the matrix, for feedback resistors from 2 kΩ to 100 kΩ |
| **I²C Bus Eye** | Whether I²C edges and ACK levels still meet spec through the bus switches |
| **PSRR Ripple Replay** | How much buck ripple reaches a sensitive circuit, and how well an RC filter helps |
| **2-Port Co-Sim** | Why recording a signal and replaying it into the next stage is wrong unless you also model the load |
| **Adaptive Fuzzer** | Finding a part's failure edge (e.g. a saturation knee) with as few test points as possible |
| **FPGA Logic Analyzer** | The digital crossbar's behaviour in Verilog simulation (needs iverilog) |

**Run bench Δ audit** (bottom bar) runs the first three and scores them in the **Δ Audit** panel on the left:

![Bench Δ audit](user-guide/img/05-bench-delta-audit.png)

Each row compares the **ideal** circuit (perfect wires) with the **matrix prediction** (same circuit with the switch R and C added). Here, with a 10 kΩ feedback resistor, the gain is fine (0.39 dB off, PASS), but the step response overshoots **46 %** and the frequency response has a **5.6 dB** peak: FAIL. The **Live** column stays empty until real hardware is connected.

The lesson from these labs, which comes back in section 7: **feedback resistors should sit on the op-amp's own tile, not out on the matrix.**

---

## 6. Task 2: import a design and evaluate it piece by piece

This is the core workflow: bring in a design you drew elsewhere, and find out how it will behave on Tessera. It uses the same dual-fan design, but this time from its SPICE file (`docs/designs/dual-fan-demo/dual_fan_demo.cir`), as if you had just drawn it.

If the board is energized, press **De-energize** first.

### Step 1: import and check the netlist

Click **Import…** and choose the `.cir` file (or a `.sp`, `.subckt`, or KiCad `.net`). If the deck uses `.include` or `.lib` files, add them with **Add .include / .lib files**.

An import goes in three steps, shown at the top of the Import window: **Check netlist**, **Make tiles**, **Studio-ise**. Nothing is turned into tiles until you say the netlist is right.

![Import wizard: check the netlist](user-guide/img/06-import-wizard.png)

First Studio only reads the file. The window lists every top-level part with its value or model, footprint, manufacturer part number (MPN) and pin count, and a **nets** list you can open to see which pins each net joins. For the dual-fan design that is 50 top-level parts. Read it like you would read a netlist printout: are all the parts there, and do the nets join what your schematic joins? **Simulate as-is** (step 2 below) already works here. When the netlist is right, press **Netlist is correct**.

### Step 1b: make tiles

Press **Make tiles**. Studio matches every part to a tile in the library (by MPN, then package, then the chip a module carries; the match level shows in the **MATCH** column, and hovering it shows the evidence) and sorts it into a **class** (the full list is in the [glossary](#9-glossary)). For the dual-fan design: the 50 top-level parts become 94 once the subcircuits are opened up, of which 16 go on tiles, 24 are passives, 16 are carried by a tile (like a buck's catch diode), 17 are parasitics (ESR and the like), 5 are stood in for by instruments, 9 are simulation-only stimuli, and 2 are supply filtering that the bench rails replace.

![Import wizard: tiles made, skipped parts warned about](user-guide/img/06b-import-tiles.png)

**5 parts have no tile in the library**: the two LDOs, the two fan drivers and the I²C level shifter. Studio **skips** them, with a warning: they stay in every simulation as their models, but nothing is placed for them. Each skipped part has two buttons:

- **Reserve blank tile** keeps a bay free for a blank tile you will build (Phase 1). Use it when the part has to be on the real board.
- **Use \<tile\>** appears when a module tile is built around the same chip (a bare RP2040 and the XIAO RP2040 tile). The module's pins map by the chip's own pin names, but it is a different board, so Studio only uses it when you say so.

To follow the rest of this guide with the same numbers, press **Reserve blank tile** for all five parts. (Skipped parts take no bay, so without the reservations the dual-fan fits one 24-bay board as a single Sub-CCT.)

**Back to netlist** returns to the first step and drops the tiles (Undo brings them back). The Design tab, placing, splitting and evaluating all wait until tiles are made; before that they say **Design has no tiles yet** and point back to the Import window.

Nothing is on the board yet.

### Step 2: Simulate as-is (the reference)

Press **Simulate as-is**. Studio runs your deck in ngspice exactly as you wrote it, with its own analyses and `.meas` lines. For the dual-fan deck this takes about **2½ minutes** (progress and **Cancel** in the bottom bar). The results open in **Instruments → Imported Deck**:

![Simulate as-is results](user-guide/img/07-simulate-as-is.png)

- **.meas results · 51/51**: every measurement the deck defines, e.g. `temp_s4 = 1.344` (the temperature amplifier output in segment 4), `duty1_s4 = 999.8m` (fan 1 at 100 %), `v12_pp = 49.91m` (50 mV ripple on the 12 V rail).
- Below them, the waveforms of up to 12 signals (scroll down in the panel; hover a chart to read exact values):

![Simulate as-is waveforms](user-guide/img/07b-simulate-as-is-plots.png)

- Pick other signals and press **Run again** to plot them, or **Set as Δ audit ideal** to use a waveform as the reference curve in the Δ Audit panel.

**This run is the reference.** Everything Studio does later is compared against these numbers. It answers "what does my design do on paper?". Nothing that follows is allowed to change this design; Studio only builds copies of it.

### Step 3: place and wire the whole design

Making tiles in step 1b loaded the design into the **Design** tab. Press **Place & wire whole design** there (or **Place & wire on the board** in the Import window). Studio puts tiles into bays, passives into RC banks or passive tiles, and routes the nets. For the dual-fan design, the Design tab then reports that **4 parts did not fit**: the two LDOs and the two fan drivers have no tile yet, and no power bay is left to reserve for their blank tiles. The whole design needs 10 power bays, and one 24-bay board has 6. That is normal for a real design, and it is why the next step exists.

### Step 4: split into Sub-CCTs

Open the **Design** tab and press **Split into Sub-CCTs** (**Re-split** if a split already exists).

![Design tab with the Sub-CCT split](user-guide/img/08-design-tab-split.png)

The left side is the **parts table**: every part, its class (you can change it with the dropdown, e.g. to say a part is really an off-board load), its tile, its Sub-CCT and where it landed (`P3`, `A4 P3-4`, or `did not fit`). The filter buttons above it narrow the list.

The right side shows the split. For the dual-fan design on the 24-bay board:

| Sub-CCT | Contents | Bays used |
| :-- | :-- | :-- |
| **S1** | the 5 V buck, the 3.3 V and 1.8 V regulators, fan 2's driver | 0 digital, 0 analog, 6 of 6 power |
| **S2** | everything else: thermocouple INA, light sensor, references, RP2040, ADC, SHT40, the 12 V buck, fan 1 | 6 of 9 digital, 7 of 9 analog, 4 of 6 power |

(Before project tiles, step 4b, the analog side needed 11 analog bays and had to be spread over both pieces.)

How Studio decides:

- Feedback loops are **never cut** (6 here), and neither are RC filters or Kelvin sense pairs. A loop cut in half cannot be tested.
- Each piece must fit the board profile's bays and instrument taps.
- As few wires as possible cross between pieces.

Each wire that crosses between pieces is a **cut net**, and each end of it is a **boundary port**. Every port gets a stand-in on the bench:

| Port in S1 | Direction | Stand-in | Meaning |
| :-- | :-- | :-- | :-- |
| `pwm2` | in | `AWG1 ← S2` | A function generator replays the PWM signal that S2 would send |
| `v12` | supply in | `VOUT_PWR ← S2` | The bench supply provides the 12 V rail that S2's buck would make |
| `v5` | load out | `SIM-ONLY → S2` | No free instrument; this one is only simulated |

Orange **SIM-ONLY** warnings mean a port has no free tap, so on real hardware it could not be replayed; in the twin it is simulated.

### Step 4b: build and register the project tiles

Some amplifiers need their feedback parts right next to them. If those parts went through the matrix, every
switch would add about 65 Ω and 110 pF inside the loop, which pulls the gain and can make the loop oscillate
(see section 7). Studio finds these amplifiers for you and keeps each one, with its loop parts, on **one project
tile**: a standard IC tile with a small loop board (a *preset loop cell*, or a *blade* for bigger loops) latched on
top. Only the amplifier's inputs, reference and output reach the matrix.

The **Project tiles** panel in the Design tab lists them. For the dual-fan design:

| Tile | What it is | IC tile | Bay pins |
| :-- | :-- | :-- | :-- |
| `XINA` | the thermocouple instrumentation amplifier (7 resistors) | `OPA4172_QUAD` + INA preset cell | `IN+`, `IN-`, `REF`, `OUT` |
| `XTIA` | the photodiode transimpedance amplifier (`Rf`, `Cf`) | `OPA172_OPAMP` + TIA preset cell | `IN-`, `OUT` |

![Project tiles panel before registration](user-guide/img/16-project-tiles.png)

1. Press **Build sheet** to download what to assemble: the IC tile, the loop board, every part value and tolerance,
   which layer it goes on (small values nearest the IC), and what each bay pin carries.
2. Assemble each tile once and latch the loop board to the IC tile.
3. Press **Register assembled tile**. If a part differs from the sheet (you only had a 330 Ω for `RG`, say), type
   the value you actually fitted, and the height if you measured it. Studio gives the tile a new ID (`PRJ-…`) and
   stores it in the project.
4. Before every ENERGIZE, the bench reads each project tile's ID and checks its loop gain (for the INA: 666 from
   `IN+` to `OUT`). A tile that is not registered, or whose gain is more than about 4 % off, **blocks ENERGIZE**
   and the panel says which part is wrong:

![A registered tile whose gain resistor is wrong](user-guide/img/17-project-tile-mismatch.png)

Changing any part later means **Register again**; the new ID replaces the old one, so old results never point at a
changed tile. The **keep loops on the tile** switch splits the design again with loop parts on the matrix, for
comparison.

Other passives go on four-position **passive tiles**: `PT-S4` for a divider and its filter cap (the divider's middle
stays on the tile), `PT-G4` for parts to ground, `PT-Q4` for the rest. Decade values that the matrix does not hurt
stay on the RC banks.

### Step 5: look at one Sub-CCT on the board

Press **Load on board** under S1. Studio clears the board and places only S1, routed like a preset. The Floorplan shows a **Sub-CCT stepper** (`S1`, `S2`) under the tabs to switch between them.

![S1 placed on the board](user-guide/img/10-s1-on-board.png)

The **Sub-CCT Schematic** tab draws what is on the board now, with the instruments standing in at the boundaries on the left:

![Sub-CCT schematic](user-guide/img/11-subcct-schematic.png)

**Matrix** and **Ideal** under each Sub-CCT run that piece's deck in the instrument dock (with or without the matrix's resistance and capacitance). The download button saves the deck if you want to run it by hand.

### Step 6: Δ audit by Sub-CCT (Evaluate)

In the Design tab, find **Δ audit by Sub-CCT** and press **Evaluate**. For the dual-fan design this takes about **11 minutes**; the bottom bar shows which of the five runs is going (*run 1/5 · whole design*, then each Sub-CCT isolated and on the board), and **Cancel** stops it. Optionally type a shorter analysis first, like `.tran 1u 5m`, to get a quicker first look.

What it does:

1. Runs the **whole design** once, with 0 V ammeters on every cut net, and records the waveform and current at every boundary.
2. Runs each Sub-CCT **isolated**: the piece as drawn, perfect wires, with the recorded waveforms replayed into its inputs and a fitted load on its outputs.
3. Runs each Sub-CCT on the **board**: the same, but through the routed matrix, with the AWG's 50 Ω output impedance.
4. Scores every `.meas` and every handed-on waveform against the whole design.

![Δ audit by Sub-CCT](user-guide/img/12-delta-audit-by-subcct.png)

**How to read a row:** `whole` is the reference value, `isolated` is the piece alone with perfect wiring, `board` is the piece through the matrix, and `Δ ± U` is how far `board` is from `whole`, with how sure Studio is of that number. `U` is the expanded uncertainty (about 95 % coverage). The bands are the same 2 % and 10 % as always; `U` decides how confidently a row lands in one ([ADR-005](ADR-005-verdict-uncertainty.md)):

- **PASS**: within 2 % even at the far end of its uncertainty (`|Δ| + U ≤ 2 %`)
- **WARN**: between 2 % and 10 % at both ends
- **FAIL**: more than 10 % off even at the near end (`|Δ| − U > 10 %`)
- **INCONCLUSIVE**, shown as for example **PASS/WARN?**: `Δ ± U` crosses a band edge, so the board could land on either side. A row like `−2.04 % ±1.1 %` is in this zone (the 10 k RC low-pass golden circuit on tessera-24): the bare 2 % band would have called it WARN, but at the switches' typical resistance the board reads −1.65 %, a PASS. Treat it as "check this one": run again with **Switch corners**, or measure it on the real board.
- **N/A**: this Sub-CCT cannot judge this measurement (it only reads an input that was replayed into it, or a quantity shared with other Sub-CCTs, like the total input current). A measurement that got no value on the board, or failed in the whole design, is a **FAIL** with ngspice's reason, never N/A.

![Δ ± U on a 1 kHz RC low-pass: left with the estimate, right with Switch corners](screenshots/verdict-uncertainty/estimate-vs-corners.png)

*A 1 kHz RC low-pass on tessera-24. With the estimate alone, every row is inconclusive: the 1 k resistor is close enough to the switch resistance that 45 Ω or 80 Ω moves each result across a band edge. With **Switch corners** (below), `out_pp` turns out to be a FAIL at either corner and `in_pp` a WARN.*

**Where U comes from.** Hover the `Δ` of a row to see its budget. Four sources, each written as a range and combined the standard way (GUM):

- **Cut and replay**: how far the *isolated* run is from the whole design. That error is inside the board run too.
- **Switch R**: the board model uses one resistance per switch (65 Ω for a CH446Q, its 25 °C maximum). A real one is anywhere from 45 Ω (typical) to 80 Ω (hot). Studio scales what the board adds to `Δ` over that range, with a 1.5× allowance for board effects that do not scale with resistance.
- **Solver**: ngspice's `RELTOL` on both runs.
- **Fast spike**: a ⚡ spike above 20 MHz in a full-band row (see below).

The design's own part tolerances are not in `U`: the whole design and the board use the same part values, so a resistor that is 1 % high moves both. **Switch corners** (the tick box above **Evaluate**) runs every board deck twice more, with every CH446Q at 45 Ω and at 80 Ω (ADG1414: 9.5 Ω and 14 Ω), and puts that real range in place of the estimate. Each row's tooltip then lists its Δ at both corners. It adds two board runs per Sub-CCT, so it is off by default. The design report states the rule and where `U` came from for every Sub-CCT.

A row marked **partly simulated** reads a net that a part the bench cannot wire touches (a skipped part, a blank tile, or a source with no free AWG): that part is in the run as its model only. Board runs also measure the current through each analog switch; a switch above its rating fails the Sub-CCT.

**The useful trick is to compare the two columns.** If `isolated` is already off, the problem is the split (the replay or the load model). If `isolated` matches and only `board` is off, the problem is the matrix. For the dual-fan design, S1's `avdd_pp` warning is the first kind, and S2's `v12_pp` and `temp_amp_pp_s1` are the second (section 7).

Only the rows that are not a confident PASS are shown (FAIL, INCONCLUSIVE and WARN); **All N rows** expands the full list and **Scorecard JSON** downloads it. A Sub-CCT is as bad as its worst row, carried with its uncertainty: a WARN next to a PASS/WARN? is a WARN, a PASS next to one is PASS/WARN?.

**Ripple band.** A peak-to-peak (`PP`) or `RMS` `.meas` in ngspice reads every point of the waveform, so a nanosecond switching spike or a slow start-up drift can decide a ripple verdict. The **Ripple band** menu above the table sets the frequency band those rows are scored in, like the bandwidth limit and AC coupling on a scope:

- **Full band (off)**: ngspice's own value.
- **Scope 20 MHz** (the default for a new design): a 20 MHz low-pass, what a scope with its bandwidth limit on would show.
- **Ripple only, 2 kHz to 20 MHz**: also removes drift and settling slower than 2 kHz.
- **Custom band**: your own high-pass and low-pass corners (either can be off).

**per-row band…** gives one row its own band (or full band) instead. The band applies to every run (whole, isolated and board) and to **Recombine**, and is saved with the design. Rows scored in a band show **∿**; hover one to see the full-band values next to the band it was scored in. Each side of the band is a second-order filter with its −3 dB point at the corner you set, so keep the high-pass corner well below the ripple you want to see (at 5 times the corner the filter takes 1.6 % off, at 10 times 0.4 %). The band needs a `.meas tran … PP|RMS v(node) FROM=… TO=…` (or `i(…)`) row, so expressions and `v(a,b)` stay full band.

Two checks run on those rows whatever band you pick:

- **⚡ Fast spike.** When a PP row's full-band value is more than 1.2 times its value below 20 MHz, the row gets a ⚡ and its tooltip says which run, when and how wide (for example *1.5 ns spike at 12.0 ms in the board run*). Board decks have no trace inductance, so an event that fast is beyond the board model: the simulation shows it, and only the real board can say whether it is there. In a full-band row the part of the value above 20 MHz goes into `U`, so a large spike makes the row INCONCLUSIVE rather than a confident FAIL; with the default 20 MHz band the spike is out of the score and adds nothing.
- **Zero-length rows.** At tight time steps ngspice (47 especially) writes several rows at one instant that hold rejected trial values, and its own `.meas` counts them. Studio leaves them out of the row's value and says so in the tooltip.

### Step 7: recombine and get the report

In the **Recombined** section below, press **Recombine** (about **2.5 minutes**). Studio rebuilds the whole design from its Sub-CCTs, each on its own back-annotated board, cabled together at the boundary ports, with one shared bench supply, and scores every `.meas` against the reference again.

![Recombined result](user-guide/img/13-recombined.png)

This is the system-level answer: does the whole product still work when built on Tessera boards? The Δ audit says which piece is to blame; recombine says what the user of the product would notice.

Recombined rows use the same rule and show `Δ ± U` too. Nothing is cut here, so `U` is the switch-resistance range of what the boards add, the solver and any fast spike.

**Design report (.md)** downloads a Markdown report of everything: import, split, Δ audit and recombine.

### Step 8: the overview

The **System Macro Sheet** tab shows the same story on one page: each Sub-CCT as a block with its verdict, the cables between them (and what instrument stands in for each), and the recombined numbers on the right.

![System Macro Sheet](user-guide/img/14-system-macro-sheet.png)

---

## 7. What the dual-fan results mean

The dual-fan design first **failed badly** on the board. That was a useful result: it found a real weakness in how designs are placed, before any hardware was built, and led to project tiles (step 4b).

Today's scorecard (2026-12-13, ngspice 47), in short: every temperature reading and ADC code passes on the board, the fans run at the right duty (within 3 %), and the rail averages and start-up times pass. S1 is WARN and S2 is FAIL. S2 fails on four ripple rows: three are small readings on the thermocouple amplifier (millivolts on the INA output, microvolts after its filter) that move no temperature, explained in [the S2 ripple note](audit/2026-12/s2-temp-ripple.md), and one is the 12 V ripple, which reads 30 % high on the board with ngspice 47 (Finding 3). One static offset is also open (Finding 2). Here is what each finding means.

### Finding 1 (fixed by project tiles): the thermocouple amplifier (INA) read low and oscillated

Before project tiles, the INA's gain resistor `RG = 150 Ω` sat on the matrix:

| Measurement | Reference | Loop parts on the matrix | On a project tile (now) |
| :-- | :-- | :-- | :-- |
| INA output ripple, segment 1 (`temp_amp_pp_s1`) | 1.6 mV | **856 mV** (oscillating) | 2.3 mV |
| Temperature signal, segment 1 (`temp_s1`) | 0.251 V | 55–71 % low | 0.251 V (+0.14 %, first reading) |
| Temperature signal, segment 4 (`temp_s4`) | 1.344 V | **0.384 V (−71 %)** | 1.352 V (+0.65 %) |
| Fan 2 duty, segment 4 (`duty2_s4`) | 40 % | **0 %** | 40 % |

**What happened:** the thermocouple gives only 41 µV per °C, so it goes through a 3-op-amp instrumentation amplifier with a gain of 666. That gain is set by the small resistor `RG`. On the matrix the signal passed through two switches of about 65 Ω each on its way through `RG`.

- **It read low:** 150 Ω + 2 × 65 Ω = 280 Ω instead of 150 Ω, so the gain dropped from 666 to about 357, about **46 % low**. The temperature read 55 to 71 % low, the fan curve thought the room was cool, and fan 2 never started.
- **It oscillated:** the switch resistance together with about 110 pF of bus capacitance added a delay inside the INA's feedback loop, and the loop rang.

**The fix** ([ADR-003](ADR-003-passive-tiles.md), step 4b above): the INA and its seven resistors are one project tile, so only its inputs, reference and output cross the matrix. Its gain is now within 0.8 % of the reference, and every reading is within 1 %. The lowest reading (segment 1) used to be 3 mV (1.2 %) low because the 3.3 V feed to the reference divider crossed 130 Ω of switches; the divider now takes 3.3 V from its bay's own VPOS pad, and segment 1 reads within 0.2 %. The 2.3 mV of ripple that is left comes from the analog supply rail, not from the loop (see Finding 2).

### Finding 2 (open): the INA reads 3.2 % high once its reference has settled

The `+0.14 %` above is the first reading, taken 6 to 8 ms after power-up. The INA's 2.5 V common-mode reference takes longer than that to charge (its time constant is 7.6 ms). A later study ([ADR-004 §4](ADR-004-24-bay-board-build.md#4-the-dual-fan-ina-reading-on-the-module-builds)) waited for it to settle: the lowest reading is then **3.2 % high (+7 to 8 mV), on every board**. The INA's reference pin is one switch hop (about 65 Ω) away from the lane its buffer regulates, and the amplifier's difference stage pulls a small current through that hop. In the first reading a settling error of the opposite sign happens to cancel it. **Not fixed yet.** The fixes are to sense the reference right at the pin (a Kelvin tap), or to put the reference buffer on the project tile so that pin never crosses the matrix.

### Finding 3 (partly fixed): rail ripple

Earlier runs showed the 12 V ripple doubling on the board and the analog rail `avdd` going from 1 to 14 mV. Both were bugs in how Studio built the board decks (the 12 V output capacitors ended up behind the switches; glitches at the PWM edges), not the board. They are fixed: S2's `avdd_pp` now passes (+1.1 %).

**The 12 V ripple on the board reads 30 % high, and almost all of it is one nanosecond spike.** For a while this row read −7 % on ngspice 42 and +30 % on ngspice 47. The cause was in the design file, not the board: its PWM sawtooth was written as a pulse with a width of 0, and ngspice 46 changed what that means. Older versions stepped right over the instant fan 2 switches on; newer ones resolve it and see a 0.5 A, 1.5 ns current spike as the MOSFET charges the flyback diode. On the board that spike crosses 42 mΩ on its way to the buck's output capacitors. The design file now writes its sawtooth so that every ngspice version resolves the edge, and both versions read **+30 % (FAIL)**. Through a 20 MHz scope bandwidth the same waveform is about 6 % *below* the reference, so the FAIL says more about measuring raw peak-to-peak than about the board ([write-up](investigations/2026-12-ngspice-pulse-zero-width.md)). Studio now warns when an imported design has a zero-width pulse. Keep in mind that the audit found the buck converter's model skips pulses instead of switching at a fixed frequency (about 7 times the real part's ripple), so every rail ripple number in this design describes the model more than the real converter ([audit](audit/2026-12/README.md), G-7).

### Still failing, and why

| Row | Reference | Isolated | Board | What it is |
| :-- | :-- | :-- | :-- | :-- |
| S2 `v12_pp` (12 V ripple) | 49.2 mV | 50.4 mV | 64.1 mV (+30 %) | A 1.5 ns fan turn-on spike across the board's 12 V path; −5 % (WARN) in a 20 MHz bandwidth, which is how Studio now scores it by default, with a ⚡ flag on the row (Finding 3) |
| S2 `temp_amp_pp_s1` (INA output, segment 1) | 1.6 mV | 1.6 mV | 4.0 mV | Not ripple: the reference still settling after power-up. On the board the INA also leaks some of its rising 2.5 V common-mode voltage through the switch in front of its reference pin (Finding 2). With the **Ripple only** band (2 kHz to 20 MHz) the drift drops out and the row reads +5.5 % (WARN) |
| S2 `temp_amp_pp_s4`, `temp_out_pp_s4` (ripple in segment 4) | 162 µV, 8.6 µV | 176 µV, 19 µV | 1.7 mV, 0.29 mV | Fan-2 PWM coupling through the design's 0.5 pF `CPAR`. The isolated run now matches; on the board the thermocouple is an AWG with 50 Ω behind it, so the same coupling makes about 10 times the spike. Far below one ADC code's worth of temperature |

The warnings: S1 `v5_pp` (+4.7 %) and `avdd_pp` (+7.6 %; its isolated run is already 22 % off, so that one is the split, not the matrix), fan-2 duty in segments 2 and 3 (+3 %), and the `pwm2` waveform handed from S2 to S1 (6.6 % RMS error). One switch check also warns: the tach line that AWG2 drives into S2 peaks at 15.9 mA through a `CH446Q`, just over its 15 mA rating (the design limit is 10 mA). Studio's advice is to move that load onto a Power Zone path or a project tile.

### What passes

The rail averages and start-up times all PASS (12 V, 5 V, 3.3 V and 1.8 V). Every temperature reading and ADC code is within 0.7 %, the light sensor and the I²C levels pass, both fans run at the right duty, and fan 2's inrush now passes in S1 (+0.4 %). The recombined design agrees: every temperature, code and duty within 0.7 %, except fan-2 duty in segments 2 and 3 (within 3.1 %, WARN) and fan 2's current in segment 2 (+8.7 %, WARN). The recombined ripple rows fail like the Δ audit's, and more: `v12_pp` +37 %, `avdd_pp` +15 %, and the INA ripple rows. In other words: with project tiles, the power, digital and precision analog sides all survive the matrix; what is left is ripple and one static offset.

---

## 8. Saving and opening work

- **Save** downloads a `*.tessera.json` project file: the board (tiles, rails, nets, pin names), the board profile, the bench supply settings, path-stacking choices, and the imported design with its split, project-tile records and results.
- The board's **calibration** (measured switch resistance) is not part of a project: it belongs to the board and stays when you open another project or clear the board.
- **Open** loads one back. The Δ audit and the recombined run come back only on the computer that computed them, and only if the design in the file is still the one they were computed for. Otherwise Studio keeps the design and the split, leaves the results out and tells you: press **Evaluate** and **Recombine** again. This way a PASS on the screen always comes from a simulation Studio ran, never from the file.
- Results of **Simulate as-is** live only in the browser tab. Re-run it after opening a project if you need the reference plots again; the Δ audit keeps its own copy of the reference.
- Changing part classes, rails or the board profile clears the split (and with it the Δ audit), because the old pieces no longer match.

---

## 9. Glossary

| Term | Meaning |
| :-- | :-- |
| **Bay** | One slot on the board that holds one tile (or half a 2U tile). Named by zone and number: `D0`, `A4`, `P2`. |
| **Zone** | A group of bays with the same wiring: digital (D), analog (A) or power (P). |
| **Board profile** | How many bays of each zone the board has. `rev1` = 8 bays (3D + 3A + 2P); `tessera-24` = 24 bays (9D + 9A + 6P) on one flat matrix (placeholder); `tessera-24-modular` = the chosen three-module build; `tessera-24-a4` = parked. |
| **Tile** | A chip on a small snap-in carrier with a pinout file. `1U` = 18 × 18 mm, `2U` = 36 × 18 mm. |
| **Blank tile** | A part with no tile that you chose to keep a bay for (**Reserve blank tile**, or its class set to **Blank tile**). It goes to the blank-tile queue for Phase 1 and is simulated with its model until the tile exists. |
| **Skipped** | A part with no tile in the library. Studio warns about it and leaves it off the board; it stays in simulation as its model. A bare chip whose chip a module tile carries (a bare RP2040 and the XIAO RP2040 tile) is skipped too, with a **Use \<tile\>** button; set its class to **Tile** to put the module in its place. |
| **Import steps** | **Check netlist** (read only), **Make tiles** (match parts to tiles), **Studio-ise** (place, split, evaluate). Projects saved before the steps existed open at Studio-ise. |
| **Net** | A set of pins that should be connected (one wire on a schematic). |
| **Routing / route class** | Choosing which switches connect a net, and through which kind of fabric (ABUS, HV_ABUS, BRIDGE, OD_BUS, FPGA_XBAR, POWER_RELAY). |
| **Matrix** | All of the board's switches together. Not a perfect wire: each path adds resistance and capacitance. |
| **ABUS / HV_ABUS** | The analog buses: 12 through `CH446Q` switches (±6 V, about 65–130 Ω each) and 2 through `ADG1414` switches (±15 V). |
| **Back-annotation** | Adding each route's real resistance, capacitance and delay to the simulation. |
| **Rail** | A fixed supply pad on a bay, such as `VDD_DIG` or `±12 V`, with its own current limit (OCP). |
| **ERC** | Electrical rule check. Runs before power-up and blocks it on errors (wrong voltage, overcurrent, back-powering…). |
| **Energize / de-energize** | Switch the bench supply and bay rails on or off. The board is locked while energized. |
| **E-STOP** | Emergency stop: cuts everything and latches until reset. Button or `Shift+Esc`. |
| **SOA** | Safe operating area: the voltage/current a part may see. The fuzzer and SOA verifier stay inside it. |
| **Bench supply, CV / CC** | The input supply model. CV = holding its voltage; CC = at its current limit, voltage sagging. |
| **Soft start** | Ramping the supply up over 1–20 ms so the inrush stays below the current limit. |
| **Expected transient** | A rule that allows a short, known current-limit event (e.g. capacitor inrush) as a warning, not a trip. |
| **Instrument tap** | A built-in connection for an AWG, scope channel, DMM/SMU, e-load or logic analyzer. |
| **AWG** | Arbitrary waveform generator: plays a recorded or defined signal into the board. |
| **Digital twin** | The simulated board that Studio runs against today (`SIMULATED` mode). |
| **Preset** | A ready-made board setup (tiles, rails, nets) you load from **Lab presets…**. |
| **Design IR** | Studio's internal copy of an imported design. It can write the deck back out unchanged. |
| **Part class** | What Studio decided a part is: `Tile`, `Passive`, `On tile` (carried by another tile), `Parasitic` (ESR, stray pF), `Instrument` / `Off-board` (a bench instrument stands in), `Sim only` (test stimulus), `Supply` (rail filtering the bench rails replace), `Skipped` (no tile, simulation only), `Blank tile` (no tile, bay reserved). |
| **Simulate as-is** | Running the imported deck untouched in ngspice. Its results are the reference. |
| **.meas** | A measurement line written in the SPICE deck (e.g. average 12 V). The numbers that get scored. |
| **Sub-CCT** | Sub-circuit: one piece of a design that fits on the board by itself. Named `S1`, `S2`, … |
| **Partition / split** | Cutting a design into Sub-CCTs. Automatic, never cuts a feedback loop, and can be changed by hand. |
| **Cut net** | A net that crosses between two Sub-CCTs. |
| **Boundary port** | One end of a cut net on a Sub-CCT, with a direction (in, out, supply, load) and an instrument that stands in for the other side. |
| **SIM-ONLY port** | A boundary port with no free instrument. It can be simulated but not replayed on real hardware. |
| **Replay (PWL)** | Recording a waveform in the whole-design run and playing it into a Sub-CCT's input (PWL = piecewise-linear source). |
| **Load fit** | Modelling what the missing Sub-CCT would load an output with (a resistor, an R–C, or a current). |
| **Ideal / matrix (deck or mode)** | The same circuit with perfect wires (ideal) or through the routed switches (matrix). |
| **Δ (delta)** | The difference between a result and the reference, in percent. |
| **Δ audit** | Scoring results against a reference. The **bench Δ audit** scores the instrument labs; the **Δ audit by Sub-CCT** scores each piece of an imported design. |
| **Isolated / board** | In the Sub-CCT Δ audit: the piece with perfect wiring, and the piece through the matrix. |
| **PASS / WARN / FAIL / N/A** | Δ within 2 % / within 10 % / more than 10 % or no value / this piece cannot judge this measurement. |
| **Partly simulated** | A result row that reads a part the bench cannot wire (a skipped part, a blank tile, or a source with no free instrument); that part is in the run as its model only. |
| **Recombine** | Rebuilding the whole design from its Sub-CCTs on their boards, cabled together, and scoring it against the reference. |
| **Design report** | Markdown summary of import, split, Δ audit and recombine. |
| **Macro sheet** | The one-page view of Sub-CCT blocks, their cables and verdicts. |
| **Kelvin pair** | The two sense wires of a current shunt; always kept together. |
| **Project tile** | An IC tile with a small loop board latched on top that carries the amplifier's feedback parts, built once from Studio's build sheet and registered with an ID. |
| **Passive tile** | A four-position tile for resistors and capacitors that are not inside a loop: `PT-Q4`, `PT-S4`, `PT-G4`. |
| **Global lane** | On the module-style 24-bay builds, an analog lane that joins the three modules (16 of them). Nets inside a module stay on its own local buses. |
| **Path stacking** | Routing a DC net over 2 or 3 lanes in parallel to cut its switch resistance. Not for signals, because each lane adds its capacitance. |
| **Force / sense** | Keeping the wires that carry current apart from the wires that measure a voltage, so the switch resistance drop is not measured. |
| **Calibration** | The board's measured switch resistance, used instead of the datasheet value once the board has been measured. |
| **Undo / history** | Stepping back through board and design edits; kept by the daemon, with the same safety checks as the edits. |
| **Pin name** | A display name for a tile pin. Nets, routes and ERC keep using pin numbers. |

---

## 10. What is not in Studio yet

- **Project tiles are checked at DC only.** The check before power measures loop gain, so a wrong capacitor in a loop (a TIA's `Cf`) is not caught yet. Passive tiles have no load sheet or DMM check yet ([ADR-003](ADR-003-passive-tiles.md) §5).
- **Open findings:** the dual-fan INA reads 3.2 % high once its reference has settled (section 7, Finding 2), the RC banks' filter caps return to ground through the switches (microvolt ripple), and the 12 V ripple on the board reads 30 % high because of a nanosecond spike that a real scope bandwidth would not show (Finding 3; the ngspice 42 against 47 difference behind it is fixed). None of the three is fixed yet.
- **Usability gaps:** Simulate-as-is results are not saved with the project.
- **Board numbers are one corner:** the switch resistance is the datasheet's 25 °C maximum (65 Ω for `CH446Q`); typical and hot corners, Monte Carlo and temperature are not modelled yet. Project tiles make feedback loops exact, but low-impedance parts **outside** a loop (an inverting amplifier's input resistor, bypass caps, a 1 k RC) still lose 4 to 85 % through the switches; extending the loop-local rule to them is next ([audit](audit/2026-12/README.md), X-09).
- **Not ready for hardware yet:** the [December 2026 audit](audit/2026-12/README.md) rated Studio about 2.4 / 5 against industry tools. Its software safety fixes are in, but a hardware fail-safe (watchdog, safe state on USB loss, hardware E-stop) belongs in the Phase 1 firmware before Studio drives a relay. There is no tagged release yet and the installer is unsigned.
- **Not a schematic editor:** designs are drawn in another tool (any SPICE editor or KiCad) and imported.
- **Measured column:** the Δ audit's **Measured** column is empty, because Studio cannot read a real board yet (Phase 1).
- **Default profile is a placeholder:** the 24-bay board is built as three modules on a backplane (`tessera-24-modular`, [ADR-004](ADR-004-24-bay-board-build.md)), but the default `tessera-24` profile is still the flat placeholder until the dual-fan preset is laid out for modules. The lane numbers are estimates until real hardware is measured.

For the reasons behind the design, see [ADR-001](ADR-001-architecture-baseline.md) (hardware baseline), [ADR-002](ADR-002-design-import-subcct-pipeline.md) (the import → Sub-CCT pipeline), [ADR-003](ADR-003-passive-tiles.md) (passive and project tiles), [ADR-004](ADR-004-24-bay-board-build.md) (the 24-bay build) and [ROADMAP.md](ROADMAP.md). For developer details (API routes, environment variables), see [studio/README.md](../studio/README.md).
