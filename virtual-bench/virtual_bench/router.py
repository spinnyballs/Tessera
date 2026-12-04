"""NetworkX-based graph auto-router and Monte Carlo bus-sizing benchmark."""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from typing import Dict, List, Literal, Optional, Sequence, Set, Tuple, Union

import networkx as nx

from .spec import BoardSpec, SWITCH_MODELS, TileDef, build_default_board_spec


NetClass = Literal[
    "AUTO",
    "RAIL",
    "POWER_HIGH_I",
    "OPEN_DRAIN",
    "DIGITAL_PUSH_PULL",
    "ANALOG_SIGNAL",
    "MIXED_BRIDGE",
]

Endpoint = Tuple[str, Union[int, str]]


@dataclass
class LogicalNet:
    name: str
    endpoints: List[Endpoint]
    net_class: NetClass = "AUTO"
    est_current_ma: float = 1.0
    max_voltage_v: float = 3.3
    min_voltage_v: float = 0.0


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
    hop_paths: List[List[str]] = field(default_factory=list)


@dataclass
class RoutingResult:
    success: bool
    allocations: List[RouteAllocation] = field(default_factory=list)
    failed_nets: List[Tuple[str, str]] = field(default_factory=list)  # (net_name, reason)

    @property
    def total_r_ohm(self) -> float:
        return sum(a.r_series_ohm for a in self.allocations)

    @property
    def max_node_c_pf(self) -> float:
        return max((a.c_total_pf for a in self.allocations), default=0.0)


def _endpoint_node_id(ep: Endpoint) -> str:
    target, port = ep
    if isinstance(port, int) or (isinstance(port, str) and port.isdigit()):
        return f"{target}.P{int(port)}"
    if target.startswith("RC"):
        return f"{target}.{port}"
    return target


def _endpoint_zone(ep: Endpoint, spec: BoardSpec) -> str:
    target, _ = ep
    if target in spec.bays:
        return spec.bays[target].zone
    if target in {"GND", "PGND", "VDD_DIG", "VDD_BAY", "VPOS", "VNEG", "VIN_PWR", "VOUT_PWR", "LOAD_BUS"}:
        return "RAIL"
    if target.startswith("RC") or target.startswith("SCOPE") or target.startswith("AWG"):
        return "ANALOG"
    if target == "ELOAD":
        return "POWER"
    if target == "LOGIC_ANALYZER":
        return "DIGITAL"
    return "UNKNOWN"


