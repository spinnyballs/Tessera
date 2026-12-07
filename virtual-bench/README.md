# Virtual Bench — Track A Digital Twin & Simulation Suite

Pre-hardware simulation and verification suite for the **8-Bay Zoned Programmable Matrix** automated electronics development bench.

## Project Layout

```text
virtual-bench/
├── pyproject.toml
├── README.md
├── rtl/
│   ├── fpga_crossbar.v          # Synthesizable 56-IO 24-pin soft crossbar (SB_IO + RP2040 SPI + tile-side contention + 1024x24 BRAM LA)
│   ├── tb_fpga_crossbar.v       # Self-checking Verilog testbench (8 tests over 12.5 MHz SPI + 100 Ohm contention fixture)
│   └── synth_check.ys           # Yosys Lattice iCE40HX synthesis verification script (BRAM, SB_IO, 0 comb loops)
├── virtual_bench/
│   ├── __init__.py
│   ├── spec.py                  # 8-bay zoned baseboard spec, datasheet switch parasitics, 1U/2U tile schema
│   ├── erc.py                   # Deterministic Electrical Rule Checker (OVP, rail shorts, CH446Q current/voltage limits, contention)
│   ├── router.py                # NetworkX graph auto-router + 25-circuit Monte Carlo bus-sizing benchmark
│   ├── spice_backannotate.py    # Route-to-SPICE parasitic back-annotation exporter (RouteAllocation -> .subckt)
│   ├── spice_sim.py             # Batch ngspice simulations (Op-Amp Rf parasitics, I2C CH446Q vs CB3Q, Stage1->Stage2 PSRR replay)
│   ├── fuzzer.py                # 2-port impedance-corrected co-simulation + coarse-to-fine adaptive ngspice fuzzer
│   └── bench_api.py             # MCP-ready VirtualBench controller + agent session demo
├── scripts/
│   └── run_all_experiments.py   # Runs all benchmarks/simulations and exports results/benchmark_results.json
├── results/
│   └── benchmark_results.json   # Consolidated numerical results & waveforms
└── tests/
    └── test_virtual_bench.py    # End-to-end pytest suite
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
```
