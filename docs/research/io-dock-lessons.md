# What Tessera can learn from IO Dock (QinmoTech/IO-Docking)

Status: research note, 2026-12-13. Read-only review of the public repository at commit `863ac86`
(2026-12-12); no code, firmware or design files were copied. Companion to
[jumperless-lessons.md](jumperless-lessons.md) (PR 82) and [similar-projects.md](similar-projects.md) (PR 87).

**In one line:** despite the name, IO Dock is not a docking or tile interface. "Docking" is a translation of
扩展坞 (a USB dock / breakout). It is a small RP2040 USB-C board that exposes the MCU's own peripherals
(6 GPIO, 4 PWM, 2 UART, I2C, SPI, 3 ADC) to a PC through one fixed firmware, a documented serial protocol, a
Web Serial console, Python and C++ SDKs, and an AI-agent skill. Its value to Tessera is almost entirely in
**firmware protocol, host SDK and agent/UX patterns**, which map onto #14 (framed USB protocol for
`BenchBackend`), #16 (instrument drivers) and #18 (MCP server). It has nothing to say about magnetic tiles,
connectors, switching fabrics or power safety.

## 1. IO Dock in one page

| Area | IO Dock | Tessera today |
|---|---|---|
| What it is | RP2040 breakout; PC drives its GPIO/PWM/UART/I2C/SPI/ADC directly | Switch-matrix board of swappable tiles; RP2040 is only the supervisor behind the Studio daemon |
| Hardware | One small board, 3.3 V IO straight from the RP2040, an LED on every signal (activity/level), USB-C. No schematic or PCB published | Rev-1 baseboard (#13), CH446Q/ADG1414/CB3Q/relays, eFuses, INA219 per bay |
| Firmware | Closed: only `.uf2` binaries in `firmware/`. Fixed function, capabilities reported by `INFO` (`io=6 pwm=4 ...`); custom builds expose more channels and the SDK adapts | #14 not started; plan says "framed USB serial / RPC command protocol for BenchBackend" |
| Protocol | Two encodings of one command set. Text lines (`OK/ERR/EVT/DATA/DATA_END` prefixes, 12 named error codes, 512 B lines) by default; `BIN ENTER` switches to binary frames (SOF, type, op, flags, u16 len, **u16 request id echoed in the reply**, CRC16). 30 s idle drops back to text | Studio daemon speaks HTTP/WebSocket to the web app; nothing defined yet between daemon and board |
| Events and streams | Async `EVT` (edge, UART RX, ADC threshold, sequence done/error) and `DATA` streams share the link; overruns are reported as events with a lost-sample lower bound, never silent | Telemetry and fault reporting from the board are still to be designed (#14, #15, #17) |
| On-board sequencer | `SEQ DEF/RUN/STOP`: timed IO/PWM/UART/ADC steps run on core 1, so timing does not depend on USB latency | Energize/de-energize ordering lives in the daemon today |
| Time sync | `SYNC <host_us>` stores a host offset; `TIME` reads it; a separate page emits PPS + GPRMC for camera/lidar sync | No board timestamps yet |
| Host SDKs | Python and C++; one reader thread splits responses from events; after a timeout the SDK refuses further commands so a late reply cannot be matched to the next request. C++ has a 25-scenario offline test suite on a mock serial port | Daemon has pytest with `SimulatedBackend`; no hardware transport yet |
| UI | Single-file Web Serial console (Chrome/Edge, no install), hosted on GitHub Pages | Studio (React + daemon), desktop app (Tauri) |
| Device knowledge | I2C "workbench": the page has no chip knowledge; an AI writes a JSON-like device definition from the datasheet (fields, bit ranges, scaling, init and commands), the page validates it field by field, merges adjacent register reads, and writes bit fields by read-modify-write | Tile JSON, pin aliases, project-tile records (ADR-003) |
| Agents | A `SKILL.md` + CLI (`iodock io write 1 high`) so an agent never builds raw serial strings; skill says "check `info` first, report `ERR` text verbatim" | MCP server planned (#18); Jumperless note 2.5 covers read-only vs mutating tools |
| Licence | **No LICENSE file.** Default copyright applies: all rights reserved. Firmware is binary only | Tessera's own licence still open (audit) |

## 2. Copy these

### 2.1 Put a request id in every frame and treat a timeout as a desync (#14)
IO Dock's own design notes record the bug that teaches this: the text protocol has no transaction id, the
web page polled with identical commands, and one late reply was matched to the next request. The data looked
fine but was shifted by one frame. Their fixes: the binary protocol echoes a 16-bit `SEQ` in every reply, the
SDKs run one reader thread, and after any timeout the SDK refuses to send until it resyncs.
For Tessera a shifted reply is a safety problem, not a plotting glitch: a crosspoint or relay ack matched to
the wrong command means the daemon's view of what is closed is wrong.
**Action:** the #14 protocol carries a request id and CRC on every frame; replies echo id + opcode; the
daemon keeps one reader task; on timeout or CRC failure the `HardwareBackend` drops to a "desynced" state
that blocks energize and forces a full state readback before any further switching.

### 2.2 One command set, two encodings, plus a capability report (#14, #83)
A human-readable text mode (`PING`, `INFO`, `HELP`, `OK/ERR/EVT/DATA` prefixes, a fixed error-code table)
makes bring-up with any serial terminal easy, and a binary mode with the same opcodes carries bulk data.
`INFO` reports channel counts, and the SDK and skill size themselves from it instead of hard-coding them.
**Action:** define the #14 protocol as one opcode table with a text front end for bring-up and a framed
binary front end for the daemon. Add an `INFO`/`PROFILE` reply carrying board revision, serial, module slot,
bay count and lane counts, so the daemon can check the connected hardware against the selected board profile
(`tessera-24-modular`, `tessera-24-a4`). This keeps the "bay count is a profile parameter" rule true end to
end, and for ADR-004 option B each module's RP2040 answers its own `INFO` on the backplane bus.

### 2.3 Never drop data silently (#14, #15, #17)
Every overflow is an event: `EVT ADC_OVERRUN ch N` with "at least N lost", `EVT TX_OVERRUN`,
`EVT SEQ_ERROR name E_xxx`, and `DATA_END` carries the real sample count.
**Action:** INA219 telemetry, fault latches and self-test streams in #14 report sample counts and overrun
events; Studio shows a gap in a telemetry plot instead of joining across it, and a lost fault event while
energized is itself a fault.

### 2.4 Run timing-critical steps on the board, not over USB (#14, #17)
The `SEQ` engine runs timed steps on the RP2040's second core, so a 50 ms gap is 50 ms regardless of USB
jitter, and it reports `SEQ_DONE` or `SEQ_ERROR` (with the failing step) when finished.
**Action:** energize and de-energize ordering (rails, eFuse enable, crosspoint close, bleed and verify 0 V)
should be a fixed, firmware-side sequence that the daemon triggers and monitors, not a string of USB
commands. The daemon still owns the decision; the board owns the timing. Abort on any step error and report
which step failed.

### 2.5 Board timestamps with a host offset (#15, #16)
`SYNC <host_us>` / `TIME` give every event a board time that maps to host time.
**Action:** stamp telemetry and fault events with a board microsecond counter and keep a host offset, so the
twin, bench instruments (#16) and the fault log line up on one timeline (the 0.9 shared instrument timeline
already expects this).

### 2.6 Mock-transport tests for the hardware link (#14, #15)
The C++ SDK's offline suite feeds a fake serial port split reads, CRLF, short writes, events interleaved
with replies, multi-line replies missing `END`, late replies after a timeout, newline injection and
callback re-entry, and it caught real bugs before hardware (one more, DTR handling on Windows, only showed on
hardware).
**Action:** when `HardwareBackend` lands, add a fake-board transport to the daemon tests with the same
fault list, alongside the existing `SimulatedBackend` tests, and keep a Windows hardware check on the manual
checklist for DTR/RTS and reconnect after board reset.

### 2.7 AI-written, validated definitions instead of per-part UI (#12, ADR-003, Studio)
The I2C workbench deliberately keeps chip knowledge out of the page. An AI writes a structured definition
from the datasheet; the page validates it and names the exact field that is wrong ("field 4: `type:'bits'`
needs `bit` and `bits`"); writes to bit fields always read-modify-write; and the page shows the read plan
it derived ("7 values → 1 I2C read at 0x3B+14").
**Action:** treat tile JSON and project-tile records the same way: a published schema an agent can fill from
a datasheet, a validator that points at the failing field, and a Studio preview of what the tile will do
(pins, rails, which lanes it will need) before it is accepted. For instrument-side I2C/SPI reads of tiles
(AT21CS01 IDs, sensors on test tiles), only ever read-modify-write.

### 2.8 Skill + CLI wrapper for agents (#18)
The agent never builds protocol strings; it calls a CLI whose commands mirror the protocol, is told to read
capabilities first, and to return error text verbatim.
**Action:** ship a `tessera` CLI next to the MCP server that wraps the daemon API (not the serial port), so
scripts, CI and agents share one path through the daemon's interlocks.

## 3. Avoid these

- **Restoring outputs at power-up.** `config save` writes IO/PWM state to flash and reapplies it on boot. For
  Tessera, power-up must always be all switches open, rails off, until the daemon re-arms. Persist
  calibration and identity only (Jumperless note 2.3), never switch state.
- **Auto-retry with side effects.** The skill's `io write` silently reconfigures the pin and retries on
  failure. Tessera's agent tools must not retry a mutating command on their own; a failure goes back to the
  caller with the error.
- **A browser talking straight to hardware.** Web Serial is convenient, but it bypasses any interlock that is
  not in firmware. Studio's design (browser → daemon → board) is right; keep the board's serial port owned by
  the daemon only. A read-only telemetry view is fine.
- **Arbitrary code in definitions.** The workbench evaluates `calc` snippets with `new Function` and accepts
  the risk because the user pasted them. Tessera tile/project definitions should stay declarative data.
- **Shipping firmware without source or a licence.** It blocks reuse and review, and users cannot audit a
  safety path they cannot read. Publish #14 firmware source under the licence chosen for Tessera.

## 4. Where Tessera is already ahead

- **Safety.** IO Dock has no stated protection on its 3.3 V pins, no current limits and no interlocks; it is a
  breakout. Tessera has ERC-gated energize, E-STOP latch, eFuses and zone limits.
- **Twin.** Nothing is simulated in IO Dock; Tessera routes, back-annotates and simulates before power.
- **Scope.** IO Dock is one MCU's peripherals; Tessera reconfigures the circuit itself.

## 5. Should anything change in current plans?

- **24-bay board, ADR-004, Rev-1 modules:** no change. IO Dock has no switching, connector or mechanical
  content. The only touch point is §2.2: each Rev-1 module's RP2040 should answer an `INFO`/`PROFILE` query
  with slot and lane counts, which fits the backplane control bus already in ADR-004 option B.
- **#14 firmware:** worth folding §2.1-2.5 and the "never restore switch state at boot" rule into its
  protocol deliverable before work starts.
- **#16:** IO Dock itself is not a good instrument candidate (closed firmware, no licence, 3.3 V only, no
  protection). An open RP2040-based board would fill the same "cheap protocol probe" role if one is needed.

## 6. Suggested follow-ups (not filed)

| Item | Where |
|---|---|
| Request id + CRC on every frame; timeout or CRC error = desynced, blocks energize, forces state readback | #14, `HardwareBackend` |
| One opcode table with text (bring-up) and binary (daemon) front ends; fixed error-code table | #14 |
| `INFO`/`PROFILE` reply (revision, serial, slot, bays, lanes) checked against the selected board profile | #14, #83, board profiles |
| Overrun and lost-event reporting; lost fault event while energized = fault | #14, #15, #17 |
| Firmware-side energize/de-energize sequence with per-step error reporting | #14, #17 |
| Board microsecond timestamps + host offset on all telemetry | #14, #15, #16 |
| Fake-board transport tests for the daemon; Windows DTR/RTS + reconnect on the manual checklist | #14, #15, studio-backend |
| Tile/project-tile schema for agent-written definitions; validator names the failing field | #12, ADR-003, Studio |
| `tessera` CLI over the daemon API for scripts and agents | #18 |
| Power-up state is always safe; persist calibration and identity only | #14, #17 |

## Sources

- Repository: https://github.com/QinmoTech/IO-Docking (README, `Doc/Host_Protocol.md`, `Doc/RP2040_IO.md`,
  `Doc/I2C_Workbench_Design.md`, `sdk/python`, `sdk/cpp` incl. `VALIDATION.md`, `skills/iodock/SKILL.md`,
  `web/index.html`), read at commit `863ac86`.
- Web console: https://qinmotech.github.io/IO-Docking/
