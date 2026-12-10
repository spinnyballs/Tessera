# Stacked loop cells: INA sweep (ADR-003 §4b)

`gen.py` writes an ngspice deck of the dual-fan INA on a universal quad op-amp tile with its seven
resistors spread over N stacked loop cells. Each layer adds, per header pin: contact R, contact L plus
trace L, C to ground, and coupling C to the neighbouring pin; each part has a jumper (R and C) at both
ends. Worst case on purpose: the most sensitive parts (`RG`, then `RF1`/`RF2`) sit on the top layers, and
the INA output sits next to `U3`'s `+` input in the header. It also writes the single-adapter and
matrix baselines, with the one-pole op-amp macro from the dual-fan deck or the same macro with a
second pole at `15 MHz`.

Run `python sweep.py` (needs `ngspice` on the path; about 2 minutes). `results.txt` is the output from
2026-12-10 (ngspice-42). Gain error is against the as-drawn circuit; overshoot is the step response's
peak over its settled value; settled pp is ripple 230–280 µs after the step.

With `RG` moved to the bottom layer (reverse `PARTS` in `gen.py`), 4, 5 and 8 typical layers all give
`−0.065 %`.
