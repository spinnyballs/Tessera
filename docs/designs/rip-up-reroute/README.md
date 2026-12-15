# Rip-up and reroute, and the global-lane budget

*Takeaway 4 of the [literature survey](../../research/published-literature.md) (PathFinder and Clos), audit
finding RT-04. Twin: `virtual_bench/router.py` (`AutoRouter._reroute`), `virtual_bench/lane_budget.py`. Tests:
`virtual-bench/tests/test_reroute.py`. Numbers: `python scripts/reroute_report.py` (from `virtual-bench/`, about a
minute).*

## Summary

- The router now has a rip-up and reroute pass. When the first pass leaves a net without a lane although lanes of its
  class reach all its endpoints, it moves routed nets to other lanes to make room. It is exact: it routes the nets
  whenever any lane assignment exists, and moves as few routed nets as it can.
- **No circuit in the repo that failed to route before routes now**, because none of them failed for lack of a
  rip-up. The ±12 V Sallen-Key (RT-04) puts its op-amp's inputs on pins with no HV tap, the two stress buck decks
  wire a power-relay pin into a signal net, and the dual-fan on Rev-1 ties two supplies to the one `VOUT_PWR` bus.
  Rip-up cannot fix any of these, so RT-04 still needs decision B3 (more HV taps, an HV-aware placer, or promoting
  only nets that really swing past ±6 V).
- What changes for those circuits is the reason. A net no lane can reach is now called a placement problem (and the
  Studio banner no longer tells you to free lanes), and a real shortage names the nets that compete and the lanes
  they compete for.
- Where rip-up helps today is sticky re-routing on the module builds: a net that once spilled onto a global lane
  kept it after a bridge line freed up, so a later cross-module net failed until you pressed **Re-route from
  scratch**. 12 to 20 of 600 such random edit sessions now route that did not. On fresh routes and ordinary sticky
  edits the first pass was already optimal in all 4,800 random designs.
- Nothing that routed before changed: all 153 Sub-CCT routings of the repo's decks on four profiles, every preset,
  and the KEY_N_DOCK power sheet get the same lanes as before.
- The 16 global analog lanes are strictly non-blocking up to 16 nets that need one (every module pin and instrument
  reaches every lane), so the limit is board-wide. The worst case is 65 such nets; the largest design in the repo
  (dual-fan) needs 8.

## How the pass works

The first pass is unchanged: classes in priority order (most constrained first), net by net, sticky lanes kept.
For each net it now records every lane of its class that reaches all its endpoints. A net with no such lane fails
at once as a placement problem. A net whose lanes are all taken waits for the second pass.

Every Tessera route is a star onto one lane, so "which net gets which lane" is a bipartite matching between nets
and lanes. For a waiting net the pass searches breadth-first for the shortest chain "take lane A from net X, X
moves to lane B, Y moves off B to a free lane C", then shifts every net on the chain one step (an augmenting path).
The shortest chain moves the fewest routed nets. If no chain exists for any waiting net, no lane assignment routes
them all (Berge's theorem), and the nets and lanes the search reached are exactly the set that competes for too few
lanes, which the failure reason names.

**Why not iterate PathFinder itself.** PathFinder (McMurchie and Ebeling, 1995) lets nets share wires, raises the
cost of over-used wires (now and historically) and reroutes until nothing is shared. It is a heuristic because
routing a net as a tree through many shared wires is NP-hard. With one lane per net the problem is a matching,
which augmenting paths solve exactly in polynomial time, so the router gets PathFinder's outcome (nets negotiate
who moves) plus a proof when it fails. PathFinder becomes the right tool once a net can need several lane segments,
for example segmented global lanes beyond 48 bays (ADR-004).

