"""Global-lane budget of a hierarchical board: a Clos-style non-blocking check (ADR-004, #83).

The global lanes of a module build (``ABUS_G*``, ``HV_ABUS_G*``, ``OD_BUS_G*``) are shared buses:
one lane carries one net across every module, and an instrument sits only on global lanes. Clos
(1953) sizes a three-stage network by the connections one ingress switch can send: strictly
non-blocking needs m >= 2n - 1 middle switches, rearrangeably non-blocking m >= n. On Tessera a
lane is one wire, not a middle switch with its own links, so the bound is board-wide: when every
endpoint that taps a global lane taps all of them (full access, checked here), a net that needs a
global lane is blocked only when every lane already carries a net. So the board is strictly
non-blocking up to ``lanes`` such nets, in any order, and no lane count short of the worst-case
demand makes it non-blocking for every design.

``global_lane_budget`` reports that structure and the worst case; ``global_lane_demand`` counts
what a routing actually uses. docs/research/published-literature.md §1.2 and ADR-004.
"""

from __future__ import annotations

from typing import Dict, List, Optional

from .router import AutoRouter, RoutingResult
from .spec import BoardSpec

_POOLS = ("analog", "hv", "od")


def _lanes(spec: BoardSpec, pool: str) -> List[str]:
    if pool == "analog":
        return list(spec.global_analog_lanes)
    if pool == "hv":
        return list(spec.global_hv_lanes)
    return list(spec.global_od_lanes)


def global_lane_budget(spec: BoardSpec, router: Optional[AutoRouter] = None) -> Dict[str, object]:
    """Lanes, access and worst-case demand per global pool (empty pools for a flat board).

    Per pool: ``lanes``; ``endpoints_per_module`` (module pins and RC terminals with a switch onto a
    lane); ``board_endpoints`` (instruments, which sit only on global lanes); ``full_access`` (every
    endpoint reaches every lane); ``worst_case_nets`` (most nets that could need a lane at once:
    every endpoint paired with one on another module or an instrument); ``clos_strict_lanes`` and
    ``clos_rearrangeable_lanes`` (what Clos's conditions would ask for with n = the busiest module's
    endpoints, for comparison); ``nonblocking_up_to`` (nets that always route in any order: the lane
    count with full access, else 0 = not checked).
    """
    out: Dict[str, object] = {"profile": spec.profile_id, "hierarchical": spec.hierarchical,
                              "modules": spec.num_modules if spec.hierarchical else 1}
    if not spec.hierarchical:
        for pool in _POOLS:
            out[pool] = {"lanes": 0}
        return out
    g = (router or AutoRouter(spec)).base_graph
    for pool in _POOLS:
        lanes = [b for b in _lanes(spec, pool) if b in g]
        # rails (the GND reference tap) are not exclusive endpoints: a GND net needs a global lane only
        # when it crosses modules, which the module endpoints already count
        endpoints = sorted({n for b in lanes for n in g.neighbors(b) if g.nodes[n].get("kind") != "RAIL"})
        full = all(g.has_edge(n, b) for n in endpoints for b in lanes)
        per_module: Dict[int, int] = {}
        board = 0
        for n in endpoints:
            m = spec.node_module(n)
            if m is None:
                board += 1
            else:
                per_module[m] = per_module.get(m, 0) + 1
        module_eps = sum(per_module.values())
        busiest = max(per_module.values(), default=0)
        # a net needs endpoints on two modules, or one plus an instrument: the most such pairs from
        # groups (modules, instruments) is min(T // 2, T - largest group)
        total = module_eps + board
        worst = min(total // 2, total - max(busiest, board)) if per_module else 0
        out[pool] = {
            "lanes": len(lanes),
            "full_access": full,
            "endpoints_per_module": {str(m): per_module[m] for m in sorted(per_module)},
            "board_endpoints": board,
            "worst_case_nets": worst,
            "clos_strict_lanes": 2 * busiest - 1 if busiest else 0,
            "clos_rearrangeable_lanes": busiest,
            "nonblocking_up_to": len(lanes) if full else 0,
        }
    return out


def global_lane_demand(spec: BoardSpec, routing: RoutingResult) -> Dict[str, int]:
    """Global lanes a routing's nets hold as their own lane, per pool (stacked copies not counted)."""
    pools = {pool: set(_lanes(spec, pool)) for pool in _POOLS}
    used = {pool: 0 for pool in _POOLS}
    for a in routing.allocations:
        for pool, lanes in pools.items():
            if a.resource in lanes:
                used[pool] += 1
    return used
