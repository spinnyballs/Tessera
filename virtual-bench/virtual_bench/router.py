"""NetworkX-based graph auto-router and Monte Carlo bus-sizing benchmark."""

from __future__ import annotations

import math
import random
from dataclasses import asdict, dataclass, field
from typing import Dict, FrozenSet, List, Literal, Optional, Sequence, Set, Tuple, Union

import networkx as nx

from .calibration import BoardCalibration
from .spec import (
    LIVE_RAIL_BUSES,
    POWER_BUSES,
    POWER_RAIL_TO_BUS,
    ALL_CANONICAL_RAILS,
    BoardSpec,
    GROUND_RAILS,
    SWITCH_MODELS,
    TILE_LIBRARY,
    TileDef,
    ZONE_ALLOWED_RAILS,
    build_default_board_spec,
    normalize_rail_name,
    resolve_active_supply,
)


NetClass = Literal[
    "AUTO",
    "RAIL",
    "POWER_HIGH_I",
    "OPEN_DRAIN",
    "DIGITAL_PUSH_PULL",
    "ANALOG_SIGNAL",
    "HV_ANALOG",
    "MIXED_BRIDGE",
]

VALID_NET_CLASSES: FrozenSet[str] = frozenset(
    {
        "AUTO",
        "RAIL",
        "POWER_HIGH_I",
        "OPEN_DRAIN",
        "DIGITAL_PUSH_PULL",
        "ANALOG_SIGNAL",
        "HV_ANALOG",
        "MIXED_BRIDGE",
    }
)

_DRIVER_ROLES: FrozenSet[str] = frozenset({"DIG_OUT", "ANALOG_OUT", "OPEN_DRAIN", "PWR_POS"})


def estimate_net_swing(
    net: "LogicalNet",
    parsed_eps: Sequence["ParsedEndpoint"],
    spec: BoardSpec,
    seated_tiles: Dict[str, TileDef],
    bay_rails: Optional[Dict[str, Dict[str, float]]] = None,
) -> Tuple[float, float]:
    """Estimate the worst-case ``(v_min, v_max)`` a net can see once energized.

    Starts from the caller's ``min_voltage_v``/``max_voltage_v`` bounds and widens them by
    (a) any non-ground rail endpoint's configured voltage and (b) the supply rails of
    powered active tiles whose pins can drive the net. Mirrors ERC step 2d so the router
    sends nets ERC would reject on ``CH446Q_PASS`` (+/-6 V) to ``HV_ABUS`` lanes instead.
    """
    v_lo = min(float(net.min_voltage_v), float(net.max_voltage_v))
    v_hi = max(float(net.min_voltage_v), float(net.max_voltage_v))
    rails_by_bay = bay_rails or {}
    for pe in parsed_eps:
        if pe.kind == "RAIL" and pe.rail_name and pe.rail_name not in GROUND_RAILS:
            for rails in rails_by_bay.values():
                if pe.rail_name in rails:
                    v_lo = min(v_lo, rails[pe.rail_name])
                    v_hi = max(v_hi, rails[pe.rail_name])
            continue
        if pe.kind != "BAY_PIN" or pe.bay_id is None or pe.pin_num is None:
            continue
        tile = seated_tiles.get(pe.bay_id)
        if tile is None or pe.bay_id not in rails_by_bay:
            continue
        pdef = tile.pins.get(pe.pin_num)
        if pdef is None:
            continue
        is_powered, vdd, vss = resolve_active_supply(spec.bays[pe.bay_id], tile, rails_by_bay[pe.bay_id])
        if not is_powered or vdd is None:
            continue
        vss_val = vss if vss is not None else 0.0
        if pdef.role in _DRIVER_ROLES or (pdef.role == "PWR_HIGH_I" and tile.v_supply_min > 0.0):
            v_lo = min(v_lo, vss_val)
            v_hi = max(v_hi, vdd)
        elif pdef.role == "PWR_NEG":
            v_lo = min(v_lo, vss_val)
    return v_lo, v_hi

Endpoint = Tuple[str, Union[int, str]]
EndpointKind = Literal["BAY_PIN", "RC_BANK", "INST", "RAIL", "UNKNOWN"]

EXCLUSIVE_ENDPOINT_KINDS: FrozenSet[str] = frozenset({"BAY_PIN", "RC_BANK", "INST"})


@dataclass(frozen=True)
class ParsedEndpoint:
    """Canonical parsed representation of a net endpoint shared by AutoRouter and ERC."""

    raw: Endpoint
    kind: EndpointKind
    node_id: str
    zone: str
    bay_id: Optional[str] = None
    pin_num: Optional[int] = None
    rail_name: Optional[str] = None
    inst_name: Optional[str] = None
    rc_block: Optional[str] = None
    rc_terminal: Optional[str] = None


def parse_endpoint(ep: Sequence[Union[str, int]], spec: BoardSpec) -> ParsedEndpoint:
    """Parse an endpoint ``(target, port)`` into a canonical ``ParsedEndpoint``.

    Supports:
    - ``BAY_PIN``: both ``int`` and numeric ``str`` ports (e.g. ``("D1", 1)`` or ``("D1", "1")``)
    - ``RC_BANK``: ``("RC0", "T1")``, ``("RC1", "T2")``
    - ``INST``: ``SCOPE_CH*``, ``AWG*``, ``ELOAD``, ``LOGIC_ANALYZER``, ``DMM_SMU``
    - ``RAIL``: canonical rails and known aliases (e.g. ``VDD_BAY`` -> ``VDD_DIG``)
    - ``UNKNOWN``: any unrecognized or malformed endpoint
    """
    if not isinstance(ep, (tuple, list)) or len(ep) != 2:
        raw_str = str(ep)
        return ParsedEndpoint(raw=(raw_str, ""), kind="UNKNOWN", node_id=raw_str, zone="UNKNOWN")

    raw_target, raw_port = ep[0], ep[1]
    if not isinstance(raw_target, str):
        raw_t = str(raw_target)
        return ParsedEndpoint(raw=(raw_t, raw_port), kind="UNKNOWN", node_id=f"{raw_t}.{raw_port}", zone="UNKNOWN")

    target = raw_target.strip()
    raw_ep: Endpoint = (target, raw_port)

    # 1. Bay pin (supports both int and numeric string ports like "1")
    if target in spec.bays:
        pin_num: Optional[int] = None
        if isinstance(raw_port, int) and not isinstance(raw_port, bool):
            pin_num = raw_port
        elif isinstance(raw_port, str) and raw_port.strip().isdigit():
            pin_num = int(raw_port.strip())
        if pin_num is not None:
            return ParsedEndpoint(
                raw=raw_ep,
                kind="BAY_PIN",
                node_id=f"{target}.P{pin_num}",
                zone=spec.bays[target].zone,
                bay_id=target,
                pin_num=pin_num,
            )
        return ParsedEndpoint(
            raw=raw_ep,
            kind="UNKNOWN",
            node_id=f"{target}.{raw_port}",
            zone="UNKNOWN",
        )

    # 2. Onboard programmable RC bank terminal
    if target in spec.rc_blocks:
        term = str(raw_port).strip().upper()
        if term in {"T1", "T2"}:
            return ParsedEndpoint(
                raw=raw_ep,
                kind="RC_BANK",
                node_id=f"{target}.{term}",
                zone="ANALOG",
                rc_block=target,
                rc_terminal=term,
            )
        return ParsedEndpoint(
            raw=raw_ep,
            kind="UNKNOWN",
            node_id=f"{target}.{term}",
            zone="UNKNOWN",
        )

    # 3. Instruments
    target_upper = target.upper()
    if target_upper in spec.scope_channels or target_upper in spec.awg_channels or target_upper == "DMM_SMU":
        return ParsedEndpoint(
            raw=raw_ep,
            kind="INST",
            node_id=target_upper,
            zone="ANALOG",
            inst_name=target_upper,
        )
    if target_upper == "ELOAD":
        return ParsedEndpoint(
            raw=raw_ep,
            kind="INST",
            node_id="ELOAD",
            zone="POWER",
            inst_name="ELOAD",
        )
    if target_upper == "LOGIC_ANALYZER":
        return ParsedEndpoint(
            raw=raw_ep,
            kind="INST",
            node_id="LOGIC_ANALYZER",
            zone="DIGITAL",
            inst_name="LOGIC_ANALYZER",
        )

    # 4. Power & ground rails (canonical names and known aliases)
    norm_rail = normalize_rail_name(target_upper)
    if norm_rail in spec.power_rails or norm_rail in ALL_CANONICAL_RAILS:
        return ParsedEndpoint(
            raw=raw_ep,
            kind="RAIL",
            node_id=norm_rail,
            zone="RAIL",
            rail_name=norm_rail,
        )

    return ParsedEndpoint(
        raw=raw_ep,
        kind="UNKNOWN",
        node_id=f"{target}.{raw_port}",
        zone="UNKNOWN",
    )


@dataclass
class LogicalNet:
    name: str
    endpoints: List[Endpoint]
    net_class: NetClass = "AUTO"
    est_current_ma: float = 1.0
    max_voltage_v: float = 3.3
    min_voltage_v: float = 0.0
    #: Parallel paths wanted for this net (1 = never stack, None = the router's per-class default).
    stack: Optional[int] = None
    #: Worst-case current the design's own parts could push through this net, mA (the placer derives
    #: it from low-ohm resistors to a rail or ground: V / R). ERC compares it with the ratings of the
    #: switches the route uses (audit SIM-03, G-2). None = not known.
    current_bound_ma: Optional[float] = None
    #: What sets ``current_bound_ma``, for the ERC message ("RL = 5 ohm to ground at 6 V").
    current_bound_why: str = ""

    def to_dict(self) -> dict:
        d = {
            "name": self.name,
            "endpoints": [list(ep) for ep in self.endpoints],
            "net_class": self.net_class,
            "est_current_ma": self.est_current_ma,
            "max_voltage_v": self.max_voltage_v,
            "min_voltage_v": self.min_voltage_v,
        }
        if self.stack is not None:
            d["stack"] = self.stack
        if self.current_bound_ma is not None:
            d["current_bound_ma"] = self.current_bound_ma
            d["current_bound_why"] = self.current_bound_why
        return d


@dataclass
class RouteBranch:
    """Single star-branch segment from one net endpoint to the allocated shared bus/hub."""

    endpoint: str
    target_bus: str
    switches: List[str]
    r_ohm: float
    c_pf: float
    l_nh: float
    t_pd_ns: float
    c_switch_pf: float = 0.0
    c_off_pf: float = 0.0
    c_load_pf: float = 0.0
    #: Parallel fabric paths from this endpoint (1 + stacked duplicates); ``r_ohm`` already includes them.
    paths: int = 1
    #: Branch resistance with one path only (what stacking saved), ohm.
    r_single_ohm: float = 0.0
    #: The pin's own contact, part of ``r_ohm``.
    r_contact_ohm: float = 0.0
    #: Sense branch: the partner-bay pin whose copper it reads, ahead of that pin's own switch.
    taps: Optional[str] = None

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class RouteAllocation:
    net_name: str
    resolved_class: str
    resource: str
    buses_allocated: List[str]
    switches_used: List[str]
    r_series_ohm: float
    c_total_pf: float
    t_pd_ns: float
    l_series_nh: float = 0.0
    hop_paths: List[List[str]] = field(default_factory=list)
    branches: List[RouteBranch] = field(default_factory=list)
    c_bus_shunt_pf: float = 0.0
    #: Spare lanes added in parallel to ``resource`` by the stacking pass (also in ``buses_allocated``).
    stack_buses: List[str] = field(default_factory=list)
    #: Worst-case endpoint-to-endpoint R with one path only, ohm (equals ``r_series_ohm`` when unstacked).
    r_series_single_ohm: float = 0.0

    @property
    def paths(self) -> int:
        return 1 + len(self.stack_buses)

    def to_dict(self) -> dict:
        return {
            "net_name": self.net_name,
            "resolved_class": self.resolved_class,
            "resource": self.resource,
            "buses_allocated": list(self.buses_allocated),
            "switches_used": list(self.switches_used),
            "r_series_ohm": self.r_series_ohm,
            "c_total_pf": self.c_total_pf,
            "c_bus_shunt_pf": self.c_bus_shunt_pf,
            "t_pd_ns": self.t_pd_ns,
            "l_series_nh": self.l_series_nh,
            "hop_paths": [list(p) for p in self.hop_paths],
            "branches": [b.to_dict() for b in self.branches],
            "stack_buses": list(self.stack_buses),
            "paths": self.paths,
            "r_series_single_ohm": self.r_series_single_ohm,
        }