What stays the same: the loop-local rule and project tiles (placement), force/sense ERC and every other ERC check
(run on the final routing), path stacking (runs after the rip-up pass, on lanes nothing uses), sticky routing (a
kept net moves only when that is the only way to route another net, and it is then listed in `moved_nets`), and the
bay and lane counts (read from the board profile). `AutoRouter(..., reroute=False)` runs the first pass alone.

`RoutingResult` gains `rerouted_nets` (nets the pass routed) and `ripped_up_nets` (nets it moved to make room);
Studio's event log says "rip-up and reroute fitted X by moving Y".

## Results

### Circuits that did not route before

From `scripts/reroute_report.py` section 1 (all four profiles unless noted):

| Circuit | Nets | Before and after | Why |
| :-- | :-- | :-- | :-- |
| `sallen_key_pm12v` (RT-04) | `N2`, `OUT` | fails | ±12 V op-amp nets on `IN−`/`IN+` pins (P2/P3), and HV taps exist only on P1/P6/P7. No lane reaches the pins. |
| `buck12_pwm_load`, `buck12_pwm_load_board` (stress) | `LX`, `FBS`, `PH`, `LXA` | fails | A power-relay pin (`P0.P2` etc.) wired into a bridge or analog net. No lane reaches both. |
| `dual_fan_demo`, Rev-1 only | `V5` | fails | `V12` and `V5` both tie to `VOUT_PWR`, which has one relay bus. "2 net(s) (V5, V12) compete for 1 lane(s) (PWR_VOUT_BUS)". |

Reasons before and after, for `LX`:

- before: `No free BRIDGE line reaching all endpoints (check digital bridge pins)`, which the banner read as "the
  fabric ran out of lanes".
- after: `No BRIDGE line reaches all endpoints (check digital bridge pins): P0.P2 has no switch onto any of these
  lanes. This is a placement problem, not a full fabric: move the part so the net joins pins that share a lane`.

### Random designs

From `scripts/reroute_report.py --trials 100` section 2. "Sticky edit" routes 80 % of the nets, deletes 30 % of
those and adds the rest, as Studio does. "Bridge spill" first routes 4 to 14 digital-to-analog nets (a module has 4
bridge lines, so some spill onto global lanes), then deletes some and adds cross-module and instrument nets.

| Profile | Routing | Designs | Route with rip-up | First pass alone | Rescued by rip-up |
| :-- | :-- | ---: | ---: | ---: | ---: |
| rev1 | fresh | 600 | 566 | 566 | 0 |
| rev1 | sticky edit | 600 | 585 | 585 | 0 |
| tessera-24 | fresh | 600 | 555 | 555 | 0 |
| tessera-24 | sticky edit | 600 | 590 | 590 | 0 |
| tessera-24-modular | fresh | 600 | 347 | 347 | 0 |
| tessera-24-modular | sticky edit | 600 | 462 | 462 | 0 |
| tessera-24-modular | sticky edit, bridge spill | 600 | 435 | 423 | 12 |
| tessera-24-a4 | fresh | 600 | 360 | 360 | 0 |
| tessera-24-a4 | sticky edit | 600 | 475 | 475 | 0 |
| tessera-24-a4 | sticky edit, bridge spill | 600 | 437 | 417 | 20 |

The first pass is already optimal on fresh routes because the lane pools are nested (a module's local lanes, then
its bridge lines, then the global lanes reach a superset of pins) and it routes the most constrained class first.
The bus-sizing Monte Carlo's trial circuits (`benchmark_bus_sizing`: 500 trials on 20 Rev-1 bus configurations)
route the same 10,000 times with and without the pass. `test_reroute_routes_exactly_when_a_lane_assignment_exists`
checks the pass against an independent bipartite matching on 300 random edit sessions; about one in ten had no
assignment, and the router said so in each.

Rev-1 also has a hand-sized case: an electronic-load net listed before a `LOAD_BUS` rail net takes `PWR_LOAD_BUS`
first, and the rail net, which can only use that bus, failed. Now the load net moves to `PWR_VOUT_BUS`.

