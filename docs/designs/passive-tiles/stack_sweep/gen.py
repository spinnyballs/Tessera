"""Generate an ngspice deck: dual-fan INA built from N stacked loop cells on a universal quad op-amp tile."""
import sys, subprocess, re
from pathlib import Path
DUAL = open(Path(__file__).resolve().parents[2] / "dual-fan-demo" / "dual_fan_demo.cir").read().splitlines()
MACRO = "\n".join(DUAL[77:100])
# header columns, ordered so the INA output sits next to U3's + input (worst case for coupling)
COLS = ["ref", "dp", "out", "dm", "s1n", "n2m", "n1m", "s1p"]
# parts, most sensitive first -> placed on the TOP layers
PARTS = [("RG", "n1m", "n2m", "150"), ("RF1", "s1p", "n1m", "49.9k"), ("RF2", "s1n", "n2m", "49.9k"),
         ("RD2", "dm", "out", "10k"), ("RD1", "s1n", "dm", "10k"), ("RD3", "s1p", "dp", "10k"), ("RD4", "dp", "ref", "10k")]

def deck(n, rc, lc, cc, ck, rj, cj, lt, matrix=False, single=False, twopole=False):
    L = ["* INA on N stacked loop cells", MACRO, ".model DCLAMP D(IS=1e-14 N=0.05)"]
    if twopole:
        # extra output-stage pole at 15 MHz: OPA172-like phase margin instead of the one-pole macro
        L[1] = L[1].replace("Ro   oi out {RO}", "Rp2  oi oi2 1k\nCp2  oi2 0 10.6p\nEp2  oi3 0 oi2 0 1\nRo   oi3 out {RO}")
    L += ["VDD vdd 0 5", "VCM vcm 0 1.65", "VIN inp vcm PULSE(0 1m 20u 1u 1u 1 1)",
          "XU1 inp c_n1m_0 vdd 0 c_s1p_0 OPA172", "XU2 vcm c_n2m_0 vdd 0 c_s1n_0 OPA172",
          "XU3 c_dp_0 c_dm_0 vdd 0 c_out_0 OPA172", "Vref c_ref_0 vcm 0"]
    if matrix:  # every loop part through the matrix (two 65 ohm switches, ~110 pF hub per net)
        for c in COLS:
            L += [f"Rm_{c} c_{c}_0 h_{c} 65", f"Ch_{c} h_{c} 0 110p", f"Cp_{c} c_{c}_0 0 12p"]
        for name, a, b, v in PARTS:
            L += [f"Rx{name}a h_{a} {name}a 65", f"C{name}a {name}a 0 12p", f"Rx{name}b h_{b} {name}b 65",
                  f"C{name}b {name}b 0 12p", f"{name} {name}a {name}b {v}"]
        top = {c: f"h_{c}" for c in COLS}
    else:
        layers = 1 if single else n
        for k in range(1, layers + 1):  # each layer: contact R+L (+ trace L) per column, C to ground, coupling to neighbour
            for c in COLS:
                L += [f"R_{c}_{k} c_{c}_{k-1} m_{c}_{k} {rc}", f"L_{c}_{k} m_{c}_{k} c_{c}_{k} {lc + lt}",
                      f"C_{c}_{k} c_{c}_{k} 0 {cc}"]
            for i in range(len(COLS) - 1):
                L.append(f"Ck_{COLS[i]}_{k} c_{COLS[i]}_{k} c_{COLS[i+1]}_{k} {ck}")
        # place parts: sensitive ones on the top layers; jumper/DIP at each end on a cell
        per = -(-len(PARTS) // layers)
        for idx, (name, a, b, v) in enumerate(PARTS):
            k = layers - idx // per
            if single:
                L.append(f"{name} c_{a}_1 c_{b}_1 {v}")
            else:
                L += [f"Rj{name}a c_{a}_{k} j{name}a {rj}", f"Cj{name}a j{name}a 0 {cj}",
                      f"Rj{name}b c_{b}_{k} j{name}b {rj}", f"Cj{name}b j{name}b 0 {cj}",
                      f"{name} j{name}a j{name}b {v}"]
    # output to the scope through bay pin + matrix, measured at the op-amp pin
    L += ["Rob c_out_0 ob 65", "Cob ob 0 110p", "Rob2 ob sc 65", "Rsc sc 0 1Meg",
          ".tran 5n 300u", ".meas tran out_avg AVG v(c_out_0) FROM=150u TO=300u",
          ".meas tran out_pp PP v(c_out_0) FROM=250u TO=300u", ".meas tran out_max MAX v(c_out_0) FROM=20u TO=300u", ".end"]
    return "\n".join(L)

def run(**kw):
    open(str(Path(__file__).with_name("_run.cir")), "w").write(deck(**kw))
    out = subprocess.run(["ngspice", "-b", str(Path(__file__).with_name("_run.cir"))], capture_output=True, text=True, timeout=900).stdout
    vals = {m.group(1): float(m.group(2)) for m in re.finditer(r"^(out_\w+)\s*=\s*([-\d.eE+]+)", out, re.M)}
    return vals
