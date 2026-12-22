# Breadboard check: step 0

Can a script find a mistake on a breadboard faster than you can with a multimeter? This folder tests that, with four small
circuits, an ordinary breadboard and a meter. It is step 0 of the
[Jumperless study](../docs/research/jumperless-studio-study.md#6-when-a-real-board-is-needed). It uses nothing from Jumperless.

The script knows the circuit. It works out what each point should read, with a band for part tolerance and meter error, and says
PASS, FAIL or can't tell for each reading you type in.

It takes two evenings: one to wire and check, one to test (about two hours each, a guess).

## What this can and can't show

Read this first, because a good score here is easy to oversell.

- **It finds mistakes. It does not prove a circuit right.** With ordinary parts a healthy build gets "No FAIL", almost never PASS,
  because 5 % resistors and an LED move the voltages by more than the 2 % PASS band.
- **DC voltages only show faults that move a DC voltage.** In the simulated rehearsal the script caught 52 of the 54 faults it can
  plant here. It misses a wrong RB in the transistor switch: 5.1k never shows, 100k shows about 6 times in 10.
- **A resistor has to be well off.** About 1.2 to 1.5 times too big or too small, depending on where it sits. RB needs 7 to 11 times.
- **R2 in the LED and switch circuits is there to help the script.** It turns the LED current into a voltage. Without it, a wrong LED
  resistor in the switch was caught in 4 of 40 simulated builds. On a Jumperless the switches' own resistance does this job.
- **These four circuits suit DC.** Across the study's larger set of real circuits, DC readings caught 111 of 325 wrong parts, and
  298 once gain and frequency were measured too. A pass here says nothing about filters, amplifiers with capacitors or timers.

The rehearsal is the model judging itself, so real parts can only do worse. Finding out how much worse is the point of the test.

## What you need

- A breadboard with 63 rows (830 holes), about 10 jumper wires, a multimeter.
- A steady 5 V: a bench supply set to 5 V and 100 mA, or a USB breakout. All four circuits together take about 20 mA.
- 2 red LEDs. Not green, blue or white: they need a different voltage.
- 2 small NPN transistors of the same type: BC547, 2N3904 or PN2222.
- 1 LM358 in the 8-pin DIP package.
- Resistors: 3 × 10k, 3 × 2k, 2 × 1k, 1 × 5.1k, 2 × 330, 2 × 100 ohm.
- For the faults, one of these:
  - **Someone to help (better).** One more of each: 10, 100, 220, 330, 1k, 2k, 5.1k, 10k, 100k. They need no electronics.
  - **On your own.** Masking tape, a pen, and 10 of each of those values. You will tape and mark 51 resistors. This way only covers
    wrong resistor values. A helper can also leave a leg in the wrong row or turn a part round.

These values are all in the common ten-value starter kits.

## Evening 1: set up and wire

1. Open a terminal in this folder. On Windows type `py` where this page says `python`. The script needs Python 3.10 or newer and
   ngspice, and no other packages.

   ```
   python check.py setup
   ```

   It says which ngspice it found, then asks for your meter's accuracy and your resistor tolerance. If you have the Tessera Studio
   app installed, it uses the ngspice inside it. If it finds none, it tells you where to get one.

2. **Don't run `predict` or `measure` without `--no-numbers` before the test.** They print the expected voltages, and you would then
   know them for the meter-only method.

3. Wire all four circuits. They fit on one board and stay there for the whole test. "Left" is columns a to e, "right" is f to j.

![Breadboard layout](board.svg)

![Circuit diagrams](circuits.svg)

Rails: 5 V to the left + rail, ground to the left - rail. Join the left rails to the right ones. On some boards the rails have a break
in the middle; bridge it with two short wires.

**LED**

- R1: 330 from the + rail to row 3 left
- D1: red LED, long leg in row 3 left, short leg in row 5 left
- R2: 100 from row 5 left to the - rail

**Transistor bias**

- Q1: collector in row 14 left, base in row 15 left, emitter in row 16 left
- R1: 10k from the + rail to row 15 left
- R2: 5.1k from row 15 left to the - rail
- RC: 2k from the + rail to row 14 left
- RE: 1k from row 16 left to the - rail

**Transistor switch**

- Q1: collector in row 30 left, base in row 31 left, emitter in row 32 left
- RB: 10k from the + rail to row 31 left
- R1: 330 from the + rail to row 28 left
- D1: red LED, long leg in row 28 left, short leg in row 30 left
- R2: 100 from row 32 left to the - rail

**Op-amp, gain of 3**

- U1: LM358 across the middle gap, pin 1 in row 40 left, pin 8 opposite it
- R1: 10k from the + rail to row 42 left
- R2: 2k from row 42 left to the - rail
- RG: 1k from row 41 left to the - rail
- RF: 2k from row 46 left to row 41 left
- Wire from row 40 right to the + rail
- Wire from row 43 left to the - rail
- Wire from row 43 right to the - rail
- Wire from row 41 right to row 42 right
- Wire from row 40 left to row 46 left

Transistor legs, by type: a **BC547** goes in with its flat side towards the rails, a **2N3904** or **PN2222** with its flat side towards
the middle gap. Makers differ, so check yours against its datasheet. Check pins 4 and 8 of the LM358 twice: a reversed supply kills it.

4. Power on, then check each circuit:

   ```
   python check.py measure led --no-numbers
   python check.py measure bias --no-numbers
   python check.py measure switch --no-numbers
   python check.py measure opamp --no-numbers
   ```

   "No FAIL" means nothing is clearly wrong. On a FAIL, recheck the wiring. If the wiring is right and it still says FAIL, stop: the model
   is wrong about a real part, and that is already a result. Post the readings in the project thread.

## Evening 2: the test

```
python check.py seal
```

This draws 12 builds in random order: 8 with one fault, 4 healthy. It doesn't show you the list. It asks if someone is helping.

- **With a helper:** before each build the screen tells the helper what to change, and what to put back from the last one. Look away
  while they do it. On a healthy build they take a part out and put the same one back, so it sounds the same.
- **On your own:** take all the resistors out, tape and mark them as the sheet says, then mix them up. Leave a day before the test if
  you can, so you forget which mark was which. Each build tells you which marks to fit.

Then, 12 times:

```
python check.py next
```

Each build has two timed parts:

1. **The meter alone.** Decide if the circuit is healthy, and if not, which part to check first. You may use the diagrams above, a
   calculator and any setting on the meter. Leave every leg in its hole, don't read colour bands and don't look for the change by eye.
   You may name two parts, because some faults look the same from outside: R1 too big and R2 too small, for example.
2. **The script.** Take the readings it asks for and type them in. It saves them and shows you nothing.

You can stop between builds and carry on another day. When all 12 are done, put the meter away:

```
python check.py review
python check.py score
```

`review` shows the 12 tables in a new order. For each one, name the part you would check first. `score` opens the list, says passed or
not, and writes `session/report.md` with every reading. **Post that file in the project thread.**

## How it is scored

The study set the rule before the test. All three must hold:

| | Needed |
|---|---|
| Faults the script calls FAIL | at least 6 of 8 |
| Healthy builds the script calls FAIL | at most 1 of 4 |
| Faults where the script beats the meter alone | at least 4 of 8 |

For the third line, naming the right part beats only seeing that something is wrong, and that beats missing it. If both methods name
the right part, the faster one wins. Any other tie counts against the script. The script's time is taking the readings plus reading
the table.

Two things tilt this slightly towards the script. It always goes second, so your hand already knows the points, and by the desk round
you may remember a build. The other order would be worse: you would start the meter-only part with all the readings already taken.

If it passes, the study's next condition is a USB program that works against a simulated Jumperless. Only when both hold is a board
worth buying. If it fails, stop there.

## The verdicts

`measure` compares each reading with the prediction. Δ is how far off it is, in percent. U is the band: every part at the edge of its
tolerance, the spread between transistors and LEDs, the supply reading and the meter, combined as in
[ADR-005](../docs/ADR-005-verdict-uncertainty.md) (each a rectangular range, k = 2).

| Verdict | When |
|---|---|
| PASS | Δ + U is within 2 % |
| WARN | between 2 % and 10 % off, whichever end of the band is true |
| FAIL | Δ − U is more than 10 % |
| can't tell | the band crosses one of those edges; it names the two verdicts it could be |

The bands and the rule are ADR-005's. What differs is U: Studio compares two simulations of the same parts, so it leaves part tolerance
and meter error out. A reading below 2 % of the supply is judged as if that were its size, because a percentage of almost nothing means
nothing.

## Your own circuit

`python check.py measure mycircuit.cir` works on any small DC circuit. The file is an ordinary SPICE netlist plus lines that start
with `*@`. Only `supply` is required. The files in [`circuits/`](circuits) are examples.

| Line | Meaning |
|---|---|
| `*@ supply VCC` | the source you will measure and type in first |
| `*@ read e 16L emitter of Q1` | a point to measure: node, row (optional), description. Without any, every node |
| `*@ tolerance R1 1` | this resistor is 1 %, whatever `setup` says |
| `*@ spread NPN1(BF) 50 800 gain of Q1` | a model value, or a source, that varies from part to part |
| `*@ fixed RX` | not a real resistor: no tolerance, never faulty |
| `*@ title`, `place`, `chip`, `wire` | name and wiring list, for `python check.py wiring` |

`python check.py predict mycircuit.cir` prints the expected voltages and what makes each band wide.

## What was checked, and what wasn't

Checked on a PC: the arithmetic against hand calculation, the rule against Studio's own code, the wiring lists against the simulated
circuits, every fault against the parts' ratings, both kinds of session played through from start to score, and healthy builds with
other makers' transistor and LED models. `python rehearse.py` repeats the rehearsal; `pytest` in this folder runs the tests.

Not checked: anything on a real breadboard.

Part ranges come from datasheets: [BC547](https://www.onsemi.com/pdf/datasheet/bc550-d.pdf) (gain 110 to 800 by group, base-emitter 0.58
to 0.70 V at 2 mA, at most 0.25 V across it when on), [2N3904](https://www.montana.edu/aolson/ee503/2N3903-D_onsemi.pdf) (gain at least 70 at
1 mA) and [LM358](https://www.ti.com/lit/pdf/slos068) (offset up to 7 mV, input current up to 250 nA). The LED range, 1.7 to 2.1 V at 10 mA, is
an estimate for common red LEDs.

This folder uses nothing else in the repo, so it can move to another one as it is. Outside it there are only links in
`AGENTS.md`, `CHANGELOG.md`, `docs/testing/ci.md` and the study, and the "breadboard-check tests" steps in the CI workflows.