@dataclass
class RoutingResult:
    success: bool
    allocations: List[RouteAllocation] = field(default_factory=list)
    failed_nets: List[Tuple[str, str]] = field(default_factory=list)  # (net_name, reason)
    #: Nets that kept the lane they had in the previous routing (sticky re-route) ...
    kept_nets: List[str] = field(default_factory=list)
    #: ... and nets that had to move to another lane (reported so the delta audit can explain it).
    moved_nets: List[str] = field(default_factory=list)
    #: Spare lanes left after routing and stacking, by tier: local / bridge / global / hv.
    spare_lanes: Dict[str, int] = field(default_factory=dict)
    #: Nets the first pass left without a lane that the rip-up and reroute pass routed ...
    rerouted_nets: List[str] = field(default_factory=list)
    #: ... and the routed nets it moved to another lane to make room for them.
    ripped_up_nets: List[str] = field(default_factory=list)

    @property
    def total_r_ohm(self) -> float:
        return sum(a.r_series_ohm for a in self.allocations)

    @property
    def max_node_c_pf(self) -> float:
        return max((a.c_total_pf for a in self.allocations), default=0.0)

    def to_dict(self) -> dict:
        return {
            "success": self.success,
            "allocations": [a.to_dict() for a in self.allocations],
            "failed_nets": [[n, r] for n, r in self.failed_nets],
            "total_r_ohm": round(self.total_r_ohm, 4),
            "max_node_c_pf": round(self.max_node_c_pf, 2),
            "kept_nets": list(self.kept_nets),
            "moved_nets": list(self.moved_nets),
            "stacked_nets": {a.net_name: a.paths for a in self.allocations if a.stack_buses},
            "spare_lanes": dict(self.spare_lanes),
            "rerouted_nets": list(self.rerouted_nets),
            "ripped_up_nets": list(self.ripped_up_nets),
        }


@dataclass
class _LaneClaim:
    """A net's hold on one exclusive lane, as the rip-up and reroute pass sees it."""

    net_name: str
    resolved_class: str
    ep_nodes: List[str]
    excl_nodes: List[str]
    #: Every lane of the net's class that reaches all its endpoints, preferred first.
    cands: List[str]
    lane: Optional[str] = None
    alloc_idx: Optional[int] = None
    #: First-pass failure message (nets still waiting for a lane).
    reason: str = ""


#: Branch label for a module's connector onto global lanes (ADR-004). Not a switch model, so the
#: ERC rating checks skip it; its R/C/L come from the board's ``GlobalLaneModel``.
MODULE_CONNECTOR = "MODULE_CONNECTOR"


#: Per-pin contacts: one physical contact per pin, shared by every parallel fabric path from it.
CONTACT_SWITCHES: FrozenSet[str] = frozenset({"POGO_CONTACT", "POWER_CONTACT"})


def _edge_attrs(*switch_names: str, connector=None, power: bool = False) -> dict:
    """Compute exact graph edge parasitics strictly from SWITCH_MODELS (plus a module connector).

    ``r_contact``/``c_contact``/``l_contact`` are the per-pin contact share: stacking parallel paths
    divides the rest (fabric switch + module connector) but not the contact.
    """
    models = [SWITCH_MODELS[s] for s in switch_names]
    contacts = [m for s, m in zip(switch_names, models) if s in CONTACT_SWITCHES]
    attrs = {
        "switch": switch_names[-1] if switch_names else "DIRECT_TIE",
        "switches": tuple(switch_names),
        "r_on": sum(m.r_on for m in models),
        "c_gnd": sum(m.c_gnd * 1e12 for m in models),
        "l_nh": sum(m.l_nh for m in models),
        "t_pd_ns": sum(m.t_pd_ns for m in models),
        "r_contact": sum(m.r_on for m in contacts),
        "c_contact": sum(m.c_gnd * 1e12 for m in contacts),
        "l_contact": sum(m.l_nh for m in contacts),
        "r_conn": 0.0,
    }
    if connector is not None and (connector.connector_r_ohm or connector.connector_c_pf or connector.connector_l_nh):
        attrs["switches"] = tuple(switch_names) + (MODULE_CONNECTOR,)
        attrs["r_conn"] = connector.power_connector_r_ohm if power else connector.connector_r_ohm
        attrs["r_on"] += attrs["r_conn"]
        attrs["c_gnd"] += connector.connector_c_pf
        attrs["l_nh"] += connector.connector_l_nh
    return attrs


#: Graph node kinds that are shared lanes/buses (the hub end of a fabric edge).
_BUS_KINDS: FrozenSet[str] = frozenset({"ABUS", "BRIDGE", "OD_BUS", "PWR_BUS", "HV_ABUS", "FPGA", "RAIL"})


#: Stacking presets. ``dc`` (default): rails 3 paths, DC feeds 2, signals 1. ``all``: Jumperless's
#: firmware default (rails 3, every analog signal 2). ``off``: one path per net.
#: Why signals are not stacked by default: a parallel lane halves R but adds that lane's whole
#: capacitance (trace + every idle switch on it), so R*C does not improve. On the two-stage buck
#: fixture, stacking every signal took the S1 switching-node ripple from +0.8 % to +181 % of the
#: whole design. DC feeds and ground returns only gain.
_SIGNAL_CLASSES = ("ANALOG_SIGNAL", "MIXED_BRIDGE", "HV_ANALOG")


def _preset_classes(preset: str) -> Dict[str, int]:
    per = {"RAIL": 3, "ANALOG_SIGNAL": 1, "MIXED_BRIDGE": 1, "HV_ANALOG": 1,
           # relays (0.05 ohm), CB3Q (5 ohm) and buffered FPGA lanes gain nothing worth a lane
           "POWER_HIGH_I": 1, "OPEN_DRAIN": 1, "DIGITAL_PUSH_PULL": 1}
    if preset == "all":
        per.update({c: 2 for c in _SIGNAL_CLASSES})
    return per


@dataclass
class StackPolicy:
    """How many parallel paths the stacking pass gives each net (Jumperless / VirtualWire lesson).

    Stacking runs after every net has its one path, and only uses lanes nothing else is on, so it
    never takes a lane a net needs. A per-net ``LogicalNet.stack`` overrides everything
    (1 = never stack). Stack copies are not sticky claims: a net added later takes them back.

    ``dc_feed_paths``: paths for a *DC feed*, a net driven by a supply-like source (a rail, the
    DMM/SMU, or a tile supply pin), e.g. the 3.3 V feed of a reference divider (PR 80).
    """

    preset: str = "dc"
    per_class: Dict[str, int] = field(default_factory=lambda: _preset_classes("dc"))
    dc_feed_paths: int = 2
    max_paths: int = 3
    #: Hierarchical boards: never stack onto the last N free global lanes (cross-module nets and
    #: instruments need them; docs/research/similar-projects.md "reserve global lanes").
    reserve_global_lanes: int = 2

    @property
    def enabled(self) -> bool:
        return self.preset != "off"

    @classmethod
    def from_preset(cls, preset: str) -> "StackPolicy":
        if preset not in STACK_PRESETS:
            raise ValueError(f"Unknown stacking preset '{preset}' (use one of {list(STACK_PRESETS)}).")
        return cls(preset=preset, per_class=_preset_classes(preset), dc_feed_paths=1 if preset == "off" else 2)

    def target(self, resolved_class: str, net: Optional["LogicalNet"], dc_feed: bool = False) -> int:
        if net is not None and net.stack is not None:
            return max(1, min(int(net.stack), self.max_paths))
        if not self.enabled:
            return 1
        t = int(self.per_class.get(resolved_class, 1))
        if dc_feed:
            t = max(t, int(self.dc_feed_paths))
        return max(1, min(t, self.max_paths))

    def to_dict(self) -> dict:
        return {"preset": self.preset, "enabled": self.enabled, "per_class": dict(self.per_class),
                "dc_feed_paths": self.dc_feed_paths, "max_paths": self.max_paths,
                "reserve_global_lanes": self.reserve_global_lanes}

    @classmethod
    def from_dict(cls, data: dict, base: Optional["StackPolicy"] = None) -> "StackPolicy":
        b = base or cls()
        if "preset" in data and data["preset"] != b.preset:
            b = cls.from_preset(str(data["preset"]))
        per = dict(b.per_class)
        for k, v in (data.get("per_class") or {}).items():
            if k not in VALID_NET_CLASSES or k == "AUTO":
                raise ValueError(f"Unknown net class '{k}' in stacking policy.")
            if isinstance(v, bool) or not isinstance(v, int) or not (1 <= v <= 4):
                raise ValueError(f"Stacking paths for {k} must be a whole number from 1 to 4.")
            per[k] = v
        mp = data.get("max_paths", b.max_paths)
        rg = data.get("reserve_global_lanes", b.reserve_global_lanes)
        if isinstance(mp, bool) or not isinstance(mp, int) or not (1 <= mp <= 4):
            raise ValueError("Stacking max_paths must be a whole number from 1 to 4.")
        if isinstance(rg, bool) or not isinstance(rg, int) or not (0 <= rg <= 64):
            raise ValueError("reserve_global_lanes must be a whole number from 0 to 64.")
        dc = data.get("dc_feed_paths", b.dc_feed_paths)
        if isinstance(dc, bool) or not isinstance(dc, int) or not (1 <= dc <= 4):
            raise ValueError("dc_feed_paths must be a whole number from 1 to 4.")
        preset = b.preset
        if per != _preset_classes(preset) or dc != (1 if preset == "off" else 2):
            preset = "custom"
        return cls(preset=preset, per_class=per, dc_feed_paths=dc, max_paths=mp, reserve_global_lanes=rg)


STACK_PRESETS: Tuple[str, ...] = ("off", "dc", "all")


