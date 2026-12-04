"""Deterministic Electrical Rule Checker (ERC) for the Virtual Bench."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple, TYPE_CHECKING

from .spec import BoardSpec, SWITCH_MODELS, TileDef

if TYPE_CHECKING:
    from .router import LogicalNet, RouteAllocation


@dataclass
class ERCError:
    code: str
    severity: str  # "ERROR" or "WARNING"
    message: str
    bay_id: Optional[str] = None
    net_name: Optional[str] = None


@dataclass
class ERCReport:
    passed: bool
    errors: List[ERCError] = field(default_factory=list)
    warnings: List[ERCError] = field(default_factory=list)

    def summary(self) -> str:
        status = "PASS" if self.passed else "FAIL"
        lines = [f"ERC {status}: {len(self.errors)} error(s), {len(self.warnings)} warning(s)"]
        for e in self.errors:
            lines.append(f"  [ERROR:{e.code}] {e.message}")
        for w in self.warnings:
            lines.append(f"  [WARN:{w.code}] {w.message}")
        return "\n".join(lines)


@dataclass
class BoardState:
    spec: BoardSpec
    seated_tiles: Dict[str, TileDef] = field(default_factory=dict)
    bay_rails: Dict[str, Dict[str, float]] = field(default_factory=dict)
    nets: List["LogicalNet"] = field(default_factory=list)
    routes: Optional[List["RouteAllocation"]] = None


def _is_power_rail_name(name: str) -> bool:
    u = name.upper()
    return u in {"GND", "PGND", "VDD_DIG", "VDD_BAY", "VPOS", "VNEG", "VIN_PWR", "VOUT_PWR", "LOAD_BUS"}


def run_erc(board_state: BoardState) -> ERCReport:
    """Run deterministic safety & electrical checks before energizing hardware."""
    errors: List[ERCError] = []
    warnings: List[ERCError] = []

    spec = board_state.spec
    ch446q = SWITCH_MODELS["CH446Q_PASS"]

    # 1. Bay-level rail & zone checks
    for bay_id, tile in board_state.seated_tiles.items():
        if bay_id not in spec.bays:
            errors.append(ERCError("UNKNOWN_BAY", "ERROR", f"Bay '{bay_id}' does not exist in BoardSpec.", bay_id=bay_id))
            continue
        bay = spec.bays[bay_id]

        # Zone compatibility warning/error
        if tile.preferred_zone == "POWER" and bay.zone != "POWER":
            errors.append(
                ERCError(
                    "WRONG_ZONE_POWER",
                    "ERROR",
                    f"High-power tile '{tile.part_id}' placed in {bay.zone} bay '{bay_id}'; requires POWER bay.",
                    bay_id=bay_id,
                )
            )
        elif tile.preferred_zone != bay.zone:
            warnings.append(
                ERCError(
                    "SUBOPTIMAL_ZONE",
                    "WARNING",
                    f"Tile '{tile.part_id}' (preferred {tile.preferred_zone}) seated in {bay.zone} bay '{bay_id}'.",
                    bay_id=bay_id,
                )
            )

        rails = board_state.bay_rails.get(bay_id, {})
        for rail_name, voltage in rails.items():
            r_upper = rail_name.upper()
            if r_upper in {"GND", "PGND"}:
                if abs(voltage) > 0.05:
                    errors.append(
                        ERCError(
                            "NONZERO_GND",
                            "ERROR",
                            f"Bay '{bay_id}' ground rail '{rail_name}' set to {voltage:.2f}V (must be 0V).",
                            bay_id=bay_id,
                        )
                    )
                continue

            if r_upper in {"VDD_BAY", "VDD_DIG", "VPOS", "VCC"}:
                if voltage > tile.v_supply_max + 1e-6:
                    errors.append(
                        ERCError(
                            "OVERVOLTAGE_RAIL",
                            "ERROR",
                            (
                                f"Bay '{bay_id}' rail {rail_name}={voltage:.2f}V exceeds seated tile "
                                f"'{tile.part_id}' max supply {tile.v_supply_max:.2f}V!"
                            ),
                            bay_id=bay_id,
                        )
                    )
                if 0.0 < voltage < tile.v_supply_min - 1e-6:
                    warnings.append(
                        ERCError(
                            "UNDERVOLTAGE_RAIL",
                            "WARNING",
                            (
                                f"Bay '{bay_id}' rail {rail_name}={voltage:.2f}V is below '{tile.part_id}' "
                                f"recommended min {tile.v_supply_min:.2f}V."
                            ),
                            bay_id=bay_id,
                        )
                    )
            if r_upper == "VNEG" and voltage < -12.0 - 1e-6 and bay.zone == "ANALOG":
                errors.append(
                    ERCError(
                        "CROSSPOINT_VNEG_LIMIT",
                        "ERROR",
                        f"Bay '{bay_id}' VNEG={voltage:.2f}V exceeds CH446Q -12.0V limit.",
                        bay_id=bay_id,
                    )
                )
            if bay.zone == "ANALOG" and (voltage > ch446q.v_max + 1e-6 or voltage < ch446q.v_min - 1e-6):
                errors.append(
                    ERCError(
                        "CROSSPOINT_HEADROOM",
                        "ERROR",
                        f"Bay '{bay_id}' rail {rail_name}={voltage:.2f}V exceeds CH446Q ±12V headroom.",
                        bay_id=bay_id,
                    )
                )

    # 2. Net-level & pin-level checks
    for net in board_state.nets:
        rail_endpoints: List[str] = []
        gnd_endpoints: List[str] = []
        pwr_pos_pins = 0
        pwr_neg_pins = 0
        pwr_gnd_pins = 0
        dig_out_pins: List[Tuple[str, int]] = []
        open_drain_pins: List[Tuple[str, int]] = []
        has_analog_or_passive = False
        max_pin_current_ma = net.est_current_ma

        for ep in net.endpoints:
            target, port = ep
            if isinstance(port, str) or _is_power_rail_name(target):
                label = target.upper()
                if label in {"GND", "PGND"}:
                    gnd_endpoints.append(label)
                elif _is_power_rail_name(label):
                    rail_endpoints.append(label)
                continue

            bay_id = target
            pin_num = int(port)
            tile = board_state.seated_tiles.get(bay_id)
            if tile is None:
                errors.append(
                    ERCError(
                        "EMPTY_BAY_NET",
                        "ERROR",
                        f"Net '{net.name}' references empty bay '{bay_id}' pin P{pin_num}.",
                        bay_id=bay_id,
                        net_name=net.name,
                    )
                )
                continue
            pin_def = tile.pins.get(pin_num)
            if pin_def is None:
                errors.append(
                    ERCError(
                        "INVALID_PIN",
                        "ERROR",
                        f"Net '{net.name}' references missing pin P{pin_num} on '{tile.part_id}' in '{bay_id}'.",
                        bay_id=bay_id,
                        net_name=net.name,
                    )
                )
                continue

            max_pin_current_ma = max(max_pin_current_ma, pin_def.est_current_ma)

            # Check signal voltage against pin rating
            if net.max_voltage_v > pin_def.max_v + 1e-6 or net.min_voltage_v < pin_def.min_v - 1e-6:
                errors.append(
                    ERCError(
                        "PIN_OVERVOLTAGE",
                        "ERROR",
                        (
                            f"Net '{net.name}' swing [{net.min_voltage_v:.2f}V, {net.max_voltage_v:.2f}V] "
                            f"exceeds '{tile.part_id}' {bay_id}.P{pin_num} ({pin_def.name}) rating "
                            f"[{pin_def.min_v:.2f}V, {pin_def.max_v:.2f}V]."
                        ),
                        bay_id=bay_id,
                        net_name=net.name,
                    )
                )

            if pin_def.role == "PWR_POS":
                pwr_pos_pins += 1
            elif pin_def.role == "PWR_NEG":
                pwr_neg_pins += 1
            elif pin_def.role == "PWR_GND":
                pwr_gnd_pins += 1
            elif pin_def.role == "DIG_OUT":
                dig_out_pins.append((bay_id, pin_num))
            elif pin_def.role == "OPEN_DRAIN":
                open_drain_pins.append((bay_id, pin_num))
            elif pin_def.role in {"ANALOG_IN", "ANALOG_OUT", "ANALOG_IO"}:
                has_analog_or_passive = True

        # Rail-to-rail or rail-to-GND short check
        distinct_rails = set(rail_endpoints)
        if len(distinct_rails) > 1:
            errors.append(
                ERCError(
                    "RAIL_TO_RAIL_SHORT",
                    "ERROR",
                    f"Net '{net.name}' shorts distinct power rails together: {sorted(distinct_rails)}.",
                    net_name=net.name,
                )
            )
        if distinct_rails and gnd_endpoints:
            errors.append(
                ERCError(
                    "RAIL_TO_GND_SHORT",
                    "ERROR",
                    f"Net '{net.name}' shorts power rail(s) {sorted(distinct_rails)} directly to {gnd_endpoints[0]}!",
                    net_name=net.name,
                )
            )
        if pwr_pos_pins > 0 and (pwr_gnd_pins > 0 or gnd_endpoints):
            errors.append(
                ERCError(
                    "PIN_RAIL_GND_SHORT",
                    "ERROR",
                    f"Net '{net.name}' connects a PWR_POS tile pin to GND.",
                    net_name=net.name,
                )
            )
        if pwr_pos_pins > 0 and pwr_neg_pins > 0:
            errors.append(
                ERCError(
                    "POS_NEG_RAIL_SHORT",
                    "ERROR",
                    f"Net '{net.name}' shorts PWR_POS to PWR_NEG.",
                    net_name=net.name,
                )
            )

        # Digital multi-driver contention check
        if len(dig_out_pins) > 1:
            locs = ", ".join(f"{b}.P{p}" for b, p in dig_out_pins)
            errors.append(
                ERCError(
                    "DIG_MULTI_DRIVER",
                    "ERROR",
                    f"Digital push-pull contention on net '{net.name}': multiple DIG_OUT pins ({locs}).",
                    net_name=net.name,
                )
            )

        # Open-drain pin mixed with push-pull output
        if open_drain_pins and dig_out_pins:
            errors.append(
                ERCError(
                    "OD_PUSHPULL_CONFLICT",
                    "ERROR",
                    f"Net '{net.name}' mixes OPEN_DRAIN pins with push-pull DIG_OUT.",
                    net_name=net.name,
                )
            )

        # Check routed resource limits if routes are attached
        if board_state.routes is not None:
            matching = [r for r in board_state.routes if r.net_name == net.name]
            for route in matching:
                uses_ch446q = "CH446Q_PASS" in route.switches_used
                uses_fpga = "FPGA_IO_BUFFER" in route.switches_used

                if uses_ch446q:
                    if max_pin_current_ma > ch446q.i_max * 1000.0 + 1e-6:
                        errors.append(
                            ERCError(
                                "CROSSPOINT_OVERCURRENT",
                                "ERROR",
                                (
                                    f"Net '{net.name}' routed through CH446Q carries {max_pin_current_ma:.1f}mA "
                                    f"(exceeds 25mA CH446Q limit). Use Power Zone relay or rail clamp FET."
                                ),
                                net_name=net.name,
                            )
                        )
                    if net.max_voltage_v > ch446q.v_max + 1e-6 or net.min_voltage_v < ch446q.v_min - 1e-6:
                        errors.append(
                            ERCError(
                                "CROSSPOINT_OVERVOLTAGE",
                                "ERROR",
                                f"Net '{net.name}' voltage [{net.min_voltage_v}V, {net.max_voltage_v}V] exceeds CH446Q ±12V limit.",
                                net_name=net.name,
                            )
                        )

                if uses_fpga and open_drain_pins:
                    errors.append(
                        ERCError(
                            "OD_ON_FPGA_PUSHPULL",
                            "ERROR",
                            f"Open-drain net '{net.name}' routed through push-pull FPGA buffer instead of OD_BUS FET switch.",
                            net_name=net.name,
                        )
                    )

                if uses_fpga and has_analog_or_passive and not route.resource.startswith("BRIDGE"):
                    errors.append(
                        ERCError(
                            "ANALOG_ON_FPGA",
                            "ERROR",
                            f"Analog/passive pin on net '{net.name}' routed through digital FPGA buffer.",
                            net_name=net.name,
                        )
                    )

    # 3. Check for duplicate physical bus resource allocation across nets
    if board_state.routes is not None:
        used_resources: Dict[str, str] = {}
        for r in board_state.routes:
            if r.resource in {"FPGA_CROSSBAR", "RAIL_CLAMP"} or r.resource.startswith("RAIL_"):
                continue
            # Multiple nets cannot share the same ABUS, OD_BUS, or BRIDGE line
            for bus_id in r.buses_allocated:
                if bus_id in used_resources and used_resources[bus_id] != r.net_name:
                    errors.append(
                        ERCError(
                            "BUS_COLLISION",
                            "ERROR",
                            f"Bus '{bus_id}' allocated to both '{used_resources[bus_id]}' and '{r.net_name}'.",
                            net_name=r.net_name,
                        )
                    )
                used_resources[bus_id] = r.net_name

    return ERCReport(passed=len(errors) == 0, errors=errors, warnings=warnings)
