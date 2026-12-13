# Tessera Studio audit, December 2026: backend and API

**Scope:** `studio/backend/` (FastAPI + WebSocket daemon, `BenchBackend` ABC, `SimulatedBackend`,
`history.py`, `errors.py`, `security.py`, `ws_hub.py`, `design_workspace.py`) and the parts of
`virtual-bench/virtual_bench/` it calls (`bench_api.py`, `deck_runner.py`, `calibration.py`, `design_ir.py`).
**Baseline:** `main` at `4f945d4` (after PR 90). Read-only audit; no product code was changed.
**Lens:** API design and versioning, schema validation, concurrency and interlocks, state persistence,
error model, logging and observability, security, testability, and readiness for real hardware and an
MCP/agent interface.

## How this was checked

- Read every backend module line by line, plus the sandbox and process-global code in `virtual_bench`.
- Ran the backend suite with coverage: **108 passed, 1 skipped in 136 s**; `studio/backend` coverage
  84 to 99 % per file, `simulated.py` 94 %, whole run (backend + the virtual_bench code it exercises) 83 %.
- Ran a set of probes against `create_app()` through the Starlette test client (scripts not committed;
  each probe's result is quoted next to the finding it supports). "Probe:" in the table below means
  the behaviour was reproduced, not only read.

## Executive summary

The daemon is in better shape than most hobby-to-product codebases at this stage. Three things are
genuinely good and should be kept: the **localhost hardening** (Host allowlist against DNS rebinding,
Origin and Fetch-Metadata guard, no wildcard CORS), the **ngspice sandbox** (`.control`/`shell` refused,
includes limited to the upload, timeout, output and memory caps, clean env, own temp dir), and a
**solid test suite** that drives the real API and the real simulators.

The gaps are the ones you would expect from an API that grew one UI feature at a time:

1. **Safety semantics are not yet hardware-grade.** The E-STOP latch is cleared as a side effect of
   loading a preset, resetting, placing a design or loading a Sub-CCT. Probe: E-STOP, then load a
   preset, then Energize: **the bench energizes**. E-STOP also waits for the same lock as every edit,
   and lock holders await WebSocket sends that have no timeout.
2. **The contract is implicit.** 2 of 55 operations have a typed response in OpenAPI; everything else
   is `Dict[str, Any]`. There is no API version, errors come in two shapes, and error codes come from
   regexes over message text.
3. **There is no logging.** Neither `studio/backend` nor `virtual_bench` uses `logging`. A 500 tells the
   user "the event console has the details", but nothing is recorded anywhere. Events live in a
   250-entry in-memory deque.
4. **The HAL is the UI.** `BenchBackend` mirrors Studio's buttons one-to-one (about 45 methods,
   untyped dict returns, sim-only modes such as `opamp_parasitics`) rather than modelling the fabric,
   rails and instruments a `HardwareBackend` would drive. `SimulatedBackend` is a 1,940-line class that
   holds the simulator, the history, the design pipeline and the event log together.
5. **Agent access isn't ready yet.** Long jobs (evaluate, recombine, simulate as-is) hold one HTTP request
   open for up to 30 min per ngspice run. There are no idempotency keys, request IDs or capability
   discovery, and there is no auth unless a token is set by hand.

None of this blocks Studio as a single-user simulator. Items 1 and 5's auth gap must be fixed before
P1 attaches live rails; items 2 to 4 are what makes the planned `HardwareBackend` and MCP server
cheap instead of a rewrite.

## Maturity scores

Scale: **1** ad hoc · **2** basic, works for the happy path · **3** defined and consistent ·
**4** managed: enforced by tests/CI, documented · **5** industry-grade (would pass a design review
at a test-equipment vendor).