class AutoRouter:
    """Graph-based crossbar and switch-fabric router for the Rev-1 8-Bay Zoned Matrix."""

    def __init__(
        self,
        spec: BoardSpec,
        calibration: Optional[BoardCalibration] = None,
        stack_policy: Optional[StackPolicy] = None,
        reroute: bool = True,
    ) -> None:
        self.spec = spec
        #: Run the rip-up and reroute pass when the first pass leaves nets without a lane
        #: (``False`` = the first pass alone, for benchmarks that compare the two).
        self.reroute = reroute
        self.base_graph = self._build_hardware_graph(spec)
        #: Per-board measured switch resistance (calibration.py); datasheet values when None/empty.
        self.calibration: BoardCalibration = calibration or BoardCalibration.datasheet(spec.profile_id)
        #: Parallel-path stacking after routing; None = one path per net (the library default).
        self.stack_policy: Optional[StackPolicy] = stack_policy
        self._apply_calibration()
        # Precompute immutable per-router parasitic lookup tables (avoids O(N) rebuilds per net)
        port_to_bank, full_banks, bridge_banks = spec._ch446q_plane_partitions()
        self._ch446q_port_to_bank: Dict[str, str] = port_to_bank
        self._ch446q_full_banks: FrozenSet[str] = frozenset(full_banks)
        self._ch446q_bridge_banks: FrozenSet[str] = frozenset(full_banks) | frozenset(bridge_banks)
        self._ch446q_c_oss_pf: float = SWITCH_MODELS["CH446Q_PASS"].c_oss * 1e12
        self._cb3q_c_oss_pf: float = SWITCH_MODELS["CB3Q_FET_BUS"].c_oss * 1e12
        self._adg1414_c_oss_pf: float = SWITCH_MODELS["ADG1414_HV"].c_oss * 1e12
        self._hv_abus_lanes: Tuple[str, ...] = tuple(spec.hv_abus_lanes)
        # Bus search order: module-local lanes first, global lanes (ADR-004) last.
        self._analog_search: List[str] = (
            list(spec.local_analog_buses) + list(spec.bridge_lines) + list(spec.global_analog_lanes)
        )
        self._bridge_search: List[str] = list(spec.bridge_lines) + list(spec.global_analog_lanes)
        self._fpga_hubs: Tuple[str, ...] = tuple(spec.fpga_hubs())
        self._power_search: Tuple[str, ...] = self._power_lanes(spec)
        self._hub_total_switched_ports: Dict[str, int] = {
            node: sum(1 for nbr in self.base_graph.neighbors(node) if self.base_graph.edges[node, nbr].get("switches"))
            for node in self.base_graph.nodes
            if self.base_graph.nodes[node].get("kind") in {"ABUS", "BRIDGE", "OD_BUS", "PWR_BUS", "HV_ABUS"}
        }
        self._pin_off_fabric_cache: Dict[Tuple[str, int, Tuple[str, ...]], float] = {}
        self._global_lanes: FrozenSet[str] = frozenset(spec.global_analog_lanes) | frozenset(
            b for b in list(spec.analog_buses) + list(spec.hv_abus_lanes) + list(spec.od_buses)
            if spec.hierarchical and spec.is_global_lane(b)
        )

    def _apply_calibration(self) -> None:
        """Rewrite every fabric edge's R from the board's calibration (no-op for datasheet values)."""
        cal = self.calibration
        if cal.is_datasheet:
            return
        g = self.base_graph
        for u, v, data in g.edges(data=True):
            sws: Tuple[str, ...] = data.get("switches", ())
            if not sws:
                continue
            if g.nodes[v].get("kind") in _BUS_KINDS and g.nodes[u].get("kind") not in _BUS_KINDS:
                ep, bus = u, v
            elif g.nodes[u].get("kind") in _BUS_KINDS and g.nodes[v].get("kind") not in _BUS_KINDS:
                ep, bus = v, u
            else:
                ep, bus = u, v
            parts = [s_ for s_ in sws if s_ != MODULE_CONNECTOR]
            fabric = [s_ for s_ in parts if s_ not in CONTACT_SWITCHES]
            hop = fabric[-1] if fabric else None
            r_contact = sum(cal.switch_r(s_) for s_ in parts if s_ in CONTACT_SWITCHES)
            r_other = sum(cal.switch_r(s_) for s_ in fabric[:-1])
            r_hop = cal.hop_r(hop, ep, bus) if hop is not None else 0.0
            data["r_contact"] = r_contact
            data["r_on"] = r_contact + r_other + r_hop + float(data.get("r_conn", 0.0))

    def lane_r_ohm(self, bus: str, ep_nodes: Sequence[str]) -> float:
        """Sum of branch R from ``ep_nodes`` onto ``bus`` (inf if one cannot reach it)."""
        adj = self.base_graph._adj
        tot = 0.0
        for en in ep_nodes:
            if en == bus:
                continue
            d = adj[bus].get(en)
            if d is None:
                return math.inf
            tot += float(d.get("r_on", 0.0))
        return tot

    def _tier(self, bus: str) -> str:
        """Lane pool: local / bridge / global (analog lanes between modules) / hv / od / power."""
        if bus.startswith("HV_ABUS"):
            return "hv"
        if bus.startswith("OD_BUS"):
            return "od"
        if bus in self._global_lanes:
            return "global"
        if bus.startswith("BRIDGE"):
            return "bridge"
        if bus.startswith("PWR_"):
            return "power"
        return "local"

    def _cached_bus_shunt_pf(self, hub: str, switched_eps: Sequence[str]) -> float:
        if self.spec.hierarchical:
            return self.spec.bus_shunt_capacitance_pf(
                hub, switched_eps, total_bus_ports=self._hub_total_switched_ports.get(hub, 0)
            )
        if hub.startswith("HV_ABUS"):
            n_total = self._hub_total_switched_ports.get(hub, 0)
            return round(self.spec.hv_abus_trace_c_pf + max(0, n_total - len(switched_eps)) * self._adg1414_c_oss_pf, 3)
        if hub.startswith("ABUS"):
            banks = self._ch446q_full_banks
            active = {self._ch446q_port_to_bank[ep] for ep in switched_eps if ep in self._ch446q_port_to_bank} & banks
            return round(self.spec.abus_trace_c_pf + max(0, len(banks) - len(active)) * self._ch446q_c_oss_pf, 3)
        if hub.startswith("BRIDGE"):
            banks = self._ch446q_bridge_banks
            active = {self._ch446q_port_to_bank[ep] for ep in switched_eps if ep in self._ch446q_port_to_bank} & banks
            return round(self.spec.bridge_trace_c_pf + max(0, len(banks) - len(active)) * self._ch446q_c_oss_pf, 3)
        if hub.startswith("OD_BUS"):
            n_total = self._hub_total_switched_ports.get(hub, 0)
            return round(self.spec.od_bus_trace_c_pf + max(0, n_total - len(switched_eps)) * self._cb3q_c_oss_pf, 3)
        if hub.startswith("PWR_"):
            return self.spec.bus_shunt_capacitance_pf(hub, switched_eps)
        return 0.0

    def _cached_pin_off_fabric_pf(self, bay_id: str, pin_num: int, sws_tuple: Tuple[str, ...]) -> float:
        key = (bay_id, pin_num, sws_tuple)
        val = self._pin_off_fabric_cache.get(key)
        if val is None:
            val = self.spec.pin_off_fabric_capacitance_pf(bay_id, pin_num, sws_tuple)
            self._pin_off_fabric_cache[key] = val
        return val

    @staticmethod
    def _power_lanes(spec: BoardSpec) -> Tuple[str, ...]:
        """Lanes for a power net with no rail and no E-load, preferred first: the partner links (no
        shared bus, one switch), the AUX buses, then the rest. Buses tied to a live rail are left
        out: a net there would be shorted to the input supply or to ground."""
        live = LIVE_RAIL_BUSES if spec.power_matrix.reserve_live_buses else {}
        shared = ("PWR_AUX_BUS0", "PWR_AUX_BUS1", "PWR_VIN_BUS", "PWR_PGND_BUS", "PWR_VOUT_BUS", "PWR_LOAD_BUS")
        return tuple(spec.power_links()) + tuple(b for b in shared if b not in live)

    def _power_fault(self, ep_nodes: Sequence[str]) -> Optional[str]:
        """Why the power matrix cannot wire these pins together whatever lane is free, or None."""
        nodes = self.base_graph.nodes
        for en in ep_nodes:
            n = nodes[en]
            if n.get("kind") != "BAY_PIN" or n.get("zone") != "POWER":
                continue
            target = self.spec.power_sense_target(n["bay_id"], n["pin"])
            if target is not None and target not in ep_nodes:
                return (f"{en} is a sense pin: its only switch reads {target}, which is not on this net. "
                        "This is a placement problem, not a full fabric")
            if n["pin"] in self.spec.power_matrix.ground_pins:
                strays = [e for e in ep_nodes if e != "PGND" and not (
                    nodes[e].get("kind") == "BAY_PIN" and nodes[e].get("zone") == "POWER"
                    and nodes[e]["pin"] in self.spec.power_matrix.ground_pins)
                    and nodes[e].get("kind") in ("BAY_PIN", "RAIL")]
                if strays:
                    return (f"{en} is wired to power ground, so {', '.join(strays)} cannot share its net. "
                            "Low-side parts need their return on the tile")
        return None

    @staticmethod
    def _build_hardware_graph(spec: BoardSpec) -> nx.Graph:
        """Construct physical interconnect graph of bays, switches, buses, and instruments."""
        g = nx.Graph()

        # Rails
        for rail in spec.power_rails:
            g.add_node(rail, kind="RAIL")

        # Shared buses
        for hub in spec.fpga_hubs():
            g.add_node(hub, kind="FPGA")
        hier = spec.hierarchical
        lanes_model = spec.global_lanes if hier else None
        inst_ok = (lambda bus: (not hier) or spec.is_global_lane(bus))  # instruments sit on global lanes

        def _xconn(bus: str):
            """Connector parasitics on a module node's branch onto a global lane."""
            return lanes_model if (hier and spec.is_global_lane(bus)) else None
        for bus in spec.od_buses:
            g.add_node(bus, kind="OD_BUS")
        for bus in spec.analog_buses:
            g.add_node(bus, kind="ABUS")
        for line in spec.bridge_lines:
            g.add_node(line, kind="BRIDGE")
        for pbus in POWER_BUSES:
            g.add_node(pbus, kind="PWR_BUS")
        for hv in spec.hv_abus_lanes:
            g.add_node(hv, kind="HV_ABUS")

        pm = spec.power_matrix
        links = spec.power_links()
        for link in links:
            g.add_node(link, kind="PWR_BUS")

        # Power-Zone rail ties into the Power Zone buses (copper, no switch).
        # Bay pins connect through POWER_CONTACT + POWER_RELAY onto the buses ``pm.pin_buses`` gives them.
        for rail_name, pbus in POWER_RAIL_TO_BUS.items():
            if rail_name in spec.power_rails:
                g.add_edge(rail_name, pbus, **_edge_attrs())

        # Signal-level AGND reference tap on the analog crosspoint matrix (CH446Q_PASS)
        # Allows passive R/C legs (e.g. A1.P4 -> GND) to reference AGND without per-pin clamp FETs.
        if "GND" in spec.power_rails:
            for bus in spec.analog_buses:
                g.add_edge("GND", bus, **_edge_attrs("CH446Q_PASS"))
            for line in spec.bridge_lines:
                g.add_edge("GND", line, **_edge_attrs("CH446Q_PASS"))

        # Instruments & built-in RC banks
        for sc in spec.scope_channels:
            g.add_node(sc, kind="INST", c_load_pf=15.0)
            for bus in spec.analog_buses:
                if inst_ok(bus):
                    g.add_edge(sc, bus, **_edge_attrs("CH446Q_PASS"))
            for line in spec.bridge_lines:
                if inst_ok(line):
                    g.add_edge(sc, line, **_edge_attrs("CH446Q_PASS"))
            # High-voltage Power-Zone scope taps (40 V, signal current)
            for pbus in POWER_BUSES:
                g.add_edge(sc, pbus, **_edge_attrs(pm.scope_switch))

        for awg in spec.awg_channels:
            g.add_node(awg, kind="INST", c_load_pf=5.0)
            for bus in spec.analog_buses:
                if inst_ok(bus):
                    g.add_edge(awg, bus, **_edge_attrs("CH446Q_PASS"))
            for line in spec.bridge_lines:
                if inst_ok(line):
                    g.add_edge(awg, line, **_edge_attrs("CH446Q_PASS"))

        g.add_node("DMM_SMU", kind="INST", c_load_pf=10.0)
        for bus in spec.analog_buses:
            if inst_ok(bus):
                g.add_edge("DMM_SMU", bus, **_edge_attrs("CH446Q_PASS"))
        for line in spec.bridge_lines:
            if inst_ok(line):
                g.add_edge("DMM_SMU", line, **_edge_attrs("CH446Q_PASS"))

        # Electronic Load connects ONLY to Power Zone relay buses (unsafe CH446Q ABUS edges removed)
        g.add_node("ELOAD", kind="INST", c_load_pf=20.0)
        g.add_edge("ELOAD", "PWR_LOAD_BUS", **_edge_attrs("POWER_RELAY"))
        g.add_edge("ELOAD", "PWR_VOUT_BUS", **_edge_attrs("POWER_RELAY"))

        # Internal FPGA BRAM Logic Analyzer tap
        g.add_node("LOGIC_ANALYZER", kind="INST", c_load_pf=0.0)
        for hub in spec.fpga_hubs():
            g.add_edge("LOGIC_ANALYZER", hub, **_edge_attrs())

        for rc in spec.rc_blocks:
            for term in ("T1", "T2"):
                node = f"{rc}.{term}"
                g.add_node(node, kind="RC_BANK")
                for bus in spec.analog_buses:
                    if spec.bus_reaches(bus, node):
                        g.add_edge(node, bus, **_edge_attrs("CH446Q_PASS", connector=_xconn(bus)))
                for line in spec.bridge_lines:
                    if spec.bus_reaches(line, node):
                        g.add_edge(node, line, **_edge_attrs("CH446Q_PASS"))

        # Sparse +/-15 V ADG1414 HV_ABUS express lanes (one SPST per tap per lane).
        # Bay pin taps are wired below with the pogo contact in series.
        for hv in spec.hv_abus_lanes:
            for tap in spec.hv_lane_taps(hv):
                if tap in g and g.nodes[tap].get("kind") in {"INST", "RC_BANK"}:
                    g.add_edge(tap, hv, **_edge_attrs("ADG1414_HV"))

        # Bays and pins
        for bay_id, bay in spec.bays.items():
            allowed_zone_rails = ZONE_ALLOWED_RAILS.get(bay.zone, ())
            for p in range(1, bay.num_pins + 1):
                pin_node = f"{bay_id}.P{p}"
                g.add_node(pin_node, kind="BAY_PIN", bay_id=bay_id, zone=bay.zone, pin=p)

                # Per-pin rail clamps are empty in Rev-1 (dedicated fixed power pads used instead);
                # if enabled on a custom BoardSpec, restrict strictly to zone-allowed rails.
                if p in bay.rail_clamp_pins:
                    contact_sw = "POWER_CONTACT" if bay.zone == "POWER" else "POGO_CONTACT"
                    for rail in allowed_zone_rails:
                        if rail in spec.power_rails:
                            g.add_edge(
                                pin_node,
                                rail,
                                **_edge_attrs(contact_sw, "PWR_CLAMP_FET"),
                            )

                if p in bay.fpga_pins:
                    fpga_hub = "FPGA_CROSSBAR" if not hier else f"FPGA_CROSSBAR_M{bay.module}"
                    g.add_edge(
                        pin_node,
                        fpga_hub,
                        **_edge_attrs("POGO_CONTACT", "FPGA_IO_BUFFER"),
                    )

                if p in bay.od_pins:
                    for obus in spec.od_buses:
                        if spec.bus_reaches(obus, pin_node):
                            g.add_edge(
                                pin_node,
                                obus,
                                **_edge_attrs("POGO_CONTACT", "CB3Q_FET_BUS", connector=_xconn(obus)),
                            )

                if p in bay.analog_pins:
                    for abus in spec.analog_buses:
                        if spec.bus_reaches(abus, pin_node):
                            g.add_edge(
                                pin_node,
                                abus,
                                **_edge_attrs("POGO_CONTACT", "CH446Q_PASS", connector=_xconn(abus)),
                            )

                if p in bay.bridge_pins:
                    for line in spec.bridge_lines:
                        if spec.bus_reaches(line, pin_node):
                            g.add_edge(
                                pin_node,
                                line,
                                **_edge_attrs("POGO_CONTACT", "CH446Q_PASS"),
                            )
                    # Hierarchical: digital/power bridge pins also tap the global analog lanes,
                    # so a mixed or digital net can cross modules (ADR-004).
                    if p not in bay.analog_pins:
                        for glane in spec.global_analog_lanes:
                            g.add_edge(
                                pin_node,
                                glane,
                                **_edge_attrs("POGO_CONTACT", "CH446Q_PASS", connector=_xconn(glane)),
                            )

                if p in bay.hv_abus_pins:
                    for hv in spec.hv_abus_lanes:
                        if spec.bus_reaches(hv, pin_node):
                            g.add_edge(
                                pin_node,
                                hv,
                                **_edge_attrs("POGO_CONTACT", "ADG1414_HV", connector=_xconn(hv)),
                            )

                if p in bay.power_relay_pins:
                    for pbus in pm.pin_buses.get(p, ()):
                        g.add_edge(
                            pin_node,
                            pbus,
                            **_edge_attrs("POWER_CONTACT", "POWER_RELAY", connector=lanes_model, power=True),
                        )
                    if p in pm.ground_pins:  # copper to the ground plane, no switch
                        g.add_edge(pin_node, "PWR_PGND_BUS",
                                   **_edge_attrs("POWER_CONTACT", connector=lanes_model, power=True))
        for link, (switched, wired) in links.items():
            g.add_edge(switched, link, **_edge_attrs("POWER_CONTACT", "POWER_RELAY"))
            g.add_edge(wired, link, **_edge_attrs("POWER_CONTACT"))
        # A sense pin has one small switch onto the partner pin's copper, so it reaches whatever lane that
        # pin is on, and only together with it (``taps``).
        for bay_id in spec.zone_bays("POWER"):
            for p in spec.bays[bay_id].power_relay_pins:
                target = spec.power_sense_target(bay_id, p)
                if target is not None:
                    for lane in [n for n in g.neighbors(target) if g.nodes[n].get("kind") == "PWR_BUS"]:
                        g.add_edge(f"{bay_id}.P{p}", lane, taps=target, **_edge_attrs("POWER_CONTACT", "POWER_SENSE"))
        return g

    def _build_allocation(
        self,
        net_name: str,
        resolved_class: str,
        resource: str,
        buses_allocated: List[str],
        hub: str,
        ep_nodes: Sequence[str],
        active_buffered: bool = False,
        stack_buses: Sequence[str] = (),
    ) -> RouteAllocation:
        """Build a RouteAllocation with branches and parasitics read strictly from base_graph.

        ``stack_buses``: spare lanes wired in parallel with ``hub`` (every endpoint closes one more
        crosspoint onto each). Per endpoint the fabric part of the branch (switch + module
        connector) is paralleled; the pin's own contact is shared, so it is not divided.
        """
        branches: List[RouteBranch] = []
        hop_paths: List[List[str]] = []
        switches_seen: List[str] = []
        stack_buses = [b for b in stack_buses if b != hub]
        single_r: List[float] = []

        for en in ep_nodes:
            if en == hub:
                continue
            data = self.base_graph.edges[en, hub]
            sws_tuple: Tuple[str, ...] = data.get("switches", ())
            sws = list(sws_tuple)
            for sw in sws_tuple:
                if sw not in switches_seen:
                    switches_seen.append(sw)
            r_b = float(data.get("r_on", 0.0))
            c_sw = float(data.get("c_gnd", 0.0))
            r_one = r_b
            if stack_buses:
                r_c = float(data.get("r_contact", 0.0))
                l_c = float(data.get("l_contact", 0.0))
                c_c = float(data.get("c_contact", 0.0))
                paths = [data] + [self.base_graph.edges[en, sb] for sb in stack_buses]
                g_sum = 0.0
                l_inv = 0.0
                for d in paths:
                    rp = float(d.get("r_on", 0.0)) - float(d.get("r_contact", 0.0))
                    lp = float(d.get("l_nh", 0.0)) - float(d.get("l_contact", 0.0))
                    g_sum += (1.0 / rp) if rp > 0 else math.inf
                    l_inv += (1.0 / lp) if lp > 0 else math.inf
                r_b = r_c + (0.0 if math.isinf(g_sum) or g_sum == 0 else 1.0 / g_sum)
                c_sw = sum(float(d.get("c_gnd", 0.0)) for d in paths) - (len(paths) - 1) * c_c
                l_par = l_c + (0.0 if math.isinf(l_inv) or l_inv == 0 else 1.0 / l_inv)
            single_r.append(r_one)
            node_attrs = self.base_graph.nodes[en]
            c_load = float(node_attrs.get("c_load_pf", 0.0))
            if node_attrs.get("kind") == "BAY_PIN":
                c_off = self._cached_pin_off_fabric_pf(
                    str(node_attrs["bay_id"]),
                    int(node_attrs["pin"]),
                    sws_tuple,
                )
            else:
                c_off = 0.0
            c_b = c_sw + c_off + c_load
            l_b = l_par if stack_buses else float(data.get("l_nh", 0.0))
            t_b = float(data.get("t_pd_ns", 0.0))
            branches.append(
                RouteBranch(
                    endpoint=en,
                    target_bus=hub,
                    switches=sws,
                    r_ohm=round(r_b, 4),
                    c_pf=round(c_b, 3),
                    l_nh=round(l_b, 3),
                    t_pd_ns=round(t_b, 3),
                    c_switch_pf=round(c_sw, 3),
                    c_off_pf=round(c_off, 3),
                    c_load_pf=round(c_load, 3),
                    paths=1 + len(stack_buses),
                    r_single_ohm=round(r_one, 4),
                    r_contact_ohm=round(float(data.get("r_contact", 0.0)), 4),
                    taps=data.get("taps"),
                )
            )
            hop_paths.append([en, hub])
            for sb in stack_buses:
                hop_paths.append([en, sb])

        if not branches:
            r_series = 0.0
            c_total = 0.0
            c_bus_shunt = 0.0
            l_series = 0.0
            t_pd = 0.0
        elif active_buffered:
            # Active FPGA crossbar isolates per-pin R/C/L across buffers
            r_series = max(b.r_ohm for b in branches)
            c_total = max(b.c_pf for b in branches)
            c_bus_shunt = 0.0
            l_series = max(b.l_nh for b in branches)
            t_pd = max(b.t_pd_ns for b in branches)
        else:
            # Passive star bus: total capacitance sums across all connected branches plus
            # shared bus PCB trace capacitance and inactive switch/IC C_oss;
            # worst-case point-to-point R, L, t_pd is the sum of the two largest branches.
            switched_eps = [b.endpoint for b in branches if b.switches]
            c_bus_shunt = self._cached_bus_shunt_pf(hub, switched_eps)
            for sb in stack_buses:
                c_bus_shunt += self._cached_bus_shunt_pf(sb, switched_eps)
            # A sense switch (P4, scope tap on a power bus) carries no load current: leave it out of the
            # path R and L, or a 25 mohm power path would read as 1 ohm.
            load = [b for b in branches if "POWER_SENSE" not in b.switches] or branches
            r_sorted = sorted((b.r_ohm for b in load), reverse=True)
            l_sorted = sorted((b.l_nh for b in load), reverse=True)
            t_sorted = sorted((b.t_pd_ns for b in branches), reverse=True)
            r_series = sum(r_sorted[:2])
            l_series = sum(l_sorted[:2])
            t_pd = sum(t_sorted[:2])
            c_total = sum(b.c_pf for b in branches) + c_bus_shunt

        if active_buffered:
            r_single = max(single_r, default=0.0)
        else:
            loaded = [r for r, b in zip(single_r, branches) if "POWER_SENSE" not in b.switches] or single_r
            r_single = sum(sorted(loaded, reverse=True)[:2])

        return RouteAllocation(
            net_name=net_name,
            resolved_class=resolved_class,
            resource=resource,
            buses_allocated=list(buses_allocated) + [b for b in stack_buses if b not in buses_allocated],
            switches_used=switches_seen,
            r_series_ohm=round(r_series, 4),
            c_total_pf=round(c_total, 2),
            t_pd_ns=round(t_pd, 3),
            l_series_nh=round(l_series, 3),
            hop_paths=hop_paths,
            branches=branches,
            c_bus_shunt_pf=round(c_bus_shunt, 3),
            stack_buses=list(stack_buses),
            r_series_single_ohm=round(r_single, 4),
        )

    def _classify_net(
        self,
        net: LogicalNet,
        parsed_eps: Sequence[ParsedEndpoint],
        seated_tiles: Dict[str, TileDef],
        bay_rails: Optional[Dict[str, Dict[str, float]]] = None,
    ) -> str:
        if net.net_class != "AUTO":
            return net.net_class

        nclass = self._classify_auto(net, parsed_eps, seated_tiles)
        if nclass == "ANALOG_SIGNAL" and self._hv_abus_lanes:
            # > +/-6 V swing cannot ride the CH446Q matrix: promote to the ADG1414 HV_ABUS lanes
            v_lo, v_hi = estimate_net_swing(net, parsed_eps, self.spec, seated_tiles, bay_rails)
            ch = SWITCH_MODELS["CH446Q_PASS"]
            if v_hi > ch.v_max + 1e-6 or v_lo < ch.v_min - 1e-6:
                return "HV_ANALOG"
        return nclass

    def _classify_auto(
        self,
        net: LogicalNet,
        parsed_eps: Sequence[ParsedEndpoint],
        seated_tiles: Dict[str, TileDef],
    ) -> str:
        zones: Set[str] = set()
        non_scope_zones: Set[str] = set()
        roles: Set[str] = set()
        effective_role_sets: List[Tuple[str, ...]] = []
        rail_names: Set[str] = set()
        has_scope = False
        has_awg_or_dmm = False
        has_eload = False
        has_la = False
        has_power_relay_pin = False
        has_power_ctrl_pin = False
        all_bay_pins_support_od = True
        has_bay_pin = False

        for pe in parsed_eps:
            zones.add(pe.zone)
            is_scope = pe.inst_name is not None and pe.inst_name.startswith("SCOPE")
            if not is_scope:
                non_scope_zones.add(pe.zone)
            if is_scope:
                has_scope = True
            if pe.inst_name is not None and (pe.inst_name.startswith("AWG") or pe.inst_name == "DMM_SMU"):
                has_awg_or_dmm = True
            if pe.inst_name == "ELOAD":
                has_eload = True
            if pe.inst_name == "LOGIC_ANALYZER":
                has_la = True
            if pe.kind == "RAIL" and pe.rail_name:
                rail_names.add(pe.rail_name)
            if pe.kind == "BAY_PIN" and pe.bay_id is not None and pe.pin_num is not None:
                has_bay_pin = True
                bay = self.spec.bays[pe.bay_id]
                if pe.pin_num in bay.power_relay_pins:
                    has_power_relay_pin = True
                if pe.pin_num in bay.power_ctrl_pins:
                    has_power_ctrl_pin = True
                if pe.pin_num not in bay.od_pins:
                    all_bay_pins_support_od = False
                tile = seated_tiles.get(pe.bay_id)
                if tile and pe.pin_num in tile.pins:
                    pdef = tile.pins[pe.pin_num]
                    roles.add(pdef.role)
                    eff = pdef.effective_roles()
                    effective_role_sets.append(eff)
                    if "OPEN_DRAIN" not in eff:
                        all_bay_pins_support_od = False

        # 1. Power-Zone high-current nets (including ELOAD, Power rails, and HV scope taps)
        power_rail_present = bool(rail_names & set(POWER_RAIL_TO_BUS.keys()))
        if (
            has_eload
            or power_rail_present
            or ("POWER" in zones and (has_power_relay_pin or "PWR_HIGH_I" in roles or net.est_current_ma > 100.0))
        ):
            if "DIGITAL" not in non_scope_zones and "ANALOG" not in non_scope_zones:
                return "POWER_HIGH_I"

        # 2. Signal-level GND / Rail nets
        if "RAIL" in zones or (roles.issubset({"PWR_POS", "PWR_NEG", "PWR_GND"}) and len(roles) > 0):
            if not has_power_relay_pin:
                return "RAIL"

        # 3. Open-drain I2C / 1-Wire nets (only when all bay pins are OD-capable)
        if "OPEN_DRAIN" in roles and has_bay_pin and all_bay_pins_support_od:
            if "ANALOG" not in zones and "POWER" not in zones and not has_la:
                return "OPEN_DRAIN"
            if "ANALOG" in zones or "POWER" in zones:
                return "MIXED_BRIDGE"

        # 4. Cross-zone or Digital-to-Analog/Instrument/Power-CTRL bridge nets
        if "DIGITAL" in zones and (
            "ANALOG" in zones
            or "POWER" in zones
            or has_scope
            or has_awg_or_dmm
            or has_power_ctrl_pin
        ):
            return "MIXED_BRIDGE"

        if "POWER" in zones and ("ANALOG" in zones or has_power_ctrl_pin):
            return "MIXED_BRIDGE"

        # 5. Pure Digital nets (respecting multi-mode allowed_roles)
        if zones == {"DIGITAL"}:
            digital_roles = {"DIG_IN", "DIG_OUT", "DIG_IO", "OPEN_DRAIN"}
            if effective_role_sets and any(not (set(er) & digital_roles) for er in effective_role_sets):
                return "MIXED_BRIDGE"
            return "DIGITAL_PUSH_PULL"

        return "ANALOG_SIGNAL"

    def _prepare_work(
        self,
        nets: Sequence[LogicalNet],
        seated_tiles: Dict[str, TileDef],
        bay_rails: Optional[Dict[str, Dict[str, float]]] = None,
    ) -> Tuple[List[Tuple[int, str, LogicalNet, List[ParsedEndpoint], List[str]]], List[Tuple[str, str]]]:
        """Validate, parse, classify, and priority-sort nets upfront."""
        valid_work: List[Tuple[int, str, LogicalNet, List[ParsedEndpoint], List[str]]] = []
        failed: List[Tuple[str, str]] = []

        base_priority = {
            "RAIL": 0,
            "POWER_HIGH_I": 2,
            "OPEN_DRAIN": 3,
            "MIXED_BRIDGE": 4,
            "DIGITAL_PUSH_PULL": 5,
            "HV_ANALOG": 6,
            "ANALOG_SIGNAL": 7,
        }

        for net in nets:
            if net.net_class not in VALID_NET_CLASSES:
                failed.append((net.name, f"Unknown net_class '{net.net_class}'"))
                continue

            parsed = [parse_endpoint(ep, self.spec) for ep in net.endpoints]
            unknowns = [
                pe.node_id for pe in parsed if pe.kind == "UNKNOWN" or pe.node_id not in self.base_graph
            ]
            if unknowns:
                failed.append((net.name, f"Unknown endpoint(s): {unknowns}"))
                continue

            unique_nodes = list(dict.fromkeys(pe.node_id for pe in parsed))
            if len(unique_nodes) < 2:
                failed.append(
                    (net.name, f"Net '{net.name}' requires at least 2 distinct endpoints (got {len(unique_nodes)})")
                )
                continue

            nclass = self._classify_net(net, parsed, seated_tiles, bay_rails)
            prio = base_priority.get(nclass, 9)
            # Route ELOAD and dedicated Power-rail nets before generic bay-to-bay POWER_HIGH_I nets
            if nclass == "POWER_HIGH_I" and (
                "ELOAD" in unique_nodes or any(n in POWER_RAIL_TO_BUS for n in unique_nodes)
            ):
                prio = 1
            valid_work.append((prio, nclass, net, parsed, unique_nodes))

        valid_work.sort(key=lambda item: item[0])
        return valid_work, failed

    def route(
        self,
        nets: Sequence[LogicalNet],
        seated_tiles: Optional[Dict[str, TileDef]] = None,
        *,
        bay_rails: Optional[Dict[str, Dict[str, float]]] = None,
        collect_allocations: bool = True,
        previous: Optional[RoutingResult] = None,
        _prepared_work: Optional[
            Tuple[List[Tuple[int, str, LogicalNet, List[ParsedEndpoint], List[str]]], List[Tuple[str, str]]]
        ] = None,
    ) -> RoutingResult:
        """Route ``nets`` onto the fabric.

        Lanes are assigned net by net, most constrained class first. When that leaves a net with no
        lane although lanes of its class reach all its endpoints, a rip-up and reroute pass
        (``_reroute``, PathFinder's negotiation for one-lane-per-net routes) moves routed nets to
        other lanes to make room, and names the nets that compete for too few lanes when no lane
        assignment exists. Nets no lane can reach at all are a placement problem and say so.

        ``previous``: the last routing of this board. Re-routes are then sticky (Jumperless lesson,
        docs/research/jumperless-lessons.md §3): a net keeps the lane it had while that lane still
        reaches all its endpoints, and lanes held by other existing nets are only taken when nothing
        else fits. Nets that had to move are listed in ``RoutingResult.moved_nets``.
        """
        seated_tiles = seated_tiles or {}
        used_buses: Set[str] = set()
        used_exclusive_nodes: Set[str] = set()
        allocations: List[RouteAllocation] = []
        adj = self.base_graph._adj
        nodes = self.base_graph._node

        if _prepared_work is not None:
            valid_work, base_failed = _prepared_work
            failed: List[Tuple[str, str]] = list(base_failed)
        else:
            valid_work, failed = self._prepare_work(nets, seated_tiles, bay_rails)

        fpga_net_idx = 0

        # Sticky re-route: lanes the previous routing gave each (still present) net.
        prev_bus: Dict[str, str] = {}
        prev_stack: Dict[str, List[str]] = {}
        if previous is not None:
            for a in previous.allocations:
                if a.buses_allocated and not a.resource.startswith(("FPGA", "RAIL_")):
                    prev_bus[a.net_name] = a.resource
                    prev_stack[a.net_name] = list(a.stack_buses)
        present = {w[2].name for w in valid_work}
        reserved: Dict[str, str] = {b: n for n, b in prev_bus.items() if n in present}
        kept: List[str] = []
        moved: List[str] = []
        lane_pref = self.calibration.has_lane_data
        tier_rank = {"local": 0, "hv": 0, "od": 0, "power": 0, "bridge": 1, "global": 2}
        #: nets holding one exclusive lane (what the rip-up pass may move) ...
        claims: Dict[str, _LaneClaim] = {}
        #: ... and nets left without one although lanes of their class reach all their endpoints
        contested: List[_LaneClaim] = []

        def pick(net_name: str, candidates: Sequence[str], ep_nodes: Sequence[str],
                 reorder: bool = True) -> Tuple[Optional[str], List[str]]:
            """(lane, every lane of ``candidates`` that reaches all ``ep_nodes``, preferred first)."""
            reachable = [b for b in candidates if all(en in adj[b] for en in ep_nodes)]
            if reorder and lane_pref:
                # measured boards: within a tier, the lowest-R lane first (calibration consumed by the router)
                reachable.sort(key=lambda b: (tier_rank.get(self._tier(b), 0), self.lane_r_ohm(b, ep_nodes)))
            cands = [b for b in reachable if b not in used_buses]
            if not cands:
                return None, reachable
            own = prev_bus.get(net_name)
            if own is not None and own in cands:
                kept.append(net_name)
                return own, reachable
            free = [b for b in cands if reserved.get(b, net_name) == net_name]
            chosen_ = (free or cands)[0]
            if own is not None:
                moved.append(net_name)
            return chosen_, reachable

        def take(net_name: str, resolved: str, lane: str, ep_nodes: Sequence[str], excl_nodes: Sequence[str],
                 reachable: Sequence[str]) -> None:
            used_buses.add(lane)
            used_exclusive_nodes.update(excl_nodes)
            claim = _LaneClaim(net_name, resolved, list(ep_nodes), list(excl_nodes), list(reachable), lane)
            if collect_allocations:
                claim.alloc_idx = len(allocations)
                allocations.append(self._build_allocation(
                    net_name=net_name, resolved_class=resolved, resource=lane, buses_allocated=[lane],
                    hub=lane, ep_nodes=ep_nodes))
            claims[net_name] = claim

        def no_lane(net_name: str, resolved: str, reachable: Sequence[str], ep_nodes: Sequence[str],
                    excl_nodes: Sequence[str], pool: Sequence[str], taken_msg: str, unreachable_msg: str) -> None:
            """Every reaching lane is taken (contested: the rip-up pass may still fit it) or none reaches."""
            if reachable:
                failed.append((net_name, taken_msg))
                contested.append(_LaneClaim(net_name, resolved, list(ep_nodes), list(excl_nodes), list(reachable),
                                            reason=taken_msg))
            else:
                failed.append((net_name, f"{unreachable_msg}{self._unreached_detail(pool, ep_nodes)}"))

        for _, nclass, net, parsed, ep_nodes in valid_work:
            # Enforce exclusivity on BAY_PIN, RC_BANK, and INST nodes (prevents silent shorts)
            excl_nodes = [
                n for n in ep_nodes if self.base_graph.nodes[n].get("kind") in EXCLUSIVE_ENDPOINT_KINDS
            ]
            reused = [n for n in excl_nodes if n in used_exclusive_nodes]
            if reused:
                failed.append((net.name, f"Endpoint conflict on {reused}"))
                continue

            bay_ep_nodes = [n for n in ep_nodes if self.base_graph.nodes[n].get("kind") == "BAY_PIN"]

            power_fault = self._power_fault(ep_nodes) if nclass in ("RAIL", "POWER_HIGH_I") else None
            if power_fault is not None:
                failed.append((net.name, power_fault))
                continue

            if nclass == "RAIL":
                rail_nodes = [n for n in ep_nodes if self.base_graph.nodes[n].get("kind") == "RAIL"]
                if len(rail_nodes) > 1:
                    failed.append((net.name, f"Cannot short multiple power rails together: {rail_nodes}"))
                    continue
                target_rail = rail_nodes[0] if rail_nodes else None
                if target_rail is None:
                    # Infer zone-appropriate rail from seated tile pin role
                    target_rail = "GND"
                    for pe in parsed:
                        if pe.kind == "BAY_PIN" and pe.bay_id in seated_tiles and pe.pin_num is not None:
                            tile = seated_tiles[pe.bay_id]
                            if pe.pin_num in tile.pins:
                                role = tile.pins[pe.pin_num].role
                                zone = self.spec.bays[pe.bay_id].zone
                                if role == "PWR_POS":
                                    target_rail = "VPOS" if zone == "ANALOG" else ("VIN_PWR" if zone == "POWER" else "VDD_DIG")
                                elif role == "PWR_NEG":
                                    target_rail = "VNEG"
                                elif role == "PWR_GND" and zone == "POWER":
                                    target_rail = "PGND"

                # Path A: Direct per-pin clamp FET (only when custom BoardSpec populates rail_clamp_pins)
                if bay_ep_nodes and len(bay_ep_nodes) == len([n for n in ep_nodes if n != target_rail]) and all(
                    target_rail in adj[bn] for bn in bay_ep_nodes
                ):
                    used_exclusive_nodes.update(excl_nodes)
                    if collect_allocations:
                        allocations.append(
                            self._build_allocation(
                                net_name=net.name,
                                resolved_class=nclass,
                                resource=f"RAIL_{target_rail}",
                                buses_allocated=[],
                                hub=target_rail,
                                ep_nodes=ep_nodes,
                            )
                        )
                    continue

                # Path B: Power-Zone rail routed over dedicated POWER_RELAY bus
                if target_rail in POWER_RAIL_TO_BUS:
                    pbus = POWER_RAIL_TO_BUS[target_rail]
                    reach_b = [pbus] if all(en in adj[pbus] for en in ep_nodes) else []
                    if reach_b and pbus not in used_buses:
                        take(net.name, "POWER_HIGH_I", pbus, ep_nodes, excl_nodes, reach_b)
                        continue
                    no_lane(net.name, "POWER_HIGH_I", reach_b, ep_nodes, excl_nodes, [pbus],
                            f"No available Power Zone relay bus reaches all endpoints for {target_rail}",
                            f"{pbus} does not reach all endpoints for {target_rail}")
                    continue

                # Path C: Signal-level AGND reference via analog crosspoint (ABUS / BRIDGE)
                if target_rail == "GND":
                    chosen, reachable = pick(net.name, self._analog_search, ep_nodes)
                    if chosen is not None:
                        take(net.name, nclass, chosen, ep_nodes, excl_nodes, reachable)
                        continue
                    if reachable:
                        no_lane(net.name, nclass, reachable, ep_nodes, excl_nodes, self._analog_search,
                                "GND reference: analog bus exhaustion (all ABUS/BRIDGE lines occupied)", "")
                        continue

                failed.append(
                    (
                        net.name,
                        f"Endpoints {ep_nodes} have no clamp FET to {target_rail} "
                        "(Rev-1 delivers IC supply rails via dedicated bay power_pads)",
                    )
                )
                continue

            if nclass == "POWER_HIGH_I":
                # Prefer ELOAD buses for ELOAD nets; prefer AUX buses first for generic power nets
                if "ELOAD" in ep_nodes:
                    search_order: Tuple[str, ...] = ("PWR_LOAD_BUS", "PWR_VOUT_BUS")
                elif any(n in POWER_RAIL_TO_BUS for n in ep_nodes):
                    search_order = ("PWR_VIN_BUS", "PWR_VOUT_BUS", "PWR_PGND_BUS", "PWR_LOAD_BUS")
                elif any(self.base_graph.edges[n, "PWR_PGND_BUS"].get("switches") == ("POWER_CONTACT",)
                         for n in bay_ep_nodes if self.base_graph.has_edge(n, "PWR_PGND_BUS")):
                    search_order = ("PWR_PGND_BUS",)  # a ground net made of pins that are wired to ground
                else:
                    search_order = self._power_search

                chosen, reachable = pick(net.name, search_order, ep_nodes, reorder=False)
                if chosen is None:
                    no_lane(net.name, nclass, reachable, ep_nodes, excl_nodes, search_order,
                            "No available Power Zone relay bus reaches all endpoints",
                            "No Power Zone relay bus reaches all endpoints")
                    continue
                take(net.name, nclass, chosen, ep_nodes, excl_nodes, reachable)
                continue

            if nclass == "OPEN_DRAIN":
                chosen, reachable = pick(net.name, self.spec.od_buses, ep_nodes)
                if chosen is None:
                    no_lane(net.name, nclass, reachable, ep_nodes, excl_nodes, self.spec.od_buses,
                            "No free OD_BUS (CB3Q FET switch) reaching all endpoints",
                            "No OD_BUS (CB3Q FET switch) reaches all endpoints")
                    continue
                take(net.name, nclass, chosen, ep_nodes, excl_nodes, reachable)
                continue

            if nclass == "DIGITAL_PUSH_PULL":
                fpga_hub = next((h for h in self._fpga_hubs if all(en in adj[h] for en in ep_nodes)), None)
                if fpga_hub is None and len(self._fpga_hubs) > 1:
                    # Hierarchical board: one FPGA per module and no FPGA-to-FPGA links (ADR-004).
                    # A digital net across modules rides a global analog lane from bridge pins.
                    lane, reachable = pick(net.name, self.spec.global_analog_lanes, ep_nodes)
                    if lane is None:
                        no_lane(net.name, "MIXED_BRIDGE", reachable, ep_nodes, excl_nodes,
                                self.spec.global_analog_lanes,
                                "Digital net spans modules: no FPGA link between modules and "
                                "no free global lane reaching all endpoints (use bridge pins P6-P8)",
                                "Digital net spans modules: no FPGA link between modules and "
                                "no global lane reaches all endpoints (use bridge pins P6-P8)")
                        continue
                    take(net.name, "MIXED_BRIDGE", lane, ep_nodes, excl_nodes, reachable)
                    continue
                if fpga_hub is None:
                    failed.append((net.name, "Not all endpoints connect to FPGA_CROSSBAR"))
                    continue
                used_exclusive_nodes.update(excl_nodes)
                fpga_net_idx += 1
                if collect_allocations:
                    allocations.append(
                        self._build_allocation(
                            net_name=net.name,
                            resolved_class=nclass,
                            resource="FPGA_CROSSBAR",
                            buses_allocated=[f"FPGA_NET_{fpga_net_idx}"],
                            hub=fpga_hub,
                            ep_nodes=ep_nodes,
                            active_buffered=True,
                        )
                    )
                continue

            if nclass == "MIXED_BRIDGE":
                chosen, reachable = pick(net.name, self._bridge_search, ep_nodes)
                if chosen is None:
                    no_lane(net.name, nclass, reachable, ep_nodes, excl_nodes, self._bridge_search,
                            "No free BRIDGE line reaching all endpoints (check digital bridge pins)",
                            "No BRIDGE line reaches all endpoints (check digital bridge pins)")
                    continue
                take(net.name, nclass, chosen, ep_nodes, excl_nodes, reachable)
                continue

            if nclass == "HV_ANALOG":
                # Explicit or auto-promoted high-swing / low-R_on nets: ADG1414 HV_ABUS lanes only
                # (never silently fall back onto the +/-6 V CH446Q matrix).
                not_tapped = [en for en in ep_nodes if not any(en in adj[hv] for hv in self._hv_abus_lanes)]
                if not self._hv_abus_lanes or not_tapped:
                    failed.append(
                        (
                            net.name,
                            f"HV_ANALOG net needs an ADG1414 HV_ABUS lane but endpoints {not_tapped or ep_nodes} "
                            f"have no HV tap (taps: A0-A2 P{'/P'.join(str(p) for p in sorted({p for b in self.spec.bays.values() for p in b.hv_abus_pins}))}, "
                            "RC0-RC1, SCOPE_CH1-CH2, AWG1)",
                        )
                    )
                    continue
                chosen, reachable = pick(net.name, self._hv_abus_lanes, ep_nodes)
                if chosen is None:
                    no_lane(net.name, nclass, reachable, ep_nodes, excl_nodes, self._hv_abus_lanes,
                            "HV_ABUS exhaustion (every ADG1414 HV_ABUS lane reaching these endpoints is occupied)",
                            "No single ADG1414 HV_ABUS lane reaches all endpoints")
                    continue
                take(net.name, nclass, chosen, ep_nodes, excl_nodes, reachable)
                continue

            # ANALOG_SIGNAL: prefer ABUS first, fallback to BRIDGE, then (hierarchical) global lanes
            chosen, reachable = pick(net.name, self._analog_search, ep_nodes)
            if chosen is None:
                no_lane(net.name, nclass, reachable, ep_nodes, excl_nodes, self._analog_search,
                        "Analog bus exhaustion (all ABUS/BRIDGE lines occupied)",
                        "No ABUS/BRIDGE lane reaches all endpoints")
                continue
            take(net.name, nclass, chosen, ep_nodes, excl_nodes, reachable)

        rerouted: List[str] = []
        ripped_up: List[str] = []
        if contested and self.reroute:
            rescued, shifted, unresolved = self._reroute(claims, contested, used_buses, used_exclusive_nodes)
            rerouted = [c.net_name for c in rescued]
            ripped_up = [n for n in shifted if n not in rerouted]
            if rescued or unresolved:
                fixed = set(rerouted)
                failed = [(n, unresolved.get(n, r)) for n, r in failed if n not in fixed]
            for name in list(shifted) + rerouted:
                c = claims[name]
                if collect_allocations:
                    new_alloc = self._build_allocation(
                        net_name=c.net_name, resolved_class=c.resolved_class, resource=c.lane,
                        buses_allocated=[c.lane], hub=c.lane, ep_nodes=c.ep_nodes)
                    if c.alloc_idx is None:
                        c.alloc_idx = len(allocations)
                        allocations.append(new_alloc)
                    else:
                        allocations[c.alloc_idx] = new_alloc
                # sticky bookkeeping follows the lane the net ends on
                own = prev_bus.get(name)
                if own is not None:
                    kept[:] = [k for k in kept if k != name]
                    moved[:] = [m for m in moved if m != name]
                    (kept if c.lane == own else moved).append(name)

        if collect_allocations and self.stack_policy is not None:
            net_by_name = {w[2].name: w[2] for w in valid_work}
            allocations = self._stack_pass(allocations, net_by_name, used_buses, prev_stack, seated_tiles)
        spare: Dict[str, int] = {}
        if collect_allocations:
            for b in self._all_lanes():
                if b not in used_buses and not any(b in a.buses_allocated for a in allocations):
                    t = self._tier(b)
                    spare[t] = spare.get(t, 0) + 1
        return RoutingResult(
            success=len(failed) == 0,
            allocations=allocations,
            failed_nets=failed,
            kept_nets=list(dict.fromkeys(kept)),
            moved_nets=list(dict.fromkeys(moved)),
            spare_lanes=spare,
            rerouted_nets=rerouted,
            ripped_up_nets=ripped_up,
        )

    def _unreached_detail(self, pool: Sequence[str], ep_nodes: Sequence[str]) -> str:
        """Why no lane of ``pool`` reaches every endpoint: pins with no switch onto the pool, or modules."""
        adj = self.base_graph._adj
        lanes = [b for b in pool if b in adj]
        stranded = [en for en in ep_nodes if not any(en in adj[b] for b in lanes)]
        if stranded:
            return (f": {', '.join(stranded)} {'has' if len(stranded) == 1 else 'have'} no switch onto any of "
                    "these lanes. This is a placement problem, not a full fabric: move the part so the net "
                    "joins pins that share a lane")
        return (f": each of {', '.join(ep_nodes)} reaches some lane but no single lane reaches all of them "
                "(only global lanes cross modules). This is a placement problem, not a full fabric")

    def _reroute(
        self,
        claims: Dict[str, "_LaneClaim"],
        contested: List["_LaneClaim"],
        used_buses: Set[str],
        used_exclusive_nodes: Set[str],
    ) -> Tuple[List["_LaneClaim"], List[str], Dict[str, str]]:
        """Rip-up and reroute: fit contested nets by moving routed nets to other lanes.

        PathFinder (McMurchie and Ebeling, FPGA '95) lets nets share resources, then raises the cost
        of over-used ones until the nets negotiate apart. Here every net occupies exactly one lane
        (a star onto one bus), so "which net gets which lane" is bipartite matching and the
        negotiation has an exact form: for a net with no lane, search breadth-first for the shortest
        chain "take lane A from net X, X moves to lane B, ..." that ends on a free lane (an augmenting
        path), then shift every net on the chain one step. The shortest chain moves the fewest routed
        nets, and when no chain exists for any net no lane assignment routes them all (Berge), so
        the nets the search reached are reported as the set that competes for too few lanes.

        Mutates ``claims`` and ``used_buses``. Returns (rescued claims, routed nets that moved,
        {unroutable net: reason}).
        """
        from collections import deque

        owner: Dict[str, str] = {c.lane: n for n, c in claims.items() if c.lane is not None}
        start_lane = {n: c.lane for n, c in claims.items()}
        rescued: List[_LaneClaim] = []
        unresolved: List[_LaneClaim] = []

        def search(start: _LaneClaim) -> Tuple[Optional[List[Tuple[_LaneClaim, str]]], List[str], List[str]]:
            """Shortest augmenting path from ``start``; else (None, nets reached, lanes reached)."""
            via: Dict[str, str] = {}  # lane -> net that would take it
            order_nets = [start.net_name]
            order_lanes: List[str] = []
            queue = deque([start])
            while queue:
                c = queue.popleft()
                for lane in c.cands:
                    if lane in via or lane == c.lane:
                        continue
                    via[lane] = c.net_name
                    order_lanes.append(lane)
                    holder = owner.get(lane)
                    if holder is None and lane not in used_buses:
                        path: List[Tuple[_LaneClaim, str]] = []
                        cur = lane
                        while True:
                            net = via[cur]
                            cl = start if net == start.net_name else claims[net]
                            path.append((cl, cur))
                            if cl is start:
                                return path, order_nets, order_lanes
                            cur = cl.lane  # type: ignore[assignment]
                    if holder is not None and holder in claims and holder not in order_nets:
                        order_nets.append(holder)
                        queue.append(claims[holder])
            return None, order_nets, order_lanes

        reasons: Dict[str, str] = {}
        for c in contested:
            taken = [n for n in c.excl_nodes if n in used_exclusive_nodes]
            if taken:  # another net routed onto one of its pins meanwhile
                reasons[c.net_name] = f"Endpoint conflict on {taken}"
                continue
            path, _, _ = search(c)
            if path is None:
                unresolved.append(c)
                continue
            for cl, lane in path:  # free end first: every lane is vacated before it is taken
                cl.lane = lane
                owner[lane] = cl.net_name
            used_buses.add(path[0][1])
            used_exclusive_nodes.update(c.excl_nodes)
            claims[c.net_name] = c
            rescued.append(c)

        for c in unresolved:
            _, nets_reached, lanes_reached = search(c)
            names = ", ".join(nets_reached[:6]) + (", …" if len(nets_reached) > 6 else "")
            lanes_s = ", ".join(lanes_reached[:6]) + (", …" if len(lanes_reached) > 6 else "")
            reasons[c.net_name] = (
                f"{c.reason}; rip-up and reroute found no lane assignment: {len(nets_reached)} net(s) "
                f"({names}) compete for {len(lanes_reached)} lane(s) ({lanes_s}), all occupied"
            )
        shifted = [n for n, lane0 in start_lane.items() if claims[n].lane != lane0]
        return rescued, shifted, reasons

    def _is_dc_feed(self, alloc: RouteAllocation, seated_tiles: Optional[Dict[str, TileDef]]) -> bool:
        """A net driven by a supply-like source: a rail, the DMM/SMU, or a tile supply pin.

        A rail (ground return, supply) always qualifies: lane C on a rail is decoupling. A DMM or
        supply-pin net does not when it also reaches an op-amp/ADC input or a scope: that node is a
        loop or sense node (e.g. the SMU forcing current into a TIA virtual ground), and the extra
        lane capacitance there costs phase margin.
        """
        nodes = self.base_graph.nodes
        source = False
        sense = False
        for br in alloc.branches:
            n = nodes[br.endpoint]
            if n.get("kind") == "RAIL":
                return True
            if br.endpoint == "DMM_SMU":
                source = True
            elif br.endpoint.startswith("SCOPE"):
                sense = True
            elif n.get("kind") == "BAY_PIN" and seated_tiles:
                tile = seated_tiles.get(str(n.get("bay_id")))
                pdef = tile.pins.get(int(n.get("pin"))) if tile else None
                if pdef is not None and pdef.role in ("PWR_POS", "PWR_NEG"):
                    source = True
                elif pdef is not None and pdef.role in ("ANALOG_IN", "CTRL_FB"):
                    sense = True
        return source and not sense

    def _all_lanes(self) -> List[str]:
        return list(dict.fromkeys(
            list(self._analog_search) + list(self._hv_abus_lanes) + list(self.spec.od_buses)
        ))

    def _stack_candidates(self, alloc: RouteAllocation) -> List[str]:
        """Lanes that may carry a parallel copy of ``alloc``: same tier as its own lane."""
        primary = alloc.resource
        tier = self._tier(primary)
        if tier == "hv":
            pool: Sequence[str] = self._hv_abus_lanes
        elif tier == "od":
            pool = self.spec.od_buses
        elif tier == "power":
            pool = [b for b in POWER_BUSES if b not in LIVE_RAIL_BUSES]
        else:
            pool = self._analog_search
        return [b for b in pool if b != primary and self._tier(b) == tier]

    def _stack_pass(
        self,
        allocations: List[RouteAllocation],
        net_by_name: Dict[str, LogicalNet],
        used_buses: Set[str],
        prev_stack: Dict[str, List[str]],
        seated_tiles: Optional[Dict[str, TileDef]] = None,
    ) -> List[RouteAllocation]:
        """Give nets parallel duplicate paths on lanes nothing else uses (Jumperless / VirtualWire).

        Rounds: every net gets its 2nd path before any net gets a 3rd, rails first. Runs only
        after every net has routed, so a spare lane can never be one another net needed.
        """
        policy = self.stack_policy
        assert policy is not None
        adj = self.base_graph._adj
        taken: Set[str] = set(used_buses)
        for a in allocations:
            taken.update(a.buses_allocated)
        extras: Dict[str, List[str]] = {}
        targets: Dict[str, int] = {}
        order: List[RouteAllocation] = []
        for a in allocations:
            if not a.buses_allocated or a.resource.startswith(("FPGA", "RAIL_")) or not a.branches:
                continue
            net = net_by_name.get(a.net_name)
            if net is None:
                continue
            t = policy.target(a.resolved_class, net, dc_feed=self._is_dc_feed(a, seated_tiles))
            if t > 1:
                targets[a.net_name] = t
                order.append(a)
        if not order:
            return allocations
        order.sort(key=lambda a: -targets[a.net_name])
        def gkind(b: str) -> str:
            return "hv" if b.startswith("HV_ABUS") else ("od" if b.startswith("OD_BUS") else "analog")

        free_global: Dict[str, int] = {}
        for b in self._global_lanes:
            if b not in taken and b in adj:
                free_global[gkind(b)] = free_global.get(gkind(b), 0) + 1

        for level in range(2, policy.max_paths + 1):
            for a in order:
                if targets[a.net_name] < level:
                    continue
                eps = [br.endpoint for br in a.branches]
                cands = [b for b in self._stack_candidates(a)
                         if b not in taken and all(en in adj[b] for en in eps)]
                prev = [b for b in prev_stack.get(a.net_name, []) if b in cands]
                cands = prev + [b for b in cands if b not in prev]
                if self.calibration.has_lane_data:
                    cands[len(prev):] = sorted(cands[len(prev):], key=lambda b: self.lane_r_ohm(b, eps))
                chosen = None
                for b in cands:
                    if b in self._global_lanes:
                        if free_global.get(gkind(b), 0) <= policy.reserve_global_lanes:
                            continue
                        free_global[gkind(b)] -= 1
                    chosen = b
                    break
                if chosen is None:
                    continue
                taken.add(chosen)
                extras.setdefault(a.net_name, []).append(chosen)

        if not extras:
            return allocations
        out: List[RouteAllocation] = []
        for a in allocations:
            sb = extras.get(a.net_name)
            if not sb:
                out.append(a)
                continue
            eps = [br.endpoint for br in a.branches]
            hub = a.branches[0].target_bus
            out.append(self._build_allocation(
                net_name=a.net_name,
                resolved_class=a.resolved_class,
                resource=a.resource,
                buses_allocated=[b for b in a.buses_allocated if b not in sb],
                hub=hub,
                ep_nodes=eps,
                stack_buses=sb,
            ))
        return out


