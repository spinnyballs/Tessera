# S2 12 V ripple cross-checked in Xyce (2026-12-13)

**Question.** In the dual-fan Δ audit, Sub-CCT S2's `v12_pp` (12 V ripple, peak-to-peak over 14–15 ms) reads
+30 % on the board with ngspice 47 but −7 % with ngspice 42. Is that a simulator bug, a Studio bug, or a real
effect? This note runs the same decks in a second, independent SPICE engine (Xyce 7.10) as a tiebreaker. It is
one of four parallel investigations; the others cover the ngspice version bisect
([`2026-12-ngspice-pulse-zero-width.md`](../2026-12-ngspice-pulse-zero-width.md)), the true ripple value, and
minimal repros / stress tests. All runs here use the dual-fan deck as it was on `main` at `3e4710e`, before
that fix gave its PULSE sources explicit pulse widths.

## Answer

1. **Xyce agrees with ngspice on the whole design.** `v12_pp` = 50.9 mV in Xyce against 49.8 mV (ngspice 42)
   and 49.85 mV (ngspice 47): +2.2 %. Across Xyce solver settings it is 50.0–51.1 mV. Every other DC-type
   `.meas` (rail averages, temperatures, ADC codes, duties, fan currents) agrees within 0.7 % (one duty
   within 1.1 %).
2. **The board number follows the replayed load current, not the engine.** On the same S2 board deck, Xyce
   gives what ngspice gives: 47.6 mV on the deck Studio built from the ngspice 42 whole run, 65.2 mV on the
   deck built from the ngspice 47 whole run. Swapping decks between ngspice versions does the same
   (ngspice 47 on the 42-built deck: 46.8 mV; ngspice 42 on the 47-built deck: 63.7 mV). Forcing the old
   `PW=0` meaning inside the board deck changes nothing (65.0 mV).
3. **What differs is a ~1.5 ns current spike in the replayed E-load current** `I_LD_v12`: the fan-2 PWM edge,
   25 times per ms. In 14–15 ms it peaks at 80 mA in the ngspice 42 capture, 559 mA in the ngspice 47 capture and
   229 mA in Xyce's own whole run. ngspice 46 changed what `PULSE(... PW=0 ...)` means (the bisect thread's
   finding), which changes how sharp the PWM edge is in the whole run, so it changes how big that spike is when
   it is captured and replayed. On the board, the spike flows through ~33 mΩ of board path to the E-load node.
4. **In any realistic bandwidth the board reads −6 to −8 % on every engine and every replay.** Through a
   20 MHz single-pole filter, all board runs land at 45.7–47.5 mV, against references of 49.8–50.9 mV.
   The pure-Xyce chain (Studio's own S2 decks built from Xyce's whole run) gives 49.8 mV raw (−2.2 %) and
   47.0 mV at 20 MHz (−7.6 %).

So the +30 % is not an ngspice 47 bug and not engine noise: it is a real, nanosecond-wide feature of the
model's load current that the board replay turns into a spike at the measurement node. Its size depends on
how sharply the whole run resolves the PWM edge (ngspice 42 smears it, ngspice 47 resolves it, Xyce sits in
between with a stand-in MOSFET model). An electronic load cannot draw a 1.5 ns, 0.2–0.6 A pulse, so the
raw `v12_pp` on the board overstates what the bench would see.

## Results

All values are S2 `v12_pp` from the deck's own `.meas` (PP of `v(v12)`, 14–15 ms), plus the same window
after a single-pole low-pass at 20 MHz (exact per-segment integration on the solver's time points,
`ripple_bw.py`). Δ is against the whole-design reference of the same engine and replay.

### Whole design (reference)

| Engine / variant | v12_pp raw | 20 MHz |
|---|---|---|
| ngspice 42 | 49.80 mV | 49.77 mV |
| ngspice 47 | 49.85 mV | 49.82 mV |
| Xyce, deck options carried over (gear, reltol 2e-3) | 50.90 mV | 50.87 mV |
| Xyce, Xyce's own defaults (trapezoidal) | 51.10 mV | 51.06 mV |
| Xyce, tight (gear, reltol 1e-4) | 50.02 mV | 49.97 mV |
| Xyce, switches abrupt at VT (no band) | 51.07 mV | 51.03 mV |
| Xyce, every `PW=0` given as `PW=TSTOP` (old ngspice meaning) | 47.55 mV | 47.53 mV |

The reference itself moves about ±4 % with small modelling details (here, a 5 ns ramp reset versus an
abrupt one). The buck is a pulse-skipping model (audit G-7), so its ripple pattern is sensitive to edge timing.

