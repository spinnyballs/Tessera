# Fitting a design's MCU with all its IO: 2U tile, bigger tile, or an MCU slot

**Question (Roshan, 2026-12-14):** a bare RP2040 has 30 GPIO. Using them all on a tile looks like it
needs a 4U tile. Would an MCU sub-board off the bay matrix free up space and give better routing and
IO capacity? Follow-ups: could the same slot give full IO on common chips (STM32, ESP32, Arduino-class
AVR), and could it take off-the-shelf dev boards with their headers wired into the fabric?

**Short answer:** yes, an MCU slot is the right long-term answer, and 3U/4U MCU tiles are not.
But the slot's first win is freeing bays and giving the bench a programming port, not raw IO: the
real designs we have use 7 to 16 GPIO, which a 2U tile can already carry once it uses both of its
bays. The slot needs a bigger FPGA, which issue #31 already forces. Recommendation in
[section 7](#7-recommendation).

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

Not recommended. 4U doesn't fit a module (section 3). 3U gives 24 pins but uses the module's whole
digital zone, and peripherals must then cross modules on the analog/OD global lanes.

### C. MCU slot (sub-board) per module, wired to the FPGA

A connector on each module, outside the bay grid, that takes an **MCU card**. Proposed contents:

| Group | Lines | Goes to |
|---|---|---|
| Digital IO | 32 (see FPGA below) | The module FPGA, as extra crossbar ports, through the same `100 Ω` series protection as bay pins |
| Analog IO | 8 | The module's CH446Q fabric as 8 more ports (+1 CH446Q per module, `8 × 16 = 128` crosspoints). The card puts the MCU's ADC pins here. These lines can also carry slow digital signals (I2C, UART, a few MHz), as the global lanes already do. |
| Programming | 6: USB D+/D-, SWDIO, SWCLK, RESET, BOOT | The supervisor RP2040 and the bench USB hub, never the matrix. Flashing and debugging become bench actions (UF2, SWD, DFU). |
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
- **USB passthrough** so the bench flashes the dev board the way the user would (UF2 drag, avrdude,
  esptool, ST-LINK).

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

This builds on the part-identity proposal in PR 130 (`docs/research/part-identity-in-eda.md`, not
merged yet):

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

## 7. Recommendation

1. **Now, software only:** let 2U MCU tiles expose 16 signals (8 per bay) in the twin, and add a
   Studio pin-planning step for RP2040, ESP32 and STM32 (from ST's pin data). That covers every
   design we have, including KEY_N_DOCK's dock (12) and key (16).
2. **Don't build 3U/4U MCU tiles.** 4U can't fit a module, and 3U eats the module's whole digital zone.
3. **For Rev-1 hardware, add an optional MCU slot per module** (32 digital + 8 analog + programming +
   power + ID). It frees 2 digital bays per MCU, gives full IO on the common dev boards and bare
   chips, and lets the bench flash and debug the design's firmware.
4. **Decide #31 with the slot in mind:** ECP5 `LFE5U-25F` in caBGA-256 with a 32-line slot (Roshan's
   direction). It also fixes today's HX4K overflow. Plan for a 6-layer module board.
5. **Adapter cards first for Pico, Nano (5 V shifted), ESP32 DevKitC, ESP32-S3, Black Pill and XIAO**,
   plus a bare-chip card. 5 V never crosses the slot connector.
6. **Schema:** fold the card fields into the PR 130 proposal (`form`, `core_chip`, `module_pin`,
   `core_pin`, `absorbed`, alternate functions).

Open questions for Roshan: whether every module gets a slot or only module 0, and the connector
(about 50 signal + power pins: 2×30 0.1" headers take common jumper cables and adapter cards; a
fine-pitch mezzanine is smaller but needs a tighter mechanical fit for tile swaps in Phase 3).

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
