"""Shared Pydantic v2 schemas for BenchBackend REST API, WebSocket stream, and future MCP gateway."""

from __future__ import annotations

import re
from typing import Any, Dict, List, Literal, Optional, Tuple, Union

from pydantic import BaseModel, Field, field_validator, model_validator


BackendMode = Literal["SIMULATED", "HYBRID", "HARDWARE"]
EventSeverity = Literal["INFO", "WARN", "ERC_BLOCK", "SOA_TRIP", "ESTOP", "SIM", "ERROR"]
ScopeMode = Literal["opamp_parasitics", "i2c", "psrr_replay", "cosim"]
EndpointTuple = Tuple[str, Union[int, str]]


class PlaceTileRequest(BaseModel):
    bay_id: str = Field(..., description="Target bay identifier (e.g. D0-D8, A0-A8, P0-P5 on the 24-bay board)")
    part_id: str = Field(..., description="Tile library part_id")


class SetRailRequest(BaseModel):
    bay_id: str
    rail_name: str
    voltage_v: float
    current_limit_a: Optional[float] = Field(
        default=None,
        description="Optional per-rail OCP clamp in Amps; defaults to zone-safe limit",
    )


class ConnectNetRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=64)
    endpoints: List[EndpointTuple] = Field(..., min_length=2)
    net_class: str = Field(default="AUTO")
    est_current_ma: float = Field(default=1.0, ge=0.0)
    max_voltage_v: float = Field(default=3.3)
    min_voltage_v: float = Field(default=0.0)
    #: Parallel fabric paths for this net (1 = never stack). Left out: keep the net's current
    #: setting when editing, else the router's per-class default.
    stack: Optional[int] = Field(default=None, ge=1, le=4)


class NetStackRequest(BaseModel):
    #: Parallel paths (1-4); null = back to the stacking policy's default for the net.
    paths: Optional[int] = Field(default=None, ge=1, le=4)


class StackPolicyRequest(BaseModel):
    """Parallel-path stacking (router.StackPolicy). Any field left out keeps its value."""

    preset: Optional[str] = Field(default=None, description="off | dc | all")
    per_class: Optional[Dict[str, int]] = None
    dc_feed_paths: Optional[int] = Field(default=None, ge=1, le=4)
    max_paths: Optional[int] = Field(default=None, ge=1, le=4)
    reserve_global_lanes: Optional[int] = Field(default=None, ge=0, le=64)


class CalibrationRequest(BaseModel):
    """A per-board calibration table (virtual_bench/calibration.py format)."""

    table: Dict[str, Any]


class BoardProfileRequest(BaseModel):
    profile_id: str = Field(..., min_length=1, max_length=64)


class EstopRequest(BaseModel):
    reason: str = Field(default="operator_estop")


class ScopeCaptureRequest(BaseModel):
    mode: ScopeMode = Field(default="opamp_parasitics")
    rf_ohms_list: Optional[List[float]] = Field(
        default=None,
        description="Optional feedback resistor sweep (Ohms) for opamp_parasitics mode",
    )
    pullup_ohms: float = Field(default=2200.0, gt=50.0, le=100000.0)
    bus_freq_hz: float = Field(default=400000.0, ge=10000.0, le=2000000.0)


class FuzzerRequest(BaseModel):
    i_min: float = Field(default=0.1, ge=0.0, le=5.0)
    i_max: float = Field(default=2.0, gt=0.0, le=5.0)
    coarse_points: int = Field(default=8, ge=2, le=24)
    zoom_points: int = Field(default=16, ge=0, le=40)
    soa_max_a: float = Field(default=2.2, gt=0.1, le=5.0)
    knee_current_a: float = Field(default=1.35, ge=0.2, le=4.5)
    test_soa_trip: bool = Field(
        default=False,
        description="If true, intentionally probe above soa_max_a to verify live SOA trip blocking",
    )


class LogicAnalyzerRequest(BaseModel):
    include_yosys_stats: bool = Field(default=False)


class SpiceExportRequest(BaseModel):
    include_inductance: bool = Field(default=True)
    include_instrument_loads: bool = Field(default=True)
    allow_partial: bool = Field(default=True)


