"""SimulatedBackend wrapping Phase 0 VirtualBench, live ngspice, and live iverilog RTL."""

from __future__ import annotations

import asyncio
from collections import deque
import copy
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from typing import Any, Callable, Deque, Dict, List, Optional, TypeVar

# Ensure virtual-bench package is importable when running from repo root
_REPO_ROOT = Path(__file__).resolve().parents[2]
_VBENCH_ROOT = _REPO_ROOT / "virtual-bench"
if str(_VBENCH_ROOT) not in sys.path:
    sys.path.insert(0, str(_VBENCH_ROOT))

# Ensure portable Windows simulator binaries (.venv/tools/simenv/Library/bin) are discoverable
_WIN_SIM_BIN = _VBENCH_ROOT / ".venv" / "tools" / "simenv" / "Library" / "bin"
if os.name == "nt" and _WIN_SIM_BIN.is_dir():
    _cur_path = os.environ.get("PATH", "")
    if str(_WIN_SIM_BIN) not in _cur_path:
        os.environ["PATH"] = f"{_WIN_SIM_BIN}{os.pathsep}{_cur_path}"

from virtual_bench.bench_api import (  # noqa: E402
    InterlockError,
    VirtualBench,
    ZONE_DEFAULT_OCP_A,
    ZONE_MAX_OCP_A,
    use_calibration,
    use_stack_policy,
)
from virtual_bench.calibration import BoardCalibration, CalibrationError, CalibrationStore  # noqa: E402
from virtual_bench.spec import BOARD_PROFILES, DEFAULT_STUDIO_PROFILE, build_board_spec  # noqa: E402
from virtual_bench.fuzzer import (  # noqa: E402
    _eval_power_stage_spice_batch,
    characterize_and_cosim,
    run_adaptive_fuzzer,
)
from virtual_bench.router import LogicalNet, StackPolicy, VALID_NET_CLASSES  # noqa: E402
from virtual_bench.supply import SupplySettings  # noqa: E402
from virtual_bench.uncertainty import verdict_text  # noqa: E402
from virtual_bench.deck_runner import DeckCancelled, DeckRejected, DeckRunError, run_deck  # noqa: E402,F401
from virtual_bench.spec import (  # noqa: E402
    TILE_LIBRARY,
    ZONE_ALLOWED_RAILS,
    ZONE_VOLTAGE_LIMITS,
    clean_pin_label,
)
from virtual_bench.spice_sim import (  # noqa: E402
    sim_i2c_switch_comparison,
    sim_opamp_matrix_parasitics,
    sim_psrr_ripple_replay,
)

from .base import BenchBackend, BroadcastCallback
from .logs import get_logger, log_event
from .design_workspace import DesignWorkspace
from .history import ALL_DOMAINS, History, HistoryEntry
from .result_ledger import ResultLedger
from .presets_dual_fan import DUAL_FAN_DEMO_PRESET
from .schemas import (
    DesignConfirmRequest,
    DesignImportRequest,
    DesignPlaceRequest,
    DesignEvaluateRequest,
    DesignRecombineRequest,
    DesignPartitionRequest,
    DesignRestoreRequest,
    PinLabelsRequest,
    ProjectTileRegisterRequest,
    DesignSettingsRequest,
    BackendMode,
    BoardStateSnapshot,
    CatalogResponse,
    ConnectNetRequest,
    ERCReportModel,
    EventRecord,
    EventSeverity,
    FuzzerRequest,
    LogicAnalyzerRequest,
    PlaceTileRequest,
    PresetSummary,
    RoutingSnapshotModel,
    ScopeCaptureRequest,
    SetRailRequest,
    SpiceExportRequest,
    SpiceRunRequest,
)


PRESETS: Dict[str, Dict[str, Any]] = {
    "erc_fault_demo": {
        "name": "Demo: 12V ERC Fault → Fix → Energize",
        "description": (
            "Canonical Issue #10 walkthrough: RP2040 + BME280 + OPA172 + RC pair with an intentional "
            "12.0V fault on D1 (3.6V max BME280). Try ENERGIZE to see ERC block it, fix D1 to 3.3V, then energize."
        ),
        "has_intentional_fault": True,
        "tiles": {
            "D0": "RP2040_XIAO",
            "D1": "BME280_I2C",
            "A0": "OPA172_OPAMP",
            "A1": "PASSIVE_RC_PAIR",
        },
        "rails": {
            "D0": {"VDD_DIG": 3.3, "GND": 0.0},
            "D1": {"VDD_DIG": 12.0, "GND": 0.0},
            "A0": {"VPOS": 12.0, "VNEG": -12.0, "GND": 0.0},
        },
        "nets": [
            {"name": "I2C_SDA", "endpoints": [("D0", 1), ("D1", 1)], "est_current_ma": 3.0, "max_voltage_v": 3.3},
            {"name": "I2C_SCL", "endpoints": [("D0", 2), ("D1", 2)], "est_current_ma": 3.0, "max_voltage_v": 3.3},
            {"name": "AMP_IN", "endpoints": [("D0", 8), ("A0", 3)], "max_voltage_v": 3.3},
            {"name": "AMP_OUT", "endpoints": [("A0", 6), ("A1", 1), ("SCOPE_CH1", "IN")], "max_voltage_v": 10.0, "min_voltage_v": -10.0},
            {"name": "AMP_SUM", "endpoints": [("A0", 2), ("A1", 2), ("A1", 3)], "max_voltage_v": 5.0, "min_voltage_v": -5.0},
        ],
    },
    "opamp_feedback_lab": {
        "name": "Op-Amp 10× Feedback Lab (Analog Zone)",
        "description": "Clean OPA172 + PASSIVE_RC_PAIR + AWG1 + SCOPE_CH1: ±6V summing/input nodes on CH446Q ABUS, ±10V output node auto-routed over an ADG1414 HV_ABUS lane.",
        "has_intentional_fault": False,
        "tiles": {
            "A0": "OPA172_OPAMP",
            "A1": "PASSIVE_RC_PAIR",
        },
        "rails": {
            "A0": {"VPOS": 12.0, "VNEG": -12.0, "GND": 0.0},
        },
        "nets": [
            {"name": "AMP_IN", "endpoints": [("AWG1", "OUT"), ("A0", 3)], "max_voltage_v": 3.3},
            {"name": "AMP_OUT", "endpoints": [("A0", 6), ("A1", 1), ("SCOPE_CH1", "IN")], "max_voltage_v": 10.0, "min_voltage_v": -10.0},
            {"name": "AMP_SUM", "endpoints": [("A0", 2), ("A1", 2), ("A1", 3)], "max_voltage_v": 5.0, "min_voltage_v": -5.0},
        ],
    },
    "i2c_multi_sensor": {
        "name": "3-Bay I²C Multi-Sensor Bus (Digital Zone)",
        "description": "RP2040 + BME280 + SHT40 routed over dedicated SN74CB3Q OD_BUS0/OD_BUS1 plus SPI clock tapped on Logic Analyzer.",
        "has_intentional_fault": False,
        "tiles": {
            "D0": "RP2040_XIAO",
            "D1": "BME280_I2C",
            "D2": "SHT40_I2C",
        },
        "rails": {
            "D0": {"VDD_DIG": 3.3, "GND": 0.0},
            "D1": {"VDD_DIG": 3.3, "GND": 0.0},
            "D2": {"VDD_DIG": 3.3, "GND": 0.0},
        },
        "nets": [
            {"name": "I2C_SDA", "endpoints": [("D0", 1), ("D1", 1), ("D2", 1)], "net_class": "OPEN_DRAIN", "est_current_ma": 3.0, "max_voltage_v": 3.3},
            {"name": "I2C_SCL", "endpoints": [("D0", 2), ("D1", 2), ("D2", 2)], "net_class": "OPEN_DRAIN", "est_current_ma": 3.0, "max_voltage_v": 3.3},
            {"name": "SPI_SCK_LA", "endpoints": [("D0", 3), ("D1", 3), ("LOGIC_ANALYZER", "CH0")], "max_voltage_v": 3.3},
        ],
    },
    "mixed_signal_buck": {
        "name": "Full 3-Zone Mixed-Signal + 5V Buck Stage",
        "description": "Exercises all 3 zones simultaneously: RP2040 + BME280 (Digital), OPA172 + INA180-topology CSA tile INA219_CSA (Analog), TPS5430 Buck + 100mΩ Shunt + ELOAD (Power).",
        "has_intentional_fault": False,
        "tiles": {
            "D0": "RP2040_XIAO",
            "D1": "BME280_I2C",
            "A0": "OPA172_OPAMP",
            "A1": "INA219_CSA",
            "P0": "TPS5430_BUCK",
            "P1": "SHUNT_100MOHM",
        },
        "rails": {
            "D0": {"VDD_DIG": 3.3, "GND": 0.0},
            "D1": {"VDD_DIG": 3.3, "GND": 0.0},
            "A0": {"VPOS": 5.0, "GND": 0.0},
            "A1": {"VPOS": 5.0, "GND": 0.0},
            "P0": {"VIN_PWR": 12.0, "PGND": 0.0},
        },
        "nets": [
            {"name": "I2C_SDA", "endpoints": [("D0", 1), ("D1", 1)], "est_current_ma": 3.0, "max_voltage_v": 3.3},
            {"name": "I2C_SCL", "endpoints": [("D0", 2), ("D1", 2)], "est_current_ma": 3.0, "max_voltage_v": 3.3},
            {"name": "BUCK_VOUT_SHUNT", "endpoints": [("P0", 2), ("P1", 1)], "est_current_ma": 1500.0, "max_voltage_v": 5.5},
            {"name": "SHUNT_TO_ELOAD", "endpoints": [("P1", 2), ("ELOAD", "IN")], "est_current_ma": 1500.0, "max_voltage_v": 5.5},
            {"name": "CSA_SENSE_P", "endpoints": [("P1", 5), ("A1", 3)], "max_voltage_v": 5.5},
            {"name": "CSA_SENSE_N", "endpoints": [("P1", 6), ("A1", 4)], "max_voltage_v": 5.5},
            {"name": "CSA_OUT_SCOPE", "endpoints": [("A1", 1), ("SCOPE_CH1", "IN")], "max_voltage_v": 5.0},
        ],
    },
    "dual_fan_demo": DUAL_FAN_DEMO_PRESET,
}


class SimBusyError(RuntimeError):
    """Another simulation holds the sim lock."""


class SimCancelledError(RuntimeError):
    """The user cancelled the running simulation job; nothing was changed."""


_T = TypeVar("_T")

log = get_logger("backend")


