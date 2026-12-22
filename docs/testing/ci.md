# CI policy: what runs when

Tessera's repo is private, so every GitHub Actions minute comes out of the maintainer's GitHub
Pro allowance: **$18 of runner time a month**, where a standard Linux runner costs $0.006 a minute
and a Windows runner $0.010 a minute, and each job is rounded up to a whole minute
([GitHub's runner pricing](https://docs.github.com/en/billing/reference/actions-runner-pricing)).
Beyond the allowance there is a small paid budget. Dependabot's own update jobs are free; the CI
runs on its pull requests are not.

On 2026-12-13 the allowance ran out. From 1 to 13 December CI used about 1,935 Linux and 709
Windows minutes (about $18.70), $11.90 of it on 13 December alone, because every PR push and
every merge to `main` ran the whole matrix: two Linux Python versions, the FPGA PnR gate,
Windows unit tests, and Windows and Linux desktop installers. That is about 24 Linux and 14
Windows minutes (about $0.28) per push, with 18 or so agent PRs a day.

So CI now has two tiers.

## Tier 1: PR checks (every PR, cheap)

Workflow: [`.github/workflows/pr-checks.yml`](../../.github/workflows/pr-checks.yml), one job,
**quick checks (Linux, Python 3.12)**.

- Runs on every push to a **non-draft** PR into `main`, and again when a draft is marked ready.
- **Doesn't start at all** when the PR changes only docs: `docs/**` (except `docs/designs/**`,
  which the tests load), any `*.md`, `LICENSE`, issue templates or `dependabot.yml`.
- Runs **only the parts the change touches** ([`.github/scripts/ci-changes.sh`](../../.github/scripts/ci-changes.sh)):
  - Python part: `virtual-bench`, `studio/backend` and `breadboard-check` pytest plus the frontend-fixture check,
    when anything outside `studio/web` and the docs changes.
  - Web part: ESLint, Prettier, typecheck, Vite build and Vitest, when `studio/web` changes.
  - Both, when `.github/`, `VERSION`, the fixtures or the fixture script change.
  - The version check (`bump_version.py --check`) always runs; it takes a second.
- Skips what costs most and breaks least: Python 3.10, Windows, Yosys synthesis and the nextpnr
  timing gate (`test_p04`, `test_p07`), and the desktop installers. Slow simulations are skipped
  as before (they need `--run-slow` / `TESSERA_SLOW_SPICE=1`).
- A new push to the same PR cancels the run in progress.

Dependabot PRs get the same job; most of them only touch `studio/web`, so they run just the web
part. Dependabot version updates are now **monthly** instead of weekly
([`.github/dependabot.yml`](../../.github/dependabot.yml)); security updates still arrive as soon as
an advisory is published.

## Tier 2: Full CI (the whole matrix, on demand)

Workflow: [`.github/workflows/ci.yml`](../../.github/workflows/ci.yml), **Full CI**: Linux on
Python 3.10 and 3.12 with Yosys and the nextpnr timing gate, Windows unit tests against the
bundled ngspice 47, coverage reports, and the desktop installers (it calls
[`desktop.yml`](../../.github/workflows/desktop.yml)).

It runs:

| Trigger | How |
|---|---|
| **Weekly** | Mondays 03:17 UTC, only if `main` has moved since the last weekly run |
| **Release** | pushing a `v*` tag |
| **By hand** | Actions > Full CI > Run workflow, on `main` or any branch |
| **On a PR** | add the **`full-ci`** label; it then runs on every push while the label stays. Remove the label to stop. |

Use the `full-ci` label for PRs that are likely to break on Windows or in packaging: subprocess,
path, temp-file or encoding changes in the twin or daemon, ngspice invocation, the launcher,
dependency lock changes, and anything the release depends on. On a PR without the label, Full CI
shows up as a run whose jobs were all skipped; skipped jobs cost nothing.

The **Studio desktop app** workflow also runs by itself on non-draft PRs that change
`studio/desktop/**`, `requirements/build.*` or the workflow file, and by hand.

Merges to `main` don't start any run: the PR was checked just before, and the weekly Full CI
catches anything two PRs break together. If `main` needs checking sooner, run Full CI by hand.

## Getting installers

Installers are no longer built for every `main` commit. Take `tessera-studio-windows` (or
`-linux`) from the latest green **Full CI** run, or start **Studio desktop app** by hand on `main`
(Actions > Studio desktop app > Run workflow) and download it from that run.

## Cost estimate

Measured per-job times from 280 runs between 1 and 13 December; the quick-job time is an estimate
until it has run a few times.

| | Before | After |
|---|---|---|
| Code PR push | ~24 Linux + ~14 Windows min, ~$0.28 | ~6-7 Linux min (web-only ~3), ~$0.04 |
| Docs-only PR push (about 40 % of PRs) | same as code, ~$0.28 | nothing |
| Merge to `main` | ~$0.28 | nothing |
| Full CI | every push | weekly if `main` changed, ~$0.30 a run |
| Day at the 12-13 December pace (~27 PR pushes, ~18 merges) | ~$12 | ~$0.70 |
| Month at that pace | ~$360 (well past the allowance) | ~$21 |
| Month at the 9-11 December pace (~15 PR pushes a day) | ~$200 | ~$11 |

That's about 95 % less. At the heaviest pace the PR checks alone still slightly exceed the $18
allowance; if that keeps up, the next levers are opening agent PRs as drafts while they iterate,
and adding the `full-ci` label sparingly.

## Every job has a timeout

No job can hang to GitHub's 6-hour default: quick checks 15 min, Linux Full CI jobs 20 min (10
for the web job), Windows 25 min, desktop installers 30 min, the weekly gate 2 min. The typical
times are 2-9 minutes.

## Checking workflow changes

Lint workflow edits locally with [actionlint](https://github.com/rhysd/actionlint) before
pushing (config in [`.github/actionlint.yaml`](../../.github/actionlint.yaml)):

```bash
actionlint            # from the repo root; also runs shellcheck on run: scripts if installed
```