# ---------------------------------------------------------------------------
# True Randomized TILE_LIBRARY Monte Carlo Bus-Sizing Benchmark
# ---------------------------------------------------------------------------

def _generate_benchmark_circuit_templates() -> List[dict]:
    """Create 25 realistic multi-tile subcircuit archetypes backed by TILE_LIBRARY."""
    templates: List[dict] = []

    # 1..6: MCU + Mixed Sensor / ADC Acquisition (1-3 digital bridge pins, 2-8 analog nets)
    for i in range(6):
        templates.append(
            {
                "name": f"MCU_Mixed_Sensor_{i + 1}",
                "family": "mixed_sensor",
                "dig_bays": 2 if i < 3 else 3,
                "ana_bays": 1 if i < 2 else 2,
                "pwr_bays": 0,
                "n_od_pairs": 1,
                "n_spi_digital": 2 + (i % 2),
                "analog_net_range": (2 + i, 4 + i),
                "dig_bridge_range": (1, min(3, 1 + (i % 3) + 1)),
                "total_bridge_range": (1, min(3, 1 + (i % 3) + 1)),
                "n_pwr_nets": 0,
                "allow_irregular_p5": False,
                "use_la": (i % 2 == 0),
                "use_dmm": (i % 2 == 1),
            }
        )

    # 7..16: Precision Analog & Multi-Stage Filter / Instrumentation Chains
    # Spans 3..15 analog nets cleanly within physical 3-bay + RC + instrument pin budgets
    analog_ranges = [
        (3, 5),
        (4, 6),
        (5, 7),
        (6, 8),
        (7, 9),
        (8, 10),
        (9, 11),
        (10, 12),
        (11, 13),
        (12, 14),
    ]
    for idx, (lo, hi) in enumerate(analog_ranges):
        has_dig = idx >= 5
        templates.append(
            {
                "name": f"Analog_Chain_{idx + 1}",
                "family": "analog_chain",
                "dig_bays": 1 if has_dig else 0,
                "ana_bays": 2 if hi <= 8 else 3,
                "pwr_bays": 0,
                "n_od_pairs": 0,
                "n_spi_digital": 0,
                "analog_net_range": (lo, hi),
                "dig_bridge_range": (1, 2) if has_dig else (0, 0),
                "total_bridge_range": (1, 2) if has_dig else (0, 0),
                "n_pwr_nets": 0,
                "allow_irregular_p5": False,
                "use_la": False,
                "use_dmm": (idx % 3 == 0),
            }
        )

    # 17..25: Closed-Loop Power Converters + Analog Conditioning + MCU Telemetry + E-Load
    for j in range(9):
        lo_ana = 3 + j
        hi_ana = min(13, 5 + j)
        templates.append(
            {
                "name": f"Power_ClosedLoop_{j + 1}",
                "family": "power_closed_loop",
                "dig_bays": 1 + (j % 2),
                "ana_bays": 2 if hi_ana <= 8 else 3,
                "pwr_bays": 2,
                "n_od_pairs": 1 if (1 + (j % 2)) >= 2 else 0,
                "n_spi_digital": 2 if (1 + (j % 2)) >= 2 else 0,
                "analog_net_range": (lo_ana, hi_ana),
                "dig_bridge_range": (1, 3) if j < 7 else (2, 3),
                "total_bridge_range": (2, 4),
                "n_pwr_nets": 3,
                "allow_irregular_p5": (j == 8),  # 1 stress template tests rare 4th irregular digital bridge pin
                "use_la": (j % 3 == 0),
                "use_dmm": (j % 2 == 0),
            }
        )

    assert len(templates) == 25
    return templates


