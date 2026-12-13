# Contributing to Tessera

Thanks for helping. Tessera is a one-maintainer hardware and software project; most changes come
in as pull requests written by coding agents and reviewed by the maintainer. The same rules apply
to everyone.

1. **Read [`AGENTS.md`](AGENTS.md).** It has the repo map, the setup and test commands, and the
   house rules (base PRs on `main`, undo recording for new daemon endpoints, fixture
   regeneration, board profiles instead of hard-coded bay counts, dependency locks).
2. **Open an issue first** for anything bigger than a fix, using the issue forms. Design
   decisions go in an ADR under `docs/`.
3. **Branch from `main`** and keep one topic per PR. Don't stack PRs.
4. **Run the tests your change touches** (commands in `AGENTS.md`). Every PR gets a quick Linux
   check that must be green before merge; the full Linux + Windows + installer matrix runs weekly,
   on release tags, by hand, or on a PR labelled `full-ci`. See
   [`docs/testing/ci.md`](docs/testing/ci.md) for what runs when and why.
5. **Fill in the PR template**, including the changelog line, and attach screenshots for UI
   changes.

## Pull request checklist

- [ ] Based on `main`, one topic, no unrelated changes
- [ ] Tests added or updated; the affected suites pass locally
- [ ] Safety interlocks and ERC still refuse what they refused before (or the PR explains why not)
- [ ] New daemon endpoints that change state record undo history
- [ ] Frontend fixtures regenerated if a daemon response changed
- [ ] `CHANGELOG.md` **[Unreleased]** has a line for user-visible changes
- [ ] Docs (README, roadmap, ADRs, user guide) updated if scope or behaviour changed
- [ ] Dependency changes go through the lockfiles (`scripts/lock_python.py`, `npm install`)

## Versions and releases

The product version is in [`VERSION`](VERSION) and follows [SemVer](https://semver.org); while
Tessera is 0.x the minor number is the roadmap phase. `python scripts/bump_version.py X.Y.Z`
updates every package; CI fails if they disagree. Tags and releases are cut by the maintainer.

## Reporting problems

Use the issue forms on GitHub for normal bugs and feature requests. For security vulnerabilities or
anything that could let Studio drive hardware unsafely (an interlock, ERC, sandbox, or E-STOP
bypass), **do not open a public issue** — follow [`SECURITY.md`](SECURITY.md) to report it
privately.
