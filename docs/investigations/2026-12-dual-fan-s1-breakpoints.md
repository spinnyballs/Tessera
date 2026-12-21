# Why dual-fan S1 stopped with "Timestep too small" at 31.28 ms

Investigation, 2026-12-21. Scope: the Δ audit by Sub-CCT of the dual-fan demo on `tessera-24`,
ngspice 47 (CI and the desktop app) and ngspice 42 (Ubuntu 24.04).

## The symptom

Both S1 runs, isolated and board, stopped at 31.28 ms of 32 ms, so S1 had no rows at all:

```
doAnalyses: TRAN:  Timestep too small; time = 0.03128, timestep = 1.25e-19: trouble with node "v_bnd_tc_p#branch"
```

`V_BND_tc_p` is the coupling port of PR 122: the thermocouple lead's voltage, replayed from the whole
run into the far end of `CPAR` (0.5 pF to fan 2's switch node). S2 finished with the same kind of port.

## Root cause

**ngspice queues one corner of a replayed waveform twice, a rounding error apart, and then tries to
step from the first copy to the second.** Confidence: high. It is seen in a step trace of ngspice 47,
and the failure turns on and off with the two numbers involved.

1. ngspice stops on every corner of a PWL source. A source asks for its next corner as
   `now + corner - now0`, so the sum is rounded at about twice the current time.
2. Two sources that reach the same corner from different previous corners get different rounding. The
   replays share the whole run's time points, and each keeps its own subset of them, so this happens
   at almost every PWM edge.
3. ngspice merges two requests when they are closer than `MINBREAK`. With XSPICE compiled in (the
   default build) that is `10 * delmin` = `1e-10 * TMAX`: 1e-17 s for the demo's 100 ns.
4. Past 31.25 ms (2⁻⁵ s) the rounding in step 1 grows to 1.39e-17 s. The two requests are no longer merged.
5. After a breakpoint the next step is a tenth of the distance to the following one: 1.39e-18 s. One
   unit of the time value there is 6.9e-18 s, so the clock does not move at all. `CPAR`'s current,
   C/Δt times a voltage difference that is only rounding noise, does not converge; the step is cut by
   8, reaches the minimum, and the run stops.

The trace at the stop (`brk1-brk0` is the gap between the next two breakpoints):

```
t=0.031280005077247472 next_delta=6.833e-11  brk0-t=6.833e-11 brk1-brk0=1.388e-17 minbreak=1e-17
t=0.031280005145577196 next_delta=1.388e-18  brk0-t=4.19e-06
  NOT CONVERGED, delta -> 1.735e-19
  NOT CONVERGED, delta -> 1.25e-19
Timestep too small
```

It takes a capacitor from a replayed (ideal) source to a node the switching MOSFET drives, which is what
the coupling port added. In a small linear circuit the same zero-length steps pass unnoticed.

### What was tried to break the explanation

A 2 s deck with the fan-2 driver, `CPAR` and S1's replays:

| Change | Result |
|---|---|
| none | stops at 31.28 ms, on ngspice 42 and 47 |
| same waveforms moved 0.7, 1, 13 or 15 ms earlier | runs to the end |
| same waveforms moved 4 ms later | runs through 30-31.25 ms, stops at 31.36 ms |
| `TMAX` 1 µs (`MINBREAK` 1e-16) | runs |
| `TMAX` 10 ns (`MINBREAK` 1e-18) | stops earlier, at 30.04 ms |
| `MINBREAK` 1e-17 (the default) | stops |
| `MINBREAK` 3e-17, 1e-16, 7e-16, 1e-15, 1e-14, 1e-13, 1e-12 or 5e-12 | runs |
| without `CPAR` | runs |

A first suspect was ruled out: Tessera writes replay times with 9 digits, so past 10 ms neighbouring
points can round to the same instant (see "Still open"). The deck with full-precision times stops in
the same way, at 31.30 ms.

## The fix

`replay_options` in `subcct_eval.py` adds one line to every Sub-CCT deck that replays a waveform:

```spice
.options minbreak=6.4e-14
```

The value is `2e-12 x` the replayed time, which is what ngspice itself would use with TMAX left at
TSTOP/50. It is thousands of times the rounding error at any run length, and well below the
picoseconds between real corners. A design that sets its own `MINBREAK` keeps it. The waveforms, time
step and tolerances are unchanged.

## Results

Full 32 ms audits on ngspice 47 with Studio's default 20 MHz band, `main` (c48c481) against this change:

| | `main` | With the fix |
|---|---|---|
| S1 isolated / board run | both stop at 31.28 ms | both finish, about 3 min each |
| S1 verdict | FAIL, no values | PASS/WARN? (INCONCLUSIVE), no FAIL rows |
| S2, 44 rows | FAIL | same verdict on every row; 37 rows identical in every digit, the other 7 move by at most 0.0025 % of their value |
| Golden circuits, 197 rows (rev1 and tessera-24, without the two slow buck converters) | | identical in every digit |

S2 is digit-identical until 31.25 ms; the rows that move read past it, where `main` was also taking the
zero-length steps and got through them.

S1, the rows that are scored (the rest read only replayed inputs or a shared source, so they are N/A):

| Row | Whole | Isolated Δ % | Board Δ % | U % | Verdict |
|---|---|---|---|---|---|
| v5_avg | 5.000 V | +0.00 | +0.00 | 0.33 | PASS |
| v5_max | 5.026 V | +0.09 | +0.00 | 0.34 | PASS |
| v3v3_avg | 3.299 V | +0.04 | +0.04 | 0.33 | PASS |
| v1v8_avg | 1.800 V | +0.00 | +0.00 | 0.33 | PASS |
| t_v5_good | 2.99 ms | −0.00 | −0.07 | 0.33 | PASS |
| ifan2_s2 / ifan2_s4 | 20.5 / 20.6 mA | +0.01 / −0.01 | −0.01 / −0.02 | 0.33 | PASS |
| v(v5) waveform (NRMSE) | | 0.22 | 0.22 | 0.41 | PASS |
| v5_pp | 30.4 mV | +3.4 | +1.6 | 3.9 | PASS/WARN? |
| avdd_pp | 0.81 mV | +2.8 | +1.7 | 3.3 | PASS/WARN? |
| ifan2_peak | 775 mA | −3.4 | −3.4 | 3.9 | PASS/WARN? |

The three INCONCLUSIVE rows are the ripple and spike readings, and their isolated run is off by as much
as their board run, so what they show is the accuracy of the replay, not a cost of the board.

## Still open

- **S1's `avdd_pp` is not a settled reading.** It is 0.8 mV of ripple on a 5 V rail, while the demo's
  `reltol=2e-3` allows about 10 mV per step. With the replay times written at full precision (next point)
  the same board run reads +11.9 % instead of +1.7 %, and its isolated run gets worse as well (+2.8 % to
  +6.5 %). An earlier run on `main` saw the row change with the ngspice version too (RS-1 in
  [ripple stress](../audit/2026-12/ripple-stress.md)). Treat it as "no fault found", not as a measurement.
- **Replay times are written with 9 digits.** Past 10 ms that is a 0.1 ns grid, so neighbouring points can
  share an instant: 4,680 of them in S1, each a step with no width, and ngspice warns about every one in a
  log Studio does not show. Writing them in full moves no S2 verdict and only S1's `avdd_pp`, for the
  worse, so it is not part of this fix. It belongs with a tighter solver setting for ripple rows.
- **Only Sub-CCT decks with replays get the option.** Simulate as-is, the whole-design run and Recombine keep
  exactly the options of the imported design, so they still match plain ngspice. An imported deck with its own
  dense PWL sources, a small TMAX and a long run could meet the same stop; `.options minbreak` cures it there too.
