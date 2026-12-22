# Repeating the replay until the cut signals settle (waveform relaxation)

Investigation, 2026-12-22. Follows takeaway 3 of the [literature survey](../../research/published-literature.md#31-waveform-relaxation).
ngspice 47, PP rows in Studio's default 20 MHz band.

**Question.** The Δ audit by Sub-CCT replays every cut signal from the whole-design run, once. If each Sub-CCT is
replayed again with what the others really produced, until nothing changes, does the audit get more accurate, and
does the number of repeats say how strongly a cut ties its two sides together?

## Answer

**Not worth adding to Studio. Recombine already gives the settled answer, in one run instead of several.**

1. **It works, and it lands on Recombine's result.** The outputs of four small circuits end within 0.05 points of it, and
   the dual-fan's fan-2 current gets there in one round.
2. **The audit's blind spot is real, but Recombine covers it.** The audit feeds every Sub-CCT clean inputs. The filter
   chain's output reads −0.01 % and PASS there, and −8.3 % once the boards feed each other. So does fan 2's current on
   the dual-fan: −0.02 % and PASS against +5.5 %. The stress tests already record this for the gain chain as RS-9.
3. **It costs more.** On the dual-fan one round takes about 660 s of ngspice time. Recombine takes 180 s in total.
4. **It is fragile.** Done the way stage 5 loads its cuts, the dual-fan runs away in the second round. It needed three
   changes and one supply left open to settle, and on the board the fan's open-collector tach line still broke for a
   round.
5. **The number of repeats is not a coupling score.** It counts how many Sub-CCTs sit in a row, or how the load is
   modelled. What does score a cut is the share of the error that is left after each round, which is `Zout / Zin`.
6. **"Stop when signals change by less than 2 %" is a wrong stopping rule.** On an eight-stage chain no signal ever
   moves by more than 0.5 % per round while the output is still 7.4 points away from its settled value.

Where it will be needed is the bench: with one physical board only one Sub-CCT is seated at a time, so nothing can be
cabled together and there is no Recombine. [What to use then](#for-the-bench-p24) is below.

Evaluate, Recombine and the verdict rules are unchanged. The work turned up one bug in Recombine, fixed in the same
PR: [the 12 V inductor lost its series resistance](#found-on-the-way).

## How it was done

Every net that crosses a cut has one owner, the Sub-CCT that drives it. The owner carries the current its readers
drew in their last run; the readers are driven with the voltage the owner made in its last run. LDO rails that feed
several Sub-CCTs are exchanged the same way. A **round** runs every Sub-CCT once. The first round starts from the
whole-design run, like the audit. Two orders were tried:

- **all at once** (Jacobi): every Sub-CCT reads the previous round. Round 1 is today's audit, apart from the AWG's 50 Ω.
- **upstream first** (Gauss-Seidel): each Sub-CCT reads what was just simulated. Same number of runs per round.

The settled state is the circuit Recombine simulates as one netlist, so Recombine is the reference. All Δ below are
against the whole design, as in Studio.

## Small circuits, on the board

| Circuit (profile rev1) | Row | Studio's audit today | Round 1, upstream first | Round 2 | Recombine |
|---|---|---|---|---|---|
| `filter_chain`, 3 Sub-CCTs in a row | `out_pp` | −0.01 % | −8.24 % | −8.28 % | −8.29 % |
| `gain_chain(8)`, 7 in a row | `out_pp` | −1.53 % | −8.76 % | −8.74 % | −8.73 % |
| `two_stage_buck`, 2 | `out_avg` | +0.33 % | +0.65 % | +0.65 % | +0.64 % |
| `sensor_mcu_adc`, 2 | `duty_s2` | +0.35 % | −0.16 % | −0.16 % | −0.20 % |

Upstream first, one round is enough on all four. All at once, `gain_chain(8)` needs seven rounds, because the error
moves one Sub-CCT further per round: −1.29, −2.57, −3.84, −5.10, −6.34, −7.57, −8.78 %. The largest change of any
cut signal in each of the first six rounds is 0.48 %. (Its round 1 is −1.29 % where Studio reads −1.53 %, because the
experiment leaves out the AWG's 50 Ω, as Recombine does.)

A row that reads a cut net (`s2_pp`: −8.89 % against −8.29 %) differs a little for another reason: the audit reads it
at the driver's pin and Recombine at the cable.

## Dual-fan on tessera-24

Two Sub-CCTs that feed each other: S2 makes 12 V and fan 2's PWM, S1 makes 5 V and the LDO rails and carries fan 2.
Full 32 ms run, current `main` (4d0efbc) with the Recombine fix below, upstream first, with changes 1 to 4 of the next
section. Δ against the whole design; timings with two to four simulations running at once.

| Row | Studio's audit | Round 1 | Round 2 | Round 3 | Recombine |
|---|---|---|---|---|---|
| `ifan2_s2`, fan 2 current at 40 % PWM | **−0.02 % PASS** | +5.6 % | +5.4 % | +5.5 % | +5.5 % |
| `ifan2_peak` | −3.4 % | −5.8 % | −6.2 % | −6.1 % | −9.0 % |
| `duty2_s3` | +2.5 % | +2.5 % | +2.4 % | +2.5 % | +2.6 % |
| `temp_s4` | +0.6 % | +0.6 % | +0.6 % | +0.6 % | +0.6 % |
| `v3v3_avg` | +0.04 % | 0.00 % | 0.00 % | 0.00 % | 0.00 % |
| `v5_pp` | +4.2 % | +6.5 % | +8.8 % | +9.1 % | +6.7 % |
| `v12_pp` | −2.1 % | −3.7 % | −1.6 % | −2.0 % | +13.5 % |
| ngspice time | 573 s | 660 s | 590 s | 670 s | 182 s |

- **One round finds what the audit misses.** Fan 2's PWM reaches S1 through S2's switches. The audit replays the clean
  PWM of the whole design, so `ifan2_s2` passes; with the PWM S2 really makes, it reads what Recombine reads.
- **Rows that depend on one Sub-CCT only do not move**: temperatures, duty cycles, ADC codes, I²C levels.
- **More rounds add nothing.** From round 2 on the supplies move by less than 0.2 % per round and the rows stay put,
  apart from ripple.
- **The tach line broke in round 2 and came back in round 3.** Its pull-up sits in the MCU on S2 and its transistor in
  the fan on S1, so only the fitted load pulls the line up on S1. In round 2 the line was off
  by 450 % of its swing, most likely because the fit failed and a plain replayed current took its place. With perfect
  wiring it stayed within 2 % for all three rounds.
- **Ripple rows do not settle.** They move by a few points per round because the two buck converters skip pulses at
  light load, in a different pattern every run. Recombine's 12 V ripple is higher than any round shows. The averaged load
  current leaves out everything S1 draws in pulses shorter than 2 µs, which may be the reason.
- **Repeating does not remove the error of the replay itself.** With perfect wiring Recombine matches the whole design
  and the replay does not, however often it is repeated:

| Row, perfect wiring | Studio's audit | Round 1 | Round 2 | Round 3 | Recombine |
|---|---|---|---|---|---|
| `ifan2_peak` | −3.4 % | −4.4 % | −4.6 % | −4.5 % | 0.0 % |
| `v5_pp` | +3.4 % | +1.0 % | +3.6 % | +4.9 % | +1.2 % |
| `temp_out_pp_s4` (8.6 µV) | +66 % | +66 % | +23 % | +59 % | +0.1 % |

### Why the plain version runs away

First 4 ms, perfect wiring, difference of each net from the recombined design:

| Exchange | Round | v12 | v5 | v3v3 | vin24 |
|---|---|---|---|---|---|
| as stage 5 loads its cuts, every net exchanged | 1 | 0.44 % | 0.44 % | 0.51 % | 1.3 % |
| | 2 | 0.60 % | **35 %** | **31 %** | **239 %** |
| changes 1 to 3 below, every net exchanged | 1 | 0.44 % | 0.31 % | 0.36 % | 0.5 % |
| | 2 | 0.47 % | **5 %** | **6 %** | **50 %** |
| | 3 | 6.4 % | **59 %** | **69 %** | **3000 %** |
| changes 1 to 4 below | 1 | 0.44 % | 0.32 % | 0.39 % | open |
| | 2 | 0.38 % | 0.30 % | 0.36 % | open |
| | 4 | 0.47 % | 0.31 % | 0.37 % | open |

Two causes, both on supplies at power-up:

- **A replayed current keeps drawing when the rail is not up yet.** A real load does not. A small shift in when the
  5 V regulator starts leaves the current source pulling an unpowered rail far below zero.
- **The bench supply is in its 5 A current limit** while the input capacitors charge, so it has no low output
  impedance, and the 60 µF on each side weigh the same. That is a cut with `Zout / Zin` around 1.

What made the supplies settle:

1. Power nets carry the readers' draw as a conductance `I/V` over time instead of a current.
2. That current is taken from the charge that left the replay source, averaged over 2 µs. Bypass capacitors turn the
   straight-line pieces of a replayed voltage into spikes of up to 190 A, so the plain capture is useless as a load.
3. The fan's open-collector tach line keeps the R + bias fit, made without the start-up. It finds the MCU's 10 kΩ
   pull-up to 3.3 V. As a plain current, the line went to kilovolts whenever the fan's transistor was off.
4. `vin24` stays replayed from the whole run, as in the audit. Exchanging it ran away in every variant tried,
   including one where each side sees the other through a resistor (optimized waveform relaxation).

Even then the waveforms keep moving by 0.1 to 0.5 % per round.

## Does the number of rounds measure the cut?

Two hand-cut halves: a source with resistance `Zout` into a 1 kΩ reader, started cold (reader at 0 V, no load).

| Reader | Load model | `Zout/Zin` | Rounds to < 2 % | Error kept per round |
|---|---|---|---|---|
| resistor | current | 0.1 / 0.3 / 1 / 3 | 2 / 3 / never / never | 0.10 / 0.30 / 1.0 / 3.0 |
| resistor | R/C fit | 0.1 / 0.3 / 1 / 3 | 2 / 2 / 2 / 2 | under 0.0001 |
| 1 kΩ + 100 nF | current | 0.1 / 0.3 / 1 / 3 | 1 / 2 / 5 / never | 0.05 / 0.16 / 0.53 / 1.6 |
| 1 kΩ + 100 nF | R/C fit | 0.1 / 0.3 / 1 / 3 | 1 / 2 / 2 / 2 | under 0.0001 |
| 1 kΩ + rectifier | current (no fit) | 0.1 / 0.3 / 1 / 3 | 1 / 2 / 7 / never | 0.06 / 0.18 / 0.55 / 1.5 |

- With a replayed current the error kept per round is `Zout / Zin`, and at 1 or more it never settles. That number is
  a proper score; the count of rounds is a coarse version of it.
- With the R/C fit that stage 5 uses on signals, every linear load settles in two rounds, however strong the cut.
- In a chain run all at once the count is the length of the chain, with no feedback at all.
- The automatic split does not make such cuts in the first place. It keeps passive networks and loops together, so
  these halves had to be cut by hand. The signals it did cut in the circuits above come from op-amps, regulators and
  logic outputs, or from an open-collector line whose pull-up sits with its reader, so a score would have little to rank.

## For the bench (P2.4)

When Sub-CCTs are measured one after the other on real hardware, repeat the replay, and:

- go **upstream first**; one round then already contains every error that travels downstream;
- judge "settled" on the `.meas` rows between two rounds, and only after every chain of cuts has been walked once,
  never on how little a waveform moved in one round;
- load power nets with an electronic load in constant-resistance mode, not constant current, at least until the rail
  is up;
- keep the bench supply out of the exchange, and out of its current limit;
- give an open-collector net its pull-up on the board that holds the transistor.

## Found on the way

**Recombine dropped the 12 V inductor's series resistance.** ESR and DCR resistors that touch a shared net are
carried by every Sub-CCT on it, and merging the shared supply parts kept only the first Sub-CCT's copy. For the
dual-fan that left S2's 12 V inductor without its 25 mΩ (S1 kept it, shorted across `v12`) and S2's `avdd` filter
capacitor without its 0.2 Ω ESR. They now stay with the part they belong to
(`recombine._shared_supply_plan`, `test_esr_and_dcr_stay_with_their_part_when_shared_supplies_are_merged`).

Effect on the dual-fan's recombined board: `avdd_pp` +28.1 % → +2.7 %, `v5_pp` 0.0 % → +2.8 %, `v12_pp`
+8.7 % → +8.2 %. The two temperature ripple rows that already fail by a wide margin move by 1 to 2 points, everything
else by less than 0.5 (board models from before PR 142). The ripple rows move by a few points between any two runs of
this deck, and `avdd_pp` is 0.8 mV of [mostly solver noise](../2026-12-dual-fan-s1-breakpoints.md#still-open), so read this
as the right circuit, not as a better score.

## Limits

- One large design. The dual-fan on `rev1` (five Sub-CCTs) was not run.
- `vin24` is not exchanged, so a load step on one board that dips the shared 24 V is not carried to the other.
- Hardware noise and AWG/scope accuracy are not modelled.

## Reproduce

```bash
cd docs/investigations/2026-12-waveform-relaxation
python waveform_relaxation.py deck filter_chain                                     # seconds
python waveform_relaxation.py chain 8 --jacobi --sweeps 8                           # seconds
python waveform_relaxation.py ladder                                                # about a minute
python waveform_relaxation.py deck dual_fan --profile tessera-24 --order 2,1 --mode ideal --load current --sweeps 2 --tstop 4m
python waveform_relaxation.py deck dual_fan --profile tessera-24 --order 2,1 --open vin24   # about 40 minutes
```
