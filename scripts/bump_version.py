#!/usr/bin/env python3
"""Keep Tessera's one product version (the top-level ``VERSION`` file) in every place that needs it.

    python scripts/bump_version.py --check   # CI: fail if any file disagrees with VERSION
    python scripts/bump_version.py           # write VERSION into every file below
    python scripts/bump_version.py 0.12.0    # set a new version, then write it everywhere

The version follows SemVer (https://semver.org). While Tessera is 0.x, the minor number is the
roadmap phase: 0.11.x is phase 0.11. Bumping the version does not tag or release anything; add
the matching ``CHANGELOG.md`` section in the same PR.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VERSION_FILE = ROOT / "VERSION"
SEMVER = re.compile(r"^\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?$")
V = r"\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?"

# (file, pattern with the version as group 2, how many matches must exist)
TARGETS: list[tuple[str, str, int]] = [
    ("virtual-bench/pyproject.toml", rf'(?m)^(version = ")({V})(")', 1),
    ("studio/backend/app.py", rf'(version=")({V})(")', 1),
    ("studio/web/package.json", rf'(?m)^(  "version": ")({V})(")', 1),
    # package-lock.json: the top-level "version" and the root package's "version" (the first two).
    ("studio/web/package-lock.json", rf'(?s)\A(\{{\s*"name": "[^"]+",\s*"version": ")({V})(")', 1),
    ("studio/web/package-lock.json", rf'(?s)("packages": \{{\s*"": \{{\s*"name": "[^"]+",\s*"version": ")({V})(")', 1),
    ("studio/desktop/package.json", rf'(?m)^(  "version": ")({V})(")', 1),
    ("studio/desktop/package-lock.json", rf'(?s)\A(\{{\s*"name": "[^"]+",\s*"version": ")({V})(")', 1),
    ("studio/desktop/package-lock.json", rf'(?s)("packages": \{{\s*"": \{{\s*"name": "[^"]+",\s*"version": ")({V})(")', 1),
    ("studio/desktop/src-tauri/tauri.conf.json", rf'(?m)^(  "version": ")({V})(")', 1),
    ("studio/desktop/src-tauri/Cargo.toml", rf'(?m)\A(\[package\]\s*name = "[^"]+"\s*version = ")({V})(")', 1),
    ("studio/desktop/src-tauri/Cargo.lock", rf'(name = "tessera-studio"\nversion = ")({V})(")', 1),
]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("version", nargs="?", help="new version to set (default: keep VERSION)")
    ap.add_argument("--check", action="store_true", help="only check, change nothing")
    args = ap.parse_args()

    if args.version:
        if args.check:
            ap.error("--check takes no version")
        if not SEMVER.match(args.version):
            ap.error(f"not a SemVer version: {args.version}")
        VERSION_FILE.write_text(args.version + "\n", encoding="utf-8")
    want = VERSION_FILE.read_text(encoding="utf-8").strip()
    if not SEMVER.match(want):
        raise SystemExit(f"VERSION holds {want!r}, which is not a SemVer version")

    problems: list[str] = []
    for rel, pattern, count in TARGETS:
        path = ROOT / rel
        text = path.read_text(encoding="utf-8")
        found = list(re.finditer(pattern, text))
        if len(found) != count:
            problems.append(f"{rel}: expected {count} version field(s) matching the pattern, found {len(found)}")
            continue
        have = found[0].group(2)
        if have == want:
            continue
        if args.check:
            problems.append(f"{rel}: {have} (VERSION says {want})")
        else:
            path.write_text(re.sub(pattern, lambda m: m.group(1) + want + m.group(3), text), encoding="utf-8", newline="")
            print(f"{rel}: {have} -> {want}")

    if problems:
        print("Version check failed. Run `python scripts/bump_version.py` to sync:", file=sys.stderr)
        for p in problems:
            print("  " + p, file=sys.stderr)
        return 1
    print(f"All {len(TARGETS)} version fields are {want}" if args.check else f"Version {want} written")
    return 0


if __name__ == "__main__":
    sys.exit(main())
