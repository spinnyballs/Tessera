"""Rip-up and reroute: what it changes, and the global-lane budget (docs/designs/rip-up-reroute).

    python scripts/reroute_report.py              # all sections, about a minute
    python scripts/reroute_report.py --trials 50  # fewer random designs

1. Every circuit in the repo (test fixtures, docs decks), imported and placed on every board profile:
   the nets that do not route, with and without the rip-up pass, and why.
2. Random designs on every profile, routed from scratch and as sticky edits: how often the first pass
   alone leaves a net without a lane that the rip-up pass then fits.
3. The global-lane budget of the module builds (Clos check) and what the repo's designs use.
"""

from __future__ import annotations

import argparse
import random
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from virtual_bench.bench_api import VirtualBench  # noqa: E402
from virtual_bench.design_ir import parse_spice_design  # noqa: E402
from virtual_bench.design_map import map_design  # noqa: E402
from virtual_bench.lane_budget import global_lane_budget, global_lane_demand  # noqa: E402
from virtual_bench.partitioner import partition_design  # noqa: E402
from virtual_bench.placer import apply_placement  # noqa: E402
from virtual_bench.router import AutoRouter, LogicalNet  # noqa: E402
from virtual_bench.spec import BOARD_PROFILES, TILE_LIBRARY, BoardSpec, TileDef, build_board_spec  # noqa: E402


def cause(reason: str) -> str:
    if "no HV tap" in reason:
        return "HV net on a pin with no HV tap"
    if "placement problem" in reason:
        return "no lane reaches the pins (placement)"
    if "compete for" in reason:
        return "more nets than lanes (capacity)"
    return reason[:60]


def decks() -> List[Path]:
    found = sorted((ROOT / "tests" / "fixtures").rglob("*.cir")) + sorted((REPO / "docs").rglob("*.cir"))
    return [p for p in found if "golden_models" not in p.name]


def repo_circuits() -> None:
    print("## 1. Repo circuits that do not route (first pass -> with rip-up)\n")
    print("| Circuit | Profile | Sub-CCT | Net | First pass | With rip-up | Cause |")
    print("| :-- | :-- | :-- | :-- | :-- | :-- | :-- |")
    routings = same = 0
    for path in decks():
        files = {path.name: path.read_text(encoding="utf-8")}
        for lib in path.parent.glob("*.lib"):
            files[lib.name] = lib.read_text(encoding="utf-8")
        dmap = map_design(parse_spice_design(path.name, files))
        for profile in BOARD_PROFILES:
            spec = build_board_spec(profile)
            part = partition_design(dmap, spec, loop_local=True)
            for sc in part.subccts:
                if not sc.fits or sc.placement is None or not sc.placement.nets:
                    continue
                runs = []
                for reroute in (False, True):
                    bench = VirtualBench(spec)
                    bench.router.reroute = reroute
                    apply_placement(bench, sc.placement)
                    runs.append(bench.last_routing)
                old, new = runs
                routings += 1
                lanes = lambda r: {a.net_name: (a.resource, tuple(a.stack_buses)) for a in r.allocations}  # noqa: E731
                same += lanes(old) == lanes(new)
                for net, why in dict(old.failed_nets + new.failed_nets).items():
                    after = dict(new.failed_nets)
                    print(f"| {path.name} | {profile} | {sc.name} | {net} | fails | "
                          f"{'fails' if net in after else '**routes**'} | {cause(after.get(net, why))} |")
    print(f"\n{routings} Sub-CCT routings compared; {same} have identical lanes with and without the pass.\n")


# ----------------------------------------------------------------------------- random designs

POOL = {"DIGITAL": ["RP2040_XIAO", "ESP32C3_MINI", "BME280_I2C", "MCP3202_SPI_ADC", "ADS1115_ADC"],
        "ANALOG": ["OPA172_OPAMP", "LM358_DUAL_OPAMP", "PASSIVE_RC_PAIR", "INA219_CSA"],
        "POWER": ["TPS5430_BUCK", "INDUCTOR_10UH", "SHUNT_100MOHM"]}