| Sub-area | Score | One-line reason |
|---|:-:|---|
| API design and versioning | 2 | Clear resource-ish routes, but no version, untyped responses, blocking long jobs |
| Schema validation | 2 | Pydantic on most requests; key payloads are `Dict[str, Any]`, extra fields ignored, several unbounded fields |
| Concurrency and locking | 3 | Explicit state lock and sim lock, cancellable jobs; design workspace races and E-STOP behind the lock |
| Safety interlocks (software side) | 2 | Interlock on edits and ERC gate are good; E-STOP latch is cleared implicitly, preset/reset bypass the interlock |
| State persistence | 2 | Calibration saved atomically; board, history and events are memory-only |
| Error model | 3 | Structured `error` object with code, hint, refs and actions; regex-derived codes and a second 422 shape |
| Logging and observability | 1 | No logging, no request IDs, no metrics, no persistent audit trail |
| Security | 3 | Strong localhost guard and deck sandbox; no auth by default, small header/CORS bugs |
| Testability and coverage | 4 | 108 API-level tests on real simulators, ~94 % on the core; no lint/type/security gates |
| Hardware readiness (HAL) | 2 | ABC exists and the app takes any backend; abstraction is UI-shaped, not instrument-shaped |
| MCP/agent readiness | 2 | Shared Pydantic models help; no typed outputs, LRO, idempotency or auth for an agent |

## Findings

Severity: **High** = must fix before live hardware or would mislead a user about safety;
**Medium** = will cost real time later or is a correctness risk; **Low** = hygiene.
Effort: XS < 1 h · S < 1 day · M 1 to 3 days · L > 3 days.

