# Audit 2026-12: Safety, interlocks and readiness for hardware and AI agents

*Lens: one of seven parallel audits of Tessera Studio. Read-only: no product code was changed.*
*Baseline: `main` at 4f945d4 (after PR 90). Date: 2026-12-12.*

## 1. Summary

Tessera's **pre-energize gate is strong for a project at this stage**: 45+ blocking ERC rules, an OCP estimate,
a power-up inrush model, a project-tile ID check, and a rule that every board edit is refused while rails are
live. Undo respects the same interlocks. Few hobby or research benches (Jumperless, VISIR, Toastboard) block
this much before power is applied.

What is missing is everything that happens **after** the gate and **outside the happy path**. Today the
"safety system" is one Python process holding a boolean (`power_enabled`) and a flag (`_estop_latched`) that
several ordinary actions can clear. There is no explicit power state machine, no runtime fault state, no
watchdog or dead-man, no persisted audit trail, and the E-STOP is an HTTP request that queues behind the same
lock as normal edits. None of that matters in simulation, but every one of these becomes a real hazard the day
`HybridBackend` drives a relay.

Industry practice (IEC 61010-1 single-fault thinking, IEC 61508 hazard analysis and safe states,
ISO 13850 / IEC 60204-1 emergency-stop rules) says the software in the PC must be treated as **not trusted for
safety**: the board's MCU and hard-wired circuits must reach a safe state on their own, and the PC software is a
convenience and an extra layer. The roadmap already says this for Phase 2.2, but Phase 1.4 firmware is where it
has to be designed in, so it should move earlier.

For agents (Phase 2.3 MCP), the design notes from PRs 82 and 87 (read-only vs mutating tools, instrument lease,
attempt ledger, twin rehearsal) are the right ideas, but **none of the plumbing exists yet**: there is no caller
identity, no per-session allow-list, no dry-run endpoint, no config hash binding "what was checked" to "what is
energized", and the session token is off by default. Any local process can `POST /api/energize`.

**Bottom line:** Studio is ready to keep developing against the twin. It is **not** ready to drive Rev-1
hardware until SAFE-01 to SAFE-06 are fixed and the firmware watchdog/safe-state contract (SAFE-07, SAFE-08) is
written into #14. It is not ready for an autonomous agent on hardware until the Phase 2 items in §6 land.

## 2. Maturity by sub-area (1 = absent, 3 = works in the twin, 5 = industry practice)

| Sub-area | Score | Why |
|---|---|---|
| Pre-energize ERC / OCP / inrush gate | **4** | Broad, blocking, deterministic, well tested, explains itself (PR 86). Trusts user-declared net currents/voltages; no independent (diverse) re-check yet. |
| Edit interlocks while energized | **3** | `_require_de_energized` on every bench mutator; undo honours it. But preset load and board reset silently de-energize instead of refusing (SAFE-03). |
| E-STOP and latch | **2** | Latches, blocks energize, global Shift+Esc in the UI. Latch is cleared by four non-reset actions (SAFE-01), shares a lock with edits (SAFE-02), lives only in the Studio layer (SAFE-05), one-click reset (SAFE-11). |
| Power state machine and runtime faults | **2** | A bool plus flags spread over two layers; no FAULT state, no sequencing, supply trip is not latched (SAFE-04). |
| Fail-safe on crash / disconnect | **1** | No shutdown hook, no heartbeat, no dead-man; UI shows the last state as if live when the link drops (SAFE-07, SAFE-09). |
| Undo / interlock interaction | **4** | Undo replays the edit's own interlock; power, E-STOP and sims are not undoable (correct). One gap: undo is allowed while E-STOP is latched, which is fine, but nothing records that edits happened during a latch (SAFE-14). |
| Hardware backend contract (`BenchBackend`) | **2** | Good pluggable seam. Missing: commanded-vs-measured state, readback, timeouts, fault events, capability/self-test calls (SAFE-08). Telemetry is `v_meas = v_set`. |
| Instrument control patterns (SCPI / IVI / OpenHTF) | **1-2** | Instruments are sim functions. No error queue, `*RST`-style safe defaults, simulate/range-check mode, or test-record model yet (SAFE-16, SAFE-17). |
| Agent interface readiness | **1** | Design notes only. No identity, allow-list, dry-run, attempt ledger, rate limit (SAFE-12, SAFE-13, SAFE-15). |
| Audit trail | **2** | Good structured events, but 250 in memory, no actor, lost on restart (SAFE-10). |
| Daemon access control | **3** | Host/Origin/Fetch-Metadata guard is solid against browsers. Token optional and never set by either launcher (SAFE-12). |
| Safety verification | **3** | Many tests touch energize/E-STOP (about 65 backend, 40 twin and 110 web test lines mention them), but none for the latch-bypass paths, concurrency, or crash recovery; no fault-injection harness. |

