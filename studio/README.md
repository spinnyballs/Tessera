# Tessera Studio v0 (Control OS Foundation)

Interactive Phase 0 simulation workbench built on top of a pluggable Python **`BenchBackend`** (`FastAPI + WebSockets`) and a **`React + TypeScript + Vite + Tailwind`** single-page application designed to evolve directly into **Tessera OS** across Phases 1–3 with zero rewrite.

## Architecture

- **`studio/backend/`** — Pluggable `BenchBackend` abstract interface (`base.py`), shared Pydantic v2 schemas (`schemas.py`), WebSocket hub (`ws_hub.py`), FastAPI server (`app.py`), and Phase 0 `SimulatedBackend` (`simulated.py`) wrapping `VirtualBench`, `AutoRouter`, `ERC`, P0.5 SPICE back-annotation, and non-blocking `asyncio.to_thread()` execution of live `ngspice` and `iverilog`.
- **`studio/web/`** — Interactive dark-mode engineering workbench featuring:
  - Persistent top **Safety / Energize / E-STOP** bar (`Shift+Esc` hotkey).
  - Interactive **8-Bay Zoned Board Canvas** (`D0`–`D2`, `A0`–`A2`, `P0`–`P1`) with drag-and-drop tiles, per-bay rail & OCP `current_limit_a` controls, pin-to-pin net builder, live SVG `AutoRouter` paths + parasitic `R/C/L` overlays, clickable ERC inspector, and live P0.5 SPICE `.subckt` viewer.
  - **Live Virtual Instrument Rack** (100% on-demand `ngspice` Op-Amp Bode/step, I²C eyes, PSRR replay, 2-port co-sim, adaptive fuzzer + SOA trip verifier, and live `iverilog` FPGA Logic Analyzer viewer).
  - **Live Event & Safety Console** streaming ERC blocks, SOA trips, E-STOP events, and simulator logs over `/ws/events`.

## Quick Start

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
