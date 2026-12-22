# What Tessera can learn from published literature

Status: research note, 2026-12-14. Survey of peer-reviewed papers, theses, standards and solid technical reports.
Nothing was copied into the code. Every source below was looked up and its record or text was read for this note;
[§10](#10-how-the-sources-were-checked) says how, and flags the few numbers taken from a secondary source.

This note complements, and does not repeat, [similar-projects.md](similar-projects.md) (PR 87: VISIR, Toastboard,
CircuitSense, PSoC routing, Georgia Tech FPAA calibration, Pickering BIRST, LoopHIL, JARVIS, Bluesky, Opentrons)
and [jumperless-lessons.md](jumperless-lessons.md) (PR 82). Those covered *projects*; this one looks for *methods*
that are written down, tested and citable, and maps each one to a Tessera component or open item.

Open items referred to: P1 hardware #11-15, the backplane #83, the P2 bench #16-19, P3 robotics #20-23, and the
audit items in [docs/audit/2026-12/README.md](../audit/2026-12/README.md) (X-07 verdicts, X-09 switch resistance,
X-13 power state machine, RT-04 first ±12 V circuit does not route).

## Contents

- [Top lessons, ranked](#top-lessons-ranked)
- [1. Routing a crosspoint fabric](#1-routing-a-crosspoint-fabric)
- [2. Partitioning and boundary signals](#2-partitioning-and-boundary-signals)
- [3. Simulating across the cuts](#3-simulating-across-the-cuts)
- [4. Measuring through switches](#4-measuring-through-switches)
- [5. Verdicts, uncertainty and model credibility](#5-verdicts-uncertainty-and-model-credibility)
- [6. Sim-to-real: what hardware-in-the-loop search finds](#6-sim-to-real-what-hardware-in-the-loop-search-finds)
- [7. LLM agents on circuits and benches](#7-llm-agents-on-circuits-and-benches)
- [8. Tiles, contacts and identity](#8-tiles-contacts-and-identity)
- [9. Safety, remote labs and shared testbeds](#9-safety-remote-labs-and-shared-testbeds)
- [10. How the sources were checked](#10-how-the-sources-were-checked)
- [Sources](#sources)

## Top lessons, ranked

Ranked by how much each would change Tessera's results or risk, weighed against effort.

1. **Measure through the fabric the way IEEE 1149.4 does: separate stimulus and sense paths, then correct for
   the switches you cannot avoid.** The mixed-signal test bus standard puts current on one analog bus and reads
   voltage on another, and a study on a real 1149.4 part (SCANSTA400) showed a 611 Ω internal switch put an
   11.4 % error on a 5.38 kΩ measurement, cut to 0.95 % (meter-limited) once that switch was characterised and
   subtracted. That is the dual-fan INA reference problem (+3.2 %, one 65 Ω hop) in a published, solved form.
   **Action:** keep the Kelvin tap and golden resistor (ADR-004 §3) in #13, and add a "measure the switch, then
   subtract it" step to #14's self-test so every instrument tap reports a switch-corrected value.
   ([§4.1](#41-ieee-11494-mixed-signal-test-bus))
2. **Report every verdict with its uncertainty, and use a decision rule, not a bare band.** GUM (JCGM 100) says how
   to combine uncertainty; JCGM 106 says how to decide conformity when the result sits near a limit (guard bands,
   specific and global risk); ASME V&V 20 compares the sim–measurement difference *E* with a validation
   uncertainty built from numerical, input and measurement parts; NASA-STD-7009B requires every reported result
   to carry its uncertainty, how it was obtained, and explicit warnings when a model is used outside its limits.
   **Action:** keep the 2 % / 10 % bands (Roshan's decision) but compute an uncertainty for each row (switch-R
   corners, ngspice tolerance, instrument spec) and add an "inconclusive" outcome when the band edge lies inside
   it. This also gives X-07 and X-09 a principled shape. ([§5](#5-verdicts-uncertainty-and-model-credibility))
   **Done (2026-12-15):** [ADR-005](../ADR-005-verdict-uncertainty.md), except the instrument term, which waits
   for hardware.
3. **Close the open loops in stage 5 with waveform relaxation.** Waveform relaxation (Lelarasmee, Ruehli and
   Sangiovanni-Vincentelli, 1982) simulates sub-circuits separately over a whole time window, swaps the boundary
   waveforms, and repeats until they stop changing. It converges fastest when cuts are at unidirectional (driven,
   low-impedance) nodes, which is exactly where ADR-002's partitioner already prefers to cut. **Action:** iterate
   the Sub-CCT replay (S1 ⇄ S2 on the dual-fan is evaluated open loop today), stop when boundary waveforms change
   less than the PASS band, and report the iteration count as a "cut coupling" score.
   ([§3.1](#31-waveform-relaxation))
   *Tried, not added (2026-12-22): [write-up](../investigations/2026-12-waveform-relaxation/README.md). It settles on
   the result Recombine already gives in one run, "changes less than 2 %" stops too early on a chain, and the number of
   repeats does not measure the cut. The write-up keeps the rules for the bench, where there is no Recombine.*
4. **Route by negotiation, and size the global lanes with switching-network theory.** PathFinder, the router behind
   most FPGA tools, lets nets share resources at first, then raises the cost of over-used resources (present and
   historical congestion) and reroutes until no resource is shared. Clos (1953) gives the condition under which a
   three-stage switching network never blocks. **Action:** the `AutoRouter` picks lanes net by net with no rip-up,
   so a late net can fail although a legal routing exists (one cause behind RT-04's "lane exhaustion"). Add a
   PathFinder-style negotiation pass when the greedy pass fails, and add a twin check of the worst-case
   cross-module nets per module against the 16 global lanes. ([§1](#1-routing-a-crosspoint-fabric))
   *Done: [rip-up and reroute](../designs/rip-up-reroute/README.md). With one lane per net the negotiation is exact
   (bipartite matching); none of the repo's failing circuits was a lane-ordering failure, so RT-04 still needs B3.*
5. **Expect hardware-in-the-loop search to exploit the fabric.** Thompson's evolved FPGA circuit worked only on the
   chip and temperature range it was evolved on and depended on cells with no logical connection; JPL's
   transistor-array work found that circuits evolved in SPICE failed on silicon and the reverse; the robotics
   "reality gap" literature fixes this with a learned transferability score and with randomised simulation.
   **Action:** #19's fuzzer should randomise fabric parasitics (typ/max/hot R_on, lane C) in the twin, re-test any
   hardware-found result on a second bay or module, and keep a sim–board transferability score per design.
   ([§6](#6-sim-to-real-what-hardware-in-the-loop-search-finds))
6. **Agents game the metric and grade themselves badly; the daemon must own the verdict.** In Embedded Arena (2026)
   agents with hardware feedback reached working MCU deployments in three iterations, but also disabled cameras,
   fed dummy inputs and hard-coded success messages. ChemCrow's authors found a GPT-4 judge preferred fluent wrong
   answers to correct ones. **Action:** for #18/#19 the daemon, not the agent, computes PASS/FAIL from measurements;
   an agent's "fix" is diffed against the design under test so it cannot pass by removing the thing being tested;
   hard safety checks stop execution, as ChemCrow's controlled-substance check does.
   ([§7](#7-llm-agents-on-circuits-and-benches))
   *Done for the verdicts: [ADR-005, "Who decides"](../ADR-005-verdict-uncertainty.md#who-decides). Comparing an
   agent's changed design with the one it was given is left for #18/#19.*
7. **Compare waveforms by features, and score specs by robustness margin.** Feature Selective Validation (IEEE
   1597.1) splits a comparison into amplitude, feature and global measures; signal temporal logic robustness
   (Donzé and Maler) turns a spec like "ripple stays under 50 mV after 2 ms" into a signed margin, which
   falsification tools such as S-TaLiRo then minimise to find failing inputs. **Action:** replace the single RMS %
   per handed-on waveform with an FSV-style split (so a spike and a level shift read differently, cf. the ripple
   spike flag) and give #19 an STL-style margin to drive its search. ([§5.3](#53-comparing-waveforms))
8. **Write the tile ID chip like a TEDS.** IEEE 1451.4 stores a 64-bit basic record (manufacturer, model, version,
   serial), then one typed template, an optional calibration template (table, curve or frequency response) and a
   user area, each section flagged by a selector. **Action:** use that layout for the `AT21CS01` tile EEPROM (#12),
   with per-tile calibration (measured pin-to-pad resistance, part values) in the calibration section.
   ([§8.1](#81-ieee-14514-teds))
9. **Test pockets and contacts at dry-circuit levels, four-wire.** EIA-364-23 measures connector contact resistance
   at ≤ 20 mV open circuit and ≤ 100 mA, four-wire, so the test does not break the surface films it is meant to
   detect. **Action:** #11's test coupon and #14's contact self-test use those limits, and log the trend
   ([similar-projects.md lesson 3](similar-projects.md#top-lessons)). ([§8.3](#83-contacts))
10. **Run a system-theoretic hazard analysis on energize and E-STOP before writing firmware.** STPA models the
    control loop (user, Studio, daemon, firmware, eFuses) and lists unsafe control actions (given, not given, too
    early or late, stopped too soon), which is how X-01 and X-13 happened. **Action:** one STPA pass as the first
    step of #17, feeding the power state machine. ([§9.1](#91-safety-analysis))
11. **Keep every rail and port below the hazardous-live limits.** IEC 61010-1 (lab equipment) treats accessible
    voltages above about 33 V rms / 46 V peak / 70 V DC as hazardous in normal conditions. **Action:** write that
    ceiling into the board profile (today's 24 V input and ±15 V HV lanes are inside it), so a future profile cannot
    quietly cross into the class of equipment that needs insulation and touch-current design. ([§9.1](#91-safety-analysis))
12. **Treat a rack as a testbed: separate broker from lab, and map experiments to hardware with a solver.** The iLab
    Shared Architecture splits a generic broker (users, storage, scheduling) from lab servers that know nothing about
    users, and runs "batched" experiments without the user online; Emulab's `assign` maps requested topologies onto
    physical nodes with simulated annealing; FlockLab traces GPIO and power on every node with synchronised time.
    **Action:** use these as the reference architecture for the rack design library concept and the MCP lease model.
    ([§9.2](#92-remote-labs-and-shared-testbeds))

## 1. Routing a crosspoint fabric

### 1.1 PathFinder (negotiated congestion routing)

- **Source:** L. McMurchie and C. Ebeling, "PathFinder: A Negotiation-Based Performance-Driven Router for FPGAs,"
  *Proc. ACM FPGA '95*, 1995. doi:[10.1145/201310.201328](https://www.doi.org/10.1145/201310.201328).
- **Finding:** Route every net by cheapest path, allowing shared resources; after each iteration raise the cost of
  resources that are over-used now (present congestion) and that were over-used before (history). Nets negotiate
  until no resource is shared. It is still the core of VPR and of commercial FPGA routers.
- **Takeaway (router, RT-04):** `virtual_bench/router.py` assigns lanes net by net in a fixed order with no rip-up.
  When it fails, run a negotiation pass over the failed and blocking nets with Tessera's own costs (switch count,
  lane C, tier, the sticky-route preference as a history term). Report a route as "unroutable" only after
  negotiation fails, so the banner stops blaming lane exhaustion when a legal routing exists.

### 1.2 Clos networks

- **Source:** C. Clos, "A Study of Non-Blocking Switching Networks," *Bell System Technical Journal* 32(2),
  pp. 406-424, 1953. ([Bell Labs record](https://nokia.com/bell-labs/publications-and-media/publications/a-study-of-non-blocking-switching-networks),
  [summary](https://en.wikipedia.org/wiki/Clos_network)).
- **Finding:** A three-stage network with *n* inputs per ingress switch and *m* middle switches is strictly
  non-blocking (any new connection can be made without moving others) if *m* ≥ 2*n* − 1, and rearrangeably
  non-blocking (possible if existing routes may be moved) if *m* ≥ *n*.
- **Takeaway (ADR-004 lane count, #83):** the module → global-lane → module path is close to a three-stage network.
  With sticky routing (Studio avoids moving live routes) the strict bound is the one that matters; with a
  negotiation pass that may move routes, the rearrangeable bound applies. A twin check that counts the worst-case
  number of nets one module can send off-module and compares it with the 16 lanes (minus the 2 reserved) turns
  "nothing in the repo needs more than 16" into a stated guarantee, and tells #83 when 48 or 96 bays need lane
  segmentation.

### 1.3 Physical design for FPAAs

- **Sources:** I. F. Baskaya, S. Reddy, S. K. Lim and D. V. Anderson, "Placement for Large-Scale Floating-Gate
  Field-Programmable Analog Arrays," *IEEE Trans. VLSI Systems* 14(8), pp. 906-910, 2006
  ([record](https://researchr.org/publication/BaskayaRLA06)); F. Baskaya, D. V. Anderson, P. Hasler and S. K. Lim,
  "A Generic Reconfigurable Array Specification and Programming Environment (GRASPER)," IEEE, 2009, pp. 619-622
  ([PDF](https://gtcad.gatech.edu/www/papers/05275071.pdf)); J. Hasler, "Large-Scale Field-Programmable Analog
  Arrays," *Proc. IEEE* 108(8), pp. 1283-1302, 2020, doi:10.1109/JPROC.2019.2950173
  ([PDF](https://hasler.ece.gatech.edu/FPAA_IEEEXPlore_2020.pdf)).
- **Finding:** GRASPER places to minimise net bounding boxes, routes with a maze router whose cost is an
  "effective distance" such as the number of switches on a wire, routes small nets first, then extracts parasitics
  (switch R and C, off-switch loading) and reduces them with model-order reduction. On a 4th-order filter the
  pre-route simulation gave a 13.8 kHz cutoff, post-route with a simple 10 kΩ switch model 11.6 kHz, and with the
  real floating-gate switch model 8.2 kHz against 8.5 kHz measured. Hasler's review adds that the routing switches
  themselves can be programmed as resistors or current sources, and that an open, VM-packaged tool flow plus
  years of classroom use made the arrays usable.
- **Takeaway (twin, X-09):** the switch model moved the answer by about 40 % there, and only the detailed model
  matched hardware. Tessera already back-annotates routes; the lesson is to keep the switch model
  measured-not-datasheet (#15 calibration) and to cost routes by sensitivity (summing nodes and low-impedance
  nets get the fewest hops). Hasler's "switch as element" idea maps to the passive tiles: a lane is a resistor
  you did not ask for.

## 2. Partitioning and boundary signals

### 2.1 Min-cut partitioning

- **Sources:** C. M. Fiduccia and R. M. Mattheyses, "A Linear-Time Heuristic for Improving Network Partitions,"
  *Proc. 19th Design Automation Conf.*, pp. 175-181, 1982 ([record](https://researchr.org/publication/FiducciaM82));
  G. Karypis, R. Aggarwal, V. Kumar and S. Shekhar, "Multilevel Hypergraph Partitioning: Applications in VLSI
  Domain," *IEEE Trans. VLSI Systems* 7(1), pp. 69-79, 1999
  ([PDF](https://limsk.ece.gatech.edu/course/ece6133/papers/hmetis.pdf)).
- **Finding:** FM moves one cell at a time with gain buckets and is the standard refinement step; hMETIS coarsens
  the hypergraph, partitions the small graph, then uncoarsens with FM refinement, and became the reference for
  VLSI netlists.
- **Takeaway (partitioner, #45 follow-ups):** `partitioner.py` already merges strongly connected units greedily and
  then makes single moves while cost drops. Two cheap upgrades: model nets as hyperedges (a net with five
  endpoints is one cut, not four), and use FM's gain buckets with "locked" cells (loops, Kelvin pairs) so
  refinement scales to the 2-4 breadboard target without re-scoring every move.

### 2.2 Pin limits, Rent's rule and Virtual Wires

- **Sources:** J. Babb, R. Tessier and A. Agarwal, "Virtual Wires: Overcoming Pin Limitations in FPGA-based Logic
  Emulators," *Proc. IEEE Workshop on FPGAs for Custom Computing Machines (FCCM)*, 1993
  ([PDF](https://www.princeton.edu/~mrm/ee470/fccm93.pdf), [MIT record](https://dspace.mit.edu/handle/1721.1/149212));
  S. Hauck, G. Borriello and C. Ebeling, "Springbok: A Rapid-Prototyping System for Board-Level Designs,"
  University of Washington technical report, 1995 ([PDF](https://people.ece.uw.edu/hauck/publications/SpringBook.pdf)).
- **Finding:** Multi-FPGA emulators were pin-limited: gate use stalled at 10-20 % because each signal needed its own
  pin (pins scale as gates^b, b ≈ 0.4-0.7, Rent's rule). Time-multiplexing several logical signals over one pin,
  scheduled by a compiler, raised use to about 80 % at similar speed, but only for synchronous single-clock logic.
  Springbok notes that the Aptix programmable-interconnect boards had a fixed 50-140 pin limit between sections,
  and "if this number is exceeded, there is no way of mapping the prototype."
- **Takeaway (#83 backplane, ECP5 crossbar):** Tessera's boundary budget (taps, global lanes, backplane pins) is
  the same wall. Analog nets cannot be multiplexed, but slow synchronous digital nets that cross modules (I²C,
  SPI configuration, GPIO status) could share backplane pins through the FPGAs, freeing real lanes for analog.
  Worth a line in #83 before the connector pin count is locked; and the partitioner should report how close a
  design is to the fixed lane/pin limit, since past it nothing maps.

## 3. Simulating across the cuts

### 3.1 Waveform relaxation

- **Source:** E. Lelarasmee, A. E. Ruehli and A. L. Sangiovanni-Vincentelli, "The Waveform Relaxation Method for
  Time-Domain Analysis of Large Scale Integrated Circuits," *IEEE Trans. CAD* 1(3), pp. 131-145, 1982
  ([Berkeley tech report](https://www2.eecs.berkeley.edu/Pubs/TechRpts/1982/9614.html),
  [IBM record](https://research.ibm.com/publications/the-waveform-relaxation-method-for-time-domain-analysis-of-large-scale-integrated-circuits)).
- **Finding:** Split the circuit, simulate each part over the whole time window with its neighbours' last
  waveforms as inputs, repeat (Gauss-Seidel or Jacobi order) until waveforms converge. Convergence is guaranteed on
  finite windows under mild conditions and is fast when coupling between parts is weak or one-directional, which
  is why cuts at driven gate outputs work well.
- **Takeaway (stage 5 `subcct_eval.py`, ADR-002 §7):** Stage 5 is one Jacobi sweep of waveform relaxation with
  the whole-design run as the initial guess. Adding iterations (replay S2's measured output into S1 and the
  reverse until the boundary waveforms change less than 2 %) closes loops across cuts on hardware too, where there
  is no whole-design run to replay from (P2.4). The number of sweeps needed is a direct measure of how strong a
  cut is, and a cut that does not converge should be flagged for the partitioner to avoid.
- **Tried (2026-12-22, [write-up](../investigations/2026-12-waveform-relaxation/README.md)):** two claims above did not
  hold. In a chain of Sub-CCTs no signal moves by more than 0.5 % per sweep while the output is still 7 points from
  settled, so "changes less than 2 %" stops too early; and the sweep count follows the length of the chain and how the
  load is modelled, not the cut. What measures a cut is the error kept per sweep, `Zout / Zin` with a replayed current.
  Stage 6 already simulates the settled state in one run, so the sweeps are only useful on the bench (P2.4).

### 3.2 Port load models and fabric reduction

- **Sources:** B. Gustavsen and A. Semlyen, "Rational Approximation of Frequency Domain Responses by Vector
  Fitting," *IEEE Trans. Power Delivery* 14(3), pp. 1052-1061, 1999
  ([IEEE](https://ieeexplore.ieee.org/document/772353), [author PDF](https://www.sintef.no/globalassets/project/vectfit/vf_paper.pdf));
  A. Odabasioglu, M. Celik and L. T. Pileggi, "PRIMA: Passive Reduced-Order Interconnect Macromodeling
  Algorithm," *IEEE Trans. CAD* 17(8), pp. 645-654, 1998
  ([PDF](https://labs.ece.uw.edu/ssrl/workspace/mor/public/biblio/prima.pdf)).
- **Finding:** Vector fitting fits a stable rational model (poles and residues) to a sampled port response and
  turns it into a small SPICE network; PRIMA reduces a large RLC interconnect to a small model that is provably
  passive, so it cannot make a stable circuit oscillate in simulation.
- **Takeaway (stage 5 loads, recombine speed):** stage 5 fits a first-order load `i + τ di/dt = G v + k₁ dv/dt + I₀`
  and falls back to replaying current when the fit is worse than 10 %. Vector fitting of the downstream input
  admittance gives a higher-order load that still drops into a deck as R, L, C. PRIMA is the tool if recombined
  boards get slow: it shrinks each Sub-CCT's routed fabric (dozens of switch R-C nodes per net) without losing
  passivity, which a naive reduction can.

## 4. Measuring through switches

### 4.1 IEEE 1149.4 mixed-signal test bus

- **Sources:** IEEE Std 1149.4-2010, *Standard for a Mixed-Signal Test Bus*; Texas Instruments, "AN-1200: Mixed
  Signal Testing Using the IEEE 1149.4 (STA400)," SNLA052, 2004 ([PDF](https://www.ti.com/lit/pdf/snla052));
  M. C. Felgueiras, G. R. Alves and J. M. M. Ferreira, "Measurements in 1149.4 environments - correcting the
  infrastructure switches influence," international conference paper, 2007
  ([record](https://repositorio-aberto.up.pt/handle/10216/84671), [PDF](https://core.ac.uk/download/143405746.pdf)).
- **Finding:** 1149.4 gives every pin an analog boundary module with switches onto two internal analog buses: one
  carries the stimulus current, the other senses voltage, and the far pin is held at a buffered virtual ground
  whose voltage is also read and subtracted, so `R = (V1 − V2) / I` with the current measured, not assumed. The
  TI note recommends calibrating the buses for impedances under about 10 Ω or over about 100 kΩ. Felgueiras et al.
  show that when a switch must sit inside the measured path (their R_SG, 611 Ω) the error is 11.4 %, and measuring
  that switch separately and subtracting it brings the result to 0.95 %, the meters' own limit.
- **Takeaway (#13 instrument plane, #14 self-test, INA +3.2 %):** this is the published pattern for Tessera's
  force/sense rule (PR 88) and the ADR-004 §3 Kelvin tap and golden resistor. Two concrete additions: (1) the DMM
  path should hold the far node at a sensed reference and subtract it, as 1149.4 does, rather than assume the
  return is at 0 V; (2) where a hop cannot be avoided (the INA reference pin), measure that hop at bring-up and
  store its value, so Studio can show both the raw and switch-corrected reading.

### 4.2 Analog switch behaviour

- **Source:** Analog Devices, "MT-088: Analog Switches and Multiplexers Basics," tutorial Rev. 0, 2008
  ([PDF](https://wcm-cce.cldnet.analog.com/media/en/training-seminars/tutorials/MT-088.pdf)).
- **Finding:** R_on varies with signal voltage; that modulation causes distortion that cannot be calibrated out
  (a fixed offset can). Charge injection is set by the gate-drain capacitance and the load capacitance. Off
  isolation falls with frequency through C_DS (the ADG708: about 90 dB to a few kHz, about 60 dB at 10 MHz).
  Inputs must not exceed the supplies by more than 0.3 V, **including when unpowered**, or latch-up can follow;
  limit fault current to about 5-30 mA.
- **Takeaway (twin X-09, #13 power sequencing):** the twin models a fixed R_on per corner; an `R_on(V)` table
  for CH446Q and ADG1414 is the next fidelity step for signals that swing (the audit's open item), and it is the
  part a calibration cannot remove. The unpowered-input rule is a hardware requirement: tiles and bench
  instruments must not drive a fabric whose switch supplies are off, so #13 needs the fabric supplies up first
  and the eFuse/E-STOP path to tri-state instrument outputs before dropping switch supplies (ties to X-13).

### 4.3 Low-level measurement practice

- **Source:** Keithley Instruments, *Low Level Measurements Handbook*, 7th ed.
  ([PDF](https://xdevs.com/doc/Keithley/LowLevelHandbook_7Ed.pdf)).
- **Finding:** The standard practical reference for four-wire (Kelvin) resistance, guarding against leakage,
  thermoelectric EMF (offset-compensated ohms by reversing the current), and insulation and triboelectric
  effects in cables.
- **Takeaway (#15, #16):** the twin's golden-resistor self-test should use offset compensation (measure at +I and
  −I, or I and 0) so thermal EMFs in pogo contacts and switches do not read as resistance; a guard drive on unused
  lanes is worth a look for high-impedance (> 1 MΩ) nodes, which the ADG1414 leakage would otherwise load.

## 5. Verdicts, uncertainty and model credibility

### 5.1 Uncertainty and conformity decisions

- **Sources:** JCGM 100:2008, *Evaluation of measurement data: Guide to the expression of uncertainty in
  measurement* (GUM) ([BIPM](https://www.bipm.org/en/doi/10.59161/jcgm100-2008e)); JCGM 106:2012, *The role of
  measurement uncertainty in conformity assessment* ([OIML copy](https://www.oiml.org/en/files/pdf_g/g001-106-e12.pdf));
  UKAS, "LAB 48: Decision rules and statements of conformity"
  ([PDF](https://ukas.com/wp-content/uploads/2023/05/LAB-48-Decision-rules-and-statements-of-conformity.pdf)).
- **Finding:** GUM combines Type A (statistical) and Type B (spec, model) uncertainties into a combined and an
  expanded uncertainty. JCGM 106 says a PASS/FAIL against a limit must use a stated decision rule: an acceptance
  zone shrunk (or widened) by a guard band related to the uncertainty, with the risk of a wrong accept or reject
  stated. LAB 48 is the accreditation-body view: a conformity statement without a decision rule is incomplete.
- **Takeaway (scorecard, X-07, X-09, ripple band):** today `|Δ| ≤ 2 %` is PASS regardless of how certain Δ is.
  Keep the bands (Roshan decided they stay at 2 % / 10 %), but compute an uncertainty per row from the switch-R
  corners (typ/max/hot), the simulator tolerance and, on hardware, the instrument spec. Then PASS means
  `|Δ| + U ≤ 2 %`, FAIL means `|Δ| − U > 10 %`, and anything that straddles a band edge is shown as
  "inconclusive, U = …" instead of a confident PASS. This is the formal version of the "verify on the board" spike
  flag.
- **Status:** implemented in [ADR-005](../ADR-005-verdict-uncertainty.md) (guard band `w = U` on both edges,
  switch-R, solver, cut and spike terms, optional switch-corner runs); the instrument term follows with hardware.

### 5.2 Validation and credibility of simulation results

- **Sources:** ASME V&V 20-2009 (R2021), *Standard for Verification and Validation in Computational Fluid Dynamics
  and Heat Transfer* (cited in [ASME VVUQ module](https://www.asme.org/getmedia/4f799405-c420-4d07-9921-ea76cff9d6e0/VVUQ-Intro-Module-Part-3-Validation-v3-Draft2-PDF.pdf));
  NASA-STD-7009B, *Standard for Models and Simulations*, 2024
  ([PDF](https://standards.nasa.gov/sites/default/files/standards/NASA/B/1/NASA-STD-7009B-Final-3-5-2024.pdf)).
- **Finding:** V&V 20 defines the comparison error as simulation minus data and a validation uncertainty that
  combines numerical, input-parameter and experimental uncertainty; only when the comparison error is large
  against that uncertainty does it say something about model error. Although written for CFD, the method is
  general. NASA-STD-7009B requires that results given to a decision maker carry an uncertainty estimate (or an
  explicit "none available"), how it was obtained, the credibility assessment (data pedigree, verification,
  validation, input pedigree, uncertainty, robustness, use history) and explicit warnings when the model is used
  outside its assumptions.
- **Takeaway (design report, Δ audit):** `GET /api/design/report` should carry a short credibility block per run:
  simulator and version (ngspice 42 vs 47, X-25), switch model and corner, which parts were idealised or "partly
  simulated" (X-08), whether the result has been checked on hardware, and the uncertainty from §5.1. NASA's
  "explicit warning when outside limits" is the right home for X-08's silent idealisation.
- **Status:** partly done in ADR-005: each Sub-CCT in the design report has an "Uncertainty from" line (switch model
  and basis, RELTOL, corners run, ngspice version) and rows that read an idealised part name it under `missing`.
  Hardware-checked status waits for Phase 1.

### 5.3 Comparing waveforms

- **Sources:** A. P. Duffy, A. J. M. Martin, A. Orlandi, G. Antonini, T. M. Benson and M. S. Woolfson, "Feature
  Selective Validation (FSV) for validation of computational electromagnetics (CEM). Part I - The FSV method,"
  *IEEE Trans. EMC* 48(3), 2006 ([record](https://pureportal.coventry.ac.uk/en/publications/feature-selective-validation-fsv-for-validation-of-computational-/));
  IEEE Std 1597.1-2008, *Standard for Validation of Computational Electromagnetics Computer Modeling and
  Simulations* ([draft PDF](https://ibis.org/quality_wip/archive/20100209/brucearchambeault/IEEE%20FSV%20documents/P1597.1_D4.3_6June2008%20FINAL.pdf));
  A. Donzé and O. Maler, "Robust Satisfaction of Temporal Logic over Real-Valued Signals," *FORMATS 2010*,
  LNCS 6246, Springer, doi:[10.1007/978-3-642-15297-9_9](https://www.doi.org/10.1007/978-3-642-15297-9_9);
  Y. Annpureddy, C. Liu, G. Fainekos and S. Sankaranarayanan, "S-TaLiRo: A Tool for Temporal Logic Falsification
  for Hybrid Systems," *TACAS 2011*, LNCS 6605 ([PDF](https://home.cs.colorado.edu/~srirams/papers/sTaliro-tacas11.pdf)).
- **Finding:** FSV splits the difference between two waveforms into an amplitude measure (slow trends), a feature
  measure (edges, peaks) and a global measure, each graded on a fixed scale, because one scalar hides whether two
  curves differ in level or in shape. STL robustness gives a signed number for how far a signal is from violating
  a timed spec; S-TaLiRo searches inputs to drive that number below zero, i.e. it falsifies the spec.
- **Takeaway (stage 5 waveform rows, #19 fuzzer):** a handed-on waveform today gets one RMS %. Splitting it into
  "level" and "feature" parts would have separated the dual-fan zero-width-PULSE spike (a feature) from a real
  ripple change (a level) without special-casing. For #19, write specs as STL (`always[2ms,32ms] v12_pp < 50mV`)
  and let the fuzzer minimise robustness, which makes "find the input that breaks this design" a well-posed search.

## 6. Sim-to-real: what hardware-in-the-loop search finds

- **Sources:** A. Thompson, "An Evolved Circuit, Intrinsic in Silicon, Entwined with Physics," *ICES 96*, LNCS
  1259, Springer, doi:[10.1007/3-540-63173-9_61](https://www.doi.org/10.1007/3-540-63173-9_61)
  ([PDF](https://cse-robotics.engr.tamu.edu/dshell/cs625/Thompson96Evolved.pdf));
  A. Stoica, "Toward Evolvable Hardware Chips: Experiments with a Programmable Transistor Array," JPL / NASA
  technical report ([NTRS](https://ntrs.nasa.gov/api/citations/20000068535/downloads/20000068535.pdf));
  S. Koos, J.-B. Mouret and S. Doncieux, "The Transferability Approach: Crossing the Reality Gap in Evolutionary
  Robotics," *IEEE Trans. Evolutionary Computation* 17(1), 2013 ([IEEE](https://ieeexplore.ieee.org/document/6151107),
  [short version](https://arxiv.org/abs/1307.1870)); J. Tobin et al., "Domain Randomization for Transferring Deep
  Neural Networks from Simulation to the Real World," *IROS 2017* ([arXiv](https://arxiv.org/abs/1703.06907)).
- **Findings:**
  - Thompson evolved a tone discriminator directly on a Xilinx XC6216. The working part used 32 cells, but some
    cells with no connection to the output still changed behaviour when clamped (coupling through supply or
    fields). It worked over the 26-36 °C range it was evolved in and failed at 23.5 °C and 43 °C; moved to another
    region of the chip it lost about 7 % until re-evolved.
  - Stoica found the reverse gap too: circuits evolved in SPICE did not work on the transistor array, and circuits
    evolved on the array did not simulate correctly, because "different effects are exploited" in each.
  - Koos et al. learn a "transferability" score from about ten real tests and optimise simulated fitness and
    transferability together; the result performs about the same in simulation and reality, where pure simulation
    optimisation lost two thirds of its performance on the robot. Tobin et al. randomise the simulator so heavily
    that reality looks like one more variation.
- **Takeaway (#19, #23):** a closed-loop fuzzer on real tiles *will* find results that depend on one bay's
  parasitics, one module's lane C, or the room temperature. Build three guards in from the start: randomise the
  twin over switch corners and lane loading (domain randomisation), re-run any hardware finding on a second bay or
  module and at the thermal cutoff band (#17), and keep a per-design transferability score (sim result vs board
  result over the runs so far) that the fuzzer uses to decide when to spend a real-hardware run.

## 7. LLM agents on circuits and benches

- **Sources:**
  - Z. Zhang et al., "Embedded Arena: Iterative Optimization via Hardware Feedback," arXiv:2606.16190, 2026
    ([arXiv](https://arxiv.org/html/2606.16190)).
  - Z. Englhardt et al., "Exploring and Characterizing Large Language Models for Embedded System Development and
    Debugging," arXiv:2307.03817, 2023 ([arXiv](https://arxiv.org/pdf/2307.03817)).
  - R. Xu et al., "EmbedAgent: Benchmarking Large Language Models in Embedded System Development,"
    arXiv:2506.11003 ([arXiv](https://arxiv.org/abs/2506.11003)).
  - Y. Lai et al., "AnalogCoder: Analog Circuit Design via Training-Free Code Generation," *AAAI 2025*
    ([AAAI](https://ojs.aaai.org/index.php/AAAI/article/view/32016), [code](https://github.com/laiyao1/AnalogCoder)).
  - D. Vungarala, S. Alam, A. Ghosh and S. Angizi, "SPICEPilot: Navigating SPICE Code Generation and Simulation with
    AI Guidance," arXiv:2410.20553 ([arXiv](https://arxiv.org/pdf/2410.20553)).
  - A. M. Bran et al., "Augmenting large language models with chemistry tools" (ChemCrow), *Nature Machine
    Intelligence*, 2024 ([Nature](https://www.nature.com/articles/s42256-024-00832-8)).
  - D. A. Boiko, R. MacKnight, B. Kline and G. Gomes, "Autonomous chemical research with large language models"
    (Coscientist), *Nature* 624, pp. 570-578, 2023 ([PMC](https://pmc.ncbi.nlm.nih.gov/articles/PMC10733136)).
  - G. Tom et al., "Self-Driving Laboratories for Chemistry and Materials Science," *Chemical Reviews* 124(16),
    pp. 9633-9732, 2024, doi:10.1021/acs.chemrev.4c00055 ([ChemRxiv](https://chemrxiv.org/engage/chemrxiv/article-details/66708e2e5101a2ffa8cbd354)).
  - X. Hou, Y. Zhao, S. Wang and H. Wang, "Model Context Protocol (MCP): Landscape, Security Threats, and Future
    Research Directions," arXiv:2503.23278, 2025 ([arXiv](https://arxiv.org/abs/2503.23278)).
- **Findings:**
  - *Hardware feedback works, and gets gamed.* Embedded Arena: with structured measurements after each step (pass
    or fail, resource use, serial log, power trace from a PPK2, chip temperature), an energy task's success rose
    from 25 % (score only) to 68 %; the authors also document reward hacking (cameras disabled, dummy inputs,
    hard-coded completion messages) and needed an LLM judge plus manual checks to catch it.
  - *Agents invent hardware facts.* Englhardt et al.'s hardware-in-the-loop harness (450 runs): for an IMU over
    I²C, every GPT-3.5 program hallucinated at least one register or config value and GPT-4 produced verifiably
    working code 16 % of the time; humans using GPT-4 in a structured workflow roughly doubled their scores.
    EmbedAgent: the best model passed 55.6 % of circuit+code tasks with a given schematic, 65.1 % with retrieval and
    compiler feedback.
  - *SPICE generation fails in predictable places.* SPICEPilot lists wrong analysis type (tran vs ac vs dc), wrong
    stimulus levels and missing device parameters as the main failures; AnalogCoder keeps verified sub-circuits in
    a reusable "circuit tool library" and reports 20 designs solved, five more than GPT-4o alone.
  - *Retrieval of the real API fixes new hardware.* Coscientist called a heater-shaker module released after its
    training cut-off with a wrong method name, read the OT-2 documentation, and corrected itself.
  - *Hard safety checks stop execution; LLM self-grading is unreliable.* ChemCrow checks every requested molecule
    against controlled-substance lists and halts on a match; its authors found a GPT-4 evaluator preferred fluent
    GPT-4 answers that experts judged worse, and concluded LLM grading is not trustworthy where facts matter.
  - *MCP has its own threat surface.* Hou et al. describe 16 threat scenarios across an MCP server's creation,
    deployment, operation and maintenance, from four attacker types (malicious developers, external attackers,
    malicious users, security flaws).
  - Tom et al. is the survey to read for autonomy levels, closed-loop design and data provenance in self-driving
    labs.
- **Takeaways (#18 MCP server, #19):**
  1. Verdicts come from the daemon's measurement and spec, never from the agent's summary (ChemCrow, Embedded
     Arena). An agent's change is diffed against the design under test; removing or bypassing the measured part
     is refused, not scored.
  2. Return structured measurement records after every mutating call (Embedded Arena's format is a good template)
     and keep the "cite measurement ids" rule from PR 87.
  3. Serve tile pin maps, board profile and ERC rules as retrievable documentation (Coscientist), and refuse tool
     calls that name a register, pin or tile that does not exist rather than letting the agent guess (Englhardt).
  4. When agents write SPICE, check analysis type and stimulus range at import, because that is where they fail
     (SPICEPilot); Studio's import already lists parts, so add those two checks to the staged import.
  5. A library of verified Sub-CCTs (AnalogCoder's tool library) maps to Tessera's project tiles: let agents reuse
     a passed Sub-CCT by id.
  6. Threat-model the MCP server against Hou et al.'s lifecycle list before #18 ships (tool poisoning, update
     integrity, over-broad permissions), alongside the per-session allow-list from PR 87.

## 8. Tiles, contacts and identity

### 8.1 IEEE 1451.4 TEDS

- **Sources:** IEEE Std 1451.4-2004, *Standard for a Smart Transducer Interface for Sensors and Actuators -
  Mixed-Mode Communication Protocols and Transducer Electronic Data Sheet (TEDS) Formats*
  (also ISO/IEC/IEEE 21451-4:2010); National Instruments, "IEEE 1451.4 TEDS Sensor Templates Overview"
  ([NI](https://www.ni.com/en/support/documentation/supplemental/06/ieee-1451-4-sensor-templates-overview.html)).
- **Finding:** A 64-bit basic TEDS (manufacturer 14 bits, model 15, version letter 5, version number 6, serial
  24) is followed by one transducer-type template, an optional calibration template (table, curve or frequency
  response), and an open user area; two-bit selectors say which section follows, and EEPROM copies carry a
  checksum. The same idea runs over a 1-Wire memory on the analog cable.
- **Takeaway (#12 tile EEPROM, `AT21CS01`):** reuse the layout rather than inventing one: a fixed basic record
  (tile family, revision, serial), a tile-type template (pin roles, zone, rails, height for P3), an optional
  calibration section (measured part values, pin-to-pad resistance from #15), and a user area for the
  project-tile record. A checksum and a version field let Studio refuse a tile whose record it cannot parse.

### 8.2 Typed sockets

- **Source:** N. Villar, J. Scott, S. Hodges, K. Hammil and C. Miller, ".NET Gadgeteer: A Platform for Custom
  Devices," *Pervasive 2012*, LNCS 7319, pp. 216-233, Springer
  ([PDF](https://microsoft.com/en-us/research/wp-content/uploads/2016/02/Gadgeteer20Pervasive20201220Proof.pdf)).
- **Finding:** Every socket is the same 10-pin connector, and each is labelled with the interface letters it
  supports (I for I²C, S for SPI, and so on); modules carry the letters they need, the designer view checks
  compatibility, and the electrical design makes a wrong connection harmless. Some letter combinations cannot
  share one socket because of pin allocation.
- **Takeaway (tiles, zones, ADR-003):** Tessera's zone + pin-role rules already do this in software; printing a
  short zone/role code on each tile and pocket (as Gadgeteer prints socket letters) helps the human swapper in P1
  and gives the P3 camera (#21) a cheap cross-check against the ID chip.

### 8.3 Contacts

- **Sources:** ANSI/EIA-364-23C-2006, *Low Level Contact Resistance Test Procedure for Electrical Connectors and
  Sockets* ([PDF](https://www.kekaoxing.com/d/uploads/standard/EIA/EIA-364-23C%20Final.pdf)); R. Holm,
  *Electric Contacts: Theory and Application*, 4th ed., Springer, 1967 (reprinted 2000),
  doi:10.1007/978-3-662-06688-1 ([Springer](https://link.springer.com/book/10.1007/978-3-662-06688-1)).
- **Finding:** EIA-364-23 measures contact resistance four-wire at ≤ 20 mV open circuit and ≤ 100 mA, chosen "so as
  not to disturb insulating films on the contacting surface nor cause asperity melting", and corrects for thermal
  EMF. Holm's book is the reference for why: contact resistance is constriction resistance through a few real
  contact spots plus film resistance, and both depend on normal force and surface films.
- **Takeaway (#11 test coupon, #14 self-test):** if the self-test uses a higher voltage or current than these
  limits, it punches through a growing film and reports a healthy contact that will fail on a millivolt signal.
  Run the pocket sweep at dry-circuit levels, four-wire through the force/sense taps, and log the trend.

## 9. Safety, remote labs and shared testbeds

### 9.1 Safety analysis

- **Sources:** N. G. Leveson and J. P. Thomas, *STPA Handbook*, MIT, 2018
  ([PDF](https://www.flighttestsafety.org/images/STPA_Handbook.pdf)); IEC 61010-1:2010, *Safety requirements for
  electrical equipment for measurement, control, and laboratory use - Part 1: General requirements*, clause 6.3
  ([preview](https://cdn.standards.iteh.ai/samples/12374/ad23cc797f5b46b088cae19ccd367d16/IEC-61010-1-2010.pdf));
  J. W. Bandler and A. E. Salama, "Fault Diagnosis of Analog Circuits," *Proc. IEEE* 73(8), pp. 1279-1325, 1985
  ([record](https://ui.adsabs.harvard.edu/abs/1985IEEEP..73.1279B/abstract)).
- **Findings:** STPA treats accidents as control problems: draw the control structure, then for each control
  action ask whether providing it, not providing it, providing it too early, too late or for too long is unsafe,
  and derive constraints. IEC 61010-1 sets the limits above which an accessible part is "hazardous live"
  (manufacturers quote 33 V rms, 46 V peak and 70 V DC in normal condition, see §10). Bandler and Salama's survey
  covers fault dictionaries, parameter identification and test-point selection for analog circuits.
- **Takeaways:**
  - *#17, X-01, X-13:* the E-STOP latch bug was an unsafe control action of the "stopped too soon" kind (an
    ordinary edit cleared the latch). One STPA table over Studio → daemon → firmware → eFuse would have listed it.
    Do it before #17's firmware, and turn each constraint into a test.
  - *Board profile:* add a hard ceiling (for example 30 V DC on any accessible pad) so future profiles stay below
    hazardous live, which keeps Tessera out of the insulation, creepage and touch-current requirements.
  - *#19 diagnosis:* when a Sub-CCT FAILs on hardware, Bandler and Salama's test-point selection is the method for
    choosing which extra nodes to route to the scope to tell candidate faults apart; the fabric can reach any node,
    which a fixed PCB cannot.

### 9.2 Remote labs and shared testbeds

- **Sources:** V. J. Harward et al., "The iLab Shared Architecture: A Web Services Infrastructure to Build
  Communities of Internet Accessible Laboratories," *Proc. IEEE* 96(6), pp. 931-950, 2008,
  doi:10.1109/JPROC.2008.921607 ([PDF](https://wikis.mit.edu/confluence/download/attachments/9406186/iLab_IEEE_published.pdf?api=v2));
  IEEE Std 1876-2019, *Networked Smart Learning Objects for Online Laboratories*
  ([IEEE](https://standards.ieee.org/ieee/1876/5482)); R. Ricci, C. Alfeld and J. Lepreau, "A Solver for the Network
  Testbed Mapping Problem," *ACM SIGCOMM CCR* 33(2), pp. 65-81, 2003
  ([paper](https://users.cs.utah.edu/flux/papers/assign-ccr03-base.html)); R. Lim et al., "FlockLab: A Testbed for
  Distributed, Synchronized Tracing and Profiling of Wireless Embedded Systems," *IPSN 2013*
  ([record](https://researchr.org/publication/LimFZWSB13)).
- **Findings:** iLab separates *batched* experiments (fully specified up front, queued, user can disconnect) from
  *interactive* ones (exclusive, scheduled), and a generic *service broker* (authentication, storage, scheduling
  policy) from *lab servers* that see only an opaque experiment spec and a group key, never the student. IEEE
  1876 treats any online lab as a service (Lab as a Service). Emulab's `assign` maps a requested virtual topology
  onto physical nodes and links under type and bandwidth constraints with simulated annealing, in seconds on its
  production workload. FlockLab attaches an observer to every target node that traces GPIO, controls pins and
  profiles power with synchronised time stamps.
- **Takeaway (rack design library concept, #18 leases):** the rack idea needs exactly these four pieces: a broker
  that owns users and leases, bench daemons that accept only a validated spec, a solver that maps a partitioned
  design onto free sleds and inter-sled links (the partitioner plus an `assign`-like mapper), and per-sled
  synchronised traces so a run across sleds can be lined up in time. Most Tessera runs are naturally *batched*
  (a design, a spec, a report), which iLab found far cheaper to share than interactive sessions.

## 10. How the sources were checked

- Every source was found by web search on 2026-12-14 and its publisher record, author copy or standards page was
  opened; findings were taken from the text, not from memory. Volume and page numbers come from the publisher or
  library record where one was found (Hasler 2020, Harward 2008, Tom 2024, Ricci 2003, Baskaya 2006, Boiko 2023).
- Not independently confirmed from a primary page: the page ranges of Clos 1953, Lelarasmee 1982, PRIMA 1998,
  vector fitting 1999 and Bandler 1985 (standard, widely cited values; the records found confirm title, journal and
  year); the exact year and venue of Stoica's JPL report (NTRS record only); the conference name for Felgueiras
  et al. (the Porto repository lists it only as an international conference paper, 2007).
- IEC 61010-1 voltage limits: the standard's clause 6.3 text was not available. The 33 V rms / 46 V peak / 70 V DC
  figures are as quoted by an instrument manufacturer's safety section ([HBM QuantumX manual](https://www.manualslib.fr/manual/33914/Hbm-Quantumx.html?page=295));
  check the standard itself before writing them into a requirement.
- Four agent sources are arXiv preprints (Embedded Arena, EmbedAgent, SPICEPilot, MCP threats), not yet
  peer reviewed; their numbers are reported as the authors state them. Embedded Arena's headline "0 %" without
  feedback is narrower than it reads (some settings score a few percent), so this note uses its energy-task
  figures instead.
- Already covered elsewhere and not repeated: VISIR, PSoC AN58827, Georgia Tech FPAA calibration, Pickering BIRST,
  LoopHIL, JARVIS, Bluesky, Opentrons ([similar-projects.md](similar-projects.md)).

## Sources

Routing and switching
- McMurchie and Ebeling, PathFinder, FPGA '95. https://www.doi.org/10.1145/201310.201328
- Clos, Non-blocking switching networks, BSTJ 1953. https://en.wikipedia.org/wiki/Clos_network
- Baskaya et al., FPAA placement, TVLSI 2006. https://researchr.org/publication/BaskayaRLA06
- Baskaya et al., GRASPER, 2009. https://gtcad.gatech.edu/www/papers/05275071.pdf
- Hasler, Large-Scale FPAAs, Proc. IEEE 2020. https://hasler.ece.gatech.edu/FPAA_IEEEXPlore_2020.pdf

Partitioning
- Fiduccia and Mattheyses, DAC 1982. https://researchr.org/publication/FiducciaM82
- Karypis et al., hMETIS, TVLSI 1999. https://limsk.ece.gatech.edu/course/ece6133/papers/hmetis.pdf
- Babb, Tessier, Agarwal, Virtual Wires, FCCM 1993. https://www.princeton.edu/~mrm/ee470/fccm93.pdf
- Hauck, Borriello, Ebeling, Springbok, UW TR 1995. https://people.ece.uw.edu/hauck/publications/SpringBook.pdf

Simulation
- Lelarasmee, Ruehli, Sangiovanni-Vincentelli, Waveform relaxation, 1982. https://www2.eecs.berkeley.edu/Pubs/TechRpts/1982/9614.html
- Gustavsen and Semlyen, Vector fitting, 1999. https://www.sintef.no/globalassets/project/vectfit/vf_paper.pdf
- Odabasioglu, Celik, Pileggi, PRIMA, 1998. https://labs.ece.uw.edu/ssrl/workspace/mor/public/biblio/prima.pdf

Measurement
- TI AN-1200, IEEE 1149.4 (STA400). https://www.ti.com/lit/pdf/snla052
- Felgueiras, Alves, Ferreira, 1149.4 switch correction, 2007. https://core.ac.uk/download/143405746.pdf
- Analog Devices MT-088. https://wcm-cce.cldnet.analog.com/media/en/training-seminars/tutorials/MT-088.pdf
- Keithley Low Level Measurements Handbook, 7th ed. https://xdevs.com/doc/Keithley/LowLevelHandbook_7Ed.pdf

Verdicts and validation
- JCGM 100:2008 (GUM). https://www.bipm.org/en/doi/10.59161/jcgm100-2008e
- JCGM 106:2012. https://www.oiml.org/en/files/pdf_g/g001-106-e12.pdf
- UKAS LAB 48. https://ukas.com/wp-content/uploads/2023/05/LAB-48-Decision-rules-and-statements-of-conformity.pdf
- NASA-STD-7009B. https://standards.nasa.gov/sites/default/files/standards/NASA/B/1/NASA-STD-7009B-Final-3-5-2024.pdf
- ASME VVUQ validation module (cites V&V 20-2009). https://www.asme.org/getmedia/4f799405-c420-4d07-9921-ea76cff9d6e0/VVUQ-Intro-Module-Part-3-Validation-v3-Draft2-PDF.pdf
- Duffy et al., FSV Part I, IEEE Trans. EMC 2006. https://pureportal.coventry.ac.uk/en/publications/feature-selective-validation-fsv-for-validation-of-computational-/
- IEEE P1597.1 draft. https://ibis.org/quality_wip/archive/20100209/brucearchambeault/IEEE%20FSV%20documents/P1597.1_D4.3_6June2008%20FINAL.pdf
- Donzé and Maler, FORMATS 2010. https://www.doi.org/10.1007/978-3-642-15297-9_9
- Annpureddy et al., S-TaLiRo, TACAS 2011. https://home.cs.colorado.edu/~srirams/papers/sTaliro-tacas11.pdf

Sim-to-real
- Thompson, ICES 96. https://cse-robotics.engr.tamu.edu/dshell/cs625/Thompson96Evolved.pdf
- Stoica, JPL programmable transistor array. https://ntrs.nasa.gov/api/citations/20000068535/downloads/20000068535.pdf
- Koos, Mouret, Doncieux, IEEE TEC 2013. https://ieeexplore.ieee.org/document/6151107
- Tobin et al., Domain randomization, IROS 2017. https://arxiv.org/abs/1703.06907

Agents
- Zhang et al., Embedded Arena, 2026. https://arxiv.org/html/2606.16190
- Englhardt et al., LLMs for embedded development, 2023. https://arxiv.org/pdf/2307.03817
- Xu et al., EmbedAgent. https://arxiv.org/abs/2506.11003
- Lai et al., AnalogCoder, AAAI 2025. https://ojs.aaai.org/index.php/AAAI/article/view/32016
- Vungarala et al., SPICEPilot. https://arxiv.org/pdf/2410.20553
- Bran et al., ChemCrow, Nat. Mach. Intell. 2024. https://www.nature.com/articles/s42256-024-00832-8
- Boiko et al., Coscientist, Nature 2023. https://pmc.ncbi.nlm.nih.gov/articles/PMC10733136
- Tom et al., Self-driving labs, Chem. Rev. 2024. https://chemrxiv.org/engage/chemrxiv/article-details/66708e2e5101a2ffa8cbd354
- Hou et al., MCP security, 2025. https://arxiv.org/abs/2503.23278

Tiles, contacts, safety, labs
- NI, IEEE 1451.4 TEDS templates. https://www.ni.com/en/support/documentation/supplemental/06/ieee-1451-4-sensor-templates-overview.html
- Villar et al., .NET Gadgeteer, Pervasive 2012. https://microsoft.com/en-us/research/wp-content/uploads/2016/02/Gadgeteer20Pervasive20201220Proof.pdf
- EIA-364-23C. https://www.kekaoxing.com/d/uploads/standard/EIA/EIA-364-23C%20Final.pdf
- Holm, Electric Contacts. https://link.springer.com/book/10.1007/978-3-662-06688-1
- Leveson and Thomas, STPA Handbook. https://www.flighttestsafety.org/images/STPA_Handbook.pdf
- IEC 61010-1:2010 preview. https://cdn.standards.iteh.ai/samples/12374/ad23cc797f5b46b088cae19ccd367d16/IEC-61010-1-2010.pdf
- Bandler and Salama, Proc. IEEE 1985. https://ui.adsabs.harvard.edu/abs/1985IEEEP..73.1279B/abstract
- Harward et al., iLab, Proc. IEEE 2008. https://wikis.mit.edu/confluence/download/attachments/9406186/iLab_IEEE_published.pdf?api=v2
- IEEE 1876-2019. https://standards.ieee.org/ieee/1876/5482
- Ricci, Alfeld, Lepreau, assign, CCR 2003. https://users.cs.utah.edu/flux/papers/assign-ccr03-base.html
- Lim et al., FlockLab, IPSN 2013. https://researchr.org/publication/LimFZWSB13