class SpiceRunRequest(BaseModel):
    """Run an uploaded SPICE deck as it is (ADR-002 stage 1, issue #43)."""

    deck_name: str = Field(..., min_length=1, max_length=128, description="Main deck file name, a key of `files`")
    files: Dict[str, str] = Field(
        ..., min_length=1, max_length=16, description="Deck plus its .include/.lib files: name -> text"
    )
    signals: Optional[List[str]] = Field(
        default=None,
        max_length=64,
        description="Nodes or v()/i() vectors to return; default: the .meas nodes, then top-level nodes (12)",
    )
    max_points: int = Field(default=2000, ge=50, le=20000, description="Points per returned vector")
    timeout_s: Optional[float] = Field(default=None, gt=0, le=1800, description="Wall-clock limit")


class EventRecord(BaseModel):
    id: int
    timestamp: str
    severity: EventSeverity
    source: str
    message: str
    data: Dict[str, Any] = Field(default_factory=dict)


class ERCIssueModel(BaseModel):
    code: str
    severity: str
    message: str
    bay_id: Optional[str] = None
    net_name: Optional[str] = None
    #: Finding-specific suggested fix, and machine-readable fix options (FORCE_SENSE_SHARED)
    hint: Optional[str] = None
    fix: Optional[Dict[str, Any]] = None


class ERCReportModel(BaseModel):
    passed: bool
    errors: List[ERCIssueModel] = Field(default_factory=list)
    warnings: List[ERCIssueModel] = Field(default_factory=list)


class RoutingSnapshotModel(BaseModel):
    success: bool
    allocations: List[Dict[str, Any]] = Field(default_factory=list)
    failed_nets: List[str] = Field(default_factory=list)
    bus_utilization: Dict[str, int] = Field(default_factory=dict)
    #: Sticky re-route: nets that had to leave their previous lane
    moved_nets: List[str] = Field(default_factory=list)
    #: Lanes left free after routing and stacking, by tier (local / bridge / global / hv / od)
    spare_lanes: Dict[str, int] = Field(default_factory=dict)


class BoardStateSnapshot(BaseModel):
    backend_mode: BackendMode
    board_profile: str = "rev1"
    power_enabled: bool
    estop_latched: bool
    estop_reason: Optional[str] = None
    active_preset: Optional[str] = None
    #: Imported design (and Sub-CCT) currently loaded on the board, if any (ADR-002 pipeline)
    active_design: Optional[str] = None
    sim_busy: bool = False
    sim_active_job: Optional[str] = None
    #: Long ngspice job in progress: id, kind, title, state, label, done/total runs, elapsed (issue #67)
    sim_job: Optional[Dict[str, Any]] = None
    seated_tiles: Dict[str, Dict[str, Any]] = Field(default_factory=dict)
    #: Per-design pin aliases: bay -> pin number -> label (display only; nets use pin numbers)
    pin_labels: Dict[str, Dict[str, str]] = Field(default_factory=dict)
    bay_rails: Dict[str, Dict[str, float]] = Field(default_factory=dict)
    bay_ocp_limits: Dict[str, Dict[str, float]] = Field(default_factory=dict)
    nets: List[Dict[str, Any]] = Field(default_factory=list)
    routing: Optional[RoutingSnapshotModel] = None
    erc: ERCReportModel
    supply: Dict[str, Any] = Field(default_factory=dict)
    #: Per-board fabric calibration in use (summary; GET /api/calibration has the table)
    calibration: Dict[str, Any] = Field(default_factory=dict)
    #: Parallel-path stacking policy (router.StackPolicy)
    stack_policy: Dict[str, Any] = Field(default_factory=dict)
    telemetry: Dict[str, Any] = Field(default_factory=dict)
    recent_events: List[EventRecord] = Field(default_factory=list)
    #: Undo/redo: newest-first labels, counts, and why the next undo/redo is blocked (history.py)
    history: Dict[str, Any] = Field(default_factory=dict)


