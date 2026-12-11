# PyInstaller spec for the bundled Studio daemon (issue #69).
# Build with:  python studio/desktop/scripts/build_backend.py   (runs PyInstaller with this spec)
# Output:      studio/desktop/build/backend/tessera-backend/   (one folder, copied into the app)
# -*- mode: python ; coding: utf-8 -*-
import os
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules

DESKTOP = Path(SPECPATH).resolve()
ROOT = DESKTOP.parents[1]
WEB_DIST = ROOT / "studio" / "web" / "dist"
RTL = ROOT / "virtual-bench" / "rtl"
# Filled by scripts/fetch_ngspice.py on Windows; absent on Linux (the .deb depends on ngspice).
NGSPICE = Path(os.environ.get("TESSERA_NGSPICE_DIR", DESKTOP / "build" / "ngspice"))

if not (WEB_DIST / "index.html").is_file():
    raise SystemExit(f"{WEB_DIST} is missing: run 'npm run build' in studio/web first")

# Data keeps its repo-relative path, so studio/backend finds web/dist and virtual-bench/rtl
# through the same Path(__file__).parents[...] lookups it uses in a checkout.
datas = [
    (str(WEB_DIST), "studio/web/dist"),
    (str(RTL / "fpga_crossbar.v"), "virtual-bench/rtl"),
    (str(RTL / "tb_fpga_crossbar.v"), "virtual-bench/rtl"),
]
if sys.platform == "win32" and (NGSPICE / "bin" / "ngspice_con.exe").is_file():
    datas.append((str(NGSPICE), "ngspice"))

hiddenimports = (
    collect_submodules("studio.backend", filter=lambda m: ".tests" not in m)
    + collect_submodules("virtual_bench")
    + collect_submodules("uvicorn")
)

# scipy: nothing in studio/backend or virtual_bench imports it, and the networkx calls used
# (DiGraph, SCCs, condensation, topological_sort) are pure Python. Saves ~70 MB.
a = Analysis(
    [str(DESKTOP / "backend_entry.py")],
    pathex=[str(ROOT), str(ROOT / "virtual-bench")],
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=["scipy", "tkinter", "matplotlib", "pytest", "IPython", "pandas", "PIL"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="tessera-backend",
    console=True,  # the shell starts it with CREATE_NO_WINDOW, so no console shows
    upx=False,
)
coll = COLLECT(exe, a.binaries, a.datas, name="tessera-backend", upx=False)