### S2 isolated and board decks

| Board / isolated deck built from | Run in | v12_pp raw | Δ raw | 20 MHz | Δ 20 MHz |
|---|---|---|---|---|---|
| ngspice 42 whole run, isolated | ngspice 42 | 49.62 mV | −0.4 % | | |
| ngspice 47 whole run, isolated | ngspice 47 | 50.36 mV | +1.0 % | | |
| ngspice 47 whole run, isolated | Xyce | 49.88 mV | +0.1 % (vs 49.85) | 49.85 mV | 0.0 % |
| Xyce whole run, isolated | Xyce | 50.73 mV | −0.3 % | 50.70 mV | −0.3 % |
| ngspice 42 whole run, board | ngspice 42 | 46.35 mV | −6.9 % | 46.27 mV | −7.0 % |
| ngspice 42 whole run, board | ngspice 47 | 46.79 mV | −6.0 % (vs 49.80) | 46.78 mV | −6.0 % |
| ngspice 42 whole run, board | Xyce | 47.56 mV | −4.5 % (vs 49.80) | 47.54 mV | −4.5 % |
| ngspice 47 whole run, board | ngspice 47 | 64.71 mV | +29.8 % | 46.92 mV | −5.8 % |
| ngspice 47 whole run, board | ngspice 42 | 63.71 mV | +27.8 % (vs 49.85) | 45.74 mV | −8.2 % |
| ngspice 47 whole run, board | Xyce | 65.21 mV | +30.8 % (vs 49.85) | 47.31 mV | −5.0 % |
| ngspice 47 whole run, board, `PW=TSTOP` | Xyce | 64.95 mV | +30.3 % (vs 49.85) | 47.13 mV | −5.4 % |
| Xyce whole run, board (pure Xyce) | Xyce | 49.77 mV | −2.2 % | 47.01 mV | −7.6 % |

### What the replayed E-load current looks like (14–15 ms)

| Captured from | `I_LD_v12` PWL points (all / in window) | range in window |
|---|---|---|
| ngspice 42 whole run | 16,374 / 558 | −6 … +80 mA |
| ngspice 47 whole run | 25,396 / 1,090 | −61 … +559 mA |
| Xyce whole run | 5,213 / 797 | −132 … +229 mA |

Xyce's whole run resolves the fan-2 edge with 1–2 ns steps: a 0.23 A peak (0.31 A with `PW=TSTOP`) once per
40 µs PWM period. Its MOSFET is a level-1 stand-in for ngspice's VDMOS (see below), so the spike's amplitude in
Xyce is model-dependent; its presence is not.

## How Xyce was run

