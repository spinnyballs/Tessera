"""SPICE decks for one Sub-CCT (ADR-002 §6, issue #46).

A Sub-CCT deck holds the Sub-CCT's parts (as flattened from the imported design, with the
imported models), the instruments and simulation-only parts that go with it, a source on every
boundary port that is driven into it, and, in ``matrix`` mode, the routed interconnect of the
board back-annotated by :mod:`virtual_bench.spice_backannotate` (switch R/L/C, bus and pin
capacitance, instrument loads).

Two modes share one netlist so the difference between them is only the board:

* ``matrix``: each tile or passive pin sits on its own endpoint node and reaches the rest of its
  net through the routed switches. AWG taps drive through 50 Ohm, scope taps load with 1 MOhm.
* ``ideal``: every endpoint of a net is the same node (the circuit as drawn).

Inside a routed net the members the design map merged (across ESR/DCR resistors and 0 V
ammeters) become one node, the net's name. Series parasitics on such a net are lumped there,
and an ammeter whose two ends meet is left out (its ``i()`` measurements are dropped too).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

from .bench_api import VirtualBench
from .design_ir import _VEC_IN_EXPR, _rename_vectors, _wrap
from .design_map import DesignMap
from .partitioner import PLACEABLE, SubCct
from .pin_maps import TILE_PIN_MAPS
from .placer import Placement, _pin_endpoint, apply_placement, place_parts
from .router import parse_endpoint
from .spec import SWITCH_MODELS, BoardSpec

__all__ = ["SubCctDeck", "build_subcct_deck", "subcct_placement"]

AWG_R_OUT = 50.0
SCOPE_R_IN = 1e6
_RAILS_GROUND = ("GND", "PGND", "AGND", "DGND")


@dataclass
class SubCctDeck:
    subcct: int
    mode: str  # matrix | ideal
    text: str
    #: design net -> node to read it at in this deck (matrix: the scope tap if there is one)
    probe: Dict[str, str] = field(default_factory=dict)
    sources: List[dict] = field(default_factory=list)  # boundary sources that were added
    loads: List[dict] = field(default_factory=list)
    dropped: List[str] = field(default_factory=list)  # leaves or directives left out, with why
    meas: List[str] = field(default_factory=list)  # .meas names kept
    routing: Optional[dict] = None
    erc: Optional[dict] = None
    #: matrix mode: one peak-current ``.meas`` per rated switch branch (audit SIM-03):
    #: ``{"meas", "net", "endpoint", "switches", "limit_a", "bank"}``
    stress: List[dict] = field(default_factory=list)
    #: matrix mode: every switch model on the routed paths, and whether the board's R values were
    #: measured (calibration.py) rather than datasheet values; the verdict uncertainty uses both
    switch_models: List[str] = field(default_factory=list)
    calibrated: bool = False
    #: the deck in parts, for stitching Sub-CCTs together (stage 6): shared definitions, then the
    #: Sub-CCT's own lines (board interconnect, parts, sources, loads), then its directives
    defs: List[str] = field(default_factory=list, repr=False)
    body: List[str] = field(default_factory=list, repr=False)
    directives: List[str] = field(default_factory=list, repr=False)

    def to_dict(self) -> dict:
        return {
            "subcct": self.subcct, "mode": self.mode, "text": self.text, "probe": dict(self.probe),
            "sources": list(self.sources), "loads": list(self.loads), "dropped": list(self.dropped),
            "meas": list(self.meas), "routing": self.routing, "erc": self.erc,
        }


def subcct_placement(dmap: DesignMap, spec: BoardSpec, sc: SubCct) -> Placement:
    """The Sub-CCT's placement (from the partition, or placed again after a project reload)."""
    if sc.placement is None:
        placeable = [r for r in sc.refs if dmap.part(r) is not None and dmap.part(r).cls in PLACEABLE]  # type: ignore[union-attr]
        sc.placement = place_parts(dmap, spec, placeable + list(sc.attached), boundary=sc.boundary(),
                                   loop_local=sc.loop_local)
    return sc.placement


def _key(ep: Sequence, spec: BoardSpec) -> str:
    return parse_endpoint(list(ep), spec).node_id


def _ident(key: str) -> str:
    return "m_" + re.sub(r"[^A-Za-z0-9_]+", "_", key).strip("_").lower()


