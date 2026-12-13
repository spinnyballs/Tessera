# Probes for the simulation/EDA audit

Scripts used as evidence in [`../simulation-eda.md`](../simulation-eda.md). Run from anywhere with the
`virtual-bench` dependencies (`numpy scipy networkx`) and ngspice on the path:

| Script | Finding | What it shows |
|---|---|---|
| `value_suffix_divergence.py` | SIM-01 | ngspice simulates `4k7` as 4 kΩ while the IR records 4700 Ω |
| `erc_declared_current.py` | SIM-03, SIM-11 | a 100 Ω load through the matrix passes ERC; a single-pin net is not reported |
| `odd_spice_decks.py` | SIM-11, SIM-12, SIM-14, SIM-15 | LTspice/PSpice/HSPICE-style and malformed decks through the importer |
| `solver_sensitivity.py` | SIM-07 | measurement spread with `method=gear` and a tighter `reltol` (about 15 s) |