class ExpectedTransientModel(BaseModel):
    name: str
    target: str = Field(default="SUPPLY", description="SUPPLY, a bay ID, or a net name")
    max_cc_ms: float = Field(default=2.0, ge=0.0)
    window_start_ms: float = Field(default=0.0, ge=0.0)
    window_end_ms: float = Field(default=10.0, gt=0.0)
    reason: str = ""


class SupplySettingsRequest(BaseModel):
    """Partial update of the bench supply feeding VIN_PWR (omitted fields keep their value)."""

    current_limit_a: Optional[float] = Field(default=None, description="CC limit in A (0.01-10)")
    soft_start: Optional[bool] = None
    ramp_ms: Optional[float] = Field(default=None, description="Soft-start ramp, 1-20 ms")
    hard_ramp_ms: Optional[float] = Field(default=None, description="Output slew with soft start off")
    bulk_cap_uf: Optional[float] = None
    steady_load_a: Optional[float] = None
    expected_transients: Optional[List[ExpectedTransientModel]] = None


class PresetSummary(BaseModel):
    id: str
    name: str
    description: str
    has_intentional_fault: bool = False


class CatalogResponse(BaseModel):
    backend_mode: BackendMode
    board_spec: Dict[str, Any]
    zone_allowed_rails: Dict[str, List[str]]
    zone_voltage_limits: Dict[str, List[float]]
    zone_default_ocp_a: Dict[str, float]
    zone_max_ocp_a: Dict[str, float]
    net_classes: List[str]
    tiles: List[Dict[str, Any]]
    presets: List[PresetSummary]


class WSMessage(BaseModel):
    type: Literal["state_snapshot", "event", "sim_status", "sim_job", "design_changed"]
    payload: Dict[str, Any]


class DesignImportRequest(BaseModel):
    """Import a design into the pipeline workspace (ADR-002 stage 2, issue #44)."""

    main: str = Field(..., min_length=1, max_length=128, description="Main file name, a key of `files`")
    files: Dict[str, str] = Field(..., min_length=1, max_length=16, description="Deck / netlist plus .include/.lib files")
    kind: Optional[str] = Field(default=None, description="spice or kicad (default: from the file extension)")
    make_tiles: bool = Field(
        default=False,
        description="Confirm the netlist and make tiles in the same call (scripts and tests). Off: the design "
        "stops at stage 'read' so the user checks the netlist first (POST /api/design/confirm, then /api/design/tiles).",
    )


class DesignConfirmRequest(BaseModel):
    """Import stage 2: the user checked the netlist. ``confirmed=false`` goes back to checking it."""

    confirmed: bool = Field(default=True, description="true: the netlist is correct; false: re-check it (drops tiles)")


class DesignSettingsRequest(BaseModel):
    overrides: Optional[Dict[str, str]] = Field(default=None, description="part or instance ref -> part class")
    rail_voltages: Optional[Dict[str, float]] = Field(default=None, description="rail net -> DC level (V)")


class DesignPlaceRequest(BaseModel):
    refs: Optional[List[str]] = Field(default=None, description="Parts to place (default: the whole design)")
    apply: bool = Field(default=True, description="Load the placement onto the board and route it")


class DesignPartitionRequest(BaseModel):
    """Auto-partition the imported design, or re-check a manual Sub-CCT assignment (part ref -> Sub-CCT)."""

    assign: Optional[Dict[str, int]] = None
    verify: bool = Field(default=True, description="Route and ERC-check every Sub-CCT")
    project_tiles: Optional[bool] = Field(
        default=None,
        description="ADR-003: put each amplifier loop on one project tile (true, the default) or route its loop "
        "parts through the matrix (false). Omitted: keep the design's current setting.",
    )


class PinLabelsRequest(BaseModel):
    """Rename pins for display. Keys are pin numbers; a blank label goes back to the pin's own name.
    Pins not listed keep their label."""

    labels: Dict[str, str] = Field(description="pin number -> label (at most 24 characters)")

    @field_validator("labels")
    @classmethod
    def _pin_numbers(cls, v: Dict[str, str]) -> Dict[str, str]:
        for k in v:
            if not str(k).isdigit():
                raise ValueError(f"Pin key '{k}' is not a pin number.")
        return v