class AutoRouter:
    """Graph-based crossbar and switch-fabric router for the 8-Bay Zoned Matrix."""

    def __init__(self, spec: BoardSpec) -> None:
        self.spec = spec
        self.base_graph = self._build_hardware_graph(spec)

    @staticmethod
    def _build_hardware_graph(spec: BoardSpec) -> nx.Graph:
        """Construct physical interconnect graph of bays, switches, buses, and instruments."""
        g = nx.Graph()
        pogo = SWITCH_MODELS["POGO_CONTACT"]
        clamp = SWITCH_MODELS["PWR_CLAMP_FET"]
        ch446q = SWITCH_MODELS["CH446Q_PASS"]
        cb3q = SWITCH_MODELS["CB3Q_FET_BUS"]
        fpga = SWITCH_MODELS["FPGA_IO_BUFFER"]
        relay = SWITCH_MODELS["POWER_RELAY"]

        # Rails
        for rail in spec.power_rails:
            g.add_node(rail, kind="RAIL")

        # Shared buses
        g.add_node("FPGA_CROSSBAR", kind="FPGA")
        for bus in spec.od_buses:
            g.add_node(bus, kind="OD_BUS")
        for bus in spec.analog_buses:
            g.add_node(bus, kind="ABUS")
        for line in spec.bridge_lines:
            g.add_node(line, kind="BRIDGE")
        for pbus in ["PWR_VIN_BUS", "PWR_VOUT_BUS", "PWR_PGND_BUS", "PWR_LOAD_BUS", "PWR_AUX_BUS0", "PWR_AUX_BUS1"]:
            g.add_node(pbus, kind="PWR_BUS")

        # Instruments & built-in RC banks
        for sc in spec.scope_channels:
            g.add_node(sc, kind="INST", c_load_pf=15.0)
            for bus in spec.analog_buses:
                g.add_edge(sc, bus, switch="CH446Q_PASS", r_on=ch446q.r_on, c_gnd=ch446q.c_gnd * 1e12)
            for line in spec.bridge_lines:
                g.add_edge(sc, line, switch="CH446Q_PASS", r_on=ch446q.r_on, c_gnd=ch446q.c_gnd * 1e12)

        for awg in spec.awg_channels:
            g.add_node(awg, kind="INST", c_load_pf=5.0)
            for bus in spec.analog_buses:
                g.add_edge(awg, bus, switch="CH446Q_PASS", r_on=ch446q.r_on, c_gnd=ch446q.c_gnd * 1e12)
            for line in spec.bridge_lines:
                g.add_edge(awg, line, switch="CH446Q_PASS", r_on=ch446q.r_on, c_gnd=ch446q.c_gnd * 1e12)

        g.add_node("ELOAD", kind="INST", c_load_pf=20.0)
        g.add_edge("ELOAD", "PWR_LOAD_BUS", switch="POWER_RELAY", r_on=relay.r_on, c_gnd=relay.c_gnd * 1e12)
        g.add_edge("ELOAD", "PWR_VOUT_BUS", switch="POWER_RELAY", r_on=relay.r_on, c_gnd=relay.c_gnd * 1e12)
        for bus in spec.analog_buses[:2]:
            g.add_edge("ELOAD", bus, switch="CH446Q_PASS", r_on=ch446q.r_on, c_gnd=ch446q.c_gnd * 1e12)

        for rc in spec.rc_blocks:
            for term in ("T1", "T2"):
                node = f"{rc}.{term}"
                g.add_node(node, kind="RC_BANK")
                for bus in spec.analog_buses:
                    g.add_edge(node, bus, switch="CH446Q_PASS", r_on=ch446q.r_on, c_gnd=ch446q.c_gnd * 1e12)
                for line in spec.bridge_lines:
                    g.add_edge(node, line, switch="CH446Q_PASS", r_on=ch446q.r_on, c_gnd=ch446q.c_gnd * 1e12)

        # Bays and pins
        for bay_id, bay in spec.bays.items():
            for p in range(1, bay.num_pins + 1):
                pin_node = f"{bay_id}.P{p}"
                g.add_node(pin_node, kind="BAY_PIN", bay_id=bay_id, zone=bay.zone, pin=p)

                if p in bay.rail_clamp_pins:
                    for rail in ("GND", "VDD_DIG", "VPOS", "VNEG", "PGND"):
                        if rail in spec.power_rails:
                            g.add_edge(
                                pin_node,
                                rail,
                                switch="PWR_CLAMP_FET",
                                r_on=pogo.r_on + clamp.r_on,
                                c_gnd=(pogo.c_gnd + clamp.c_gnd) * 1e12,
                            )

                if p in bay.fpga_pins:
                    g.add_edge(
                        pin_node,
                        "FPGA_CROSSBAR",
                        switch="FPGA_IO_BUFFER",
                        r_on=pogo.r_on + fpga.r_on,
                        c_gnd=(pogo.c_gnd + fpga.c_gnd) * 1e12,
                        t_pd_ns=fpga.t_pd_ns,
                    )

                if p in bay.od_pins:
                    for obus in spec.od_buses:
                        g.add_edge(
                            pin_node,
                            obus,
                            switch="CB3Q_FET_BUS",
                            r_on=pogo.r_on + cb3q.r_on,
                            c_gnd=(pogo.c_gnd + cb3q.c_gnd) * 1e12,
                        )

                if p in bay.analog_pins:
                    for abus in spec.analog_buses:
                        g.add_edge(
                            pin_node,
                            abus,
                            switch="CH446Q_PASS",
                            r_on=pogo.r_on + ch446q.r_on,
                            c_gnd=(pogo.c_gnd + ch446q.c_gnd) * 1e12,
                        )

                if p in bay.bridge_pins:
                    for line in spec.bridge_lines:
                        g.add_edge(
                            pin_node,
                            line,
                            switch="CH446Q_PASS",
                            r_on=pogo.r_on + ch446q.r_on,
                            c_gnd=(pogo.c_gnd + ch446q.c_gnd) * 1e12,
                        )

                if p in bay.power_relay_pins:
                    for pbus in ["PWR_VIN_BUS", "PWR_VOUT_BUS", "PWR_PGND_BUS", "PWR_LOAD_BUS", "PWR_AUX_BUS0", "PWR_AUX_BUS1"]:
                        g.add_edge(
                            pin_node,
                            pbus,
                            switch="POWER_RELAY",
                            r_on=pogo.r_on + relay.r_on,
                            c_gnd=(pogo.c_gnd + relay.c_gnd) * 1e12,
                        )
        return g

    def _classify_net(self, net: LogicalNet, seated_tiles: Dict[str, TileDef]) -> str:
        if net.net_class != "AUTO":
            return net.net_class

        zones: Set[str] = set()
        roles: Set[str] = set()
        has_scope_or_awg = False
        has_power_relay_pin = False
        has_power_ctrl_pin = False

        for ep in net.endpoints:
            target, port = ep
            z = _endpoint_zone(ep, self.spec)
            zones.add(z)
            if target.startswith("SCOPE") or target.startswith("AWG"):
                has_scope_or_awg = True
            if target in self.spec.bays and isinstance(port, int):
                bay = self.spec.bays[target]
                if port in bay.power_relay_pins:
                    has_power_relay_pin = True
                if port in bay.power_ctrl_pins:
                    has_power_ctrl_pin = True
                tile = seated_tiles.get(target)
                if tile and port in tile.pins:
                    roles.add(tile.pins[port].role)

        if "RAIL" in zones or roles.issubset({"PWR_POS", "PWR_NEG", "PWR_GND"}) and len(roles) > 0:
            if not has_power_relay_pin:
                return "RAIL"

        if "POWER" in zones and (has_power_relay_pin or "PWR_HIGH_I" in roles or net.est_current_ma > 100.0):
            if "DIGITAL" not in zones and "ANALOG" not in zones:
                return "POWER_HIGH_I"

        if "OPEN_DRAIN" in roles:
            if "ANALOG" not in zones and "POWER" not in zones:
                return "OPEN_DRAIN"
            return "MIXED_BRIDGE"

        if "DIGITAL" in zones and ("ANALOG" in zones or "POWER" in zones or has_scope_or_awg or has_power_ctrl_pin):
            return "MIXED_BRIDGE"

        if "POWER" in zones and ("ANALOG" in zones or has_power_ctrl_pin):
            return "MIXED_BRIDGE"

        if zones == {"DIGITAL"}:
            if roles & {"ANALOG_IN", "ANALOG_OUT", "ANALOG_IO"}:
                return "MIXED_BRIDGE"
            return "DIGITAL_PUSH_PULL"

        return "ANALOG_SIGNAL"

    def route(
        self,
        nets: Sequence[LogicalNet],
        seated_tiles: Optional[Dict[str, TileDef]] = None,
    ) -> RoutingResult:
        seated_tiles = seated_tiles or {}
        used_buses: Set[str] = set()
        used_pin_nodes: Set[str] = set()
        allocations: List[RouteAllocation] = []
        failed: List[Tuple[str, str]] = []

        # Route constrained classes before flexible analog buses
        priority = {
            "RAIL": 0,
            "POWER_HIGH_I": 1,
            "OPEN_DRAIN": 2,
            "MIXED_BRIDGE": 3,
            "DIGITAL_PUSH_PULL": 4,
            "ANALOG_SIGNAL": 5,
        }
        classified = [(self._classify_net(n, seated_tiles), n) for n in nets]
        classified.sort(key=lambda item: priority.get(item[0], 9))

        pogo = SWITCH_MODELS["POGO_CONTACT"]
        clamp = SWITCH_MODELS["PWR_CLAMP_FET"]
        ch446q = SWITCH_MODELS["CH446Q_PASS"]
        cb3q = SWITCH_MODELS["CB3Q_FET_BUS"]
        fpga = SWITCH_MODELS["FPGA_IO_BUFFER"]
        relay = SWITCH_MODELS["POWER_RELAY"]

        fpga_net_idx = 0

        for nclass, net in classified:
            ep_nodes = [_endpoint_node_id(ep) for ep in net.endpoints]
            # Validate nodes exist
            missing = [node for node in ep_nodes if node not in self.base_graph]
            if missing:
                failed.append((net.name, f"Unknown endpoint(s): {missing}"))
                continue

            # Check pin exclusivity for physical bay pins (instrument/rail nodes can connect to a pin)
            bay_ep_nodes = [n for n in ep_nodes if self.base_graph.nodes[n].get("kind") == "BAY_PIN"]
            reused = [n for n in bay_ep_nodes if n in used_pin_nodes]
            if reused:
                failed.append((net.name, f"Pin conflict on {reused}"))
                continue

            if nclass == "RAIL":
                # Clamp each bay pin locally to rail
                target_rail = next((n for n in ep_nodes if self.base_graph.nodes[n].get("kind") == "RAIL"), None)
                if target_rail is None:
                    # Infer rail from pin role
                    target_rail = "GND"
                    for ep in net.endpoints:
                        if ep[0] in seated_tiles and isinstance(ep[1], int):
                            role = seated_tiles[ep[0]].pins[ep[1]].role
                            if role == "PWR_POS":
                                target_rail = "VDD_DIG"
                            elif role == "PWR_NEG":
                                target_rail = "VNEG"
                ok = True
                for bn in bay_ep_nodes:
                    if not self.base_graph.has_edge(bn, target_rail):
                        failed.append((net.name, f"Pin {bn} has no clamp FET to {target_rail}"))
                        ok = False
                        break
                if ok:
                    used_pin_nodes.update(bay_ep_nodes)
                    allocations.append(
                        RouteAllocation(
                            net_name=net.name,
                            resolved_class=nclass,
                            resource=f"RAIL_{target_rail}",
                            buses_allocated=[],
                            switches_used=["POGO_CONTACT", "PWR_CLAMP_FET"],
                            r_series_ohm=round(pogo.r_on + clamp.r_on, 4),
                            c_total_pf=round((pogo.c_gnd + clamp.c_gnd) * 1e12 * max(1, len(bay_ep_nodes)), 2),
                            t_pd_ns=0.0,
                            hop_paths=[[bn, target_rail] for bn in bay_ep_nodes],
                        )
                    )
                continue

            if nclass == "POWER_HIGH_I":
                # Pick an unused power bus connecting all endpoints
                candidates = [
                    b for b in ["PWR_VIN_BUS", "PWR_VOUT_BUS", "PWR_PGND_BUS", "PWR_LOAD_BUS", "PWR_AUX_BUS0", "PWR_AUX_BUS1"]
                    if b not in used_buses and all(self.base_graph.has_edge(en, b) for en in ep_nodes)
                ]
                if not candidates:
                    failed.append((net.name, "No available Power Zone relay bus reaches all endpoints"))
                    continue
                chosen = candidates[0]
                used_buses.add(chosen)
                used_pin_nodes.update(bay_ep_nodes)
                allocations.append(
                    RouteAllocation(
                        net_name=net.name,
                        resolved_class=nclass,
                        resource=chosen,
                        buses_allocated=[chosen],
                        switches_used=["POGO_CONTACT", "POWER_RELAY"],
                        r_series_ohm=round(2 * (pogo.r_on + relay.r_on), 4),
                        c_total_pf=round(len(ep_nodes) * (pogo.c_gnd + relay.c_gnd) * 1e12, 2),
                        t_pd_ns=0.0,
                        hop_paths=[[en, chosen] for en in ep_nodes],
                    )
                )
                continue

            if nclass == "OPEN_DRAIN":
                candidates = [
                    b for b in self.spec.od_buses
                    if b not in used_buses and all(self.base_graph.has_edge(en, b) for en in ep_nodes)
                ]
                if not candidates:
                    failed.append((net.name, "No free OD_BUS (CB3Q FET switch) reaching all endpoints"))
                    continue
                chosen = candidates[0]
                used_buses.add(chosen)
                used_pin_nodes.update(bay_ep_nodes)
                allocations.append(
                    RouteAllocation(
                        net_name=net.name,
                        resolved_class=nclass,
                        resource=chosen,
                        buses_allocated=[chosen],
                        switches_used=["POGO_CONTACT", "CB3Q_FET_BUS"],
                        r_series_ohm=round(2 * (pogo.r_on + cb3q.r_on), 3),
                        c_total_pf=round(len(ep_nodes) * (pogo.c_gnd + cb3q.c_gnd) * 1e12, 2),
                        t_pd_ns=0.3,
                        hop_paths=[[en, chosen] for en in ep_nodes],
                    )
                )
                continue

            if nclass == "DIGITAL_PUSH_PULL":
                if not all(self.base_graph.has_edge(en, "FPGA_CROSSBAR") for en in ep_nodes):
                    failed.append((net.name, "Not all endpoints connect to FPGA_CROSSBAR"))
                    continue
                used_pin_nodes.update(bay_ep_nodes)
                fpga_net_idx += 1
                allocations.append(
                    RouteAllocation(
                        net_name=net.name,
                        resolved_class=nclass,
                        resource="FPGA_CROSSBAR",
                        buses_allocated=[f"FPGA_NET_{fpga_net_idx}"],
                        switches_used=["POGO_CONTACT", "FPGA_IO_BUFFER"],
                        r_series_ohm=round(fpga.r_on, 2),
                        c_total_pf=round((pogo.c_gnd + fpga.c_gnd) * 1e12, 2),
                        t_pd_ns=fpga.t_pd_ns,
                        hop_paths=[[en, "FPGA_CROSSBAR"] for en in ep_nodes],
                    )
                )
                continue

            if nclass == "MIXED_BRIDGE":
                candidates = [
                    b for b in self.spec.bridge_lines
                    if b not in used_buses and all(self.base_graph.has_edge(en, b) for en in ep_nodes)
                ]
                if not candidates:
                    failed.append((net.name, "No free BRIDGE line reaching all endpoints (check digital bridge pins)"))
                    continue
                chosen = candidates[0]
                used_buses.add(chosen)
                used_pin_nodes.update(bay_ep_nodes)
                extra_c = sum(self.base_graph.nodes[en].get("c_load_pf", 0.0) for en in ep_nodes)
                allocations.append(
                    RouteAllocation(
                        net_name=net.name,
                        resolved_class=nclass,
                        resource=chosen,
                        buses_allocated=[chosen],
                        switches_used=["POGO_CONTACT", "CH446Q_PASS"],
                        r_series_ohm=round(2 * (pogo.r_on + ch446q.r_on), 2),
                        c_total_pf=round(len(ep_nodes) * (pogo.c_gnd + ch446q.c_gnd) * 1e12 + extra_c, 2),
                        t_pd_ns=0.0,
                        hop_paths=[nx.shortest_path(self.base_graph, en, chosen) for en in ep_nodes],
                    )
                )
                continue

            # ANALOG_SIGNAL: prefer ABUS first, fallback to BRIDGE if ABUS exhausted
            candidates = [
                b for b in (self.spec.analog_buses + self.spec.bridge_lines)
                if b not in used_buses and all(self.base_graph.has_edge(en, b) for en in ep_nodes)
            ]
            if not candidates:
                failed.append((net.name, "Analog bus exhaustion (all ABUS/BRIDGE lines occupied)"))
                continue
            chosen = candidates[0]
            used_buses.add(chosen)
            used_pin_nodes.update(bay_ep_nodes)
            extra_c = sum(self.base_graph.nodes[en].get("c_load_pf", 0.0) for en in ep_nodes)
            allocations.append(
                RouteAllocation(
                    net_name=net.name,
                    resolved_class=nclass,
                    resource=chosen,
                    buses_allocated=[chosen],
                    switches_used=["POGO_CONTACT", "CH446Q_PASS"],
                    r_series_ohm=round(2 * (pogo.r_on + ch446q.r_on), 2),
                    c_total_pf=round(len(ep_nodes) * (pogo.c_gnd + ch446q.c_gnd) * 1e12 + extra_c, 2),
                    t_pd_ns=0.0,
                    hop_paths=[nx.shortest_path(self.base_graph, en, chosen) for en in ep_nodes],
                )
            )

        return RoutingResult(success=len(failed) == 0, allocations=allocations, failed_nets=failed)


