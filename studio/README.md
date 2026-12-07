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

### 4. Run Backend Tests
```bash
pytest -v studio/backend/tests/test_backend_api.py
```