class ProjectTileRegisterRequest(BaseModel):
    """Register an assembled project tile (ADR-003 §4b): the IC tile and its loop board, latched together."""

    group: str = Field(description="Loop group key from the build sheet (e.g. XINA)")
    values: Optional[Dict[str, float]] = Field(
        default=None, description="Part values the tile was built with (ref -> value); omitted parts use the build sheet's"
    )
    height_mm: Optional[float] = Field(default=None, ge=0.0, le=300.0)
    board: Optional[Literal["preset_cell", "blade"]] = None
    note: str = Field(default="", max_length=500)


class BandSpecModel(BaseModel):
    """A ripple band: high-pass corner ``f_lo`` and low-pass corner ``f_hi`` in Hz (None = DC / no limit)."""

    f_lo: Optional[float] = Field(default=None, gt=0, le=1e12)
    f_hi: Optional[float] = Field(default=None, gt=0, le=1e12)


class BandSettingsModel(BaseModel):
    """The Δ audit's band filter for PP/RMS rows: one band for all rows plus per-row overrides
    (``rows``: .meas name -> its band; both corners None = full band for that row)."""

    default: BandSpecModel = Field(default_factory=BandSpecModel)
    rows: Dict[str, BandSpecModel] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _corners(self) -> "BandSettingsModel":
        from virtual_bench.band_filter import BandSettings

        BandSettings.from_dict(self.model_dump())  # raises ValueError: low corner above the high one
        return self


class DesignEvaluateRequest(BaseModel):
    """Evaluate the partition Sub-CCT by Sub-CCT against the whole design (ADR-002 stage 5)."""

    band: Optional[BandSettingsModel] = Field(
        default=None, description="Ripple band filter for PP/RMS rows (kept with the design; default: the kept one)"
    )

    subccts: Optional[List[int]] = Field(default=None, description="Sub-CCT indexes to evaluate (default all)")
    analyses: Optional[List[str]] = Field(
        default=None, description="Replace the design's analysis lines, e.g. ['.tran 1u 5m'] for a quicker run"
    )
    timeout_s: Optional[float] = Field(default=None, gt=0, le=1800, description="Per ngspice run")
    corners: bool = Field(
        default=False,
        description="Also run each board deck with the fabric switches at their typical and hot on-resistance "
        "(two more runs per Sub-CCT); the verdict uncertainty then uses that simulated range (ADR-005)",
    )

    @field_validator("analyses")
    @classmethod
    def _analysis_lines(cls, v: Optional[List[str]]) -> Optional[List[str]]:
        if v is None:
            return v
        if not v or len(v) > 4:
            raise ValueError("Give 1 to 4 analysis lines.")
        for line in v:
            if not re.fullmatch(r"\.(tran|op)(\s+[0-9A-Za-z.+\-]+)*\s*", line.strip(), re.I):
                raise ValueError(f"'{line}' is not a .tran or .op line.")
        return [line.strip() for line in v]


class DesignRecombineRequest(BaseModel):
    """Recombine the Sub-CCTs, each on its own routed board, into the whole design (ADR-002 stage 6)."""

    analyses: Optional[List[str]] = Field(default=None, description="Replace the design's analysis lines")
    timeout_s: Optional[float] = Field(default=None, gt=0, le=1800)
    band: Optional[BandSettingsModel] = Field(default=None, description="Ripple band filter (default: the kept one)")

    _check = field_validator("analyses")(DesignEvaluateRequest._analysis_lines.__func__)  # type: ignore[attr-defined]


class DesignRestoreRequest(BaseModel):
    workspace: Dict[str, Any]


class SimCancelRequest(BaseModel):
    """Cancel the running simulation job (issue #67)."""

    job_id: Optional[str] = Field(default=None, max_length=32, description="Only cancel this job; default: whatever runs")


class HistoryGroupRequest(BaseModel):
    """Fold every edit between ``begin`` and ``end`` into one undo step (e.g. opening a project)."""

    action: Literal["begin", "end"]
    label: str = Field(default="", max_length=120)
