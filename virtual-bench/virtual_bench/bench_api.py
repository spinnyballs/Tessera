"""MCP-ready semantic VirtualBench API unifying Tile/Router/ERC/SPICE/Fuzzer."""

from __future__ import annotations

import copy
import math
from typing import Dict, List, Optional

from .erc import BoardState, ERCReport, run_erc
from .fuzzer import characterize_and_cosim, run_adaptive_fuzzer
from .calibration import BoardCalibration
from .router import AutoRouter, LogicalNet, RoutingResult, StackPolicy
from .spec import (
    BoardSpec,
    GROUND_RAILS,
    TILE_LIBRARY,
    TileDef,
    build_default_board_spec,
    clean_pin_label,
    normalize_rail_name,
)
from .spice_backannotate import SpiceBoardExport, export_routing_to_spice
from .supply import SupplySettings, evaluate_transients, simulate_power_up
from .spice_sim import sim_i2c_switch_comparison, sim_opamp_matrix_parasitics, sim_psrr_ripple_replay


ZONE_DEFAULT_OCP_A: Dict[str, float] = {
    "DIGITAL": 0.5,
    "ANALOG": 0.25,
    "POWER": 3.0,
}

ZONE_MAX_OCP_A: Dict[str, float] = {
    "DIGITAL": 1.0,
    "ANALOG": 0.5,
    "POWER": 5.0,
}


#: Calibration in use per board profile, and the stacking policy, for benches built without
#: explicit ones (the Sub-CCT evaluator and partitioner build their own VirtualBench). Studio sets
#: these so evaluations route like the board on the bench; empty = datasheet values.
_ACTIVE_CALIBRATIONS: Dict[str, BoardCalibration] = {}
_ACTIVE_STACK_POLICY: List[StackPolicy] = []


def use_calibration(cal: BoardCalibration) -> None:
    """Make ``cal`` the calibration every new VirtualBench of its profile routes with."""
    if cal.is_datasheet:
        _ACTIVE_CALIBRATIONS.pop(cal.profile_id, None)
    else:
        _ACTIVE_CALIBRATIONS[cal.profile_id] = cal


def use_stack_policy(policy: Optional[StackPolicy]) -> None:
    """Default stacking policy for new VirtualBench objects (None = the built-in default)."""
    _ACTIVE_STACK_POLICY[:] = [policy] if policy is not None else []


class InterlockError(RuntimeError):
    """A change was refused because the bench is energized (de-energize or E-STOP first)."""


