"""Route-to-SPICE parasitic back-annotation exporter (Phase 0.5).

Translates routed ``AutoRouter`` net allocations (``RouteAllocation`` / ``RoutingResult``)
into ``ngspice``-compatible ``.subckt`` netlists whose ``R``/``C``/``L``/``t_pd`` values
match ``BoardSpec`` and ``SWITCH_MODELS`` 1-to-1:

- Passive star fabrics (``ABUS*``, ``BRIDGE*``, ``OD_BUS*``, ``PWR_*_BUS``, ``RAIL``):
  symmetric pi-branch segments (``C_pin`` -> ``R`` -> ``L`` -> ``n_hub`` -> ``C_hub``)
  incorporating active switch capacitance, pin off-state fabric ``C_oss``, optional
  instrument input capacitance, PCB bus trace capacitance, and inactive bus ``C_oss``.
- Active buffered ``FPGA_CROSSBAR`` (``DIGITAL_PUSH_PULL``):
  1:N unidirectional buffered CMOS crossbar with matched 50 Ohm transmission-line
  propagation delay (``t_pd_ns``) valid across ``.op``, ``.dc``, ``.ac``, and ``.tran``,
  plus isolated 100 Ohm IOB output stages and zero-load ``LOGIC_ANALYZER`` probe tap.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Set, Tuple, Union

from .router import Endpoint, RouteAllocation, RouteBranch, RoutingResult, parse_endpoint
from .spec import BoardSpec, TileDef, build_default_board_spec

_SPICE_IDENT_RE = re.compile(r"[^A-Za-z0-9_]+")
_MICRO_OHM_TIE: float = 1e-6
_FPGA_IOB_DRIVER_OHM: float = 30.0


def sanitize_spice_identifier(name: str) -> str:
    """Convert a router node or net name into a safe, ngspice-compatible identifier."""
    cleaned = _SPICE_IDENT_RE.sub("_", name.strip()).strip("_")
    if not cleaned:
        return "N"
    if cleaned[0].isdigit():
        cleaned = f"N_{cleaned}"
    return cleaned


def _fmt_val(value: float, suffix: str = "") -> str:
    """Format a finite non-negative float for SPICE with optional unit suffix."""
    if not math.isfinite(value) or value < 0.0:
        raise ValueError(f"SPICE parasitic value must be finite and >= 0 (got {value!r}).")
    if value == 0.0:
        return f"0{suffix}"
    return f"{value:.6g}{suffix}"


def _dedup_case_insensitive(base: str, used_lower: Set[str]) -> str:
    """Return a unique identifier under SPICE's case-insensitive namespace."""
    cand = base
    suffix = 2
    while cand.lower() in used_lower:
        cand = f"{base}_{suffix}"
        suffix += 1
    used_lower.add(cand.lower())
    return cand


def _resolve_branch_caps(
    branch: RouteBranch,
    include_instrument_loads: bool,
) -> Tuple[float, float, float]:
    """Return ``(c_switch_pf, c_off_pf, c_load_pf)`` with legacy fallback support."""
    if branch.c_switch_pf == 0.0 and branch.c_off_pf == 0.0 and branch.c_load_pf == 0.0 and branch.c_pf > 0.0:
        c_sw = float(branch.c_pf)
        c_off = 0.0
        c_load = 0.0
    else:
        c_sw = float(branch.c_switch_pf)
        c_off = float(branch.c_off_pf)
        c_load = float(branch.c_load_pf) if include_instrument_loads else 0.0
    return c_sw, c_off, c_load


def _parse_bay_pin_node(node_id: str) -> Optional[Tuple[str, int]]:
    """Parse canonical ``BAY.P<n>`` node IDs back into ``(bay_id, pin_num)``."""
    if ".P" not in node_id:
        return None
    bay_id, pin_str = node_id.rsplit(".P", 1)
    if pin_str.isdigit():
        return bay_id, int(pin_str)
    return None