### No regressions

Every Studio preset on every profile it loads on, all 153 Sub-CCT routings of the repo's 37 decks on the four
profiles, and the KEY_N_DOCK power sheet route to the same lanes, stacked lanes, resistance and capacitance as on
`main`. The golden-circuit, dual-fan and KEY_N_DOCK board results are built from those routes, so they are unchanged.

## Global-lane budget (Clos check)

`lane_budget.global_lane_budget(spec)`, report section 3:

| Profile | Pool | Lanes | Full access | Endpoints per module | Instruments | Worst-case nets | Clos strict / rearrangeable | Non-blocking up to |
| :-- | :-- | ---: | :-- | :-- | ---: | ---: | :-- | ---: |
| tessera-24-modular | analog | 16 | yes | 41, 41, 41 | 7 | 65 | 81 / 41 | 16 |
| tessera-24-modular | hv | 2 | yes | 9, 9, 9 | 3 | 15 | 17 / 9 | 2 |
| tessera-24-modular | od | 2 | yes | 6, 6, 6 | 0 | 9 | 11 / 6 | 2 |
| tessera-24-a4 | analog | 16 | yes | 41, 41, 41 | 7 | 65 | 81 / 41 | 16 |

- Clos (1953) sizes a three-stage switch by the connections one ingress switch sends: strictly non-blocking with
  m ≥ 2n − 1 middle switches, rearrangeably with m ≥ n. A Tessera global lane is one shared wire across all
  modules, not a middle switch with its own links, and every one of a module's 41 global-capable endpoints (24
  analog pins, 9 digital bridge pins, 4 power control pins, 4 RC terminals) and every instrument reaches every lane.
  So a net that needs a global lane is blocked only when all 16 carry nets: **the board is strictly non-blocking up
  to 16 such nets, board-wide**, and no design with more than 16 can route. `test_global_lanes_are_nonblocking_up_to_the_lane_count`
  routes 16 random global nets in random order among local nets every time, and 17 always names the 16 lanes.
- The worst case is 65 global nets (every endpoint paired across modules or with an instrument). Clos's per-module
  conditions would ask for 81 or 41 lanes. 16 is sized for real designs, not the worst case:

  | Circuit (largest Sub-CCT on `tessera-24-modular`) | Global lanes | Instrument nets | Cross-module nets |
  | :-- | ---: | ---: | ---: |
  | dual_fan_demo | 8 | 3 | 5 |
  | dual_fan_frontend_ac | 7 | 3 | 4 |
  | filter_chain | 3 | 1 | 2 |
  | KEY_N_DOCK power sheet | 4 | 3 | 1 |

- Before this change the 16 were not reachable in practice: a sticky net could hold a global lane it did not need.
  With the rip-up pass the router fails only when more than 16 nets truly need a global lane.
- **Scaling (#83).** The lanes are shared by every module, so 16 does not grow with the module count, and instruments
  (up to 7 on one bench) come out of the same 16. At the dual-fan's density (5 cross-module nets on 3 modules) and
  with all 7 instruments in use, 16 lanes cover about 5 modules; with the dual-fan's 3 instruments 7 to 8. So 48
  bays fit, and 96 bays (12 modules) would need about 20 cross-module nets plus instruments, more than 16. That is
  the same line where ADR-004 already needs segmented lanes for capacitance, and segmented lanes are where a
  PathFinder-style router (nets over several lane segments) earns its place.

## Left open

- RT-04 itself: decision B3 in the [audit report](../../audit/2026-12/README.md) (more HV taps per analog bay, an
  HV-aware placer, or promoting only nets that swing past ±6 V). Each needs Roshan's call; the first is a board change.
- The dual-fan on Rev-1 needs a second `VOUT_PWR`-class bus or a placer that sends the second supply elsewhere.
- The stress buck decks wire a power-relay pin into a signal net; the placer could refuse that before routing.