def _generate_benchmark_circuit_templates() -> List[dict]:
    """Create 25 realistic multi-tile subcircuit templates for Monte Carlo bus-sizing."""
    templates: List[dict] = []

    # 1..6: Digital + Mixed Sensor Circuits (varying bridge pin demand 1..3 & analog nets 2..6)
    for i in range(6):
        n_bridge = 1 + (i % 3)  # 1, 2, or 3 mixed bridge pins on MCU
        n_analog = 2 + i        # 2..7 analog nets
        templates.append(
            {
                "name": f"MCU_Mixed_Sensor_{i+1}",
                "dig_bays": 2 if i < 3 else 3,
                "ana_bays": 1 if i < 3 else 2,
                "pwr_bays": 0,
                "n_od": 1,
                "n_spi_digital": 3,
                "n_analog_nets": n_analog,
                "max_bridge_pins_per_dig_bay": n_bridge,
                "total_bridge_nets": n_bridge,
                "n_pwr_nets": 0,
            }
        )

    # 7..16: Precision Analog & Multi-Stage Filter Chains (6..15 analog nets)
    analog_counts = [4, 5, 6, 7, 8, 9, 10, 11, 12, 14]
    for idx, n_ana in enumerate(analog_counts):
        templates.append(
            {
                "name": f"Analog_Chain_{idx+1}",
                "dig_bays": 1 if idx >= 5 else 0,
                "ana_bays": 2 if n_ana <= 8 else 3,
                "pwr_bays": 0,
                "n_od": 0,
                "n_spi_digital": 2 if idx >= 5 else 0,
                "n_analog_nets": n_ana,
                "max_bridge_pins_per_dig_bay": 1 if idx >= 5 else 0,
                "total_bridge_nets": 1 if idx >= 5 else 0,
                "n_pwr_nets": 0,
            }
        )

    # 17..25: Power + Closed-Loop Digital/Analog Control (4..12 analog nets, 1..4 bridge nets)
    for j in range(9):
        n_ana = 4 + j
        n_bridge = 1 + (j % 4)  # up to 4 bridge lines across power/digital/analog
        per_dig_bridge = 1 + (j % 2) if j < 6 else 2 + (j % 2)  # 1, 2, or 3 bridge pins on a digital bay
        templates.append(
            {
                "name": f"Power_ClosedLoop_{j+1}",
                "dig_bays": 1 + (j % 2),
                "ana_bays": 2 if n_ana <= 8 else 3,
                "pwr_bays": 2,
                "n_od": 1 if j % 2 == 0 else 0,
                "n_spi_digital": 3,
                "n_analog_nets": n_ana,
                "max_bridge_pins_per_dig_bay": min(per_dig_bridge, n_bridge),
                "total_bridge_nets": n_bridge,
                "n_pwr_nets": 3,
            }
        )

    assert len(templates) == 25
    return templates


