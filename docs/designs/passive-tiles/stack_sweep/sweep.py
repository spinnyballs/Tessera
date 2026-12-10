import sys; sys.path.insert(0, ".")
from gen import run
T = dict(rc=0.03, lc=2.5e-9, cc=1.5e-12, ck=0.5e-12, rj=0.05, cj=2e-12, lt=1e-9)
P = dict(rc=0.1, lc=10e-9, cc=5e-12, ck=2e-12, rj=0.2, cj=5e-12, lt=3e-9)
X = dict(rc=1.0, lc=30e-9, cc=15e-12, ck=5e-12, rj=1.0, cj=10e-12, lt=10e-9)
tiny = dict(rc=1e-6, lc=1e-12, cc=1e-15, ck=1e-15, rj=1e-6, cj=1e-15, lt=0)
for tp in (False, True):
    print("== op-amp model:", "two-pole (15 MHz 2nd pole)" if tp else "one-pole macro")
    ref = run(n=1, single=True, twopole=tp, **tiny)["out_avg"]
    def show(label, v):
        g = (v["out_avg"] - 1.65) / (ref - 1.65) - 1
        os_ = (v["out_max"] - v["out_avg"]) / (v["out_avg"] - 1.65)
        print(f"{label:34s} gain {g*100:+8.3f} %  overshoot {os_*100:+7.2f} %  settled pp {v['out_pp']*1e3:9.4f} mV", flush=True)
    show("as drawn", run(n=1, single=True, twopole=tp, **tiny))
    show("single adapter (pogo)", run(n=1, single=True, twopole=tp, **T))
    show("matrix", run(n=1, matrix=True, twopole=tp, **T))
    for name, par in (("typical", T), ("pessimistic", P), ("extreme", X)):
        for n in (2, 3, 4, 5, 8):
            show(f"{n} layers, {name}", run(n=n, twopole=tp, **par))