class SimJob:
    """One long ngspice job (simulate as-is, evaluation, recombination) with live progress and a cancel flag.

    ``done``/``total`` count ngspice runs; the label names the run in progress. The cancel flag is a
    ``threading.Event`` the deck runner polls, so ngspice is killed within about half a second.
    """

    def __init__(self, kind: str, title: str) -> None:
        self.id = uuid.uuid4().hex[:10]
        self.kind = kind
        self.title = title
        self.state = "running"  # running | cancelling | done | cancelled | failed
        self.label = "starting"
        self.done = 0
        self.total = 1
        self.started = time.time()
        self.step_started = self.started
        self.cancel = threading.Event()
        self.message: Optional[str] = None

    def payload(self) -> Dict[str, Any]:
        now = time.time()
        return {
            "id": self.id,
            "kind": self.kind,
            "title": self.title,
            "state": self.state,
            "label": self.label,
            "done": self.done,
            "total": self.total,
            "started_at": datetime.fromtimestamp(self.started, timezone.utc).isoformat(timespec="milliseconds"),
            "elapsed_s": round(now - self.started, 1),
            "step_elapsed_s": round(now - self.step_started, 1),
            "message": self.message,
        }


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _run_iverilog_crossbar_sync(include_yosys: bool = False) -> Dict[str, Any]:
    """Compile and run rtl/fpga_crossbar.v + tb_fpga_crossbar.v live via iverilog & vvp."""
    iverilog_bin = shutil.which("iverilog")
    vvp_bin = shutil.which("vvp")
    if not iverilog_bin or not vvp_bin:
        raise RuntimeError("iverilog/vvp binaries not found on PATH.")

    rtl_top = _VBENCH_ROOT / "rtl" / "fpga_crossbar.v"
    rtl_tb = _VBENCH_ROOT / "rtl" / "tb_fpga_crossbar.v"
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0

    t0 = time.perf_counter()
    with tempfile.TemporaryDirectory(prefix="tessera_la_") as tmpdir:
        vvp_path = os.path.join(tmpdir, "sim_crossbar.vvp")
        trace_path = os.path.join(tmpdir, "fpga_trace.json")

        cproc = subprocess.run(
            [iverilog_bin, "-g2012", "-Wall", "-o", vvp_path, str(rtl_top), str(rtl_tb)],
            capture_output=True,
            text=True,
            timeout=30,
            creationflags=creationflags,
        )
        if cproc.returncode != 0:
            raise RuntimeError(f"iverilog compile failed:\n{cproc.stderr}\n{cproc.stdout}")

        rproc = subprocess.run(
            [vvp_bin, vvp_path, f"+TRACE_OUT={trace_path}"],
            capture_output=True,
            text=True,
            timeout=30,
            creationflags=creationflags,
        )
        if rproc.returncode != 0:
            raise RuntimeError(f"vvp simulation failed:\n{rproc.stderr}\n{rproc.stdout}")

        with open(trace_path, "r", encoding="utf-8") as f:
            trace_data = json.load(f)

    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 1)
    samples = trace_data.get("samples", trace_data.get("trace", []))
    result: Dict[str, Any] = {
        "experiment": "fpga_logic_analyzer",
        "elapsed_ms": elapsed_ms,
        "compile_warnings": cproc.stderr.strip(),
        "stdout_lines": [ln.strip() for ln in rproc.stdout.splitlines() if ln.strip()],
        "trace": samples,
        "summary": {k: v for k, v in trace_data.items() if k not in ("trace", "samples")},
    }

    if include_yosys:
        yosys_bin = shutil.which("yosys") or shutil.which("yowasp-yosys")
        if yosys_bin:
            with tempfile.TemporaryDirectory(prefix="tessera_yosys_") as ytmp:
                stat_path = os.path.join(ytmp, "synth_stat.json").replace("\\", "/")
                cmd = (
                    "read_verilog -lib +/ice40/cells_sim.v; "
                    "read_verilog rtl/fpga_crossbar.v; "
                    "hierarchy -check -top fpga_crossbar; "
                    "proc; opt; scc -expect 0; "
                    "synth_ice40 -top fpga_crossbar -device hx -noabc9; "
                    "scc -expect 0; "
                    f"tee -q -o {stat_path} stat -json"
                )
                subprocess.run(
                    [yosys_bin, "-q", "-p", cmd],
                    cwd=str(_VBENCH_ROOT),
                    capture_output=True,
                    text=True,
                    check=True,
                    timeout=90,
                    creationflags=creationflags,
                )
                with open(stat_path, "r", encoding="utf-8") as f:
                    raw = json.load(f)
            top_mod = raw["modules"]["\\fpga_crossbar"]
            cells = top_mod["num_cells_by_type"]
            result["yosys_ice40_synth"] = {
                "target_fpga": "Lattice iCE40HX4K-TQ144",
                "total_ios": int(top_mod["num_port_bits"]),
                "sb_io": int(cells.get("SB_IO", 0)),
                "sb_ram40_4k": int(cells.get("SB_RAM40_4K", 0)),
                "sb_lut4": int(cells.get("SB_LUT4", 0)),
                "sb_dff_total": int(sum(v for k, v in cells.items() if k.startswith("SB_DFF"))),
            }

    return result


def sim_delay_from_env() -> float:
    """Seconds to wait before each ngspice run of a long job (``TESSERA_SIM_DELAY_S``, default 0).

    A test aid: on a fast machine a whole evaluation finishes before you can press Cancel, so the
    launcher's ``--slow-sim`` sets this to stretch every job out. The wait itself is cancellable.
    """
    raw = os.environ.get("TESSERA_SIM_DELAY_S", "").strip()
    try:
        return min(max(float(raw), 0.0), 60.0) if raw else 0.0
    except ValueError:
        return 0.0


