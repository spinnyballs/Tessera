# Tessera Studio audit, December 2026: frontend engineering (`studio/web`)

Lens: frontend code quality only (architecture, state, types, API/WebSocket client, error handling,
performance, tests, lint, dependencies). UX, backend, simulation, safety and DevOps are covered by the
other audit threads. Read-only audit of `main` at `4f945d4` (after PR 90). No product code was changed.

## Executive summary

`studio/web` is about 13,200 lines of React 19 + TypeScript (strict) + Vite 6 + Tailwind 4. It is
better than most single-developer tools in three ways: `strict` TypeScript with almost no `any`
(1 in test code), a real test suite (16 files, 119 tests, green in 9 s) that runs the real `App`
against **captured daemon fixtures** whose shape CI checks against the backend, and a structured
error model (`ApiErrorInfo` → `Issue` → blocking dialog or banner with fix actions) that most
commercial lab software does not have. `npm audit` reports 0 vulnerabilities.

What keeps it below "industry standard" is not bugs in individual features, but missing guard rails
and an architecture that has not caught up with its size:

1. **No lint or format tooling at all.** There is no ESLint, no Prettier, and yet the code already
   contains an `eslint-disable` comment (`App.tsx:232`) for a linter that never runs. Running the
   standard configs ad hoc found 3 `exhaustive-deps`, 14 React-Compiler-era hook violations and
   20 `jsx-a11y` problems.
2. **All state lives in one 771-line `App.tsx`** (14 `useState`s for app state, one global `busyAction` slot,
   callbacks threaded as props), with two god components: `BoardCanvas.tsx` (1,719 lines, one
   function) and `InstrumentRack.tsx` (1,028 lines, 20 `useState`s, **0 % test coverage**).
3. **Every WebSocket snapshot re-renders and re-measures the whole floorplan.** A measured run on
   the 24-bay energized fixture: 20 snapshots with identical content cost 40 React commits and
   4,280 `getBoundingClientRect` calls (≈214 forced layout reads per snapshot). It also silently
   discards any unsaved rail edits (FE-05).
4. **The client/daemon contract is hand-maintained on both sides.** 975 lines of hand-written types
   (`types/bench.ts`, `types/design.ts`), responses are trusted with `as T`, and the WS message union
   already drifted (`sim_job` is sent and handled but not in `schemas.py:232`).
5. **No crash or hang safety net**: no React error boundary (a render exception blanks the Studio,
   including the E-STOP button), no request timeouts or `AbortController`, and E-STOP is a plain
   `fetch` that shares the browser's connection pool with minutes-long simulation requests.

None of this is urgent for a proof-of-concept, but items 1, 3 and 5 should be fixed before
Phase 1 hardware, because then a frozen or blank Studio is attached to a live board.

## How this was measured

| Check | Command / method | Result |
|---|---|---|
| Type check | `npm run typecheck` | clean |
| Stricter TS flags | `tsc --noEmit --noUncheckedIndexedAccess` / `--exactOptionalPropertyTypes` / `--noUnusedLocals --noUnusedParameters` | 93 / 12 / 0 errors |
| Tests | `npm test` (Vitest 5.1.2) | 16 files, 119 tests, all pass, 9.2 s |
| Coverage | `vitest run --coverage` (v8, not installed in repo) | statements 55.1 %, branches 50.7 %, functions 46.5 %, lines 57.7 % |
| Lint (ad hoc) | ESLint 9 + typescript-eslint recommended + react-hooks 5 / latest + jsx-a11y | see FE-01 |
| Dependencies | `npm audit`, `npm outdated` | 0 vulnerabilities; 5 packages a major behind |
| Bundle | `npm run build` | one JS chunk, 514 kB min / 150 kB gzip (Vite warns > 500 kB); CSS 61 kB / 13 kB gzip |
| Render cost | scratch Vitest + `<Profiler>` around `BoardCanvas`, 24-bay energized fixture, 20 re-renders with `structuredClone`d (identical) snapshots | 40 commits, 312 ms render time in jsdom, 4,280 `getBoundingClientRect` calls, 1,460 DOM nodes |

jsdom timings are relative, not browser numbers; the commit and layout-read counts are exact.