def random_design(spec: BoardSpec, rng: random.Random, density: float) -> Tuple[Dict[str, TileDef], List[LogicalNet]]:
    """Random tiles and AUTO nets: analog (some with an instrument or GND), digital-to-analog
    bridges, digital nets inside one module. ``density`` = share of free pins wired."""
    seated = {b: TILE_LIBRARY[rng.choice(POOL[bay.zone])] for b, bay in spec.bays.items() if rng.random() < 0.85}
    pins: Dict[str, list] = {"analog": [], "bridge": [], "dig": [], "ctrl": []}
    for b, t in seated.items():
        bay = spec.bays[b]
        for p, d in t.pins.items():
            if d.role == "NC":
                continue
            if bay.zone == "ANALOG" and p in bay.analog_pins:
                pins["analog"].append((b, p))
            elif bay.zone == "DIGITAL":
                pins["bridge" if p in bay.bridge_pins else "dig"].append((b, p))
            elif bay.zone == "POWER" and p in bay.power_ctrl_pins:
                pins["ctrl"].append((b, p))
    pins["analog"] += [(rc, t) for rc in spec.rc_blocks for t in ("T1", "T2")]
    for v in pins.values():
        rng.shuffle(v)
    insts = list(spec.scope_channels) + list(spec.awg_channels) + ["DMM_SMU"]
    rng.shuffle(insts)
    nets: List[LogicalNet] = []
    for i in range(int(len(pins["analog"]) * density / 2)):
        if len(pins["analog"]) < 2:
            break
        eps = [pins["analog"].pop(), pins["analog"].pop()]
        if pins["analog"] and rng.random() < 0.3:
            eps.append(pins["analog"].pop())
        if insts and rng.random() < 0.25:
            eps.append((insts.pop(), "IN"))
        elif rng.random() < 0.08:
            eps.append(("GND", "RAIL"))
        nets.append(LogicalNet(f"A{i}", eps))
    for i in range(int(len(pins["bridge"]) * density)):
        other = pins["analog"] if pins["analog"] and rng.random() < 0.7 else pins["ctrl"]
        if not pins["bridge"] or not other:
            break
        nets.append(LogicalNet(f"B{i}", [pins["bridge"].pop(), other.pop()]))
    module = (lambda ep: spec.bays[ep[0]].module) if spec.hierarchical else (lambda ep: 0)
    for i in range(int(len(pins["dig"]) * density / 2)):
        if not pins["dig"]:
            break
        a = pins["dig"].pop()
        mate = next((q for q in pins["dig"] if module(q) == module(a)), None)
        if mate is not None:
            pins["dig"].remove(mate)
            nets.append(LogicalNet(f"D{i}", [a, mate]))
    rng.shuffle(nets)
    return seated, nets


def bridge_spill_session(spec: BoardSpec, rng: random.Random) -> Tuple[List[LogicalNet], List[LogicalNet]]:
    """Module boards: digital-to-analog nets first (a module has few bridge lines, so some spill
    onto global lanes), then delete some and add cross-module and instrument nets."""
    mods = range(spec.num_modules)
    analog = {m: [(b, p) for b, bay in spec.bays.items() if bay.zone == "ANALOG" and bay.module == m
                  for p in bay.analog_pins] for m in mods}
    bridge = {m: [(b, p) for b, bay in spec.bays.items() if bay.zone == "DIGITAL" and bay.module == m
                  for p in bay.bridge_pins] for m in mods}
    for v in list(analog.values()) + list(bridge.values()):
        rng.shuffle(v)
    insts = list(spec.scope_channels) + list(spec.awg_channels) + ["DMM_SMU"]
    rng.shuffle(insts)
    first: List[LogicalNet] = []
    for i in range(rng.randint(4, 14)):
        m = rng.choice(list(mods))
        if bridge[m] and analog[m]:
            first.append(LogicalNet(f"M{i}", [bridge[m].pop(), analog[m].pop()], net_class="MIXED_BRIDGE"))
    then: List[LogicalNet] = [n for n in first if rng.random() > 0.3]
    for i in range(rng.randint(4, 20)):
        m, m2 = rng.sample(list(mods), 2)
        if insts and rng.random() < 0.25 and analog[m]:
            then.append(LogicalNet(f"I{i}", [analog[m].pop(), (insts.pop(), "IN")], net_class="ANALOG_SIGNAL"))
        elif analog[m] and analog[m2]:
            then.append(LogicalNet(f"X{i}", [analog[m].pop(), analog[m2].pop()], net_class="ANALOG_SIGNAL"))
    rng.shuffle(then)
    return first, then


