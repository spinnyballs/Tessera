#!/usr/bin/env python3
"""Ground truth for the dual-fan 12 V ripple (see ../2026-12-12v-ripple-ground-truth.md).

Two independent checks of ``v12_pp`` in docs/designs/dual-fan-demo/dual_fan_demo.cir:

``hand``   No SPICE. The buck's inductor current pulse from its own equations, and the output
           capacitor network as an exact state-space system (scipy).
``mini``   A small ngspice deck of the 12 V section alone (bench source, buck, caps, the real fan
           driver and fan), ideal (M0) or with the board path Studio's Sub-CCT board deck puts in
           (M1..M5). Prints peak-to-peak at the caps and at the E-load node, raw and in a 20 MHz
           measurement bandwidth. Runs in seconds, so solver settings can be swept.

    python ripple_ground_truth.py hand
    python ripple_ground_truth.py mini [--ngspice PATH] [--converged] [M0 M1 M2 M3 M4 M5]

Needs numpy and scipy (both in requirements/dev.txt) and, for ``mini``, ngspice on PATH.
"""
from __future__ import annotations

import argparse
import math
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[3]
DECK = REPO / "docs" / "designs" / "dual-fan-demo" / "dual_fan_demo.cir"

# ----------------------------------------------------------------------------- design values
VIN, VOUT, L, FSW = 24.0, 12.058, 10e-6, 500e3
RON, DCR = 0.11, 0.025
CAPS = [(47e-6, 0.080), (10e-6, 0.005), (220e-6, 0.12)]  # Co1, Co2, CFB2: (C, ESR)
R_PRELOAD = 2.4e3
R_CAPS_HUB, R_HUB_ELOAD, R_HUB_SENSE = 0.027, 0.015, 0.027  # the board's V12 star
T_PWM, FAN_ON = 40e-6, 16e-6  # 25 kHz, 40 % duty
FAN_I0, FAN_I1 = 0.025, 0.078  # fan supply current ramps from I0 to I1 during the on-time
SPIKE_A, SPIKE_C = 0.537, 0.5e-9  # fan turn-on spike: peak and charge (SS14 junction capacitance)


def par(*r: float) -> float:
    return 1.0 / sum(1.0 / x for x in r)


# ----------------------------------------------------------------------------- hand calculation
def network(caps=CAPS, rload=R_PRELOAD):
    """Output node: capacitors with ESR in parallel. Input: current into the node; output: its voltage."""
    from scipy.signal import StateSpace

    g = [1.0 / r for _c, r in caps]
    gt = sum(g) + 1.0 / rload
    n = len(caps)
    a = np.zeros((n, n))
    b = np.zeros((n, 1))
    c = np.array([[gk / gt for gk in g]])
    for k, (ck, rk) in enumerate(caps):
        a[k, :] = [gj / gt / (rk * ck) for gj in g]
        a[k, k] -= 1.0 / (rk * ck)
        b[k, 0] = 1.0 / gt / (rk * ck)
    return StateSpace(a, b, c, np.array([[1.0 / gt]]))


def diode_vf(i: float) -> float:  # B340A of the deck
    return 1.05 * 0.025852 * math.log(i / 5e-6 + 1.0) + i * 0.025


def buck_pulse(ton: float, n: int = 4000, tail: float = 60e-6):
    """Inductor current of one switching event from zero current: (t, i, Ipk, fall time)."""
    ipk = (VIN - VOUT) / L * ton
    for _ in range(5):  # resistive drops at the mean current
        ipk = (VIN - ipk / 2 * (RON + DCR) - VOUT) / L * ton
    tfall = ipk * L / (VOUT + diode_vf(ipk / 2) + ipk / 2 * DCR)
    t = np.linspace(0.0, ton + tfall + tail, n)
    i = np.where(t < ton, ipk * t / ton, np.where(t < ton + tfall, ipk * (1 - (t - ton) / tfall), 0.0))
    return t, i, ipk, tfall


def fan_current(t: np.ndarray, t_off: float) -> np.ndarray:
    x = (t - (t_off - FAN_ON)) / FAN_ON
    return np.where((x >= 0) & (x < 1), FAN_I0 + (FAN_I1 - FAN_I0) * x, 0.0)


