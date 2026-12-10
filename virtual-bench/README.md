# Virtual Bench — Track A Digital Twin & Simulation Suite

Pre-hardware simulation and verification suite for the **Zoned Programmable Matrix** automated electronics development bench. Board size comes from a **board profile** (`build_board_spec()` in `spec.py`): `rev1` is the frozen 8-bay `3D + 3A + 2P` proof board behind all P0.1–P0.7 results, and `tessera-24` is the 24-bay `9D + 9A + 6P` target board (provisional fabric, Rev-1 × 3).

## Project Layout

```text
virtual-bench/
├── pyproject.toml
├── README.md
├── rtl/
│   ├── fpga_crossbar.v          # Synthesizable 56-IO 24-pin soft crossbar (SB_IO + RP2040 SPI + tile-side contention + 1024x24 BRAM LA)
│   ├── tb_fpga_crossbar.v       # Self-checking Verilog testbench (8 tests, SPI at 8 system clocks per SCLK + 100 Ohm contention fixture)
│   ├── synth_check.ys           # Yosys Lattice iCE40HX synthesis verification script (BRAM, SB_IO, 0 comb loops)
│   ├── fpga_crossbar_tq144.pcf  # 56-IO iCE40HX4K-TQ144 pin constraints (P0.7)
│   └── pnr_timing_check.py      # yosys -> nextpnr-ice40 -> icetime gate at the 48 MHz Rev-1 clock (Fmax ~61 MHz); reports LC use vs. 3,520
├── virtual_bench/
│   ├── __init__.py
│   ├── spec.py                  # Board profiles (rev1 8-bay, tessera-24), datasheet switch parasitics (CH446Q ±6 V, ADG1414 ±15 V HV_ABUS), 1U/2U tile schema
│   ├── erc.py                   # Deterministic Electrical Rule Checker (OVP, rail shorts, CH446Q ±6 V / ADG1414 ±15 V limits, contention)
│   ├── router.py                # NetworkX graph auto-router + 25-circuit Monte Carlo bus-sizing benchmark
│   ├── spice_backannotate.py    # Route-to-SPICE parasitic back-annotation exporter (RouteAllocation -> .subckt)
│   ├── spice_sim.py             # Batch ngspice simulations (Op-Amp Rf parasitics, I2C CH446Q vs CB3Q, Stage1->Stage2 PSRR replay)
│   ├── supply.py                # CV/CC bench supply power-up model, soft start, expected-transient rules
│   ├── deck_runner.py           # Sandboxed batch ngspice run of imported decks (0.10 stage 1)
│   ├── spice_expr.py            # Safe SPICE .param/.func expression evaluator (no eval)
│   ├── design_ir.py             # Design IR: SPICE + KiCad parsers, subckt flattening, deck writer (0.10 stage 2)
│   ├── pin_maps.py              # Per-tile symbol-pin -> tile-pin maps, aliases, SPICE pin order, MCU GPIO pool
│   ├── design_map.py            # Part classes (tile/passive/parasitic/instrument/blank...) and electrical nets
│   ├── placer.py                # Places a mapped design on a board profile: bays, RC banks, taps, rails, nets
│   ├── partitioner.py           # Splits a design into board-sized Sub-CCTs: loops kept whole, weighted cuts, tap budget
│   ├── subcct_deck.py           # Per-Sub-CCT SPICE deck: ideal, or through the back-annotated routed matrix
│   ├── subcct_eval.py           # Boundary replay + fitted downstream loads, per-Sub-CCT Δ audit vs the whole design
│   ├── recombine.py             # Whole design rebuilt from Sub-CCTs on their boards, scored with the design .meas
│   ├── design_report.py         # Markdown report: import, partition, Δ audit, recombination
│   ├── fuzzer.py                # 2-port impedance-corrected co-simulation + coarse-to-fine adaptive ngspice fuzzer
│   └── bench_api.py             # MCP-ready VirtualBench controller + agent session demo
├── scripts/
│   └── run_all_experiments.py   # Runs all benchmarks/simulations and exports results/benchmark_results.json
├── results/
│   └── benchmark_results.json   # Consolidated numerical results & waveforms
└── tests/
    ├── test_virtual_bench.py    # End-to-end pytest suite
    ├── test_design_import.py    # Design IR, pin maps, mapping and placement (0.10 stage 2)
    ├── test_partitioner.py      # Sub-CCT partitioning on fixtures and the dual-fan design (0.10 stage 3)
    ├── test_subcct_deck.py      # Per-Sub-CCT load, route, ERC and decks in ngspice (0.10 stage 4)
    ├── test_subcct_eval.py      # PWL compression, load fits, whole-design ammeters, Δ audit (0.10 stage 5)
    └── test_recombine.py        # Recombined deck wiring, shared supply, report (0.10 stage 6)
```

## Quick Start

```bash
# Run full test suite (Python + real ngspice + real iverilog)
pytest -v

# Generate consolidated benchmark & waveform dataset
python3 scripts/run_all_experiments.py

# Standalone Verilog RTL simulation
iverilog -g2012 -o /tmp/sim_crossbar.vvp rtl/fpga_crossbar.v rtl/tb_fpga_crossbar.v
vvp /tmp/sim_crossbar.vvp +TRACE_OUT=/tmp/fpga_trace.json

# iCE40HX4K-TQ144 place-and-route + timing gate (needs nextpnr-ice40 + icetime)
python3 rtl/pnr_timing_check.py
```
