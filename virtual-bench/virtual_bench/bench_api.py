"""MCP-ready semantic VirtualBench API unifying Tile/Router/ERC/SPICE/Fuzzer."""

from __future__ import annotations

import copy
from typing import Dict, List, Optional

from .erc import BoardState, ERCReport, run_erc
from .fuzzer import characterize_and_cosim, run_adaptive_fuzzer
from .router import AutoRouter, LogicalNet, RoutingResult
from .spec import (
    BoardSpec,
    TILE_LIBRARY,
    TileDef,
    build_default_board_spec,
    normalize_rail_name,
)
from .spice_backannotate import SpiceBoardExport, export_routing_to_spice
from .spice_sim import sim_i2c_switch_comparison, sim_opamp_matrix_parasitics, sim_psrr_ripple_replay


class VirtualBench:
    """High-level semantic hardware controller ready to wrap as an MCP server."""

    def __init__(self, spec: Optional[BoardSpec] = None) -> None:
        self.spec = spec or build_default_board_spec()
        self.router = AutoRouter(self.spec)
        self.seated_tiles: Dict[str, TileDef] = {}
        self.bay_rails: Dict[str, Dict[str, float]] = {}
        self.nets: List[LogicalNet] = []
        self.last_routing: Optional[RoutingResult] = None
        self.power_enabled: bool = False

    def _require_de_energized(self, action: str) -> None:
        """Enforce pre-mutation power-down interlock before hardware state changes."""
        if self.power_enabled:
            raise RuntimeError(
                f"Hardware interlock active: cannot call {action}() while bench is energized. "
                "Call de_energize() or estop() before modifying tiles, rails, nets, or routes."
            )

    def place_tile(self, bay_id: str, part_id: str) -> dict:
        self._require_de_energized("place_tile")
        if bay_id not in self.spec.bays:
            raise ValueError(f"Unknown bay '{bay_id}'.")
        if part_id not in TILE_LIBRARY:
            raise ValueError(f"Unknown part_id '{part_id}'.")
        tile = TILE_LIBRARY[part_id]
        self.seated_tiles[bay_id] = tile
        # Invalidate stale routing cache and clear any prior bay rails from previous tile
        self.bay_rails.pop(bay_id, None)
        self.last_routing = None
        return {
            "bay_id": bay_id,
            "zone": self.spec.bays[bay_id].zone,
            "part_id": tile.part_id,
            "apriltag_id": tile.apriltag_id,
            "v_supply_max": tile.v_supply_max,
            "power_pads": list(tile.power_pads),
        }

    def set_rail(self, bay_id: str, rail_name: str, voltage_v: float) -> dict:
        self._require_de_energized("set_rail")
        if bay_id not in self.spec.bays:
            raise ValueError(f"Unknown bay '{bay_id}'.")
        zone = self.spec.bays[bay_id].zone
        canonical_rail = normalize_rail_name(rail_name, zone=zone)
        self.bay_rails.setdefault(bay_id, {})[canonical_rail] = float(voltage_v)
        return {
            "bay_id": bay_id,
            "rail": canonical_rail,
            "voltage_v": float(voltage_v),
        }

    def connect_net(self, net: LogicalNet) -> dict:
        self._require_de_energized("connect_net")
        net_copy = copy.deepcopy(net)
        self.nets = [n for n in self.nets if n.name != net_copy.name]
        self.nets.append(net_copy)
        self.last_routing = None
        return {
            "net_name": net_copy.name,
            "endpoints": list(net_copy.endpoints),
        }

    def route_all(self) -> RoutingResult:
        self._require_de_energized("route_all")
        self.last_routing = self.router.route(self.nets, self.seated_tiles)
        return self.last_routing

    def run_erc(self) -> ERCReport:
        routes = self.last_routing.allocations if self.last_routing is not None else None
        state = BoardState(
            spec=self.spec,
            seated_tiles=self.seated_tiles,
            bay_rails=self.bay_rails,
            nets=self.nets,
            routes=routes,
        )
        return run_erc(state)

    def de_energize(self) -> dict:
        """Safely disarm all bay power rails and unlock hardware mutations."""
        was_energized = self.power_enabled
        self.power_enabled = False
        return {
            "energized": False,
            "was_energized": was_energized,
            "status": "DE_ENERGIZED",
        }

    def estop(self, reason: str = "operator_estop") -> dict:
        """Emergency-stop hardware power immediately and return structured status."""
        was_energized = self.power_enabled
        self.power_enabled = False
        return {
            "energized": False,
            "was_energized": was_energized,
            "estop_triggered": True,
            "reason": reason,
            "status": "ESTOP",
        }

    def energize(self) -> dict:
        if self.last_routing is None:
            self.route_all()
        assert self.last_routing is not None
        erc = self.run_erc()
        if not self.last_routing.success or not erc.passed:
            self.power_enabled = False
            return {
                "energized": False,
                "routing_success": self.last_routing.success,
                "failed_nets": self.last_routing.failed_nets,
                "erc_passed": erc.passed,
                "erc_errors": [e.__dict__ for e in erc.errors],
            }
        self.power_enabled = True
        return {
            "energized": True,
            "routed_nets": len(self.last_routing.allocations),
            "erc_warnings": [w.__dict__ for w in erc.warnings],
        }

    def capture_scope(self, mode: str = "opamp_parasitics", **kwargs) -> dict:
        if mode == "opamp_parasitics":
            return sim_opamp_matrix_parasitics(**kwargs)
        if mode == "i2c":
            return sim_i2c_switch_comparison(**kwargs)
        if mode == "psrr_replay":
            return sim_psrr_ripple_replay()
        if mode == "cosim":
            return characterize_and_cosim()
        raise ValueError(f"Unsupported capture_scope mode '{mode}'.")

    def run_adaptive_fuzz(self, **kwargs) -> dict:
        return run_adaptive_fuzzer(**kwargs)

    def export_spice_netlist(
        self,
        *,
        include_inductance: bool = True,
        include_instrument_loads: bool = True,
        allow_partial: bool = False,
        top_subckt_name: str = "tessera_board_interconnect",
    ) -> SpiceBoardExport:
        """Export the current routed board topology as back-annotated ngspice subcircuits."""
        if self.last_routing is None:
            self.route_all()
        assert self.last_routing is not None
        return export_routing_to_spice(
            self.last_routing,
            self.spec,
            seated_tiles=self.seated_tiles,
            include_inductance=include_inductance,
            include_instrument_loads=include_instrument_loads,
            allow_partial=allow_partial,
            top_subckt_name=top_subckt_name,
        )


