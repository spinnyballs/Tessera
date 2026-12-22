# Tessera Studio (Control OS Foundation)

> Looking for how to *use* Studio rather than how it is built? See the [Studio user guide](../docs/USER_GUIDE.md).

Interactive Phase 0 simulation workbench built on top of a pluggable Python **`BenchBackend`** (`FastAPI + WebSockets`) and a **`React + TypeScript + Vite + Tailwind`** single-page application designed to evolve directly into **Tessera OS** across Phases 1–3 with zero rewrite.

## Architecture

- **`studio/backend/`** — Pluggable `BenchBackend` abstract interface (`base.py`), shared Pydantic v2 schemas (`schemas.py`), WebSocket hub (`ws_hub.py`), FastAPI server (`app.py`), and Phase 0 `SimulatedBackend` (`simulated.py`) wrapping `VirtualBench`, `AutoRouter`, `ERC`, P0.5 SPICE back-annotation, and non-blocking `asyncio.to_thread()` execution of live `ngspice` and `iverilog`.
- **`studio/web/`** — `React 19 + TypeScript + Vite 6 + Tailwind 4` workbench in an instrument-front-panel look (P0.8, PR #32: `panel-*` neutrals, `signal-*` accent, Barlow Semi Condensed + JetBrains Mono). The P0.9 workflow redesign (PRs #37–#41) gives:
  - **Safety header:** E-STOP first and always enabled, 5-state status pill (`DE-ENERGIZED`, `ERC BLOCKED`, `ENERGIZED — RAILS LIVE`, `E-STOP LATCHED`, and `STATE UNKNOWN` while the link to the daemon is down), backend mode, link and sim-job status. `Shift+Esc` latches E-STOP from anywhere (capture-phase listener, so focused inputs and floating windows can't swallow it).
  - **Undo / redo:** Undo, Redo and a history list next to Open. `Ctrl+Z` undoes, `Ctrl+Y` / `Ctrl+Shift+Z` redo (`⌘` on macOS); inside a text field the field's own text undo wins. The history lives in the daemon (`studio/backend/history.py`), so every client sees the same steps and an undo passes the same interlocks as the edit it reverts: board edits can't be undone while energized (the button shows a lock and says why), pin renames and design-only edits can. Energize, de-energize, E-STOP and simulations are never history steps. Opening a project is one step.
  - **Locked colours:** safety tokens (`--color-safety-*`: E-STOP `#c4242b`, live `#34d399`, warn `#f5a524`, SOA `#e040fb`) are baked in with `@theme inline` and cannot be re-themed. Zone colours are themeable: digital = signal blue, **analog = violet**, power = rose. Analog is no longer amber, so a zone never reads as an ERC warning.
  - **Document tabs:** `1 System Macro Sheet` · `2 Sub-CCT Schematic` · `3 Floorplan`, plus Instruments, and a Place → Route → Check → Energize → Measure bring-up bar (Energize disabled with the reason; presets and Route all locked while energized or E-STOP latched).
  - **Floorplan:** bays drawn from the active **board profile** (24-bay `9D + 9A + 6P` by default, 8-bay Rev-1 selectable), drag-and-drop tiles, per-class routing overlay (`ABUS` ±6 V, `HV_ABUS` ±15 V, `BRIDGE`, `OD_BUS`, `FPGA_CROSSBAR`, `POWER_RELAY`) with R/C/L callouts, ERC markers on the offending net, rail/OCP inspector with the ABUS-over-±6 V warning and one-click move to `HV_ABUS`, rail readings marked `SIM` or `MEAS` by their source (`telemetry.<bay>.source`), hidden while the link is down.
  - **Sub-CCT Schematic:** pan/zoom view of the same board state (auto-laid-out; not a free-form editor), lasso → "Assign to Sub-CCT", boundary ports, zone budget per Sub-CCT from the profile, live V/mA/H-L badges, hot-switch lockout while energized.
  - **System Macro Sheet:** read-only Sub-CCT blocks with boundary-port badges (`AWG Replay`, `Scope → PWL`, `2-Port Load`) and the profile's tap budget.
  - **Instruments & Δ audit:** on-demand `ngspice` scope labs (Op-Amp Bode/step, I²C, PSRR replay, 2-port co-sim), adaptive fuzzer + SOA verifier, `iverilog` logic analyzer; dock two side by side or float one; shared event timeline; 3-curve Δ audit (ideal / matrix prediction / measured) with a pass-warn-fail scorecard.
  - **Projects & import:** open/save `*.tessera.json`; import wizard for `.cir`/`.sp`/`.subckt`, KiCad `.net` and `.csv`/`.tsv` reference waveforms, with unmapped parts queued for the custom tile editor.

### Known limits (as of PR #89)
- Sub-CCT assignments are stored in the browser (`localStorage`) until the project is saved to `*.tessera.json`.
- The Δ audit **Live** column stays empty in SIMULATED mode; it needs a HYBRID or HARDWARE backend.
- The System Macro Sheet is live for an imported, partitioned design (Sub-CCT blocks, boundary couplings, Δ and recombined verdicts); for hand-built benches it still shows the localStorage lasso plan.
- Sub-CCT decks you download or run by hand drive their boundary inputs with `DC 0` (or the supply voltage); the **Evaluate** run replays them from the whole design. Replay is open loop (each side of a loop across a cut is evaluated alone); **Recombine** closes the loops ([ADR-002](../docs/ADR-002-design-import-subcct-pipeline.md) §7–8).
- The default `tessera-24` profile's fabric and tap counts are placeholders (Rev-1 × 3 on one matrix). ADR-004 dropped that flat fabric and chose three modules on a backplane (`tessera-24-modular`, 16 global analog lanes); the one-A4-board build (`tessera-24-a4`) is parked but still selectable.
- The dual-fan INA's settled lowest reading is `+3.2 %` high on every board (reference pin one `65 Ω` hop from its buffer's lane; ADR-004 §4). Not fixed yet.
- Project tiles are checked at DC only (a wrong `Cf` is not caught). Simulate-as-is results are not saved with the project.
- Cancel has not been tried on Windows yet (#67).

## Quick Start

> Just want to run it? Install the desktop app instead: see [`desktop/README.md`](desktop/README.md). The steps below are for working from a checkout.

### One command
```bash
./tessera-studio.sh          # macOS / Linux, from the repo root
tessera-studio.bat           # Windows (or double-click it in Explorer)
```
Both wrappers find Python 3.10+ and run [`studio/launch.py`](launch.py), which:
- checks Node.js 20+ and ngspice (`NGSPICE_BIN`, `ngspice_con`, `ngspice`); a missing ngspice or iverilog only warns, because only the instruments need them,
- creates `.venv` at the repo root and installs `backend/requirements.txt` plus numpy, scipy and networkx (again only when those change),
- runs `npm ci` when `package-lock.json` changes and `npm run build` when `web/` sources are newer than `web/dist`,
- starts the daemon on `http://127.0.0.1:8000`, which serves the built UI on the same origin, so the locked CORS allowlist needs no change,
- opens the browser, and stops the daemon cleanly on Ctrl+C or when the terminal closes.

Options: `--port N` (adds that port to `TESSERA_ALLOWED_ORIGINS` unless you set it yourself), `--no-browser`, `--rebuild`, `--check` (set up only, don't start). `--slow-sim [SECONDS]` is a test aid: every ngspice run of a long job (simulate as-is, evaluate, recombine) waits SECONDS first (default 3, max 60; env `TESSERA_SIM_DELAY_S`), so you can try Cancel on a fast machine; the event log says when it is on. `TESSERA_BOARD_PROFILE` and the other daemon env vars pass straight through. If Studio is already running on the port, the launcher just opens the browser; if another program holds the port, it says so and exits. On Windows, cmd may ask "Terminate batch job (Y/N)?" after Ctrl+C; either answer is fine, the daemon is already stopped.

The manual steps below are what the launcher automates.

### 1. Install Backend & Frontend Dependencies
```bash
# Python dependencies from the hash-pinned lock (daemon + twin + test tools; see requirements/)
pip install -r requirements/dev.txt

# Frontend dependencies
cd studio/web && npm install
```

### 2. Single-Command Production / Kiosk Mode
```bash
cd studio/web && npm run build && cd ../..
python -m studio.backend.serve --port 8000
```
`studio/backend/serve.py` switches the bench off before anything else when the daemon stops: Ctrl+C (once or twice), a closed
terminal, a closed desktop app, a running simulation or a stuck request. Plain `uvicorn` skips or delays that step in those
cases, so use it only for development with the simulator.

Open **http://127.0.0.1:8000** in your browser.

### 3. Dev Mode (Hot Reload Frontend + Live Backend)
```bash
# Terminal 1: BenchBackend daemon (port 8000)
python -m uvicorn studio.backend.app:app --host 127.0.0.1 --port 8000 --reload

# Terminal 2: Vite dev server (port 5173, proxies /api and /ws -> :8000)
cd studio/web && npm run dev
```

### Board Profile
The daemon starts on the `tessera-24` profile (24 bays, `9D + 9A + 6P`). Set `TESSERA_BOARD_PROFILE=rev1` to start on the 8-bay Rev-1 proof board (or `tessera-24-modular` for the chosen ADR-004 build, `tessera-24-a4` for the parked one), or switch on the floorplan / `POST /api/board-profile` (blocked while energized; clears the board). `/api/catalog` serves the active profile (`profile_id`, `profiles`, `zone_bays`, `num_modules`, per-bay `module`/`x_mm`/`y_mm`), and the state snapshot carries `board_profile`.

### Bench Supply (CV/CC, soft start, expected transients)
`GET /api/history`, `POST /api/history/undo`, `POST /api/history/redo` step through the last 100 board and design edits (tiles, rails, nets, pin labels, supply, presets, clear board, board profile, design import/settings/split/placement, Sub-CCT loads, project tiles). Undo answers `{undone, state, design}`; a step the bench interlock forbids answers 409 with the reason. `POST /api/history/group` `{action: begin|end, label}` folds the edits in between into one step. The state snapshot carries `history` (newest-first labels, `undo_blocked` / `redo_blocked` reasons).

**Fabric rules ([design note](../docs/designs/fabric-rules/README.md)).** `POST /api/route` is sticky (nets keep their lanes; `routing.moved_nets` lists the ones that had to move); `?fresh=true` routes from scratch. `PUT /api/routing/stacking` (`{"preset": "off" | "dc" | "all", "per_class": {...}, "dc_feed_paths", "max_paths", "reserve_global_lanes"}`) sets parallel-path stacking; `PUT /api/nets/{name}/stack` (`{"paths": 1-4 | null}`) overrides one net; allocations carry `paths`, `stack_buses` and `r_series_single_ohm`. `GET`/`PUT`/`DELETE /api/calibration` read, load (`{"table": {...}}`) or clear the board's measured switch resistance, kept per profile in `$TESSERA_CALIBRATION_DIR` (default `~/.tessera/calibration/`), never in projects. All three are refused while energized and are undo steps (calibration has its own history domain). ERC warning `FORCE_SENSE_SHARED` carries `hint` and `fix` (options with the predicted drop and a `stack_net` action). The snapshot carries `calibration` and `stack_policy`.

`POST /api/supply` (blocked while energized) sets the VIN_PWR bench supply: `current_limit_a` (≤ 10 A), `soft_start` + `ramp_ms` (1–20 ms), `hard_ramp_ms`, `bulk_cap_uf`, `steady_load_a` and `expected_transients` (`name`, `target` = `SUPPLY` / net / bay, `max_cc_ms`, `window_start_ms`, `window_end_ms`, `reason`). Fields are optional; omitted ones keep their value. ENERGIZE simulates the power-up into the Power tiles' input capacitance. Time in current limit that a rule covers becomes an `EXPECTED_TRANSIENT` warning; uncovered time aborts the energize with `SUPPLY_OCP_TRIP` or `EFUSE_TRIP`. The state snapshot carries `supply` (`settings`, `power_up`, `mode`), and projects save the settings.

### Simulate Imported Decks As-Is (0.10 stage 1, #43)
`POST /api/spice/run` runs an uploaded SPICE deck with its own `.subckt`/`.model`/`.param`, analyses (`.op`/`.dc`/`.ac`/`.tran`) and `.meas` lines in batch ngspice (`ngspice_con` on Windows). Body: `deck_name`, `files` (deck plus its `.include`/`.lib` files, name → text, up to 16 files, 2 MB each, up to two folder levels), optional `signals` (nodes or `v()`/`i()` vectors, default: the `.meas` nodes then top-level nodes, 12), `max_points` (per vector, default 2000; transients keep each bin's min and max so switching ripple stays visible) and `timeout_s`. The response has `measurements` (`null` for a failed `.meas`), `results` per analysis (vectors with units; AC as magnitude + phase; `.op` as values), `available_nodes`, `warnings` and the log tail. In Studio: Import → a `.cir`/`.sp` file → **Simulate as-is**; results open in the instrument dock (**Imported Deck** tab) and any transient signal can be set as the Δ audit ideal curve.

Sandbox: `.control`/`.endc`, `shell`/`system` lines, `*ng_script` files, models that start programs (`d_process`, `d_cosim`) and `.options` that name a file are rejected (400), and `*#` lines are run as plain comments. Also rejected are `.include`/`.lib`/`file=` paths that are absolute, contain `..` or were not uploaded, and `X`/`D` lines that use subcircuits or models the upload does not define. Tessera only appends output plumbing (`.save` for the plotted and `.meas` vectors, and a fixed control block that writes the raw files). Runs are one at a time behind the simulation lock (a second request gets 409). A run that fails in ngspice gets 422 with the reason and log tail.

| Variable | Default | Limit |
| :--- | :--- | :--- |
| `TESSERA_SPICE_TIMEOUT_S` | `600` | Wall clock per run (max 1800). The dual-fan reference deck takes about 2–3 min. |
| `TESSERA_SPICE_MAX_OUTPUT_MB` | `512` | Raw waveform files + log. |
| `TESSERA_SPICE_MAX_MEMORY_MB` | `2048` | ngspice memory (`RLIMIT_AS` on Linux/macOS, working set polled on Windows). |

### Design Import: Design IR, Pin Maps, Auto Wiring (0.10 stage 2, #44)
`POST /api/design/import` (`main`, `files`, optional `kind` = `spice` | `kicad`) parses a SPICE deck (with its `.include`/`.lib` files) or a KiCad `.net` into the **design IR** (`virtual_bench/design_ir.py`): every ngspice element letter, nested `.subckt` with parameters, `.param`/`.func` expressions (`spice_expr.py`, a safe evaluator, no `eval`), `.model`, analyses and `.meas`. Anything it cannot represent is listed in the import report; `.control` blocks are dropped with an error. The IR writes back to a deck that simulates the same as the original (checked on the dual-fan deck: all 51 `.meas` identical).

The import is staged (`docs/research/part-identity-in-eda.md` section 6). `/api/design/import` only reads the file: the design comes back with `stage: "read"`, a `netlist` view (top-level parts with value, footprint, MPN and pins; nets with their pins) and `map: null`. `POST /api/design/confirm` (`confirmed`, default true; false goes back to the netlist check and drops tiles) and `POST /api/design/tiles` (runs the mapping below, `stage: "tiled"`) follow, each one undo step. Placing, splitting, evaluating, recombining, Sub-CCT decks and project tiles answer `400 DESIGN_NOT_TILED` before that, and making tiles before confirming answers `DESIGN_NOT_CONFIRMED`. `make_tiles: true` on the import does all three at once. Workspaces saved before the stages existed load as `tiled`.

`virtual_bench/design_map.py` then flattens the design down to parts Tessera can build and sorts every part into a class: `TILE` (matched to a catalog tile through `pin_maps.py`), `PASSIVE` (RC bank or passive pair), `ABSORBED` (already on a tile, e.g. the TPS5430 catch diode and FB divider), `PARASITIC` (ESR/DCR, stray pF), `SOURCE`/`OFFBOARD` (bench instruments: supply, AWG, DMM/SMU, e-load), `SUPPLY` (rail conditioning the bench rails replace), `SIM_ONLY` (test fixtures and behavioural stimuli), `SKIPPED` (no tile in the library: warned about, no bay, still simulated) and `BLANK` (no tile, bay reserved for a custom tile; a per-part override). Nets are merged across ESR/DCR resistors and 0 V ammeters, rails get voltages from their names or sources, and each tile pin gets a function from the tile's pin map (symbol pin names first, then SPICE pin order, then the MCU GPIO pool). Class overrides and rail voltages: `POST /api/design/settings`.

`POST /api/design/place` (`refs` optional, `apply` default true; blocked while energized) runs `virtual_bench/placer.py` on the active board profile: tiles into bays (2U spans, LM358 channel packing), MCU signals that leave the digital zone onto bridge pins, passives into RC banks (1 % decade match) or passive pairs, Kelvin sense split on shunts, instrument taps within the profile's budget, rails per bay; then it routes and runs ERC. `GET /api/design` returns the view, `GET /api/design/deck` the IR deck, `GET`/`PUT /api/design/workspace` the workspace that `*.tessera.json` stores (design IR, overrides, rails, placement; projects also store the board profile now). `PUT` trusts the file for what the user decides and not for what the daemon found: the split is checked again, and a saved evaluation or recombination is kept only when it is on the results ledger ([ADR-005, "Who decides"](../docs/ADR-005-verdict-uncertainty.md#who-decides)). The response's `notices` lists what was left out. In Studio: **Import** → **Place & wire on the board**, or the **Design** tab.

### Sub-CCT Partitioning (0.10 stage 3, #45)
`POST /api/design/partition` (`assign` optional: part ref → Sub-CCT number; `verify` default true) splits the imported design into Sub-CCTs that each fit the active board profile, or re-checks a manual assignment. The response's `design.partition` lists each Sub-CCT (parts, bays per zone, boundary ports with direction, tap and `sim_only`, upstream Sub-CCTs, routing and ERC), the cut nets, the feedback loops (never cut) and the issues (which constraint, which parts). In Studio: **Design** tab → **Split into Sub-CCTs**; the parts table gets a Sub-CCT column for manual moves. The partition is saved with the project and cleared when part classes, rails or the board profile change.

### Sub-CCT Load & Decks (0.10 stage 4, #46)
`POST /api/design/subcct/{k}/load` (blocked while energized) seats Sub-CCT `k` on the board like a preset: tiles, rails, nets, AutoRouter, ERC; the snapshot's `active_design` becomes `name · Sk`. `GET /api/design/subcct/{k}/deck?mode=matrix|ideal` returns the Sub-CCT's SPICE deck (`text`), the boundary `sources`, `probe` nodes per design net, `meas` kept and `dropped` lines with reasons. `matrix` includes the back-annotated routed interconnect; `ideal` wires the same parts as drawn. In Studio: Design → Sub-CCTs → **Load on board** / **Matrix** / **Ideal** (runs in the instrument dock) / deck download; the floorplan shows a Sub-CCT stepper.

### Sub-CCT Δ Audit (0.10 stage 5, #47)
`POST /api/design/evaluate` (`{"subccts": [1, 2] | null, "analyses": [".tran 1u 5m"] | null}`; holds the sim lock, 409 while another run is going) runs the whole design once with 0 V ammeters at every observed cut, then each Sub-CCT twice: **isolated** (the `ideal` deck) and on the **board** (the `matrix` deck). Driven ports get a PWL replay of the whole-design waveform (through the AWG's 50 Ω in matrix mode); observed ports get the downstream input impedance fitted from the captured current (shunt R, series R–C, bias I; power nets and poor fits get a current replay); rails whose regulator sits in another Sub-CCT are held by the bench rail. Every kept `.meas` and every waveform a Sub-CCT hands on is scored against the whole design: |Δ| ≤ 2 % PASS, ≤ 10 % WARN, else FAIL, with each row's uncertainty counted (ADR-005). Sub-CCTs that were not requested or do not fit the board are listed in `not_evaluated`, and then the overall `verdict` cannot be PASS. The report is kept in the design workspace (saved in the project) until the design is split again. In Studio: Design → **Δ audit by Sub-CCT** → Evaluate (optionally with a shorter `.tran`), scorecard per Sub-CCT, JSON download.

### Recombination & Design Report (0.10 stage 6, #48)
`POST /api/design/recombine` (`{"analyses": [...] | null}`; sim lock) runs the whole design rebuilt from its Sub-CCTs, each on its own back-annotated board, cabled at the boundary ports with one shared bench supply, and scores every `.meas` it can map against the whole design (reusing the Δ audit's whole-design run when there is one). The result is kept in the design workspace. `GET /api/design/report` returns `{name, markdown}`: import, partition, Δ audit, recombination. In Studio: Design → **Recombined** → Recombine / Design report (.md); System Macro Sheet shows the live partition.

**Project tiles (ADR-003 §4b, 0.11).** `GET /api/design/project-tiles` lists every amplifier loop that rides on a project tile: its build sheet (IC tile, loop board, part values and layers, bay pins), status (`planned` / `ok` / `mismatch`), latest record and check. `GET /api/design/project-tiles/build-sheet` returns `{name, markdown}`. `POST /api/design/project-tiles` (`{"group": "XINA", "values": {"XINA.RG": 150}, "height_mm": 10, "board": "preset_cell" | "blade", "note": ""}`) registers the assembled tile with a new `PRJ-xxxxxx` ID and replaces the previous record for that loop; `DELETE /api/design/project-tiles/{id}` removes one. Records are saved in the design workspace. `POST /api/design/partition` takes `"project_tiles": true | false` (loops on their tile, or through the matrix). `POST /api/energize` reads each seated project tile and blocks with `PROJECT_TILE_UNREGISTERED`, `PROJECT_TILE_UNKNOWN`, `PROJECT_TILE_MISMATCH` or `PROJECT_TILE_UNCHECKED` (the design is back at the netlist check, so there is nothing to compare the tile with) (in `erc_errors`, with the per-tile gains in `project_tile_check`).

### Daemon Security (P0.7)
The daemon only accepts browser requests from the local Studio origins
(`http://127.0.0.1:5173`, `http://localhost:5173`, `http://127.0.0.1:8000`, `http://localhost:8000`)
and only answers `Host: 127.0.0.1` / `localhost` / `[::1]`. Cross-site state-changing requests,
cross-site WebSocket upgrades, and DNS-rebinding hosts get `403`. Non-browser clients
(curl, scripts, the future MCP gateway) without an `Origin` header are unaffected.

| Variable | Effect |
| :--- | :--- |
| `TESSERA_ALLOWED_ORIGINS` | Comma-separated origin allowlist (replaces the defaults; `*` is rejected). |
| `TESSERA_ALLOWED_HOSTS` | Comma-separated `Host` allowlist, e.g. add a kiosk LAN hostname. |
| `TESSERA_API_TOKEN` | Require `X-Tessera-Token: <token>` on every `/api` call (and `?token=` on `/ws/events`); `/api/health` stays open. Build the GUI with the same value in `VITE_TESSERA_API_TOKEN`. |
| `TESSERA_CALIBRATION_DIR` | Where per-board fabric calibration tables live (one JSON per board profile). Default `~/.tessera/calibration/`. |
| `TESSERA_RESULTS_LEDGER` | File with the fingerprints of the results this daemon computed; a project's saved verdicts are taken back only if they are on it. Default `~/.tessera/results.ledger`. Deleting it only means evaluating again. |

### Safety Interlocks and Logging (audit 2026-12)
- **E-STOP** (`POST /api/estop`, or the text `estop` / `{"type": "estop", "reason": "..."}` on `/ws/events`) switches power off and sets the latch before it takes any lock or sends anything, so a long place, a running simulation or a stalled browser tab cannot delay it. The latch is cleared **only** by `POST /api/estop/clear`; loading a preset, Clear board, placing a design, loading a Sub-CCT and undo all leave it set (edits are still allowed while latched). Energize re-checks the latch right before power-up.
- **Preset load and Clear board** (`POST /api/presets/{id}`, `POST /api/reset`) are refused with `409 INTERLOCK_ENERGIZED` while energized, like every other board edit (Studio offers "De-energize and retry").
- **While Evaluate or Recombine runs**, edits to the design they are reading (import, open, close, settings, split, place, load Sub-CCT, project tiles) get `409 SIM_BUSY`.
- **WebSocket:** each send to a client has a timeout (`TESSERA_WS_SEND_TIMEOUT_S`, default 2 s); a client that does not keep up is dropped and reconnects. After any design change every client gets `{"type": "design_changed", "payload": {"rev", "design", "active_design"}}` and can re-read `GET /api/design`.
- **Daemon shutdown** de-energizes the bench.
- **Logging:** every request gets an `X-Request-ID` (the client's own, if it sent one) and a log line; every 500 is logged with its traceback and request ID, appears in the event console as an `ERROR` from `daemon`, and its JSON `error` carries `request_id`. Every event-console record is also written to the log (`tessera.studio.events`; E-STOP at CRITICAL).

| Variable | Effect |
| :--- | :--- |
| `TESSERA_LOG_LEVEL` | `DEBUG`, `INFO` (default), `WARNING`, ... `DEBUG` also logs every GET. |
| `TESSERA_LOG_FORMAT` | `text` (default) or `json` (one object per line: `ts`, `level`, `logger`, `msg`, `request_id`, ...). |
| `TESSERA_LOG_FILE` | Also append the log to this file, so the safety trail survives a restart. |
| `TESSERA_WS_SEND_TIMEOUT_S` | Longest wait for one WebSocket client per message (default 2). |

### 4. Run Backend Tests
```bash
pytest -v studio/backend/tests/test_backend_api.py
```

### 5. Run Frontend Tests
```bash
cd studio/web
npm test            # once (what CI runs)
npm run test:watch  # re-run on save
```
Vitest + React Testing Library in jsdom (Node 22.12+). Tests sit next to the code they cover (`*.test.ts(x)`): the safety and ENERGIZE gating, the floorplan, the Design tab and import wizard, the Project tiles panel, project files, and whole-app flows in `src/App.test.tsx`. They run the real App and API client against a fake daemon (`src/test/fakeBackend.ts`) that answers with responses captured from the simulated backend (`src/test/fixtures/`). After a backend change to a response shape, refresh them with `python studio/web/scripts/capture_fixtures.py`; CI runs it with `--check` and fails when the shapes drift.