def _instantiate_trial_nets(
    tmpl: dict, spec: BoardSpec, rng: random.Random
) -> List[LogicalNet]:
    """Instantiate a randomized physical bay placement & pin assignment for a circuit template."""
    dig_bays = rng.sample(["D0", "D1", "D2"], tmpl["dig_bays"]) if tmpl["dig_bays"] else []
    ana_bays = rng.sample(["A0", "A1", "A2"], tmpl["ana_bays"]) if tmpl["ana_bays"] else []
    pwr_bays = rng.sample(["P0", "P1"], tmpl["pwr_bays"]) if tmpl["pwr_bays"] else []

    nets: List[LogicalNet] = []
    used_dig_pins: Dict[str, Set[int]] = {b: set() for b in dig_bays}
    used_ana_pins: Dict[str, Set[int]] = {b: set() for b in ana_bays}
    used_pwr_pins: Dict[str, Set[int]] = {b: set() for b in pwr_bays}

    # Open-drain I2C nets
    for k in range(tmpl["n_od"]):
        if len(dig_bays) >= 2:
            nets.append(
                LogicalNet(
                    name=f"I2C_SDA_{k}",
                    endpoints=[(dig_bays[0], 1), (dig_bays[1], 1)],
                    net_class="OPEN_DRAIN",
                )
            )
            nets.append(
                LogicalNet(
                    name=f"I2C_SCL_{k}",
                    endpoints=[(dig_bays[0], 2), (dig_bays[1], 2)],
                    net_class="OPEN_DRAIN",
                )
            )
            used_dig_pins[dig_bays[0]].update({1, 2})
            used_dig_pins[dig_bays[1]].update({1, 2})

    # Digital push-pull nets
    for k in range(tmpl["n_spi_digital"]):
        if len(dig_bays) >= 2:
            p0 = 3 + k
            p1 = 3 + k
            if p0 <= 6 and p1 <= 6:
                nets.append(
                    LogicalNet(
                        name=f"DIG_{k}",
                        endpoints=[(dig_bays[0], p0), (dig_bays[1], p1)],
                        net_class="DIGITAL_PUSH_PULL",
                    )
                )
                used_dig_pins[dig_bays[0]].add(p0)
                used_dig_pins[dig_bays[1]].add(p1)

    # Power Zone high-current nets
    for k in range(tmpl["n_pwr_nets"]):
        if len(pwr_bays) >= 2:
            p = k + 1
            nets.append(
                LogicalNet(
                    name=f"PWR_STAGE_{k}",
                    endpoints=[(pwr_bays[0], p), (pwr_bays[1], p)],
                    net_class="POWER_HIGH_I",
                    est_current_ma=2000.0,
                )
            )
            used_pwr_pins[pwr_bays[0]].add(p)
            used_pwr_pins[pwr_bays[1]].add(p)

    # Mixed bridge nets (connecting Digital bay pins <-> Analog/Power CTRL)
    # Realistic irregular IC pinouts place analog/PWM signals across pins P5..P8
    if tmpl["total_bridge_nets"] > 0 and (dig_bays or pwr_bays):
        bridge_created = 0
        if dig_bays and tmpl["max_bridge_pins_per_dig_bay"] > 0:
            # Assign pins starting from P8 downward on first digital bay
            d0 = dig_bays[0]
            candidate_d_pins = [p for p in [8, 7, 6, 5] if p not in used_dig_pins[d0]]
            for m in range(min(tmpl["max_bridge_pins_per_dig_bay"], len(candidate_d_pins))):
                dpin = candidate_d_pins[m]
                used_dig_pins[d0].add(dpin)
                if ana_bays:
                    ab = ana_bays[m % len(ana_bays)]
                    apin = next((p for p in range(1, 9) if p not in used_ana_pins[ab]), None)
                    if apin is not None:
                        used_ana_pins[ab].add(apin)
                        nets.append(
                            LogicalNet(
                                name=f"BRIDGE_{bridge_created}",
                                endpoints=[(d0, dpin), (ab, apin)],
                                net_class="MIXED_BRIDGE",
                            )
                        )
                        bridge_created += 1
        # Remaining bridge nets from Power CTRL to Analog
        while bridge_created < tmpl["total_bridge_nets"] and pwr_bays and ana_bays:
            pb = pwr_bays[bridge_created % len(pwr_bays)]
            ppin = 5 if 5 not in used_pwr_pins[pb] else (6 if 6 not in used_pwr_pins[pb] else None)
            ab = ana_bays[bridge_created % len(ana_bays)]
            apin = next((p for p in range(1, 9) if p not in used_ana_pins[ab]), None)
            if ppin is None or apin is None:
                break
            used_pwr_pins[pb].add(ppin)
            used_ana_pins[ab].add(apin)
            nets.append(
                LogicalNet(
                    name=f"BRIDGE_{bridge_created}",
                    endpoints=[(pb, ppin), (ab, apin)],
                    net_class="MIXED_BRIDGE",
                )
            )
            bridge_created += 1

    # Analog signal nets across Analog Zone bays + RC blocks + Scope/AWG
    ana_pool: List[Endpoint] = []
    for ab in ana_bays:
        for p in range(1, 9):
            if p not in used_ana_pins[ab]:
                ana_pool.append((ab, p))
    ana_pool.extend([("RC0", "T1"), ("RC0", "T2"), ("RC1", "T1"), ("RC1", "T2")])

    for k in range(tmpl["n_analog_nets"]):
        if len(ana_pool) < 2:
            break
        ep1 = ana_pool.pop(0)
        ep2 = ana_pool.pop(0)
        eps: List[Endpoint] = [ep1, ep2]
        if k == 0:
            eps.append(("AWG1", "OUT"))
        elif k <= 3:
            eps.append((f"SCOPE_CH{k}", "IN"))
        nets.append(
            LogicalNet(
                name=f"ANA_NET_{k}",
                endpoints=eps,
                net_class="ANALOG_SIGNAL",
            )
        )

    return nets


