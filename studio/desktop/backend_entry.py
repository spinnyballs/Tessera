"""Entry point of the bundled Studio daemon that the desktop app starts (issue #69).

PyInstaller freezes this file, ``studio.backend`` and ``virtual_bench`` into one folder
(see ``tessera-backend.spec``). The desktop shell (``src-tauri``) starts it as

    tessera-backend --port 47821 --exit-on-stdin-eof

and loads ``http://127.0.0.1:<port>`` in its window once ``/api/health`` answers.

It also runs unfrozen from the repo root, for trying the shell against a dev checkout:
``python studio/desktop/backend_entry.py --port 47821``.

Simulator lookup, first match wins:

- ngspice: ``NGSPICE_BIN`` if set, else the copy bundled next to this program
  (``ngspice/bin``, Windows builds), else ``ngspice_con`` / ``ngspice`` on PATH.
- iverilog / vvp and yosys: PATH only (the logic analyzer is optional).
"""

from __future__ import annotations

import argparse
import os
import sys
import threading
from pathlib import Path

HOST = "127.0.0.1"


def bundle_root() -> Path:
    """Folder holding the bundled data (``_internal`` in a PyInstaller onedir build)."""
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        return Path(meipass)
    return Path(__file__).resolve().parents[2]  # repo root when unfrozen


def use_bundled_ngspice(root: Path) -> None:
    """Point NGSPICE_BIN at the bundled ngspice unless the user chose one."""
    if os.environ.get("NGSPICE_BIN"):
        return
    bin_dir = root / "ngspice" / "bin"
    for name in ("ngspice_con.exe", "ngspice.exe", "ngspice"):
        exe = bin_dir / name
        if exe.is_file():
            os.environ["NGSPICE_BIN"] = str(exe)
            os.environ["PATH"] = f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}"
            return


def allow_port(port: int) -> None:
    """Add this port's origins to the daemon's locked CORS/Origin allowlist."""
    if "TESSERA_ALLOWED_ORIGINS" in os.environ:
        return
    os.environ["TESSERA_ALLOWED_ORIGINS"] = ",".join(
        [f"http://{HOST}:{port}", f"http://localhost:{port}", "http://127.0.0.1:5173", "http://localhost:5173"]
    )


def exit_when_stdin_closes() -> None:
    """Stop the daemon when the desktop shell goes away, even if it crashed.

    The shell keeps a pipe on our stdin and never writes to it. When the shell exits for any
    reason the pipe closes, ``read`` returns EOF and we exit, so no orphan daemon keeps the port.
    """

    def watch() -> None:
        try:
            while sys.stdin.buffer.read(4096):
                pass
        except (OSError, ValueError):
            pass
        os._exit(0)

    threading.Thread(target=watch, name="stdin-eof-watch", daemon=True).start()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Tessera Studio daemon (desktop build)")
    ap.add_argument("--port", type=int, default=47821)
    ap.add_argument("--exit-on-stdin-eof", action="store_true", help="exit when stdin closes (set by the desktop shell)")
    ap.add_argument("--check", action="store_true", help="print what was found and exit")
    args = ap.parse_args(argv)

    root = bundle_root()
    if not getattr(sys, "frozen", False):
        sys.path.insert(0, str(root))
    use_bundled_ngspice(root)
    allow_port(args.port)

    # Imported late: the backend reads NGSPICE_BIN / TESSERA_* when it loads.
    from studio.backend.app import create_app
    from virtual_bench.spice_sim import _ensure_ngspice

    if args.check:
        import shutil

        try:
            ngspice = _ensure_ngspice()
        except RuntimeError as exc:
            ngspice = f"missing ({exc})"
        dist = root / "studio" / "web" / "dist" / "index.html"
        print(f"bundle root: {root}")
        print(f"web UI:      {'ok' if dist.is_file() else 'missing'} ({dist})")
        print(f"ngspice:     {ngspice}")
        print(f"iverilog:    {shutil.which('iverilog') or 'not on PATH (logic analyzer off)'}")
        return 0

    if args.exit_on_stdin_eof:
        exit_when_stdin_closes()

    import uvicorn

    app = create_app()
    print(f"[tessera] Studio daemon on http://{HOST}:{args.port}", flush=True)
    uvicorn.run(app, host=HOST, port=args.port, log_level="info", access_log=False,
                timeout_graceful_shutdown=3)
    return 0


if __name__ == "__main__":
    sys.exit(main())