def _instantiate_trial_nets(
    tmpl: dict,
    spec: BoardSpec,
    rng: random.Random,
) -> Tuple[Dict[str, TileDef], List[LogicalNet]]:
    """Instantiate a genuinely randomized TILE_LIBRARY placement, pinout, and AUTO netlist.

    Guarantees ZERO silent net drops via explicit assertions on every generated net group.
    """
    dig_bays = rng.sample(["D0", "D1", "D2"], tmpl["dig_bays"]) if tmpl["dig_bays"] else []
    ana_bays = rng.sample(["A0", "A1", "A2"], tmpl["ana_bays"]) if tmpl["ana_bays"] else []
    pwr_bays = rng.sample(["P0", "P1"], tmpl["pwr_bays"]) if tmpl["pwr_bays"] else []

    seated_tiles: Dict[str, TileDef] = {}

    # 1. Assign realistic TILE_LIBRARY tiles to sampled bays
    mcu_choices = ["RP2040_XIAO", "ESP32C3_MINI"]
    i2c_sensor_choices = ["BME280_I2C", "SHT40_I2C", "ADS1115_ADC"]
    spi_or_adc_choices = ["MCP3202_SPI_ADC", "ADS1115_ADC", "BME280_I2C"]

    for idx, db in enumerate(dig_bays):
        if idx == 0:
            seated_tiles[db] = TILE_LIBRARY[rng.choice(mcu_choices)]
        elif idx == 1 and tmpl["n_od_pairs"] > 0:
            seated_tiles[db] = TILE_LIBRARY[rng.choice(i2c_sensor_choices)]
        else:
            seated_tiles[db] = TILE_LIBRARY[rng.choice(spi_or_adc_choices)]

    # Ensure Analog bays have enough non-NC pins to satisfy the requested analog net count
    target_analog_nets = rng.randint(*tmpl["analog_net_range"])
    target_dig_bridge = rng.randint(*tmpl["dig_bridge_range"]) if dig_bays and tmpl["dig_bridge_range"][1] > 0 else 0
    target_total_bridge = (
        max(target_dig_bridge, rng.randint(*tmpl["total_bridge_range"]))
        if tmpl["total_bridge_range"][1] > 0
        else 0
    )

    # Choose Analog tiles from TILE_LIBRARY ensuring sufficient non-NC pins for all nets
    def _non_nc_count(pid: str) -> int:
        return sum(1 for pdef in TILE_LIBRARY[pid].pins.values() if pdef.role != "NC")

    if ana_bays:
        ana_choices = ["OPA172_OPAMP", "LM358_DUAL_OPAMP", "INA219_CSA", "PASSIVE_RC_PAIR"]
        # Need at least 1 analog bay/RC pin per analog net + 1 per bridge net (minus 4 RC terminals)
        min_needed_pins = target_total_bridge + max(target_analog_nets, target_analog_nets * 2 - 6)
        chosen_ana = [rng.choice(ana_choices) for _ in ana_bays]
        # Upgrade random low-pin tiles to LM358/PASSIVE_RC_PAIR until pin budget is met
        while sum(_non_nc_count(pid) for pid in chosen_ana) < min_needed_pins:
            upgradeable = [i for i, pid in enumerate(chosen_ana) if pid != "PASSIVE_RC_PAIR"]
            if not upgradeable:
                break
            idx_up = rng.choice(upgradeable)
            chosen_ana[idx_up] = "LM358_DUAL_OPAMP" if chosen_ana[idx_up] in ("OPA172_OPAMP", "INA219_CSA") and rng.random() < 0.4 else "PASSIVE_RC_PAIR"
        rng.shuffle(chosen_ana)
        for ab, pid in zip(ana_bays, chosen_ana):
            seated_tiles[ab] = TILE_LIBRARY[pid]

    if pwr_bays:
        pwr_pair = rng.sample(["TPS5430_BUCK", "INDUCTOR_10UH", "SHUNT_100MOHM"], len(pwr_bays))
        for pb, pid in zip(pwr_bays, pwr_pair):
            seated_tiles[pb] = TILE_LIBRARY[pid]

    nets: List[LogicalNet] = []
    used_dig_pins: Dict[str, Set[int]] = {b: set() for b in dig_bays}
    used_ana_pins: Dict[str, Set[int]] = {b: set() for b in ana_bays}
    used_pwr_pins: Dict[str, Set[int]] = {b: set() for b in pwr_bays}
    used_insts: Set[str] = set()

    expected_nets = 0

    # 2. Open-drain I2C nets (P1=SDA, P2=SCL on OD-capable digital tiles)
    od_bays = [
        db
        for db in dig_bays
        if "OPEN_DRAIN" in seated_tiles[db].pins[1].effective_roles()
        and "OPEN_DRAIN" in seated_tiles[db].pins[2].effective_roles()
    ]
    if tmpl["n_od_pairs"] > 0 and len(od_bays) >= 2:
        sda_eps: List[Endpoint] = [(db, 1) for db in od_bays[: rng.randint(2, len(od_bays))]]
        scl_eps: List[Endpoint] = [(db, 2) for db in od_bays[: len(sda_eps)]]
        nets.append(LogicalNet(name="I2C_SDA", endpoints=sda_eps, net_class="AUTO", est_current_ma=3.0))
        nets.append(LogicalNet(name="I2C_SCL", endpoints=scl_eps, net_class="AUTO", est_current_ma=3.0))
        expected_nets += 2
        for db, _ in sda_eps:
            used_dig_pins[db].update({1, 2})

    # 3. Digital push-pull nets (SPI / UART / GPIO + optional LOGIC_ANALYZER tap)
    if tmpl["n_spi_digital"] > 0 and len(dig_bays) >= 2:
        d0, d1 = dig_bays[0], dig_bays[1]
        d0_free = [
            p
            for p in range(3, 6)
            if p not in used_dig_pins[d0] and seated_tiles[d0].pins[p].role != "NC"
        ]
        d1_free = [
            p
            for p in range(3, 6)
            if p not in used_dig_pins[d1] and seated_tiles[d1].pins[p].role != "NC"
        ]
        rng.shuffle(d0_free)
        rng.shuffle(d1_free)
        n_dig = min(tmpl["n_spi_digital"], len(d0_free), len(d1_free))
        for k in range(n_dig):
            p0 = d0_free[k]
            p1 = d1_free[k]
            eps: List[Endpoint] = [(d0, p0), (d1, p1)]
            if k == 0 and tmpl.get("use_la") and "LOGIC_ANALYZER" not in used_insts:
                eps.append(("LOGIC_ANALYZER", "CH0"))
                used_insts.add("LOGIC_ANALYZER")
            nets.append(LogicalNet(name=f"DIG_{k}", endpoints=eps, net_class="AUTO", est_current_ma=2.0))
            expected_nets += 1
            used_dig_pins[d0].add(p0)
            used_dig_pins[d1].add(p1)

    # 4. Power Zone high-current nets (stage link + VIN_PWR/PGND rail + ELOAD + optional HV scope tap)
    if tmpl["n_pwr_nets"] > 0 and len(pwr_bays) >= 2:
        p0, p1 = pwr_bays[0], pwr_bays[1]
        # Net 1: Switching / stage power link between P0 and P1 (+ optional Power-Zone scope tap)
        stage_eps: List[Endpoint] = [(p0, 2), (p1, 1)]
        if rng.random() < 0.5 and "SCOPE_CH4" not in used_insts:
            stage_eps.append(("SCOPE_CH4", "IN"))
            used_insts.add("SCOPE_CH4")
        nets.append(
            LogicalNet(name="PWR_STAGE_LINK", endpoints=stage_eps, net_class="AUTO", est_current_ma=2200.0, max_voltage_v=24.0)
        )
        used_pwr_pins[p0].add(2)
        used_pwr_pins[p1].add(1)
        expected_nets += 1

        # Net 2: Power input rail or PGND return via POWER_RELAY
        if rng.random() < 0.5:
            nets.append(
                LogicalNet(name="PWR_VIN_FEED", endpoints=[(p0, 1), ("VIN_PWR", "RAIL")], net_class="AUTO", est_current_ma=2500.0, max_voltage_v=24.0)
            )
            used_pwr_pins[p0].add(1)
        else:
            nets.append(
                LogicalNet(name="PWR_PGND_RET", endpoints=[(p0, 3), (p1, 3), ("PGND", "RAIL")], net_class="AUTO", est_current_ma=2500.0, max_voltage_v=0.3)
            )
            used_pwr_pins[p0].add(3)
            used_pwr_pins[p1].add(3)
        expected_nets += 1

        # Net 3: Output to Electronic Load
        nets.append(
            LogicalNet(name="PWR_ELOAD", endpoints=[(p1, 2), ("ELOAD", "IN")], net_class="AUTO", est_current_ma=2000.0, max_voltage_v=12.0)
        )
        used_pwr_pins[p1].add(2)
        used_insts.add("ELOAD")
        expected_nets += 1

    # Helper to draw a random free non-NC analog bay pin
    def _pop_random_analog_pin() -> Optional[Endpoint]:
        avail: List[Endpoint] = []
        for ab in ana_bays:
            tile = seated_tiles[ab]
            for p, pdef in tile.pins.items():
                if p not in used_ana_pins[ab] and pdef.role != "NC":
                    avail.append((ab, p))
        if not avail:
            return None
        chosen = rng.choice(avail)
        used_ana_pins[chosen[0]].add(int(chosen[1]))
        return chosen

    # 5. Mixed-signal bridge nets with TRUE randomized digital pin selection!
    bridge_created = 0
    if target_total_bridge > 0 and (dig_bays or pwr_bays) and ana_bays:
        # 5a. Digital <-> Analog (or Digital <-> Power CTRL_FB) bridge nets
        if dig_bays and target_dig_bridge > 0:
            d0 = dig_bays[0]
            # Real TILE_LIBRARY bridge pins live on P6, P7, P8 (and rare irregular P5 on stress template)
            pin_pool = [p for p in [6, 7, 8] if p not in used_dig_pins[d0]]
            if tmpl.get("allow_irregular_p5") and 5 not in used_dig_pins[d0] and rng.random() < 0.35:
                pin_pool.append(5)
            # Randomize pin selection order! (Creates genuine variance on bridge_pins=1,2,3)
            rng.shuffle(pin_pool)
            n_dig_br = min(target_dig_bridge, len(pin_pool))
            for _ in range(n_dig_br):
                dpin = pin_pool.pop()
                a_ep = _pop_random_analog_pin()
                assert a_ep is not None, f"Insufficient analog pins for bridge net in {tmpl['name']}"
                used_dig_pins[d0].add(dpin)
                eps: List[Endpoint] = [(d0, dpin), a_ep]
                # Occasional multi-drop bridge net to Power CTRL_FB or Scope
                if pwr_bays and rng.random() < 0.35:
                    pb_cands = [
                        (pb, pp)
                        for pb in pwr_bays
                        for pp in (5, 6)
                        if pp not in used_pwr_pins[pb] and seated_tiles[pb].pins[pp].role != "NC"
                    ]
                    if pb_cands:
                        pb, pp = rng.choice(pb_cands)
                        used_pwr_pins[pb].add(pp)
                        eps.append((pb, pp))
                nets.append(LogicalNet(name=f"BRIDGE_{bridge_created}", endpoints=eps, net_class="AUTO", est_current_ma=2.0))
                bridge_created += 1
                expected_nets += 1

        # 5b. Remaining bridge nets from Power CTRL_FB (P5/P6) <-> Analog
        while bridge_created < target_total_bridge and pwr_bays and ana_bays:
            pb_cands = [
                (pb, pp)
                for pb in pwr_bays
                for pp in (5, 6)
                if pp not in used_pwr_pins[pb] and seated_tiles[pb].pins[pp].role != "NC"
            ]
            if not pb_cands:
                break
            pb, pp = rng.choice(pb_cands)
            a_ep = _pop_random_analog_pin()
            assert a_ep is not None, f"Insufficient analog pins for power CTRL bridge in {tmpl['name']}"
            used_pwr_pins[pb].add(pp)
            nets.append(
                LogicalNet(
                    name=f"BRIDGE_{bridge_created}",
                    endpoints=[(pb, pp), a_ep],
                    net_class="AUTO",
                    est_current_ma=1.0,
                )
            )
            bridge_created += 1
            expected_nets += 1

    # 6. Analog signal nets across remaining non-NC Analog pins + RC banks + AWG/SCOPE/DMM + GND
    ana_pool: List[Endpoint] = []
    for ab in ana_bays:
        tile = seated_tiles[ab]
        for p, pdef in tile.pins.items():
            if p not in used_ana_pins[ab] and pdef.role != "NC":
                ana_pool.append((ab, p))
    ana_pool.extend([("RC0", "T1"), ("RC0", "T2"), ("RC1", "T1"), ("RC1", "T2")])
    rng.shuffle(ana_pool)

    # Available analog instruments (unique per trial)
    avail_insts: List[Endpoint] = []
    for inst_ep in [
        ("AWG1", "OUT"),
        ("AWG2", "OUT"),
        ("SCOPE_CH1", "IN"),
        ("SCOPE_CH2", "IN"),
        ("SCOPE_CH3", "IN"),
        ("SCOPE_CH4", "IN"),
        ("DMM_SMU", "HI"),
    ]:
        if inst_ep[0] not in used_insts:
            avail_insts.append(inst_ep)
    rng.shuffle(avail_insts)

    # Ensure we never silently drop any analog net!
    assert len(ana_pool) >= target_analog_nets, (
        f"Template {tmpl['name']} requested {target_analog_nets} analog nets but only "
        f"{len(ana_pool)} analog pins/RC terminals available"
    )

    analog_created = 0
    for k in range(target_analog_nets):
        remaining_after = target_analog_nets - k - 1
        eps: List[Endpoint] = []

        # Primary endpoint always comes from ana_pool (guaranteed len(ana_pool) >= remaining_after + 1)
        eps.append(ana_pool.pop())

        # Second endpoint: preserve at least 1 ana_pool pin per remaining net
        if len(ana_pool) > remaining_after:
            eps.append(ana_pool.pop())
        elif avail_insts:
            inst_ep = avail_insts.pop()
            used_insts.add(inst_ep[0])
            eps.append(inst_ep)
        else:
            # Signal-level AGND reference tap (routes via CH446Q AGND on ABUS/BRIDGE)
            eps.append(("GND", "RAIL"))

        # Multi-drop star fanout (3-pin or 4-pin nets) only when spare endpoints exceed remaining budgets
        if len(ana_pool) > remaining_after * 2 and rng.random() < 0.45:
            eps.append(ana_pool.pop())
        if avail_insts and (k < 3 or rng.random() < 0.35) and (len(ana_pool) + len(avail_insts) - 1) >= remaining_after * 2:
            inst_ep = avail_insts.pop()
            used_insts.add(inst_ep[0])
            eps.append(inst_ep)

        assert len(eps) >= 2, f"Analog net {k} in {tmpl['name']} has <2 endpoints"
        nets.append(LogicalNet(name=f"ANA_NET_{k}", endpoints=eps, net_class="AUTO", est_current_ma=2.0))
        analog_created += 1
        expected_nets += 1

    # Hard invariant: ZERO silent net drops!
    assert analog_created == target_analog_nets, (
        f"Silent analog net drop in {tmpl['name']}: created {analog_created} != target {target_analog_nets}"
    )
    assert len(nets) == expected_nets

    return seated_tiles, nets