## 3. Method

1. Read the safety path end to end: `studio/backend/simulated.py` (energize, E-STOP, presets, design load, sims),
   `studio/backend/app.py`, `ws_hub.py`, `security.py`, `schemas.py`, `virtual-bench/virtual_bench/bench_api.py`,
   `erc.py`, `fuzzer.py`, the web shell (`App.tsx`, `StudioHeader.tsx`, `useGlobalEstop.ts`, `api/client.ts`),
   the launchers (`studio/launch.py`, `studio/desktop`), ADR-001/004, ROADMAP P1/P2, and the research notes
   `docs/research/jumperless-lessons.md` and `similar-projects.md`.
2. Ran a probe script against `SimulatedBackend` (no code changes) to confirm behaviour:

   | Probe | Result |
   |---|---|
   | E-STOP, then `load_preset` | latch **cleared** (`estop_latched` True -> False) |
   | Energized, then `load_preset` | accepted, bench silently de-energized (no interlock refusal) |
   | Energized, then `reset_board` | accepted, de-energized, latch cleared |
   | E-STOP while a fresh route / energize is running | waits for the lock: 3 ms / 7 ms on the dual-fan board today; bounded only by how long the other holder runs |
   | Undo while E-STOP latched | allowed, latch stays set (intended) |
   | Undo of a board edit while energized | refused (correct) |

3. Compared against the references in §7 and built a lightweight FMEA (§5).

## 4. Findings

Severity: **Critical** = would let hardware be powered or stay powered in an unsafe state once P1 hardware is
attached. **High** = defeats a safety function or blocks P1/P2 readiness. **Medium** = weakens defence in depth.
**Low** = hygiene. Effort: S < 1 day, M 1-3 days, L > 3 days.

