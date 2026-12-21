"""Deterministic Electrical Rule Checker (ERC) for the Virtual Bench."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Tuple, TYPE_CHECKING

from .router import ParsedEndpoint, parse_endpoint
from .spec import (
    ALL_CANONICAL_RAILS,
    BaySpec,
    CH446Q_CHIP_I_MAX,
    CH446Q_DESIGN_LIMIT_A,
    BoardSpec,
    GROUND_RAILS,
    LIVE_RAIL_BUSES,
    NEGATIVE_RAILS,
    POSITIVE_RAILS,
    SWITCH_MODELS,
    TileDef,
    ZONE_ALLOWED_RAILS,
    ZONE_VOLTAGE_LIMITS,
    normalize_rail_name,
    resolve_active_supply as _resolve_active_supply,
)

if TYPE_CHECKING:
    from .router import LogicalNet, RouteAllocation


_EPS = 1e-6
_ESD_MARGIN_V = 0.3
_BACKPOWER_THRESHOLD_V = 0.3
_DIGITAL_COMPAT_ROLES = frozenset({"DIG_IN", "DIG_OUT", "DIG_IO"})
_SOURCE_ROLES = frozenset({"DIG_OUT", "ANALOG_OUT", "PWR_POS", "PWR_NEG"})
_SINK_ROLES = frozenset({"DIG_IN", "ANALOG_IN", "CTRL_FB", "PWR_GND"})
_BIDIR_ROLES = frozenset({"DIG_IO", "OPEN_DRAIN", "ANALOG_IO", "PWR_HIGH_I"})


@dataclass
class ERCError:
    code: str
    severity: str  # "ERROR" or "WARNING"
    message: str
    bay_id: Optional[str] = None
    net_name: Optional[str] = None
    #: Finding-specific suggested fix (Studio shows it instead of the generic hint for the code).
    hint: Optional[str] = None
    #: Machine-readable fix options, e.g. the force/sense rule's ``{"kind": "force_sense", ...}``.
    fix: Optional[dict] = None

    def to_dict(self) -> dict:
        return dict(self.__dict__)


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


def _is_finite_number(val: object) -> bool:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return False
    return math.isfinite(float(val))


def _compute_kcl_current_ma(
    net_est_ma: float,
    sources_ma: List[float],
    sinks_ma: List[float],
    bidir_ma: List[float],
) -> float:
    """Estimate worst-case branch current via KCL source/sink summation."""
    if sources_ma:
        pin_ma = max(sum(sources_ma), sum(sinks_ma) + sum(bidir_ma))
    elif bidir_ma:
        max_b = max(bidir_ma)
        pin_ma = max(max_b, (sum(bidir_ma) - max_b) + sum(sinks_ma))
    else:
        pin_ma = sum(sinks_ma)
    return max(net_est_ma, pin_ma)


# ----------------------------------------------------------------------
# Force / sense separation (docs/research/similar-projects.md top lesson 1)
# ----------------------------------------------------------------------

#: Report a shared path only when it moves the node by at least this much ...
FORCE_SENSE_MIN_MV = 1.0
#: ... and (for a node away from 0 V) by at least this fraction of the node voltage.
FORCE_SENSE_MIN_FRAC = 0.001
#: Tile supply pins that act as a DC source on a net.
_DC_SOURCE_ROLES = frozenset({"PWR_POS", "PWR_NEG"})
#: Pins that read the node without drawing current (meters, ADC/comparator/op-amp inputs).
_METER_ROLES = frozenset({"ANALOG_IN", "CTRL_FB"})


def _is_passive_tile(tile: TileDef) -> bool:
    return tile.tile_type == "1U-Passive"


def check_force_sense(
    net: "LogicalNet",
    parsed_eps: List[ParsedEndpoint],
    route: "RouteAllocation",
    board_state: BoardState,
    current_ma: float,
    v_min: float,
    v_max: float,
) -> Optional[dict]:
    """Does a current-carrying (force) path share switch hops with a measurement or reference?

    The fabric is a star: every endpoint reaches the lane through its own crosspoint(s). A source
    that holds its voltage at its own terminal (a rail, the DMM/SMU, an AWG, a tile supply pin)
    pushes the net current through its own hops, so every other point on the net sits
    ``I x R`` away from it. That is harmless for a logic level, and wrong for

    * a reference leg: a passive (divider/filter) position fed from a DC source; its own hops
      carry the current too (the dual-fan INA reference, PR 80: 3.3 V through ~130 ohm read 1 % low),
    * a meter: a scope or an ADC/op-amp input reading a node that also feeds another load
      (PSoC AN58827: an IDAC and the ADC sharing ~78 ohm of switches gave a 35 degC error).

    AC sources (AWG) count only against meters: an AWG feeding a passive is a signal path the twin
    already simulates. Returns ``None`` or ``{"message", "hint", "fix"}``.
    """
    if not route.branches or route.resource.startswith("FPGA"):
        return None
    tiles = board_state.seated_tiles
    r_of = {b.endpoint: b for b in route.branches}

    forces: List[Tuple[str, str, bool]] = []  # (node, label, dc)
    meters: List[Tuple[str, str]] = []
    others: List[str] = []  # loads that are neither a source, a meter nor a passive leg
    ground_force = False
    legs: List[Tuple[str, str, Optional[str]]] = []  # (node, label, bay)
    force_tiles: Set[str] = set()
    for pe in parsed_eps:
        node = pe.node_id
        if pe.kind == "RAIL" and pe.rail_name:
            forces.append((node, f"rail {pe.rail_name}", True))
            ground_force = ground_force or pe.rail_name in GROUND_RAILS
        elif pe.kind == "INST" and pe.inst_name:
            if pe.inst_name == "DMM_SMU":
                forces.append((node, "DMM/SMU", True))
            elif pe.inst_name.startswith("AWG"):
                forces.append((node, pe.inst_name, False))
            elif pe.inst_name.startswith("SCOPE"):
                meters.append((node, pe.inst_name))
        elif pe.kind == "RC_BANK":
            legs.append((node, f"RC bank {node}", None))
        elif pe.kind == "BAY_PIN" and pe.bay_id and pe.pin_num is not None:
            tile = tiles.get(pe.bay_id)
            pdef = tile.pins.get(pe.pin_num) if tile else None
            if tile is None or pdef is None:
                continue
            label = f"{pe.bay_id}.P{pe.pin_num} ({tile.part_id} {pdef.name})"
            if pdef.role in _DC_SOURCE_ROLES:
                forces.append((node, label, True))
                force_tiles.add(pe.bay_id)
            elif _is_passive_tile(tile):
                legs.append((node, label, pe.bay_id))
            elif pdef.role in _METER_ROLES:
                meters.append((node, label))
            else:
                others.append(node)
    forces = [f for f in forces if f[0] in r_of]
    if not forces:
        return None
    dc = any(f[2] for f in forces)
    meters = [m for m in meters if m[0] in r_of and m[0].split(".")[0] not in force_tiles]
    legs = [l for l in legs if l[0] in r_of]
    pin_meters = [m for m in meters if not m[0].startswith("SCOPE")]
    if pin_meters and legs:
        # A passive leg next to an op-amp/ADC input is a loop or filter node (e.g. a TIA virtual
        # ground fed by the SMU as a current source): the loop sets that node, and series R inside
        # a loop is the loop-local rule's business (ADR-003), not force/sense.
        return None
    if meters:
        # a meter reads the lane, so it sees the source's drop whenever something draws current
        loads = [o for o in others if o in r_of] + [l[0] for l in legs]
        if not loads:
            return None  # only meters besides the source: no current through the shared hop
        legs = []
    elif not dc or not legs:
        return None

    # The source with the lowest-R path is the one that sets the node.
    f_node, f_label, f_dc = min(forces, key=lambda f: r_of[f[0]].r_ohm)
    r_force = r_of[f_node].r_ohm
    r_leg = max((r_of[l[0]].r_ohm for l in legs), default=0.0)
    r_shared = r_force + r_leg
    err_mv = current_ma * r_shared
    v_ref = 0.0 if ground_force else (v_max if abs(v_max) >= abs(v_min) else v_min)
    frac = err_mv / 1000.0 / abs(v_ref) if abs(v_ref) > 0.05 else None
    if err_mv < FORCE_SENSE_MIN_MV or (frac is not None and frac < FORCE_SENSE_MIN_FRAC):
        return None

    paths = r_of[f_node].paths
    taps = [l[1] for l in legs] + [m[1] for m in meters]
    what = "reference leg" if legs else "measurement"
    pct = f" ({frac * 100:.2f} % of {v_ref:g} V)" if frac is not None else ""
    msg = (
        f"Net '{net.name}': force and sense share switch hops. {f_label} drives an estimated {current_ma:g} mA through "
        f"{r_shared:.0f} ohm of crosspoints{' (' + str(paths) + ' parallel paths)' if paths > 1 else ''} that "
        f"the {what} {', '.join(taps)} also sits behind, so it sees about {err_mv:.1f} mV{pct} of drop."
    )

    options: List[dict] = []
    zone_pad = None
    leg_bays = sorted({l[2] for l in legs if l[2]})
    if legs and f_dc and ground_force:
        zone_pad = "GND"
        where = f"{'/'.join(leg_bays)}'s GND pad" if leg_bays else "an analog bay's GND pad"
        options.append({
            "id": "gnd_pad",
            "label": "Return the legs on a bay GND pad",
            "detail": (f"Move the grounded parts onto a passive tile whose positions return on {where} (PT-G4, or a "
                       "PT-S4 GND jumper) instead of the RC bank or a matrix ground, so the return current never "
                       "crosses the matrix."),
            "error_mv_after": 0.0,
        })
    elif legs and f_dc and leg_bays and all(board_state.spec.bays[b].zone == "ANALOG" for b in leg_bays):
        if True:
            lo, hi = ZONE_VOLTAGE_LIMITS["ANALOG"]
            if lo <= v_ref <= hi:
                zone_pad = "VPOS" if v_ref > 0 else "VNEG"
                options.append({
                    "id": "rail_pad",
                    "label": f"Feed it from the bay {zone_pad} pad",
                    "detail": (f"Set {'/'.join(leg_bays)} {zone_pad} to {v_ref:g} V and jumper the divider's top "
                               f"resistor to that pad (PT-S4 rail jumper, as the placer does since PR 80). The "
                               "feed current then never crosses the matrix."),
                    "error_mv_after": 0.0,
                })
    if any(r_of[l[0]].r_ohm > 1.0 for l in legs) or r_force > 1.0:
        want = 3 if paths < 3 else None
        if want:
            r_one_f = r_of[f_node].r_single_ohm or r_force
            r_one_l = max((r_of[l[0]].r_single_ohm or r_of[l[0]].r_ohm for l in legs), default=0.0)
            after = current_ma * (r_one_f + r_one_l) / want
            options.append({
                "id": "stack",
                "label": f"Stack {net.name} on {want} parallel paths",
                "detail": (f"Close {want - paths} more crosspoint(s) per pin on spare lanes: about "
                           f"{after:.1f} mV instead of {err_mv:.1f} mV, if the fabric has {want - 1} spare lanes."),
                "error_mv_after": round(after, 3),
                "action": {"id": "stack_net", "arg": net.name, "paths": want},
            })
    if f_dc and not ground_force and (f_node == "DMM_SMU" or f_node in board_state.spec.power_rails):
        options.append({
            "id": "kelvin",
            "label": "Sense at the load (Kelvin pair)",
            "detail": ("Run the source's sense lead to the load pad on its own lane so the drop is regulated out. "
                       "Rev-1 instrument taps are force-only; Kelvin taps are a hardware item for #13."),
            "error_mv_after": 0.0,
            "hardware": True,
        })
    if meters and not legs:
        options.append({
            "id": "move_meter",
            "label": "Measure where it matters",
            "detail": ("Put the meter on the load's own pin (a separate net through a buffer, or the bay's "
                       "telemetry) instead of the shared lane, or stack the source path to shrink the drop."),
            "error_mv_after": None,
        })

    best = next((o for o in options if not o.get("hardware")), options[0] if options else None)
    hint = best["detail"] if best else "Give the current and the measurement separate paths that meet only at the pad."
    return {
        "message": msg,
        "hint": hint,
        "fix": {
            "kind": "force_sense",
            "force": f_label,
            "taps": taps,
            "current_ma": round(current_ma, 4),
            "shared_r_ohm": round(r_shared, 3),
            "error_mv": round(err_mv, 3),
            "error_pct": None if frac is None else round(frac * 100, 4),
            "paths": paths,
            "pad": zone_pad,
            "options": options,
        },
    }


def _bank_node(endpoint: str) -> str:
    """Route endpoint (``A1.P3``, ``AWG1``, ``SCOPE_CH1.IN``) -> the node id the CH446Q bank map uses."""
    if "." in endpoint and not endpoint.split(".", 1)[1].startswith("P"):
        return endpoint.split(".", 1)[0]
    return endpoint


def run_erc(board_state: BoardState) -> ERCReport:
    """Run deterministic safety & electrical checks before energizing hardware."""
    errors: List[ERCError] = []
    warnings: List[ERCError] = []
    seen_faults: Set[Tuple[str, str, Optional[str], Optional[str], str]] = set()

    def add_error(
        code: str,
        message: str,
        bay_id: Optional[str] = None,
        net_name: Optional[str] = None,
        dedup_key: str = "",
    ) -> None:
        key = ("ERROR", code, bay_id, net_name, dedup_key)
        if key not in seen_faults:
            seen_faults.add(key)
            errors.append(ERCError(code, "ERROR", message, bay_id=bay_id, net_name=net_name))

    def add_warning(
        code: str,
        message: str,
        bay_id: Optional[str] = None,
        net_name: Optional[str] = None,
        dedup_key: str = "",
        hint: Optional[str] = None,
        fix: Optional[dict] = None,
    ) -> None:
        key = ("WARNING", code, bay_id, net_name, dedup_key)
        if key not in seen_faults:
            seen_faults.add(key)
            warnings.append(ERCError(code, "WARNING", message, bay_id=bay_id, net_name=net_name, hint=hint, fix=fix))

    spec = board_state.spec
    #: CH446Q IC bank -> [(net, endpoint, mA)] for the per-chip total (SIM-02)
    chip_load: Dict[str, List[Tuple[str, str, float]]] = {}

    # ------------------------------------------------------------------
    # 1. Bay-level tile zone checks & ALL bay_rails checks (seated + empty)
    # ------------------------------------------------------------------
    for bay_id, tile in board_state.seated_tiles.items():
        if bay_id not in spec.bays:
            add_error(
                "UNKNOWN_BAY",
                f"Bay '{bay_id}' does not exist in BoardSpec.",
                bay_id=bay_id,
            )
            continue
        bay = spec.bays[bay_id]

        if tile.preferred_zone == "POWER" and bay.zone != "POWER":
            add_error(
                "WRONG_ZONE_POWER",
                f"High-power tile '{tile.part_id}' placed in {bay.zone} bay '{bay_id}'; requires POWER bay.",
                bay_id=bay_id,
            )
        elif tile.preferred_zone != bay.zone:
            add_warning(
                "SUBOPTIMAL_ZONE",
                f"Tile '{tile.part_id}' (preferred {tile.preferred_zone}) seated in {bay.zone} bay '{bay_id}'.",
                bay_id=bay_id,
            )

        # Power bays wire some pins straight to power ground (P3): seating the tile makes the connection.
        for pin_num in spec.power_matrix.ground_pins if bay.zone == "POWER" else ():
            pin_def = tile.pins.get(pin_num)
            if pin_def is not None and pin_def.role not in ("PWR_GND", "NC"):
                add_error(
                    "GROUND_TIED_PIN",
                    f"'{tile.part_id}' has {pin_def.name} ({pin_def.role}) on P{pin_num} of '{bay_id}', which the "
                    "board wires to power ground with no switch.",
                    bay_id=bay_id,
                    dedup_key=f"P{pin_num}",
                )

    normalized_bay_rails: Dict[str, Dict[str, float]] = {}

    for bay_id, raw_rails in board_state.bay_rails.items():
        if bay_id not in spec.bays:
            add_error(
                "UNKNOWN_BAY",
                f"Bay '{bay_id}' in bay_rails does not exist in BoardSpec.",
                bay_id=bay_id,
            )
            continue

        bay = spec.bays[bay_id]
        tile = board_state.seated_tiles.get(bay_id)
        allowed_rails = ZONE_ALLOWED_RAILS[bay.zone]
        zone_v_min, zone_v_max = ZONE_VOLTAGE_LIMITS[bay.zone]
        norm_rails: Dict[str, float] = {}

        for raw_rail_name, raw_v in raw_rails.items():
            if not _is_finite_number(raw_v):
                add_error(
                    "NON_FINITE_VALUE",
                    f"Bay '{bay_id}' rail '{raw_rail_name}' has non-finite voltage '{raw_v}'.",
                    bay_id=bay_id,
                    dedup_key=str(raw_rail_name),
                )
                continue

            voltage = float(raw_v)
            norm_rail = normalize_rail_name(str(raw_rail_name), zone=bay.zone)

            if norm_rail not in ALL_CANONICAL_RAILS:
                add_error(
                    "UNKNOWN_RAIL",
                    f"Bay '{bay_id}' specifies unrecognized rail '{raw_rail_name}'.",
                    bay_id=bay_id,
                    dedup_key=str(raw_rail_name).strip().upper(),
                )
                continue

            if norm_rail not in allowed_rails:
                add_error(
                    "INVALID_ZONE_RAIL",
                    (
                        f"Bay '{bay_id}' ({bay.zone} zone) does not support rail '{norm_rail}' "
                        f"(allowed: {list(allowed_rails)})."
                    ),
                    bay_id=bay_id,
                    dedup_key=norm_rail,
                )
                continue

            # Record worst-case voltage if caller provided both an alias and canonical key
            if norm_rail in norm_rails:
                if norm_rail in NEGATIVE_RAILS:
                    norm_rails[norm_rail] = min(norm_rails[norm_rail], voltage)
                else:
                    norm_rails[norm_rail] = max(norm_rails[norm_rail], voltage)
            else:
                norm_rails[norm_rail] = voltage

            # Ground rails must be ~0V
            if norm_rail in GROUND_RAILS:
                if abs(voltage) > 0.05:
                    add_error(
                        "NONZERO_GND",
                        f"Bay '{bay_id}' ground rail '{raw_rail_name}' set to {voltage:.2f}V (must be 0V).",
                        bay_id=bay_id,
                        dedup_key=norm_rail,
                    )
                continue

            # Rail polarity checks
            if norm_rail in POSITIVE_RAILS and voltage < -_EPS:
                add_error(
                    "RAIL_POLARITY_ERROR",
                    f"Bay '{bay_id}' positive rail '{norm_rail}' set to negative voltage {voltage:.2f}V.",
                    bay_id=bay_id,
                    dedup_key=norm_rail,
                )
            elif norm_rail in NEGATIVE_RAILS and voltage > _EPS:
                add_error(
                    "RAIL_POLARITY_ERROR",
                    f"Bay '{bay_id}' negative rail '{norm_rail}' set to positive voltage {voltage:.2f}V.",
                    bay_id=bay_id,
                    dedup_key=norm_rail,
                )

            # Zone power-pad voltage limits (applies to BOTH seated and empty bays!).
            # Analog VPOS/VNEG pads are rated to +/-15 V (ADR-001 Rev-1.1); the +/-6 V CH446Q
            # signal limit is enforced per routed net in step 2h, not on the supply pads.
            if voltage > zone_v_max + _EPS or voltage < zone_v_min - _EPS:
                add_error(
                    "ZONE_VOLTAGE_LIMIT",
                    (
                        f"Bay '{bay_id}' ({bay.zone} zone) rail {norm_rail}={voltage:.2f}V "
                        f"exceeds zone limit [{zone_v_min:.1f}V, {zone_v_max:.1f}V]."
                    ),
                    bay_id=bay_id,
                    dedup_key=norm_rail,
                )

            # Tile-specific rail checks (when a tile is seated in this bay)
            if tile is not None:
                if norm_rail in POSITIVE_RAILS:
                    if voltage > tile.v_supply_max + _EPS:
                        add_error(
                            "OVERVOLTAGE_RAIL",
                            (
                                f"Bay '{bay_id}' rail {norm_rail}={voltage:.2f}V exceeds seated tile "
                                f"'{tile.part_id}' max supply {tile.v_supply_max:.2f}V!"
                            ),
                            bay_id=bay_id,
                            dedup_key=norm_rail,
                        )
                    if norm_rail in {"VDD_DIG", "VIN_PWR", "VOUT_PWR"}:
                        if 0.0 < voltage < tile.v_supply_min - _EPS:
                            add_warning(
                                "UNDERVOLTAGE_RAIL",
                                (
                                    f"Bay '{bay_id}' rail {norm_rail}={voltage:.2f}V is below '{tile.part_id}' "
                                    f"recommended min {tile.v_supply_min:.2f}V."
                                ),
                                bay_id=bay_id,
                                dedup_key=norm_rail,
                            )
                elif norm_rail == "VNEG":
                    if not tile.supports_negative_rail and voltage < -0.3 - _EPS:
                        add_error(
                            "NEGATIVE_RAIL_UNSUPPORTED",
                            (
                                f"Bay '{bay_id}' sets VNEG={voltage:.2f}V on single-supply/passive tile "
                                f"'{tile.part_id}' (does not support negative supply)."
                            ),
                            bay_id=bay_id,
                            dedup_key="VNEG",
                        )

        normalized_bay_rails[bay_id] = norm_rails

        # Post-rail dual-supply span & VPOS undervoltage checks for seated tiles
        if tile is not None and ("VPOS" in norm_rails or "VNEG" in norm_rails):
            vpos = norm_rails.get("VPOS", 0.0)
            vneg = norm_rails.get("VNEG", 0.0)
            has_neg = "VNEG" in norm_rails and vneg < -_EPS

            if has_neg:
                span = vpos - vneg
                if span > tile.v_supply_max + _EPS:
                    add_error(
                        "SUPPLY_SPAN_EXCEEDED",
                        (
                            f"Bay '{bay_id}' dual-supply span VPOS-VNEG = {vpos:.2f}V - ({vneg:.2f}V) "
                            f"= {span:.2f}V exceeds '{tile.part_id}' max supply {tile.v_supply_max:.2f}V."
                        ),
                        bay_id=bay_id,
                        dedup_key="SUPPLY_SPAN",
                    )

            if "VPOS" in norm_rails and vpos > _EPS:
                eff_span = (vpos - vneg) if (has_neg and tile.supports_negative_rail) else vpos
                if eff_span < tile.v_supply_min - _EPS:
                    add_warning(
                        "UNDERVOLTAGE_RAIL",
                        (
                            f"Bay '{bay_id}' supply span {eff_span:.2f}V (VPOS={vpos:.2f}V, VNEG={vneg:.2f}V) "
                            f"is below '{tile.part_id}' recommended min {tile.v_supply_min:.2f}V."
                        ),
                        bay_id=bay_id,
                        dedup_key="VPOS",
                    )

    # Precompute active supply state for every seated bay
    bay_supply_state: Dict[str, Tuple[bool, Optional[float], Optional[float]]] = {}
    for bay_id, tile in board_state.seated_tiles.items():
        if bay_id in spec.bays:
            bay_supply_state[bay_id] = _resolve_active_supply(
                spec.bays[bay_id],
                tile,
                normalized_bay_rails.get(bay_id, {}),
            )

    # ------------------------------------------------------------------
    # 2. Net-level, pin-level, ESD/back-power, contention & switch checks
    # ------------------------------------------------------------------
    routes_by_net: Dict[str, List["RouteAllocation"]] = {}
    if board_state.routes is not None:
        for r in board_state.routes:
            routes_by_net.setdefault(r.net_name, []).append(r)

    for net in board_state.nets:
        # 2a. Finite & range checks on LogicalNet metadata
        if (
            not _is_finite_number(net.min_voltage_v)
            or not _is_finite_number(net.max_voltage_v)
            or not _is_finite_number(net.est_current_ma)
        ):
            add_error(
                "NON_FINITE_VALUE",
                (
                    f"Net '{net.name}' contains non-finite electrical parameters "
                    f"(min_v={net.min_voltage_v}, max_v={net.max_voltage_v}, est_i={net.est_current_ma})."
                ),
                net_name=net.name,
                dedup_key="NET_PARAMS",
            )
            continue

        net_min_v = float(net.min_voltage_v)
        net_max_v = float(net.max_voltage_v)
        net_est_ma = float(net.est_current_ma)

        if net_min_v > net_max_v + _EPS:
            add_error(
                "INVALID_VOLTAGE_RANGE",
                f"Net '{net.name}' has min_voltage_v ({net_min_v:.2f}V) > max_voltage_v ({net_max_v:.2f}V).",
                net_name=net.name,
                dedup_key="VOLTAGE_RANGE",
            )
            net_min_v, net_max_v = net_max_v, net_min_v

        if net_est_ma < -_EPS:
            add_error(
                "INVALID_CURRENT",
                f"Net '{net.name}' has negative est_current_ma ({net_est_ma:.2f}mA).",
                net_name=net.name,
                dedup_key="CURRENT",
            )
            net_est_ma = abs(net_est_ma)

        # 2b. Parse & deduplicate all endpoints using router.parse_endpoint()
        seen_node_ids: Set[str] = set()
        parsed_eps: List[ParsedEndpoint] = []
        for ep in net.endpoints:
            pe = parse_endpoint(ep, spec)
            if pe.kind == "UNKNOWN":
                add_error(
                    "UNKNOWN_ENDPOINT",
                    f"Net '{net.name}' references unknown or malformed endpoint {ep!r}.",
                    net_name=net.name,
                    dedup_key=pe.node_id,
                )
                continue
            if pe.node_id in seen_node_ids:
                continue
            seen_node_ids.add(pe.node_id)
            parsed_eps.append(pe)

        # 2c. Resolve pins, rails, instruments, and collect KCL currents & driver lists
        rail_endpoints: List[str] = []
        gnd_endpoints: List[str] = []
        awg_endpoints: List[str] = []
        bay_pins: List[Tuple[ParsedEndpoint, BaySpec, TileDef, object]] = []
        net_bay_ids: Set[str] = set()

        pwr_pos_pins = 0
        pwr_neg_pins = 0
        pwr_gnd_pins = 0
        dig_out_pins: List[Tuple[str, int]] = []
        analog_out_pins: List[Tuple[str, int]] = []
        strict_open_drain_pins: List[Tuple[str, int]] = []
        strict_analog_pins: List[Tuple[str, int]] = []

        sources_ma: List[float] = []
        sinks_ma: List[float] = []
        bidir_ma: List[float] = []

        for pe in parsed_eps:
            if pe.kind == "RAIL" and pe.rail_name:
                if pe.rail_name in GROUND_RAILS:
                    gnd_endpoints.append(pe.rail_name)
                else:
                    rail_endpoints.append(pe.rail_name)
                continue

            if pe.kind == "INST" and pe.inst_name:
                if pe.inst_name.startswith("AWG"):
                    awg_endpoints.append(pe.inst_name)
                continue

            if pe.kind != "BAY_PIN" or pe.bay_id is None or pe.pin_num is None:
                continue

            bay_id = pe.bay_id
            pin_num = pe.pin_num
            bay = spec.bays[bay_id]
            net_bay_ids.add(bay_id)

            tile = board_state.seated_tiles.get(bay_id)
            if tile is None:
                add_error(
                    "EMPTY_BAY_NET",
                    f"Net '{net.name}' references empty bay '{bay_id}' pin P{pin_num}.",
                    bay_id=bay_id,
                    net_name=net.name,
                    dedup_key=f"{bay_id}.P{pin_num}",
                )
                continue

            pin_def = tile.pins.get(pin_num)
            if pin_def is None:
                add_error(
                    "INVALID_PIN",
                    f"Net '{net.name}' references missing pin P{pin_num} on '{tile.part_id}' in '{bay_id}'.",
                    bay_id=bay_id,
                    net_name=net.name,
                    dedup_key=f"{bay_id}.P{pin_num}",
                )
                continue

            bay_pins.append((pe, bay, tile, pin_def))

            role = pin_def.role
            eff_roles = set(pin_def.effective_roles())

            if role in _SOURCE_ROLES:
                sources_ma.append(pin_def.est_current_ma)
            elif role in _SINK_ROLES:
                sinks_ma.append(pin_def.est_current_ma)
            elif role in _BIDIR_ROLES:
                bidir_ma.append(pin_def.est_current_ma)

            if role == "PWR_POS":
                pwr_pos_pins += 1
            elif role == "PWR_NEG":
                pwr_neg_pins += 1
            elif role == "PWR_GND":
                pwr_gnd_pins += 1
            elif role == "DIG_OUT":
                dig_out_pins.append((bay_id, pin_num))
            elif role == "OPEN_DRAIN":
                if not (eff_roles & _DIGITAL_COMPAT_ROLES):
                    strict_open_drain_pins.append((bay_id, pin_num))
            elif role == "ANALOG_OUT":
                analog_out_pins.append((bay_id, pin_num))
                if not (eff_roles & _DIGITAL_COMPAT_ROLES):
                    strict_analog_pins.append((bay_id, pin_num))
            elif role in {"ANALOG_IN", "ANALOG_IO"}:
                if not (eff_roles & _DIGITAL_COMPAT_ROLES):
                    strict_analog_pins.append((bay_id, pin_num))

        eff_current_ma = _compute_kcl_current_ma(net_est_ma, sources_ma, sinks_ma, bidir_ma)

        # 2d. Derive effective net voltage envelope [eff_min_v, eff_max_v]
        #     from caller bounds, connected rail voltages, and active driving pin supplies.
        eff_min_v = net_min_v
        eff_max_v = net_max_v

        for rname in gnd_endpoints:
            eff_min_v = min(eff_min_v, 0.0)
            eff_max_v = max(eff_max_v, 0.0)
            for bid in net_bay_ids:
                if rname in normalized_bay_rails.get(bid, {}):
                    rv = normalized_bay_rails[bid][rname]
                    eff_min_v = min(eff_min_v, rv)
                    eff_max_v = max(eff_max_v, rv)

        for rname in rail_endpoints:
            rail_voltages: List[float] = [
                normalized_bay_rails[bid][rname]
                for bid in net_bay_ids
                if rname in normalized_bay_rails.get(bid, {})
            ]
            if not rail_voltages:
                rail_voltages = [
                    rdict[rname]
                    for rdict in normalized_bay_rails.values()
                    if rname in rdict
                ]
            for rv in rail_voltages:
                eff_min_v = min(eff_min_v, rv)
                eff_max_v = max(eff_max_v, rv)

        for pe, bay, tile, pin_def in bay_pins:
            is_powered, active_vdd, active_vss = bay_supply_state.get(bay.bay_id, (False, None, None))
            if not is_powered or active_vdd is None:
                continue
            vss_val = active_vss if active_vss is not None else 0.0
            role = pin_def.role
            if role in {"DIG_OUT", "ANALOG_OUT", "OPEN_DRAIN", "PWR_POS"}:
                eff_max_v = max(eff_max_v, active_vdd)
                eff_min_v = min(eff_min_v, vss_val)
            elif role == "PWR_NEG":
                eff_min_v = min(eff_min_v, vss_val)
            elif role == "PWR_HIGH_I" and tile.v_supply_min > 0.0:
                eff_max_v = max(eff_max_v, active_vdd)
                eff_min_v = min(eff_min_v, vss_val)

        # 2e. Pin-level static rating, back-powering, and active ESD clamp checks
        for pe, bay, tile, pin_def in bay_pins:
            bay_id = bay.bay_id
            pin_num = pin_def.pin_num

            if eff_max_v > pin_def.max_v + _EPS or eff_min_v < pin_def.min_v - _EPS:
                add_error(
                    "PIN_OVERVOLTAGE",
                    (
                        f"Net '{net.name}' effective swing [{eff_min_v:.2f}V, {eff_max_v:.2f}V] "
                        f"exceeds '{tile.part_id}' {bay_id}.P{pin_num} ({pin_def.name}) rating "
                        f"[{pin_def.min_v:.2f}V, {pin_def.max_v:.2f}V]."
                    ),
                    bay_id=bay_id,
                    net_name=net.name,
                    dedup_key=f"{bay_id}.P{pin_num}",
                )

            if tile.v_supply_min > 0.0 and pin_def.role not in {"PWR_POS", "PWR_NEG", "PWR_GND", "NC"}:
                is_powered, active_vdd, active_vss = bay_supply_state.get(bay_id, (False, None, None))
                if not is_powered:
                    if eff_max_v > _BACKPOWER_THRESHOLD_V + _EPS or eff_min_v < -_BACKPOWER_THRESHOLD_V - _EPS:
                        add_error(
                            "BACKPOWER_UNPOWERED_TILE",
                            (
                                f"Net '{net.name}' ([{eff_min_v:.2f}V, {eff_max_v:.2f}V]) back-powers "
                                f"unpowered active tile '{tile.part_id}' in bay '{bay_id}' via P{pin_num} "
                                f"({pin_def.name}). Energize bay supply rail before driving signal pins."
                            ),
                            bay_id=bay_id,
                            net_name=net.name,
                            dedup_key=bay_id,
                        )
                elif active_vdd is not None and not pin_def.overvoltage_tolerant:
                    esd_max = active_vdd + _ESD_MARGIN_V
                    esd_min = (active_vss if active_vss is not None else 0.0) - _ESD_MARGIN_V
                    if eff_max_v > esd_max + _EPS or eff_min_v < esd_min - _EPS:
                        add_error(
                            "PIN_ESD_OVERVOLTAGE",
                            (
                                f"Net '{net.name}' swing [{eff_min_v:.2f}V, {eff_max_v:.2f}V] exceeds "
                                f"active ESD clamp rating [{esd_min:.2f}V, {esd_max:.2f}V] of '{tile.part_id}' "
                                f"{bay_id}.P{pin_num} ({pin_def.name}) at VDD={active_vdd:.2f}V."
                            ),
                            bay_id=bay_id,
                            net_name=net.name,
                            dedup_key=f"{bay_id}.P{pin_num}",
                        )

        # 2f. Rail-to-rail, rail-to-GND, and power-pin short checks
        distinct_rails = set(rail_endpoints)
        has_pos_rail = bool(distinct_rails & POSITIVE_RAILS)
        has_neg_rail = bool(distinct_rails & NEGATIVE_RAILS)

        if len(distinct_rails) > 1:
            add_error(
                "RAIL_TO_RAIL_SHORT",
                f"Net '{net.name}' shorts distinct power rails together: {sorted(distinct_rails)}.",
                net_name=net.name,
                dedup_key="RAIL_TO_RAIL",
            )
        if distinct_rails and gnd_endpoints:
            add_error(
                "RAIL_TO_GND_SHORT",
                f"Net '{net.name}' shorts power rail(s) {sorted(distinct_rails)} directly to {gnd_endpoints[0]}!",
                net_name=net.name,
                dedup_key="RAIL_TO_GND",
            )
        if (pwr_pos_pins > 0 and (pwr_gnd_pins > 0 or bool(gnd_endpoints))) or (
            has_pos_rail and pwr_gnd_pins > 0
        ):
            add_error(
                "PIN_RAIL_GND_SHORT",
                f"Net '{net.name}' connects a positive power rail/pin to GND.",
                net_name=net.name,
                dedup_key="PIN_RAIL_GND",
            )
        if (pwr_neg_pins > 0 and (pwr_gnd_pins > 0 or bool(gnd_endpoints))) or (
            has_neg_rail and pwr_gnd_pins > 0
        ):
            add_error(
                "NEG_RAIL_GND_SHORT",
                f"Net '{net.name}' shorts PWR_NEG/VNEG to GND.",
                net_name=net.name,
                dedup_key="NEG_RAIL_GND",
            )
        if (
            (pwr_pos_pins > 0 and pwr_neg_pins > 0)
            or (pwr_pos_pins > 0 and has_neg_rail)
            or (pwr_neg_pins > 0 and has_pos_rail)
        ):
            add_error(
                "POS_NEG_RAIL_SHORT",
                f"Net '{net.name}' shorts PWR_POS to PWR_NEG.",
                net_name=net.name,
                dedup_key="POS_NEG",
            )

        # 2g. Multi-driver contention & Open-Drain conflict checks
        if len(dig_out_pins) > 1:
            locs = ", ".join(f"{b}.P{p}" for b, p in dig_out_pins)
            add_error(
                "DIG_MULTI_DRIVER",
                f"Digital push-pull contention on net '{net.name}': multiple DIG_OUT pins ({locs}).",
                net_name=net.name,
                dedup_key="DIG_MULTI",
            )

        if strict_open_drain_pins and dig_out_pins:
            add_error(
                "OD_PUSHPULL_CONFLICT",
                f"Net '{net.name}' mixes strict OPEN_DRAIN pins with push-pull DIG_OUT.",
                net_name=net.name,
                dedup_key="OD_PP",
            )

        analog_drivers: List[str] = [f"{b}.P{p}" for b, p in analog_out_pins] + list(awg_endpoints)
        if len(analog_drivers) > 1:
            add_error(
                "ANALOG_MULTI_DRIVER",
                f"Analog driver contention on net '{net.name}': multiple low-Z analog drivers ({', '.join(analog_drivers)}).",
                net_name=net.name,
                dedup_key="ANALOG_MULTI",
            )

        # 2h. Routed resource & ALL-switch rating checks
        if board_state.routes is not None:
            matching = routes_by_net.get(net.name, [])
            if not matching:
                add_error(
                    "UNROUTED_NET",
                    f"Net '{net.name}' has no route allocation in board_state.routes.",
                    net_name=net.name,
                    dedup_key="UNROUTED",
                )
            for route in matching:
                switches_to_check: List[str] = list(route.switches_used)
                for branch in getattr(route, "branches", ()):
                    for sw in branch.switches:
                        if sw not in switches_to_check:
                            switches_to_check.append(sw)

                # A bus tied to a live rail with no switch: any net without that rail is shorted to it.
                rails_on_net = {pe.rail_name for pe in parsed_eps if pe.kind == "RAIL"}
                for bus_id in route.buses_allocated:
                    live_rail = LIVE_RAIL_BUSES.get(bus_id)
                    if live_rail is None or live_rail in rails_on_net:
                        continue
                    if live_rail == "PGND" and bay_pins and all(d.role == "PWR_GND" for _, _, _, d in bay_pins):
                        continue  # ground pins only: the plane is where they belong
                    what = "power ground" if live_rail == "PGND" else "the input supply (VIN_PWR)"
                    add_error(
                        "LIVE_RAIL_SHORT",
                        f"Net '{net.name}' is routed on '{bus_id}', which is wired straight to {live_rail}: the net "
                        f"would be shorted to {what}.",
                        net_name=net.name,
                        dedup_key=bus_id,
                    )

                bound_ma = getattr(net, "current_bound_ma", None)
                for br in getattr(route, "branches", ()):
                    if "CH446Q_PASS" in br.switches:
                        bank = spec.ch446q_port_bank_id(_bank_node(br.endpoint))
                        if bank:
                            chip_load.setdefault(bank, []).append((net.name, br.endpoint, eff_current_ma))
                for sw_name in switches_to_check:
                    sw_model = SWITCH_MODELS.get(sw_name)
                    if sw_model is None:
                        continue
                    sw_i_max_ma = sw_model.i_max * 1000.0
                    # ``eff_current_ma`` includes what the tile pins are able to carry, which is a rating, not a
                    # load. A switch with a peak rating is held to it for that, and to the continuous rating for
                    # what the net says it carries.
                    load_ma = eff_current_ma
                    if sw_model.i_peak > sw_model.i_max and net_est_ma <= sw_i_max_ma + _EPS:
                        sw_i_max_ma = sw_model.i_peak * 1000.0
                    if sw_name == "POWER_SENSE":
                        # carries only what its own pin draws, not the net's load
                        on_sense = {br.endpoint for br in route.branches if sw_name in br.switches}
                        load_ma = max((d.est_current_ma for pe, _, _, d in bay_pins if pe.node_id in on_sense), default=0.0)
                    if (sw_name != "POWER_SENSE" and bound_ma is not None and bound_ma > sw_i_max_ma + _EPS
                            and load_ma <= sw_i_max_ma + _EPS):
                        why = getattr(net, "current_bound_why", "") or "the design's own parts"
                        msg = (f"Net '{net.name}' can carry up to {bound_ma:.0f} mA ({why}) through '{sw_name}', "
                               f"rated {sw_i_max_ma:.0f} mA.")
                        if bound_ma > 10.0 * sw_i_max_ma:
                            add_error("SWITCH_OVERCURRENT_RISK", msg + " This is a power load: put it on a Power Zone "
                                      "relay path or a project tile, not the signal fabric.", net_name=net.name,
                                      dedup_key=sw_name)
                        else:
                            add_warning("SWITCH_CURRENT_UNVERIFIED", msg + " Run Evaluate to check the simulated "
                                        "current, or use a larger resistor.", net_name=net.name, dedup_key=sw_name,
                                        hint="Evaluate the design: the board run reports each switch's peak current.")
                    # Derating warning on what the net declares (or what its parts can draw), not on the
                    # KCL sum of tile pin maxima, which is a capability, not a load.
                    declared_ma = max(net_est_ma, bound_ma or 0.0)
                    if (sw_name == "CH446Q_PASS" and CH446Q_DESIGN_LIMIT_A * 1000.0 + _EPS < declared_ma
                            <= sw_i_max_ma + _EPS):
                        add_warning(
                            "CROSSPOINT_DERATING",
                            f"Net '{net.name}' carries up to {declared_ma:.1f}mA through CH446Q: above the "
                            f"{CH446Q_DESIGN_LIMIT_A * 1000:.0f}mA design limit (absolute maximum {sw_i_max_ma:.0f}mA).",
                            net_name=net.name, dedup_key=sw_name)
                    if load_ma > sw_i_max_ma + _EPS:
                        if sw_name == "CH446Q_PASS":
                            add_error(
                                "CROSSPOINT_OVERCURRENT",
                                (
                                    f"Net '{net.name}' routed through CH446Q carries {eff_current_ma:.1f}mA "
                                    f"(exceeds the {sw_i_max_ma:.0f}mA CH446Q absolute maximum). Use Power Zone relay."
                                ),
                                net_name=net.name,
                                dedup_key=sw_name,
                            )
                        else:
                            add_error(
                                "SWITCH_OVERCURRENT",
                                (
                                    f"Net '{net.name}' carries {load_ma:.1f}mA through switch "
                                    f"'{sw_name}' (exceeds {sw_i_max_ma:.1f}mA limit)."
                                ),
                                net_name=net.name,
                                dedup_key=sw_name,
                            )
                    if eff_max_v > sw_model.v_max + _EPS or eff_min_v < sw_model.v_min - _EPS:
                        if sw_name == "CH446Q_PASS":
                            hint = " Route over an ADG1414 HV_ABUS lane (net_class='HV_ANALOG')."
                            if eff_max_v > sw_model.v_max + _EPS:
                                add_error(
                                    "CROSSPOINT_OVERVOLTAGE",
                                    (
                                        f"Net '{net.name}' effective voltage [{eff_min_v:.2f}V, {eff_max_v:.2f}V] "
                                        f"exceeds CH446Q [{sw_model.v_min:.1f}V, {sw_model.v_max:.1f}V] limit.{hint}"
                                    ),
                                    net_name=net.name,
                                    dedup_key=sw_name,
                                )
                            if eff_min_v < sw_model.v_min - _EPS:
                                add_error(
                                    "CROSSPOINT_VNEG_LIMIT",
                                    (
                                        f"Net '{net.name}' swings to {eff_min_v:.2f}V, below the CH446Q "
                                        f"VEE={sw_model.v_min:.1f}V limit.{hint}"
                                    ),
                                    net_name=net.name,
                                    dedup_key=sw_name,
                                )
                        else:
                            add_error(
                                "SWITCH_OVERVOLTAGE",
                                (
                                    f"Net '{net.name}' effective voltage [{eff_min_v:.2f}V, {eff_max_v:.2f}V] "
                                    f"exceeds '{sw_name}' rating [{sw_model.v_min:.1f}V, {sw_model.v_max:.1f}V]."
                                ),
                                net_name=net.name,
                                dedup_key=sw_name,
                            )

                fs = check_force_sense(
                    net, parsed_eps, route, board_state, eff_current_ma, eff_min_v, eff_max_v
                )
                if fs is not None:
                    add_warning(
                        "FORCE_SENSE_SHARED", fs["message"], net_name=net.name, dedup_key="FS",
                        hint=fs["hint"], fix=fs["fix"],
                    )

                uses_fpga = "FPGA_IO_BUFFER" in switches_to_check
                if uses_fpga and strict_open_drain_pins:
                    add_error(
                        "OD_ON_FPGA_PUSHPULL",
                        f"Open-drain net '{net.name}' routed through push-pull FPGA buffer instead of OD_BUS FET switch.",
                        net_name=net.name,
                        dedup_key="OD_FPGA",
                    )

                if uses_fpga and strict_analog_pins and not route.resource.startswith("BRIDGE"):
                    add_error(
                        "ANALOG_ON_FPGA",
                        f"Analog/passive pin on net '{net.name}' routed through digital FPGA buffer.",
                        net_name=net.name,
                        dedup_key="ANALOG_FPGA",
                    )

    # ------------------------------------------------------------------
    # 2i. CH446Q per-chip total (datasheet: 100 mA for the whole IC)
    # ------------------------------------------------------------------
    for bank, loads in sorted(chip_load.items()):
        total = sum(ma for _n, _e, ma in loads)
        if total > CH446Q_CHIP_I_MAX * 1000.0 + _EPS:
            top = sorted(loads, key=lambda t: -t[2])[:4]
            add_error(
                "CROSSPOINT_CHIP_OVERCURRENT",
                f"CH446Q {bank} carries {total:.0f}mA over {len(loads)} switch(es) "
                f"({', '.join(f'{n} at {e} {ma:.0f}mA' for n, e, ma in top)}): above the "
                f"{CH446Q_CHIP_I_MAX * 1000:.0f}mA per-chip limit. Spread the nets over other bays or lanes.",
                net_name=top[0][0],
                dedup_key=bank,
            )

    # ------------------------------------------------------------------
    # 3. Duplicate physical bus resource allocation across nets
    # ------------------------------------------------------------------
    if board_state.routes is not None:
        used_resources: Dict[str, str] = {}
        for r in board_state.routes:
            if r.resource in {"FPGA_CROSSBAR", "RAIL_CLAMP"} or r.resource.startswith("RAIL_"):
                continue
            for bus_id in r.buses_allocated:
                if bus_id in used_resources and used_resources[bus_id] != r.net_name:
                    add_error(
                        "BUS_COLLISION",
                        f"Bus '{bus_id}' allocated to both '{used_resources[bus_id]}' and '{r.net_name}'.",
                        net_name=r.net_name,
                        dedup_key=bus_id,
                    )
                used_resources[bus_id] = r.net_name

    return ERCReport(passed=len(errors) == 0, errors=errors, warnings=warnings)