def random_designs(trials: int) -> None:
    print("## 2. Random designs: nets the first pass alone leaves without a lane\n")
    print("| Profile | Routing | Designs | Route with rip-up | First pass alone | Rescued by rip-up |")
    print("| :-- | :-- | ---: | ---: | ---: | ---: |")
    for profile in BOARD_PROFILES:
        spec = build_board_spec(profile)
        rr, first = AutoRouter(spec), AutoRouter(spec, reroute=False)
        for mode in ("fresh", "sticky edit"):
            rng = random.Random(f"{profile}-{mode}")
            n = ok = ok_first = 0
            for density in (0.2, 0.3, 0.4, 0.5, 0.7, 1.0):
                for _ in range(trials):
                    seated, nets = random_design(spec, rng, density)
                    prev = None
                    if mode == "sticky edit":
                        # route most of it, delete some nets, add the rest (Studio routes sticky)
                        rng.shuffle(nets)
                        cut = int(len(nets) * 0.8)
                        prev = rr.route(nets[:cut], seated)
                        nets = [x for x in nets[:cut] if rng.random() > 0.3] + nets[cut:]
                    n += 1
                    ok += rr.route(nets, seated, previous=prev, collect_allocations=prev is not None).success
                    ok_first += first.route(nets, seated, previous=prev, collect_allocations=prev is not None).success
            print(f"| {profile} | {mode} | {n} | {ok} | {ok_first} | {ok - ok_first} |")
        if spec.hierarchical:
            rng = random.Random(f"{profile}-spill")
            n = ok = ok_first = 0
            for _ in range(trials * 6):
                first_nets, nets = bridge_spill_session(spec, rng)
                prev = rr.route(first_nets, {})
                n += 1
                ok += rr.route(nets, {}, previous=prev).success
                ok_first += first.route(nets, {}, previous=prev).success
            print(f"| {profile} | sticky edit, bridge spill | {n} | {ok} | {ok_first} | {ok - ok_first} |")
    print()


def lane_budget() -> None:
    print("## 3. Global-lane budget (Clos check)\n")
    print("| Profile | Pool | Lanes | Full access | Endpoints per module | Instruments | Worst-case nets "
          "| Clos strict / rearrangeable | Non-blocking up to |")
    print("| :-- | :-- | ---: | :-- | :-- | ---: | ---: | :-- | ---: |")
    for profile in BOARD_PROFILES:
        b = global_lane_budget(build_board_spec(profile))
        if not b["hierarchical"]:
            continue
        for pool in ("analog", "hv", "od"):
            p = b[pool]
            print(f"| {profile} | {pool} | {p['lanes']} | {'yes' if p['full_access'] else 'no'} | "
                  f"{', '.join(str(v) for v in p['endpoints_per_module'].values())} | {p['board_endpoints']} | {p['worst_case_nets']} | "
                  f"{p['clos_strict_lanes']} / {p['clos_rearrangeable_lanes']} | {p['nonblocking_up_to']} |")
    print("\nGlobal analog lanes the repo's designs hold (tessera-24-modular, largest Sub-CCT):\n")
    print("| Circuit | Global lanes | of which instrument nets | Cross-module nets |")
    print("| :-- | ---: | ---: | ---: |")
    spec = build_board_spec("tessera-24-modular")
    rows = []
    for path in decks():
        files = {path.name: path.read_text(encoding="utf-8")}
        for lib in path.parent.glob("*.lib"):
            files[lib.name] = lib.read_text(encoding="utf-8")
        part = partition_design(map_design(parse_spice_design(path.name, files)), spec, loop_local=True)
        best: Optional[Tuple[int, int]] = None
        for sc in part.subccts:
            if not sc.fits or sc.placement is None or not sc.placement.nets:
                continue
            bench = VirtualBench(spec)
            apply_placement(bench, sc.placement)
            used = global_lane_demand(spec, bench.last_routing)["analog"]
            inst = sum(1 for a in bench.last_routing.allocations if a.resource.startswith("ABUS_G")
                       and any(br.endpoint.startswith(("SCOPE", "AWG", "DMM")) for br in a.branches))
            if best is None or used > best[0]:
                best = (used, inst)
        if best and best[0]:
            rows.append((best[0], path.name, best[1]))
    for used, name, inst in sorted(rows, reverse=True)[:8]:
        print(f"| {name} | {used} | {inst} | {used - inst} |")
    print()


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--trials", type=int, default=100, help="random designs per density step (default 100)")
    args = ap.parse_args()
    repo_circuits()
    random_designs(args.trials)
    lane_budget()


if __name__ == "__main__":
    main()
