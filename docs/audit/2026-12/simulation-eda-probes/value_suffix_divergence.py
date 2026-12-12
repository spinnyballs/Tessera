import sys; sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[4] / "virtual-bench"))
from virtual_bench.deck_runner import run_deck
from virtual_bench.design_ir import parse_spice_design
from virtual_bench.design_map import map_design
t = """* 4k7 divider
V1 in 0 10
R1 in out 4k7
R2 out 0 1k
.tran 1u 10u
.meas tran vout AVG v(out)
.end"""
r = run_deck("a.cir", {"a.cir": t}); print("ngspice vout", r["measurements"], "expected if 4700:", 10*1000/5700, "if 4000:", 10*1000/5000)
m = map_design(parse_spice_design("a.cir", {"a.cir": t}))
for p in m.parts: print(p.ref, getattr(p, "value", None), getattr(p,"cls",None))
