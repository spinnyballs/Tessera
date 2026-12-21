# Power-bay switch matrix: how small, and which switch

- **Date:** 2026-12-22
- **Status:** **decided** (Roshan, 2026-12-22): trim to matrix F and build it from MOSFET switches, 3 A continuous and 5 A
  in short peaks. The twin models it on every board profile. "Today" below means the 48-switch matrix the study
  started from; the script still builds it (`FULL_POWER_MATRIX`).
- **Scope:** item 1 of [parts to lock](parts-to-lock.md): the 48 power-relay crosspoints per module, for the
  three-module build (`tessera-24-modular`).
- **Numbers:** `python scripts/power_relay_matrix.py` (matrix, about 25 s) and `python scripts/power_switch_node.py`
  (switch node, about 40 s, needs ngspice; run here on 42), both from `virtual-bench/`. The KEY_N_DOCK sheet is not in
  this repo, so it goes in with `--deck`; without it the counts are 172 cases instead of 178 and nothing else changes.

## Outcome

1. **Trim the matrix from 48 power switches per module to 20, plus 2 small sense switches.** Every circuit in the repo
   that routes today still routes, and random six-bay designs route far more often than they do today (99.8 %
   against 0.5 %, with each converter seated in a partner pair). The gain comes from a direct link between the two
   power bays of a module, not from the shared buses.
2. **Build it from back-to-back 60 V MOSFET pairs with photovoltaic gate drivers.** First choice `CSD88537ND` plus
   `VOM1271`: about 2,000 mm² and US$30-40 per module, under 2.5 mm tall. That suits **3 A continuous, with 5 A only
   as a short peak**. Keep a small sealed relay as the fallback; the same matrix works with either.