| ID | Sev | Finding | Evidence | Reference | Fix | Effort |
|---|---|---|---|---|---|---|
| SAFE-01 | Critical | **E-STOP latch is cleared by ordinary actions**, not only by the explicit reset. Loading a preset, resetting the board, placing a design and loading a Sub-CCT all set `_estop_latched = False`. A user (or agent) can "clear" an E-STOP without ever acknowledging it. | `simulated.py` `_apply_preset_sync` (~L669), `reset_board` (~L1195), `place_design` (~L1667), `load_subcct` (~L1799); probe in §3 | ISO 13850 / IEC 60204-1: an E-stop stays latched until reset by a deliberate manual action at the reset device; resetting must not by itself restart | Only `clear_estop` may clear the latch. Board edits stay allowed while latched (matches current UX) but never touch the latch. Add a test per path. | S |
| SAFE-02 | High | **E-STOP queues behind `_state_lock` and the event loop.** The comment says it "interrupts immediately", but it waits for any holder of `_state_lock`; several holders do synchronous CPU work on the event loop (routing in `route_all`, `bench.energize` incl. power-up model, `apply_placement`), and every holder awaits WebSocket broadcasts while holding the lock. A slow or stuck WS client therefore also delays E-STOP. | `simulated.py` `estop` (~L1158), `route_all` (~L939), `_log_and_broadcast_event` (~L444) awaits `ws_hub.broadcast`, which sends to each client in turn | IEC 61508 safe-state reaction time must be bounded and known; E-stop must override all other functions (IEC 60204-1) | Give E-STOP its own path: set a kill flag and call the backend's `kill_power()` **before** taking any lock; never await I/O under `_state_lock` (queue broadcasts); move routing/placement into `to_thread`. On hardware the real answer is SAFE-07 (the MCU does it). Add a test asserting E-STOP latency while another op holds the lock. | M |
| SAFE-03 | High | **Inconsistent interlock policy for destructive edits while energized.** `set_board_profile`, `place_design`, `load_subcct` refuse while energized (409), but `load_preset` and `reset_board` silently de-energize and continue. On hardware, a preset load would drop power mid-measurement with no confirmation and then rewire the fabric. | `simulated.py` `_apply_preset_sync` (~L663), `reset_board` (~L1190) | "Mandatory rail-off before relay/crosspoint/tile changes" (ROADMAP 2.2) should be one rule, applied the same way | Make both refuse with `InterlockError` like the others; the UI already offers "De-energize and retry" (PR 86). | S |
| SAFE-04 | High | **No explicit power state machine and no FAULT state.** State is `bench.power_enabled` (twin) + `_estop_latched` (Studio) + `_sim_lock` + `last_power_up`; a supply/eFuse trip during power-up returns `energized: False` but is not latched, so the next click retries. There is no state for a runtime fault (eFuse trip, over-temp, contention) or for "link lost". | `bench_api.py` `energize` (~L537), `simulated.py` energize (~L1052) | IEC 61508 requires defined safe states and transitions; SCPI PSUs latch protection trips until `OUTP:PROT:CLE`; Bluesky-style run states (similar-projects §7.2) | Define one enum in the twin, e.g. `SAFE_OFF -> ARMED(config_hash) -> ENERGIZING -> LIVE -> {FAULT_LATCHED, ESTOP_LATCHED} -> SAFE_OFF`, with a transition table and a single owner. Supply trips go to `FAULT_LATCHED` with an explicit ack. Expose it in the snapshot. | M |
| SAFE-05 | High | **The latch lives in the wrong layer.** `VirtualBench.estop()` just sets `power_enabled=False`; only `SimulatedBackend` latches. Any client of the twin (fuzzer, `run_agent_session_demo`, scripts, a future MCP server that wraps `VirtualBench` directly) has no latch at all. | `bench_api.py` `estop` (~L525) vs `simulated.py` `_estop_latched` | Single source of truth for safety state (IEC 61508 "safety function" ownership) | Move latch + state machine (SAFE-04) into the twin / backend contract, so Studio, MCP and scripts share it; on hardware it mirrors the MCU's latch. | M |
| SAFE-06 | High | **Time-of-check / time-of-use: energize is not bound to what was checked.** The operator sees ERC on one config; another client (second tab, script, agent) can change rails between that view and `POST /api/energize`. Energize re-runs ERC (good), but nothing ties the energize request to the configuration the human approved. | `app.py` `/api/energize` takes no body; no state version in snapshot | Two-person / confirm-what-you-see patterns; optimistic concurrency (ETag/If-Match) | Add a monotonically increasing `config_rev` (or hash of tiles+rails+nets+routes) to the snapshot; `energize` requires `expected_rev` and refuses on mismatch. Same field becomes the twin-rehearsal plan hash for agents (#18/#19). | S |
| SAFE-07 | Critical (for P1) | **No fail-safe on daemon crash, hang or disconnect.** No FastAPI lifespan/shutdown hook de-energizes; no heartbeat between daemon and bench; no dead-man for the operator or an agent session. In sim this is harmless; on hardware, killing the Python process leaves relays and eFuses in their last state. | `app.py` (no lifespan handler), `ws_events` only echoes pings; launcher/Tauri kill the child on exit | IEC 61508: loss of the controlling channel must lead to the safe state; IEC 61010-1 single-fault condition; watchdog timers are standard in PLC/ATE practice | Specify in #14 firmware: RP2040 drops all rails and tri-states the fabric if no host heartbeat for N ms (e.g. 250 ms), on USB disconnect, on brown-out and on its own watchdog reset; power-up default = all off. Daemon: heartbeat task, lifespan shutdown calls `kill_power()`. Optional operator dead-man for unattended runs. | M (sw) + firmware |
| SAFE-08 | High | **`BenchBackend` contract has no hardware-facing safety surface.** No `self_test()`, no `kill_power()` distinct from `estop`, no commanded-vs-measured readback, no timeouts, no fault event stream, no capability/limits query. Telemetry is simulated as `v_meas = v_set`, so nothing in Studio has ever handled a rail that disagrees with its setpoint. | `base.py`, `bench_api.py` `_compute_simulated_telemetry` (~L420) | IVI drivers: range checking, state caching, simulate mode, error query; SCPI status/error model | Before `HybridBackend`: extend the ABC with `self_test`, `kill_power`, `readback()`, `faults()` and a limits/capabilities call; make `SimulatedBackend` able to inject faults (eFuse trip, stuck switch, rail droop) so the UI and state machine are exercised now. | M |
| SAFE-09 | Medium | **UI keeps showing the last state when the link drops.** On WS close the header shows a small "link lost, retrying" but the status pill still says ENERGIZED/SAFE from the last snapshot; E-STOP goes through `fetch` with no timeout and fails silently-ish (banner) if the daemon is down. | `App.tsx` ws `onclose` (~L175), `handleEstop` (~L288), `api/client.ts` `fetch` (~L60) | HMI practice (ISA-101): stale data must look stale; E-stop must not depend on the HMI | Grey/hatch the pill and floorplan as STALE when disconnected; E-STOP with a short timeout and a loud "E-STOP NOT CONFIRMED, use the hardware button" if it fails. P1 needs a physical mushroom button wired to the MCU/E-stop chain (ADR-004 already plans the chain). | S |
| SAFE-10 | Medium | **No durable audit trail.** Events are a 250-entry in-memory deque with no actor/session field; a crash loses the record of who energized what. | `simulated.py` `_events = deque(maxlen=250)` | OpenHTF test records; ALCOA+ traceability; agent audit (OWASP LLM06 mitigations) | Append-only JSONL event log per session under `~/.tessera/logs`, with `actor` (ui / agent:<id> / script), `config_rev`, and outcome. This is also the base for the MCP attempt ledger. | S |
| SAFE-11 | Medium | **E-STOP reset is one click with no reason or acknowledgement**, labelled "Reset to de-energized". Nothing records why it was safe to clear. | `StudioHeader.tsx` clear-estop button (~L113), `clear_estop` takes no body | ISO 13850 reset as a deliberate act; SCPI protection clear is explicit | Require a short ack ("I inspected the board") or reason string; log it with actor (SAFE-10). Keep it to one dialog, not a ceremony. | S |
| SAFE-12 | High (for P2) | **Any local process can drive the bench.** The Origin/Host guard blocks browsers, but a script or agent with no `Origin` header passes, and `TESSERA_API_TOKEN` is never set by `launch.py` or the desktop app. | `security.py` (token optional), `studio/launch.py`, `studio/desktop/backend_entry.py` | Least privilege; MCP auth guidance | Launchers generate a per-run token and hand it to the UI; MCP server gets its own token with a narrower scope (SAFE-13). | S |
| SAFE-13 | High (for P2) | **No per-caller capabilities or allow-list.** Every endpoint is equally available to every caller; there is no read-only role, no "may energize" bit, no per-session limits (max rail V, allowed bays/tiles). | `app.py` routes; ROADMAP 2.3 | OWASP Top 10 for LLM apps, LLM06:2025 Excessive Agency; MCP tool annotations (`readOnlyHint`, `destructiveHint`); VISIR allow-lists (similar-projects lesson 4) | Scope tokens: `observe`, `edit`, `energize`, `instrument`. Per-session policy file (allowed bays, tile ids, max |V|, max I, max energize count/rate). Agent tokens never get `clear_estop` or calibration writes. | M |
| SAFE-14 | Low | **Edits during an E-STOP latch are not distinguished.** Allowed by design (operator fixes the fault), but the next energize does not say "the board changed since the E-STOP". | `history.py`, `simulated.py` energize | Post-trip review | On energize after a latch, show a diff of edits since the trip (history already has the data). | S |
| SAFE-15 | High (for P2) | **No dry-run / rehearsal endpoint.** Agents can only learn what energize would do by doing it. The twin can already answer this. | `app.py`; research note "twin rehearsal" (#18/#19) | IVI simulate mode; JARVIS-style rehearsal; Kubernetes `--dry-run=server` | `POST /api/energize?dry_run=true` (and for rails/nets/route) returning ERC + power-up + `config_rev` without changing state. For hardware, require a passing dry-run for the same `config_rev` before a real energize from an agent token. | S |
| SAFE-16 | Medium | **Safety limits supplied by the caller.** The fuzzer's SOA clamp `soa_max_a` is a request field (up to 5 A); a caller sets its own limit. Same pattern risk for future `psu_set`. | `schemas.py` `FuzzerRequest.soa_max_a` (~L88), `simulated.py` run_fuzzer | IEC 61508: limits are configuration of the safety function, not inputs of the controlled process; IVI range checking against instrument model | Take SOA from tile/board config (tile JSON ratings); a request may only narrow it. Same for any PSU/AWG limit in P2.1. | S |
| SAFE-17 | Medium | **E-STOP scope is "bay rails" only.** It does not cancel running jobs or (in P2) stop AWG/SMU outputs, e-load, or a DUT flash. In the twin, a sim keeps running after E-STOP. | `simulated.py` `estop` vs `cancel_sim` | IEC 60204-1 stop categories: define what "stop" covers; OpenHTF plug teardown | Define E-STOP as: all bay rails off, fabric tri-stated, all instrument outputs off, running jobs aborted (not resumable), agent session suspended. Encode as an ordered `kill_power()` checklist each driver implements. | S (doc) / M (impl) |
| SAFE-18 | Medium | **ERC trusts declared values.** `est_current_ma`, `max_voltage_v`, `min_voltage_v` on nets come from the user/importer (default 1 mA). Understating them passes OCP/switch checks. | `bench_api.py` `_check_ocp_violations`, LogicalNet defaults | IEC 61508 diverse checks; ATE "verify before trust" | Short term: derive bounds from tile ratings and rails where possible, warn when a declared value is below the tile's own figure. P1: MCU-side voltage-rating lock (ROADMAP 1.4) and INA219 runtime limits are the independent check. | M |
| SAFE-19 | Medium | **No power sequencing model.** All rails of all bays go live in one step; no order for ±rails of op-amps, digital before I/O, or fabric-before-rails vs rails-before-fabric, and no de-energize order. | `bench_api.py` `energize` | Datasheet power sequencing; PMBus sequencing practice | Add a sequence plan to the energize result (fabric connect, then negative/positive rails per bay with delays, then signals) and model latch-up/back-power during it in the twin. Firmware executes the same plan. | M |
| SAFE-20 | Low | **Free-text, unbounded E-STOP reason** from the client flows into events and the snapshot. | `schemas.py` `EstopRequest.reason` | Input hygiene | Enum of sources (`operator_ui`, `hotkey`, `hw_button`, `watchdog`, `agent`, `supervisor`) + bounded note. | S |
| SAFE-21 | Low | **No fault-injection or concurrency tests.** Tests cover the happy interlocks well but not latch bypass, E-STOP during long ops, crash recovery or WS stalls. | `studio/backend/tests` | IEC 61508 verification; Phase 2.2 exit criteria already ask for fault injection | Add `tests/test_safety_invariants.py`: one test per SAFE-01/02/03/06 invariant, plus a simulated-fault backend (SAFE-08). | M |

## 5. Lightweight FMEA (hardware-attached Studio, P1/P2)

Scale 1-10. S = severity, O = occurrence (estimated, for the first hardware year), D = detection (10 = unlikely
to be detected before harm). RPN = S x O x D. "Current" = controls that exist today in code.

| # | Item / function | Failure mode | Effect | S | Cause | Current controls | O | D | RPN | Recommended action |
|---|---|---|---|---|---|---|---|---|---|---|
| F1 | Daemon process | Crash or hang while energized | Rails stay live, no telemetry, no E-STOP from UI | 9 | Python exception, ngspice hang, OOM, OS sleep | None (sim only) | 5 | 8 | **360** | MCU heartbeat watchdog -> safe state (SAFE-07); lifespan shutdown hook |
| F2 | USB link | Disconnect while energized | Same as F1 | 9 | Cable, hub, Windows suspend | None | 4 | 8 | **288** | MCU drops rails on USB loss; hardware E-STOP button (SAFE-09) |
| F3 | E-STOP latch | Cleared without acknowledgement | Re-energize into the fault that caused the stop | 8 | Preset/reset/design load clears latch | ERC re-runs on energize | 6 | 6 | **288** | SAFE-01, SAFE-11 |
| F4 | ERC inputs | Understated current/voltage on a net | Switch or tile over-stress while "ERC PASS" | 8 | Importer defaults, agent mistakes | Tile ratings, OCP estimate | 5 | 7 | **280** | SAFE-18; MCU rating lock; INA219 runtime limits |
| F5 | Software E-STOP | Delayed by lock / slow client | Longer exposure during a fault | 7 | Shared `_state_lock`, broadcast under lock | Short ops today (3-7 ms) | 4 | 7 | 196 | SAFE-02; hardware E-STOP chain |
| F6 | Agent / second client | Changes config between review and energize | Energizes something the human never saw | 8 | No `config_rev`, no scopes | ERC re-run at energize | 4 | 6 | 192 | SAFE-06, SAFE-13, SAFE-15 |
| F7 | Agent | Raises its own safety limit | Over-stress DUT or fabric | 8 | Caller-supplied SOA | Pydantic cap at 5 A | 4 | 6 | 192 | SAFE-16 |
| F8 | Crosspoint fabric | Stuck-closed switch after a fault | Unintended connection on next energize | 8 | CH446Q/ADG1414 damage, latch-up | Routing model only | 3 | 7 | 168 | Fabric self-test (#14, Jumperless lesson) before energize; readback (SAFE-08) |
| F9 | Power-up | Inrush trip treated as transient, retried repeatedly | eFuse/tile stress, repeated brown-outs | 6 | Trip not latched | Inrush model, expected-transient rules | 4 | 5 | 120 | FAULT_LATCHED state (SAFE-04) |
| F10 | Preset/reset | Silently de-energizes mid-measurement | Lost data, DUT state undefined | 5 | Inconsistent interlock | Event logged | 5 | 4 | 100 | SAFE-03 |
| F11 | Power rails | Wrong sequencing (VPOS before VNEG, I/O before VDD) | Latch-up, back-powering | 7 | No sequence model | BACKPOWER ERC rule | 3 | 7 | 147 | SAFE-19 |
| F12 | UI | Stale state shown as live after disconnect | Operator touches a live board believing it is off | 8 | Pill not marked stale | Small "link lost" text | 3 | 6 | 144 | SAFE-09; on-board LED for "rails live" (P1 hardware) |
| F13 | Event log | Lost on crash | Cannot reconstruct an incident | 4 | In-memory deque | None | 6 | 5 | 120 | SAFE-10 |
| F14 | Instrument outputs (P2) | AWG/SMU stay on after E-STOP | DUT driven while unpowered (back-power) | 7 | E-STOP covers rails only | None | 4 | 6 | 168 | SAFE-17 |

Top risks by RPN: F1, F2, F3, F4. All four are closed mainly by **firmware and state design**, not UI work.

## 6. Comparison with industry practice

| Practice | What it says | Tessera today | Gap |
|---|---|---|---|
| IEC 61010-1 (lab equipment safety) | Safe under normal **and single-fault** conditions; protective functions must not depend on one component | Software gate is the only layer in the twin; eFuses/INA219 planned for P1 | Make sure every software check has a hardware backstop (eFuse, MCU rating lock, hard E-stop chain) |
| IEC 61508 (functional safety) | Hazard and risk analysis, defined safe state, bounded reaction time, diagnostics, separation of safety and control functions, verification incl. fault injection | No hazard log, no state machine, safety and control in one process and one lock | SAFE-02/04/05/07/21; keep this FMEA as a living hazard log |
| ISO 13850 / IEC 60204-1 (E-stop) | E-stop overrides everything, latches, reset is deliberate and does not restart; stop category defined | Latches and does not restart (good); latch cleared by other actions; scope rails only | SAFE-01/11/17; physical button in P1 |
| SCPI / programmable PSUs | Output off at `*RST`; protection trips latch until `OUTP:PROT:CLE`; `SYST:ERR?` queue; `*OPC?` for completion | No error queue, no latched protection, no completion handshake | SAFE-04; P2.1 drivers should follow SCPI status model |
| IVI drivers | Range checking against the instrument model, state caching, **simulate mode**, `error_query` | Twin is effectively a simulate mode for the whole bench (strength) | Expose it as dry-run (SAFE-15); range-check from config, not caller (SAFE-16) |
| OpenHTF / ATE frameworks | Phases with measurements and validators, test records, plug setup/teardown that always runs | Instruments are ad-hoc functions; long jobs have progress/cancel (PR 74) | P2: model characterization runs as phases + records; teardown = `kill_power()` |
| Bluesky run engine | idle/running/paused; suspend on out-of-band signals; stop vs abort vs halt | Cancel only | Map soft limits to suspend, E-stop to halt, cancel to stop (similar-projects §7.2) |
| Agent safety (OWASP LLM06 Excessive Agency, MCP annotations, VISIR allow-lists) | Least privilege, read-only vs destructive tools, human approval for irreversible steps, rate limits, audit | Design notes in PRs 82/87; nothing in code | SAFE-10/12/13/15 |

**Where Tessera is already ahead:** a back-annotated twin that can rehearse every configuration before power,
blocking (not advisory) ERC, the project-tile ID gate, undo that respects interlocks, and an E-STOP that is
always enabled in the UI and bound to a capture-phase hotkey.

## 7. Readiness verdicts

**Phase 1 hardware (HybridBackend + RP2040 firmware):** *not ready.* Needed first:
- SAFE-01, SAFE-03 (small, do now in the twin, so the semantics are right before firmware copies them).
- SAFE-04 + SAFE-05: one state machine owned below Studio; firmware implements the same states.
- SAFE-07 written into #14 as firmware requirements (heartbeat watchdog, USB-loss safe state, power-on default
  off, hardware E-stop input that bypasses the MCU's software path to the eFuse enables).
- SAFE-08 fault-injecting backend so the UI handles FAULT/STALE before real faults arrive.

**Phase 2 MCP agents:** *not ready.* Needed: SAFE-06, 10, 12, 13, 15, 16, 17 plus the attempt ledger and twin
rehearsal already proposed in `docs/research/similar-projects.md`. Recommended MCP shape: observe tools
(`readOnlyHint`), edit tools (twin only by default), and a separate `energize` tool that requires a passing
dry-run for the same `config_rev` and, for the first hardware sessions, a human approval click in Studio.

## 8. Top-5 roadmap

1. **Fix latch and interlock semantics now (S, this week).** SAFE-01, SAFE-03, SAFE-11, SAFE-20 plus invariant
   tests (part of SAFE-21). Cheap, and it sets the rules firmware will copy.
2. **One power state machine in the twin (M).** SAFE-04 + SAFE-05 + SAFE-14: explicit states incl.
   FAULT_LATCHED and LINK_LOST, single owner, snapshot field, transition tests. Includes SAFE-02 (E-STOP
   bypasses the lock via `kill_power()`).
3. **Hardware safety contract before HybridBackend (M + firmware spec).** SAFE-07 + SAFE-08 + SAFE-17 + SAFE-19:
   extend `BenchBackend` (`kill_power`, `self_test`, `readback`, `faults`, limits), a fault-injecting
   SimulatedBackend, and a firmware requirements section in #14 (watchdog, USB loss, power-on default, hardware
   E-stop, sequencing). Add a physical E-stop and "rails live" LED to the Rev-1 BOM (#13).
4. **Bind energize to what was checked (S).** SAFE-06 + SAFE-15: `config_rev` in the snapshot, `expected_rev`
   on energize, `dry_run` on energize/rails/nets. Useful for the human UI today, mandatory for agents later.
5. **Agent guardrails foundation (M).** SAFE-10 + SAFE-12 + SAFE-13 + SAFE-16: durable JSONL audit log with
   actor, per-run token from the launchers, scoped tokens and a per-session policy file, limits from config.
   Then build the MCP server (#18) on top, with the attempt ledger.

## 9. Not covered / open questions

- Hardware-level design review of eFuse, INA219 and E-stop chain schematics (none exist yet; #13).
- Thermal hazards (ROADMAP 2.2 thermal camera) and enclosure/robot interlocks (P3) are out of scope here.
- Whether the desktop app should refuse to close while energized (today it kills the daemon; on hardware this
  is fine only once SAFE-07's watchdog exists).
- A formal SIL/PL target is probably overkill for a personal bench; this audit uses the standards as a checklist,
  not as a certification target.
