# Changelog

All notable changes to Tessera are recorded here. The format follows
[Keep a Changelog 1.1](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/spec/v2.0.0.html). The version lives in the top-level
[`VERSION`](VERSION) file; `python scripts/bump_version.py` copies it everywhere else.

While Tessera is 0.x, the minor version is the roadmap phase (0.11.x = phase 0.11 in
[`docs/ROADMAP.md`](docs/ROADMAP.md)). Versions 0.1 to 0.11 below were development phases and were
never tagged or released; their dates are the day the phase's last PR merged. The first tagged
release has not been cut yet.

Every PR that changes what a user or contributor sees adds a line under **[Unreleased]**.

## [Unreleased]

### Added
- [`breadboard-check/`](breadboard-check/README.md): step 0 of the breadboard study, a bench test for an ordinary breadboard and a
  multimeter. A script predicts each point's DC voltage with a band that includes part tolerance and meter error, judges typed-in
  readings by the ADR-005 rule, and runs a 12-build blind test (8 sealed single faults, 4 healthy) against the meter alone. Four
  circuits with wiring lists. Not tried on a real breadboard yet.
- Study: [Studio on a breadboard](docs/research/jumperless-studio-study.md). What it would take to drive a Jumperless V5
  from Studio, what needs a real board, a board of our own, repo and licence options. Corrects several points in
  `jumperless-lessons.md`. No code changes.
- Investigation: repeating the Sub-CCT replay until the cut signals settle (waveform relaxation)
  ([write-up](docs/investigations/2026-12-waveform-relaxation/README.md), with its script). Not added to Studio, because
  Recombine already gives the settled result in one run. The write-up has the rules for chaining Sub-CCTs on the bench.