def hand() -> None:
    from scipy.signal import lsim

    net = network()
    esr = par(*(r for _c, r in CAPS))
    period = 1.0 / FSW
    ton = 0.55 * (period - 5e-9)  # feed-forward duty 1.1 * 12 / 24 on a ramp that takes T - 5 ns
    t, i, ipk, tfall = buck_pulse(ton)
    q = float(np.trapezoid(i, t))
    load = (FAN_I0 + FAN_I1) / 2 * FAN_ON / T_PWM + VOUT / R_PRELOAD
    print("== 1. The deck's TPS5430 model: fixed on-time, pulse skipping")
    print(f"on-time {ton * 1e9:.0f} ns, Ipk {ipk:.3f} A, fall {tfall * 1e9:.0f} ns, charge per pulse {q * 1e6:.3f} uC")
    print(f"load {load * 1e3:.1f} mA -> one pulse per {q / load * 1e6:.0f} us ({q / load / period:.0f} clock cycles)")
    tt = np.linspace(-40e-6, 20e-6, 60001)
    ib = np.interp(tt, t, i, left=0.0, right=0.0)
    k0 = int(np.searchsorted(tt, 0.0))
    for label, t_off in (("pulse with no fan edge near it", -30e-6), ("pulse that starts as the fan switches off", 0.0)):
        _t, y, _x = lsim(net, ib - fan_current(tt, t_off) - VOUT / R_PRELOAD, tt - tt[0])
        print(f"  {label:42s}: lifts the output {1e3 * (y[k0:k0 + 6000].max() - y[k0]):.1f} mV")
    print("  A 1 ms window holds about 18 pulses and 25 fan edges; its peak-to-peak is the largest lift plus the")
    print("  fan-current sag under it, so about 50 mV when a pulse lands on a fan switch-off and 47 to 48 mV when none does.")

    print("== 2. Fan turn-on spike (charging the freewheel diode's junction capacitance)")
    r_path = R_CAPS_HUB + R_HUB_ELOAD
    print(f"  peak {SPIKE_A} A, charge {SPIKE_C * 1e9:.1f} nC; capacitor ESRs in parallel {esr * 1e3:.1f} mOhm; "
          f"caps to E-load {r_path * 1e3:.0f} mOhm")
    print(f"  raw dip at the caps  {SPIKE_A * esr * 1e3:.1f} mV; raw dip at the E-load node {SPIKE_A * (esr + r_path) * 1e3:.1f} mV")
    for f_bw in (100e6, 20e6, 5e6):
        tau = 1.0 / (2 * math.pi * f_bw)
        w = SPIKE_C / SPIKE_A  # width of a rectangle with the same peak and charge
        peak = SPIKE_A * (esr + r_path) * (1 - math.exp(-w / tau))
        print(f"  in a {f_bw / 1e6:.0f} MHz bandwidth at the E-load node: {peak * 1e3:.1f} mV")
    print("== 3. Chopped fan current on the board path")
    print(f"  step at switch-off {FAN_I1 * 1e3:.0f} mA x {r_path * 1e3:.0f} mOhm = {FAN_I1 * r_path * 1e3:.1f} mV; "
          f"DC drop {load * 1e3:.1f} mA x {r_path * 1e3:.0f} mOhm = {load * r_path * 1e3:.2f} mV")

    print("== 4. Estimate for a real, fixed-frequency TPS5430 at the same load (not the deck's macro)")
    d = math.sqrt(2 * L * load * FSW * VOUT / (VIN * (VIN - VOUT)))
    tp, ip, ipk_r, _tf = buck_pulse(d * period, tail=0.0)
    n = 400
    tu = np.linspace(0.0, n * period, n * 400, endpoint=False)
    _t, y, _x = lsim(net, np.interp(tu % period, tp, ip, right=0.0) - load, tu)
    sw = float(np.ptp(y[-2000:]))
    tf_ = np.linspace(0.0, 40 * T_PWM, 40 * 4000, endpoint=False)
    ifan = fan_current(tf_ % T_PWM, FAN_ON)
    _t, y, _x = lsim(net, float(ifan.mean()) - ifan, tf_)
    chop = float(np.ptp(y[-8000:]))
    print(f"  discontinuous conduction: duty {d:.3f}, on-time {d * period * 1e9:.0f} ns, Ipk {ipk_r:.2f} A -> {sw * 1e3:.1f} mV pp at 500 kHz")
    print(f"  fan chopping at 25 kHz with the converter supplying the mean current: {chop * 1e3:.1f} mV pp")
    print(f"  together about {1e3 * (sw + chop):.0f} mV pp, against about 50 mV for the macro")


# ----------------------------------------------------------------------------- mini deck
VARIANTS = {  # ph: switch-node path; star: V12 star; ind: branch inductances; cfb: where CFB2 sits
    "M0": dict(ph=False, star=False, ind=False, cfb="vcap", note="ideal: no board path"),
    "M1": dict(ph=True, star=False, ind=False, cfb="vcap", note="switch-node path only"),
    "M2": dict(ph=False, star=True, ind=False, cfb="vcap", note="V12 star only"),
    "M3": dict(ph=True, star=True, ind=False, cfb="vcap", note="the board as Studio models it"),
    "M4": dict(ph=True, star=True, ind=True, cfb="vcap", note="M3 plus the branch inductances"),
    "M5": dict(ph=True, star=True, ind=False, cfb="v12", note="M3 with CFB2 at the E-load node"),
}
DEFAULT = (".options reltol=2e-3 abstol=1n vntol=10u chgtol=1e-14 itl4=40 method=gear", ".tran 100n 16m 9.9m 100n")
CONVERGED = (".options reltol=1e-4 abstol=1n vntol=10u chgtol=1e-14 itl4=40 method=gear", ".tran 100n 16m 9.9m 5n")


