#!/usr/bin/env python3
"""Build everything the desktop app bundles, before ``tauri build`` packs it (issue #69).

1. the web UI (``studio/web/dist``), unless ``--skip-web``,
2. on Windows, the pinned ngspice build (``fetch_ngspice.py``),
3. the frozen daemon with PyInstaller (``tessera-backend.spec``), into
   ``studio/desktop/build/backend/tessera-backend/``, which ``tauri.conf.json`` ships as
   the app's ``backend/`` resource folder.

Run it with the Python that has the backend's dependencies plus ``pyinstaller`` (and ``py7zr``
on Windows). ``npm run build`` in ``studio/desktop`` calls it through Tauri's beforeBuildCommand.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

DESKTOP = Path(__file__).resolve().parents[1]
ROOT = DESKTOP.parents[1]
WEB = ROOT / "studio" / "web"
BUILD = DESKTOP / "build"


def run(cmd: list[str], cwd: Path) -> None:
    print(f"[build] {' '.join(cmd)}  (in {cwd.relative_to(ROOT) if cwd != ROOT else '.'})", flush=True)
    subprocess.run(cmd, cwd=cwd, check=True)


def ensure_build_deps() -> None:
    """Install PyInstaller (and py7zr on Windows, and the daemon's own deps) into this Python if missing."""
    import importlib.util

    need = []
    if importlib.util.find_spec("PyInstaller") is None:
        need.append("pyinstaller>=6.10")
    if sys.platform == "win32" and importlib.util.find_spec("py7zr") is None:
        need.append("py7zr")
    if importlib.util.find_spec("fastapi") is None or importlib.util.find_spec("networkx") is None:
        need += ["-r", str(ROOT / "studio" / "backend" / "requirements.txt"), "numpy", "networkx"]
    if need:
        run([sys.executable, "-m", "pip", "install", "--disable-pip-version-check", *need], ROOT)


def main() -> int:
    ap = argparse.ArgumentParser(description="Build the bundled Studio daemon for the desktop app")
    ap.add_argument("--skip-web", action="store_true", help="reuse the existing studio/web/dist")
    args = ap.parse_args()

    if not args.skip_web:
        npm = shutil.which("npm")
        if not npm:
            raise SystemExit("[build] npm not found (Node.js 20+ is needed to build the web UI)")
        if not (WEB / "node_modules").is_dir():
            run([npm, "ci", "--no-audit", "--no-fund"], WEB)
        run([npm, "run", "build"], WEB)

    ensure_build_deps()
    if sys.platform == "win32":
        run([sys.executable, str(DESKTOP / "scripts" / "fetch_ngspice.py")], ROOT)

    run(
        [
            sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean",
            "--distpath", str(BUILD / "backend"), "--workpath", str(BUILD / "pyinstaller"),
            str(DESKTOP / "tessera-backend.spec"),
        ],
        ROOT,
    )
    exe = BUILD / "backend" / "tessera-backend" / ("tessera-backend.exe" if sys.platform == "win32" else "tessera-backend")
    run([str(exe), "--check"], ROOT)
    return 0


if __name__ == "__main__":
    sys.exit(main())
