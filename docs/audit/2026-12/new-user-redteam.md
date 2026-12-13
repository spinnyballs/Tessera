# Studio audit, December 2026: new user and red team

**Thread:** one of seven parallel audit threads (Roshan, 2026-12-12). This is the second-opinion view that overlaps the others on purpose.
**Build audited:** `main` at `4f945d4` (after PR 90), cloud Linux container, Python 3.13, Node 22, ngspice 42, Chromium via Playwright.
**Method:** read-only. No product code was changed. Every finding below was reproduced against a running daemon. The decks used are in [`redteam-decks/`](redteam-decks/).

Two hats:

1. **New user.** A hardware engineer who has only the README and `docs/USER_GUIDE.md`, wants to install Studio, and wants to take a small circuit of their own (a Sallen-Key op-amp low-pass, imported from SPICE) end to end.
2. **Red team.** Try to break it: malformed and huge imports, rapid clicks, two browser tabs, the daemon dying mid-simulation, undo and presets around energize and E-STOP, odd board profiles.

---

## 1. Summary

- **Install is good.** The launcher set everything up in 21 s on a clean checkout and told me exactly what was missing (ngspice, iverilog). The deck sandbox, rail/supply validation, the one-sim-at-a-time lock and Cancel all held up under attack.
- **E-STOP latch is not a latch.** Placing a design, loading a preset, or loading a Sub-CCT silently clears a latched E-STOP, and the board can be energized straight after (RT-01). Loading a preset over the API while energized silently de-energizes instead of refusing (RT-02). These are the two findings to fix before any hardware or MCP agent touches the daemon.
- **A big import freezes the whole daemon.** Placing a 20 k-part deck blocks the event loop for about 70 s: no WebSocket, no health check, and E-STOP waits in line (RT-03).
- **The first circuit a newcomer tries does not route.** A ±12 V op-amp filter, the most common analog circuit there is, fails routing because its output is an HV net and the auto-placer puts the op-amp's output on a pin with no HV tap. The on-screen hint blames "the fabric ran out of lanes", which is wrong (RT-04). At ±5 V the same circuit runs end to end in under 2 s.
- **Results can say PASS when the important numbers were never measured.** With `.ac` and `.tran` in one deck, ngspice only evaluates the last analysis's `.meas`. Studio reports the AC numbers as N/A and still gives the design an overall PASS (RT-06, RT-07).
- **Several kinds of state drift.** A second browser tab, a re-import during Evaluate, or a daemon restart each leave the UI showing a design the daemon no longer has (RT-11 to RT-13).

Against a KiCad + LTspice + Analog Discovery/WaveForms workflow, Studio's unique value (predicting what the matrix does to your circuit, and splitting a design into board-sized pieces) is real and nothing in that toolchain does it. What a user will miss first is the everyday plumbing: a model library, `.step` sweeps, mapping their own IC to a tile, and a deck that "just runs" like it does in LTspice (§4).

---

## 2. Journey log (new-user hat)