def _branch(name: str, a: str, hub: str, r: float, l_nh: float, c_pf: float, ind: bool) -> str:
    if ind:
        return f"C_{name} {a} 0 {c_pf}p\nR_{name} {a} {name}_m {r}\nL_{name} {name}_m {hub} {l_nh}n\n"
    return f"C_{name} {a} 0 {c_pf}p\nR_{name} {a} {hub} {r}\n"


def mini_deck(variant: str, options: str, tran: str, pwm_delay: str = "0") -> str:
    v = VARIANTS[variant]
    src = DECK.read_text(encoding="utf-8")
    top = src.index("* Top level")
    head = src[: src.rfind("* ====", 0, top)]  # parameters, models and subcircuits of the design
    phl = "phl" if v["ph"] else "ph"
    vcap = "vcap" if v["star"] else "v12"
    vfbt = "vfbt" if v["star"] else "v12"
    cfb = v["cfb"] if v["star"] else "v12"
    board = ""
    if v["ph"]:  # tessera_net_XB12_PH of the S2 board deck
        board += _branch("ph1", "ph", "hubph", 0.027, 5.5, 3.75, v["ind"]) + _branch("ph2", "phl", "hubph", 0.027, 5.5, 3.75, v["ind"])
        board += "C_hubph hubph 0 189.5p\n"
    if v["star"]:  # tessera_net_V12 of the S2 board deck
        board += _branch("v1", "vcap", "hub12", R_CAPS_HUB, 5.5, 3.75, v["ind"]) + _branch("v2", "v12", "hub12", R_HUB_ELOAD, 4.0, 22.5, v["ind"])
        board += _branch("v3", "vfbt", "hub12", R_HUB_SENSE, 5.5, 3.75, v["ind"]) + "C_hub12 hub12 0 192p\n"
    return head + f"""* ---- mini deck {variant}: {v['note']}
VIN vin_src 0 PWL(0 0 0.5m 24)
RSRC vin_src vin24 50m
VEN en12 0 PWL(0 0 2m 0 2.001m 3.3)
V5 v5 0 DC 5
XU   vin24 ph 0 fb en12 TPS5430 VNOM=12
D1   0 ph B340A
L1   {phl} lx 10uH
RL1  lx {vcap} 25m
Cbk  vin24 cbkx 50u
RCbk cbkx 0 30m
Cin  vin24 cinx 10u
RCin cinx 0 5m
Co1  {vcap} co1x 47u
RCo1 co1x 0 80m
Co2  {vcap} co2x 10u
RCo2 co2x 0 5m
Rtop {vfbt} fb 88.7k
Rbot fb 0 10k
{board}CFB2  {cfb} cfb2x 220u
RCFB2 cfb2x 0 0.12
RPL12 v12 0 2.4k
RSH2  v12 fan2_s 0.1
VIS2  fan2_s fan2_p DC 0
* PW is 1p, not the design's 0: ngspice 46 changed what PW=0 means, and with it whether the fan's
* turn-on spike is resolved. A non-zero PW reads the same on every version.
Vrmp rmp 0 PULSE(0 1 {pwm_delay} {{1/F_PWM-10n}} 10n 1p {{1/F_PWM}})
Bp2  p2 0 V=(time > 8m && 0.4 > v(rmp)) ? 3.3 : 0
Rp2  p2 pwm2 50
XDRV2 pwm2 fan2_p fan2_n v5 0 FAN_LS_DRIVER
XFAN2 fan2_p fan2_n tach2 FAN_BLDC VR=12 IR=0.25 RPM=3000 TAU=2m LW=2m
Rt2  tach2 v3 10k
V3 v3 0 3.3
{options}
{tran}
.save v(v12) v({vcap}) i(l1) i(vis2)
.control
set filetype=binary
run
write out.raw v(v12) v({vcap}) i(l1) i(vis2)
quit
.endc
.end
"""