| ID | Sev | Finding | Evidence | Reference | Fix | Effort |
|---|---|---|---|---|---|---|
| BE-01 | High | **E-STOP latch is cleared implicitly.** Loading a preset, Clear board, placing a design and loading a Sub-CCT all set `_estop_latched = False`. Probe: E-STOP → load `opamp_feedback_lab` → Energize returns `energized: true`. | `simulated.py:669` (preset), `:1195` (reset), `:1667` (place design), `:1799` (load Sub-CCT) | ISO 13850 and IEC 60204-1: resetting an E-STOP must be a separate, deliberate manual action, and the reset alone must not allow a restart | Only `POST /api/estop/clear` clears the latch. Board edits keep it latched; Energize stays blocked until the operator clears it. Add a test for each path. | S |
| BE-02 | High | **E-STOP queues behind normal work.** `estop()` takes `_state_lock`; every lock holder awaits `ws.send_json` to each client in turn with no timeout, and `energize()` awaits a worker thread while holding the lock. A stalled browser tab can delay E-STOP indefinitely. | `simulated.py:1158-1171`, `:1079`; `ws_hub.py:31-47` | IEC 61508 principle of an independent safety function; OpenHTF/ATE practice of an out-of-band abort | Make E-STOP lock-free: set a kill flag and call the backend's power-off first, then take the lock for bookkeeping. Move broadcasts out of the lock into per-client bounded queues with a send timeout (drop slow clients). In hardware the E-STOP must also be a hardware path; software E-STOP is the second layer. | M |
| BE-03 | High | **Design workspace is mutated while a simulation reads it.** `partition_design` runs `ws.split` in a thread with no lock and no sim-busy check, and captures the undo snapshot outside the lock. `update_design_settings` changes the workspace while an `evaluate`/`recombine` thread is reading it. Undo already refuses design steps while a sim runs; the edits themselves don't. | `simulated.py:1688-1712`, `:1647-1654`, `:1714-1748` | Basic data-race hygiene; copy-on-write job inputs (e.g. how CI runners snapshot inputs) | Refuse design edits while the sim lock is held (same 409 `SIM_BUSY` + cancel action), or give each job a deep copy of the workspace and apply results on completion. Take the snapshot under the lock. | S |
| BE-04 | High (for P1) | **No authentication by default.** Any local process can energize: probe `POST /api/energize` with no `Origin` → 200. The optional token is baked into the JS bundle at build time (`VITE_TESSERA_API_TOKEN`), so it isn't a secret. | `security.py:153-161`; `studio/web/src/api/client.ts:24`; launcher and desktop entry never set a token | OWASP API Top 10 2023 **API2** Broken Authentication; Jupyter's per-launch token model | Generate a random token per launch (launcher and Tauri shell), hand it to the UI at load (cookie set by the daemon's own page, or URL fragment) and require it on every `/api` and `/ws` call. Make it mandatory when `backend_mode != SIMULATED`. | M |
| BE-05 | Medium | **Physical limits are checked only at Energize.** `SetRailRequest` has no bounds; probe: `voltage_v = 1e9` on P0 → 200 and stored. ERC blocks it later, but a hardware backend would get the value first. | `schemas.py:22-29`; `bench_api.set_rail` | Defense in depth; OpenHTF measurement limits; SCPI instruments reject out-of-range settings with `-222 Data out of range` | Validate against the zone's absolute limits at request time (422 with the range), keep ERC as the second check. Same for supply settings (`schemas.py:200-209` have descriptions but no bounds). | S |
| BE-06 | Medium | **Unbounded and untyped inputs.** `EstopRequest.reason` has no length cap; probe: a 100 KB reason is echoed into the event log and every snapshot (one `/api/estop` response was 404 KB). `CalibrationRequest.table` and `DesignRestoreRequest.workspace` are `Dict[str, Any]`. No model sets `extra="forbid"`, so a typo'd field is silently ignored (probe: `typo_field` accepted). | `schemas.py:59-70`, `:324-325` | OWASP API Top 10 2023 **API4** Unrestricted Resource Consumption, **API8** Security Misconfiguration | `max_length` on every free-text field, `ConfigDict(extra="forbid")` on request models, typed models for the calibration table and workspace (they already have a `format`/`version`). | S |
| BE-07 | Medium | **Response contracts are untyped.** OpenAPI has typed 200 responses for 2 of 55 operations (`/api/catalog`, `/api/state`). The web client keeps hand-written TS types; a captured-fixture check in CI is the only guard. | `app.py` (every route returns `Dict[str, Any]`); probe on `/openapi.json` | OpenAPI 3.1 contract-first practice; Microsoft REST API Guidelines | Add `response_model` to every route (start with the ones agents will call). Generate the TS client from `openapi.json` (`openapi-typescript`) and check in CI that the committed spec matches. | M |
| BE-08 | Medium | **No API versioning.** Paths are unversioned, `FastAPI(version="0.7.0")` is stale (roadmap is at 0.11), `/api/health` doesn't report an API version or build, the WS envelope has no version. | `app.py:65-69`, `:94-102`; `schemas.py:231-233` | Google AIP-185 (API versioning); Microsoft REST API Guidelines (versioning) | Serve under `/api/v1` (keep `/api` as an alias during transition), put `api_version` + git SHA in health, add a `v` field to WS envelopes, write a short deprecation rule. The workspace file already does format+version well; copy that. | S |
| BE-09 | Medium | **Long-running work is a blocking HTTP call.** `evaluate`, `recombine` and `spice/run` keep the request open until ngspice finishes (timeout up to 1,800 s per run). Progress exists only on the WebSocket. HTTP clients, proxies and agents time out. | `simulated.py:1298-1347`, `:1441-1480`, `:1714-1782`; `schemas.py:119` | Google AIP-151 long-running operations; HTTP 202 Accepted pattern | `POST` returns 202 + `job_id`; `GET /api/jobs/{id}` (status, progress, result), `POST /api/jobs/{id}/cancel`. Keep WS push for the UI. This is the single most important change for an MCP server. | M |
| BE-10 | Medium | **Error codes are derived by regex over message text.** `classify_error` matches 23 patterns against `str(exc)`, and still treats any `RuntimeError` containing "interlock" as an interlock. Rewording a message silently changes the code. FastAPI's own 422 validation errors skip the envelope (probe: body has only `detail`), so clients see two error shapes. | `errors.py:47-107`, `:140`; `app.py:83-85` | RFC 9457 Problem Details; Google AIP-193 (errors) | Raise typed exceptions that carry `code`, `refs` and `actions` (`StudioError(code="UNKNOWN_BAY", bay=...)`) and keep the regex table only as a fallback. Add a `RequestValidationError` handler that returns the same envelope. Consider `application/problem+json` field names. | M |
| BE-11 | Medium | **No logging at all; 500s vanish.** No `logging` import in `studio/backend` or `virtual_bench`. An unexpected exception becomes `INTERNAL` with the hint "The event console has the details", but nothing is written to the event console or a log, and the traceback is dropped. Probe: a malformed workspace restore returns 500 `INTERNAL` with no record anywhere. | `errors.py:166`; `app.py:49-51`; desktop sets `access_log=False` | OWASP API Top 10 2023 (logging/monitoring); 12-factor logs | Std `logging` with a JSON formatter (or structlog); log every 5xx with traceback and a request ID; record an `ERROR` event so the hint is true; return the request ID in the error body. | S |
| BE-12 | Medium | **No traceability or audit trail.** No request/correlation IDs tying an HTTP call to its events and job; events are an in-memory `deque(maxlen=250)`; Energize/E-STOP history is lost on restart. | `simulated.py:371`, `:421-438` | OpenHTF test records; IEC 61508 / ISO 13849 expectation of a safety event log; OpenTelemetry | Append-only JSONL safety log (energize, de-energize, E-STOP, clear, interlock refusals) under `~/.tessera/logs` with rotation; request-ID middleware; optional OpenTelemetry spans around ngspice runs. | M |
| BE-13 | Medium | **Board state and undo history are memory-only.** A crash or restart loses the board, the history and the events; only calibration (atomic temp+replace, good) and client-saved projects survive. For hardware the bigger risk is the reverse: on restart the daemon must read the real relay/rail state, not assume "off". | `simulated.py:353-395`; `calibration.py:242-252` | Crash-consistent autosave (IDE practice); "reconcile on start" for stateful controllers | Atomic autosave of board + design to `~/.tessera/session.json`; offer restore on start. Add `BenchBackend.sync_from_hardware()` to the contract and call it at start-up. | M |
| BE-14 | Medium | **Process-global state in `virtual_bench`.** `use_calibration` and `use_stack_policy` write module globals (`_ACTIVE_CALIBRATIONS`, `_ACTIVE_STACK_POLICY`) from the async daemon; worker threads building benches read them. Two backends in one process (tests, a future multi-board setup) share them. | `bench_api.py:43-57`; `simulated.py:383-416` | Dependency injection over globals | Pass calibration and stacking as explicit arguments (or a context object) into `VirtualBench` and the evaluation code. | M |
| BE-15 | Medium | **The HAL is shaped like the UI.** `BenchBackend` has ~45 methods mirroring Studio actions, returns `Dict[str, Any]`, bakes in sim-only modes (`ScopeMode = opamp_parasitics \| i2c \| psrr_replay \| cosim`) and mixes the design pipeline, undo and project tiles with hardware control. Capability is discovered by calling and getting 501. `SimulatedBackend` is one 1,940-line class. | `base.py:36-244`; `schemas.py:13`; `simulated.py` | OpenHTF plugs; PyVISA resource manager + instrument drivers; sigrok driver model | Split in two: a small typed **bench HAL** (`Fabric`, `PowerRails`, `Supply`, `Scope`, `LogicAnalyzer`, each a `Protocol` with capability flags) implemented by the simulator and later by drivers, and a backend-agnostic **Studio service** (history, design pipeline, events, jobs) that uses it. Add `GET /api/capabilities`. | L |
| BE-16 | Medium | **Interlock policy is inconsistent.** Most edits are refused with 409 while energized, but loading a preset or Clear board silently de-energizes and continues (probe: preset while energized → 200, power off). On hardware that is an unexpected power-down. | `simulated.py:653-690`, `:1187-1206` | Principle of least surprise; same interlock for every mutating path | Refuse with `INTERLOCK_ENERGIZED` like other edits; if the convenience is wanted, require an explicit `?de_energize=true`. | S |
| BE-17 | Medium | **Simulation queueing is inconsistent.** Deck runs, evaluate and recombine refuse with 409 when busy; scope, fuzzer and logic analyzer wait on the sim lock instead, holding their HTTP request for as long as the other job runs and without cancel. | `simulated.py:1388`, `:1483`, `:1573` vs `:1445`, `:1719` | One busy policy per resource | Same refuse-or-job policy for all instruments (folds into BE-09). | S |
| BE-18 | Low | **CORS omits PUT.** `allow_methods` lists GET, POST, DELETE, OPTIONS, but six routes are PUT. Probe: preflight for PUT from `http://localhost:5173` → 400. Works today only because Vite proxies `/api` and the desktop build is same-origin. | `security.py:170` | | Add `PUT` (and `PATCH` if used). | XS |
| BE-19 | Low | **403 body is hand-built JSON** with the attacker-supplied `Host` value; a backslash makes it invalid JSON (probe). Harmless today, but the reason string is also used as the WS close reason. | `security.py:125` | | `json.dumps({"detail": reason})`; truncate the echoed header. | XS |
| BE-20 | Low | **`preexec_fn` from a worker thread.** ngspice is started from `asyncio.to_thread` with `preexec_fn` for rlimits; Python's docs warn this is unsafe with threads (child can deadlock). | `deck_runner.py:700`, `:818` | CPython `subprocess` docs | Apply limits with a tiny exec shim (`prlimit` or a `python -c` wrapper) or `resource.prlimit` on the child pid right after spawn. | S |
| BE-21 | Low | **Windows file-name edge cases in uploads.** `_SAFE_NAME` accepts reserved device names (`CON`, `NUL`, `AUX.lib`) and names that differ only by case (`A.lib`, `a.lib`), which collide on NTFS. Uploads now come from Roshan's own laptop, so impact is low. | `deck_runner.py:57-58`, `:165-176` | Microsoft file-naming rules | Reject reserved stems and case-insensitive duplicates. | XS |
| BE-22 | Low | **Malformed workspace restore → 500.** `DesignWorkspace.from_dict` assumes keys exist; a file with the right `format`/`version` but no `design` raises `KeyError` → 500 `INTERNAL` (probe). | `design_workspace.py:322-343`; `schemas.py:324-325` | | Typed workspace model (BE-06) or map `KeyError`/`TypeError` to 400 `WORKSPACE_INVALID`. | S |
| BE-23 | Low | **WebSocket protocol is undocumented and lossy.** No message schema or version, no sequence numbers (a client can't tell it missed a message), a full snapshot after every edit, and the `WSMessage` model lists 3 types while 4 are sent (`sim_job` is missing). | `schemas.py:231-233`; `simulated.py:1334-1347` | AsyncAPI 3; sequence-numbered event streams | Document the stream in AsyncAPI, add `seq` and `v`, include `sim_job` in the model; consider JSON Patch deltas once the board is 24+ bays. | S |
| BE-24 | Low | **Import-time side effects and default docs.** `app = create_app()` at module import builds a `SimulatedBackend` and reads env; `/docs` and `/openapi.json` are open (fine locally; gate them once a token exists). | `app.py:520` | | App factory only (`uvicorn --factory`); docs behind the token. | XS |
| BE-25 | Low | **No static analysis or dependency hygiene in CI.** No ruff/mypy, no `pip-audit`/bandit, no Dependabot; `requirements.txt` uses ranges with no lockfile, so the desktop bundle freezes whatever resolves that day. | `.github/workflows/ci.yml`; `studio/backend/requirements.txt` | OpenSSF Scorecard; SLSA dependency pinning | Add a lint/type job, `pip-audit`, Dependabot, and a hash-pinned lock (`uv lock` or pip-tools) used by CI and PyInstaller. | S |

### What is already good (keep it)

- **Localhost guard** (`security.py`): Host allowlist against DNS rebinding, Origin + `Sec-Fetch-Site`
  check on unsafe methods and WS upgrades, no wildcard CORS, no credentials, constant-time token
  compare. This is ahead of most local daemons (Jupyter and VS Code's dev servers did not do all of
  this for years).
- **Deck sandbox** (`deck_runner.py`): `.control`/`.endc`, `shell`/`system`/`!` and `*ng_script` refused;
  includes, `.lib` and `file=` limited to uploaded files (no absolute paths, no `..`); reserved and dot
  file names refused; per-file and bundle size caps; clean env with `SPICE_*` dropped and `HOME` moved;
  wall-clock, output-size and memory caps; process-group kill. Every internally generated deck goes
  through the same `run_deck` validation.
- **KiCad parser** is iterative (no recursion-depth crash on deeply nested input).
- **Structured refusals** (`errors.py`) with hints, refs and one-click actions are a better UX than
  most lab software, and the plain `detail` is kept for scripts.
- **Daemon-side undo** with domain-scoped snapshots and interlock-aware `live_ok` is a sound design.
- **Tests** drive the real API with real ngspice/iverilog, isolate calibration in `conftest.py`, and
  CI checks the frontend fixtures against live responses.

## Industry comparison in brief

| Practice | Where industry is | Where Studio is |
|---|---|---|
| Contract | OpenAPI 3.1 spec checked in, clients generated, breaking-change check in CI | Spec auto-generated but untyped; hand-written TS types |
| Errors | RFC 9457 Problem Details, stable codes from typed exceptions | Good envelope, codes from regexes, two shapes |
| Long work | AIP-151 operations: 202 + job resource + cancel | Blocking request + WS progress + cancel |
| Observability | Structured logs, request IDs, OTel traces, persistent audit log | None beyond an in-memory event list |
| HAL | OpenHTF plugs / PyVISA drivers: small typed instrument interfaces, capability discovery, simulators implement the same interface | One UI-shaped ABC, sim-specific modes |
| Safety | Hardware E-STOP, software abort out-of-band, deliberate reset, append-only log | Software latch that other actions clear |
| Security (local daemon) | Per-launch token (Jupyter), Host/Origin checks, no wildcard CORS | Host/Origin checks done well; token optional and static |
| Supply chain | Lockfile, SCA scanning, Dependabot | Ranges only |

## Top-5 roadmap

1. **Fix the safety semantics (BE-01, BE-02, BE-16, BE-05). Before any P1 hardware, about 2 days.**
   Only an explicit clear resets the E-STOP latch. Make E-STOP lock-free with bounded, timed-out
   broadcasts. Apply one interlock policy to every mutating path, and enforce physical limits at the
   API. Add regression tests for each path in BE-01.
2. **Make the contract explicit (BE-07, BE-08, BE-10, BE-06, BE-23). About 4 days.** Add `/api/v1`,
   `response_model` on every route, `extra="forbid"`, bounded strings, typed exceptions plus one error
   envelope including 422s, a generated TS client with a spec diff in CI, and an AsyncAPI doc for
   `/ws/events`.
3. **Add observability and persistence (BE-11, BE-12, BE-13). About 3 days.** Structured logging
   with request IDs, every 5xx logged and turned into an event, an append-only safety log, and
   board/design autosave with restore on start.
4. **Split the HAL from the Studio service and add jobs (BE-15, BE-09, BE-14, BE-17). About 1 to
   2 weeks.** Build typed `Fabric`/`PowerRails`/`Supply`/`Scope`/`LogicAnalyzer` protocols with
   `GET /api/capabilities`, a backend-agnostic service for history, design and events, a
   `/api/jobs/{id}` resource, and no globals. This turns `HardwareBackend` into "write drivers" and
   gives the MCP server a clean surface. The MCP server should then be a thin client of the typed
   v1 API, with tools generated from OpenAPI, Energize gated behind human confirmation (MCP
   elicitation), and idempotency keys on mutations.
5. **Harden for a networked, real bench (BE-04, BE-25, BE-18, BE-19, BE-20, BE-21, BE-24). About
   2 days.** Require a per-launch token from the launcher and desktop shell, and make it mandatory
   outside SIMULATED. Add ruff, mypy, pip-audit and Dependabot, a hash-pinned lockfile for CI and
   PyInstaller, and the small CORS, header and file-name fixes.