| # | Step | What I did | What happened | Felt like |
| :-- | :-- | :-- | :-- | :-- |
| 1 | Read README | Top to bottom | The first ~60 lines are architecture specs and verified-sim claims (`98.72 %` routability, `3,297 SB_LUT4`). Quick Start is far down. README says `yosys` and `iverilog` are required. The launcher later says only ngspice matters. | Overwhelming; unclear what I need. |
| 2 | Read USER_GUIDE §1–3 | | Plain and clear. §3 says "on your Windows machine, `C:\Users\spinn\Desktop\Tessera`", which is the author's own path. | Good, apart from the personal path. |
| 3 | `./tessera-studio.sh --check` | Clean checkout, no ngspice | Venv, `npm ci`, web build in **21 s**. Clear warning: ngspice missing, how to install. | Excellent. |
| 4 | `apt install ngspice iverilog`, launch | | Daemon up, browser at `:8000`. | Fine. |
| 5 | First look | 1440×900 window | Empty 24-bay board. ERC says "passed, safe to energize", but Energize says "Place a tile first". The `SIMULATED · HYBRID · HARDWARE` strip looks like a switch but isn't. The event log takes a third of the height. ![first open](img/redteam/01-first-open.png) | Busy but readable. |
| 6 | Write a deck | Sallen-Key LPF, fc ≈ 1 kHz, behavioural op-amp subckt called `OPAMP`, ±12 V, `.ac` + `.tran`, three `.meas` | | Typical LTspice-style deck. |
| 7 | Import | `Import…` → file | `XU1 (OPAMP): no catalog tile … Queued for a blank tile.` There is no way to say "use the OPA172 tile for this". Only by reading `pin_maps.py` did I learn the subckt **name** must contain `opa172` or `lm358`. | First wall. |
| 8 | Rename subckt to `OPA172`, re-import | | Maps to `OPA172_OPAMP`, 5 passives, 3 sources become instruments. Clear table. | Good. |
| 9 | Simulate as-is | | 0.2 s. `vpp` measured; `gain_dc` and `f3db` show *failed*, with no reason. The real cause is that ngspice only evaluates `.meas` for the last analysis in a multi-analysis deck (RT-06). | Confusing: the deck is valid LTspice. |
| 10 | Place & wire | Import window button | **ERC BLOCKED · 2 errors**: `N2` and `OUT` unrouted. Banner: "The fabric ran out of lanes. Free a lane or split the design." The real reason (in `routing.failed_nets`, not shown) is that a ±12 V net needs an HV tap and the op-amp's `OUT` pin has none (RT-04). ![after place](img/redteam/04-after-place.png) | Dead end. Following the advice does nothing. |
| 11 | Retry at ±5 V | | Routes. One ERC warning that Studio's own placer caused (`FORCE_SENSE_SHARED` on the RC-bank ground, RT-14). Energize works. | Relief, but I had to guess. |
| 12 | Split, Evaluate, Recombine | `.ac`-only copy | Split: 1 Sub-CCT. Evaluate in 0.6 s: `gain_dc` PASS, `f3db` 562 → 547 Hz (−2.7 %, WARN). Recombine in 0.25 s agrees. Report downloads. | This is the payoff, and it is good. |
| 13 | Try a sweep | `.step param r list 1k 10k` | `unimplemented dot command '.step'` (ngspice has no `.step`). | LTspice habit broken; no sweep feature to replace it. |

Time from clone to a first trustworthy number: about 25 minutes, all of it lost at steps 7, 9 and 10. A user without access to the source code would likely have stopped at step 10.

---

## 3. Findings

Severity: **Critical**: safety interlock or data integrity can be defeated. **High**: blocks a common task or gives a wrong answer that looks right. **Medium**: confusing, or wrong in a less common path. **Low**: polish. Effort: S (< ½ day), M (1–3 days), L (a week or more).

Repro snippets use `call(method, path, body)` from a 20-line helper that POSTs JSON to `http://127.0.0.1:8000`.

### Safety and interlocks

| ID | Sev | Finding and repro | Expected | Actual | Fix | Effort |
| :-- | :-- | :-- | :-- | :-- | :-- | :-- |
| RT-01 | **Critical** | **Place / preset / Sub-CCT load clear a latched E-STOP.** Import any deck → `POST /api/estop` → `POST /api/design/place` → `GET /api/state` → `POST /api/energize`. Same with `POST /api/presets/opamp_feedback_lab` and `POST /api/design/subcct/1/load`. | The latch holds until `POST /api/estop/clear` (guide §2: "Nothing can be energized again until you press Reset"). | `estop_latched` goes `True → False` and energize returns `energized: true`. Code: `simulated.py:669` (preset), `:1667` (place), `:1799` (Sub-CCT load) all set `_estop_latched = False`. | Only `clear_estop` may clear the latch. Refuse board-changing actions while latched, or allow them but keep the latch. Add a test that walks every mutating endpoint while latched. | S |
| RT-02 | High | **Preset load while energized silently de-energizes.** `POST /api/energize` → `POST /api/presets/opamp_feedback_lab`. | 409 interlock, like Place ("de-energize before placing"). The UI already locks presets, but the daemon is the authority, and Phase 2 MCP agents call the API directly. | 200. Board de-energized, cleared and replaced. `simulated.py:663` calls `de_energize()` itself. | Raise `InterlockError` when powered. | S |
| RT-03 | High | **Large import freezes the daemon, E-STOP included.** Import a 20 k-part ladder deck (`10000 R + 10000 C + 200 OPA172`, 381 kB) → `POST /api/design/place` → while it runs, `GET /api/health` then `POST /api/estop`. | Health and E-STOP answer in milliseconds. | Health answered after **68.6 s**. Place took 72 s. `ws.place()` and `apply_placement()` run synchronously on the event loop inside `_state_lock` (`simulated.py:1662–1670`), and `estop()` takes the same lock (`:1160`), so moving the work to a thread is not enough on its own. | Run place in `to_thread`. Make E-STOP lock-free (set the latch and kill rails first, take the lock after). Cap design size at import (for example 2 000 parts) with a clear message. | M |
| RT-16 | Low | **Energize refusal is HTTP 200.** `POST /api/energize` with an ERC error or a latched E-STOP. | 409 with the structured `error`, like every other refusal. | 200 `{energized: false, blocked_by_estop: true, …}`. API and MCP clients have to special-case it. | Return 409 with the same body. | S |

