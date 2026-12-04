"""MCP-ready semantic VirtualBench API unifying Tile/Router/ERC/SPICE/Fuzzer."""

from __future__ import annotations

from typing import Dict, List, Optional

from .erc import BoardState, ERCReport, run_erc
from .fuzzer import characterize_and_cosim, run_adaptive_fuzzer
from .router import AutoRouter, LogicalNet, RoutingResult
from .spec import BoardSpec, TILE_LIBRARY, TileDef, build_default_board_spec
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

    def place_tile(self, bay_id: str, part_id: str) -> dict:
        if bay_id not in self.spec.bays:
            raise ValueError(f"Unknown bay '{bay_id}'.")
        if part_id not in TILE_LIBRARY:
            raise ValueError(f"Unknown part_id '{part_id}'.")
        tile = TILE_LIBRARY[part_id]
        self.seated_tiles[bay_id] = tile
        self.power_enabled = False
        return {
            "bay_id": bay_id,
            "zone": self.spec.bays[bay_id].zone,
            "part_id": tile.part_id,
            "apriltag_id": tile.apriltag_id,
            "v_supply_max": tile.v_supply_max,
        }

    def set_rail(self, bay_id: str, rail_name: str, voltage_v: float) -> dict:
        if bay_id not in self.spec.bays:
            raise ValueError(f"Unknown bay '{bay_id}'.")
        self.bay_rails.setdefault(bay_id, {})[rail_name] = float(voltage_v)
        self.power_enabled = False
        return {"bay_id": bay_id, "rail": rail_name, "voltage_v": float(voltage_v)}

    def connect_net(self, net: LogicalNet) -> dict:
        self.nets = [n for n in self.nets if n.name != net.name]
        self.nets.append(net)
        self.last_routing = None
        self.power_enabled = False
        return {"net_name": net.name, "endpoints": net.endpoints}

    def route_all(self) -> RoutingResult:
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


def run_agent_session_demo() -> dict:
    """Demonstrate a scripted AI agent workflow catching an intentional 12V ERC fault before fixing & energizing."""
    bench = VirtualBench()
    bench.place_tile("D0", "RP2040_XIAO")
    bench.place_tile("D1", "BME280_I2C")
    bench.place_tile("A0", "OPA172_OPAMP")
    bench.place_tile("A1", "PASSIVE_RC_PAIR")

    # Intentional AI mistake: sets 12.0V onto BME280_I2C (max 3.6V)!
    bench.set_rail("D0", "VDD_BAY", 3.3)
    bench.set_rail("D1", "VDD_BAY", 12.0)
    bench.set_rail("A0", "VPOS", 12.0)
    bench.set_rail("A0", "VNEG", -12.0)

    bench.connect_net(LogicalNet("I2C_SDA", [("D0", 1), ("D1", 1)], est_current_ma=3.0, max_voltage_v=3.3))
    bench.connect_net(LogicalNet("I2C_SCL", [("D0", 2), ("D1", 2)], est_current_ma=3.0, max_voltage_v=3.3))
    bench.connect_net(LogicalNet("AMP_IN", [("D0", 8), ("A0", 3)], max_voltage_v=3.3))
    bench.connect_net(LogicalNet("AMP_FB", [("A0", 6), ("A1", 1), ("SCOPE_CH1", "IN")], max_voltage_v=10.0, min_voltage_v=-10.0))
    bench.connect_net(LogicalNet("AMP_SUM", [("A0", 2), ("A1", 2), ("A1", 3)], max_voltage_v=5.0, min_voltage_v=-5.0))

    attempt_1 = bench.energize()
    assert not attempt_1["energized"], "ERC must block 12V on 3.6V BME280!"

    # AI reads ERC error and corrects D1 rail to 3.3V
    bench.set_rail("D1", "VDD_BAY", 3.3)
    attempt_2 = bench.energize()
    assert attempt_2["energized"], f"Expected clean energize after fix: {attempt_2}"

    return {
        "attempt_1_blocked": attempt_1,
        "attempt_2_energized": attempt_2,
        "routes": [r.__dict__ for r in bench.last_routing.allocations] if bench.last_routing else [],
    }
