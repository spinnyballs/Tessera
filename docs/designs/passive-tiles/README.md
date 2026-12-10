# Passive tiles: INA matrix check (ADR-003)

`ina_matrix_check.cir` is the dual-fan 3-op-amp INA (`XINA`) on its own, with every net modelled as
the star `spice_backannotate.py` writes for one `ABUS` on `tessera-24`: pin capacitance, `65 Ω`
CH446Q switch, hub capacitance, `65 Ω`, pin. The pin and hub values are copied from the S1 matrix
deck of the dual-fan design (`A*` pin `11.75 pF`, `ABUS` hub `103–115 pF`). A `1 mV` differential
step is applied; the ideal output is `1.65 V + 0.666 V`.

Run it with `ngspice -b ina_matrix_check.cir` after setting the two `.param` lines.

| Scenario | Loop nets | Output net | `out_avg` | Gain vs ideal | `out_pp` (settled) |
| :-- | :-- | :-- | --: | --: | --: |
| ideal | ideal | ideal | 2.3159 V | — | < 1 nV |
| matrix (today) | 65 Ω + 110 pF | 65 Ω + 110 pF | 2.0095 V | −46 % | 6.0 mV (sustained) |
| switch R only | 65 Ω | ideal | 2.0059 V | −47 % | < 1 nV |
| bus C only | 110 pF | ideal | 2.3159 V | 0 % | < 10 nV |
| loop local, only IN/REF/OUT routed | ideal | 65 Ω + 110 pF | 2.3225 V | +1 % | < 1 nV |

What it shows (ngspice-42, 2026-12-10):

- **The low temperature reading is mostly a DC gain error, not the oscillation.** `RG` is `150 Ω`.
  Routed through the matrix it picks up two `65 Ω` switches in series, so the effective `RG` is about
  `280 Ω` and the gain drops from `666` to about `357`. The dual-fan board run reported temperature
  `55–71 %` low; this reduced model gives `46 %` low from that alone.
- **The oscillation needs both the switch R and the bus C.** With only one of them the stage is quiet.
  Together they put an RC pole near the OPA172's `10 MHz` GBW inside the feedback loop. This reduced
  model rings at `6 mV pp`; the full S1 deck, with its other loads, reached `~0.86 V pp`.
- **Keeping the loop on one tile fixes both.** Only the INA inputs, `REF` and output leave the tile.
  The remaining `+1 %` is the `RD2` feedback resistor seeing the output net's `130 Ω`; on a real loop
  tile `RD2` sits on the tile too.

## Switch-selected passives on the tile (§4a)

Same deck, all nets ideal, with an analog switch (`9.5 Ω`, `16 pF` each side) added on the tile:

| Switch in series with | `out_avg` | Gain vs ideal | `out_pp` |
| :-- | --: | --: | --: |
| `RF1`/`RF2`, output side | 2.3160 V | 0.0 % | < 1 nV |
| `RF1`/`RF2`, summing-node side | 2.3160 V | 0.0 % | < 1 nV |
| `RG`, both ends | 2.2412 V | −11 % | < 1 nV |

Without the matrix's bus capacitance the switch does not destabilize the loop; it only costs gain
where its resistance is comparable to the part it selects.

## Stackable loop adapter (§4b)

`ina_stack_check.cir`: the INA on a universal quad op-amp tile with all seven resistors on a stacked
adapter. Each op-amp pin and `REF` crosses one stacking contact (series R + L, C on each side); the
output still goes through the bay pin and matrix to a scope tap.

| Contact per pin | `out_avg` | `out_pp` |
| :-- | --: | --: |
| none (as drawn) | 2.315881 V | < 1 nV |
| `30 mΩ`, `2.5 nH`, `1.5 pF` (`POGO_CONTACT`) | 2.315881 V | < 1 nV |
| `100 mΩ`, `10 nH`, `5 pF` | 2.315882 V | < 1 nV |
| `1 Ω`, `30 nH`, `15 pF` | 2.315897 V | < 1 nV |

Against the matrix case above (`2.0095 V`, `6 mV pp`), the stack is indistinguishable from the drawn
circuit with this op-amp model.