def _rewrite(line: str, n_nodes: int, nodes: List[str]) -> str:
    parts = line.split(None, n_nodes + 1)
    if len(parts) < n_nodes + 1:
        return line
    rest = parts[n_nodes + 1] if len(parts) > n_nodes + 1 else ""
    return " ".join([parts[0], *nodes] + ([rest] if rest else []))


#: Contacts and sockets: their rating is a tile question ERC answers. The board run checks the current
#: of every switch (SIM-03), the power-bay MOSFETs included.
_CONTACT_MODELS = frozenset({"POGO_CONTACT", "POWER_CONTACT", "SOCKET_THT"})
# Node prefix of the switch-current probes in matrix decks (never the .meas name: ngspice stores each
# .meas result as a vector of that name, and a node of the same name would clash with it).
SWITCH_PROBE_NODE = "tessera_iswp"
#: Time constant of the peak reading of a power switch (converter ripple passes, edge spikes do not).
PEAK_FILTER_S = 100e-9
#: The filter's charge must stay far below ngspice's CHGTOL (1e-14 C), or the solver starts to control its
#: time step on the probe: with 1 kOhm / 100 pF the Rev-1 two-stage buck deck went from 3 s to never
#: finishing. Higher than this and GMIN (1e-12 S) starts to load the reading.
PEAK_FILTER_R = 1e9


def _stress_probes(ex, outer: Dict[str, str], spec: BoardSpec) -> List[dict]:
    """Current expressions for every branch of the board interconnect that goes through a switch:
    ``(v(port) - v(inner)) / R`` of its branch resistor."""
    out: List[dict] = []
    top = "xmatrix"
    for ne in ex.net_exports:
        inst = (ne.instance_name or "").lower()
        if not inst:
            continue
        local_to_board = {v: k for k, v in ne.port_map.items()}  # subckt port -> endpoint key
        for bp in ne.branch_probes:
            rated = [SWITCH_MODELS[sw] for sw in bp["switches"] if sw in SWITCH_MODELS and sw not in _CONTACT_MODELS]
            if not rated:
                continue
            weakest = min(rated, key=lambda m: m.i_max)

            def vec(local: str) -> str:
                ep = local_to_board.get(local)
                if ep is not None:
                    node = outer.get(ep, "")
                    return "0" if node in ("", "0") else f"v({node.lower()})"
                return f"v({top}.{inst}.{local.lower()})"

            a, b = vec(bp["port"]), vec(bp["inner"])
            expr = f"({a}-{b})/{bp['r_ohm']:.6g}" if b != "0" else f"{a}/{bp['r_ohm']:.6g}"
            bank = spec.ch446q_port_bank_id(bp["endpoint"]) if "CH446Q_PASS" in bp["switches"] else None
            out.append({"expr": expr, "net": ne.net_name, "endpoint": bp["endpoint"], "switches": bp["switches"],
                        "switch": weakest.name, "limit_a": weakest.i_max, "bank": bank,
                        "peak_limit_a": max(weakest.i_max, weakest.i_peak)})
    return out


