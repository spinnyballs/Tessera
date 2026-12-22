"""Abstract pluggable BenchBackend contract (Phase 0 Simulated -> Phase 1 Hybrid -> Phase 2-3 Hardware)."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, Callable, Coroutine, Dict, List, Optional

from .schemas import (
    BackendMode,
    BoardStateSnapshot,
    CatalogResponse,
    ConnectNetRequest,
    DesignConfirmRequest,
    DesignImportRequest,
    DesignPlaceRequest,
    DesignEvaluateRequest,
    DesignRecombineRequest,
    DesignPartitionRequest,
    DesignRestoreRequest,
    DesignSettingsRequest,
    EventRecord,
    FuzzerRequest,
    LogicAnalyzerRequest,
    PlaceTileRequest,
    PinLabelsRequest,
    ProjectTileRegisterRequest,
    ScopeCaptureRequest,
    SetRailRequest,
    SpiceExportRequest,
    SpiceRunRequest,
)


BroadcastCallback = Callable[[str, Dict[str, Any]], Coroutine[Any, Any, None]]


class BenchBackend(ABC):
    """Hardware-agnostic async contract implemented by SimulatedBackend, HybridBackend, and HardwareBackend."""

    backend_mode: BackendMode = "SIMULATED"

    @abstractmethod
    def set_broadcaster(self, callback: Optional[BroadcastCallback]) -> None:
        """Attach an async WebSocket broadcast callback ``(msg_type, payload)``."""

    @abstractmethod
    async def get_catalog(self) -> CatalogResponse:
        """Return BoardSpec geometry, zone rail limits, 13-tile library, and built-in presets."""

    @abstractmethod
    async def get_state(self) -> BoardStateSnapshot:
        """Return the complete live board snapshot, ERC status, telemetry, and recent events."""

    @abstractmethod
    async def get_events(self, limit: int = 100) -> List[EventRecord]:
        """Return recent safety, routing, and simulation event records."""

    @abstractmethod
    async def place_tile(self, req: PlaceTileRequest) -> Dict[str, Any]:
        """Seat a tile into a bay (requires de-energized bench)."""

    @abstractmethod
    async def remove_tile(self, bay_id: str) -> Dict[str, Any]:
        """Remove a tile from a bay (requires de-energized bench)."""

    async def set_pin_labels(self, bay_id: str, req: PinLabelsRequest) -> Dict[str, Any]:  # pragma: no cover
        """Rename a seated tile's pins for this design (display only; allowed while energized)."""
        raise NotImplementedError("This backend does not support pin labels.")

    @abstractmethod
    async def set_rail(self, req: SetRailRequest) -> Dict[str, Any]:
        """Configure a bay rail voltage and optional OCP current limit (requires de-energized bench)."""

    @abstractmethod
    async def clear_rail(self, bay_id: str, rail_name: Optional[str] = None) -> Dict[str, Any]:
        """Clear one or all configured rails on a bay (requires de-energized bench)."""

    @abstractmethod
    async def connect_net(self, req: ConnectNetRequest) -> Dict[str, Any]:
        """Create or update a logical net between endpoints (requires de-energized bench)."""

    @abstractmethod
    async def disconnect_net(self, net_name: str) -> Dict[str, Any]:
        """Remove a logical net by name (requires de-energized bench)."""

    @abstractmethod
    async def route_all(self, fresh: bool = False) -> Dict[str, Any]:
        """Execute AutoRouter across all logical nets (requires de-energized bench).

        Sticky by default (nets keep their lanes); ``fresh`` routes from scratch.
        """

    async def set_net_stack(self, net_name: str, paths: Optional[int]) -> Dict[str, Any]:
        """Per-net parallel-path override (1 = never stack, None = policy default)."""
        raise NotImplementedError

    async def set_stack_policy(self, req: Any) -> Dict[str, Any]:
        """Change the router's parallel-path stacking policy."""
        raise NotImplementedError

    async def get_calibration(self) -> Dict[str, Any]:
        """The board's fabric calibration table (datasheet values until measured)."""
        raise NotImplementedError

    async def set_calibration(self, table: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        """Load a measured calibration table for this board (None = back to datasheet values)."""
        raise NotImplementedError

    @abstractmethod
    async def run_erc(self) -> Dict[str, Any]:
        """Execute deterministic pre-energize ERC & OCP validation."""

    @abstractmethod
    async def energize(self) -> Dict[str, Any]:
        """Route (if needed), validate ERC/OCP/E-STOP latch, and energize rails if safe."""

    @abstractmethod
    async def de_energize(self) -> Dict[str, Any]:
        """Safely disarm all bay rails and unlock board mutations."""

    @abstractmethod
    async def estop(self, reason: str = "operator_estop") -> Dict[str, Any]:
        """Immediately kill power and latch E-STOP safety state.

        Contract: power goes off before any lock is taken or any I/O is awaited, and the latch
        stays set until :meth:`clear_estop`; no other call (preset, reset, place, load) clears it.
        """

    @abstractmethod
    async def clear_estop(self) -> Dict[str, Any]:
        """Clear the latched E-STOP condition so operator can re-energize after inspection.

        This is the only way the latch is cleared."""

    @abstractmethod
    async def reset_board(self) -> Dict[str, Any]:
        """Clear all tiles, rails, nets, and routes. Refused (InterlockError) while energized."""

    async def safe_shutdown(self) -> None:
        """The daemon is stopping: put the bench in its safe state (rails off).

        Must not block or take a lock, and must be safe to call twice. If the daemon's event loop is
        stuck, it is called from another thread (``serve.py``).
        """
        await self.de_energize()

    async def report_error(self, message: str, data: Optional[Dict[str, Any]] = None) -> None:
        """Record a daemon error (an unhandled exception) in the event log, if the backend has one."""

    async def set_board_profile(self, profile_id: str) -> Dict[str, Any]:
        """Switch the board profile (e.g. ``rev1`` or ``tessera-24``); clears the board."""
        raise NotImplementedError("This backend has a fixed board profile.")

    async def set_supply(self, settings: Dict[str, Any]) -> Dict[str, Any]:
        """Update the bench supply: current limit, soft start + ramp, expected transients."""
        raise NotImplementedError("This backend has no configurable bench supply.")

    async def run_spice_deck(self, req: SpiceRunRequest) -> Dict[str, Any]:
        """Run an uploaded SPICE deck as it is in sandboxed batch ngspice (ADR-002 stage 1)."""
        raise NotImplementedError("This backend cannot run imported SPICE decks.")

    @abstractmethod
    async def load_preset(self, preset_id: str) -> Dict[str, Any]:
        """Load a named canonical bench scenario cleanly."""

    @abstractmethod
    async def export_spice(self, req: SpiceExportRequest) -> Dict[str, Any]:
        """Export live P0.5 back-annotated ngspice subcircuit netlist for the current board."""

    @abstractmethod
    async def capture_scope(self, req: ScopeCaptureRequest) -> Dict[str, Any]:
        """Run on-demand ngspice scope/Bode/eye/PSRR/co-sim capture without blocking the event loop."""

    @abstractmethod
    async def run_fuzzer(self, req: FuzzerRequest) -> Dict[str, Any]:
        """Run on-demand target-agnostic adaptive ngspice fuzzer with live SOA protection."""

    @abstractmethod
    async def capture_logic_analyzer(self, req: LogicAnalyzerRequest) -> Dict[str, Any]:
        """Run on-demand iverilog simulation of rtl/fpga_crossbar.v and return digital waveforms."""

    # ------------------------------------------------------------------
    # Design import pipeline (ADR-002). Optional for hardware backends.
    # ------------------------------------------------------------------

    async def import_design(self, req: DesignImportRequest) -> Dict[str, Any]:  # pragma: no cover - default
        raise NotImplementedError("This backend does not support the design import pipeline.")

    async def confirm_design(self, req: DesignConfirmRequest) -> Dict[str, Any]:  # pragma: no cover - default
        raise NotImplementedError("This backend does not support the design import pipeline.")

    async def make_design_tiles(self) -> Dict[str, Any]:  # pragma: no cover - default
        raise NotImplementedError("This backend does not support the design import pipeline.")

    async def get_design(self) -> Dict[str, Any]:  # pragma: no cover - default
        raise NotImplementedError("This backend does not support the design import pipeline.")

    async def update_design_settings(self, req: DesignSettingsRequest) -> Dict[str, Any]:  # pragma: no cover
        raise NotImplementedError("This backend does not support the design import pipeline.")

    async def place_design(self, req: DesignPlaceRequest) -> Dict[str, Any]:  # pragma: no cover
        raise NotImplementedError("This backend does not support the design import pipeline.")

    async def partition_design(self, req: DesignPartitionRequest) -> Dict[str, Any]:  # pragma: no cover
        raise NotImplementedError("This backend does not support the design import pipeline.")

    async def cancel_sim(self, job_id: Optional[str] = None) -> Dict[str, Any]:  # pragma: no cover
        """Stop the running long simulation job (simulate as-is, evaluation, recombination)."""
        raise NotImplementedError("This backend cannot cancel simulations.")

    async def evaluate_design(self, req: DesignEvaluateRequest) -> Dict[str, Any]:  # pragma: no cover
        raise NotImplementedError("This backend does not support the design import pipeline.")

    async def recombine_design(self, req: DesignRecombineRequest) -> Dict[str, Any]:  # pragma: no cover
        raise NotImplementedError("This backend does not support the design import pipeline.")

    async def design_report(self) -> Dict[str, Any]:  # pragma: no cover
        raise NotImplementedError("This backend does not support the design import pipeline.")

    async def load_subcct(self, index: int) -> Dict[str, Any]:  # pragma: no cover
        raise NotImplementedError("This backend does not support the design import pipeline.")

    async def subcct_deck(self, index: int, mode: str = "matrix") -> Dict[str, Any]:  # pragma: no cover
        raise NotImplementedError("This backend does not support the design import pipeline.")

    async def design_deck(self) -> Dict[str, Any]:  # pragma: no cover
        raise NotImplementedError("This backend does not support the design import pipeline.")

    async def export_design(self) -> Dict[str, Any]:  # pragma: no cover
        raise NotImplementedError("This backend does not support the design import pipeline.")

    async def restore_design(self, req: DesignRestoreRequest) -> Dict[str, Any]:  # pragma: no cover
        raise NotImplementedError("This backend does not support the design import pipeline.")

    async def clear_design(self) -> Dict[str, Any]:  # pragma: no cover
        raise NotImplementedError("This backend does not support the design import pipeline.")

    # ------------------------------------------------------------------
    # Undo / redo of board and design edits. Optional for hardware backends.
    # ------------------------------------------------------------------

    async def get_history(self) -> Dict[str, Any]:  # pragma: no cover - default
        raise NotImplementedError("This backend has no undo history.")

    async def undo(self) -> Dict[str, Any]:  # pragma: no cover - default
        raise NotImplementedError("This backend has no undo history.")

    async def redo(self) -> Dict[str, Any]:  # pragma: no cover - default
        raise NotImplementedError("This backend has no undo history.")

    async def history_group(self, action: str, label: str = "") -> Dict[str, Any]:  # pragma: no cover
        raise NotImplementedError("This backend has no undo history.")

    async def project_tiles(self) -> Dict[str, Any]:  # pragma: no cover
        raise NotImplementedError("This backend does not support project tiles.")

    async def register_project_tile(self, req: ProjectTileRegisterRequest) -> Dict[str, Any]:  # pragma: no cover
        raise NotImplementedError("This backend does not support project tiles.")

    async def set_project_tile_pin_labels(self, tile_id: str, req: PinLabelsRequest) -> Dict[str, Any]:  # pragma: no cover
        raise NotImplementedError("This backend does not support project tiles.")

    async def remove_project_tile(self, tile_id: str) -> Dict[str, Any]:  # pragma: no cover
        raise NotImplementedError("This backend does not support project tiles.")

    async def build_sheet(self) -> Dict[str, Any]:  # pragma: no cover
        raise NotImplementedError("This backend does not support project tiles.")

