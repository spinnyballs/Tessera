# Tessera Studio (Control OS Foundation)

Interactive Phase 0 simulation workbench built on top of a pluggable Python **`BenchBackend`** (`FastAPI + WebSockets`) and a **`React + TypeScript + Vite + Tailwind`** single-page application designed to evolve directly into **Tessera OS** across Phases 1–3 with zero rewrite.

## Architecture

- **`studio/backend/`** — Pluggable `BenchBackend` abstract interface (`base.py`), shared Pydantic v2 schemas (`schemas.py`), WebSocket hub (`ws_hub.py`), FastAPI server (`app.py`), and Phase 0 `SimulatedBackend` (`simulated.py`) wrapping `VirtualBench`, `AutoRouter`, `ERC`, P0.5 SPICE back-annotation, and non-blocking `asyncio.to_thread()` execution of live `ngspice` and `iverilog`.
- **`studio/web/`** — `React 19 + TypeScript + Vite 6 + Tailwind 4` workbench in an instrument-front-panel look (P0.8, PR #32: `panel-*` neutrals, `signal-*` accent, Barlow Semi Condensed + JetBrains Mono). The P0.9 workflow redesign (PRs #37–#41) gives:
  - **Safety header:** E-STOP first and always enabled, 4-state status pill (`DE-ENERGIZED`, `ERC BLOCKED`, `ENERGIZED — RAILS LIVE`, `E-STOP LATCHED`), backend mode, link and sim-job status. `Shift+Esc` latches E-STOP from anywhere (capture-phase listener, so focused inputs and floating windows can't swallow it).
  - **Locked colours:** safety tokens (`--color-safety-*`: E-STOP `#c4242b`, live `#34d399`, warn `#f5a524`, SOA `#e040fb`) are baked in with `@theme inline` and cannot be re-themed. Zone colours are themeable: digital = signal blue, **analog = violet**, power = rose. Analog is no longer amber, so a zone never reads as an ERC warning.
  - **Document tabs:** `1 System Macro Sheet` · `2 Sub-CCT Schematic` · `3 Floorplan`, plus Instruments, and a Place → Route → Check → Energize → Measure bring-up bar (Energize disabled with the reason; presets and Route all locked while energized or E-STOP latched).
  - **Floorplan:** bays drawn from the active **board profile** (24-bay `9D + 9A + 6P` by default, 8-bay Rev-1 selectable), drag-and-drop tiles, per-class routing overlay (`ABUS` ±6 V, `HV_ABUS` ±15 V, `BRIDGE`, `OD_BUS`, `FPGA_CROSSBAR`, `POWER_RELAY`) with R/C/L callouts, ERC markers on the offending net, rail/OCP inspector with the ABUS-over-±6 V warning and one-click move to `HV_ABUS`, live INA219 readouts.
  - **Sub-CCT Schematic:** pan/zoom view of the same board state (auto-laid-out; not a free-form editor), lasso → "Assign to Sub-CCT", boundary ports, zone budget per Sub-CCT from the profile, live V/mA/H-L badges, hot-switch lockout while energized.
  - **System Macro Sheet:** read-only Sub-CCT blocks with boundary-port badges (`AWG Replay`, `Scope → PWL`, `2-Port Load`) and the profile's tap budget.
  - **Instruments & Δ audit:** on-demand `ngspice` scope labs (Op-Amp Bode/step, I²C, PSRR replay, 2-port co-sim), adaptive fuzzer + SOA verifier, `iverilog` logic analyzer; dock two side by side or float one; shared event timeline; 3-curve Δ audit (ideal / matrix prediction / live) with a pass-warn-fail scorecard.
  - **Projects & import:** open/save `*.tessera.json`; import wizard for `.cir`/`.sp`/`.subckt`, KiCad `.net` and `.csv`/`.tsv` reference waveforms, with unmapped parts queued for the custom tile editor.

### Known limits (as of PR #50)
- Sub-CCT assignments are stored in the browser (`localStorage`) until the project is saved to `*.tessera.json`.
- The Δ audit **Live** column stays empty in SIMULATED mode; it needs a HYBRID or HARDWARE backend.
- The macro sheet is read-only until the backend supports boundary coupling (0.10 stage 6, #48).
- The import wizard only maps part values to catalog tiles: it drops dot-commands, flattens `.subckt`, ignores some element types and does not wire nets, and ngspice never runs the imported deck. The full pipeline (simulate as-is → design IR → auto-partition → reroute → boundary replay → recombine) is sub-phase 0.10, issues #43–#48, per [ADR-002](../docs/ADR-002-design-import-subcct-pipeline.md).
- The `tessera-24` profile's fabric and tap counts are placeholders (Rev-1 × 3) until the one-board vs. three-module build is chosen.

## Quick Start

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

Options: `--port N` (adds that port to `TESSERA_ALLOWED_ORIGINS` unless you set it yourself), `--no-browser`, `--rebuild`, `--check` (set up only, don't start). `TESSERA_BOARD_PROFILE` and the other daemon env vars pass straight through. If Studio is already running on the port, the launcher just opens the browser; if another program holds the port, it says so and exits. On Windows, cmd may ask "Terminate batch job (Y/N)?" after Ctrl+C; either answer is fine, the daemon is already stopped.

The manual steps below are what the launcher automates.

### 1. Install Backend & Frontend Dependencies
```bash
# Python backend dependencies (inside virtual-bench venv or system Python)
pip install -r studio/backend/requirements.txt

# Frontend dependencies
cd studio/web && npm install
```

### 2. Single-Command Production / Kiosk Mode
```bash
cd studio/web && npm run build && cd ../..
python -m uvicorn studio.backend.app:app --host 127.0.0.1 --port 8000
```
Open **http://127.0.0.1:8000** in your browser.

### 3. Dev Mode (Hot Reload Frontend + Live Backend)
```bash
# Terminal 1: BenchBackend daemon (port 8000)
python -m uvicorn studio.backend.app:app --host 127.0.0.1 --port 8000 --reload

# Terminal 2: Vite dev server (port 5173, proxies /api and /ws -> :8000)
cd studio/web && npm run dev
```

### Board Profile
The daemon starts on the `tessera-24` profile (24 bays, `9D + 9A + 6P`). Set `TESSERA_BOARD_PROFILE=rev1` to start on the 8-bay Rev-1 proof board, or switch on the floorplan / `POST /api/board-profile` (blocked while energized; clears the board). `/api/catalog` serves the active profile (`profile_id`, `profiles`, `zone_bays`, `num_modules`, per-bay `module`/`x_mm`/`y_mm`), and the state snapshot carries `board_profile`.

### Bench Supply (CV/CC, soft start, expected transients)
`POST /api/supply` (blocked while energized) sets the VIN_PWR bench supply: `current_limit_a` (≤ 10 A), `soft_start` + `ramp_ms` (1–20 ms), `hard_ramp_ms`, `bulk_cap_uf`, `steady_load_a` and `expected_transients` (`name`, `target` = `SUPPLY` / net / bay, `max_cc_ms`, `window_start_ms`, `window_end_ms`, `reason`). Fields are optional; omitted ones keep their value. ENERGIZE simulates the power-up into the Power tiles' input capacitance. Time in current limit that a rule covers becomes an `EXPECTED_TRANSIENT` warning; uncovered time aborts the energize with `SUPPLY_OCP_TRIP` or `EFUSE_TRIP`. The state snapshot carries `supply` (`settings`, `power_up`, `mode`), and projects save the settings.

### Simulate Imported Decks As-Is (0.10 stage 1, #43)
`POST /api/spice/run` runs an uploaded SPICE deck with its own `.subckt`/`.model`/`.param`, analyses (`.op`/`.dc`/`.ac`/`.tran`) and `.meas` lines in batch ngspice (`ngspice_con` on Windows). Body: `deck_name`, `files` (deck plus its `.include`/`.lib` files, name → text, up to 16 files, 2 MB each, up to two folder levels), optional `signals` (nodes or `v()`/`i()` vectors, default: the `.meas` nodes then top-level nodes, 12), `max_points` (per vector, default 2000; transients keep each bin's min and max so switching ripple stays visible) and `timeout_s`. The response has `measurements` (`null` for a failed `.meas`), `results` per analysis (vectors with units; AC as magnitude + phase; `.op` as values), `available_nodes`, `warnings` and the log tail. In Studio: Import → a `.cir`/`.sp` file → **Simulate as-is**; results open in the instrument dock (**Imported Deck** tab) and any transient signal can be set as the Δ audit ideal curve.

Sandbox: `.control`/`.endc`, `shell`/`system` lines and `*ng_script` files are rejected (400), as are `.include`/`.lib`/`file=` paths that are absolute, contain `..` or were not uploaded, and `X`/`D` lines that use subcircuits or models the upload does not define. Tessera only appends output plumbing (`.save` for the plotted and `.meas` vectors, and a fixed control block that writes the raw files). Runs are one at a time behind the simulation lock (a second request gets 409). A run that fails in ngspice gets 422 with the reason and log tail.

| Variable | Default | Limit |
| :--- | :--- | :--- |
| `TESSERA_SPICE_TIMEOUT_S` | `600` | Wall clock per run (max 1800). The dual-fan reference deck takes about 2–3 min. |
| `TESSERA_SPICE_MAX_OUTPUT_MB` | `512` | Raw waveform files + log. |
| `TESSERA_SPICE_MAX_MEMORY_MB` | `2048` | ngspice memory (`RLIMIT_AS` on Linux/macOS, working set polled on Windows). |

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

### 4. Run Backend Tests
```bash
pytest -v studio/backend/tests/test_backend_api.py
```
