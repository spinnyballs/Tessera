import sys, traceback
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[4] / "virtual-bench"))
from virtual_bench.design_ir import parse_spice_design, flatten
from virtual_bench import spice_expr
decks = {
 "ltspice_style": """* LTspice export
V1 in 0 PULSE(0 5 0 1n 1n 1u 2u)
R1 in out 1k tol=1%
C1 out 0 100n Rser=10m
.step param R 1k 10k 1k
.tran 10u
.backanno
.end""",
 "pspice_style": """* PSpice
.PARAM RVAL=1K
V1 IN 0 DC 5V AC 1
R1 IN OUT {RVAL}
C1 OUT 0 1UF IC=0
.LIB "nom.lib"
.TRAN 0 1MS 0 10US
.PROBE
.END""",
 "hspice_style": """* HSPICE
.option post=2
.param w=1u
.global vdd
vdd vdd 0 1.8
m1 d g 0 0 nmos w='w*2' l=0.18u
.model nmos nmos level=54 version=4.7
.alter
.param w=2u
.tran 1p 1n sweep w 1u 2u 0.5u
.end""",
 "unicode_and_crlf": "* deck\r\nR1 a b 1k ; ohm Ω\r\nV1 a 0 1\r\nR2 b 0 1Meg\r\n.op\r\n.end\r\n",
 "nested_params": """* nested
.param a=2 b={a*3} c='b+1'
.func dbl(x) {2*x}
.subckt div in out k=0.5
R1 in out {1k*(1-k)}
R2 out 0 {1k*k}
.ends
X1 n1 n2 div k={dbl(0.1)}
V1 n1 0 {c}
.op
.end""",
 "missing_subckt": """* missing
X1 a b OPA999
V1 a 0 1
.op
.end""",
 "recursive_subckt": """* recursion
.subckt loop a b
X1 a b loop
.ends
X1 n1 n2 loop
.op
.end""",
 "dup_names": """* duplicates
R1 a b 1k
R1 a b 2k
r1 b 0 3k
V1 a 0 1
.op
.end""",
 "xspice_digital": """* xspice
a1 [in1 in2] out and1
.model and1 d_and(rise_delay=1n fall_delay=1n)
v1 in1 0 0
.tran 1n 100n
.end""",
 "behavioral_tables": """* B and table
B1 out 0 V=table(V(in),0,0,1,2,2,3)
E1 o2 0 value={V(in)*2}
G1 o3 0 TABLE {V(in)} = (0,0) (1,1m)
V1 in 0 1
R1 out 0 1k
R2 o2 0 1k
R3 o3 0 1k
.op
.end""",
 "kelvin_engineering_units": """* units
R1 a 0 4k7
R2 a b 2R2
C1 b 0 1u5
L1 b 0 10mH
V1 a 0 1
.op
.end""",
 "no_ground": """* floating
R1 a b 1k
V1 a b 1
.op
.end""",
 "include_missing": """* inc
.include models/opamp.lib
X1 a b c d e OPA172
.op
.end""",
}
for k, txt in decks.items():
    try:
        d = parse_spice_design(k + ".cir", {k + ".cir": txt})
        rep = d.report if hasattr(d, "report") else []
        f = flatten(d)
        errs = [getattr(i, "severity", "?") + ":" + getattr(i, "message", str(i))[:110] for i in rep]
        print(f"== {k}: OK parts={len(f.leaves)} issues={len(rep)}")
        for e in errs[:6]: print("   ", e)
    except Exception as e:
        print(f"== {k}: EXC {type(e).__name__}: {str(e)[:200]}")
# expression probes
for ex in ["4k7", "2R2", "1u5", "1MEG", "1M", "1mil", "10e-3k", "3.3V", "1uF", "5meg"]:
    try: print(ex, spice_expr.parse_number(ex))
    except Exception as e: print(ex, "EXC", e)
