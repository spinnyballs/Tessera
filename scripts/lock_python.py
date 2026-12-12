#!/usr/bin/env python3
"""Regenerate the hash-pinned Python lock files in requirements/ from their .in sources.

    python scripts/lock_python.py            # refresh both locks (keeps existing pins where possible)
    python scripts/lock_python.py --upgrade  # move every package to its newest allowed version

Needs uv (https://docs.astral.sh/uv/, ``pip install uv``). The locks are "universal": one file
covers Linux, Windows and macOS and every Python from 3.10 up, with environment markers where
a package version differs (numpy, scipy and networkx dropped 3.10 in newer releases).
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REQ = ROOT / "requirements"
LOCKS = {"dev.in": "dev.txt", "build.in": "build.txt"}
PYTHON_FLOOR = "3.10"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--upgrade", action="store_true", help="upgrade all pins instead of keeping them")
    args = ap.parse_args()
    uv = shutil.which("uv")
    if not uv:
        raise SystemExit("uv not found: pip install uv")
    for src, out in LOCKS.items():
        cmd = [uv, "pip", "compile", "--universal", "--python-version", PYTHON_FLOOR,
               "--generate-hashes", "--annotation-style", "line", "--quiet",
               "--custom-compile-command", "python scripts/lock_python.py", src, "-o", out]
        if args.upgrade:
            cmd.append("--upgrade")
        print("+", " ".join(cmd[1:]))
        subprocess.run(cmd, cwd=REQ, check=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
