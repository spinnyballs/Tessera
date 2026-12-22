# AGENTS.md

Working rules for anyone changing this repo, human or AI agent. Most commits here are written by
coding agents and merged by the maintainer, so these rules are written to be followed literally.
Read [`CONTRIBUTING.md`](CONTRIBUTING.md) for the PR checklist and [`README.md`](README.md) for
what Tessera is. Decisions and their reasons live in the ADRs under [`docs/`](docs/); the plan is
[`docs/ROADMAP.md`](docs/ROADMAP.md).

## Repo map

| Path | What it is |
|---|---|
| `virtual-bench/virtual_bench/` | Python digital twin: board spec and profiles, router, ERC, `VirtualBench` API, ngspice decks, import pipeline (design IR, partitioner, Sub-CCT eval, recombine) |
| `virtual-bench/rtl/` | iCE40 FPGA crossbar Verilog, testbench, Yosys and nextpnr timing scripts |
| `studio/backend/` | FastAPI + WebSocket daemon (`SimulatedBackend` wraps `VirtualBench`), undo history, structured errors |
| `studio/web/` | React 19 + TypeScript + Vite + Tailwind 4 Studio UI, Vitest tests |
| `studio/desktop/` | Tauri desktop shell + PyInstaller-frozen daemon + bundled ngspice (Windows) |
| `studio/launch.py`, `tessera-studio.sh/.bat` | One-command local launcher |
| `breadboard-check/` | Stand-alone bench test: simulated against measured on an ordinary breadboard (step 0 of the Jumperless study). Imports nothing from the rest of the repo, so it can move out |
| `docs/` | ADRs, roadmap, user guide, designs, research notes |
| `requirements/` | Hash-pinned Python locks (`dev.txt` for tests, `build.txt` for the desktop build) |
| `scripts/` | Repo tools: `bump_version.py`, `lock_python.py` |

## Set up and test

Needs Python 3.10+ (3.12 is what ships), Node.js 22, ngspice 47 (CI and the Windows desktop app
use 47; older versions mostly work), Icarus Verilog, and for the FPGA tests Yosys, nextpnr-ice40
and IceStorm (`pip install yowasp-yosys yowasp-nextpnr-ice40` if your distro's are too old).

```bash
pip install -r requirements/dev.txt                 # hash-pinned; use a venv
(cd virtual-bench && pytest -q)                     # twin: ~2 min plus ~1 min of FPGA PnR
pytest -q studio/backend/tests                      # daemon API + WebSocket + undo
pytest -q breadboard-check/tests                    # a few seconds
python studio/web/scripts/capture_fixtures.py --check
(cd studio/web && npm ci && npm run typecheck && npm run build && npm test)
./tessera-studio.sh --no-browser                    # run Studio on http://127.0.0.1:8000
```

Run the suites your change touches before you push. Actions minutes are paid for, so CI is
tiered ([`docs/testing/ci.md`](docs/testing/ci.md)): every non-draft PR gets one quick Linux job
(Python 3.12, only the parts the change touches, nothing for docs-only changes), which must be
green before merge. The full matrix (Python 3.10 and 3.12, FPGA PnR, Windows, installers) runs
weekly, on tags, by hand, or on a PR labelled `full-ci`. Ask for `full-ci` in the PR description
when the change could behave differently on Windows (paths, subprocesses, temp files, encodings,
ngspice invocation, the launcher, dependency locks). Push in batches rather than one commit at a
time, and keep a PR as a draft while it is still changing; drafts don't run CI.

## House rules

### Branches and PRs
- **Base every PR on `main`. Do not stack PRs** on other open PR branches; if work depends on an
  unmerged PR, say so in the description and wait, or rebase after it merges.
- One PR per stage or topic. Keep source, tests and docs for a change in the same PR.
- Fill in the PR template. Add a line to `CHANGELOG.md` under **[Unreleased]** for anything a user
  or contributor will notice.
- Never commit secrets, local paths from your own machine, or large generated files.

### Board and safety model
- **Bay count is a board-profile parameter. Never hard-code 8 or 24 bays**, lane counts or zone
  sizes; read them from the active profile (`virtual_bench` board profiles).
- Safety interlocks are refusals, not warnings. A change must not let an action bypass ERC,
  the energized lock or a latched E-STOP. Hardware-protecting ERC errors stay non-waivable.
- Raise interlock refusals as `InterlockError` (`virtual_bench.bench_api`), and API refusals as
  the structured error in `studio/backend/errors.py` (`code`, `title`, `message`, `hint`,
  `refs`, `actions`), never as a bare string.
- A new ERC code needs a hint in `studio/web/src/lib/issues.ts` `ERC_HINTS` (a test parses
  `erc.py` and fails otherwise).

### Daemon (`studio/backend`)
- **Every new mutating endpoint records undo history**: call `before = self._capture(domains)`
  before the change and `self._record(label, domains, before, live_ok=...)` after it succeeds
  (`studio/backend/simulated.py`, `history.py`). Domains are `board`, `labels` and `design`.
  `live_ok` must match the edit's own interlock (board edits are refused while energized).
  Energize, E-STOP, clear, simulations and instrument runs are deliberately not undoable.
- **The daemon owns every verdict.** Never accept a PASS/FAIL, a measurement, a "fits" or a limit from a client or a
  project file: compute it, or check it against the results ledger (ADR-005 "Who decides";
  `tests/test_verdict_ownership.py` sweeps every mutating endpoint).
- Long simulations run as jobs with progress and Cancel; don't add a blocking ngspice call to a
  request handler.

### Frontend (`studio/web`)
- Tests sit beside the code (`*.test.ts(x)`) and run against the fake daemon in
  `src/test/fakeBackend.ts` with fixtures in `src/test/fixtures/`.
- **When a daemon response shape changes, regenerate the fixtures**:
  `python studio/web/scripts/capture_fixtures.py`, and commit them. CI runs `--check`.
- Use `components/NumberInput` for every numeric field (a raw `Number(e.target.value)` on a
  controlled input snaps to 0).
- Safety colours (`--color-safety-*`) are locked tokens; themes must not override them.

### Dependencies and versions
- Python: edit `requirements/*.in` (or `studio/backend/requirements.txt`), then run
  `python scripts/lock_python.py` (needs `uv`) and commit the regenerated `.txt` locks.
- npm and Cargo: use `npm install` / `cargo` so the lockfiles update; CI uses `npm ci`.
- GitHub Actions: pin by full commit SHA with the version in a comment; Dependabot bumps them.
  Every job needs a `timeout-minutes`, and new jobs go in the tier that fits
  (`docs/testing/ci.md`); lint workflow edits with `actionlint`.
- The product version is the top-level `VERSION` file. Change it only with
  `python scripts/bump_version.py X.Y.Z`; don't edit version fields by hand. Don't tag or publish
  releases; the maintainer does that.

### Docs and screenshots
- Update `docs/ROADMAP.md`, the relevant ADR and `docs/USER_GUIDE.md` when behaviour or
  scope changes. Supersede an ADR decision with a new section; don't silently rewrite it.
- UI changes include before/after screenshots in the PR. Use Studio's test ids
  (`board-profile`, `bay-card-XX`, `design-place`, `design-evaluate`, ...) to script them with
  Playwright against `./tessera-studio.sh --no-browser`, at 1920x1080.
- Use generic paths in docs (no personal home directories).

## Don'ts
- Don't skip, delete or loosen a failing test to get CI green; fix the cause or explain in the PR.
- Don't change `.github/workflows` permissions to anything broader than `contents: read` without
  saying why in the PR.
- Don't run `pip install --upgrade` on the locked environments; regenerate the lock instead.