### Import, simulation and results

| ID | Sev | Finding and repro | Expected | Actual | Fix | Effort |
| :-- | :-- | :-- | :-- | :-- | :-- | :-- |
| RT-04 | High | **±12 V op-amp circuits don't route, and the hint is wrong.** Import [`sallen_key_pm12v.cir`](redteam-decks/sallen_key_pm12v.cir) → Place & wire. | Routes, or names the real cause and a working fix. | `N2`, `OUT` unrouted. `failed_nets`: "HV_ANALOG net needs an ADG1414 HV_ABUS lane but endpoints ['A2.P2'] have no HV tap (taps: A0-A2 P1/P6/P7…)". The banner says "the fabric ran out of lanes". The ERC card says "has no route allocation in board_state.routes". The OPA172 tile is listed as "≤36 V". | Make the placer HV-aware: pick a bay and channel whose OUT/IN pins land on HV taps, or promote only nets that actually swing past ±6 V (an op-amp output on ±12 V rails is not always > 6 V). Show the `failed_nets` reason in the banner and the ERC card. Add a "±12 V op-amp" case to the guide. | M |
| RT-05 | High | **No way to map your own part to a tile.** Import a deck whose op-amp subckt is called `OPAMP`, `TL072`, `NE5532`, `AD8605`… | A "use tile…" choice in the import table (with a pin-mapping preview), like footprint assignment in KiCad. | Matching is a substring test on the subckt name (`pin_maps.py:304`, `match=("opa172",)`). Anything else becomes a blank tile. A name like `my_lm358_model` also matches by accident. | Add a tile column dropdown to the import wizard and Design tab (stored as an override), an alias table, and show *why* nothing matched. | M |
| RT-06 | High | **`.meas` lost in multi-analysis decks.** Run [`sallen_key_pm5v.cir`](redteam-decks/sallen_key_pm5v.cir) (has `.ac` and `.tran`). | `gain_dc`, `f3db` measured (LTspice users expect each analysis to measure). | `gain_dc: null, f3db: null`, warning "2 .meas line(s) failed" with no reason. Plain ngspice behaves the same: it only evaluates `.meas` for the last analysis. | At import, warn "this deck has 2 analyses; ngspice measures only the last". Better: run one analysis per ngspice pass and merge. | M |
| RT-07 | High | **Verdict PASS with the headline numbers missing.** Same deck → place → split → Evaluate. | Overall verdict "INCOMPLETE" (or FAIL) when `.meas` rows are N/A because they failed. | Rows `gain_dc`, `f3db` are `N/A · failed in the whole design`; `vpp` PASS; Sub-CCT and overall verdict **PASS**. | Separate "N/A, by design" (a Sub-CCT can't judge it) from "N/A, failed". Failed rows block PASS. | S |
| RT-08 | Medium | **`.meas` failures give no reason.** Any failing `.meas`. | ngspice's own message ("can't parse", "out of interval"). | Only "N .meas line(s) failed: names". The reason never makes it into `log_tail`. | Capture ngspice's meas errors per line and show them next to the row. | S |
| RT-09 | Medium | **First line is silently the title.** Deck starting `R1 a b 1k` (no `*` title). | Warning "line 1 is used as the title, as in SPICE; R1 is ignored". | R1 disappears from both the import and the simulation, with no message. | Warn when line 1 parses as an element. | S |
| RT-10 | Medium | **Empty or garbage files import "successfully".** Import an empty file, a whitespace file, or 1 kB of binary. | Refused: "no circuit elements found". | 200 with 0 errors. The current design is **replaced** by an empty one. | Refuse when there are no elements, and reject non-text uploads. | S |
| RT-24 | Medium | **No progress, cancel or size cap for place and split.** 20 k-part deck: import 1.3 s, place 61–72 s, split 21 s. | Progress and Cancel like the sims, or a size limit up front. | No progress bar or Cancel for these steps, and the daemon is frozen meanwhile (RT-03). | Size cap at import, plus the SimJob progress model for place and split. | M |
| RT-25 | Medium | **`.step` is not supported, and nothing replaces it.** [`step_sweep.cir`](redteam-decks/step_sweep.cir). | A parameter sweep (LTspice's `.step`) or a sweep UI. | `unimplemented dot command '.step'`. | Expand `.step param` into N runs server-side (or ngspice `foreach` in the fixed control block) and plot families. | M |
| RT-17 | Low | **Timeout hint is wrong.** Deck that runs longer than `timeout_s`. | "Shorten the analysis or raise the limit". | Hint: "a missing .include/.lib file, an unknown model or a syntax error is the usual cause". | Pick the hint by failure kind. | S |
| RT-18 | Low | **Internal text leaks into errors.** LTspice export with `.lib LTC.lib` → "Unknown element letter '*' in '* missing include: .lib LTC.lib'" (a line Studio wrote itself). Self-instantiating subckt → "X1: X1: X1: … nested too deeply". ERC → "board_state.routes". | Plain messages. | As quoted. | Reword the three messages; don't re-parse the importer's own comment lines. | S |
| RT-20 | Low | **KiCad XML netlists rejected.** KiCad's "Export netlist → KiCad XML". | Accepted (KiCad offers both). | "No (export …) block: is this a KiCad .net file?". | Accept the XML form, or say "export as KiCad (S-expression) netlist". | S |
| RT-14 | Low | **The placer causes its own ERC warning.** Any design whose grounded caps land on the RC banks (the Sallen-Key's `C2`). | Studio's own placement passes its own rules. | `FORCE_SENSE_SHARED` on `GND_RETURN` (43 mV estimated drop). | Prefer `PT-G4` for grounded passives when a bay has room. | S |

### State consistency (tabs, races, restarts)

| ID | Sev | Finding and repro | Expected | Actual | Fix | Effort |
| :-- | :-- | :-- | :-- | :-- | :-- | :-- |
| RT-11 | Medium | **A second tab shows a stale design.** Open Studio in tabs A and B → import and place a design in A → look at B's Design tab. Then split in A. | B updates, as it does for the board (board state is pushed over WebSocket). | B still shows the previous design (`sk_opa` while the daemon has `ac5`), and after a reload shows "Split into Sub-CCTs" while A shows the split. Pressing Evaluate in B acts on the daemon's design, not the one on screen. ![stale tab](img/redteam/06-tabB-design-stale.png) | Broadcast `design_changed` (with a revision number) over the WebSocket and refetch. Send the revision with every design request, and refuse (409) on a mismatch. | M |
| RT-12 | Medium | **Re-import during Evaluate.** Start Evaluate on design A (a ~10 s run) → import design B → split B. | Import refused while a design sim runs, or the result discarded. | Both allowed. Evaluate returns `design: A`. The web client calls `setDesign(res.design)` (`App.tsx:583`), so the UI flips back to A while the daemon holds B. | Hold a design lock for the length of evaluate/recombine, or tag results with the design revision and drop stale ones. | S |
| RT-13 | Medium | **A daemon restart loses everything, and the UI does not notice.** Start a sim → kill the daemon → start it again. | UI says "the daemon restarted, your design was lost" (or nothing was lost, thanks to autosave). | The UI showed "link lost, retrying", then reconnected and kept showing the old design. `GET /api/design` → `null`; history empty. ![after restart](img/redteam/11-daemon-back.png) | Autosave the workspace to disk and restore it on start. Have `/api/health` return a boot id; on a new boot id, refetch catalog, state and design and tell the user. | M |
| RT-15 | Low | **Profile switch keeps a stale evaluation.** Split + Evaluate → `POST /api/board-profile {"profile_id":"rev1"}`. | Guide §8: changing the profile clears the split "and with it the Δ audit". | Split cleared, `evaluation` still present on the design. | Clear evaluation and recombination with the split. | S |
| RT-26 | Low | **Ctrl+Z in a second tab while energized showed no popup** (energize in tab A, Ctrl+Z in tab B). Not cleanly reproduced; it may be focus. | The "can't undo while energized" popup. | Nothing visible. | Check keyboard focus handling on first load; add a test. | S |

### Setup, docs and look

| ID | Sev | Finding | Fix | Effort |
| :-- | :-- | :-- | :-- | :-- |
| RT-19 | Low | `TESSERA_BOARD_PROFILE=bogus` → Python traceback at daemon start (message is in it, but buried). | Validate in `launch.py` and print one line with the valid ids. | S |
| RT-21 | Low | `SIMULATED · HYBRID · HARDWARE` looks like a segmented switch but is a status display. `/ws/events` as the link label is jargon. | Show only the active mode with a tooltip; label the dot "live". | S |
| RT-27 | Low | USER_GUIDE §3 names the author's own folder (`C:\Users\spinn\Desktop\Tessera`). | Say "your Tessera folder". | S |
| RT-28 | Low | README opens with ~60 lines of hardware specs and simulation claims before Quick Start. Quick Start lists `yosys` and `iverilog` as required; the launcher says only ngspice matters for Studio. | Lead with a three-line "what it is", then install. Split "Studio needs" from "twin test suite needs". | S |
| RT-29 | Low | CORS `allow_methods` omits `PUT`, which several endpoints use. It doesn't matter today (the dev server proxies), but a cross-origin client on an allowed origin would fail on PUT. | Add `PUT`. | S |

### What held up (tested, no finding)

- **Deck sandbox:** `.control`/`shell` blocks are stripped with a clear message, path traversal and absolute `.include` are refused, recursive includes stop at a depth limit, the 20 s timeout kills ngspice cleanly, and size caps (2 MB/file, 8 MB/bundle, 16 files) are enforced.
- **Input validation:** NaN/Inf rails, negative or huge OCP, an unknown bay, out-of-range supply settings, and a garbage project workspace are all refused with structured errors. A 1 GV rail is accepted as a setting but ERC blocks energize.
- **Simulation lock and Cancel:** a second sim gets 409 `SIM_BUSY`; Cancel stopped ngspice in under 2 s and reported "Nothing was changed".
- **E-STOP across tabs:** Shift+Esc in tab B latched the bench and tab A showed it within a second. Undo of board steps while energized is refused with a clear reason.
- **Profiles:** the dual-fan preset on `rev1` is refused with "needs the 'tessera-24' board profile". A wildcard CORS origin refuses to start.
- **The pipeline itself:** for a circuit that fits, import → simulate → place → split → Evaluate → Recombine → report took under 2 s and gave sensible numbers (`f3db` −2.7 % on the matrix).

---

## 4. Compared with KiCad + LTspice + Analog Discovery / WaveForms

What a hardware engineer does today: draw in KiCad, simulate in LTspice, build on a breadboard, measure with an Analog Discovery in WaveForms. What they will look for in Studio:

| Expectation (from that toolchain) | Studio today | Gap |
| :-- | :-- | :-- |
| Draw or edit the schematic (KiCad Eeschema, LTspice) | Import only; the Sub-CCT schematic is auto-drawn and read-only | Expected for now (ADR-002). Round-tripping a fix back to KiCad is missing. |
| Large built-in model library (LTspice ships thousands of vendor models) | None. "Upload the vendor model or .lib file" | High: every real deck hits this at once. Bundle generic op-amp, comparator, LDO and buck models plus the models of the 18 tiles. |
| Part → footprint assignment (KiCad CvPcb) | Substring match on the subckt name | RT-05. |
| `.step`, Monte Carlo, `.four`, `.noise` | `.noise`/`.four` pass through; `.step` fails | RT-25. Monte Carlo is a natural next feature for the twin (switch R spread). |
| Click a node, see its waveform (LTspice probe) | Pick up to 12 signals, run again | Medium: no probe-on-schematic, and as-is results are not saved with the project. |
| Cursors, measurements, math, FFT, export CSV (WaveForms) | Hover readout, `.meas` table, Scorecard JSON | Medium: no cursors, no FFT, no CSV export of plots. |
| Instruments you can drive by hand (WaveForms AWG/scope/supply panels) | Canned labs and Δ audit; bench supply panel | Fine for Phase 0. Phase 1 needs manual AWG/scope panels on the live taps. |
| Script and automate (WaveForms SDK, LTspice batch) | REST API + WebSocket, MCP gateway planned | Good foundation. API refusal codes need to be consistent first (RT-16). |
| Projects survive crashes (KiCad autosave/backups) | In-memory daemon; manual Save | RT-13. |
| Same answer every time; one source of truth | Board state is pushed; design state is not | RT-11, RT-12. |
| Hardware safety: a physical E-STOP that always wins | Software latch that three actions clear | RT-01 to RT-03. Phase 1 must add a hardware interlock that software cannot clear. |

**Where Studio is ahead:** no tool in that chain tells you what a programmable matrix does to your circuit before you build it, splits a design into board-sized pieces with instrument stand-ins, or scores each piece against the whole. The Δ audit "isolated vs board" columns are a genuinely useful diagnostic.

---

## 5. Top-5 roadmap

1. **Make E-STOP and interlocks airtight (RT-01, RT-02, RT-03, RT-16).** Only an explicit reset clears the latch. Every mutating endpoint refuses while energized or latched, unless it is on an allow-list. E-STOP never waits on a lock or on the event loop. Add a test that walks every endpoint in each of the three safety states. *About 2 days. Do this before Phase 1 or any MCP agent.*
2. **Make a newcomer's first circuit work (RT-04, RT-05, RT-14, RT-09, RT-10).** HV-aware placement for ±12 V op-amps, a "use tile…" dropdown in import, an honest routing-failure banner, and refusing empty or garbage imports. Add a "Sallen-Key at ±12 V" deck to the guide and to CI as an end-to-end test. *About 3 days.*
3. **Trustworthy verdicts (RT-06, RT-07, RT-08).** Run multi-analysis decks one analysis at a time, show ngspice's reason for every failed `.meas`, and never call a design PASS when a measured row failed. *About 2 days.*
4. **One source of truth for the design (RT-11, RT-12, RT-13, RT-15).** Design revision numbers, a `design_changed` WebSocket push, a design lock during sims, a boot id on health, and workspace autosave on the daemon. *About 3 days.*
5. **LTspice-grade simulation comfort (RT-25, model library, saved as-is results, plot export).** `.step` expansion, a bundled starter model library, as-is results saved in the project, and CSV export with cursors. *About a week; it can be split up.*

---

## Appendix: how to reproduce

- Start: `./tessera-studio.sh --no-browser`.
- Decks: [`redteam-decks/`](redteam-decks/): `sallen_key_pm12v.cir` (RT-04), `sallen_key_pm5v.cir` (RT-06/07, works at ±5 V), `step_sweep.cir` (RT-25), `ltspice_export.cir` (RT-18 and the missing model library).
- Big deck for RT-03/RT-24: a Python loop writing `R{i} n{i} n{i+1} 1k` and `C{i} n{i+1} 0 1n` for i < 10 000, plus 200 `X… OPA172` instances and `.ac dec 5 10 1meg`.
- Two-tab and restart checks used Playwright against `http://127.0.0.1:8000` with the test ids `import-btn`, `import-file`, `import-place`, `design-partition-auto`, `design-name`, `energize-btn`.