## Maturity scores (1 = ad hoc, 3 = solid hobby / early startup, 5 = industry best practice)

| Sub-area | Score | One-line reason |
|---|---|---|
| Architecture and state management | 2 | One root component owns all state; no store, no server-state cache, single busy flag |
| Type safety | 3 | `strict` on and almost no `any`, but no runtime validation and hand-copied API types |
| Component size and coupling | 2 | Two files over 1,000 lines; components call `benchApi` directly and also receive callbacks |
| API client and WebSocket | 2 | Clean typed wrapper and structured errors; no timeouts, cancellation, backoff, sequence numbers or shared schema |
| Error handling | 3 | Excellent daemon error UX; missing error boundary, unhandled promise in one path, silent catches |
| Performance | 2 | Fine at 24 bays today, but every snapshot = full re-render + full layout pass; no memoisation, no profiling |
| Testing | 3 | Real-fixture integration tests and a contract check; 55 % coverage, no gate, no browser e2e |
| Lint and formatting | 1 | None configured |
| Dependency hygiene and security | 3 | Lockfile, `npm ci`, 0 advisories; no Dependabot/Renovate, majors drifting, token compiled into the bundle |
| Build and bundle | 3 | Vite defaults work; single 514 kB chunk, no budgets, no source-map policy |

Overall: **2.4 / 5**. The fastest gains are in lint (1 → 4 in a day) and testing (3 → 4 with a
coverage gate and one Playwright smoke test).

## Findings

Severity: **High** = can lose user work, hide a failure or block E-STOP; **Medium** = real defect
or maintainability drag that grows with each feature; **Low** = hygiene. Effort: **S** < 1 day,
**M** 1–3 days, **L** > 3 days.