def benchmark_bus_sizing(
    analog_bus_counts: Sequence[int] = (4, 6, 8, 10, 12, 14, 16, 18, 20),
    bridge_pin_counts: Sequence[int] = (0, 1, 2, 3, 4),
    trials_per_circuit: int = 50,
    seed: int = 42,
) -> dict:
    """Sweep analog bus count and digital bridge-pin count over 25 subcircuits x 50 placements."""
    rng = random.Random(seed)
    templates = _generate_benchmark_circuit_templates()

    # Pre-generate deterministic trial netlists on a superset board so every config faces identical challenges
    superset_spec = build_default_board_spec(num_analog_buses=20, bridge_pins_per_digital_bay=4)
    trial_suite: List[Tuple[str, List[LogicalNet]]] = []
    for tmpl in templates:
        for _ in range(trials_per_circuit):
            trial_suite.append((tmpl["name"], _instantiate_trial_nets(tmpl, superset_spec, rng)))

    grid_results: List[dict] = []
    # Also compute marginal curve for bridge_pins=2 across analog_bus_counts, and analog_buses=12 across bridge_pins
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
            for _, nets in trial_suite:
                if router.route(nets).success:
                    passed += 1
            rate = 100.0 * passed / len(trial_suite)
            grid_results.append(
                {
                    "num_analog_buses": n_abus,
                    "bridge_pins_per_digital_bay": n_bpin,
                    "success_rate_pct": round(rate, 2),
                    "passed_trials": passed,
                    "total_trials": len(trial_suite),
                    "total_crosspoint_switches": spec.total_crosspoint_switches(),
                }
            )

    # Identify Pareto sweet spot: lowest crosspoint switch count with >= 95% success (or max rate)
    high_pass = [r for r in grid_results if r["success_rate_pct"] >= 95.0]
    if high_pass:
        sweet_spot = min(high_pass, key=lambda r: r["total_crosspoint_switches"])
    else:
        sweet_spot = max(grid_results, key=lambda r: (r["success_rate_pct"], -r["total_crosspoint_switches"]))

    return {
        "num_templates": len(templates),
        "trials_per_circuit": trials_per_circuit,
        "total_trials_per_config": len(trial_suite),
        "analog_bus_counts": list(analog_bus_counts),
        "bridge_pin_counts": list(bridge_pin_counts),
        "grid": grid_results,
        "recommended_sweet_spot": sweet_spot,
    }