- **Build.** No Xyce package exists for Ubuntu or conda-forge, so it was built from source:
  Trilinos 14.4 (Xyce's `cmake/trilinos/trilinos-base.cmake` package list) and Xyce Release 7.10.0, serial,
  about 40 minutes on 4 cores. Script: [`build_xyce.sh`](build_xyce.sh). Apt packages: cmake, g++, gfortran,
  flex, bison, libfftw3-dev, libsuitesparse-dev, libblas-dev, liblapack-dev.
- **Decks.** [`dump_s2.py`](dump_s2.py) runs Studio's own Δ audit for S2 (`evaluate_partition`) on ngspice 42
  and on ngspice 47 and saves every deck exactly as ngspice receives it. [`xyce_chain.py`](xyce_chain.py) runs
  the whole deck in Xyce and hands its waveforms to the same Studio code (capture compression, load fitting,
  `build_subcct_deck`), so the pure-Xyce decks are built the way the Δ audit builds them.
- **Runtime.** Whole deck 2–3 min in Xyce (ngspice 3–5 min). Board and isolated decks are slow in Xyce
  (every PWL corner is a breakpoint: 25–35 k corners), so they were cut to `.tran 100n 15.2m` (the
  measurement ends at 15 ms): 7–15 min each.

### Every change made to the decks ([`ng2xyce.py`](ng2xyce.py), `--explain` prints this list)

| Change | Why |
|---|---|
| `SW(VT VH RON ROFF)` → `VSWITCH(VON=VT+VH VOFF=VT−VH RON ROFF)` | Xyce has no VT/VH switch. The hysteresis band becomes Xyce's smooth transition band; every switch control in these decks is a clean 0/1 edge (≈1 ns). An abrupt variant (`--swmode mid`) changes the whole-design v12_pp by +0.3 %. |
| `VDMOS` model → subcircuit: level-1 NMOS (same KP, VTO, W=L) + Rg, Rd, Rs + Cgs + Cgd (mean of Cgdmax/Cgdmin) + body diode (IS, CJO, Rb) | Xyce's VDMOS is a different model. Used by the fan drivers (AO3400) and the I²C level shifter. This is the one substantive model change; it is why `ifan2_peak`, `sda_h_min`, `scl_l_min` and `tach1_per` differ (table below). |
| `.subckt … P=V` → `.subckt … PARAMS: P=V` | Xyce syntax |
| B-source `V=expr` → `V={expr}`; `&&`/`||` → `&`/`|` | Xyce syntax |
| `.meas … par('expr')` → `.measure … {expr}` | Xyce syntax |
| `v(xmcu.t_c)` → `v(xmcu:t_c)` (subcircuit-internal nodes in `.measure` and B-sources) | Xyce's hierarchy separator. Tessera's flattened names such as `xb12.ph` are plain node names and stay. |
| `.options reltol=2e-3 … method=gear` → `.options timeint method=gear reltol=2e-3` + `.options device abstol=1n` | Carry the deck's choices over; `vntol`, `chgtol`, `itl4` have no Xyce equivalent and were dropped. |
| `.save` / `.control` block removed; `.print tran format=csv v(v12) …` added | Xyce writes `.measure` results to `<deck>.mt0`. |
| Repeated PWL time points nudged 1 ps apart | Precaution (see finding 2 below); Xyce accepts them in a small test. |
| (variants only) `PULSE` `PW=0` → `PW=32m` | Mimics ngspice ≤ 45, where `PW=0` meant `TSTOP`. |

Whole-design `.meas` in Xyce against ngspice 42 (all 51): [`whole_meas_xyce_vs_ngspice42.txt`](whole_meas_xyce_vs_ngspice42.txt).
Rail averages, start-up times, temperatures, ADC codes, duties, fan currents and fan speeds agree within
0.7 % (`duty2_s3` −1.1 %). Peak and edge quantities do not: `ifan2_peak` 0.40 vs 0.64 A, `tach1_per` −8 %, `v5_pp` +6 %,
`avdd_pp` −24 %, and the I²C low levels (`sda_h_min`, `scl_l_min`) come from the substituted MOSFET.

## Other findings

1. **ngspice 47 also sets breakpoints at current-source PWL corners** (`isrcacct.c`, new since 42; voltage
   sources always did). The deck swap above shows it does not change this result, but it is a second 42→47
   difference that touches every replayed `I_LD_*` source.
2. **Studio's replayed PWL sources contain repeated time points.** `subcct_eval._pwl` prints times with 9
   significant digits, so captured points less than 0.1 ns apart collapse: S2's `I_LD_v12` has 250 repeats
   and `V_RAIL_vin24` 400. ngspice prints "has non-increasing PWL time points" 250 times per board run and
   treats each as a step. Harmless today, but printing times with `%.12g` would remove the warnings.
3. **The whole-design reference is only good to about ±4 %.** Small edge-timing details (a 5 ns ramp reset
   versus an abrupt one, solver tolerance) move `v12_pp` between 47.6 and 51.1 mV. A 2 % PASS band on a
   pulse-skipping converter's ripple is tighter than the reference itself.

## Recommendations (for the other threads to weigh; no code changed here)

- Judge board ripple in a stated bandwidth (for example 20 MHz, a common scope limit), or low-pass the
  replayed E-load current to the electronic load's own bandwidth before it goes into the board deck. A real
  E-load cannot draw a 1.5 ns pulse, so the raw board number is not what the bench would measure.
- Give ripple rows a wider band than DC rows (the reference moves ±4 % on its own).
- Keep Xyce as an occasional cross-check, not a CI dependency: it needs a 40-minute source build, a deck
  translation with one model substitution, and is 3–5× slower than ngspice on replay-heavy board decks.

## Reproduce

```bash
bash build_xyce.sh                                    # Trilinos 14.4 + Xyce 7.10 into /opt/trilinos, /opt/xyce
python3 dump_s2.py /tmp/ng42                          # ngspice on PATH (or NGSPICE_BIN=...): S2 whole/ideal/matrix decks
python3 ng2xyce.py /tmp/ng42/S2_matrix.cir m.cir --print "v(v12)"
sed -i 's/^\.tran 100n 32m 0 100n/.tran 100n 15.2m 0 100n/' m.cir   # optional: halve the run
/opt/xyce/bin/Xyce m.cir && grep V12_PP m.cir.mt0
python3 ripple_bw.py m.cir.csv                        # raw and band-limited PP, 14-15 ms
python3 xyce_chain.py /tmp/xchain                     # pure-Xyce chain: whole in Xyce -> Studio builds S2 decks
```