| ID | Severity | Finding | Evidence | Industry reference | Fix | Effort |
|---|---|---|---|---|---|---|
| FE-01 | High | No ESLint or Prettier. A dead `eslint-disable` comment already exists. Ad hoc run: 3 `exhaustive-deps`, 10 `set-state-in-effect`, 3 `refs` (reading/writing refs during render), 1 `purity` (`Date.now()` in render), 20 `jsx-a11y` (7 click handlers on non-interactive elements without keyboard support, 3 unlabeled inputs). | `App.tsx:232`, `App.tsx:68,96,112`, `App.tsx:220`, `hooks/useGlobalEstop.ts:13`, `components/BoardCanvas.tsx:151,228,235`, `components/DeckRunPanel.tsx:69`; no `eslint.config.*`, `.prettierrc` in repo | Vite's own React-TS template ships ESLint with `typescript-eslint` + `eslint-plugin-react-hooks`; React docs require the hooks lint rules; jsx-a11y is standard for any UI | Add `eslint.config.js` (typescript-eslint `strictTypeChecked`, react-hooks `recommended-latest`, jsx-a11y) and Prettier; `npm run lint` in CI; fix the 24 findings | S |
| FE-02 | High | No React error boundary. Any render exception (for example a snapshot field the UI did not expect) unmounts the whole tree, including the E-STOP button and the connection banner. | `main.tsx:6-10` renders `<App/>` bare; no `componentDidCatch`/`ErrorBoundary` anywhere in `src` | React docs ("Catching rendering errors with an error boundary"); every production React app wraps routes/panels | Root boundary that keeps a minimal header with E-STOP and "reload", plus per-panel boundaries around BoardCanvas, InstrumentRack, DesignView | S |
| FE-03 | High | Requests have no timeout or cancellation. A hung daemon leaves `busyAction` set forever, which disables most toolbar buttons. E-STOP is an ordinary `fetch` that competes with long simulation POSTs (`runSpiceDeck`, `evaluateDesign`, `recombineDesign` can run for minutes) for the browser's ~6 HTTP/1.1 connections per origin. | `api/client.ts:54-80` (no `signal`), 0 uses of `AbortController` in `src`; `App.tsx:287-292` E-STOP via `runAction` | `AbortSignal.timeout()` (WHATWG fetch); IEC 60204-1 / ISO 13850 spirit: stop path independent of normal control path | Default timeout per call class (short for control, none/progress-based for sims, cancellable); send E-STOP over the already-open WebSocket *and* HTTP, whichever lands first; never let one stuck call hold the busy lock | M |
| FE-04 | Medium | Single global `busyAction` slot. Overlapping actions (E-STOP during a run, a WS-triggered refresh during an edit) overwrite each other's label, and the first one to finish clears the flag while the other is still running. | `App.tsx:54`, `App.tsx:194-211` (`finally { setBusyAction(null) }`) | TanStack Query `useMutation`/`useIsMutating`; per-operation pending state is standard | Track in-flight operations in a `Map`/counter (or adopt TanStack Query mutations) and derive `busy` from it | S |
| FE-05 | High | Unsaved rail edits are thrown away whenever any `state_snapshot` arrives. `railDrafts` is rebuilt in an effect keyed on `state.bay_rails`, which is a new object on every snapshot, so typing a voltage while anything else changes the bench (another action, undo, a second tab, later the MCP agent) silently resets the field. | `components/BoardCanvas.tsx:202-229`, `components/BoardCanvas.tsx:1431` | React docs "You might not need an effect" / "Resetting state when a prop changes"; controlled-vs-draft form state | Keep only *dirty* drafts in state and derive the rest from props; reset a draft only when the user applies it or its server value actually changes | S |
| FE-06 | Medium | Every snapshot re-renders the whole floorplan and re-measures every pin through the DOM. Measured: 2 commits and ≈214 `getBoundingClientRect` calls per identical snapshot on 24 bays; the layout effect depends on object identity (`state.seated_tiles`, `state.nets`, `state.routing`). Pin positions are already known from `board_spec`. No `React.memo` anywhere in `src`. This scales with bays × pins, so the 2–4 breadboard target multiplies it. | `components/BoardCanvas.tsx:173-199`, `:1092-1120`; 0 `memo(` hits in `src` | React Profiler / React DevTools; React Compiler (auto-memoisation, React 19); "avoid layout thrashing" (web.dev) | Compute pin coordinates from the board geometry (pure function, `useMemo`) instead of DOM reads; split `BayCard` / `RoutingOverlay` into memoised components; enable React Compiler once FE-01 lint is clean; add a profiling script for 24 / 48 / 96 bays | M |
| FE-07 | Medium | State architecture does not scale. `App.tsx` holds catalog, board state, events, design, deck runs, banners, dialogs, view and float flags and wires ~30 callbacks into children; children also call `benchApi` directly (`BoardCanvas`, `InstrumentRack`, `BenchSupply`, `lib/boardActions.ts`), so there are two paths to mutate state. Partitions live in `localStorage` and sync through a custom window event. | `App.tsx:48-771`; `components/BoardCanvas.tsx:226-249`; `hooks/usePartitions.ts:9,23-35`; `App.tsx:345-346` | Server-state cache (TanStack Query / RTK Query) + small client store (Zustand / `useReducer` + context) is the common React 19 pattern | Introduce a `BenchStore` (Zustand or reducer) fed by the WebSocket; move REST mutations into hooks (`useEnergize`, `usePlaceTile`); App becomes layout only. Do it incrementally, one panel at a time | L |
| FE-08 | Medium | God components. `BoardCanvas.tsx` is one 1,719-line function (≈20 `useState`, inspector tabs, net drafting, rail editor, SPICE export, routing overlay). `InstrumentRack.tsx` is one 1,028-line function with 20 `useState` and no tests. | `components/BoardCanvas.tsx:108-1708`; `components/InstrumentRack.tsx:45-1028` | Common lint limits: `max-lines` ~300–400 per file, one component per concern | Split by feature folder: `floorplan/` (BayGrid, BayCard, RoutingOverlay, TileLibrary), `inspector/` (ErcTab, NetsTab, RailsTab, SpiceTab), `instruments/` (one file per instrument). Test each split as it lands | L |
| FE-09 | Medium | Client/daemon contract is duplicated by hand. 975 lines of TS types mirror Pydantic models; responses are cast with `as T` and WS payloads with `as BoardStateSnapshot`. The WS message union has already drifted: the daemon emits `sim_job` (`simulated.py:1328`) and the UI handles it (`App.tsx:152`), but `WSMessage.type` does not list it. The fixture `--check` catches shape drift only for the captured fixtures. | `types/bench.ts`, `types/design.ts`; `api/client.ts:79`; `App.tsx:132-157`; `studio/backend/schemas.py:232` | OpenAPI → TS generation (`openapi-typescript`, Orval) from FastAPI's built-in schema; runtime validation at the boundary (Zod / Valibot) | Generate `types/api.gen.ts` from `/openapi.json` in CI and fail on diff; add the WS message schema to OpenAPI (or a shared JSON Schema); validate WS frames with a small Zod schema in dev builds | M |
| FE-10 | Medium | WebSocket client is minimal: fixed 1.5 s reconnect (no backoff or jitter), no heartbeat from the client side, no sequence number, so a REST response and a newer WS snapshot can land in either order and the older one wins (`setState(res.state)` after every call). Malformed frames are swallowed silently. | `App.tsx:115-192` (`:178` fixed timer, `:170-172` empty catch); every `runAction` body does `setState(res.state)` | Exponential backoff with jitter (AWS Architecture Blog); monotonic `revision` on state (Redux/RTK, Liveblocks, Yjs all use one) | Add `revision` to `BoardStateSnapshot` on the daemon and ignore older snapshots in one `applySnapshot()`; exponential backoff capped at ~10 s; log malformed frames to the event console in dev | S–M |
| FE-11 | Medium | Opening a project replays the bench as 50–150 sequential REST calls from the browser (profile, reset, every tile, pin labels, every rail, every net, route). Each call broadcasts a full snapshot (FE-06), and a failure half-way leaves a partial bench (the undo group helps, but only if `historyGroup('end')` succeeds; both group calls swallow errors). | `lib/project.ts:76-101`; `App.tsx:340-351` | Atomic server-side import (one transactional endpoint), as the design workspace already does with `PUT /api/design/workspace` | `POST /api/project` that validates and applies the whole project in one transaction and broadcasts one snapshot; the client just uploads the file | M |
| FE-12 | Medium | Untrusted file input is validated by hand and then cast. `parseProject` checks four fields and returns `data as TesseraProject`; imported design files and localStorage partitions follow the same pattern. A malformed field reaches the daemon (which validates) or the UI (which may crash, see FE-02). | `lib/project.ts:64-70`; `hooks/usePartitions.ts:23-35`; `App.tsx:330` | OWASP ASVS V5 (input validation); schema validation libraries (Zod, Valibot) | One schema per file format, used for parse and for TS type inference | S |
| FE-13 | Medium | Coverage is 55 % statements with large untested areas and no gate: `InstrumentRack` 0 %, `SchematicView` 1 %, `DeckRunPanel` 3 %, `MacroSheet`/`DesignMacroSheet` 4–5 %, `BenchSupply` 6 %, `DeltaAudit` 13 %, `EvaluationPanel` 15 % (it was left untested until the #67 progress/cancel work, which has since landed in PR 74), `usePartitions` 4 %, `useDeltaAudit` 18 %. `@vitest/coverage-v8` is not even a dev dependency. | coverage table above; `package.json` | Google testing blog: 60 % acceptable, 75 % commendable; Codecov/Vitest `thresholds` with ratchet | Add `@vitest/coverage-v8`, `test:coverage` script, thresholds at today's numbers and ratchet up; write tests for InstrumentRack and EvaluationPanel first (they gate the import pipeline and the bench) | M |
| FE-14 | Medium | No browser end-to-end test. All tests run in jsdom with a fake backend, so CSS layout, SVG overlay geometry, real WebSocket reconnect, file download/upload and the Tauri shell are never exercised. Playwright and Chromium are already used ad hoc for screenshots. | `vite.config.ts:25-29` (jsdom only); no `e2e/` | Playwright Test against the real daemon is the current industry default (testing trophy: a few e2e on top of many integration tests) | 3–5 Playwright smoke tests against `SimulatedBackend` (load preset → route → energize → E-STOP; import dual-fan deck → partition → evaluate), run in CI with traces off | M |
| FE-15 | Medium | Session token is compiled into the static bundle (`VITE_TESSERA_API_TOKEN`) and sent on the WebSocket as a query string. Anyone who can load the page can read it, and query strings end up in proxy/server logs. Because the same daemon serves the page, the token adds little over the Origin/Host guard. | `api/client.ts:23-24`, `:305-309`; `vite-env.d.ts:5` | OWASP: do not embed secrets in client bundles; avoid credentials in URLs | Have the launcher / Tauri shell inject a per-launch token at runtime (e.g. `window.__TESSERA__` from an HttpOnly cookie or Tauri IPC), and send it in the WS `Sec-WebSocket-Protocol` or first message. Coordinate with the security thread | M |
| FE-16 | Low | TypeScript is `strict` but not the stricter flags many teams now add: `noUncheckedIndexedAccess` (93 errors, mostly `Record<string, …>` lookups like `state.bay_rails[selectedBay][rname]`), `exactOptionalPropertyTypes` (12). `noUnusedLocals`/`noUnusedParameters` are off but would already pass. | `tsconfig.json:16-18`; e.g. `components/BoardCanvas.tsx:1454` | typescript-eslint `strictTypeChecked`; TS handbook recommends `noUncheckedIndexedAccess` for map-heavy code | Turn on `noUnusedLocals`/`noUnusedParameters` now (0 errors); fix the 93 index accesses module by module, then enable `noUncheckedIndexedAccess` | S–M |
| FE-17 | Low | Bundle is one 514 kB chunk (150 kB gzip) loaded from localhost; fine today, but the Design, Schematic and Instrument views are always parsed even when unused, and there is no size budget in CI. | `npm run build` warning; `vite.config.ts` has no `build` section | Route-level `React.lazy` code splitting; `size-limit` or bundle-budget checks in CI | `lazy()` the Design, Schematic, Macro and Instruments views; add a budget check (e.g. 200 kB gzip) | S |
| FE-18 | Low | Dependency hygiene is manual. 5 packages are a major behind (`vite` 6→8, `@vitejs/plugin-react` 4→6, `typescript` 5→7, `lucide-react` 0.511→1.x, `@testing-library/jest-dom` 6→8); no Dependabot or Renovate; Node pinned to "22" in CI but no `engines` field or `.nvmrc`. | `npm outdated`; `.github/` has no `dependabot.yml`; `package.json` | GitHub Dependabot / Renovate with grouped weekly updates | Add `dependabot.yml` (npm + pip + actions, grouped), `engines.node >=22.12`, `.nvmrc`; plan Vite 8 + plugin-react 6 together | S |
| FE-19 | Low | Array-index keys in 15 lists, including dynamic ones (`BenchSupply` rules that can be added/removed, ERC lists, SVG wire paths). Removing an item mid-list re-uses the wrong DOM/input state. | `components/BenchSupply.tsx:236`, `components/SvgPlots.tsx:271`, `components/BoardCanvas.tsx:1117,1578`, `components/ContextMenu.tsx:103-114` | React docs "Rules of keys" | Use stable ids (rule id, error code + ref, net + segment) | S |
| FE-20 | Low | Silent error swallowing in a few places hides failures from the user and from tests: initial `getDesign` (`.catch(() => undefined)`), history group begin/end, SPICE export (sets null), WS frame parse, and `onImported`'s `benchApi.getState().then(setState)` has no catch at all (unhandled rejection). | `App.tsx:84`, `App.tsx:170-172`, `App.tsx:684`; `lib/project.ts:79,83`; `components/BoardCanvas.tsx:239-241` | `@typescript-eslint/no-floating-promises`; "fail loudly" in dev | Enable `no-floating-promises`; route all non-fatal failures to the banner or the event console | S |
| FE-21 | Low | `index.html` has no Content-Security-Policy. The app renders only React-escaped text (no `dangerouslySetInnerHTML`), so the risk is low, but imported decks, design names and pin labels are user-controlled strings. | `studio/web/index.html` | OWASP CSP cheat sheet; Tauri recommends a CSP for every window | Add a strict CSP meta (`default-src 'self'; connect-src 'self' ws://127.0.0.1:*`) and mirror it in the Tauri config | S |
| FE-22 | Low | No component catalogue or visual regression. The design system (`bezel`, `readout`, `softkey`, `lamp`, …) lives only in `index.css` and in screenshots under `/project-files`. | `src/index.css`; no `.storybook/` | Storybook (or Ladle) + Chromatic/Playwright screenshot diffs | Optional: Ladle stories for the 10 shell primitives, and Playwright `toHaveScreenshot` for the floorplan once FE-14 exists | M |

### What is already at or near industry standard

These should be kept as they are and used as the template for new code:

- **Captured-fixture integration tests** (`src/test/fakeBackend.ts`, `src/test/fixtures/*.json`,
  `capture_fixtures.py --check` in CI). Real daemon responses with a drift check is better practice
  than most teams' hand-written mocks.
- **Structured, actionable errors** (`lib/issues.ts`, `components/shell/IssueDialog.tsx`): code,
  title, hint, refs with "show on board", fix actions, retry after de-energize.
- **E-STOP keyboard path** (`hooks/useGlobalEstop.ts`): capture-phase listener that inputs and
  modals cannot swallow, repeat-guarded. The E-STOP button is never disabled by `busyAction`.
- **`NumberInput`** (`components/NumberInput.tsx`): a correct fix for the controlled-number-input
  problem, with tests.
- **Interlock as context** (`lib/lock.tsx`): controls explain why they are locked instead of
  silently ignoring clicks; the daemon still enforces the rule.
- `strict` TypeScript, `StrictMode`, `npm ci` with a lockfile, Vitest 5 chosen specifically to avoid
  open advisories in ≤4.

## Top-5 roadmap

Ordered by value per effort; 1–3 should land before Phase 1 hardware.

1. **Guard rails (FE-01, FE-13, FE-16, FE-18, FE-20), ~2 days.** ESLint + Prettier + jsx-a11y,
   `noUnusedLocals`, coverage with thresholds at today's numbers, Dependabot, `engines`. Fix the 24
   lint findings. After this, every later refactor is checked automatically.
2. **Crash and hang safety (FE-02, FE-03, FE-04), ~2 days.** Error boundaries that keep E-STOP on
   screen, request timeouts and cancellation, E-STOP over WebSocket as well as HTTP, per-operation
   busy tracking. Add a test that a throwing panel still leaves the E-STOP button working.
3. **Snapshot correctness and render cost (FE-05, FE-06, FE-10), ~3 days.** Daemon `revision` on
   snapshots with a single `applySnapshot()`, draft state that survives snapshots, geometry-based
   pin coordinates, memoised `BayCard`/`RoutingOverlay`, a profiling script at 24/48/96 bays. Target:
   an unchanged snapshot causes zero DOM layout reads and no bay re-renders.
4. **One contract (FE-09, FE-11, FE-12), ~3–4 days.** Generate TS types from FastAPI's OpenAPI in
   CI, add WS message schemas, validate untrusted files with Zod, and move project open to one
   atomic daemon endpoint.
5. **Structure and confidence (FE-07, FE-08, FE-14), ongoing.** Introduce a store fed by the
   WebSocket, split `BoardCanvas` and `InstrumentRack` into feature folders with tests as each
   piece moves, and add 3–5 Playwright smoke tests against the simulated daemon in CI.

## Appendix: numbers

- Source: 13,190 lines in `src` (incl. tests); largest files `BoardCanvas.tsx` 1,719, `InstrumentRack.tsx` 1,028, `App.tsx` 771, `types/bench.ts` 635, `SvgPlots.tsx` 505.
- Hooks: 39 `useEffect`, 33 `useMemo`, 21 `useCallback`, 0 `useReducer`, 0 `memo()`, 2 contexts.
- Per-file coverage (statements): App 49 %, client 64 %, BoardCanvas 68 %, DesignView 88 %, FabricPanel 86 %, ProjectTilesPanel 96 %, PinLabelEditor 94 %, IssueDialog 94 %, TransportBar 100 %, `lib/*` 77–100 %.
- Ad hoc lint totals (non-test files): react-hooks 17 (3 exhaustive-deps, 10 set-state-in-effect, 3 refs, 1 purity), jsx-a11y 20, typescript-eslint 1 (`any` in `test/fakeBackend.ts`).