def _select_fpga_driver_endpoint(
    branches: Sequence[RouteBranch],
    spec: BoardSpec,
    seated_tiles: Optional[Dict[str, TileDef]],
    driver_endpoint: Optional[Union[str, Endpoint]],
) -> str:
    """Determine the driving endpoint node ID for an active ``FPGA_CROSSBAR`` net."""
    branch_endpoints = [b.endpoint for b in branches]
    if driver_endpoint is not None:
        if isinstance(driver_endpoint, str):
            target = driver_endpoint.strip()
        else:
            target = parse_endpoint(driver_endpoint, spec).node_id
        if target not in branch_endpoints:
            raise ValueError(
                f"Specified driver_endpoint '{target}' not found in routed branches {branch_endpoints}."
            )
        return target

    if seated_tiles:
        # Priority 1: explicit primary DIG_OUT pin
        for b in branches:
            parsed = _parse_bay_pin_node(b.endpoint)
            if parsed and parsed[0] in seated_tiles and parsed[1] in seated_tiles[parsed[0]].pins:
                if seated_tiles[parsed[0]].pins[parsed[1]].role == "DIG_OUT":
                    return b.endpoint
        # Priority 2: multi-mode pin allowing DIG_OUT
        for b in branches:
            parsed = _parse_bay_pin_node(b.endpoint)
            if parsed and parsed[0] in seated_tiles and parsed[1] in seated_tiles[parsed[0]].pins:
                if "DIG_OUT" in seated_tiles[parsed[0]].pins[parsed[1]].effective_roles():
                    return b.endpoint
        # Priority 3: primary DIG_IO pin
        for b in branches:
            parsed = _parse_bay_pin_node(b.endpoint)
            if parsed and parsed[0] in seated_tiles and parsed[1] in seated_tiles[parsed[0]].pins:
                if seated_tiles[parsed[0]].pins[parsed[1]].role == "DIG_IO":
                    return b.endpoint

    for b in branches:
        if b.endpoint != "LOGIC_ANALYZER":
            return b.endpoint
    return branches[0].endpoint


@dataclass
class SpiceSubcktExport:
    """Back-annotated SPICE ``.subckt`` export for a single routed ``RouteAllocation``."""

    subckt_name: str
    net_name: str
    resolved_class: str
    resource: str
    ports: List[str]
    port_map: Dict[str, str]
    ref_port: str
    total_c_pf: float
    c_bus_shunt_pf: float
    max_pair_r_ohm: float
    max_pair_l_nh: float
    t_pd_ns: float
    spice_text: str
    driver_endpoint: Optional[str] = None
    #: Passive star routes: one entry per branch resistor, for current probes
    #: (``{"endpoint", "element", "port", "inner", "r_ohm", "switches"}``; nodes are subcircuit-local).
    branch_probes: List[dict] = field(default_factory=list)
    #: Instance name in the board interconnect subcircuit (set by ``export_routing_to_spice``).
    instance_name: str = ""

    def to_dict(self) -> dict:
        return {
            "subckt_name": self.subckt_name,
            "net_name": self.net_name,
            "resolved_class": self.resolved_class,
            "resource": self.resource,
            "ports": list(self.ports),
            "port_map": dict(self.port_map),
            "ref_port": self.ref_port,
            "total_c_pf": self.total_c_pf,
            "c_bus_shunt_pf": self.c_bus_shunt_pf,
            "max_pair_r_ohm": self.max_pair_r_ohm,
            "max_pair_l_nh": self.max_pair_l_nh,
            "t_pd_ns": self.t_pd_ns,
            "driver_endpoint": self.driver_endpoint,
            "spice_text": self.spice_text,
        }


@dataclass
class SpiceBoardExport:
    """Back-annotated SPICE export for a complete multi-net ``RoutingResult``."""

    top_subckt_name: str
    ports: List[str]
    port_map: Dict[str, str]
    ref_port: str
    net_exports: List[SpiceSubcktExport] = field(default_factory=list)
    spice_text: str = ""

    def to_dict(self) -> dict:
        return {
            "top_subckt_name": self.top_subckt_name,
            "ports": list(self.ports),
            "port_map": dict(self.port_map),
            "ref_port": self.ref_port,
            "net_exports": [ne.to_dict() for ne in self.net_exports],
            "spice_text": self.spice_text,
        }