- **The daemon owns every verdict** ([ADR-005, "Who decides"](docs/ADR-005-verdict-uncertainty.md#who-decides)). A
  Δ audit or recombined run inside a project file comes back only when this Studio computed exactly that result for
  exactly that design; otherwise it is left out and Studio says so. The daemon keeps the fingerprints in
  `~/.tessera/results.ledger` (`TESSERA_RESULTS_LEDGER`). `PUT /api/design/workspace` returns `notices`. Results
  saved before this version, or on another computer, need Evaluate and Recombine once more. A fake-agent test
  sends forged verdicts to every endpoint that changes something.
- Power-bay switch study and decision ([note](docs/hardware/power-relay-study.md)): the 48 power-relay crosspoints per
  module shrink to 20 plus 2 sense switches while every repo circuit still routes, built from 60 V MOSFET pairs. It also
  records that the router can put a net on a bus tied to a live rail (the dual-fan preset's 5 V lands on the ground
  bus). Scripts: `power_relay_matrix.py`, `power_switch_node.py`.
- Router rip-up and reroute ([design note](docs/designs/rip-up-reroute/README.md)): when the first pass leaves a net
  without a lane although lanes of its class reach its pins, routed nets move to other lanes to make room. The pass
  is exact (it routes whenever any lane assignment exists, moving as few nets as it can) and otherwise names the nets
  that compete for too few lanes. It mainly fixes sticky re-routes on the module builds, where a net could keep a
  global lane it no longer needed. `RoutingResult.rerouted_nets` / `ripped_up_nets`; `AutoRouter(reroute=False)`
  for the first pass alone. No existing routing changes.
- `virtual_bench/lane_budget.py`: the global-lane budget of a module build (lanes, access, worst-case demand, the
  Clos comparison) and `scripts/reroute_report.py` for the before/after numbers. The 16 global analog lanes are
  strictly non-blocking up to 16 nets that need one; the dual-fan needs 8.
- **Verdict uncertainty and an INCONCLUSIVE verdict** ([ADR-005](docs/ADR-005-verdict-uncertainty.md)). Every
  scored row of the Δ audit by Sub-CCT and of Recombine now carries `Δ ± U`, the expanded uncertainty (k = 2) of
  its Δ, built from the cut (isolated-run error), the switch on-resistance range (CH446Q 45-80 Ω, ADG1414
  9.5-14 Ω), ngspice's RELTOL and any fast spike above 20 MHz. The bands stay 2 % / 10 %; the verdict uses them
  with a guard band of U: PASS only when `|Δ| + U ≤ 2 %`, FAIL only when `|Δ| − U > 10 %`, otherwise
  **INCONCLUSIVE** with the verdicts either side (shown as `PASS/WARN?`). The bare-band verdict is kept as
  `nominal_verdict`. Hover Δ for the budget; the design report states the rule and where U came from.
  Optional **Switch corners** (`corners: true` on `POST /api/design/evaluate`) runs every board deck again at
  the switches' typical and hot resistance and uses that range instead of the estimate.
  `scripts/uncertainty_report.py` checks the estimate against those corner runs on the golden circuits
  ([results](docs/testing/verdict-uncertainty-validation.md): of 325 rows, no confident verdict changes at a corner).
- Research note `docs/research/published-literature.md`: a ranked survey of papers, standards and technical
  reports Tessera can learn from (fabric routing and lane sizing, partitioning, waveform relaxation, measuring
  through switches, verdict uncertainty, sim-to-real, LLM agents on benches, tile ID records, contacts, safety
  analysis, shared testbeds), each with a takeaway tied to a component or open issue.
- Hardware checklist `docs/hardware/parts-to-lock.md`: every part or group that sets the module or
  backplane size, with its status (decided, direction, open), source and the dimension it drives,
  and an ordered list of what to lock next. The board outline is sized last, from these parts.
- Concept note `docs/concepts/rack-design-library.md`: a long-term idea for a server-rack "electronic
  design library" (sleds of seated circuits, buffered and digital links between sleds, leases and MCP),
  linked from a new "Future Ideas" section at the end of the roadmap. Not scheduled; the desk bench stays first.
- Staged design import (`docs/research/part-identity-in-eda.md` section 6). Importing a SPICE deck or
  KiCad netlist now only reads it (stage `read`): the Import window lists the parts (value,
  footprint, MPN, pins) and nets, and Simulate as-is works. **Netlist is correct**
  (`POST /api/design/confirm`) and **Make tiles** (`POST /api/design/tiles`) follow; placing,
  splitting, evaluating, recombining and project tiles refuse with `DESIGN_NOT_TILED` until tiles
  are made. Each step is one undo step; **Back to netlist** (`confirmed: false`) drops the tiles.
  `make_tiles: true` on `/api/design/import` does all three at once for scripts. Designs carry
  `stage` and a `netlist` view; projects saved before this open as tiled.
- Part class **Skipped**: a part with no tile in the library is warned about and left off the board
  (no bay), and stays in simulation as its model. **Blank tile** (a reserved bay) is now a per-part
  choice: the Import window offers **Reserve blank tile**, and **Use \<tile\>** for a module
  substitute such as the XIAO RP2040 for a bare RP2040.
- KiCad fixture `virtual-bench/tests/fixtures/sensor_node.net` (bare RP2040, BME280, OPA172, QSPI
  flash) for the staged import.
- Research note on giving a design's MCU all its IO: an MCU slot as a plug-in on the side of each
  module (dev-board adapter cards, per-pin labels, ECP5 FPGA), a generic 2U/3U MCU tile with a
  pin-assignment step as the fallback, and how the importer picks (`docs/research/mcu-sub-board.md`).
- Research note `docs/research/part-identity-in-eda.md`: how KiCad, Altium, Eagle/Fusion, OrCAD CIS,
  Horizon, Octopart/Nexar, SnapEDA/Ultra Librarian, LCSC/JLCPCB and InvenTree store part identity,
  packages and pin maps, with a proposed `TileDef`/`TilePinMap` schema, tile matching order
  and a staged import flow (read, confirm, make tiles, Studio-ise). Follow-up to the bare-RP2040
  mismatch found in the KEY_N_DOCK trial.
- Tiles carry their part identity: `form` (chip, module, discrete, socket, stage), `part`
  (manufacturer, MPN, package, pin count, supplier SKUs), `core_chip` and `category`. The KiCad
  importer keeps each symbol's description, library part, fields (MPN, Manufacturer, LCSC...) and
  pin numbers and types. Imported parts show how they matched their tile (`match`: level and evidence).
- Ripple reproducers, seven more golden circuits (PWM filter ripple, chopped load, ESR-dominated buck,
  boost, op-amp slew, Schmitt trigger) and a stress-test layer for the twin: solver-option and
  ngspice-version sweeps, generated large designs, chains of Sub-CCTs, 38 malformed decks, cancel and
  limits. Findings RS-1 to RS-14 in `docs/audit/2026-12/ripple-stress.md`; fragile behaviour is
  recorded as strict xfails. Slow cases need `--run-slow`; the version matrix needs
  `TESSERA_NGSPICE_ALT`.
- Δ audit and recombine: a ripple band for PP and RMS rows. Pick full band (ngspice's own value),
  a scope's 20 MHz limit, ripple only (2 kHz to 20 MHz) or your own high-pass and low-pass
  corners, for all rows or per row. The band is applied to the full-resolution waveform of every
  run (whole, isolated, board); filtered rows show a ∿ mark and keep the full-band values in
  their tooltip. The band is saved with the design and sent as `band` on
  `/design/evaluate` and `/design/recombine`. New designs start at Scope 20 MHz.
- PP rows with a fast spike (full band more than 1.2 times the value below 20 MHz) carry a ⚡ flag
  with when and how wide the spike is: board decks have no trace inductance, so the simulation
  shows it and the real board decides. The flag does not change the verdict.
- PP and RMS rows leave out the zero-length rows ngspice (47 especially) writes at one instant at
  tight time steps; its own `.meas` counted their rejected trial values (54-67 mV on a 50 mV
  waveform). The row's tooltip keeps ngspice's value.
- Ground-truth note on the dual-fan 12 V ripple: hand calculation, convergence on ngspice 42 and
  47, what the board model adds, and recommendations for ripple rows
  (`docs/investigations/2026-12-12v-ripple-ground-truth.md`, with a script that reproduces it).
- Investigation note: the dual-fan S2 12 V ripple re-run in Xyce 7.10 as an independent SPICE engine, with
  the ngspice-to-Xyce deck translator and band-limited ripple script used
  (`docs/investigations/2026-12-s2-ripple-xyce/`).
- Simulate-as-is warns when a deck has a PULSE source with a pulse width of 0, names the sources
  and the ngspice version that ran, and says how to write the pulse so every version agrees.
- Research note on IO Dock (an RP2040 USB IO board) with lessons for the #14 board protocol,
  host SDK tests and agent tooling (`docs/research/io-dock-lessons.md`).
- One product version for every package (`VERSION`, `scripts/bump_version.py`, checked in CI).
  The Python twin, the Studio API (`/openapi.json`), the web UI and the desktop app all report
  `0.11.0`; before this they said `0.1.0`, `0.7.0`, `0.6.0` and `0.11.0`.
- Hash-pinned Python lock files (`requirements/dev.txt`, `requirements/build.txt`,
  regenerated with `scripts/lock_python.py`). CI and the desktop build install from them.
- CI runs the Python twin, daemon and frontend unit tests on Windows as well as Linux, against
  ngspice 47, the version the Windows desktop app bundles.
- Coverage reports (Python and frontend) in the CI job summary and as artifacts. No minimum is
  enforced yet.
- Dependabot for pip, npm, Cargo and GitHub Actions; `CONTRIBUTING.md`, `AGENTS.md` and this
  changelog.
- `LICENSE` (MIT for software and RTL, with CC BY 4.0 for docs and CERN-OHL-P-2.0 planned for
  Phase 1 hardware noted in `README.md`) and `SECURITY.md` (`OPS-16`, `OPS-17`).

### Changed
- A Δ audit that leaves out a Sub-CCT (not requested, or too big for the board) no longer passes the whole design:
  the overall verdict is INCONCLUSIVE, or worse if a Sub-CCT that did run is worse. `not_evaluated` names what is
  missing, in Studio and in the design report.
- **The twin models the trimmed power-bay matrix** ([study](docs/hardware/power-relay-study.md)) on every board profile:
  20 MOSFET power switches and 2 sense switches per module instead of 48 relays. `P1` reaches VIN, AUX0, AUX1, LOAD and
  VOUT; `P2` reaches the last four plus a direct link to the partner bay's `P1`; `P3` is wired to power ground; `P4`
  reads the partner bay's `P2`. The placer seats a converter beside its inductor. `POWER_RELAY` is now 25 mΩ, 133 pF and
  3 A continuous (5 A in short peaks) instead of 15 mΩ, 5 pF and 5 A, so ERC refuses a power net above 3 A.
  `POWER_SENSE` is new. Board runs also check the simulated current of the power switches.
- Routing failures say why: a net no lane can reach is reported as a placement problem (the Studio banner no
  longer says the fabric ran out of lanes for it), and lane exhaustion is reported only after the rip-up pass.
- Parts with no tile (bare ICs, discrete semiconductors, odd inductors) default to Skipped instead
  of Blank tile, so they no longer take a bay. The dual-fan reference keeps its two-Sub-CCT split by
  reserving blank tiles for its LDOs, fan drivers and level shifter; without them it fits one
  24-bay board. Golden finding G-9 (a one-transistor stage did not fit Rev-1) is closed by this.
- CI is tiered to fit the Actions budget (`docs/testing/ci.md`). Every non-draft PR runs one
  quick Linux job (Python 3.12, only the Python or web parts the change touches, nothing for
  docs-only changes). The full matrix (Python 3.10 and 3.12, FPGA PnR, Windows, desktop
  installers) runs weekly when `main` changed, on `v*` tags, by hand, or on a PR labelled
  `full-ci`; merges to `main` no longer start runs. Every job has a tight timeout, workflows are
  linted with actionlint, and Dependabot version updates are monthly. About 95 % fewer minutes.
- User guide: all 24 screenshots retaken on `main` with ngspice 47; text updated for the audit
  fixes (E-STOP latch, switch ratings, FAIL instead of N/A, partly simulated rows), keyboard tile
  placement, plot units, the launcher's Ctrl+C and the chosen 24-bay build. Section 7 re-run after
  the S2 Δ audit fix: S2 fails on three INA ripple rows and `v12_pp` (+30 % on ngspice 47, −7 % on
  ngspice 42). README and roadmap status synced.
- ADR-004 is accepted: the 24-bay board is three Rev-1 modules on a backplane
  (`tessera-24-modular`). The one-A4-board option (`tessera-24-a4`) is parked as the fallback;
  its design note, script and profile stay. Studio's profile list now marks the flat
  `tessera-24` as a placeholder, the modular build as chosen and the A4 build as parked.
- GitHub Actions are pinned to commit SHAs, workflows default to a read-only token, runner
  images and the Rust toolchain are pinned, and the desktop build of a `main` commit is no
  longer cancelled by the next merge.
- Linux CI builds ngspice 47 from source (cached) instead of Ubuntu's ngspice 42.

### Fixed
- **Closing Studio switches the bench off first, every time.** Closing the desktop app, closing the terminal on Linux,
  or pressing Ctrl+C twice during a simulation used to end the daemon without powering down. It did not matter with the
  simulator, but a real board would have stayed live. The daemon now starts through `studio/backend/serve.py`: bench off,
  then connections, then exit, also when a request is still running or stuck. A running ngspice is stopped too.
- **A lost link shows `STATE UNKNOWN`** instead of the last state (part of audit X-04). A banner says what was seen last, the rail
  readings disappear and Energize is refused until the daemon answers again.
- Simulated numbers no longer look like measurements: rail readings say `SIM` (or `MEAS`, once a board can be read) from the
  new `telemetry.<bay>.source`, the Δ audit's Live column is now Measured and stays empty whatever the backend is called, and
  the "Run Live" instrument buttons lost the "Live".
- Recombine kept only one Sub-CCT's copy of an ESR or DCR resistor on a net that several Sub-CCTs share, so the
  dual-fan's 12 V inductor ran without its 25 mΩ and the 5 V analog filter capacitor without its 0.2 Ω. Each now stays
  with its part. On the dual-fan's recombined board only the small ripple rows move by more than half a point.
- The Δ audit of the dual-fan demo's S1 runs again. Both its runs stopped with "Timestep too small" at 31.28 ms:
  past 31.25 ms ngspice could queue one corner of a replayed waveform twice, a rounding error apart, and then try to
  step between the two. Sub-CCT decks that replay waveforms now set `MINBREAK` from the length of the run (a design's
  own `MINBREAK` is kept). S2 and the golden circuits keep their results
  ([write-up](docs/investigations/2026-12-dual-fan-s1-breakpoints.md)).
- Opening a project checks its Sub-CCT split again instead of believing the saved "fits", routing and ERC results.
- The project-tile check before power computes the gain and its limits itself. A record in a project file could bring
  its own gain and tolerance, so a tile built with the wrong part could energize.
- Going back to the netlist check no longer lets a seated project tile through unchecked; energize is refused with
  `PROJECT_TILE_UNCHECKED`.
- A split that changes while Evaluate or Recombine runs no longer gets the old split's result.
- A design name with line breaks can no longer add lines of its own to the design report or the log.
- The router no longer puts an ordinary net on a power bus that is tied to a live rail. In the dual-fan preset the 5 V
  output sat on the ground bus and a switch node on the 24 V input bus, and ERC said nothing. ERC now has
  `LIVE_RAIL_SHORT` and `GROUND_TIED_PIN` errors for this.
- A bare chip is no longer put on a module tile that carries the same chip: the tile matcher used
  a substring of the part's value, so KEY_N_DOCK's bare RP2040 landed on the XIAO RP2040 tile with
  IOVDD (3.3 V) wired to SCK. Matching is now by supplier SKU, manufacturer + MPN and whole MPN
  identifiers; a bare chip only gets a "module can stand in" note and stays a blank tile until you
  set it to Tile. Pin assignment strips `NAME_<number>` pin-name suffixes, uses package pin tables,
  and never gives a supply, ground or not-connected pin a GPIO. The XIAO RP2040 SDA/SCL aliases
  pointed at GPIO4/GPIO5 (D4/D5 are GPIO6/GPIO7) and are fixed.
- **Security:** an imported SPICE deck could run a program, read a file that was not uploaded, or write one, in ways
  the deck sandbox did not look for: `*#` comment lines (ngspice runs them as commands), models that start programs,
  other spellings of `.include` and of a model's file parameters, and `.options measoutfile`. All are refused now;
  `*#` lines stay as plain comments. Decks that continue a line with a trailing `\\` need `+` instead. Update before
  opening decks from someone else.
- Simulate as-is no longer comes back empty on decks built from KiCad netlists: nets named
  `unconnected-(D2-Pad4)` are left out of the default plotted signals (ngspice could not parse them
  in the output block).
- The dual-fan Δ audit no longer depends on the ngspice version. S2's 12 V ripple read -7 % on
  ngspice 42 and +30 % on ngspice 47 because ngspice 46 changed what a PULSE source with a pulse
  width of 0 means (before: hold to the end of the run, no breakpoints; now: zero width). The demo
  deck's sawtooth ramps and the fixtures with the same idiom now give an explicit width, so every
  version from 42 to 47 resolves the fan turn-on edge. Root cause, proof and recommendations:
  `docs/investigations/2026-12-ngspice-pulse-zero-width.md`.
- Plot axes show units on every tick (`400 ns`, `1.2 µs`, `10 kHz`) with one SI prefix per linear
  axis, so a nanosecond axis no longer reads `1.2k` and a frequency axis no longer reads `1k`.
  Each SI axis has a unit picker (Auto, or up to two bigger prefixes: kHz → MHz, GHz; never smaller).
- Ctrl+C in the launcher no longer hangs on "Waiting for connections to close" while a browser
  tab is open (Windows). The daemon closes open connections after 3 s, the launcher polls instead of
  blocking, and a second Ctrl+C forces it to stop. The desktop daemon uses the same 3 s limit.
- Δ audit marks on the shared timeline no longer draw on top of each other: marks that would
  overlap become one label with a count (`▲ Δ audit ×3`), and labels stay inside the timeline.
- Simulation false-PASS holes from the 2026-12 audit (`docs/audit/2026-12/sim-fixes.md`): a `.meas`
  with no value on the board or in the whole design now FAILs with ngspice's reason; decks that
  measure in both `.ac` and `.tran` get every measurement; `4k7`-style values mean 4.7 k in the
  import, build sheet and simulation; recombine keeps `i(L1)` measurements; a source the board has
  no AWG for, and blank parts, are reported as partly simulated.
- CH446Q switch rating is the datasheet 15 mA (was 25 mA), with a 10 mA design warning and a 100 mA
  per-chip check; ERC refuses low-ohm power loads on signal switches, and board runs report and
  fail on simulated switch overcurrent.
- The "routing incomplete" banner names a missing HV tap instead of blaming lane exhaustion.
- Filter caps, pull-downs and divider bottoms that the placer put on the RC banks now go on a PT-G4
  in a spare analog bay and return on its GND pad. On the RC banks they shared one `GND_RETURN`
  lane, so the dual-fan S2 imon filter cap stepped `temp_out` by 0.5 mV. With no spare bay they stay
  on the RC banks, so what fits does not change.
- Δ audit by Sub-CCT runs large Sub-CCTs again (the dual-fan S2 did not). Board decks measure
  switch currents through B-source probe nodes instead of `par()`, which ngspice stops at after
  100 calls per deck; Sub-CCT, whole-design and recombined decks that Tessera writes are no longer
  held to the 2 MB upload limit; an uploaded deck with more than 100 `par()` calls is refused with
  a hint instead of crashing ngspice. A Sub-CCT run that does not finish is now a FAIL row
  ("Board run" / "Isolated run"), and the card no longer says "Every metric within 2 %" unless the
  Sub-CCT passed.
- Δ audit keeps a design's stray coupling capacitors coupling. A parasitic such as the dual-fan
  `CPAR` (fan 2's switch node onto the thermocouple lead) went to both Sub-CCTs with its far end
  floating, so S2 had no PWM coupling (isolated `temp_amp_pp_s4` 1.3 µV against 169 µV in the whole
  design). The far end is now replayed from the whole run through a sim-only `coupling` port (no
  instrument tap, no SIM-ONLY warning, no partition cost; isolated 175 µV); recombine keeps one copy
  of the capacitor and counts no cable for it. Studio lists these ports as "coupling, sim-only replay".
- `pytest --run-slow` no longer fails on the `opamp_slew` rise time on tessera-24: the test was still marked as a known
  gap (RS-6) although the board now reads within its limit there. The mark stays on the other three boards.

## [0.11.0] - 2026-12-12 (phase, not tagged)

### Added
- Passive tiles `PT-Q4`/`PT-S4`/`PT-G4`, universal op-amp tiles, the loop-local rule and project
  tiles with a build sheet and a check before ENERGIZE ([ADR-003](docs/ADR-003-passive-tiles.md); #62, #64, #71).
- Live progress and **Cancel** for simulate as-is, evaluate and recombine (#74).
- Editable number fields, y-axis ticks and units on every plot, `--slow-sim` (#76).
- Rename tile pins for display, per design or on a registered project tile (#77).
- Desktop app: Tauri shell, PyInstaller-frozen daemon, ngspice 47 bundled on Windows; Windows
  (NSIS) and Linux (deb, AppImage) installers built and smoke-tested in CI (#78).
- Undo / redo for board and design edits, kept in the daemon (#84).
- Structured, actionable errors with show-on-board, a popup for blocked actions, and right-click
  menus for bays, pins, nets and the board (#86).
- Fabric rules: `FORCE_SENSE_SHARED` ERC, parallel path stacking, sticky re-routes and per-board
  calibration (#88).
- 24-bay builds: module-style fabric with backplane profile `tessera-24-modular` (#79) and the
  one-board A4 profile `tessera-24-a4` (#81, #85); [ADR-004](docs/ADR-004-24-bay-board-build.md)
  re-run with 16 global analog lanes (#89).
- Frontend tests: Vitest + Testing Library against a fake daemon with captured fixtures (#73).
- Research notes on Jumperless and similar projects (#82, #87).

### Fixed
- Dual-fan S2 ripple on the board: both ripples were simulation-model artifacts (#75).
- Dual-fan INA reference offset: dividers are fed from the bay `VPOS` pad (#80).

### Changed
- Roadmap, README, ADRs, user guide and demo video brought up to date with `main` (#72, #90).

## [0.10.0] - 2026-12-10 (phase, not tagged)

### Added
- Design import pipeline ([ADR-002](docs/ADR-002-design-import-subcct-pipeline.md), #49):
  simulate an imported SPICE deck as-is (#56), design IR with pin maps and auto-wired nets (#57),
  automatic Sub-CCT partitioning (#58), load Sub-CCTs on the board with per-Sub-CCT decks (#59),
  boundary replay and per-Sub-CCT Δ audit (#60), recombine with a live macro sheet and design
  report (#61).
- Board profiles, with 24 bays (9 digital, 9 analog, 6 power) as the Studio default and Rev-1
  as the proof profile (#50).
- Dual-fan reference design: SPICE deck, 24-bay preset and Δ-audit notes (#52).
- CV/CC bench supply with soft start and expected-transient rules (#53).
- One-command launcher, `tessera-studio.sh` / `tessera-studio.bat` (#54).
- Studio user guide and demo video (#63).

### Fixed
- Dual-fan deck tests use `ngspice_con` on Windows (#55).

### Changed
- README, roadmap, ADRs and Studio docs synced with `main` (#51).

## [0.9.0] - 2026-12-09 (phase, not tagged)

### Added
- Studio workflow redesign: safety header with a global E-STOP hotkey and locked safety colours
  (#37), floorplan routing overlay and HV_ABUS fix flow (#38), Sub-CCT schematic and
  partitioning (#39), macro sheet, Δ audit dock, project files and import wizard (#40, #41).

### Fixed
- `mixed_signal_buck` preset uses the `INA219_CSA` tile (#42).

## [0.8.0] - 2026-12-09 (phase, not tagged)

### Added
- Instrument front-panel look for Studio: `panel-*` / `signal-*` design tokens, bezel, readout,
  softkey and lamp styles, Barlow Semi Condensed and JetBrains Mono (#32).

## [0.7.0] - 2026-12-09 (phase, not tagged)

### Added
- Hybrid analog matrix: CH446Q limited to ±6 V plus two ±15 V `HV_ABUS` lanes on ADG1414
  switches, auto-promoted by the router (#30).
- iCE40HX4K-TQ144 place-and-route and `icetime` timing gate in CI (#30).

### Security
- Daemon accepts only local Studio origins and localhost `Host` headers, blocks cross-site
  requests and WebSockets, and supports an optional `TESSERA_API_TOKEN` (#30).

## [0.6.0] - 2026-12-07 (phase, not tagged)

### Added
- `BenchBackend` FastAPI/WebSocket daemon and the first Tessera Studio GUI (#28).

## [0.5.0] - 2026-12-07 (phase, not tagged)

### Added
- Rev-1 8-bay spec freeze and route-to-SPICE parasitic back-annotation (#25).

## [0.4.0] - 2026-12-07 (phase, not tagged)

### Added
- Synthesizable 24-pin FPGA soft crossbar RTL with SPI clock-domain crossing, a 1024-sample
  BRAM logic analyzer and Yosys synthesis in CI (#27).

## [0.3.0] - 2026-12-07 (phase, not tagged)

### Added
- ngspice parasitics lab, 2-port co-simulation and adaptive fuzzer (#26).

## [0.2.0] - 2026-12-06 (phase, not tagged)

### Added
- Deterministic pre-energize ERC gate and bench interlocks (#24).

## [0.1.0] - 2026-12-06 (phase, not tagged)

### Added
- Rev-1 8-bay board spec with dedicated power pads, tile schema, hardened router and Monte Carlo
  bus sizing (#24).