def run_agent_session_demo() -> dict:
    """Demonstrate a scripted AI agent workflow catching an intentional 12V ERC fault before fixing & energizing."""
    bench = VirtualBench()
    bench.place_tile("D0", "RP2040_XIAO")
    bench.place_tile("D1", "BME280_I2C")
    bench.place_tile("A0", "OPA172_OPAMP")
    bench.place_tile("A1", "PASSIVE_RC_PAIR")

    # Intentional AI mistake: sets 12.0V onto BME280_I2C (max 3.6V)!
    bench.set_rail("D0", "VDD_DIG", 3.3)
    bench.set_rail("D0", "GND", 0.0)
    bench.set_rail("D1", "VDD_DIG", 12.0)
    bench.set_rail("D1", "GND", 0.0)
    bench.set_rail("A0", "VPOS", 12.0)
    bench.set_rail("A0", "VNEG", -12.0)
    bench.set_rail("A0", "GND", 0.0)

    bench.connect_net(LogicalNet("I2C_SDA", [("D0", 1), ("D1", 1)], est_current_ma=3.0, max_voltage_v=3.3))
    bench.connect_net(LogicalNet("I2C_SCL", [("D0", 2), ("D1", 2)], est_current_ma=3.0, max_voltage_v=3.3))
    bench.connect_net(LogicalNet("AMP_IN", [("D0", 8), ("A0", 3)], max_voltage_v=3.3))
    bench.connect_net(LogicalNet("AMP_FB", [("A0", 6), ("A1", 1), ("SCOPE_CH1", "IN")], max_voltage_v=10.0, min_voltage_v=-10.0))
    bench.connect_net(LogicalNet("AMP_SUM", [("A0", 2), ("A1", 2), ("A1", 3)], max_voltage_v=5.0, min_voltage_v=-5.0))

    attempt_1 = bench.energize()
    assert not attempt_1["energized"], "ERC must block 12V on 3.6V BME280!"

    # AI reads ERC error (bench remains safely de-energized) and corrects D1 rail to 3.3V
    bench.set_rail("D1", "VDD_DIG", 3.3)
    attempt_2 = bench.energize()
    assert attempt_2["energized"], f"Expected clean energize after fix: {attempt_2}"

    # Verify clean shutdown via de_energize()
    shutdown = bench.de_energize()
    assert not shutdown["energized"] and shutdown["was_energized"]

    return {
        "attempt_1_blocked": attempt_1,
        "attempt_2_energized": attempt_2,
        "de_energized": shutdown,
        "routes": [r.to_dict() for r in bench.last_routing.allocations] if bench.last_routing else [],
    }