def build_subcct_deck(
    dmap: DesignMap,
    spec: BoardSpec,
    sc: SubCct,
    *,
    mode: str = "matrix",
    stimuli: Optional[Dict[str, str]] = None,
    loads: Optional[Dict[str, List[str]]] = None,
    analyses: Optional[Sequence[str]] = None,
    extra_lines: Sequence[str] = (),
    keep_meas: bool = True,
    bench: Optional[VirtualBench] = None,
    rails: Optional[Dict[str, str]] = None,
    exclude: Iterable[str] = (),
    no_bench_rails: Iterable[str] = (),
) -> SubCctDeck:
    """Write the deck for Sub-CCT ``sc``.

    ``stimuli``: boundary net -> source spec (``PWL(...)``, ``DC 1.2``); a driven port without one
    gets ``DC 0`` (signal) or its net voltage (power). ``loads``: boundary net -> element lines whose
    first node placeholder ``{node}`` is the port node (2-port loads of the downstream side).
    ``analyses`` replaces the design's analysis lines (``.tran ...``). ``rails``: rail net -> source
    spec that holds it (a replay of the whole design's rail), in place of the design's own feed or
    the bench rail's DC level; give it only for rails no ideal voltage source of the Sub-CCT sets.
    ``exclude``: attached parts to leave out (a shared source another Sub-CCT already carries);
    ``no_bench_rails``: rails another board feeds through a cable, so no bench rail holds them here.
    """
    if mode not in ("matrix", "ideal"):
        raise ValueError("mode must be 'matrix' or 'ideal'")
    stimuli = stimuli or {}
    loads = loads or {}
    design = dmap.design
    flat = dmap.flat
    by_ref = {p.ref: p for p in dmap.parts}
    leaves = {lf.ref: lf for lf in flat.leaves}
    pl = subcct_placement(dmap, spec, sc)
    deck = SubCctDeck(subcct=sc.index, mode=mode, text="")

    members = sorted((set(sc.refs) | set(sc.attached)) - set(exclude), key=lambda r: [lf.ref for lf in flat.leaves].index(r) if r in leaves else 0)

    # ---------------------------------------------------------------- endpoints per routed net
    ground = {n.name for n in dmap.nets.values() if n.kind == "ground"}
    net_eps: Dict[str, List[str]] = {}  # design net -> endpoint keys (all its logical nets)
    for ln in pl.nets:
        dn = ln.get("design_net") or ""
        for ep in ln["endpoints"]:
            k = _key(ep, spec)
            if k not in net_eps.setdefault(dn, []):
                net_eps[dn].append(k)
    tap_of_part: Dict[Tuple[str, str], str] = {}  # (attached ref, net) -> instrument key
    boundary_tap: Dict[str, str] = {}
    for t in pl.taps:
        if not t.get("instrument"):
            continue
        k = _key((t["instrument"], "OUT"), spec)
        if t.get("reason") == "boundary port":
            boundary_tap[t["net"]] = k
        else:
            tap_of_part[(t["reason"].split(" (")[0], t["net"])] = k
    used_inst = set(tap_of_part.values())

    node_of_key: Dict[str, str] = {}
    for dn, keys in net_eps.items():
        if dn in ground or dn == "0":
            for k in keys:
                node_of_key[k] = "0" if (k in _RAILS_GROUND or mode == "ideal") else _ident(k)
            continue
        if mode == "ideal":
            for k in keys:
                node_of_key[k] = dn
            continue
        rail_keys = [k for k in keys if parse_endpoint([k, "RAIL"], spec).kind == "RAIL"]
        insts = [k for k in keys if k in used_inst]
        anchor = (rail_keys or insts or [k for k in keys if k not in boundary_tap.values()] or keys)[0]
        for k in keys:
            node_of_key.setdefault(k, dn if k == anchor else _ident(k))
    for g in _RAILS_GROUND:
        node_of_key.setdefault(g, "0")

    def collapse(node: str) -> str:
        """A member of a routed net becomes the net's node; other nodes stay as they are."""
        net = dmap.node_net.get(node)
        if net is None:
            return node
        if net in ground:
            return "0"
        if net in net_eps:
            return net
        return node

    # ESR / DCR kept as real elements: the capacitor's (inductor's) inner node stays its own node and
    # the series resistor joins it to the net, so output ripple keeps its ESR term
    member_set = set(members)
    inner: Set[str] = set()
    parasitic_host: Dict[str, Tuple[str, List[str]]] = {}  # ESR/DCR ref -> (host ref, shared inner nodes)
    for ref in members:
        p = by_ref.get(ref)
        lf = leaves.get(ref)
        if p is None or lf is None or p.cls != "PARASITIC" or not p.reason.startswith(("ESR of ", "DCR of ")):
            continue
        host = p.reason.split(" of ", 1)[1]
        hl = leaves.get(host)
        if host not in member_set or hl is None:
            continue
        shared_nodes = [n for n in lf.nodes if n in hl.nodes and n not in _RAILS_GROUND and n != "0"]
        inner.update(shared_nodes)
        parasitic_host[ref] = (host, shared_nodes)

    # ---------------------------------------------------------------- leaves
    lines: List[str] = []
    extra: List[str] = []
    elements: Set[str] = set()
    nodes_used: Set[str] = {"0"}
    inst_src = 0
    def placed_target(p, i: int, node: str) -> Optional[str]:
        """Where pin ``i`` of a placed (or carrier-absorbed) part lands on the board, if it does."""
        net = dmap.node_net.get(node)
        if p.cls in PLACEABLE:
            ep, _kind = _pin_endpoint(dmap, pl, p, i)
            if ep is not None:
                return node_of_key.get(_key(ep, spec))
        elif p.cls == "ABSORBED" and p.absorbed_by and net in net_eps:
            host = pl.sites.get(p.absorbed_by, {})
            bays = {host.get("bay")} | {b for b, prim in pl.spans.items() if prim == host.get("bay")}
            mine = [k for k in net_eps[net] if k.split(".")[0] in bays]
            if mine:
                return node_of_key.get(mine[0])
        return None

    def host_side(ref: str, node: str) -> Optional[str]:
        """The outer end of an ESR/DCR sits where its host's pin is: an inductor's DCR ends at the
        inductor tile's output pin (whose carrier also holds the output caps), not at whatever node
        anchors the routed net. Without this the switch current reaches the load node directly and
        the output caps sit behind the matrix switches."""
        hp = parasitic_host.get(ref)
        if hp is None or dmap.node_net.get(node) in ground or node in ("0", *_RAILS_GROUND):
            return None
        host, shared = hp
        hpart, hleaf = by_ref.get(host), leaves.get(host)
        if hpart is None or hleaf is None:
            return None
        for j, hn in enumerate(hleaf.nodes):
            if hn in shared and dmap.node_net.get(hn) == dmap.node_net.get(node):
                return placed_target(hpart, j, hn)
        return None

    for ref in members:
        lf = leaves.get(ref)
        p = by_ref.get(ref)
        if lf is None or p is None:
            continue
        new_nodes: List[str] = []
        for i, node in enumerate(lf.nodes):
            net = dmap.node_net.get(node)
            target = collapse(node)
            if node in inner:
                new_nodes.append(node)
                continue
            if p.cls in PLACEABLE or p.cls == "ABSORBED":
                target = placed_target(p, i, node) or target
            elif ref in parasitic_host and host_side(ref, node) is not None:
                target = host_side(ref, node)  # type: ignore[assignment]
            elif net is not None and (ref, net) in tap_of_part:
                k = tap_of_part[(ref, net)]
                inst_node = node_of_key.get(k, collapse(node))
                if mode == "matrix" and k.startswith("AWG") and inst_node != "0":
                    inst_src += 1
                    src = f"awgsrc{inst_src}"
                    extra.append(f"R_TAP{inst_src} {src} {inst_node} {AWG_R_OUT:g}")
                    target = src
                else:
                    target = inst_node
            new_nodes.append(target)
        if lf.kind == "V" and len(new_nodes) >= 2 and new_nodes[0] == new_nodes[1]:
            deck.dropped.append(f"{ref}: ammeter inside one routed net")
            continue
        if lf.kind == "A":
            new_nodes = list(lf.nodes)  # XSPICE: nodes live in the argument list
        line = _rewrite(lf.line, len(lf.nodes), new_nodes) if new_nodes != list(lf.nodes) else lf.line
        lines.append(line)
        elements.add(line.split()[0].lower())
        nodes_used.update(n.lower() for n in new_nodes)

    # Bench rails: a rail net whose regulator (or supply network) is in another Sub-CCT is held at
    # its voltage by the board's rail supply, as on the bench.
    fed: Set[str] = set()
    for ref in members:
        p = by_ref.get(ref)
        if p is None:
            continue
        for i, node in enumerate(p.nodes):
            net = dmap.node_net.get(node)
            if net is None:
                continue
            if p.cls in ("SOURCE", "SUPPLY", "SIM_ONLY") or (i < len(p.directions) and p.directions[i] == "out"):
                fed.add(net)
    driven_ports = {pt["net"] for pt in sc.ports if pt["direction"] == "drive"}
    rails = rails or {}
    for net, n in sorted(dmap.nets.items()):
        if net in driven_ports:
            continue
        replay = rails.get(net)
        if replay is None and (n.kind != "rail" or n.voltage is None or net in fed or net in set(no_bench_rails)):
            continue
        node = collapse(net) if net in dmap.node_net else net
        if node.lower() not in nodes_used or node == "0":
            continue
        safe = re.sub(r"[^A-Za-z0-9_]+", "_", net)
        src = replay if replay is not None else f"DC {n.voltage:g}"
        extra.append(f"V_RAIL_{safe} {node} 0 {src}")
        deck.sources.append({"net": net, "node": node, "source": src if len(src) < 80 else src[:77] + "...",
                             "tap": None, "kind": "rail", "replay": replay is not None})

    # Kelvin sense pins sit on the shunt's power terminals inside the tile
    if mode == "matrix":
        for ref, site in pl.sites.items():
            p = by_ref.get(ref)
            if site.get("type") != "tile" or p is None or not p.tile:
                continue
            for fn in TILE_PIN_MAPS[p.tile].functions(site.get("channel", 0)):
                if fn.sense_pin is None or fn.target[0] != "pin":
                    continue
                a = node_of_key.get(_key((site["bay"], fn.target[1]), spec))
                b = node_of_key.get(_key((site["bay"], fn.sense_pin), spec))
                if a and b and a != b:
                    extra.append(f"R_KELVIN_{site['bay']}_{fn.sense_pin} {a} {b} 1m")

    # ---------------------------------------------------------------- boundary ports
    for port in sc.ports:
        net = port["net"]
        dn_node = collapse(net) if net in dmap.nets else net
        tap = boundary_tap.get(net)
        safe = re.sub(r"[^A-Za-z0-9_]+", "_", net)
        if port["direction"] == "drive":
            n = dmap.nets.get(net)
            spec_txt = stimuli.get(net)
            if spec_txt is None:
                spec_txt = f"DC {abs(n.voltage) if (n is not None and n.voltage is not None and port['kind'] == 'power') else 0:g}"
            if mode == "matrix" and tap and port["kind"] == "signal":
                extra.append(f"V_BND_{safe} bnd_{safe} 0 {spec_txt}")
                extra.append(f"R_BND_{safe} bnd_{safe} {node_of_key.get(tap, dn_node)} {AWG_R_OUT:g}")
                at = node_of_key.get(tap, dn_node)
            elif mode == "matrix" and tap:
                at = node_of_key.get(tap, dn_node)
                extra.append(f"V_BND_{safe} {at} 0 {spec_txt}")
            else:
                at = dn_node
                extra.append(f"V_BND_{safe} {at} 0 {spec_txt}")
            deck.sources.append({"net": net, "node": at, "source": spec_txt, "tap": tap, "kind": port["kind"]})
            nodes_used.add(at.lower())
        elif port["direction"] == "observe":
            # the rest of the design sits beyond the port: on the board that is the scope tap
            at = node_of_key.get(tap, dn_node) if (mode == "matrix" and tap) else dn_node
            for ln in loads.get(net, []):
                # {name} is the same in every line of a port, so a series R-C can share its middle node
                extra.append(ln.replace("{node}", at).replace("{name}", safe))
            if net in loads:
                deck.loads.append({"net": net, "node": at, "lines": list(loads[net])})
        deck.probe[net] = (node_of_key.get(tap, dn_node) if (mode == "matrix" and tap and port["direction"] == "observe") else dn_node)

    # ---------------------------------------------------------------- matrix interconnect
    matrix_text = ""
    stress_probes: List[dict] = []
    if mode == "matrix" and pl.nets:
        b = bench or VirtualBench(spec)
        res = apply_placement(b, pl)
        deck.routing, deck.erc = res.get("routing"), res.get("erc")
        deck.switch_models = sorted({s for a in (b.last_routing.allocations if b.last_routing else []) for s in a.switches_used})
        deck.calibrated = not b.calibration.is_datasheet
        if not (deck.routing or {}).get("success", True):
            raise ValueError(f"S{sc.index} does not route: {deck.routing['failed'] if deck.routing else ''}")
        ex = b.export_spice_netlist(allow_partial=False, include_inductance=False, delay_model="lumped")
        port_nodes: List[str] = []
        for k in ex.port_map:
            node = node_of_key.get(k)
            if node is None:
                node = "0" if k in _RAILS_GROUND else _ident(k)
            port_nodes.append(node)
            if k.startswith("SCOPE_CH") and node != "0":
                extra.append(f"R_SCOPE_{_ident(k)[2:]} {node} 0 {SCOPE_R_IN:g}")
        extra.append(f"XMATRIX {' '.join(port_nodes)} 0 {ex.top_subckt_name}")
        matrix_text = ex.spice_text
        nodes_used.update(n.lower() for n in port_nodes)
        outer = dict(zip(ex.port_map.keys(), port_nodes))  # endpoint key -> node in this deck
        stress_probes = _stress_probes(ex, outer, spec)
    for ln in extra:
        toks = ln.split()
        elements.add(toks[0].lower())
        nodes_used.update(t.lower() for t in toks[1:3])

    # ---------------------------------------------------------------- directives
    def rename(node: str) -> str:
        return collapse(node.lower())

    directives = []
    for d in design.directives:
        kw = d.keyword
        if kw == ".end":
            continue
        if analyses is not None and kw in (".tran", ".ac", ".dc", ".op", ".noise", ".tf", ".sens", ".pz", ".disto"):
            continue
        if kw == ".meas" or kw == ".measure":
            if not keep_meas:
                continue
            text = _rename_vectors(d.text, rename)
            ok = True
            for m in _VEC_IN_EXPR.finditer(text):
                fn, a, b2 = m.group(1).lower(), m.group(2).lower(), (m.group(3) or "").lower()
                if fn == "i":
                    if a not in elements:
                        ok = False
                elif a not in nodes_used or (b2 and b2 not in nodes_used):
                    ok = False
            name = d.text.split()[2] if len(d.text.split()) > 2 else "?"
            if ok:
                directives.append(text)
                deck.meas.append(name.lower())
            else:
                deck.dropped.append(f".meas {name}: reads a node or current outside S{sc.index}")
            continue
        if kw in (".ic", ".nodeset"):
            text = _rename_vectors(d.text, rename)
            if all((m.group(2).lower() in nodes_used) for m in _VEC_IN_EXPR.finditer(text)):
                directives.append(text)
            else:
                deck.dropped.append(f"{kw}: names a node outside S{sc.index}")
            continue
        if kw in (".save", ".probe", ".print", ".plot"):
            continue
        directives.append(d.text)
    directives = list(analyses or []) + directives
    probe_lines: List[str] = []
    if mode == "matrix" and keep_meas and matrix_text:
        kind = next((k for k in ("tran", "dc") if any(d.split()[0].lower() == f".{k}" for d in directives if d.split())), None)
        if kind:
            # Each switch current goes into a B-source node (1 V = 1 A) that the .meas lines read.
            # Not par('...'): ngspice allows at most 99 par() calls per deck ("More than 99 function
            # calls to par()"), and a large Sub-CCT has more rated switch branches than that. ngspice
            # turns par() into the same B-source internally, so the numbers do not change.
            # |I| in the node serves both: MAX |I| is the peak, and RMS(|I|) = RMS(I).
            for i, sp in enumerate(stress_probes):
                name = f"tessera_isw{i}"
                node = f"{SWITCH_PROBE_NODE}{i}"
                probe_lines.append(f"B{node} {node} 0 V=abs({sp['expr']})")
                peak_node = node
                if kind == "tran" and sp["peak_limit_a"] > sp["limit_a"]:
                    # A power switch heats over microseconds. A switch-node edge into the open switches'
                    # capacitance is tens of amps for a nanosecond, so its peak is read behind a filter.
                    peak_node = f"{node}_slow"
                    probe_lines += [f"R{peak_node} {node} {peak_node} {PEAK_FILTER_R:g}",
                                    f"C{peak_node} {peak_node} 0 {PEAK_FILTER_S / PEAK_FILTER_R:g}"]
                directives.append(f".meas {kind} {name} MAX v({peak_node})")
                entry = {k: v for k, v in sp.items() if k != "expr"} | {"meas": name, "node": node, "peak_node": peak_node}
                if kind == "tran":  # the rating is a continuous current: RMS over the run decides
                    directives.append(f".meas tran {name}_rms RMS v({node})")
                    entry["meas_rms"] = f"{name}_rms"
                deck.stress.append(entry)

    defs: List[str] = []
    if design.globals:
        defs.append(".global " + " ".join(design.globals))
    for k, v in design.params:
        defs.append(f".param {k}={v}")
    defs.extend(design.funcs)
    for m in design.models.values():
        defs.append(m.text)
    defs.extend(flat.extra_models)
    for s_ in design.subckts.values():
        s_.write(defs)
    body: List[str] = []
    if matrix_text:
        body.append("* ---- board interconnect (route-to-SPICE back-annotation)")
        body.extend(matrix_text.rstrip().splitlines())
    body.append(f"* ---- S{sc.index} parts")
    body.extend(lines)
    body.append("* ---- boundary sources, loads, instrument models")
    body.extend(extra)
    if probe_lines:
        body.append("* ---- switch current probes (V = |I| in A; read by the tessera_isw* .meas lines)")
        body.extend(probe_lines)
    deck.defs, deck.body, deck.directives = defs, body, list(directives) + list(extra_lines)
    out: List[str] = [f"* Tessera Sub-CCT S{sc.index} of {design.title.lstrip('* ').strip() or 'design'} ({mode})"]
    out.append("* Written by Tessera (ADR-002 stage 4): Sub-CCT parts, boundary sources"
               + (", back-annotated board interconnect" if mode == "matrix" else ""))
    out.extend(defs)
    out.extend(body)
    out.extend(deck.directives)
    out.append(".end")
    deck.text = "\n".join(_wrap(line) for line in out) + "\n"
    return deck