class SimulatedBackend(BenchBackend):
    """Phase 0 SimulatedBackend wrapping VirtualBench + async ngspice/iverilog execution."""

    backend_mode: BackendMode = "SIMULATED"

    def __init__(
        self,
        *,
        load_default_preset: bool = False,
        board_profile: Optional[str] = None,
        calibration_dir: Optional[Path] = None,
        results_ledger: Optional[Path] = None,
    ) -> None:
        profile = board_profile or os.environ.get("TESSERA_BOARD_PROFILE") or DEFAULT_STUDIO_PROFILE
        #: Per-board calibration lives in its own store (calibration.py), never in project files
        #: or board state: a reset or an opened project does not touch it.
        self._cal_store = CalibrationStore(calibration_dir)
        self._cal_load_error: Optional[str] = None
        #: Which evaluations and recombinations this Studio computed (result_ledger.py): a saved
        #: project's verdicts are taken back only when they are on it.
        self._ledger = ResultLedger(results_ledger)
        self._stack_policy = StackPolicy()
        use_stack_policy(self._stack_policy)
        self._bench = self._new_bench(build_board_spec(profile))
        self._state_lock = asyncio.Lock()
        self._sim_lock = asyncio.Lock()
        self._broadcaster: Optional[BroadcastCallback] = None
        self._events: Deque[EventRecord] = deque(maxlen=250)
        self._event_seq: int = 0
        self._estop_latched: bool = False
        self._estop_reason: Optional[str] = None
        self._active_preset: Optional[str] = None
        self._sim_busy: bool = False
        self._sim_active_job: Optional[str] = None
        #: Long ngspice job in progress (progress + cancel, issue #67), if any.
        self._sim_job: Optional[SimJob] = None
        #: Test aid: extra wait before each ngspice run of a long job, so Cancel can be tried (--slow-sim).
        self.sim_delay_s: float = sim_delay_from_env()
        #: Imported design pipeline workspace (ADR-002) and what of it is on the board now.
        self._design: Optional[DesignWorkspace] = None
        self._active_design: Optional[str] = None
        #: Undo/redo of board and design edits (history.py).
        self._history = History()
        #: Last broadcast snapshot (E-STOP sends it with current safety fields while an edit holds the lock).
        self._last_snapshot: Optional[Dict[str, Any]] = None
        #: Design revision, bumped on every design change and pushed as ``design_changed`` (RT-11).
        self._design_rev: int = 0
        self._design_dirty: bool = False
        #: Evaluate/recombine in progress: design edits are refused until it ends (BE-03 / RT-12).
        self._design_job: Optional[str] = None

        self._record_event_sync(
            "INFO",
            "backend",
            f"Tessera SimulatedBackend initialized ({self._bench.spec.name}).",
            {"backend_mode": self.backend_mode, "board_profile": self._bench.spec.profile_id},
        )
        if load_default_preset:
            self._apply_preset_sync("erc_fault_demo")

    def _new_bench(self, spec) -> VirtualBench:
        """A bench for ``spec`` with this board's stored calibration and the current stacking policy."""
        bench = VirtualBench(spec, stack_policy=copy.deepcopy(self._stack_policy))
        cal = self._cal_store.load(spec, bench.router.base_graph)
        self._cal_load_error = self._cal_store.load_error()
        if not cal.is_datasheet:
            bench.set_calibration(cal)
        use_calibration(cal)
        return bench

    def _apply_calibration_sync(self, cal: BoardCalibration, *, reroute: bool = True) -> None:
        """Route with ``cal`` from now on, save it to the board's store, and use it in evaluations."""
        b = self._bench
        routed = b.last_routing
        b.set_calibration(cal)  # interlock: refused while energized; re-routes (sticky) when routed
        if not reroute:
            b.last_routing = routed
        self._cal_store.save(cal)
        use_calibration(cal)
        self._cal_load_error = None

    def set_broadcaster(self, callback: Optional[BroadcastCallback]) -> None:
        self._broadcaster = callback

    def _record_event_sync(
        self,
        severity: EventSeverity,
        source: str,
        message: str,
        data: Optional[Dict[str, Any]] = None,
    ) -> EventRecord:
        self._event_seq += 1
        rec = EventRecord(
            id=self._event_seq,
            timestamp=_now_iso(),
            severity=severity,
            source=source,
            message=message,
            data=data or {},
        )
        self._events.append(rec)
        log_event(rec)
        return rec

    async def _emit(self, msg_type: str, payload: Dict[str, Any]) -> None:
        if self._broadcaster is not None:
            await self._broadcaster(msg_type, payload)

    async def _log_and_broadcast_event(
        self,
        severity: EventSeverity,
        source: str,
        message: str,
        data: Optional[Dict[str, Any]] = None,
    ) -> EventRecord:
        rec = self._record_event_sync(severity, source, message, data)
        await self._emit("event", rec.model_dump())
        return rec

    def _build_snapshot_sync(self) -> BoardStateSnapshot:
        raw = self._bench.get_state()
        routing_obj = (
            RoutingSnapshotModel(**raw["routing"]) if raw["routing"] is not None else None
        )
        return BoardStateSnapshot(
            backend_mode=self.backend_mode,
            board_profile=self._bench.spec.profile_id,
            power_enabled=bool(raw["power_enabled"]),
            estop_latched=self._estop_latched,
            estop_reason=self._estop_reason,
            active_preset=self._active_preset,
            active_design=self._active_design,
            sim_busy=self._sim_busy,
            sim_active_job=self._sim_active_job,
            sim_job=self._sim_job.payload() if self._sim_job else None,
            seated_tiles=raw["seated_tiles"],
            pin_labels=raw.get("pin_labels", {}),
            bay_rails=raw["bay_rails"],
            bay_ocp_limits=raw["bay_ocp_limits"],
            nets=raw["nets"],
            routing=routing_obj,
            erc=ERCReportModel(**raw["erc"]),
            supply=raw["supply"],
            calibration={**raw.get("calibration", {}), "load_error": self._cal_load_error},
            stack_policy=raw.get("stack_policy", {}),
            telemetry=raw["telemetry"],
            recent_events=list(self._events)[-60:],
            history=self._history_summary(),
        )

    async def _broadcast_snapshot(self) -> BoardStateSnapshot:
        snap = self._build_snapshot_sync()
        payload = snap.model_dump()
        self._last_snapshot = payload
        await self._emit("state_snapshot", payload)
        if self._design_dirty:
            self._design_dirty = False
            await self._emit_design_changed()
        return snap

    # ------------------------------------------------------------------
    # Undo / redo (history.py)
    # ------------------------------------------------------------------

    def _history_summary(self) -> Dict[str, Any]:
        return self._history.summary(energized=self._bench.power_enabled, sim_busy=self._sim_lock.locked())

    def _capture(self, domains) -> Dict[str, Any]:
        """Copy the state of ``domains`` (board, labels, design) so it can be put back later."""
        snap: Dict[str, Any] = {}
        b = self._bench
        if "board" in domains:
            snap["board"] = {
                "spec": b.spec,
                "tiles": dict(b.seated_tiles),
                "rails": copy.deepcopy(b.bay_rails),
                "ocp": copy.deepcopy(b.bay_ocp_limits),
                "nets": copy.deepcopy(b.nets),
                "pin_labels": copy.deepcopy(b.pin_labels),
                # routes are replaced, never edited in place, so the object itself can be kept
                "routing": b.last_routing,
                "supply": copy.deepcopy(b.supply),
                "active_preset": self._active_preset,
                "active_design": self._active_design,
                "stack_policy": copy.deepcopy(self._stack_policy),
            }
        elif "labels" in domains:
            snap["labels"] = copy.deepcopy(b.pin_labels)
        if "calibration" in domains:
            # tables are replaced, never edited in place
            snap["calibration"] = b.calibration
        if "design" in domains:
            ws = self._design
            # which design (Sub-CCT) is on the board goes with the design when the board is not recorded
            snap["design_on_board"] = self._active_design
            snap["design"] = None if ws is None else {
                "ws": ws,
                # the parsed design and its map are never edited in place; the rest is copied
                "map": ws._map,
                "fields": copy.deepcopy({
                    "stage": ws.stage,
                    "overrides": ws.overrides,
                    "rail_voltages": ws.rail_voltages,
                    "placement": ws.placement,
                    "partition": ws.partition,
                    "evaluation": ws.evaluation,
                    "recombination": ws.recombination,
                    "loop_local": ws.loop_local,
                    "project_tiles": ws.project_tiles,
                }),
            }
        return snap

    def _restore(self, snap: Dict[str, Any]) -> None:
        """Put back a :meth:`_capture` snapshot. Power, E-STOP and running jobs are never touched."""
        if "design" in snap:
            d = snap["design"]
            if d is None:
                from virtual_bench.project_tiles import set_records

                set_records([])
                self._design = None
            else:
                ws: DesignWorkspace = d["ws"]
                for k, v in copy.deepcopy(d["fields"]).items():
                    setattr(ws, k, v)
                ws._map = d["map"]
                self._design = ws
                ws.sync_project_tiles()
        if "board" in snap:
            s = snap["board"]
            if "stack_policy" in s:
                self._stack_policy = copy.deepcopy(s["stack_policy"])
                use_stack_policy(self._stack_policy)
            if s["spec"] is not self._bench.spec:
                self._bench = self._new_bench(s["spec"])
            b = self._bench
            b.stack_policy = copy.deepcopy(self._stack_policy)
            b.router.stack_policy = b.stack_policy
            # a project tile's catalog entry may have been rebuilt (pin labels): seat the current one
            b.seated_tiles = {bay: TILE_LIBRARY.get(t.part_id, t) for bay, t in s["tiles"].items()}
            b.bay_rails = copy.deepcopy(s["rails"])
            b.bay_ocp_limits = copy.deepcopy(s["ocp"])
            b.nets = copy.deepcopy(s["nets"])
            b.pin_labels = copy.deepcopy(s["pin_labels"])
            b.last_routing = s["routing"]
            b._sticky_routing = s["routing"]
            b.supply = copy.deepcopy(s["supply"])
            b.last_power_up = None
            self._active_preset = s["active_preset"]
            self._active_design = s["active_design"]
        elif "labels" in snap:
            self._bench.pin_labels = copy.deepcopy(snap["labels"])
        if "calibration" in snap and snap["calibration"].profile_id == self._bench.spec.profile_id:
            self._apply_calibration_sync(snap["calibration"])
        if "design" in snap and "board" not in snap:
            self._active_design = snap.get("design_on_board", self._active_design)
            for bay, t in list(self._bench.seated_tiles.items()):
                if t.part_id in TILE_LIBRARY:
                    self._bench.seated_tiles[bay] = TILE_LIBRARY[t.part_id]

    def _record(self, label: str, domains, before: Dict[str, Any], *, live_ok: bool = False) -> None:
        self._history.push(label, frozenset(domains), before, live_ok=live_ok)
        if "design" in domains:
            self._mark_design_changed()

    def _mark_design_changed(self) -> None:
        """The design workspace changed: the next snapshot broadcast also sends ``design_changed``."""
        self._design_rev += 1
        self._design_dirty = True

    async def _emit_design_changed(self) -> None:
        """Tell every client (other tabs too) that the design changed, so they re-read GET /api/design."""
        ws = self._design
        await self._emit("design_changed", {
            "rev": self._design_rev,
            "design": ws.name if ws is not None else None,
            "active_design": self._active_design,
        })

    def _refuse_if_design_job(self, action: str) -> None:
        """Evaluate and recombine read the design for minutes; refuse edits to it meanwhile (BE-03 / RT-12)."""
        if self._design_job is not None:
            raise SimBusyError(
                f"Cannot {action} while the {self._design_job} runs: it is reading this design. "
                "Wait for it to finish, or cancel it, then try again."
            )

    async def get_history(self) -> Dict[str, Any]:
        return self._history_summary()

    async def _step_history(self, verb: str) -> Dict[str, Any]:
        src, dst = (
            (self._history.undo_stack, self._history.redo_stack)
            if verb == "undo"
            else (self._history.redo_stack, self._history.undo_stack)
        )
        async with self._state_lock:
            self._history.end_group()
            if not src:
                raise ValueError(f"Nothing to {verb}.")
            entry = src[-1]
            reason = self._history.blocked_reason(entry, verb, self._bench.power_enabled, self._sim_lock.locked())
            if reason is not None:
                # "interlock" -> HTTP 409, like the edit itself would get
                if self._sim_lock.locked() and "design" in entry.domains:
                    raise SimBusyError(reason)
                raise InterlockError(f"Hardware interlock active: {reason}")
            current = self._capture(entry.domains)
            self._restore(entry.snapshot)
            src.pop()
            dst.append(HistoryEntry(entry.label, entry.domains, entry.live_ok, current))
            if "design" in entry.domains:
                self._mark_design_changed()
            await self._log_and_broadcast_event(
                "INFO",
                "history",
                f"{'Undid' if verb == 'undo' else 'Redid'}: {entry.label}.",
                {"verb": verb, "label": entry.label, "domains": sorted(entry.domains)},
            )
            snap = await self._broadcast_snapshot()
        design = await asyncio.to_thread(self._design.view) if self._design is not None else None
        return {"undone" if verb == "undo" else "redone": entry.label, "entry": entry.public(),
                "state": snap.model_dump(), "design": design, "history": snap.history}

    async def undo(self) -> Dict[str, Any]:
        """Revert the newest recorded edit."""
        return await self._step_history("undo")

    async def redo(self) -> Dict[str, Any]:
        """Re-apply the newest undone edit."""
        return await self._step_history("redo")

    async def history_group(self, action: str, label: str = "") -> Dict[str, Any]:
        """Begin/end a group: every edit in between becomes one undo step (opening a project)."""
        async with self._state_lock:
            if action == "begin":
                self._history.begin_group(label or "Several edits", self._capture(ALL_DOMAINS))
            elif action == "end":
                self._history.end_group()
            else:
                raise ValueError("History group action must be 'begin' or 'end'.")
            snap = await self._broadcast_snapshot()
        return {"history": snap.history}

    def _auto_route_if_nets_sync(self) -> None:
        if self._bench.nets and not self._bench.power_enabled:
            self._bench.route_all()

    def _apply_preset_sync(self, preset_id: str) -> None:
        if preset_id not in PRESETS:
            raise ValueError(f"Unknown preset '{preset_id}'. Available: {list(PRESETS.keys())}")
        preset = PRESETS[preset_id]
        needs = preset.get("board_profile")
        if needs and needs != self._bench.spec.profile_id:
            raise ValueError(
                f"Preset '{preset_id}' needs the '{needs}' board profile "
                f"(current: '{self._bench.spec.profile_id}'). Switch profile first."
            )
        if self._bench.power_enabled:
            # SAFE-03 / X-12: refuse like every other board edit; never silently power down
            raise InterlockError(
                "Hardware interlock active: de-energize before loading a preset."
            )
        self._bench.clear_board()
        # Presets start from the default bench supply plus whatever they declare.
        self._bench.supply = SupplySettings.from_dict(preset.get("supply", {}), base=SupplySettings())
        self._bench.last_power_up = None
        # The E-STOP latch is left alone: only clear_estop() clears it (SAFE-01 / X-01).
        for bay_id, part_id in preset["tiles"].items():
            self._bench.place_tile(bay_id, part_id)
        for bay_id, rails in preset["rails"].items():
            for rail_name, voltage_v in rails.items():
                self._bench.set_rail(bay_id, rail_name, float(voltage_v))
        for net_cfg in preset["nets"]:
            self._bench.connect_net(
                LogicalNet(
                    name=net_cfg["name"],
                    endpoints=[tuple(ep) for ep in net_cfg["endpoints"]],
                    net_class=net_cfg.get("net_class", "AUTO"),
                    est_current_ma=float(net_cfg.get("est_current_ma", 1.0)),
                    max_voltage_v=float(net_cfg.get("max_voltage_v", 3.3)),
                    min_voltage_v=float(net_cfg.get("min_voltage_v", 0.0)),
                )
            )
        self._auto_route_if_nets_sync()
        self._active_preset = preset_id
        self._active_design = None

    # ------------------------------------------------------------------
    # Catalog & State Reads
    # ------------------------------------------------------------------

    async def get_catalog(self) -> CatalogResponse:
        spec = self._bench.spec
        bays_info = {
            bid: {
                "bay_id": bay.bay_id,
                "zone": bay.zone,
                "num_pins": bay.num_pins,
                "power_pads": list(bay.power_pads),
                "fpga_pins": list(bay.fpga_pins),
                "od_pins": list(bay.od_pins),
                "analog_pins": list(bay.analog_pins),
                "bridge_pins": list(bay.bridge_pins),
                "power_relay_pins": list(bay.power_relay_pins),
                "power_ctrl_pins": list(bay.power_ctrl_pins),
                "has_od_bus": bool(bay.od_pins),
                "has_fpga": bool(bay.fpga_pins),
                "has_analog_matrix": bool(bay.analog_pins),
                "hv_abus_pins": list(bay.hv_abus_pins),
                "has_power_relays": bool(bay.power_relay_pins),
                "ina219_addr": bay.ina219_addr,
                "module": bay.module,
                "x_mm": bay.x_mm,
                "y_mm": bay.y_mm,
                "allowed_rails": list(ZONE_ALLOWED_RAILS[bay.zone]),
                "voltage_limits": list(ZONE_VOLTAGE_LIMITS[bay.zone]),
            }
            for bid, bay in spec.bays.items()
        }
        board_spec_payload = {
            "name": spec.name,
            "profile_id": spec.profile_id,
            "num_modules": spec.num_modules,
            "profiles": [{"id": pid, "name": pname} for pid, pname in BOARD_PROFILES.items()],
            "zone_bays": {z: spec.zone_bays(z) for z in ("DIGITAL", "ANALOG", "POWER")},
            "bays": bays_info,
            "num_analog_buses": spec.num_analog_buses,
            "num_bridge_lines": spec.num_bridge_lines,
            "num_od_buses": spec.num_od_buses,
            "bridge_pins_per_digital_bay": spec.bridge_pins_per_digital_bay,
            "rc_blocks": list(spec.rc_blocks),
            "scope_channels": list(spec.scope_channels),
            "awg_channels": list(spec.awg_channels),
            "instruments": [
                *spec.scope_channels,
                *spec.awg_channels,
                "DMM_SMU",
                "ELOAD",
                "LOGIC_ANALYZER",
            ],
            "total_crosspoint_switches": spec.total_crosspoint_switches(),
            "ch446q_ic_count": spec.ch446q_ic_count(),
            "num_hv_abus": spec.num_hv_abus,
            "hv_abus_taps": spec.hv_abus_taps(),
            "adg1414_ic_count": spec.adg1414_ic_count(),
            # ADR-004: flat (one shared matrix) or hierarchical (per-module lanes + global lanes)
            "fabric": spec.fabric,
            "global_lanes": spec.global_lanes.to_dict() if spec.hierarchical else None,
            "bay_modules": {bid: bay.module for bid, bay in spec.bays.items()},
        }
        return CatalogResponse(
            backend_mode=self.backend_mode,
            board_spec=board_spec_payload,
            zone_allowed_rails={z: list(rs) for z, rs in ZONE_ALLOWED_RAILS.items()},
            zone_voltage_limits={z: [lo, hi] for z, (lo, hi) in ZONE_VOLTAGE_LIMITS.items()},
            zone_default_ocp_a=dict(ZONE_DEFAULT_OCP_A),
            zone_max_ocp_a=dict(ZONE_MAX_OCP_A),
            net_classes=sorted(VALID_NET_CLASSES),
            tiles=[t.to_dict() for t in TILE_LIBRARY.values()],
            presets=[
                PresetSummary(
                    id=pid,
                    name=cfg["name"],
                    description=cfg["description"],
                    has_intentional_fault=bool(cfg.get("has_intentional_fault", False)),
                )
                for pid, cfg in PRESETS.items()
                if cfg.get("board_profile") in (None, spec.profile_id)
            ],
        )

    async def get_state(self) -> BoardStateSnapshot:
        async with self._state_lock:
            return self._build_snapshot_sync()

    async def get_events(self, limit: int = 100) -> List[EventRecord]:
        async with self._state_lock:
            return list(self._events)[-max(1, min(limit, 250)) :]

    # ------------------------------------------------------------------
    # Board Configuration Mutations (Interlocked while Energized)
    # ------------------------------------------------------------------

    async def place_tile(self, req: PlaceTileRequest) -> Dict[str, Any]:
        async with self._state_lock:
            before = self._capture({"board"})
            res = self._bench.place_tile(req.bay_id, req.part_id)
            self._auto_route_if_nets_sync()
            self._record(f"Place {req.part_id} in {req.bay_id}", {"board"}, before)
            await self._log_and_broadcast_event(
                "INFO",
                "board",
                f"Placed {req.part_id} into bay {req.bay_id} ({res['zone']} zone).",
                res,
            )
            snap = await self._broadcast_snapshot()
        return {"result": res, "state": snap.model_dump()}

    async def remove_tile(self, bay_id: str) -> Dict[str, Any]:
        async with self._state_lock:
            before = self._capture({"board"})
            res = self._bench.remove_tile(bay_id)
            self._auto_route_if_nets_sync()
            if res["removed"]:
                self._record(f"Remove {res['part_id']} from {bay_id}", {"board"}, before)
            await self._log_and_broadcast_event(
                "INFO",
                "board",
                f"Removed tile {res['part_id'] or '(empty)'} from bay {bay_id}.",
                res,
            )
            snap = await self._broadcast_snapshot()
        return {"result": res, "state": snap.model_dump()}

    async def set_pin_labels(self, bay_id: str, req: PinLabelsRequest) -> Dict[str, Any]:
        """Display-only pin aliases for this design. Allowed while energized: no route or ERC reads them."""
        async with self._state_lock:
            tile = self._bench.seated_tiles.get(bay_id)
            if tile is None:
                raise ValueError(f"Bay '{bay_id}' has no tile; seat one before renaming its pins.")
            # Check every pin first so a bad entry changes nothing.
            for k, v in req.labels.items():
                if int(k) not in tile.pins:
                    raise ValueError(f"'{tile.part_id}' in '{bay_id}' has no pin P{k}.")
                clean_pin_label(v)
            changed = []
            before = self._capture({"labels"})
            for k, v in sorted(req.labels.items(), key=lambda kv: int(kv[0])):
                old_label = self._bench.pin_label(bay_id, int(k))
                res = self._bench.set_pin_label(bay_id, int(k), v)
                if res["label"] != old_label:
                    changed.append(f"P{k} {old_label} → {res['label']}")
            if changed:
                self._record(f"Rename pins on {bay_id}", {"labels"}, before, live_ok=True)
                await self._log_and_broadcast_event(
                    "INFO", "board", f"Renamed pins on {bay_id} ({tile.part_id}): {', '.join(changed)}.",
                    {"bay_id": bay_id, "labels": dict(req.labels)},
                )
            snap = await self._broadcast_snapshot()
        return {"bay_id": bay_id, "pin_labels": snap.pin_labels.get(bay_id, {}), "state": snap.model_dump()}

    async def set_rail(self, req: SetRailRequest) -> Dict[str, Any]:
        async with self._state_lock:
            before = self._capture({"board"})
            res = self._bench.set_rail(
                req.bay_id,
                req.rail_name,
                req.voltage_v,
                current_limit_a=req.current_limit_a,
            )
            self._record(f"Set {req.bay_id}.{res['rail']} to {res['voltage_v']:g} V", {"board"}, before)
            await self._log_and_broadcast_event(
                "INFO",
                "rails",
                f"Set {req.bay_id}.{res['rail']} = {res['voltage_v']:.2f} V (OCP {res['current_limit_a']:.3f} A).",
                res,
            )
            snap = await self._broadcast_snapshot()
        return {"result": res, "state": snap.model_dump()}

    async def set_supply(self, settings: Dict[str, Any]) -> Dict[str, Any]:
        async with self._state_lock:
            before = self._capture({"board"})
            res = self._bench.set_supply(settings)
            self._record("Change bench supply settings", {"board"}, before)
            mode = f"soft start {res['ramp_ms']:g} ms" if res["soft_start"] else "soft start off"
            await self._log_and_broadcast_event(
                "INFO",
                "supply",
                f"Bench supply: limit {res['current_limit_a']:.2f} A, {mode}, "
                f"{len(res['expected_transients'])} expected transient(s).",
                res,
            )
            snap = await self._broadcast_snapshot()
        return {"result": res, "state": snap.model_dump()}

    async def clear_rail(self, bay_id: str, rail_name: Optional[str] = None) -> Dict[str, Any]:
        async with self._state_lock:
            before = self._capture({"board"})
            res = self._bench.clear_rail(bay_id, rail_name)
            if res["cleared_rails"]:
                self._record(f"Clear {', '.join(res['cleared_rails'])} on {bay_id}", {"board"}, before)
            await self._log_and_broadcast_event(
                "INFO",
                "rails",
                f"Cleared rails on {bay_id}: {res['cleared_rails'] or ['none']}.",
                res,
            )
            snap = await self._broadcast_snapshot()
        return {"result": res, "state": snap.model_dump()}

    async def connect_net(self, req: ConnectNetRequest) -> Dict[str, Any]:
        async with self._state_lock:
            net = LogicalNet(
                name=req.name,
                endpoints=[tuple(ep) for ep in req.endpoints],
                net_class=req.net_class,  # type: ignore[arg-type]
                est_current_ma=req.est_current_ma,
                max_voltage_v=req.max_voltage_v,
                min_voltage_v=req.min_voltage_v,
                stack=req.stack,
            )
            before = self._capture({"board"})
            old = next((n for n in self._bench.nets if n.name == req.name), None)
            existed = old is not None
            if old is not None and "stack" not in req.model_fields_set:
                net.stack = old.stack  # editing a net keeps its parallel-path override
            res = self._bench.connect_net(net)
            self._auto_route_if_nets_sync()
            self._record(f"{'Edit' if existed else 'Connect'} net {req.name}", {"board"}, before)
            await self._log_and_broadcast_event(
                "INFO",
                "router",
                f"Connected net '{req.name}' ({len(req.endpoints)} endpoints).",
                res,
            )
            snap = await self._broadcast_snapshot()
        return {"result": res, "state": snap.model_dump()}

    async def disconnect_net(self, net_name: str) -> Dict[str, Any]:
        async with self._state_lock:
            before = self._capture({"board"})
            res = self._bench.disconnect_net(net_name)
            self._auto_route_if_nets_sync()
            if res["removed"]:
                self._record(f"Delete net {net_name}", {"board"}, before)
            await self._log_and_broadcast_event(
                "INFO",
                "router",
                f"Disconnected net '{net_name}'.",
                res,
            )
            snap = await self._broadcast_snapshot()
        return {"result": res, "state": snap.model_dump()}

    async def route_all(self, fresh: bool = False) -> Dict[str, Any]:
        async with self._state_lock:
            routing = self._bench.route_all(fresh=fresh)
            sev: EventSeverity = "INFO" if routing.success else "WARN"
            failed_strs = [f"{n}: {r}" for n, r in routing.failed_nets]
            stacked = [a for a in routing.allocations if a.stack_buses]
            msg = (
                f"AutoRouter succeeded: {len(routing.allocations)} net(s) routed"
                + (" from scratch" if fresh else "")
                + (f", {len(stacked)} on parallel paths" if stacked else "")
                + (f", {len(routing.moved_nets)} moved lane ({', '.join(routing.moved_nets)})" if routing.moved_nets else "")
                + (f"; rip-up and reroute fitted {', '.join(routing.rerouted_nets)} by moving "
                   f"{', '.join(routing.ripped_up_nets)}" if routing.rerouted_nets else "")
                + "."
                if routing.success
                else f"AutoRouter failed on {len(failed_strs)} net(s): {', '.join(failed_strs)}."
            )
            await self._log_and_broadcast_event(
                sev,
                "router",
                msg,
                {"success": routing.success, "failed_nets": failed_strs, "fresh": fresh,
                 "moved_nets": list(routing.moved_nets), "stacked_nets": {a.net_name: a.paths for a in stacked},
                 **({"rerouted_nets": list(routing.rerouted_nets), "ripped_up_nets": list(routing.ripped_up_nets)}
                    if routing.rerouted_nets else {})},
            )
            snap = await self._broadcast_snapshot()
        return {"routing": snap.routing.model_dump() if snap.routing else None, "state": snap.model_dump()}

    async def set_net_stack(self, net_name: str, paths: Optional[int]) -> Dict[str, Any]:
        async with self._state_lock:
            before = self._capture({"board"})
            res = self._bench.set_net_stack(net_name, paths)
            self._record(
                f"Use the default paths for {net_name}" if paths is None
                else f"Route {net_name} on {paths} parallel path(s)",
                {"board"}, before,
            )
            alloc = next((a for a in (self._bench.last_routing.allocations if self._bench.last_routing else [])
                          if a.net_name == net_name), None)
            got = alloc.paths if alloc else None
            await self._log_and_broadcast_event(
                "INFO" if (paths is None or got is None or got >= paths) else "WARN",
                "router",
                f"Net '{net_name}': {'default' if paths is None else paths} parallel path(s) requested"
                + (f", {got} placed (R {alloc.r_series_single_ohm:g} -> {alloc.r_series_ohm:g} ohm)" if alloc else "")
                + (" - not enough spare lanes for more." if (paths and got and got < paths) else "."),
                {**res, "paths_routed": got},
            )
            snap = await self._broadcast_snapshot()
        return {"result": {**res, "paths_routed": got}, "state": snap.model_dump()}

    async def set_stack_policy(self, req: Any) -> Dict[str, Any]:
        data = {k: v for k, v in (req.model_dump() if hasattr(req, "model_dump") else dict(req)).items() if v is not None}
        async with self._state_lock:
            policy = StackPolicy.from_dict(data, base=self._stack_policy)
            before = self._capture({"board"})
            self._bench.set_stack_policy(copy.deepcopy(policy))
            self._stack_policy = policy
            use_stack_policy(policy)
            self._record(f"Set path stacking to {policy.preset}", {"board"}, before)
            await self._log_and_broadcast_event(
                "INFO", "router", f"Parallel-path stacking set to '{policy.preset}'.", policy.to_dict()
            )
            snap = await self._broadcast_snapshot()
        return {"stack_policy": policy.to_dict(), "state": snap.model_dump()}

    async def get_calibration(self) -> Dict[str, Any]:
        async with self._state_lock:
            cal = self._bench.calibration
            return {
                "calibration": cal.to_dict(),
                "path": str(self._cal_store.path(cal.profile_id)),
                "load_error": self._cal_load_error,
            }

    async def set_calibration(self, table: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        async with self._state_lock:
            spec = self._bench.spec
            if table is None:
                cal = BoardCalibration.datasheet(spec.profile_id)
            else:
                cal = BoardCalibration.from_dict(table, spec=spec, graph=self._bench.router.base_graph)
            before = self._capture({"calibration"})
            self._apply_calibration_sync(cal)
            label = (
                "Use datasheet switch resistance" if cal.is_datasheet
                else f"Load calibration for board {cal.board_serial}"
            )
            self._record(label, {"calibration"}, before)
            await self._log_and_broadcast_event(
                "INFO", "calibration",
                f"{label} ({spec.name}); routes and the twin now use "
                f"{'datasheet values' if cal.is_datasheet else 'the measured table'}.",
                cal.summary(),
            )
            snap = await self._broadcast_snapshot()
        return {"calibration": cal.to_dict(), "state": snap.model_dump()}

    async def run_erc(self) -> Dict[str, Any]:
        async with self._state_lock:
            snap = self._build_snapshot_sync()
            erc = snap.erc
            sev: EventSeverity = "INFO" if erc.passed else "ERC_BLOCK"
            await self._log_and_broadcast_event(
                sev,
                "erc",
                f"ERC {'PASS' if erc.passed else 'FAIL'}: {len(erc.errors)} error(s), {len(erc.warnings)} warning(s).",
                {"passed": erc.passed, "error_codes": [e.code for e in erc.errors]},
            )
            snap = await self._broadcast_snapshot()
        return {"erc": snap.erc.model_dump(), "state": snap.model_dump()}

    # ------------------------------------------------------------------
    # Safety, Energize, De-Energize, E-STOP & Reset
    # ------------------------------------------------------------------

    async def energize(self) -> Dict[str, Any]:
        async with self._state_lock:
            if self._estop_latched:
                res = {
                    "energized": False,
                    "blocked_by_estop": True,
                    "estop_reason": self._estop_reason,
                    "erc_passed": False,
                    "erc_errors": [
                        {
                            "code": "ESTOP_LATCHED",
                            "severity": "ERROR",
                            "bay_id": None,
                            "net_name": None,
                            "message": f"E-STOP is latched ({self._estop_reason}). Inspect board and clear E-STOP before energizing.",
                        }
                    ],
                }
                await self._log_and_broadcast_event(
                    "ESTOP",
                    "safety",
                    f"ENERGIZE blocked: E-STOP latch active ({self._estop_reason}).",
                    res,
                )
                snap = await self._broadcast_snapshot()
                return {"result": res, "state": snap.model_dump()}

            checks = await asyncio.to_thread(self._project_tile_gate_sync)
            failed_checks = [c for c in checks if not c["ok"]]
            if failed_checks:
                res = {
                    "energized": False,
                    "erc_passed": False,
                    "project_tile_check": checks,
                    "erc_errors": [
                        {"code": c["code"] or "PROJECT_TILE_MISMATCH", "severity": "ERROR", "bay_id": c["bay"],
                         "net_name": None, "message": msg}
                        for c in failed_checks for msg in c["problems"]
                    ],
                }
                await self._log_and_broadcast_event(
                    "ERC_BLOCK",
                    "safety",
                    "ENERGIZE BLOCKED by the project tile check: "
                    + "; ".join(c["problems"][0] for c in failed_checks if c["problems"]),
                    res,
                )
                snap = await self._broadcast_snapshot()
                return {"result": res, "state": snap.model_dump()}
            for c in checks:
                g = ", ".join(f"{x['from']}->{x['to']} {x['measured']:.4g} (design {x['design']:.4g})" for x in c.get("gains", []))
                await self._log_and_broadcast_event(
                    "INFO", "safety", f"Project tile {c['tile']} in {c['bay']}: ID chip and loop check OK" + (f" ({g})." if g else "."), c
                )

            if self._estop_latched:
                # E-STOP arrived while the project tile check ran (it does not take the lock): stay off
                raise InterlockError(
                    f"E-STOP latched during ENERGIZE ({self._estop_reason}); power stays off. Clear the E-STOP first."
                )
            res = self._bench.energize()
            if checks:
                res["project_tile_check"] = checks
            if res["energized"]:
                await self._log_and_broadcast_event(
                    "INFO",
                    "safety",
                    f"Bench ENERGIZED safely ({res['routed_nets']} routed net(s), {len(res.get('erc_warnings', []))} warning(s)).",
                    res,
                )
                pu = res.get("power_up") or {}
                for w in pu.get("transient_warnings", []):
                    await self._log_and_broadcast_event("WARN", "supply", w["message"], w)
            elif res.get("supply_trip"):
                for e in res.get("erc_errors", []):
                    await self._log_and_broadcast_event("ERROR", "supply", e["message"], e)
                await self._log_and_broadcast_event(
                    "ERC_BLOCK",
                    "safety",
                    "ENERGIZE ABORTED: supply/eFuse current-limit trip during power-up. Rails are off.",
                    {"power_up": {k: v for k, v in (res.get("power_up") or {}).items() if k != "waveform"}},
                )
            else:
                err_codes = [e["code"] for e in res.get("erc_errors", [])]
                failed = [
                    f"{n}: {r}" if isinstance(n, str) else str(n)
                    for item in res.get("failed_nets", [])
                    for n, r in ([item] if isinstance(item, (list, tuple)) and len(item) == 2 else [(str(item), "")])
                ]
                detail = ", ".join(err_codes) if err_codes else f"Routing failed: {', '.join(failed)}"
                await self._log_and_broadcast_event(
                    "ERC_BLOCK",
                    "safety",
                    f"ENERGIZE BLOCKED by pre-energize safety gate ({detail}).",
                    res,
                )
            snap = await self._broadcast_snapshot()
        return {"result": res, "state": snap.model_dump()}

    async def de_energize(self) -> Dict[str, Any]:
        async with self._state_lock:
            res = self._bench.de_energize()
            await self._log_and_broadcast_event(
                "INFO",
                "safety",
                "Bench safely DE-ENERGIZED. Board mutations unlocked.",
                res,
            )
            snap = await self._broadcast_snapshot()
        return {"result": res, "state": snap.model_dump()}

    async def estop(self, reason: str = "operator_estop") -> Dict[str, Any]:
        """Kill power and latch, before anything else and without waiting for any lock (SAFE-02).

        Power goes off and the latch is set in the first synchronous step, so no lock holder, slow
        WebSocket client or running job can delay it. Only the notification afterwards is async.
        """
        res = self._bench.estop(reason=reason)
        self._estop_latched = True
        self._estop_reason = reason
        await self._log_and_broadcast_event(
            "ESTOP",
            "safety",
            f"E-STOP TRIGGERED ({reason}) — all bay rails killed immediately and latched.",
            res,
        )
        if self._state_lock.locked():
            # Another edit is in progress (maybe in a worker thread that is changing the board), so
            # the board may be mid-change. Send the last full snapshot with the safety fields made
            # current; the edit broadcasts a fresh snapshot, latch included, when it finishes.
            state: Dict[str, Any] = {
                **(self._last_snapshot or self._build_snapshot_sync().model_dump()),
                "power_enabled": bool(self._bench.power_enabled),
                "estop_latched": self._estop_latched,
                "estop_reason": self._estop_reason,
            }
            await self._emit("state_snapshot", state)
        else:
            state = (await self._broadcast_snapshot()).model_dump()
        return {"result": res, "state": state}

    async def report_error(self, message: str, data: Optional[Dict[str, Any]] = None) -> None:
        """Put a daemon error (an unhandled 500) in the event console, so the UI hint is true."""
        await self._log_and_broadcast_event("ERROR", "daemon", message, data or {})

    async def safe_shutdown(self) -> None:
        """Daemon is stopping: rails off without waiting for any lock (X-04 lifespan hook)."""
        if self._bench.power_enabled:
            self._bench.de_energize()
            log.warning("Daemon shutdown: bench de-energized.")
        if self._sim_job is not None:
            self._sim_job.cancel.set()  # kills ngspice, so a long run doesn't outlive the daemon

    async def clear_estop(self) -> Dict[str, Any]:
        async with self._state_lock:
            was_latched = self._estop_latched
            self._estop_latched = False
            self._estop_reason = None
            await self._log_and_broadcast_event(
                "INFO",
                "safety",
                "E-STOP latch cleared by operator (rails remain OFF until ENERGIZE).",
                {"was_latched": was_latched},
            )
            snap = await self._broadcast_snapshot()
        return {"cleared": True, "was_latched": was_latched, "state": snap.model_dump()}

    async def reset_board(self) -> Dict[str, Any]:
        async with self._state_lock:
            if self._bench.power_enabled:
                raise InterlockError("Hardware interlock active: de-energize before clearing the board.")
            before = self._capture({"board"})
            self._bench.clear_board()
            if before["board"]["tiles"] or before["board"]["nets"] or before["board"]["rails"]:
                self._record("Clear the board", {"board"}, before)
            # the E-STOP latch survives a cleared board: only clear_estop() clears it
            self._active_preset = None
            self._active_design = None
            await self._log_and_broadcast_event(
                "INFO",
                "board",
                "Board cleared to empty state (all tiles, rails, nets removed).",
                {},
            )
            snap = await self._broadcast_snapshot()
        return {"cleared": True, "state": snap.model_dump()}

    async def set_board_profile(self, profile_id: str) -> Dict[str, Any]:
        async with self._state_lock:
            if profile_id not in BOARD_PROFILES:
                raise ValueError(f"Unknown board profile '{profile_id}'. Available: {list(BOARD_PROFILES)}")
            if self._bench.power_enabled:
                raise InterlockError(
                    "Hardware interlock active: cannot change the board profile while the bench is energized."
                )
            before = self._capture(ALL_DOMAINS)
            self._bench = self._new_bench(build_board_spec(profile_id))
            self._active_preset = None
            self._active_design = None
            if self._design is not None:
                self._design.placement = None
                self._design.partition = None
            self._record(f"Switch board to {self._bench.spec.name}", ALL_DOMAINS, before)
            await self._log_and_broadcast_event(
                "INFO",
                "board",
                f"Board profile set to {self._bench.spec.name}; board cleared.",
                {"board_profile": profile_id},
            )
            snap = await self._broadcast_snapshot()
        return {"board_profile": profile_id, "state": snap.model_dump()}

    async def load_preset(self, preset_id: str) -> Dict[str, Any]:
        async with self._state_lock:
            before = self._capture({"board"})
            self._apply_preset_sync(preset_id)
            preset = PRESETS[preset_id]
            self._record(f"Load preset \u201c{preset['name']}\u201d", {"board"}, before)
            sev: EventSeverity = "WARN" if preset.get("has_intentional_fault") else "INFO"
            await self._log_and_broadcast_event(
                sev,
                "preset",
                f"Loaded preset '{preset['name']}'.",
                {"preset_id": preset_id, "has_intentional_fault": preset.get("has_intentional_fault", False)},
            )
            snap = await self._broadcast_snapshot()
        return {"preset_id": preset_id, "state": snap.model_dump()}

    # ------------------------------------------------------------------
    # Live P0.5 SPICE Export & Async On-Demand Instruments
    # ------------------------------------------------------------------

    async def export_spice(self, req: SpiceExportRequest) -> Dict[str, Any]:
        async with self._state_lock:
            if not self._bench.nets:
                return {
                    "top_subckt_name": "tessera_board_interconnect",
                    "net_count": 0,
                    "failed_nets": [],
                    "port_map": {},
                    "spice_text": "* No logical nets configured on the board yet.\n",
                }
            export = self._bench.export_spice_netlist(
                include_inductance=req.include_inductance,
                include_instrument_loads=req.include_instrument_loads,
                allow_partial=req.allow_partial,
            )
            failed_nets = (
                [f"{n}: {r}" for n, r in self._bench.last_routing.failed_nets]
                if self._bench.last_routing is not None
                else []
            )
            return {
                "top_subckt_name": export.top_subckt_name,
                "net_count": len(export.net_exports),
                "failed_nets": failed_nets,
                "port_map": dict(export.port_map),
                "nets": [
                    {
                        "net_name": ne.net_name,
                        "subckt_name": ne.subckt_name,
                        "resource": ne.resource,
                        "total_c_pf": ne.total_c_pf,
                        "c_bus_shunt_pf": ne.c_bus_shunt_pf,
                        "max_pair_r_ohm": ne.max_pair_r_ohm,
                        "max_pair_l_nh": ne.max_pair_l_nh,
                    }
                    for ne in export.net_exports
                ],
                "spice_text": export.spice_text,
            }

    async def _set_sim_status(self, busy: bool, job: Optional[str]) -> None:
        self._sim_busy = busy
        self._sim_active_job = job
        await self._emit("sim_status", {"sim_busy": busy, "sim_active_job": job})

    async def _run_job(self, kind: str, title: str, job_prefix: str,
                       fn: Callable[[Callable[[str, int, int], None], threading.Event], _T]) -> _T:
        """Run ``fn(progress, cancel)`` in a worker thread as a cancellable job. The caller holds the sim lock.

        Progress goes out as ``sim_job`` WebSocket messages (and in the state snapshot, so a page that
        reloads mid-run picks it up). A cancelled job raises SimCancelledError; ``fn`` must leave the
        project unchanged in that case (the workspace only stores a result once a run finishes).
        """
        job = SimJob(kind, title)
        self._sim_job = job
        loop = asyncio.get_running_loop()
        delay = self.sim_delay_s

        def progress(label: str, done: int, total: int) -> None:
            job.label, job.done, job.total = label, done, max(total, 1)
            job.step_started = time.time()
            status = f"{job_prefix}:{label}" if done < total else job_prefix
            asyncio.run_coroutine_threadsafe(self._job_progress(job, status), loop)
            # Slow-sim test mode: hold each run back; a cancel during the wait stops the job at once.
            if delay > 0 and done < total and job.cancel.wait(delay):
                raise DeckCancelled("Cancelled.")

        if delay > 0:
            await self._log_and_broadcast_event(
                "WARN", "ngspice",
                f"Slow-sim test mode: waiting {delay:g} s before each ngspice run of '{title}'.",
                {"job": job.id, "sim_delay_s": delay},
            )

        await self._set_sim_status(True, job_prefix)
        await self._emit("sim_job", job.payload())
        try:
            result = await asyncio.to_thread(fn, progress, job.cancel)
        except DeckCancelled as exc:
            job.state = "cancelled"
            job.message = f"{title} cancelled after {time.time() - job.started:.0f} s. Nothing was changed."
            await self._emit("sim_job", job.payload())
            await self._log_and_broadcast_event("WARN", "ngspice", job.message, {"job": job.id, "kind": kind})
            raise SimCancelledError(job.message) from exc
        except Exception as exc:
            job.state = "failed"
            job.message = str(exc).splitlines()[0] if str(exc) else type(exc).__name__
            await self._emit("sim_job", job.payload())
            raise
        finally:
            self._sim_job = None
            await self._set_sim_status(False, None)
        job.state, job.done = "done", job.total
        await self._emit("sim_job", job.payload())
        return result

    async def _job_progress(self, job: SimJob, status: str) -> None:
        if self._sim_job is not job or job.state not in ("running", "cancelling"):
            return
        self._sim_active_job = status
        await self._emit("sim_status", {"sim_busy": True, "sim_active_job": status})
        await self._emit("sim_job", job.payload())

    async def cancel_sim(self, job_id: Optional[str] = None) -> Dict[str, Any]:
        """Ask the running job to stop. ngspice is killed within about half a second; the request that
        started the job then fails with SimCancelledError and the project keeps its previous results."""
        job = self._sim_job
        if job is None:
            return {"cancelled": False, "detail": "No simulation is running."}
        if job_id and job_id != job.id:
            return {"cancelled": False, "detail": "That simulation has already finished.", "job": job.payload()}
        if job.state == "running":
            job.state = "cancelling"
            job.cancel.set()
            await self._emit("sim_job", job.payload())
            await self._log_and_broadcast_event("INFO", "ngspice", f"Cancelling: {job.title}...", {"job": job.id})
        return {"cancelled": True, "job": job.payload()}

    async def capture_scope(self, req: ScopeCaptureRequest) -> Dict[str, Any]:
        async with self._state_lock:
            live_ctx = {
                "power_enabled": self._bench.power_enabled,
                "seated_tile_ids": {bid: t.part_id for bid, t in self._bench.seated_tiles.items()},
                "routed_nets": [
                    {
                        "net_name": a.net_name,
                        "resource": a.resource,
                        "r_series_ohm": a.r_series_ohm,
                        "c_total_pf": a.c_total_pf,
                        "t_pd_ns": a.t_pd_ns,
                    }
                    for a in (self._bench.last_routing.allocations if self._bench.last_routing else [])
                ],
            }

        async with self._sim_lock:
            await self._set_sim_status(True, f"ngspice:{req.mode}")
            await self._log_and_broadcast_event(
                "SIM",
                "ngspice",
                f"Starting live ngspice capture ({req.mode})...",
                {"mode": req.mode},
            )
            t0 = time.perf_counter()
            try:
                if req.mode == "opamp_parasitics":
                    rf_list = req.rf_ohms_list or [2000.0, 10000.0, 22000.0, 47000.0, 100000.0]
                    data = await asyncio.to_thread(
                        sim_opamp_matrix_parasitics,
                        rf_ohms_list=rf_list,
                        spec=self._bench.spec,
                    )
                elif req.mode == "i2c":
                    data = await asyncio.to_thread(
                        sim_i2c_switch_comparison,
                        pullup_ohms=req.pullup_ohms,
                        bus_freq_hz=req.bus_freq_hz,
                        spec=self._bench.spec,
                    )
                elif req.mode == "psrr_replay":
                    data = await asyncio.to_thread(sim_psrr_ripple_replay)
                elif req.mode == "cosim":
                    data = await asyncio.to_thread(characterize_and_cosim)
                else:
                    raise ValueError(f"Unsupported scope mode '{req.mode}'.")
            except Exception as exc:
                await self._log_and_broadcast_event(
                    "ERROR",
                    "ngspice",
                    f"ngspice capture ({req.mode}) failed: {exc}",
                    {"mode": req.mode},
                )
                raise
            finally:
                await self._set_sim_status(False, None)

            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 1)
            data["elapsed_ms"] = elapsed_ms
            data["captured_at"] = _now_iso()
            data["live_board_context"] = live_ctx
            await self._log_and_broadcast_event(
                "SIM",
                "ngspice",
                f"Completed live ngspice capture ({req.mode}) in {elapsed_ms:.0f} ms.",
                {"mode": req.mode, "elapsed_ms": elapsed_ms},
            )
            return data

    async def run_spice_deck(self, req: SpiceRunRequest) -> Dict[str, Any]:
        """Run an imported deck as it is (ADR-002 stage 1). One run at a time: a second request
        while any simulation holds the sim lock is refused instead of queued, because a whole
        design can take minutes."""
        if self._sim_lock.locked():
            raise SimBusyError(
                f"A simulation is already running ({self._sim_active_job or 'ngspice'}). Wait for it to finish."
            )
        async with self._sim_lock:
            job = f"ngspice:deck:{req.deck_name}"
            await self._log_and_broadcast_event(
                "SIM", "ngspice", f"Simulating imported deck '{req.deck_name}' as it is...", {"deck": req.deck_name}
            )

            def work(progress: Callable[[str, int, int], None], cancel: threading.Event) -> Dict[str, Any]:
                progress(req.deck_name, 0, 1)
                out = run_deck(req.deck_name, dict(req.files), signals=req.signals, max_points=req.max_points,
                               timeout_s=req.timeout_s, cancel=cancel)
                return out

            try:
                data = await self._run_job("deck", f"Simulate as-is: {req.deck_name}", job, work)
            except SimCancelledError:
                raise
            except Exception as exc:
                await self._log_and_broadcast_event(
                    "ERROR", "ngspice", f"Imported deck '{req.deck_name}' did not run: {str(exc).splitlines()[0]}",
                    {"deck": req.deck_name},
                )
                raise
            data["captured_at"] = _now_iso()
            n_meas = sum(1 for v in data["measurements"].values() if v is not None)
            await self._log_and_broadcast_event(
                "SIM",
                "ngspice",
                f"Imported deck '{req.deck_name}' finished in {data['elapsed_s']:.1f} s "
                f"({n_meas}/{len(data['measurements'])} .meas results).",
                {"deck": req.deck_name, "elapsed_s": data["elapsed_s"]},
            )
            return data

    async def run_fuzzer(self, req: FuzzerRequest) -> Dict[str, Any]:
        async with self._sim_lock:
            await self._set_sim_status(True, "ngspice:adaptive_fuzzer")
            t0 = time.perf_counter()
            try:
                # Explicit SOA trip probe or out-of-bounds i_max triggers the real hardware SOA guard
                if req.test_soa_trip or req.i_max > req.soa_max_a:
                    probe_a = round(max(req.i_max, req.soa_max_a + 0.35), 3)
                    try:
                        await asyncio.to_thread(
                            _eval_power_stage_spice_batch,
                            [probe_a],
                            soa_max_a=req.soa_max_a,
                            knee_current_a=req.knee_current_a,
                        )
                    except ValueError as soa_exc:
                        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 1)
                        await self._log_and_broadcast_event(
                            "SOA_TRIP",
                            "fuzzer",
                            f"SOA GUARD TRIPPED: {soa_exc}",
                            {"probe_a": probe_a, "soa_max_a": req.soa_max_a},
                        )
                        return {
                            "experiment": "adaptive_hardware_fuzzing",
                            "soa_tripped": True,
                            "blocked": True,
                            "probe_current_a": probe_a,
                            "soa_max_a": req.soa_max_a,
                            "reason": str(soa_exc),
                            "elapsed_ms": elapsed_ms,
                            "captured_at": _now_iso(),
                        }

                await self._log_and_broadcast_event(
                    "SIM",
                    "fuzzer",
                    (
                        f"Starting live adaptive ngspice fuzzer "
                        f"[{req.i_min:.2f}A..{req.i_max:.2f}A, {req.coarse_points}+{req.zoom_points} pts, "
                        f"SOA<={req.soa_max_a:.2f}A]..."
                    ),
                    req.model_dump(),
                )
                data = await asyncio.to_thread(
                    run_adaptive_fuzzer,
                    i_min=req.i_min,
                    i_max=req.i_max,
                    coarse_points=req.coarse_points,
                    zoom_points=req.zoom_points,
                    soa_max_a=req.soa_max_a,
                    knee_current_a=req.knee_current_a,
                )
            except Exception as exc:
                await self._log_and_broadcast_event(
                    "ERROR",
                    "fuzzer",
                    f"Adaptive fuzzer failed: {exc}",
                    {},
                )
                raise
            finally:
                await self._set_sim_status(False, None)

            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 1)
            data["soa_tripped"] = False
            data["elapsed_ms"] = elapsed_ms
            data["captured_at"] = _now_iso()
            await self._log_and_broadcast_event(
                "SIM",
                "fuzzer",
                (
                    f"Adaptive fuzzer converged in {elapsed_ms:.0f} ms ({data['eval_count']} evals): "
                    f"detected knee={data['detected_knee_a']:.3f} A, I_crit={data['adaptive_icrit_a']:.3f} A."
                ),
                {
                    "detected_knee_a": data["detected_knee_a"],
                    "adaptive_icrit_a": data["adaptive_icrit_a"],
                    "soa_clamp_verified": data["soa_clamp_verified"],
                },
            )
            return data

    async def capture_logic_analyzer(self, req: LogicAnalyzerRequest) -> Dict[str, Any]:
        async with self._state_lock:
            fpga_nets = [
                a.to_dict()
                for a in (self._bench.last_routing.allocations if self._bench.last_routing else [])
                if a.resource == "FPGA_CROSSBAR"
            ]

        async with self._sim_lock:
            await self._set_sim_status(True, "iverilog:fpga_crossbar")
            await self._log_and_broadcast_event(
                "SIM",
                "iverilog",
                "Compiling & running rtl/fpga_crossbar.v live in Icarus Verilog...",
                {"include_yosys_stats": req.include_yosys_stats},
            )
            try:
                data = await asyncio.to_thread(
                    _run_iverilog_crossbar_sync,
                    req.include_yosys_stats,
                )
            except Exception as exc:
                await self._log_and_broadcast_event(
                    "ERROR",
                    "iverilog",
                    f"iverilog Logic Analyzer simulation failed: {exc}",
                    {},
                )
                raise
            finally:
                await self._set_sim_status(False, None)

            data["captured_at"] = _now_iso()
            data["active_fpga_nets"] = fpga_nets
            await self._log_and_broadcast_event(
                "SIM",
                "iverilog",
                (
                    f"FPGA Logic Analyzer capture completed in {data['elapsed_ms']:.0f} ms "
                    f"({len(data['trace'])} clock cycles captured)."
                ),
                {"cycles": len(data["trace"]), "elapsed_ms": data["elapsed_ms"]},
            )
            return data

    # ------------------------------------------------------------------
    # Design import pipeline (ADR-002, issues #44-#48)
    # ------------------------------------------------------------------

    def _require_design(self, tiled: bool = False) -> DesignWorkspace:
        """The imported design; ``tiled``: Studio-ise steps also need its tiles made (import stage 3)."""
        if self._design is None:
            raise ValueError("No design imported. Import a SPICE deck or KiCad netlist first.")
        if tiled:
            self._design.require_tiled()
        return self._design

    async def import_design(self, req: DesignImportRequest) -> Dict[str, Any]:
        """Import stage 1: parse the netlist only. Tiles are made after the user confirms it
        (:meth:`confirm_design`, :meth:`make_design_tiles`); ``req.make_tiles`` does all three at once."""
        total = sum(len(t.encode("utf-8")) for t in req.files.values())
        if total > 8 * 1024 * 1024:
            raise ValueError(f"Upload is {total / 1e6:.1f} MB; the limit is 8 MB.")
        self._refuse_if_design_job("import a design")
        ws = await asyncio.to_thread(DesignWorkspace.from_files, req.main, dict(req.files), req.kind, self._ledger)
        if req.make_tiles:
            ws.confirm()
            await asyncio.to_thread(ws.make_tiles)
        view = await asyncio.to_thread(ws.view)
        async with self._state_lock:
            self._refuse_if_design_job("import a design")
            before = self._capture({"design"})
            self._design = ws
            self._record(f"Import design {ws.name}", {"design"}, before, live_ok=True)
            summ = view["summary"]
            msg = (f"Read design '{ws.name}': {summ['top_level_parts']} top-level parts, {summ['nets']} nets"
                   + (f", {summ['errors']} error(s)" if summ["errors"] else "")
                   + (f", {summ['warnings']} warning(s)" if summ["warnings"] else "") + ".")
            if ws.tiled:
                msg += " " + self._tiles_message(view)
            else:
                msg += " Check the netlist, then confirm it to make tiles."
            await self._log_and_broadcast_event("INFO", "design", msg, {"design": ws.name, "stage": ws.stage,
                                                                         "summary": summ})
            await self._broadcast_snapshot()
        return view

    @staticmethod
    def _tiles_message(view: Dict[str, Any]) -> str:
        s = view["map"]["summary"]["classes"]
        return (f"Tiles: {s['TILE']} tile parts, {s['PASSIVE']} passives, "
                f"{s['SKIPPED']} skipped (no tile in the library), {s['BLANK']} reserved for blank tiles.")

    async def confirm_design(self, req: DesignConfirmRequest) -> Dict[str, Any]:
        """Import stage 2: the user says the netlist is correct (``confirmed``), or goes back to checking it
        (``confirmed=False``: tiles, placement and Sub-CCTs are dropped; Undo brings them back)."""
        ws = self._require_design()
        async with self._state_lock:
            self._refuse_if_design_job("change the import stage")
            before = self._capture({"design"})
            if req.confirmed:
                if ws.stage != "read":
                    return {"design": await asyncio.to_thread(ws.view)}
                ws.confirm()
                label, msg = f"Confirm the netlist of {ws.name}", f"Netlist of '{ws.name}' confirmed; next: make tiles."
            else:
                if ws.stage == "read":
                    return {"design": await asyncio.to_thread(ws.view)}
                ws.reopen()
                label, msg = f"Re-check the netlist of {ws.name}", f"'{ws.name}' is back at netlist check; tiles were dropped."
            self._record(label, {"design"}, before, live_ok=True)
            await self._log_and_broadcast_event("INFO", "design", msg, {"design": ws.name, "stage": ws.stage})
            await self._broadcast_snapshot()
        return {"design": await asyncio.to_thread(ws.view)}

    async def make_design_tiles(self) -> Dict[str, Any]:
        """Import stage 3: match every part to a tile. Parts with no tile are skipped with a warning."""
        ws = self._require_design()
        self._refuse_if_design_job("make tiles")
        async with self._state_lock:
            before = self._capture({"design"})
            await asyncio.to_thread(ws.make_tiles)
            view = await asyncio.to_thread(ws.view)
            self._record(f"Make tiles for {ws.name}", {"design"}, before, live_ok=True)
            skipped = view["map"]["summary"]["classes"].get("SKIPPED", 0)
            await self._log_and_broadcast_event(
                "WARN" if skipped else "INFO", "design", f"Made tiles for '{ws.name}'. " + self._tiles_message(view),
                {"design": ws.name, "stage": ws.stage, "summary": view["map"]["summary"]},
            )
            await self._broadcast_snapshot()
        return {"design": view}

    async def get_design(self) -> Dict[str, Any]:
        ws = self._design
        if ws is None:
            return {"design": None}
        return {"design": await asyncio.to_thread(ws.view)}

    async def update_design_settings(self, req: DesignSettingsRequest) -> Dict[str, Any]:
        ws = self._require_design()
        async with self._state_lock:
            self._refuse_if_design_job("change the design settings")
            before = self._capture({"design"})
            ws.update_settings(req.overrides, req.rail_voltages)
            self._record("Change design part classes and rail voltages", {"design"}, before, live_ok=True)
            await self._broadcast_snapshot()
        return {"design": await asyncio.to_thread(ws.view)}

    async def place_design(self, req: DesignPlaceRequest) -> Dict[str, Any]:
        ws = self._require_design(tiled=True)
        self._refuse_if_design_job("place the design")
        async with self._state_lock:
            if req.apply and self._bench.power_enabled:
                raise InterlockError("Hardware interlock active: de-energize before placing a design on the board.")
            before = self._capture(ALL_DOMAINS if req.apply else {"design"})
            # Placement and routing of a big design can take a minute: run them off the event loop
            # so health, WS pings and E-STOP stay responsive (BE-02 / RT-03). The lock still keeps
            # other edits out; E-STOP does not need it.
            pl = await asyncio.to_thread(ws.place, self._bench.spec, req.refs)
            result: Dict[str, Any] = {"placement": pl.to_dict()}
            if req.apply:
                from virtual_bench.placer import apply_placement

                # the E-STOP latch is left alone: only clear_estop() clears it (SAFE-01)
                result.update(await asyncio.to_thread(apply_placement, self._bench, pl))
                self._active_preset = None
                self._active_design = ws.name
                routed = result.get("routing", {})
                self._record(f"Place design {ws.name} on the board", ALL_DOMAINS, before)
                await self._log_and_broadcast_event(
                    "INFO" if routed.get("success", True) else "WARN",
                    "design",
                    f"Placed '{ws.name}': {len(pl.tiles)} tiles, {len(pl.nets)} nets "
                    f"({len(routed.get('failed', []))} unrouted), {len(pl.unplaced)} parts did not fit.",
                    {"design": ws.name, "unplaced": len(pl.unplaced)},
                )
            else:
                self._record(f"Plan placement of {ws.name}", {"design"}, before, live_ok=True)
            snap = await self._broadcast_snapshot()
        result["state"] = snap.model_dump()
        result["design"] = await asyncio.to_thread(ws.view)
        return result

    async def partition_design(self, req: DesignPartitionRequest) -> Dict[str, Any]:
        ws = self._require_design(tiled=True)
        self._refuse_if_design_job("split the design")
        spec = self._bench.spec
        before = self._capture({"design"})
        loop_before = ws.loop_local
        part = await asyncio.to_thread(ws.split, spec, req.assign, verify=req.verify, loop_local=req.project_tiles)
        s = part.summary()
        if req.project_tiles is not None and bool(req.project_tiles) != loop_before:
            label = f"Turn project tiles {'on' if req.project_tiles else 'off'}"
        elif req.assign:
            label = f"Move parts between Sub-CCTs of {ws.name}"
        else:
            label = f"Split {ws.name} into Sub-CCTs"
        async with self._state_lock:
            self._record(label, {"design"}, before, live_ok=True)
            await self._broadcast_snapshot()
        await self._log_and_broadcast_event(
            "INFO" if part.feasible else "WARN",
            "design",
            f"{'Checked' if req.assign else 'Partitioned'} '{ws.name}' on {spec.profile_id}: {s['subccts']} Sub-CCT(s), "
            f"{s['boundary_nets']} boundary net(s), {s['sim_only_ports']} SIM-ONLY port(s)"
            + ("" if part.feasible else " - does not fit, see the partition report") + ".",
            {"design": ws.name, "partition": s},
        )
        return {"design": await asyncio.to_thread(ws.view)}

    async def evaluate_design(self, req: DesignEvaluateRequest) -> Dict[str, Any]:
        """Replay each Sub-CCT's boundary from the whole design, isolated and on the routed board, and
        score it (ADR-002 stage 5). Holds the sim lock like an imported-deck run; refused while busy."""
        ws = self._require_design(tiled=True)
        spec = self._bench.spec
        if self._sim_lock.locked():
            raise SimBusyError(
                f"A simulation is already running ({self._sim_active_job or 'ngspice'}). Wait for it to finish."
            )
        async with self._sim_lock:
            await self._log_and_broadcast_event(
                "SIM", "design", f"Evaluating the Sub-CCTs of '{ws.name}' against the whole design...", {"design": ws.name}
            )
            self._design_job = "Δ audit (Evaluate)"
            try:
                report = await self._run_job(
                    "evaluate", f"Δ audit of {ws.name}", "ngspice:evaluate",
                    lambda progress, cancel: ws.evaluate(spec, analyses=req.analyses, subccts=req.subccts,
                                                         timeout_s=req.timeout_s, progress=progress, cancel=cancel,
                                                         band=req.band.model_dump() if req.band else None,
                                                         corners=req.corners),
                )
            except SimCancelledError:
                raise
            except Exception as exc:
                await self._log_and_broadcast_event(
                    "ERROR", "design", f"Sub-CCT evaluation of '{ws.name}' failed: {str(exc).splitlines()[0]}",
                    {"design": ws.name},
                )
                raise
            finally:
                self._design_job = None
            self._mark_design_changed()
            self._design_dirty = False
            await self._emit_design_changed()
            verdicts = ", ".join(f"{s['name']} {verdict_text(s['verdict'], s.get('verdict_range'))}" for s in report["subccts"])
            overall = verdict_text(report["verdict"], report.get("verdict_range"))
            await self._log_and_broadcast_event(
                {"FAIL": "WARN"}.get(report["verdict"], "INFO"),
                "design",
                f"Evaluated '{ws.name}' in {report['elapsed_s']:.0f} s: {verdicts or 'no Sub-CCTs'} (overall {overall}).",
                {"design": ws.name, "verdict": report["verdict"], "verdict_range": report.get("verdict_range")},
            )
        return {"evaluation": report, "design": await asyncio.to_thread(ws.view)}

    async def recombine_design(self, req: DesignRecombineRequest) -> Dict[str, Any]:
        """Run the whole design rebuilt from its Sub-CCTs, each on its own routed board (ADR-002 stage 6)."""
        ws = self._require_design(tiled=True)
        spec = self._bench.spec
        if self._sim_lock.locked():
            raise SimBusyError(
                f"A simulation is already running ({self._sim_active_job or 'ngspice'}). Wait for it to finish."
            )
        async with self._sim_lock:
            await self._log_and_broadcast_event(
                "SIM", "design", f"Recombining the Sub-CCTs of '{ws.name}' on their boards...", {"design": ws.name}
            )
            self._design_job = "recombination"
            try:
                rc = await self._run_job(
                    "recombine", f"Recombination of {ws.name}", "ngspice:recombine",
                    lambda progress, cancel: ws.recombine(spec, analyses=req.analyses, timeout_s=req.timeout_s,
                                                          progress=progress, cancel=cancel,
                                                          band=req.band.model_dump() if req.band else None),
                )
            except SimCancelledError:
                raise
            except Exception as exc:
                await self._log_and_broadcast_event(
                    "ERROR", "design", f"Recombining '{ws.name}' failed: {str(exc).splitlines()[0]}", {"design": ws.name}
                )
                raise
            finally:
                self._design_job = None
            self._mark_design_changed()
            self._design_dirty = False
            await self._emit_design_changed()
            await self._log_and_broadcast_event(
                {"FAIL": "WARN"}.get(rc["verdict"], "INFO"),
                "design",
                f"Recombined '{ws.name}' from {len(rc['subccts'])} Sub-CCT(s) in {rc['elapsed_s']:.0f} s: "
                f"{verdict_text(rc['verdict'], rc.get('verdict_range'))} against the whole design ({len(rc['rows'])} .meas).",
                {"design": ws.name, "verdict": rc["verdict"], "verdict_range": rc.get("verdict_range")},
            )
        return {"recombination": rc, "design": await asyncio.to_thread(ws.view)}

    async def design_report(self) -> Dict[str, Any]:
        ws = self._require_design(tiled=True)
        text = await asyncio.to_thread(ws.report, self._bench.spec)
        return {"name": f"{ws.name}_report.md", "markdown": text}

    async def load_subcct(self, index: int) -> Dict[str, Any]:
        """Load one Sub-CCT onto the board like a preset: seat, rails, nets, route, ERC (ADR-002 stage 4)."""
        ws = self._require_design(tiled=True)
        async with self._state_lock:
            if self._bench.power_enabled:
                raise InterlockError("Hardware interlock active: de-energize before loading a Sub-CCT.")
            self._refuse_if_design_job("load a Sub-CCT")
            before = self._capture(ALL_DOMAINS)
            pl = await asyncio.to_thread(ws.subcct_placement, self._bench.spec, index)
            from virtual_bench.placer import apply_placement

            # the E-STOP latch is left alone: only clear_estop() clears it (SAFE-01)
            result: Dict[str, Any] = await asyncio.to_thread(apply_placement, self._bench, pl)
            self._active_preset = None
            self._active_design = f"{ws.name} · S{index}"
            self._record(f"Load S{index} of {ws.name} on the board", ALL_DOMAINS, before)
            routed = result.get("routing", {})
            erc = result.get("erc", {})
            ok = routed.get("success", True) and erc.get("passed", True)
            await self._log_and_broadcast_event(
                "INFO" if ok else "WARN",
                "design",
                f"Loaded S{index} of '{ws.name}': {len(pl.tiles)} tiles, {len(pl.nets)} nets"
                + ("" if routed.get("success", True) else f", {len(routed.get('failed', []))} unrouted")
                + ("" if erc.get("passed", True) else ", ERC fails") + ".",
                {"design": ws.name, "subcct": index},
            )
            snap = await self._broadcast_snapshot()
        result["placement"] = pl.to_dict()
        result["state"] = snap.model_dump()
        result["design"] = await asyncio.to_thread(ws.view)
        return result

    async def subcct_deck(self, index: int, mode: str = "matrix") -> Dict[str, Any]:
        ws = self._require_design(tiled=True)
        deck = await asyncio.to_thread(ws.subcct_deck, self._bench.spec, index, mode)
        d = deck.to_dict()
        d["name"] = f"{ws.name}_S{index}_{mode}.cir"
        return d

    async def design_deck(self) -> Dict[str, Any]:
        ws = self._require_design()
        return {"name": f"{ws.name}_ir.cir", "deck": await asyncio.to_thread(ws.deck)}

    async def export_design(self) -> Dict[str, Any]:
        return {"workspace": self._design.to_dict() if self._design else None}

    async def restore_design(self, req: DesignRestoreRequest) -> Dict[str, Any]:
        self._refuse_if_design_job("open another design")
        async with self._state_lock:
            before = self._capture({"design"})
        ws = await asyncio.to_thread(DesignWorkspace.from_dict, req.workspace, self._ledger)
        async with self._state_lock:
            self._refuse_if_design_job("open another design")
            self._design = ws
            self._record(f"Open design {ws.name}", {"design"}, before, live_ok=True)
            await self._log_and_broadcast_event("INFO", "design", f"Restored design '{ws.name}' from the project.", {"design": ws.name})
            for notice in ws.notices:
                await self._log_and_broadcast_event("WARN", "design", notice, {"design": ws.name})
            await self._broadcast_snapshot()
        return {"design": await asyncio.to_thread(ws.view), "notices": list(ws.notices)}

    async def project_tiles(self) -> Dict[str, Any]:
        ws = self._require_design(tiled=True)
        return {"project_tiles": await asyncio.to_thread(ws.project_tile_view)}

    async def build_sheet(self) -> Dict[str, Any]:
        ws = self._require_design(tiled=True)
        return {"name": f"{ws.name}_build_sheet.md", "markdown": await asyncio.to_thread(ws.build_sheet_markdown)}

    async def register_project_tile(self, req: ProjectTileRegisterRequest) -> Dict[str, Any]:
        ws = self._require_design(tiled=True)
        async with self._state_lock:
            if self._bench.power_enabled:
                raise InterlockError("Hardware interlock active: de-energize before registering a project tile.")
            self._refuse_if_design_job("register a project tile")
            before = self._capture({"design"})
            rec = await asyncio.to_thread(ws.register_project_tile, req.group, values=req.values,
                                          height_mm=req.height_mm, board=req.board, note=req.note)
            view = await asyncio.to_thread(ws.project_tile_view)
            entry = next((g for g in view["groups"] if g["group"] == req.group), None)
            ok = bool(entry and entry["check"] and entry["check"]["ok"])
            self._record(f"Register project tile for {req.group}", {"design"}, before)
            await self._log_and_broadcast_event(
                "INFO" if ok else "WARN",
                "design",
                f"Registered project tile {rec.id} for {req.group} ({rec.base_tile} + "
                f"{'blade' if rec.board == 'blade' else 'preset loop cell'}, {rec.height_mm:g} mm)"
                + ("" if not rec.supersedes else f"; it replaces {rec.supersedes}")
                + ("." if ok else ". Its values do not match the design: ENERGIZE will be blocked until it does."),
                {"design": ws.name, "tile": rec.id, "group": req.group},
            )
            await self._broadcast_snapshot()
        return {"record": rec.to_dict(), "design": await asyncio.to_thread(ws.view)}

    async def set_project_tile_pin_labels(self, tile_id: str, req: PinLabelsRequest) -> Dict[str, Any]:
        """Write pin labels to a registered project tile's record (its ID chip). The ID stays: labels
        are not electrical. Allowed while energized; seated copies of the tile pick the labels up."""
        ws = self._require_design(tiled=True)
        async with self._state_lock:
            self._refuse_if_design_job("rename project tile pins")
            before = self._capture({"design"})
            rec = await asyncio.to_thread(ws.set_project_tile_pin_labels, tile_id, dict(req.labels))
            self._record(f"Rename pins on project tile {tile_id}", {"design"}, before, live_ok=True)
            for bay, t in list(self._bench.seated_tiles.items()):
                if t.part_id == tile_id and tile_id in TILE_LIBRARY:
                    self._bench.seated_tiles[bay] = TILE_LIBRARY[tile_id]
            await self._log_and_broadcast_event(
                "INFO", "design", f"Saved pin labels on project tile {tile_id}.", {"design": ws.name, "tile": tile_id},
            )
            await self._broadcast_snapshot()
        return {"record": rec.to_dict(), "design": await asyncio.to_thread(ws.view)}

    async def remove_project_tile(self, tile_id: str) -> Dict[str, Any]:
        ws = self._require_design(tiled=True)
        async with self._state_lock:
            if self._bench.power_enabled:
                raise InterlockError("Hardware interlock active: de-energize before removing a project tile.")
            self._refuse_if_design_job("remove a project tile")
            before = self._capture({"design"})
            await asyncio.to_thread(ws.remove_project_tile, tile_id)
            self._record(f"Remove project tile {tile_id}", {"design"}, before)
            await self._log_and_broadcast_event("INFO", "design", f"Removed project tile {tile_id} from the project.",
                                                {"design": ws.name, "tile": tile_id})
            await self._broadcast_snapshot()
        return {"design": await asyncio.to_thread(ws.view)}

    def _project_tile_gate_sync(self) -> List[Dict[str, Any]]:
        """ADR-003 §4b step 5: read each seated project tile's ID chip and measure its loop gain."""
        seated = {b: t.part_id for b, t in self._bench.seated_tiles.items()}
        if not any(TILE_LIBRARY.get(pid) is not None and TILE_LIBRARY[pid].project_tile for pid in seated.values()):
            return []
        if self._design is None:
            from virtual_bench.project_tiles import registered_records

            recs = registered_records()
            return [
                {"bay": b, "tile": pid, "group": None, "ok": pid in recs,
                 "code": None if pid in recs else "PROJECT_TILE_UNREGISTERED",
                 "problems": [] if pid in recs else [f"Bay {b}: project tile {pid} is not registered."], "gains": []}
                for b, pid in seated.items() if TILE_LIBRARY.get(pid) is not None and TILE_LIBRARY[pid].project_tile
            ]
        return self._design.check_seated(seated)

    async def clear_design(self) -> Dict[str, Any]:
        from virtual_bench.project_tiles import set_records

        async with self._state_lock:
            self._refuse_if_design_job("close the design")
            before = self._capture({"design"})
            name = self._design.name if self._design is not None else None
            set_records([])
            self._design = None
            self._active_design = None
            if name is not None:
                # the board keeps its tiles; only the design workspace goes (the label comes back on undo)
                self._record(f"Close design {name}", {"design"}, before, live_ok=True)
            await self._broadcast_snapshot()
        return {"design": None}