class VirtualBench:
    """High-level semantic hardware controller ready to wrap as an MCP server."""

    def __init__(
        self,
        spec: Optional[BoardSpec] = None,
        *,
        calibration: Optional[BoardCalibration] = None,
        stack_policy: Optional[StackPolicy] = None,
    ) -> None:
        self.spec = spec or build_default_board_spec()
        #: Parallel-path stacking (router.StackPolicy). On by default for the bench: spare lanes
        #: are free resistance cuts. ``StackPolicy(enabled=False)`` gives one path per net.
        if stack_policy is None:
            stack_policy = copy.deepcopy(_ACTIVE_STACK_POLICY[0]) if _ACTIVE_STACK_POLICY else StackPolicy()
        self.stack_policy: StackPolicy = stack_policy
        if calibration is None:
            calibration = _ACTIVE_CALIBRATIONS.get(self.spec.profile_id)
        self.router = AutoRouter(self.spec, calibration=calibration, stack_policy=self.stack_policy)
        #: Last routing kept for sticky re-routes even after an edit invalidates ``last_routing``.
        self._sticky_routing: Optional[RoutingResult] = None
        self.seated_tiles: Dict[str, TileDef] = {}
        self.bay_rails: Dict[str, Dict[str, float]] = {}
        self.bay_ocp_limits: Dict[str, Dict[str, float]] = {}
        self.nets: List[LogicalNet] = []
        #: Per-design pin aliases: bay -> pin number -> label. Display only; nets, routing and ERC
        #: keep using pin numbers. Cleared when the bay's tile changes.
        self.pin_labels: Dict[str, Dict[int, str]] = {}
        self.last_routing: Optional[RoutingResult] = None
        self.power_enabled: bool = False
        #: Bench supply feeding VIN_PWR (CV/CC, soft start, expected transients).
        self.supply: SupplySettings = SupplySettings()
        self.last_power_up: Optional[dict] = None

    @property
    def calibration(self) -> BoardCalibration:
        return self.router.calibration

    def set_calibration(self, cal: Optional[BoardCalibration]) -> dict:
        """Route with a board's measured switch resistance (None = datasheet). Refused while energized."""
        self._require_de_energized("set_calibration")
        cal = cal or BoardCalibration.datasheet(self.spec.profile_id)
        if cal.profile_id != self.spec.profile_id:
            raise ValueError(
                f"Calibration table is for board profile '{cal.profile_id}', but this board is '{self.spec.profile_id}'."
            )
        self.router = AutoRouter(self.spec, calibration=cal, stack_policy=self.stack_policy)
        self._reroute_if_routed()
        return cal.summary()

    def set_stack_policy(self, policy: StackPolicy) -> dict:
        """Change parallel-path stacking. Refused while energized; re-routes (sticky) when routed."""
        self._require_de_energized("set_stack_policy")
        self.stack_policy = policy
        self.router.stack_policy = policy
        self._reroute_if_routed()
        return policy.to_dict()

    def set_net_stack(self, net_name: str, paths: Optional[int]) -> dict:
        """Per-net override of parallel paths (1 = never stack, None = class default)."""
        self._require_de_energized("set_net_stack")
        net = next((n for n in self.nets if n.name == net_name), None)
        if net is None:
            raise ValueError(f"Unknown net '{net_name}'.")
        if paths is not None and (isinstance(paths, bool) or not isinstance(paths, int) or not 1 <= paths <= 4):
            raise ValueError("Parallel paths must be a whole number from 1 to 4.")
        net.stack = paths
        self._reroute_if_routed()
        return {"net_name": net_name, "stack": paths}

    def _reroute_if_routed(self) -> None:
        if self.last_routing is not None:
            self.route_all()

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
        prev = self.seated_tiles.get(bay_id)
        if prev is None or prev.part_id != part_id:
            self.pin_labels.pop(bay_id, None)
        self.seated_tiles[bay_id] = tile
        # Invalidate stale routing cache and clear any prior bay rails from previous tile
        self.bay_rails.pop(bay_id, None)
        self.bay_ocp_limits.pop(bay_id, None)
        self.last_routing = None
        return {
            "bay_id": bay_id,
            "zone": self.spec.bays[bay_id].zone,
            "part_id": tile.part_id,
            "apriltag_id": tile.apriltag_id,
            "v_supply_max": tile.v_supply_max,
            "power_pads": list(tile.power_pads),
        }

    def remove_tile(self, bay_id: str) -> dict:
        """Unseat a tile from ``bay_id``, clearing its bay rails and invalidating stale routes."""
        self._require_de_energized("remove_tile")
        if bay_id not in self.spec.bays:
            raise ValueError(f"Unknown bay '{bay_id}'.")
        removed = self.seated_tiles.pop(bay_id, None)
        self.pin_labels.pop(bay_id, None)
        self.bay_rails.pop(bay_id, None)
        self.bay_ocp_limits.pop(bay_id, None)
        self.last_routing = None
        return {
            "bay_id": bay_id,
            "removed": removed is not None,
            "part_id": removed.part_id if removed is not None else None,
        }

    def set_pin_label(self, bay_id: str, pin_num: int, label: str) -> dict:
        """Give ``bay_id``'s pin ``pin_num`` a display label for this design (blank clears it).

        Labels are display only, so this is allowed while energized: nets, routes and ERC never
        read them."""
        tile = self.seated_tiles.get(bay_id)
        if tile is None:
            raise ValueError(f"Bay '{bay_id}' has no tile; seat one before renaming its pins.")
        pin_num = int(pin_num)
        if pin_num not in tile.pins:
            raise ValueError(f"'{tile.part_id}' in '{bay_id}' has no pin P{pin_num}.")
        text = clean_pin_label(label)
        bay = self.pin_labels.setdefault(bay_id, {})
        if text and text != tile.pins[pin_num].name:
            bay[pin_num] = text
        else:
            bay.pop(pin_num, None)
        if not bay:
            self.pin_labels.pop(bay_id, None)
        return {"bay_id": bay_id, "pin_num": pin_num, "label": self.pin_label(bay_id, pin_num),
                "alias": self.pin_labels.get(bay_id, {}).get(pin_num)}

    def pin_label(self, bay_id: str, pin_num: int) -> str:
        """What a pin is called on screen: the design alias, else the tile's own label, else its name."""
        tile = self.seated_tiles.get(bay_id)
        alias = self.pin_labels.get(bay_id, {}).get(int(pin_num))
        if alias:
            return alias
        if tile is None or int(pin_num) not in tile.pins:
            return f"P{pin_num}"
        pin = tile.pins[int(pin_num)]
        return pin.label or pin.name

    def set_rail(
        self,
        bay_id: str,
        rail_name: str,
        voltage_v: float,
        current_limit_a: Optional[float] = None,
    ) -> dict:
        self._require_de_energized("set_rail")
        if bay_id not in self.spec.bays:
            raise ValueError(f"Unknown bay '{bay_id}'.")
        v_val = float(voltage_v)
        if not math.isfinite(v_val):
            raise ValueError(f"Rail voltage must be finite (got {voltage_v!r}).")
        zone = self.spec.bays[bay_id].zone
        canonical_rail = normalize_rail_name(rail_name, zone=zone)

        if canonical_rail in GROUND_RAILS:
            ocp_a = 0.0
        else:
            max_ocp = ZONE_MAX_OCP_A[zone]
            if current_limit_a is None:
                ocp_a = self.bay_ocp_limits.get(bay_id, {}).get(
                    canonical_rail, ZONE_DEFAULT_OCP_A[zone]
                )
            else:
                ocp_a = float(current_limit_a)
                if not math.isfinite(ocp_a) or ocp_a <= 0.0 or ocp_a > max_ocp:
                    raise ValueError(
                        f"OCP current_limit_a={ocp_a!r}A out of bounds for {zone} zone "
                        f"(allowed (0, {max_ocp}A])."
                    )

        self.bay_rails.setdefault(bay_id, {})[canonical_rail] = v_val
        # Rail voltages steer CH446Q vs. HV_ABUS lane selection: invalidate cached routes
        self.last_routing = None
        if canonical_rail not in GROUND_RAILS:
            self.bay_ocp_limits.setdefault(bay_id, {})[canonical_rail] = round(ocp_a, 4)
        return {
            "bay_id": bay_id,
            "rail": canonical_rail,
            "voltage_v": v_val,
            "current_limit_a": round(ocp_a, 4),
        }

    def clear_rail(self, bay_id: str, rail_name: Optional[str] = None) -> dict:
        """Clear one canonical rail on ``bay_id`` or all rails on ``bay_id`` if ``rail_name`` is None."""
        self._require_de_energized("clear_rail")
        if bay_id not in self.spec.bays:
            raise ValueError(f"Unknown bay '{bay_id}'.")
        self.last_routing = None
        if rail_name is None:
            cleared = list(self.bay_rails.pop(bay_id, {}).keys())
            self.bay_ocp_limits.pop(bay_id, None)
            return {"bay_id": bay_id, "cleared_rails": cleared}
        zone = self.spec.bays[bay_id].zone
        canonical_rail = normalize_rail_name(rail_name, zone=zone)
        rails = self.bay_rails.get(bay_id, {})
        removed = rails.pop(canonical_rail, None) is not None
        if not rails and bay_id in self.bay_rails:
            self.bay_rails.pop(bay_id, None)
        ocps = self.bay_ocp_limits.get(bay_id, {})
        ocps.pop(canonical_rail, None)
        if not ocps and bay_id in self.bay_ocp_limits:
            self.bay_ocp_limits.pop(bay_id, None)
        return {
            "bay_id": bay_id,
            "cleared_rails": [canonical_rail] if removed else [],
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

    def disconnect_net(self, net_name: str) -> dict:
        """Remove a logical net by name and invalidate stale routing."""
        self._require_de_energized("disconnect_net")
        before = len(self.nets)
        self.nets = [n for n in self.nets if n.name != net_name]
        removed = len(self.nets) < before
        if removed:
            self.last_routing = None
        return {"net_name": net_name, "removed": removed}

    def clear_board(self) -> dict:
        """Reset all seated tiles, bay rails, OCP limits, nets, and routes (must be de-energized)."""
        self._require_de_energized("clear_board")
        self.seated_tiles.clear()
        self.pin_labels.clear()
        self.bay_rails.clear()
        self.bay_ocp_limits.clear()
        self.nets.clear()
        self.last_routing = None
        self._sticky_routing = None
        return {"cleared": True}

    def set_supply(self, settings: dict) -> dict:
        """Update the bench supply (partial dict allowed). Refused while energized."""
        self._require_de_energized("set_supply")
        self.supply = SupplySettings.from_dict(settings, base=self.supply)
        self.last_power_up = None
        return self.supply.to_dict()

    def _powered_supply_bays(self) -> Dict[str, float]:
        """Power bays fed from VIN_PWR, mapped to their VIN_PWR setpoint."""
        out: Dict[str, float] = {}
        for bay_id, rails in self.bay_rails.items():
            if self.spec.bays[bay_id].zone != "POWER" or bay_id not in self.seated_tiles:
                continue
            v = rails.get("VIN_PWR", 0.0)
            if v > 1e-6:
                out[bay_id] = float(v)
        return out

    def simulate_power_up(self) -> Optional[dict]:
        """Run the CV/CC power-up model for the current board (``None`` if nothing on VIN_PWR)."""
        bays = self._powered_supply_bays()
        if not bays:
            return None
        caps = {b: self.seated_tiles[b].input_cap_uf for b in bays}
        ocps = {
            b: self.bay_ocp_limits.get(b, {}).get("VIN_PWR", ZONE_DEFAULT_OCP_A["POWER"]) for b in bays
        }
        res = simulate_power_up(self.supply, max(bays.values()), caps, ocps)
        net_bays = {
            n.name: [str(ep[0]) for ep in n.endpoints if str(ep[0]) in self.spec.bays] for n in self.nets
        }
        warnings, errors = evaluate_transients(res.pop("_events"), self.supply.expected_transients, net_bays)
        res["transient_warnings"] = warnings
        res["trips"] = errors
        return res

    def route_all(self, *, fresh: bool = False) -> RoutingResult:
        """Route every net. Sticky by default: nets keep their lanes from the last routing.

        ``fresh=True`` routes from scratch (the old behaviour; lanes may all change).
        """
        self._require_de_energized("route_all")
        previous = None if fresh else (self.last_routing or self._sticky_routing)
        self.last_routing = self.router.route(
            self.nets, self.seated_tiles, bay_rails=self.bay_rails, previous=previous
        )
        self._sticky_routing = self.last_routing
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

    def _check_ocp_violations(self) -> List[dict]:
        """Check whether seated tile steady-state supply current exceeds any bay rail OCP limit."""
        violations: List[dict] = []
        for bay_id, tile in self.seated_tiles.items():
            if tile.est_supply_ma <= 0.0:
                continue
            est_a = tile.est_supply_ma / 1000.0
            rails = self.bay_rails.get(bay_id, {})
            ocps = self.bay_ocp_limits.get(bay_id, {})
            for rname, v_val in rails.items():
                if rname in GROUND_RAILS or abs(v_val) < 1e-6:
                    continue
                lim_a = ocps.get(rname, ZONE_DEFAULT_OCP_A[self.spec.bays[bay_id].zone])
                if est_a > lim_a + 1e-9:
                    violations.append(
                        {
                            "code": "OCP_LIMIT_EXCEEDED",
                            "severity": "ERROR",
                            "bay_id": bay_id,
                            "net_name": None,
                            "message": (
                                f"Bay {bay_id} ({tile.part_id}) estimated supply current "
                                f"{tile.est_supply_ma:.1f} mA exceeds {rname} OCP clamp "
                                f"{lim_a * 1000.0:.1f} mA ({lim_a:.3f} A)."
                            ),
                        }
                    )
        return violations

    def _compute_simulated_telemetry(self) -> Dict[str, dict]:
        """Compute per-bay simulated INA219 voltage/current/power telemetry."""
        telemetry: Dict[str, dict] = {}
        for bay_id, bay in self.spec.bays.items():
            tile = self.seated_tiles.get(bay_id)
            rails = self.bay_rails.get(bay_id, {})
            ocps = self.bay_ocp_limits.get(bay_id, {})
            rail_readings: Dict[str, dict] = {}
            total_power_mw = 0.0
            for rname, v_set in rails.items():
                v_meas = float(v_set) if self.power_enabled else 0.0
                if self.power_enabled and tile is not None and rname not in GROUND_RAILS and abs(v_set) > 1e-6:
                    i_ma = float(tile.est_supply_ma)
                else:
                    i_ma = 0.0
                p_mw = abs(v_meas) * i_ma
                total_power_mw += p_mw
                rail_readings[rname] = {
                    "set_v": round(float(v_set), 3),
                    "measured_v": round(v_meas, 3),
                    "current_ma": round(i_ma, 2),
                    "power_mw": round(p_mw, 2),
                    "ocp_limit_a": round(
                        ocps.get(rname, 0.0 if rname in GROUND_RAILS else ZONE_DEFAULT_OCP_A[bay.zone]),
                        4,
                    ),
                }
            telemetry[bay_id] = {
                "source": "SIMULATED",  # a hardware driver says MEASURED; the UI labels every number with it
                "zone": bay.zone,
                "energized": self.power_enabled and bool(rails),
                "total_power_mw": round(total_power_mw, 2),
                "rails": rail_readings,
            }
        return telemetry

    def get_state(self) -> dict:
        """Return a complete, JSON-serializable snapshot of the VirtualBench hardware state."""
        erc = self.run_erc()
        ocp_errors = self._check_ocp_violations()
        all_errors = [e.__dict__ for e in erc.errors] + ocp_errors
        erc_passed = erc.passed and len(ocp_errors) == 0
        routing_payload = None
        if self.last_routing is not None:
            bus_util: Dict[str, int] = {}
            for a in self.last_routing.allocations:
                for b in a.buses_allocated:
                    if b.startswith("ABUS"):
                        key = "ABUS"
                    elif b.startswith("BRIDGE"):
                        key = "BRIDGE"
                    elif b.startswith("OD_BUS"):
                        key = "OD_BUS"
                    elif b.startswith("FPGA"):
                        key = "FPGA_CROSSBAR"
                    elif b.startswith("PWR_"):
                        key = "POWER_RELAY"
                    else:
                        key = b
                    bus_util[key] = bus_util.get(key, 0) + 1
            routing_payload = {
                "success": self.last_routing.success,
                "allocations": [a.to_dict() for a in self.last_routing.allocations],
                "failed_nets": [f"{n}: {r}" for n, r in self.last_routing.failed_nets],
                "bus_utilization": bus_util,
                "moved_nets": list(self.last_routing.moved_nets),
                "spare_lanes": dict(self.last_routing.spare_lanes),
            }
        supply_payload = {
            "settings": self.supply.to_dict(),
            "power_up": self.last_power_up,
            "mode": (
                "OFF" if not self.power_enabled or not self._powered_supply_bays() else "CV"
            ),
        }
        return {
            "supply": supply_payload,
            "calibration": self.calibration.summary(),
            "stack_policy": self.stack_policy.to_dict(),
            "power_enabled": self.power_enabled,
            "seated_tiles": {bid: tile.to_dict() for bid, tile in self.seated_tiles.items()},
            "pin_labels": {bid: {str(k): v for k, v in sorted(m.items())} for bid, m in self.pin_labels.items() if m},
            "bay_rails": {bid: dict(rails) for bid, rails in self.bay_rails.items()},
            "bay_ocp_limits": {bid: dict(ocps) for bid, ocps in self.bay_ocp_limits.items()},
            "nets": [
                {
                    "name": n.name,
                    "endpoints": [list(ep) for ep in n.endpoints],
                    "net_class": n.net_class,
                    "est_current_ma": n.est_current_ma,
                    "max_voltage_v": n.max_voltage_v,
                    "min_voltage_v": n.min_voltage_v,
                    "stack": n.stack,
                }
                for n in self.nets
            ],
            "routing": routing_payload,
            "erc": {
                "passed": erc_passed,
                "errors": all_errors,
                "warnings": [w.__dict__ for w in erc.warnings]
                + (list(self.last_power_up["transient_warnings"]) if self.power_enabled and self.last_power_up else []),
            },
            "telemetry": self._compute_simulated_telemetry(),
        }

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
        ocp_errors = self._check_ocp_violations()
        all_errors = [e.__dict__ for e in erc.errors] + ocp_errors
        erc_passed = erc.passed and len(ocp_errors) == 0
        if not self.last_routing.success or not erc_passed:
            self.power_enabled = False
            return {
                "energized": False,
                "routing_success": self.last_routing.success,
                "failed_nets": self.last_routing.failed_nets,
                "erc_passed": erc_passed,
                "erc_errors": all_errors,
            }
        # Power-up through the bench supply: inrush may push it (or a bay eFuse) into
        # current limit. Allowed only inside an expected-transient rule; otherwise trip.
        self.last_power_up = self.simulate_power_up()
        if self.last_power_up is not None and self.last_power_up["trips"]:
            self.power_enabled = False
            return {
                "energized": False,
                "supply_trip": True,
                "routing_success": True,
                "failed_nets": [],
                "erc_passed": True,
                "erc_errors": list(self.last_power_up["trips"]),
                "power_up": self.last_power_up,
            }
        self.power_enabled = True
        transient = self.last_power_up["transient_warnings"] if self.last_power_up else []
        return {
            "energized": True,
            "routed_nets": len(self.last_routing.allocations),
            "erc_warnings": [w.__dict__ for w in erc.warnings] + list(transient),
            "power_up": self.last_power_up,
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
        delay_model: str = "tline",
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
            delay_model=delay_model,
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