3. **The twin has a safety gap that has to be fixed together with the trim.** The router can put an ordinary net on a
   bus that is tied straight to a live rail, and ERC does not notice. The dual-fan preset does this today: its 5 V
   output sits on the ground bus. See [section 2](#2-safety-gap-nets-routed-onto-a-live-rails-bus).

The proposals in parts-to-lock, tested:

| Proposal | Result |
| :-- | :-- |
| "Limit each pin to, say, VIN/VOUT/PGND/LOAD" | **No.** It needs 32 switches, breaks the dual-fan demo, and no four-bay random design routes. The AUX buses are the useful ones; VIN and PGND are the ones to drop |
| "Prefer back-to-back MOSFETs" | **Yes, but only on the trimmed matrix.** On today's 48, the open MOSFETs load a converter's switch node too heavily |

## 1. What the circuits use

The script routes the presets, the repo decks, the golden circuits and the KEY_N_DOCK power sheet on all four board
profiles: 178 cases, 31 with nets on the power buses. Of those, 28 route today. The other three fail today for
their own reasons on the 8-bay board and are left out below.

| Pin | What circuits use it for | Finding |
| :-- | :-- | :-- |
| P1 | Stage input | Mostly the AUX buses and VIN; VOUT once (dual-fan S3 injects the bench supply there) |
| P2 | Stage output or switch node | Mostly the LOAD and AUX buses |
| P3 | Power ground on every catalog tile | **Never routed. 12 switches per module do nothing** |
| P4 | Output-voltage sense | 16 uses, all of them reading P2 of the partner bay |

Of the 36 nets that only join a P2 to a P1, 30 stay between the two power bays of one module. That is a converter
feeding its inductor, so it is also the noisiest node on the board.

**KEY_N_DOCK neither limits nor proves the trim.** Its power sheet puts nothing on the power buses: the currents
are small and it routes on the analog lanes.

## 2. Safety gap: nets routed onto a live rail's bus

In the router graph `PWR_VIN_BUS` is tied to `VIN_PWR` and `PWR_PGND_BUS` to `PGND`, with no switch in between. The
router still offers both as spare buses for any power net, after the two AUX buses are taken. (The VOUT and LOAD
buses also end at bench terminals, but those are dead unless the design uses them.) On all three 24-bay
profiles this gives:

| Circuit | Net | Bus | On a real board |
| :-- | :-- | :-- | :-- |
| Preset `dual_fan_demo` | `V5` (5 V output) | `PWR_PGND_BUS` | 5 V output shorted to ground |
| Preset `dual_fan_demo` | `BUCK5_SW` (switch node) | `PWR_VIN_BUS` | Switch node shorted to the 24 V input |
| Imported `dual_fan_demo`, S1 | `V5` | `PWR_VIN_BUS` | 5 V output shorted to the 24 V input |

ERC reports none of these, in the twin or through Studio's backend. Nothing is at risk now because there is no
hardware, but the twin calls a wiring safe that would be a dead short.

It can't be fixed on its own. With today's matrix there is **no** safe bus assignment for the dual-fan preset, so a
rule alone would stop the demo from routing. The trimmed matrix below gives it one.

## 3. How far the matrix can shrink

"Twin rule" is today's router on a graph with switches removed. "Electrical rule" also refuses the shorts of section 2.
Random designs are 2,000 generated multi-converter circuits per column, with each converter seated in a partner pair
as the placer does.

| Matrix | Power + sense switches per module | Twin rule | Electrical rule | Random, 4 bays | Random, 6 bays |
| :-- | ---: | ---: | ---: | ---: | ---: |
| A. Today | 48 + 0 | 28/28 | 25/28 | 100 % | 0.5 % |
| B. VIN, VOUT, PGND, LOAD only | 32 + 0 | 25/28 | 22/28 | 0 % | 0 % |
| C. Today, P3 fixed to ground | 36 + 0 | 28/28 | 25/28 | 100 % | 0.5 % |
| D. C, with switches in the VIN and PGND ties | 36 + 0 | 28/28 | 28/28 | 100 % | 58.5 % |
| E. VIN on P1 only, no PGND bus, no partner link | 26 + 0 | 25/28 | 25/28 | 100 % | 0.5 % |
| **F. E with partner link and sense switch (recommended)** | **20 + 2** | needs router support | **28/28** | **100 %** | **99.8 %** |
| H. F with three shared buses | 16 + 2 | needs router support | 25/28 | 100 % | 50.2 % |
| I. F with five shared buses | 24 + 2 | needs router support | 28/28 | 100 % | 100 % |

Matrix F, per power bay:

| Pin | Reaches | Switches |
| :-- | :-- | ---: |
| P1 | VIN, AUX0, AUX1, LOAD, VOUT | 5 power |
| P2 | AUX0, AUX1, LOAD, VOUT, and a direct link to the partner bay's P1 | 5 power |
| P3 | Wired to power ground | 0 |
| P4 | The partner bay's P2 | 1 sense |

The smallest matrix that still routes every repo circuit (exact search) is 16 + 2: F without P1 to VIN and P1 to VOUT.
It isn't worth it: without P1 to VIN only 46 % of the random six-bay designs route. Without the partner link it is 1 %.
(Both measured on matrix G in the script, which is F with the E-load on every bus and has the same headroom.)

**What F gives up:**

- P3 can only be ground. Every catalog tile already uses it that way.
- A low-side shunt, or any other power return through a bus, no longer fits. A current-sense tile has to sit in the
  positive line, or carry its own return.
- P4 can only sense the partner bay.
- The link only helps when a converter and its inductor sit in partner bays. The placer already did this for the
  repo's circuits, except the dual-fan with blank tiles reserved for its regulators, so it is now a placer rule. With
  bays filled at random, only 0.8 % of the six-bay designs route (none do today).

The `PWR_PGND_BUS` conductor becomes plain ground pins on the backplane connector.

**Backplane:** the E-load keeps its 2 power switches. The 4 scope channels also tap all 6 power buses, which the twin
models as 24 more power relays. They carry only signal current, so small 60 V photorelays will do.

## 4. Which switch

The twin's `POWER_RELAY` promises 5 A, ±40 V, 15 mΩ and 5 pF. No candidate meets all four. Datasheet values, at 25 °C:

| Candidate | Voltage | Current | On-resistance | Off capacitance | Off leakage | Height |
| :-- | :-- | :-- | :-- | :-- | :-- | ---: |
| **[CSD88537ND](https://ti.com/lit/gpn/CSD88537ND)**, dual NMOS, two in series | 60 V | About 3 A continuous (heat) | 25 mΩ typ, 30 max | 133 pF typ, 173 max per FET | ≤ 1 µA at 48 V | 1.75 mm |
| [CSD88539ND](https://www.ti.com/lit/gpn/CSD88539ND), same package | 60 V | About 2.5 A (heat) | 46 mΩ typ, 56 max | 70 pF typ, 91 max per FET | ≤ 1 µA at 48 V | 1.75 mm |
| [DMT6018LDR](https://www.diodes.com/part/view/DMT6018LDR), dual 3 × 3 mm | 60 V | About 3 A | about 26 mΩ typ | 226 pF per FET | ≤ 1 µA | Flat |
| GaN bidirectional (`IGK048B041S`, `GANB4R8-040CBA`) | 40 V absolute max | > 5 A | 4.8 mΩ | Not checked | 3-20 µA | Flat |
| [AQV252G3S](https://www.farnell.com/datasheets/3962534.pdf), photorelay | 60 V | 3.3 A | 33 mΩ typ, 60 max | Graph only | ≤ 1 µA | about 2 mm |
| [TLP3547](https://lcsc.com/product-detail/Solid-State-Relays-MOS-Output_TOSHIBA-TLP3547-TP1-F_C2152315.html), photorelay | 60 V | 5 A | 22 mΩ typ, 50 max | 850 pF | ≤ 1 µA | 3.65 mm |
| Omron G6DN, relay | 30 VDC, 250 VAC | 5 A | ≤ 100 mΩ | About 1 pF (assumed) | None | 12.5 mm |
| TE Axicom IM (`IM03DGR`), relay | 220 VDC | 5 A ("contact TE" at 5 A) | < 50 mΩ | ≤ 1 pF | None | 5.65 mm |

**Ruled out:** the GaN parts have no margin over ±40 V, and their gates leak more than a photovoltaic driver supplies.
`DMT6018LDR` can turn on by itself (below). `TLP3547` adds 850 pF per open switch. G6DN is rated for 30 VDC, below
the ±40 V the board promises.

### Open switches on a converter's switch node

A MOSFET that is off still has capacitance, and a fast edge can lift its gate. Both matter on the net from a buck to
its inductor. ngspice, 24 V to 5 V buck, 500 kHz, about 3.3 A, worst-case threshold voltage:

| Switch | Extra loss, trimmed (9 open) | Extra loss, today's 48 (36 open) | Highest gate voltage when off, trimmed | Threshold (min) |
| :-- | ---: | ---: | ---: | ---: |
| CSD88537ND | 0.13-0.75 W | 1.0 W to shoot-through | 0.4-1.4 V | 2.6 V |
| CSD88539ND | 0.12-0.32 W | 0.7-1.4 W | 1.4-2.1 V | 2.6 V |
| DMT6018LDR | 0.18 W to shoot-through | shoot-through | 0.3-1.4 V | 1.0 V |
| Relay | about 0 | about 0 | n/a | n/a |

The ranges cover two model fits (typical Coss at 30 V, and output charge Qoss, the pessimistic end), a low or high
impedance on the far side of the open switches, and a 100 kΩ or 1 MΩ gate hold. "Shoot-through" means open switches
turned on and the input power went above 200 W. The converter itself is a simple stand-in, so compare rows rather than
reading them as efficiency.

This gives three selection rules: **minimum threshold of 2 V or more, low Crss, and a gate that is held off firmly.**
The partner link helps here too: the switch node goes through one switch instead of two, which saves another 0.2-0.4 W.

### Gate driver and sense switch

- **[VOM1271](https://wwwlegacy.vishay.com/docs/83469/vom1271.pdf)** makes a floating gate voltage from an LED: 7.8 V min
  and 8.4 V typical, enough for the CSD parts (specified from 6 V). LED off means switch open, so losing power or
  pressing E-stop opens the matrix. It supplies only 6-15 µA, so switching takes roughly 2-6 ms (*estimate*) and must
  happen with the power off. `TLP3906` is cheaper, but its output falls to about 5 V when hot.
- **The main unknown** is how firmly VOM1271 holds a gate off. Its datasheet gives no figure, and it is too weak to
  feed a low-value hold resistor. The simulation passes with 1 MΩ; measure it on the P1.1 coupon.
- **P4 sense and scope taps:**
  [TLP172AM](https://toshiba.semicon-storage.com/us/semiconductor/product/isolators-solid-state-relays/photorelay-mosfet-output/detail.TLP172AM.html)
  photorelay, 60 V, 0.5 A, 2 Ω, 20 pF. `TLP3475S` is smaller and has lower leakage (≤ 1 nA), at about US$5.50.

### Why 3 A and not 5 A

The CSD88537ND pair is 30 mΩ at most when cold and about 48 mΩ hot (*assumes* ×1.6). On its 75 °C/W package, 3 A gives
0.4 W and about 30 °C of rise. 5 A gives 1.2 W and about 90 °C, which leaves no margin. The largest current the
importer gives any net is 2.5 A (its cap), the `TPS5430` buck is a 3 A part, and the inductor tile is rated 4 A. For 5
A continuous, use two pairs in parallel (more area and twice the capacitance) or the relay.

## 5. Count, area and cost per module

Area and cost are **this note's estimates**: package plus clearance, driver and LED or coil drive, with 20 % for
routing. Prices are LCSC or distributor list prices from late 2026, before assembly.

| Switch | mm² each | Today, 48 | Trimmed, 20 | Cost, 48 | Cost, 20 | Height |
| :-- | ---: | ---: | ---: | ---: | ---: | ---: |
| **CSD88537ND + VOM1271** | 100 | 4,800 mm² | **2,000 mm²** | US$70-90 | **US$30-40** | about 2.3 mm |
| Photorelay, AQV252G3S | 72 | 3,500 mm² | 1,400 mm² | US$385 | US$160 | about 2 mm |
| Photorelay, [APV252G3EH](https://www.lcsc.com/product-detail/C42444432.html) (3 A) | 110 | 5,300 mm² | 2,200 mm² | US$75 | US$32 | about 3.5 mm |
| Relay, TE Axicom IM | 130 | 6,200 mm² | 2,600 mm² | US$180 | US$75 | 5.65 mm |
| Relay, Omron G6DN | 148 | 7,100 mm² | 3,000 mm² | US$60 | US$25 | 12.5 mm |

The two sense switches add about US$1 and 100 mm². For scale, the whole bay grid is about 7,600 mm² and the two power
pockets are about 1,800 mm².

So the trim matters more than the part: it removes 58 % of the area whichever switch is used. MOSFETs still win on
height, because about 2.3 mm can go under the board below the power bays, and on wear and coil power. Relays win on
capacitance, leakage and real isolation. `APV252G3EH` is worth a sample on the coupon because it puts the pair and
driver in one package at the same price, but only 200 were in stock and its capacitance is not checked.

**Fallback:** if the coupon shows that open MOSFETs disturb a switch node, use TE Axicom IM relays in the same matrix.
That costs about 600 mm² and US$40 more per module, and the parts stand 5.65 mm tall.

## 6. Decision (2026-12-22)

1. **Matrix:** F, 20 power and 2 sense switches per module.
2. **Switch:** MOSFET pairs with photovoltaic drivers. Relays stay the fallback if the coupon fails.
3. **Rating:** 3 A continuous and 5 A in short peaks per path. More than that needs doubled pairs or relays.

## 7. Next steps

1. **Twin: done** (one PR, because the parts depend on each other). Other nets stay off the VIN and PGND buses and ERC
   refuses one that gets there; every profile has the partner link and sense switch; partner-bay seating is a placer
   rule; `POWER_RELAY` has the chosen part's resistance and capacitance, and `POWER_SENSE` is the small switch. Board
   runs check the simulated current of every power switch against 3 A continuous and 5 A peak.
2. **P1.1 coupon (#11):** one matrix row with `CSD88537ND`, `CSD88539ND`, `APV252G3EH` and one IM relay. Measure gate
   hold-off on a real switch node, heating at 3 A and 5 A, and off leakage when hot.
3. **Firmware (#14):** switch only with the power off, and self-test for a shorted pair before energizing.
4. **Outline:** allow 2,000 mm² per module for the switches when the board outline is drawn.

## Not checked

- The hot end of the switch resistance (46 mΩ) in the twin's verdicts. The twin uses 25 mΩ and 133 pF.
- MOSFET safe operating area when E-stop opens a path under load. The input eFuse should cut first.
- Photorelay behaviour on a switch node, and stock beyond the listings above.
