# Fitting a design's MCU with all its IO: 2U tile, bigger tile, or an MCU slot

**Question (Roshan, 2026-12-14):** a bare RP2040 has 30 GPIO. Using them all on a tile looks like it
needs a 4U tile. Would an MCU sub-board off the bay matrix free up space and give better routing and
IO capacity? Follow-ups: could the same slot give full IO on common chips (STM32, ESP32, Arduino-class
AVR), and could it take off-the-shelf dev boards with their headers wired into the fabric?

**Decision (Roshan, 2026-12-14): MCU slots are the primary path.** Each module gets an **MCU slot
as a plug-in on its free edge**, outside the bay grid, wired to the module FPGA (32 digital lines)
and its CH446Q fabric (8 analog lines). It takes dev boards on adapter cards and bare-chip cards,
frees the digital bays, and gives the bench a programming port. A **generic 2U (or 3U) MCU tile**
where the user assigns the pinout stays as the **fallback**. 4U tiles can't fit a module. The real
designs we have use 7 to 16 GPIO. The slot needs a bigger FPGA, which issue #31 already forces
(Roshan's direction: ECP5 in BGA). The design is in
[section 7](#7-decision-mcu-slot-on-the-side-of-each-module-generic-tile-as-fallback).

This is a docs-only study. Nothing in the twin, Studio or the board spec changes here.

## 1. Are there off-matrix controller bays today?

**No.** Every user bay is on the matrix. Each Rev-1 module (and each module of the `tessera-24-modular`
build) has exactly `3D + 3A + 2P` bays (`spec._MODULE_*_LAYOUT`), and every digital bay pin goes into
the module's FPGA crossbar (`BaySpec.fpga_pins = 1..8`).

What the memory of "controller bays" most likely points at is Tessera's **own** controller area, which
is not a bay and cannot hold a user's part:

| Thing | Where | What it is |
|---|---|---|
| Supervisor `RP2040` | ROADMAP 1.3, one per module (ADR-004 option B) | Runs the bench: SPI to the crosspoints, relays, eFuses, FPGA config, safety. Not user firmware. |
| `iCE40HX4K-TQ144` FPGA hub | One per module (`FPGA_CROSSBAR_M{m}`) | The digital crossbar for that module's 24 digital bay pins. |
| "Support strip" | `docs/designs/one-board-24` (parked A4 option) | Board area for the three supervisor RP2040s, INA219s, rails, USB hub, E-stop. |

So the idea of a user MCU slot is new, but it fits next to the existing per-module FPGA and supervisor.

## 2. What real designs use

Counted from the KiCad netlist of KEY_N_DOCK (`hardware/dev_board/fab/key_n_dock_dev.net`, read-only)
and from the dual-fan reference design:

| Design / MCU | Package pins | Signal pins used | GPIO that would need the matrix | Stays on the MCU tile or card |
|---|---|---|---|---|
| KEY_N_DOCK dock, `RP2040` (U101) | 57 | 26 | **12**: IR TX/RX, I2C (2), SD SPI (4), SD card-detect, 2 buttons, LED | QSPI flash (6), crystal (2), USB (2), SWD (2), TESTEN |
| KEY_N_DOCK key, `STM32L431CCT6` (U1) | 48 | 20 | **16**: 3 buttons, IR TX/RX, IR enable, VBUS sense, AAA ADC, Hall, COMMS_EN, USB_EN, LED, UART TX, I2C (2), RTC clock out | SWD (2), NRST, BOOT0 (these belong on the bench programmer) |
| Dual-fan demo, `RP2040_XIAO` | 2U tile | 7 | **7**: I2C (2), PWM (2), tach (2), EN12 | |

Of the RP2040's 30 GPIO, the dock uses 12; 18 are unconnected. The STM32 has 38 GPIO and uses 16 plus
4 debug pins. None of the three designs needs more than 16 GPIO on the matrix, and only one of them
needs more than 12.

## 3. What tiles can expose today

- A bay has **8 signal pins**, and power comes in on separate pads (`TileDef.power_pads`), so all 8
  are signal. Digital pins `P6`-`P8` are also bridge pins into the analog fabric.
- A **2U tile spans a bay and its `span_2u_partner`**. Each module has one digital pair (`D0+D1`);
  `D2` has no partner. 2U tiles cannot span modules (ADR-004).
- **Today's `RP2040_XIAO` 2U tile defines only 8 pins**, so the partner bay's 8 pins are unused.
  A 2U MCU tile could expose **16** signals (8 per bay) with no hardware change; this is a twin change
  to `TileDef.pins` and the router's pin-to-bay mapping.
- **A 4U digital tile cannot exist on the chosen build.** A module has only 3 digital bays, and a
  tile cannot cross modules. A 3U tile would take the whole digital zone of its module (24 pins),
  leaving no digital bay in that module for the parts the MCU talks to. Digital nets between modules
  only travel on the analog global lanes or the 2 open-drain lanes (ADR-004), so the peripherals would
  sit on the slow side of the board.

The bigger cost of a 2U MCU tile is bays, not pins: it leaves **one** digital bay in its module. That
is why the dual-fan MCU and ADC can't share a Rev-1 module (`docs/designs/dual-fan-demo`, Sub-CCTs 6
and 7).

## 4. The options

### A. 2U fixed tile with 16 GPIO + Studio pin planning (software only)

The tile brings out a fixed set of 16 GPIO. Studio adds a **pin-planning step**: the design says
"I2C0 SDA, SPI1 SCK, PWM, ADC, UART TX..." and Studio maps each function to a GPIO the tile brings out,
then hands the firmware a pin table. This works because:

- **RP2040**: each peripheral has several pin choices (I2C0 SDA on GPIO 0/4/8/12/16/20/24/28, and so
  on), and PIO can put UART, SPI, I2S or WS2812-style protocols on any GPIO. Only the ADC is fixed
  (GPIO 26-29).
- **ESP32 family**: the GPIO matrix routes most peripherals to most pins. Fixed: ADC channels, strapping
  pins, flash/PSRAM pins.
- **STM32**: alternate-function tables give 2-4 choices per peripheral. ST publishes them as data
  (the `STM32_open_pin_data` XML that CubeMX uses), so Studio can load them rather than hand-type them.
- **AVR (ATmega328P/2560)**: no remapping. I2C is A4/A5, SPI is D11-D13, UART is D0/D1. Pin planning
  can't help; the tile has to bring out the pins the design uses.

Cost: no hardware, no FPGA change. Covers every design in section 2. Still costs 2 of a module's
3 digital bays.

### B. 3U or 4U MCU tile

4U doesn't fit a module (section 3), so it is out. 3U gives 24 pins but uses the module's whole
digital zone, and peripherals must then cross modules on the analog/OD global lanes. It is kept as
the large size of the fallback tile in section 7, with its cost spelled out there.

### C. MCU slot (sub-board) per module, wired to the FPGA

A connector on each module, outside the bay grid, that takes an **MCU card**. Proposed contents:

| Group | Lines | Goes to |
|---|---|---|
| Digital IO | 32 (see FPGA below) | The module FPGA, as extra crossbar ports, through the same `100 Ω` series protection as bay pins |
| Analog IO | 8 | The module's CH446Q fabric as 8 more ports (+1 CH446Q per module, `8 × 16 = 128` crosspoints). The card puts the MCU's ADC pins here. These lines can also carry slow digital signals (I2C, UART, a few MHz), as the global lanes already do. |
| Programming | 6: SWDIO, SWCLK, RESET, BOOT, UART TX/RX | The module's supervisor RP2040, acting as the debug probe, never the matrix. Flashing and debugging become bench actions (SWD, UF2 via BOOT, UART bootloaders). Cards for boards that only flash over their own USB keep a USB socket for the user's cable. |
| Power | 3.3 V, 5 V, GND | Through an eFuse and INA219 like a bay, so the same pre-power checks apply |
| ID | 1 | `AT21CS01` 1-Wire ID EEPROM on the card (already planned for tiles in ROADMAP 1.2) |

Effect on the board:

- **Bays:** the MCU no longer takes a 2U pair, so all 3 digital bays of its module stay free for
  peripherals (today 1). That is +2 digital bays for every module that hosts an MCU.
- **Global lanes:** no change. Digital IO stays on the module FPGA; analog lines use local lanes.
- **CH446Q:** +1 per module that has a slot (35 → 38 on the 24-bay modular build).
- **FPGA pins and logic:** this is the real cost.

  The crossbar's LUT use grows with the square of its ports. Synthesised with `synth_ice40` today
  (`scripts/adr004_board_build.py`, run for this note): 8 ports `1,053` LUT4, 16 ports `2,052`,
  24 ports `3,342`. A quadratic fit gives about `6,800` LUT4 at 40 ports, `7,840` at 44 and `11,400`
  at 56. The current RTL also hard-codes a 5-bit source select (32 sources), so it would need a
  small rework above 30 ports.

  The `iCE40HX4K-TQ144` (`3,520` LUTs, 96 IO) already overflows at 24 ports (`4,484` packed LCs,
  issue #31), and uses 56 of its IO. Each bay pin takes 2 FPGA IO (`bay_drive` + `tile_sense`, for
  contention detection).

  | Slot width | Crossbar ports | LUT4 (fit) | FPGA IO (2 per line) | Fits |
  |---|---|---|---|---|
  | none (today) | 24 | 3,342 | 56 | HX4K over budget (#31) |
  | 20 digital lines | 44 | ~7,840 | 96 | `LFE5U-25F-TG144` (ECP5, 24k LUT, 98 IO, same 144-pin QFP style) |
  | 32 digital lines | 56 | ~11,400 | 120 | `LFE5U-25F` in caBGA-256 (197 IO) |

  ECP5 has an open toolchain (Yosys + nextpnr-ecp5 + Project Trellis), so the CI flow stays open.
  The `iCE40HX8K` (7,680 LUTs, 206 IO in CT256 BGA) is too small for a full 44-port crossbar.
  Because #31 has to pick a bigger FPGA anyway, **decide #31 with the slot in mind.**

  **Direction (Roshan, 2026-12-14): 32 lines on `LFE5U-25F` in caBGA-256.** Boards are machine
  assembled (PCBA), so hand-soldering difficulty is not a criterion, and BGA vs QFP makes no
  difference to the assembly line. The 20-line TQFP-144 row stays only as a comparison.

  Knock-on effects of the BGA ECP5 (to check in P1.3, #13 and #31):
  - **Layers.** caBGA-256 is a 16 × 16 grid at 0.8 mm pitch. We use about 120 of its 197 IO, so
    the signals can sit on the outer 3-4 rings. That should escape on the Rev-1 4-layer stack with
    dog-bone vias between balls (0.8 mm pitch normally escapes without via-in-pad), but
    it leaves one inner layer for both the FPGA escape and the analog/lane routing under the module.
    **Plan for 6 layers** on the module board and treat 4 as a stretch; 6 also gives the analog
    fabric a second clean ground plane.
  - **Power.** ECP5 needs a `1.1 V` core, `2.5 V` VCCAUX and `3.3 V` VCCIO for the bay banks: one more
    regulator than the iCE40 (`1.2 V` core + `3.3 V`), plus BGA-side decoupling on the bottom layer.
  - **PCBA.** JLC stocks `LFE5U-25F-6BG256C` (part C1521614), so it can be placed by the line. BGA
    parts usually add X-ray inspection and an extended-part fee; the FPGA itself costs several times
    an HX4K. Both are per-module costs (three on the 24-bay build). Check current prices when quoting
    #13.
  - **Toolchain and CI.** The FPGA gate moves from nextpnr-ice40/icetime to nextpnr-ecp5 + Trellis;
    `rtl/pnr_timing_check.py` and the PCF become an LPF. The crossbar RTL needs its 5-bit source
    select widened (56 ports + constants > 32).
  - **Bring-up.** BGA joints can't be probed; add JTAG and a boundary-scan or loopback self-test to
    the #14 firmware plan so a bad joint shows up as a failed slot line, not a mystery.

### D. Off-the-shelf dev boards on adapter cards (Roshan's idea)

The same slot can take an **adapter card** with female headers for a dev board, Jumperless-style
(Jumperless V5 wires an Arduino Nano header into its CH446Q matrix). The card maps the board's header
pins onto the slot's 32 digital + 8 analog lines, and carries:

- **The ID EEPROM** with the card type, so Studio knows which header pin is which.
- **Level shifting for 5 V boards** (Nano, Uno, Pro Micro, Mega). The FPGA's IO and the digital zone
  are 3.3 V (`-0.3` to `+3.6 V`). The rule is that **5 V never crosses the slot connector**: 5 V cards
  translate on the card (TXS0108E-class auto-direction for open-drain I2C, direction-controlled
  `74LVC8T245`-class for push-pull), and their analog pins go straight to the CH446Q lines, which
  take `±6 V`.
- **Programming** through the slot's SWD/UART/BOOT lines and the supervisor, or a USB socket on the
  card for boards that only flash over their own USB (avrdude, esptool, UF2 drag).

Differences from Jumperless: Tessera sends digital through the FPGA (speed, contention detection,
logic analyser) and analog through CH446Q. ADC pins get both paths, as bridge pins do today.

## 5. Full IO on common chips and dev boards

GPIO counts from the vendors' datasheets and dev-board pinouts (approximate where a board reserves
pins for flash, PSRAM or USB).

| MCU / board | Logic | GPIO (chip / board) | ADC | 2U tile (16) | Slot 20+8 | Slot 32+8 |
|---|---|---|---|---|---|---|
| ATmega328P (Nano, Uno) | 5 V (3.3 V at ≤ ~10 MHz) | 23 / 20-22 | 6-8 | no (fixed pins) | **full** (shifted) | full |
| ATmega32U4 (Pro Micro, Leonardo) | 5 V | 26 / 18 | 12 | no | **full** | full |
| ATmega2560 (Mega) | 5 V | 86 / 70 | 16 | no | 28 of 70 | 40 of 70 |
| RP2040 (bare, Pico) | 3.3 V | 30 / 26 | 4 | 16 + planning | **full** (6 on slow lines) | full |
| RP2350B | 3.3 V | 48 | 8 | 16 + planning | 28 | 40 |
| ESP32-C3 (SuperMini, DevKitM) | 3.3 V | 22 / ~13-15 | 6 | **full** | full | full |
| ESP32 (WROOM, DevKitC) | 3.3 V | 34 / ~25 usable | up to 18 | 16 + planning | **full** | full |
| ESP32-S3 (DevKitC-1) | 3.3 V | 45 / ~33-36 usable | 20 | 16 + planning | 28 | **~full** |
| STM32F103C8 (Blue Pill) | 3.3 V, many pins 5 V tolerant | 37 / ~32 | 10 | 16 + planning | 28 | **~full** |
| STM32F411CE (Black Pill) | 3.3 V | 36 / ~30 | 10 | 16 + planning | 28 of ~30 | **full** |
| STM32 LQFP-64 (Nucleo-64) | 3.3 V | 51 | 16 | 16 + planning | 28 | 40 |
| STM32L431CC (KEY_N_DOCK key) | 3.3 V | 38, design uses 16 | 10 | **full** (debug via bench) | full | full |

"Full" counts the 8 analog lines, which also carry slow digital signals; fast digital (SPI above a
few MHz, PWM edges, the logic analyser) should sit on the FPGA lines. A 32+8 slot gives
**full IO on every common 3.3 V dev board up to the 48-pin STM32s and the ESP32-S3**, and on the
small 5 V Arduinos. The Mega and 64/100-pin STM32s stay partial; they would need a second slot or a
cable to a neighbouring module and are rare as a design's main MCU on a breadboard-sized bench.

Adapter cards worth making first (one 2-layer card each): Raspberry Pi Pico (also fits Pico 2 and
most Pico clones), Arduino Nano (5 V, shifted), ESP32 DevKitC 38-pin, ESP32-S3 DevKitC-1, STM32
Black Pill, Seeed XIAO (fits XIAO RP2040/ESP32-C3/S3/nRF52840 alike). A **bare-chip card** (the
design's own MCU, crystal and flash on the card) covers "use the exact chip from my schematic", as
for KEY_N_DOCK's dock.

## 6. How Studio would know the pinout

This builds on the part-identity proposal in PR 130
([`part-identity-in-eda.md`](part-identity-in-eda.md); the note is merged, the schema is not built yet):

- An MCU card is a `TileDef` with `form="socket"` (dev-board adapter) or `form="module"` (bare-chip
  card) and `core_chip` set, for example `RP2040`.
- Each card pin is a `PinFn` with both names: `module_pin` (the header label, `GP15`, `D7`, `A0`) and
  `core_pin` (`GPIO15`, `PD7`), plus its alternate functions for the pin planner.
- Pins handled on the card (QSPI, crystal, USB, SWD) go in `absorbed`, which also fixes the class of
  bug where a bare RP2040's `IOVDD` was wired to a matrix pin.
- The matcher picks the card: the design's `RP2040` gives `EXACT` on a bare-RP2040 card and
  `CORE_SUBSTITUTE` (user confirms) on a Pico card.
- At power-up the supervisor reads the card's ID EEPROM; Studio refuses to energize if the seated card
  doesn't match the one the design was routed for, as it already does for tiles.
- Pin planning runs after matching: assign the design's functions to card pins, route those pins
  through the FPGA/CH446Q, and export a pin table (`pins.h`, a MicroPython dict, a Zephyr devicetree
  overlay) for the firmware.

## 7. Decision: MCU slot on the side of each module, generic tile as fallback

Roshan's decision (2026-12-14): **MCU slots are the way to go.** They open up dev boards and free
board space. The slot doesn't need to be in the bay grid; it is a plug-in on the side of the module,
still wired to the FPGA and the analog fabric. Generic MCU tiles stay as the fallback.

| | Primary: MCU slot (side plug-in) | Fallback: generic MCU tile (2U or 3U) |
|---|---|---|
| Where it sits | A connector on the module's free edge, outside the bay grid | In a digital 2U pair (`D0+D1`) or across a module's 3 digital bays |
| Pins on the fabric | All of the card's pins: 32 digital + 8 analog | 16 (2U) or 24 (3U), the ones the user chose |
| Who decides which MCU pin is where | Fixed by the card; the user only names them | The user, in a pin-assignment step |
| Studio step | Pin labels (PR 77) | Pin-assignment table + planner |
| Bays used | None | 2 or 3 digital bays |
| Hardware needed | The slot header, ECP5 FPGA, adapter cards (sections 4C, 4D) | None new: a tile like today's, with a pin-select stage |

### Primary: MCU slot, user labels each pin

**Hardware.** Sections 4C and 4D: a 32 digital + 8 analog slot per module on the ECP5, with
programming (SWD, reset, boot, UART through the supervisor), eFuse power and an ID chip, plus adapter cards for dev boards
and bare chips.

**Studio: per-pin labels.** The slot appears on the board canvas beside its module (for example `M0` for
module 0; slots per module is a board-profile parameter, never hard-coded). It is not a bay: it
takes no bay position and isn't placed by the placer, but its lines are crossbar ports, so they
reach every bay pin in the module. The card's ID
gives Studio the pinout from its part data (`module_pin` = header name such as `GP15` or `D7`,
`core_pin` = `GPIO15`). There is nothing to assign: the router connects a design net on `GPIO15` to
slot pin 15. Card pin names show as **tile labels**, and the user renames any pin with the existing
pin-label editor (PR 77: `PUT /api/tiles/{bay}/pin-labels`, display only, design aliases win). The
planner is still useful as a hint: keep fast signals on FPGA lines and move slow ones to the 8 analog
lines when the 32 run out.

### The side plug-in: layout, connector and lane lengths

**Where on the module.** Modules sit side by side on the backplane (ADR-004: three ~120 mm modules,
about `180 × 400 mm` in all), so a module's left and right edges face its neighbours. One long edge
takes the backplane connector; the other is free. Putting the backplane on the **power-zone edge**
(the 5 A relay buses and 24 V come from the backplane) leaves the **digital-zone edge free for the
slot**, next to the FPGA. **Decided (Roshan, 2026-12-14): backplane on the power-zone edge, MCU slot
on the digital-zone edge.** #13 checks it against the real module outline.

**One slot per module (settled by side placement).** Every module is the same design built three
times, and each FPGA only sees its own module's ports. There are no digital global lanes on the
backplane (only 2 open-drain lanes), so a single slot on the backplane could not drive other
modules' bays at speed. So each module carries its own slot connector; the backplane connector
(about 92 pins) doesn't change.

**Connector (decided, Roshan, 2026-12-14: 2 × 32 right-angle 0.1" box header).** About 62 contacts: 32 digital, 8 analog, 6 programming
(SWDIO, SWCLK, RESET, BOOT, UART TX/RX), 4 power (2 × 3.3 V, 2 × 5 V), 1 ID and ~11 grounds
interleaved with the fast lines. A **2 × 32 right-angle shrouded 2.54 mm box header** (keyed, 81 mm
long) fits along a 120 mm module edge and:
- takes adapter cards plugged straight in, lying flat beside the module (low, so it stays out of the
  Phase 3 gantry's path over the bays);
- also takes a short 64-way ribbon cable to a dev board or a breadboard off to the side, which is the
  "dash of matrix pins to a breadboard" case. Keep the cable under ~15 cm, with the grounds
  interleaved;
- is the same family as one of the backplane options in ADR-004, so #11 can qualify both together.

A card-edge connector is the alternative (the card itself is the plug, cheapest cards) but rules out
the ribbon cable. A fine-pitch mezzanine is smaller but needs tighter mechanics and no cable.

**Programming without new backplane pins.** The supervisor RP2040 acts as the debug probe
(SWD, reset, boot, UART, CMSIS-DAP style) for the card, so the slot needs no USB pair through the
backplane. Boards that only flash over their own USB (some ESP32 and AVR bootloaders) keep a USB
socket on the adapter card for the user's cable, or use the UART lines.

**Lane lengths.** The slot adds short, local wiring only:
- **Digital:** connector to FPGA is about 20-40 mm, like the bay pins. At ~0.1 pF/mm that is a few
  pF on point-to-point CMOS lines; irrelevant at the `48 MHz` crossbar clock.
- **Analog:** the 8 analog lines run about 40-60 mm to the CH446Q banks under the analog zone, adding
  roughly 5-8 pF to a switch path that is already ~150 pF and 130 Ω (ADR-004), so the analog SI
  numbers barely move. These lines are new Y ports on the module's local fabric, not global lanes.
- **Cross-module:** unchanged. A slot signal to another module takes the same OD or analog global
  lanes as any bay pin, so the importer should seat the MCU's peripherals in the slot's module first
  (the placer's module scoring already does this for nets).
- **A ribbon cable** adds roughly 0.5 pF/cm and crosstalk; fine for I2C, UART, PWM and SPI up to a few
  MHz, not for fast SPI or USB.

**Module size.** The right-angle header and a keep-out for the card add about 10-15 mm to the
module's depth on that edge, or nothing if the card overhangs the baseplate.

### Fallback: generic MCU tile, user assigns the pinout

Used when the board has no free slot or no card for the chip, and on a Rev-1 module before
adapter cards exist.

**Hardware.** A carrier tile with the MCU (a bare-chip card or a small dev board such as a XIAO or
Pico) and a pin-select stage between the MCU and the tile's 16 or 24 pads: a jumper field, or a small
"pin-map board" stacked on the carrier the way ADR-003's loop boards are. Power comes in on the bay
pads as today. Each build is registered as a **project tile** (`project_tiles.py`, ADR-003 §4b): the
assignment is stored in its record and on its ID chip, and the pre-power check refuses to energize a
tile whose stored map differs from the design's.

**Studio: pin-assignment UI.** A table with one row per tile pad (1-16 or 1-24), each with a dropdown
of the MCU's pins taken from the part data (PR 130 `PinFn`; power and `absorbed` pins never appear).
Each pad row shows its bay pin's abilities, because the bay decides what a pad can do:

- Digital bay `P1`/`P2` have the open-drain switch path (`BaySpec.od_pins`), which is also the way
  onto the open-drain lanes, so **I2C should land on `P1`/`P2`**: a 2U tile takes 2 I2C buses this
  way, a 3U tile 3. (The FPGA's half-duplex mode may carry I2C inside a module; the planner treats
  that as a fallback until bench tests confirm it.)
- Digital bay `P6`-`P8` are the bridge pins into the analog fabric, so **ADC inputs must land on
  `P6`-`P8`**: 6 analog pads on 2U, 9 on 3U.
- Every pad reaches the FPGA, so PWM, SPI, UART and GPIO can go anywhere.

A **Suggest** button runs the pin planner from section 4A on the design's nets (RP2040, ESP32 and
STM32 remap; AVR pins are fixed, so the planner only checks them). Errors block saving: the same MCU
pin on two pads, an ADC net on a non-bridge pad, more signals than pads; I2C off `P1`/`P2` is a
warning. Saving
registers the project tile, fills the **tile pin labels** from the assignment (PR 77: a project
tile's `PinDef.label`, e.g. `GP4 / SDA`), and exports the firmware pin table (`pins.h`, MicroPython
dict, Zephyr overlay).

**What 3U costs.** A 3U MCU tile takes all 3 digital bays of its module, which means:

- **No digital bay is left in that module.** All 24 of the module's FPGA ports belong to the MCU, so
  every digital peripheral sits in another module and reaches the MCU over the 2 open-drain lanes or
  the 16 analog global lanes, which the analog nets also need. That is fine for I2C and UART but too
  slow for fast SPI, and the logic analyser only sees the MCU's side.
- **On the 24-bay build** one 3U MCU uses a third of the board's 9 digital bays (6 left; a 2U MCU
  leaves 7). **On a single 8-bay module** a 3U MCU leaves no digital bay at all, so it is only usable
  on multi-module builds.
- **Twin work:** today only bay pairs exist (`span_2u_partner`). 3U needs a span group of three bays
  and tile pins 17-24 mapped to the third bay.

So 2U is the default size for the fallback tile, and 3U is offered only when the design needs 17-24 pins and the
board has more than one module.

### How the importer picks

In the PR 130 import flow, step 3 ("make tiles"), for each MCU in the design:

1. **Identify** the chip from its MPN (`core_chip`), and count the signal pins the design uses on it,
   leaving out power, `absorbed` pins (flash, crystal, USB) and debug pins (SWD, reset, boot), which
   go to the bench, not the matrix.
2. **Slot first:** if the board profile has a free MCU slot and a card for that chip (`EXACT`, or
   `CORE_SUBSTITUTE` with the user's confirmation), use the slot. It needs no pin assignment and frees
   the digital bays.
3. **Otherwise a tile:** up to 16 signal pins (with at most 2 I2C buses and 6 analog inputs) gives a
   2U generic tile, and up to 24 (3 I2C, 9 analog) a 3U tile on multi-module boards, with a warning
   that the module's digital zone is used up. The fallback then opens the pin-assignment table with the
   planner's suggestion filled in.
4. **Neither fits:** the MCU is marked `SKIPPED` with the reason ("needs an MCU slot or more than 24
   pins"), as PR 130 proposes for parts with no tile.

The user can override the choice in that step, for example to force a 2U tile on a board that has a
slot, to test the tile itself.

### Build order

1. **Twin and Studio for the slot (software, before hardware):** an MCU-slot entry per module in the
   board profiles (`M{m}`, 32 FPGA + 8 analog ports, count as a profile parameter), card part data
   for the first cards, slot pins in the pin-label editor, and the importer rule above.
2. **Fallback tile:** 16-pin 2U generic MCU tiles, the pin-assignment table and planner, and
   project-tile registration. This also covers Rev-1 bring-up before cards exist, and every design
   we have (KEY_N_DOCK's dock 12 pins, key 16).
3. **3U span groups** only if a design needs 17-24 pins without a slot, and after the 24-bay modular
   build is the Studio default (ADR-004 follow-up 6).
4. **Rev-1 hardware:** the slot header on the module's free edge, ECP5 `LFE5U-25F` caBGA-256 (decide
   #31 with it), a 6-layer module board, and the first adapter cards (Pico, Nano with 5 V shifting on
   the card, ESP32 DevKitC, ESP32-S3, Black Pill, XIAO, bare-chip). 5 V never crosses the slot.
5. **Schema:** fold the card and tile fields into the PR 130 proposal (`form`, `core_chip`,
   `module_pin`, `core_pin`, `absorbed`, alternate functions, the stored pin map).

**Decided (Roshan, 2026-12-14):** MCU slot is the primary path, as a side plug-in, one per module;
the generic MCU tile is the fallback; 32 digital lines on an ECP5 `LFE5U-25F` in caBGA-256 (boards
are PCBA-assembled, so hand-soldering is not a criterion); backplane on the power-zone edge and the
slot on the digital-zone edge; slot connector is a 2 × 32 right-angle 0.1" keyed box header. Nothing
is left open in this note; follow-ups go to #13 (module outline, slot header, 6-layer stack), #31
(FPGA), #11 (qualify the header with the backplane connector) and #14 (supervisor as debug probe).

## Sources

- Tessera: `virtual-bench/virtual_bench/spec.py` (bays, `RP2040_XIAO`), `virtual-bench/rtl/fpga_crossbar.v`,
  `scripts/adr004_board_build.py` (`fpga_sweep`), ADR-001 (FPGA IO lock), ADR-004 (modules, global lanes),
  ROADMAP 1.2-1.4, `docs/research/jumperless-lessons.md`, PR 130.
- KEY_N_DOCK `hardware/dev_board/fab/key_n_dock_dev.net` and `docs/pin_connections_netlist.md` (read-only).
- Lattice ECP5 family ([latticesemi.com/ECP5](https://www.latticesemi.com/ECP5));
  `LFE5U-25F-6TG144C`, 98 IO in 144-LQFP ([DigiKey](https://www.digikey.in/en/products/detail/lattice-semiconductor-corporation/LFE5U-25F-6TG144C/18135072));
  `LFE5U-25F-6BG256I`, 197 IO ([DigiKey](https://www.digikey.com/en/products/detail/lattice-semiconductor-corporation/LFE5U-25F-6BG256I/9553919)).
- JLCPCB: `LFE5U-25F-6BG256C` part page ([C1521614](https://jlcpcb.com/partdetail/Lattice-LFE5U_25F6BG256C/C1521614)),
  [BGA design guidelines](https://jlcpcb.com/help/article/bga-design-guidelines---pcb-layout-recommendations-for-bga-packages),
  [PCBA capabilities](https://jlcpcb.com/capabilities/pcb-assembly-capabilities).
- iCE40 LP/HX family datasheet ([PDF](https://cdn.sparkfun.com/assets/9/d/a/0/7/iCE40LPHXFamilyDataSheet.pdf));
  `iCE40HX8K-CT256`, 206 IO, 7,680 LUTs ([DigiKey](https://www.digikey.ca/en/products/detail/lattice-semiconductor-corporation/ICE40HX8K-CT256/3083585)).
- ESP32-S3-WROOM-1 datasheet ([Espressif](https://www.espressif.com/sites/default/files/documentation/esp32-s3-wroom-1_wroom-1u_datasheet_en.pdf)).