def export_route_subckt(
    allocation: RouteAllocation,
    spec: Optional[BoardSpec] = None,
    *,
    seated_tiles: Optional[Dict[str, TileDef]] = None,
    driver_endpoint: Optional[Union[str, Endpoint]] = None,
    include_inductance: bool = True,
    include_instrument_loads: bool = True,
    subckt_prefix: str = "tessera_net",
    subckt_name: Optional[str] = None,
    ref_port: str = "gnd_ref",
    delay_model: str = "tline",
) -> SpiceSubcktExport:
    """Generate an ``ngspice`` ``.subckt`` netlist for a single routed ``RouteAllocation``.

    ``delay_model``: how an FPGA crossbar route's propagation delay is modelled: ``tline`` (a matched
    50 Ohm transmission line, exact) or ``lumped`` (an RC with time constant ``t_pd``, for long
    mixed-signal transients where the line's breakpoints cost more than its accuracy gives).
    """
    if delay_model not in ("tline", "lumped"):
        raise ValueError("delay_model must be 'tline' or 'lumped'")
    if not allocation.branches:
        raise ValueError(
            f"RouteAllocation '{allocation.net_name}' has no RouteBranch segments; "
            "cannot back-annotate SPICE subcircuit."
        )

    board_spec = spec or build_default_board_spec()
    ref_ident = sanitize_spice_identifier(ref_port)
    sname = sanitize_spice_identifier(
        subckt_name if subckt_name is not None else f"{subckt_prefix}_{allocation.net_name}"
    )

    used_ports_lower: Set[str] = {ref_ident.lower()}
    port_map: Dict[str, str] = {}
    ordered_ports: List[str] = []
    for br in allocation.branches:
        base_port = sanitize_spice_identifier(br.endpoint)
        port_ident = _dedup_case_insensitive(base_port, used_ports_lower)
        port_map[br.endpoint] = port_ident
        ordered_ports.append(port_ident)

    # Direct per-pin rail-clamp allocations (resource == "RAIL_<target>") use the rail
    # itself as the star hub; expose it as a port so 1-branch clamp nets stay 2-port valid.
    hub_node = "n_hub"
    target_bus0 = allocation.branches[0].target_bus
    if allocation.resource == f"RAIL_{target_bus0}" and target_bus0 not in port_map:
        rail_port = _dedup_case_insensitive(sanitize_spice_identifier(target_bus0), used_ports_lower)
        port_map[target_bus0] = rail_port
        ordered_ports.append(rail_port)
        hub_node = rail_port

    all_ports = ordered_ports + [ref_ident]
    is_fpga_active = allocation.resource == "FPGA_CROSSBAR"
    probes: List[dict] = []

    lines: List[str] = [
        f"* Tessera Route-to-SPICE Back-Annotation: net={allocation.net_name} "
        f"class={allocation.resolved_class} resource={allocation.resource}",
        f"* Switches: {', '.join(allocation.switches_used) if allocation.switches_used else 'DIRECT_TIE'} | "
        f"R_series={allocation.r_series_ohm} Ohm | L_series={allocation.l_series_nh} nH | "
        f"t_pd={allocation.t_pd_ns} ns",
        f".subckt {sname} {' '.join(all_ports)}",
    ]

    selected_driver: Optional[str] = None

    if is_fpga_active:
        selected_driver = _select_fpga_driver_endpoint(
            allocation.branches,
            board_spec,
            seated_tiles,
            driver_endpoint,
        )
        drv_branch = next(b for b in allocation.branches if b.endpoint == selected_driver)
        drv_port = port_map[drv_branch.endpoint]
        c_sw_drv, c_off_drv, c_load_drv = _resolve_branch_caps(drv_branch, include_instrument_loads)
        c_pin_drv = 0.5 * c_sw_drv + c_off_drv + c_load_drv
        c_pad_drv = 0.5 * c_sw_drv
        r_drv = drv_branch.r_ohm if drv_branch.r_ohm > 0.0 else _MICRO_OHM_TIE
        l_drv = drv_branch.l_nh if include_inductance else 0.0

        lines.append(f"* Active buffered FPGA_CROSSBAR (driver={drv_branch.endpoint}, t_pd={allocation.t_pd_ns} ns)")
        if c_pin_drv > 0.0:
            lines.append(f"C_pin_drv {drv_port} {ref_ident} {_fmt_val(c_pin_drv, 'p')}")
        if l_drv > 0.0:
            lines.append(f"R_drv {drv_port} n_drv_mid {_fmt_val(r_drv)}")
            lines.append(f"L_drv n_drv_mid n_drv_pad {_fmt_val(l_drv, 'n')}")
        else:
            lines.append(f"R_drv {drv_port} n_drv_pad {_fmt_val(r_drv)}")
        if c_pad_drv > 0.0:
            lines.append(f"C_pad_drv n_drv_pad {ref_ident} {_fmt_val(c_pad_drv, 'p')}")
        lines.append(f"R_drv_sense n_drv_pad {ref_ident} 10Meg")

        if allocation.t_pd_ns > 0.0 and delay_model == "lumped":
            # Lumped RC delay: the same group delay (t_pd) at the frequencies the Sub-CCT decks look
            # at, without the transmission line. A T line fed by an ideal logic step (a behavioural
            # MCU's B-source PWM) makes ngspice take femtosecond steps at every edge, and the
            # badly conditioned matrix then glitches the large filter caps elsewhere in the deck.
            lines.append(f"E_xbar_buf n_xbar_src {ref_ident} n_drv_pad {ref_ident} 1.0")
            lines.append("R_xbar_pd n_xbar_src n_xbar_core 1k")
            lines.append(f"C_xbar_pd n_xbar_core {ref_ident} {_fmt_val(allocation.t_pd_ns, 'p')}")
        # Matched 50 Ohm transmission-line propagation delay (DC/AC/Transient exact)
        elif allocation.t_pd_ns > 0.0:
            lines.append(f"E_xbar_drv n_xbar_tx {ref_ident} n_drv_pad {ref_ident} 2.0")
            lines.append("R_xbar_zs n_xbar_tx n_xbar_in 50")
            lines.append(
                f"T_xbar_pd n_xbar_in {ref_ident} n_xbar_core {ref_ident} "
                f"Z0=50 TD={_fmt_val(allocation.t_pd_ns, 'n')}"
            )
            lines.append(f"R_xbar_zl n_xbar_core {ref_ident} 50")
        else:
            lines.append(f"E_xbar_buf n_xbar_core {ref_ident} n_drv_pad {ref_ident} 1.0")
            lines.append(f"R_xbar_zl n_xbar_core {ref_ident} 10Meg")

        branch_totals: List[float] = [c_sw_drv + c_off_drv + c_load_drv]
        rx_idx = 0
        for br in allocation.branches:
            if br.endpoint == selected_driver:
                continue
            rx_idx += 1
            rx_port = port_map[br.endpoint]
            c_sw, c_off, c_load = _resolve_branch_caps(br, include_instrument_loads)
            branch_totals.append(c_sw + c_off + c_load)

            if br.endpoint == "LOGIC_ANALYZER" or (br.r_ohm == 0.0 and not br.switches):
                lines.append(f"* Internal zero-load BRAM probe tap ({br.endpoint})")
                lines.append(f"E_la_{rx_idx} n_la_src_{rx_idx} {ref_ident} n_xbar_core {ref_ident} 1.0")
                lines.append(f"R_la_{rx_idx} n_la_src_{rx_idx} {rx_port} {_fmt_val(_MICRO_OHM_TIE)}")
                continue

            r_rx = br.r_ohm if br.r_ohm > 0.0 else _MICRO_OHM_TIE
            r_iob = min(_FPGA_IOB_DRIVER_OHM, 0.5 * r_rx)
            r_prot = max(r_rx - r_iob, _MICRO_OHM_TIE)
            c_pad_rx = 0.5 * c_sw
            c_pin_rx = 0.5 * c_sw + c_off + c_load
            l_rx = br.l_nh if include_inductance else 0.0

            lines.append(f"* Receiver IOB stage ({br.endpoint})")
            lines.append(f"E_iob_{rx_idx} n_iob_src_{rx_idx} {ref_ident} n_xbar_core {ref_ident} 1.0")
            lines.append(f"R_iob_{rx_idx} n_iob_src_{rx_idx} n_iob_pad_{rx_idx} {_fmt_val(r_iob)}")
            if c_pad_rx > 0.0:
                lines.append(f"C_pad_{rx_idx} n_iob_pad_{rx_idx} {ref_ident} {_fmt_val(c_pad_rx, 'p')}")
            if l_rx > 0.0:
                lines.append(f"R_prot_{rx_idx} n_iob_pad_{rx_idx} n_rx_mid_{rx_idx} {_fmt_val(r_prot)}")
                lines.append(f"L_rx_{rx_idx} n_rx_mid_{rx_idx} {rx_port} {_fmt_val(l_rx, 'n')}")
            else:
                lines.append(f"R_prot_{rx_idx} n_iob_pad_{rx_idx} {rx_port} {_fmt_val(r_prot)}")
            if c_pin_rx > 0.0:
                lines.append(f"C_pin_{rx_idx} {rx_port} {ref_ident} {_fmt_val(c_pin_rx, 'p')}")

        total_c_pf = round(max(branch_totals), 3)
        c_bus_shunt_pf = 0.0
    else:
        # Passive star bus with symmetric pi-branch segments + central bus shunt capacitance
        sum_c_pin = 0.0
        sum_c_bus_half = 0.0
        # A sense branch (``taps``) joins its partner pin's copper, between that pin's contact and its
        # switch, so the sensed voltage does not include the drop across the switch.
        tap_nodes = {br.taps: f"n_tap_{sanitize_spice_identifier(br.taps)}" for br in allocation.branches if br.taps}
        for idx, br in enumerate(allocation.branches, start=1):
            end_node = tap_nodes.get(br.taps, hub_node) if br.taps else hub_node
            port_i = port_map[br.endpoint]
            c_sw, c_off, c_load = _resolve_branch_caps(br, include_instrument_loads)
            c_pin_i = 0.5 * c_sw + c_off + c_load
            c_bus_i = 0.5 * c_sw
            sum_c_pin += c_pin_i
            sum_c_bus_half += c_bus_i

            r_i = br.r_ohm if br.r_ohm > 0.0 else _MICRO_OHM_TIE
            l_i = br.l_nh if include_inductance else 0.0
            sw_label = "+".join(br.switches) if br.switches else "DIRECT_TIE"
            lines.append(
                f"* Branch {idx}: {br.endpoint} -> {br.taps or br.target_bus} "
                f"({sw_label}, R={br.r_ohm} Ohm, L={br.l_nh} nH, C_sw={c_sw} pF, C_off={c_off} pF, C_load={c_load} pF)"
            )
            if c_pin_i > 0.0:
                lines.append(f"C_pin_{idx} {port_i} {ref_ident} {_fmt_val(c_pin_i, 'p')}")
            start, r_probe = port_i, r_i
            inner = f"n_mid_{idx}" if l_i > 0.0 else end_node
            if br.endpoint in tap_nodes:
                start = tap_nodes[br.endpoint]
                r_probe = br.r_contact_ohm if br.r_contact_ohm > 0.0 else _MICRO_OHM_TIE
                r_i = max(r_i - r_probe, _MICRO_OHM_TIE)
                lines.append(f"R_ct_{idx} {port_i} {start} {_fmt_val(r_probe)}")
            if l_i > 0.0:
                lines.append(f"R_br_{idx} {start} n_mid_{idx} {_fmt_val(r_i)}")
                lines.append(f"L_br_{idx} n_mid_{idx} {end_node} {_fmt_val(l_i, 'n')}")
            else:
                lines.append(f"R_br_{idx} {start} {end_node} {_fmt_val(r_i)}")
            tapped = start != port_i
            probes.append({"endpoint": br.endpoint, "element": f"R_ct_{idx}" if tapped else f"R_br_{idx}", "port": port_i,
                           "inner": start if tapped else inner, "r_ohm": r_probe,
                           "switches": list(br.switches)})

        c_bus_shunt_pf = round(float(allocation.c_bus_shunt_pf), 3)
        c_hub_total = c_bus_shunt_pf + sum_c_bus_half
        if c_hub_total > 0.0:
            lines.append(
                f"* Shared hub shunt ({allocation.resource}): "
                f"C_bus_shunt={c_bus_shunt_pf} pF + sum(0.5*C_sw)={round(sum_c_bus_half, 3)} pF"
            )
            lines.append(f"C_hub {hub_node} {ref_ident} {_fmt_val(c_hub_total, 'p')}")
        total_c_pf = round(sum_c_pin + c_hub_total, 3)

    lines.append(f".ends {sname}")
    spice_text = "\n".join(lines) + "\n"

    return SpiceSubcktExport(
        subckt_name=sname,
        net_name=allocation.net_name,
        resolved_class=allocation.resolved_class,
        resource=allocation.resource,
        ports=all_ports,
        port_map=port_map,
        ref_port=ref_ident,
        total_c_pf=total_c_pf,
        c_bus_shunt_pf=c_bus_shunt_pf,
        max_pair_r_ohm=allocation.r_series_ohm,
        max_pair_l_nh=allocation.l_series_nh if include_inductance else 0.0,
        t_pd_ns=allocation.t_pd_ns,
        spice_text=spice_text,
        driver_endpoint=selected_driver,
        branch_probes=[] if is_fpga_active else probes,
    )


