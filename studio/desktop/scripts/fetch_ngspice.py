#!/usr/bin/env python3
"""Download the official ngspice Windows build and unpack the parts Studio needs (issue #69).

Puts ``bin/``, ``lib/``, ``share/`` and the license into ``studio/desktop/build/ngspice``,
which ``tessera-backend.spec`` bundles as ``ngspice/``. The download is pinned by version and
SHA-256, and cached in ``studio/desktop/build/downloads``.

Needs ``py7zr`` (``pip install py7zr``). Usage: ``python fetch_ngspice.py [--dest DIR]``.
"""

from __future__ import annotations

import argparse
import hashlib
import shutil
import sys
import urllib.request
from pathlib import Path

VERSION = "47"
ARCHIVE = f"ngspice-{VERSION}_64.7z"
URL = f"https://downloads.sourceforge.net/project/ngspice/ng-spice-rework/{VERSION}/{ARCHIVE}"
SHA256 = "59225971bd68cdd1199443649aa4615a9e6d684933f205ab49006a3942518f5a"
KEEP = ("Spice64/bin/", "Spice64/lib/", "Spice64/share/", "Spice64/docs/COPYING")

DESKTOP = Path(__file__).resolve().parents[1]


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def download(dest: Path) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.is_file() and sha256(dest) == SHA256:
        print(f"[ngspice] cached {dest.name}")
        return dest
    print(f"[ngspice] downloading {URL}")
    req = urllib.request.Request(URL, headers={"User-Agent": "tessera-build"})
    with urllib.request.urlopen(req, timeout=300) as r, dest.open("wb") as fh:
        shutil.copyfileobj(r, fh)
    got = sha256(dest)
    if got != SHA256:
        dest.unlink()
        raise SystemExit(f"[ngspice] checksum mismatch for {ARCHIVE}: got {got}, want {SHA256}")
    return dest


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--dest", type=Path, default=DESKTOP / "build" / "ngspice")
    args = ap.parse_args()
    try:
        import py7zr
    except ImportError:
        raise SystemExit("[ngspice] needs py7zr: pip install py7zr")

    archive = download(DESKTOP / "build" / "downloads" / ARCHIVE)
    stage = args.dest.parent / "ngspice-unpack"
    shutil.rmtree(stage, ignore_errors=True)
    with py7zr.SevenZipFile(archive) as z:
        wanted = [n for n in z.getnames() if n.startswith(KEEP)]
        z.extract(path=stage, targets=wanted)
    shutil.rmtree(args.dest, ignore_errors=True)
    shutil.move(str(stage / "Spice64"), str(args.dest))
    shutil.rmtree(stage, ignore_errors=True)
    (args.dest / "docs" / "COPYING").replace(args.dest / "COPYING")
    shutil.rmtree(args.dest / "docs", ignore_errors=True)
    exe = args.dest / "bin" / "ngspice_con.exe"
    if not exe.is_file():
        raise SystemExit(f"[ngspice] {exe} missing after unpack")
    print(f"[ngspice] ngspice {VERSION} ready in {args.dest}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