def band_limit(t: np.ndarray, y: np.ndarray, f_bw: float) -> np.ndarray:
    """Exact single-pole low-pass of the piecewise-linear waveform on its own time points.
    A step of zero length (rows ngspice writes while it restarts at a breakpoint) changes nothing."""
    tau = 1.0 / (2 * math.pi * f_bw)
    out = [float(y[0])]
    acc = out[0]
    for k in range(1, len(t)):
        dt = t[k] - t[k - 1]
        if dt > 0:
            s = (y[k] - y[k - 1]) / dt
            acc = y[k] - tau * s + (acc - y[k - 1] + tau * s) * math.exp(-dt / tau)
        out.append(acc)
    return np.array(out)


def pp(t: np.ndarray, y: np.ndarray, t0: float, t1: float, f_bw: float | None = None) -> float:
    m = (t >= t0 - 5e-6) & (t <= t1)
    tt, yy = t[m], y[m]
    if f_bw:
        yy = band_limit(tt, yy, f_bw)
    k = tt >= t0
    return float(yy[k].max() - yy[k].min())


def run_mini(variant: str, ngspice: str, settings) -> dict | None:
    sys.path.insert(0, str(REPO / "virtual-bench"))
    from virtual_bench.deck_runner import read_rawfile

    with tempfile.TemporaryDirectory() as tmp:
        for delay in ("0", "1p"):  # ngspice 47 can stop on two breakpoints one ulp apart; 1 ps clears it
            Path(tmp, "d.cir").write_text(mini_deck(variant, *settings, pwm_delay=delay), encoding="utf-8")
            env = {k: v for k, v in os.environ.items() if not k.upper().startswith("SPICE_")}
            subprocess.run([ngspice, "-b", "d.cir"], cwd=tmp, capture_output=True, text=True, env={**env, "HOME": tmp})
            if Path(tmp, "out.raw").exists():
                break
        else:
            return None
        plot = read_rawfile(str(Path(tmp, "out.raw")))[0]
        d = {n: np.real(plot.data[:, k]).astype(float) for k, n in enumerate(plot.names)}
    t = d["time"]
    caps = d.get("v(vcap)", d["v(v12)"])
    w = (t >= 14e-3) & (t <= 15e-3)
    starts = t[w][np.flatnonzero((d["i(l1)"][w][1:] > 0.3) & (d["i(l1)"][w][:-1] <= 0.3)) + 1]
    return {
        "caps": pp(t, caps, 14e-3, 15e-3), "eload_raw": pp(t, d["v(v12)"], 14e-3, 15e-3),
        "eload_100": pp(t, d["v(v12)"], 14e-3, 15e-3, 100e6), "eload_20": pp(t, d["v(v12)"], 14e-3, 15e-3, 20e6),
        "ipk": float(d["i(l1)"][w].max()), "spike": float(d["i(vis2)"][w].max()), "pulses": int(len(starts)),
        "on_fan_edge": int((np.abs(starts % T_PWM - FAN_ON) < 0.5e-6).sum()),
        "zero_dt": int((np.diff(t[w]) <= 0).sum()),
    }


def mini(args) -> int:
    exe = args.ngspice or shutil.which("ngspice")
    if not exe:
        print("ngspice not found; pass --ngspice PATH", file=sys.stderr)
        return 2
    settings = CONVERGED if args.converged else DEFAULT
    ver = subprocess.run([exe, "--version"], capture_output=True, text=True).stdout.split("ngspice-")[-1].split()[0]
    print(f"ngspice {ver}; {settings[0][9:]}; {settings[1]}; v12 peak-to-peak 14-15 ms, mV")
    print("| deck | caps | E-load raw | E-load 100 MHz | E-load 20 MHz | Ipk max, A | fan spike, A | pulses (on a fan switch-off) | zero-length steps |")
    print("|---|---|---|---|---|---|---|---|---|")
    for name in args.variants or list(VARIANTS):
        r = run_mini(name, exe, settings)
        if r is None:
            print(f"| {name} | did not run | | | | | | | |")
            continue
        print(f"| {name} {VARIANTS[name]['note']} | {r['caps'] * 1e3:.1f} | {r['eload_raw'] * 1e3:.1f} | {r['eload_100'] * 1e3:.1f} | "
              f"{r['eload_20'] * 1e3:.1f} | {r['ipk']:.3f} | {r['spike']:.3f} | {r['pulses']} ({r['on_fan_edge']}) | {r['zero_dt']} |")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("hand", help="hand calculation, no SPICE")
    m = sub.add_parser("mini", help="mini 12 V deck in ngspice, ideal and with the board path")
    m.add_argument("--ngspice", help="ngspice executable (default: from PATH)")
    m.add_argument("--converged", action="store_true", help="reltol 1e-4, TMAX 5n (about a minute per deck)")
    m.add_argument("variants", nargs="*", choices=list(VARIANTS) + [[]])
    args = ap.parse_args()
    if args.cmd == "hand":
        hand()
        return 0
    return mini(args)


if __name__ == "__main__":
    raise SystemExit(main())
