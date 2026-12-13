import sys; sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[4] / "virtual-bench")); sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[4] / "virtual-bench" / "tests"))
from test_design_import import KICAD_AMP
from virtual_bench.design_ir import parse_kicad_design
from virtual_bench.design_map import map_design
from virtual_bench.placer import place_parts, apply_placement
from virtual_bench.bench_api import VirtualBench
from virtual_bench.spec import build_board_spec
amp = KICAD_AMP.replace('(comp (ref "C1")', '(comp (ref "R2") (value "100") (libsource (lib "Device") (part "R")))\n    (comp (ref "C1")')
amp = amp.replace('(net (code "4") (name "/OUT")', '(net (code "4") (name "/OUT") (node (ref "R2") (pin "1"))')
amp = amp.replace('(net (code "1") (name "GND")', '(net (code "1") (name "GND") (node (ref "R2") (pin "2"))')
m = map_design(parse_kicad_design("amp.net", amp))
spec = build_board_spec("rev1"); pl = place_parts(m, spec)
print("sites", pl.sites.keys())
for n in pl.nets: print(n["name"], n["est_current_ma"], n["max_voltage_v"], n["endpoints"])
res = apply_placement(VirtualBench(spec), pl)
print("route", res["routing"]["success"], "erc passed", res["erc"]["passed"], [e.get("code") for e in res["erc"].get("errors",[])], [w.get("code") for w in res["erc"].get("warnings",[])])
print("import issues:", [ (i.severity, i.message[:90]) for i in m.issues])
print("nets:", {k:(v.kind, len(getattr(v,'pins',[]) or [])) for k,v in m.nets.items()})