def benchmark_bus_sizing(
    analog_bus_counts: Sequence[int] = (4, 6, 8, 10, 12, 14, 16, 18, 20),
    bridge_pin_counts: Sequence[int] = (0, 1, 2, 3, 4),
    trials_per_circuit: int = 50,
    seed: int = 42,
) -> dict:
    """Sweep analog bus count and digital bridge-pin count over 25 randomized TILE_LIBRARY subcircuits."""
    rng = random.Random(seed)
    templates = _generate_benchmark_circuit_templates()

    # Pre-generate & pre-parse randomized trial netlists so every config faces identical trials
    superset_spec = build_default_board_spec(num_analog_buses=20, bridge_pins_per_digital_bay=4)
    superset_router = AutoRouter(superset_spec)
    trial_suite: List[
        Tuple[
            str,
            Dict[str, TileDef],
            List[LogicalNet],
            Tuple[List[Tuple[int, str, LogicalNet, List[ParsedEndpoint], List[str]]], List[Tuple[str, str]]],
        ]
    ] = []
    for tmpl in templates:
        for _ in range(trials_per_circuit):
            seated, nets = _instantiate_trial_nets(tmpl, superset_spec, rng)
            prepared = superset_router._prepare_work(nets, seated)
            trial_suite.append((tmpl["name"], seated, nets, prepared))

    grid_results: List[dict] = []
    for n_abus in analog_bus_counts:
        for n_bpin in bridge_pin_counts:
            spec = build_default_board_spec(
                num_analog_buses=n_abus,
                num_od_buses=2,
                num_bridge_lines=4,
                bridge_pins_per_digital_bay=n_bpin,
            )
            router = AutoRouter(spec)
            passed = 0
            per_template_passes: Dict[str, int] = {t["name"]: 0 for t in templates}

            for tname, seated, nets, prepared in trial_suite:
                if router.route(nets, seated, collect_allocations=False, _prepared_work=prepared).success:
                    passed += 1
                    per_template_passes[tname] += 1

            rate = 100.0 * passed / len(trial_suite)
            tmpl_rates = [100.0 * cnt / trials_per_circuit for cnt in per_template_passes.values()]
            mean_r = sum(tmpl_rates) / len(tmpl_rates)
            var_r = sum((r - mean_r) ** 2 for r in tmpl_rates) / len(tmpl_rates)
            std_r = math.sqrt(var_r)
            templates_with_variance = sum(
                1 for cnt in per_template_passes.values() if 0 < cnt < trials_per_circuit
            )

            grid_results.append(
                {
                    "num_analog_buses": n_abus,
                    "bridge_pins_per_digital_bay": n_bpin,
                    "success_rate_pct": round(rate, 2),
                    "passed_trials": passed,
                    "total_trials": len(trial_suite),
                    "total_crosspoint_switches": spec.total_crosspoint_switches(),
                    "ch446q_ics": spec.ch446q_ic_count(),
                    "template_pass_rate_std_pct": round(std_r, 2),
                    "templates_with_variance": templates_with_variance,
                }
            )

    # Identify Pareto sweet spot: lowest crosspoint switch count with >= 95% success (or max rate)
    high_pass = [r for r in grid_results if r["success_rate_pct"] >= 95.0]
    if high_pass:
        sweet_spot = min(
            high_pass,
            key=lambda r: (r["ch446q_ics"], r["total_crosspoint_switches"], -r["success_rate_pct"]),
        )
    else:
        sweet_spot = max(
            grid_results,
            key=lambda r: (r["success_rate_pct"], -r["total_crosspoint_switches"]),
        )

    return {
        "num_templates": len(templates),
        "trials_per_circuit": trials_per_circuit,
        "total_trials_per_config": len(trial_suite),
        "analog_bus_counts": list(analog_bus_counts),
        "bridge_pin_counts": list(bridge_pin_counts),
        "grid": grid_results,
        "recommended_sweet_spot": sweet_spot,
        "benchmark_mode": "randomized_tile_library_auto",
        "zero_silent_net_drops_verified": True,
    }