def export_routing_to_spice(
    routing: RoutingResult,
    spec: Optional[BoardSpec] = None,
    *,
    seated_tiles: Optional[Dict[str, TileDef]] = None,
    include_inductance: bool = True,
    include_instrument_loads: bool = True,
    allow_partial: bool = False,
    top_subckt_name: str = "tessera_board_interconnect",
    subckt_prefix: str = "tessera_net",
    ref_port: str = "gnd_ref",
    delay_model: str = "tline",
) -> SpiceBoardExport:
    """Export an entire ``RoutingResult`` as per-net subcircuits plus a top-level board interconnect ``.subckt``."""
    if not routing.success and not allow_partial:
        raise ValueError(
            f"Cannot export SPICE netlist for incomplete routing; failed nets: {routing.failed_nets}"
        )

    board_spec = spec or build_default_board_spec()
    ref_ident = sanitize_spice_identifier(ref_port)
    top_name = sanitize_spice_identifier(top_subckt_name)

    used_subckts_lower: Set[str] = {top_name.lower()}
    net_exports: List[SpiceSubcktExport] = []
    board_port_map: Dict[str, str] = {}
    board_ports: List[str] = []
    used_board_ports_lower: Set[str] = {ref_ident.lower()}

    for alloc in routing.allocations:
        raw_sname = sanitize_spice_identifier(f"{subckt_prefix}_{alloc.net_name}")
        unique_sname = _dedup_case_insensitive(raw_sname, used_subckts_lower)
        ne = export_route_subckt(
            alloc,
            board_spec,
            seated_tiles=seated_tiles,
            include_inductance=include_inductance,
            include_instrument_loads=include_instrument_loads,
            subckt_name=unique_sname,
            ref_port=ref_ident,
            delay_model=delay_model,
        )
        net_exports.append(ne)
        for ep in ne.port_map:
            if ep not in board_port_map:
                bport = _dedup_case_insensitive(sanitize_spice_identifier(ep), used_board_ports_lower)
                board_port_map[ep] = bport
                board_ports.append(bport)

    all_top_ports = board_ports + [ref_ident]

    top_lines: List[str] = [
        f"* Tessera Full-Board Routed Interconnect ({len(net_exports)} nets)",
        f".subckt {top_name} {' '.join(all_top_ports)}",
    ]
    used_insts_lower: Set[str] = set()
    for ne in net_exports:
        inst_name = _dedup_case_insensitive(
            f"X_{sanitize_spice_identifier(ne.net_name)}",
            used_insts_lower,
        )
        mapped_ports = [board_port_map[ep] for ep in ne.port_map] + [ref_ident]
        top_lines.append(f"{inst_name} {' '.join(mapped_ports)} {ne.subckt_name}")
        ne.instance_name = inst_name
    top_lines.append(f".ends {top_name}")

    sections = [ne.spice_text.rstrip() for ne in net_exports]
    sections.append("\n".join(top_lines))
    full_spice_text = "\n\n".join(sections) + "\n"

    return SpiceBoardExport(
        top_subckt_name=top_name,
        ports=all_top_ports,
        port_map=board_port_map,
        ref_port=ref_ident,
        net_exports=net_exports,
        spice_text=full_spice_text,
    )
