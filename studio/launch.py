#!/usr/bin/env python3
"""One-command launcher for Tessera Studio.

Checks prerequisites, sets up a local virtualenv and the web build when they are
missing or stale, starts the BenchBackend daemon (which also serves the built web
UI), opens the browser and shuts the daemon down cleanly on Ctrl+C.

Run it through ``tessera-studio.sh`` / ``tessera-studio.bat`` at the repo root, or
directly: ``python studio/launch.py [--port 8000] [--no-browser] [--rebuild]``.
Standard library only, so it runs on a bare system Python before any install.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path
from typing import Iterable, List, NoReturn, Optional

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "studio" / "web"
DIST_INDEX = WEB / "dist" / "index.html"
VENV = ROOT / ".venv"
REQUIREMENTS = ROOT / "studio" / "backend" / "requirements.txt"
# virtual-bench runtime deps (virtual-bench/pyproject.toml) that the backend imports.
EXTRA_PY_DEPS = ["numpy", "scipy", "networkx"]
STAMP = VENV / ".tessera-deps"
HOST = "127.0.0.1"
MIN_PY = (3, 10)
MIN_NODE = 20
# Files whose changes mean the web bundle must be rebuilt.
WEB_INPUTS = ["src", "index.html", "vite.config.ts", "tsconfig.json", "package.json", "package-lock.json"]


def say(msg: str) -> None:
    try:
        print(f"[tessera] {msg}", flush=True)
    except OSError:
        # The terminal was closed; still stop the daemon properly. Without this, Python tries to write the
        # same text again on the way out and turns a clean exit into code 120.
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())


def fail(msg: str) -> NoReturn:
    print(f"[tessera] ERROR: {msg}", file=sys.stderr, flush=True)
    sys.exit(1)


# ----------------------------------------------------------------------------
# Prerequisites
# ----------------------------------------------------------------------------

def check_python() -> None:
    if sys.version_info < MIN_PY:
        fail(
            f"Python {MIN_PY[0]}.{MIN_PY[1]}+ is required, this is {sys.version.split()[0]}. "
            "Install it from https://www.python.org/downloads/"
        )
    say(f"Python {sys.version.split()[0]} OK")


def find_tool(*names: str) -> Optional[str]:
    for name in names:
        path = shutil.which(name)
        if path:
            return path
    return None


def check_node() -> str:
    node = find_tool("node")
    npm = find_tool("npm")
    if not node or not npm:
        fail(f"Node.js {MIN_NODE}+ (with npm) is required to build the web UI. Install it from https://nodejs.org/")
    out = subprocess.run([node, "--version"], capture_output=True, text=True).stdout.strip()
    try:
        major = int(out.lstrip("v").split(".")[0])
    except ValueError:
        fail(f"Could not read the Node.js version (got '{out}').")
    if major < MIN_NODE:
        fail(f"Node.js {MIN_NODE}+ is required, found {out}. Install a newer one from https://nodejs.org/")
    say(f"Node.js {out} OK")
    return npm


def check_simulators() -> None:
    """ngspice and iverilog are only needed by the instruments, so missing ones warn, not fail."""
    env_bin = os.environ.get("NGSPICE_BIN")
    if env_bin and os.path.isfile(env_bin):
        ngspice: Optional[str] = env_bin
    else:
        ngspice = find_tool(*([env_bin] if env_bin else []), "ngspice_con", "ngspice")
    if ngspice:
        say(f"ngspice OK ({ngspice})")
    else:
        hint = (
            "download it from https://ngspice.sourceforge.io/download.html and add its bin folder to PATH "
            "(or set NGSPICE_BIN)"
            if os.name == "nt"
            else "install it with your package manager, e.g. 'sudo apt install ngspice' or 'brew install ngspice'"
        )
        say(f"WARNING: ngspice not found. Studio will start, but scope labs and SPICE runs will fail. To fix, {hint}.")
    if not find_tool("iverilog"):
        say("WARNING: iverilog not found. The logic analyzer will be unavailable (everything else works).")


# ----------------------------------------------------------------------------
# Python environment
# ----------------------------------------------------------------------------

def venv_python() -> Path:
    return VENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def deps_fingerprint() -> str:
    h = hashlib.sha256(REQUIREMENTS.read_bytes())
    h.update("\n".join(EXTRA_PY_DEPS).encode())
    return h.hexdigest()


def ensure_venv() -> Path:
    py = venv_python()
    if not py.exists():
        say(f"Creating virtualenv in {VENV.relative_to(ROOT)} ...")
        subprocess.run([sys.executable, "-m", "venv", str(VENV)], check=True)
    fingerprint = deps_fingerprint()
    if STAMP.exists() and STAMP.read_text().strip() == fingerprint:
        say("Python dependencies up to date")
        return py
    say("Installing Python dependencies (first run or requirements changed) ...")
    subprocess.run([str(py), "-m", "pip", "install", "--upgrade", "pip", "-q"], check=True)
    subprocess.run([str(py), "-m", "pip", "install", "-q", "-r", str(REQUIREMENTS), *EXTRA_PY_DEPS], check=True)
    STAMP.write_text(fingerprint)
    return py


# ----------------------------------------------------------------------------
# Web UI build
# ----------------------------------------------------------------------------

def newest_mtime(paths: Iterable[Path]) -> float:
    newest = 0.0
    for p in paths:
        if p.is_dir():
            for f in p.rglob("*"):
                if f.is_file():
                    newest = max(newest, f.stat().st_mtime)
        elif p.exists():
            newest = max(newest, p.stat().st_mtime)
    return newest


def ensure_web_build(npm: str, force: bool) -> None:
    lock = WEB / "package-lock.json"
    installed = WEB / "node_modules" / ".package-lock.json"
    if not installed.exists() or lock.stat().st_mtime > installed.stat().st_mtime:
        say("Installing web dependencies (npm ci) ...")
        subprocess.run([npm, "ci", "--no-audit", "--no-fund"], cwd=WEB, check=True)
        force = True
    if not force and DIST_INDEX.exists():
        if newest_mtime(WEB / p for p in WEB_INPUTS) <= DIST_INDEX.stat().st_mtime:
            say("Web UI build up to date")
            return
    say("Building the web UI (npm run build) ...")
    subprocess.run([npm, "run", "build"], cwd=WEB, check=True)


# ----------------------------------------------------------------------------
# Daemon
# ----------------------------------------------------------------------------

def health(port: int, timeout: float = 1.0) -> Optional[dict]:
    try:
        with urllib.request.urlopen(f"http://{HOST}:{port}/api/health", timeout=timeout) as r:
            return json.loads(r.read().decode())
    except (urllib.error.URLError, OSError, ValueError):
        return None


def port_in_use(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex((HOST, port)) == 0


def open_browser(url: str, enabled: bool) -> None:
    if enabled:
        say(f"Opening {url}")
        webbrowser.open(url)
    else:
        say(f"Studio is at {url}")


#: Seconds uvicorn waits for open connections (a browser tab's WebSocket) before closing them anyway.
GRACEFUL_SHUTDOWN_S = 3


def stop(proc: subprocess.Popen, interrupted: bool = False) -> None:
    """Stop the daemon: let it shut down cleanly (it de-energizes the bench), but never hang.

    After Ctrl+C the daemon got the same Ctrl+C from the console, so on Windows we first give it
    a few seconds to finish on its own: ``terminate()`` there is TerminateProcess, which would skip
    the daemon's safe shutdown. A second Ctrl+C while waiting kills it at once.
    """
    if proc.poll() is not None:
        return
    say("Stopping the Studio daemon ... (Ctrl+C again to force)")
    try:
        if interrupted and os.name == "nt":
            _wait(proc, GRACEFUL_SHUTDOWN_S + 4)
        if proc.poll() is None:
            proc.terminate()
            _wait(proc, 10)
    except KeyboardInterrupt:
        pass
    if proc.poll() is None:
        proc.kill()
        proc.wait()
    say("Stopped.")


def _wait(proc: subprocess.Popen, seconds: float) -> None:
    """Wait for the process in short steps: a blocking ``wait()`` on Windows ignores Ctrl+C."""
    deadline = time.monotonic() + seconds
    while proc.poll() is None and time.monotonic() < deadline:
        time.sleep(0.2)


def _interrupt(signum: int, _frame: object) -> None:
    raise KeyboardInterrupt


def run_daemon(py: Path, port: int, browser: bool, slow_sim: Optional[float] = None) -> int:
    url = f"http://{HOST}:{port}"
    if port_in_use(port):
        info = health(port)
        if info and info.get("status") == "ok":
            say(f"Studio is already running on port {port}.")
            if slow_sim:
                say("--slow-sim only applies to a fresh start: stop the running Studio (Ctrl+C) and launch again.")
            open_browser(url, browser)
            return 0
        fail(f"Port {port} is in use by another program. Close it, or pick another port with --port.")

    env = os.environ.copy()
    if port != 8000 and "TESSERA_ALLOWED_ORIGINS" not in env:
        # The daemon's locked origin allowlist covers :8000 and Vite :5173; add the custom port.
        env["TESSERA_ALLOWED_ORIGINS"] = ",".join(
            [f"http://127.0.0.1:{port}", f"http://localhost:{port}", "http://127.0.0.1:5173", "http://localhost:5173"]
        )
    if slow_sim:
        env["TESSERA_SIM_DELAY_S"] = f"{slow_sim:g}"
        say(f"Slow-sim test mode: every ngspice run in a long job waits {slow_sim:g} s first (for trying Cancel).")
    cmd: List[str] = [
        str(py), "-m", "studio.backend.serve", "--port", str(port),
    ]
    say(f"Starting the Studio daemon on {url} ...")
    proc = subprocess.Popen(cmd, cwd=ROOT, env=env)
    # Closing the terminal or a plain `kill` also shuts the daemon down, not just Ctrl+C.
    for sig in ("SIGTERM", "SIGHUP", "SIGBREAK"):
        if hasattr(signal, sig):
            signal.signal(getattr(signal, sig), _interrupt)
    try:
        deadline = time.monotonic() + 60
        while health(port) is None:
            if proc.poll() is not None:
                fail(f"The daemon exited during startup (code {proc.returncode}). See the log above.")
            if time.monotonic() > deadline:
                stop(proc)
                fail("The daemon did not answer /api/health within 60 s.")
            time.sleep(0.3)
        open_browser(url, browser)
        say("Studio is running. Press Ctrl+C to stop.")
        # Poll rather than proc.wait(): on Windows a blocking wait() doesn't see Ctrl+C until the
        # daemon has exited, so the launcher could never step in if the daemon hung on shutdown.
        while proc.poll() is None:
            time.sleep(0.3)
        return proc.returncode
    except KeyboardInterrupt:
        stop(proc, interrupted=True)
        return 0
    finally:
        stop(proc)


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Start Tessera Studio and open it in the browser.")
    ap.add_argument("--port", type=int, default=int(os.environ.get("TESSERA_PORT", "8000")))
    ap.add_argument("--no-browser", action="store_true", help="don't open a browser tab")
    ap.add_argument("--rebuild", action="store_true", help="force a fresh web UI build")
    ap.add_argument("--check", action="store_true", help="only check prerequisites and set up, don't start")
    ap.add_argument(
        "--slow-sim", type=float, nargs="?", const=3.0, default=None, metavar="SECONDS",
        help="test aid: wait SECONDS (default 3) before each ngspice run of a long job, so Cancel can be tried",
    )
    args = ap.parse_args(argv)

    check_python()
    npm = check_node()
    check_simulators()
    try:
        py = ensure_venv()
        ensure_web_build(npm, args.rebuild)
    except subprocess.CalledProcessError as exc:
        fail(f"Setup step failed: {' '.join(map(str, exc.cmd))} (exit {exc.returncode})")
    if args.check:
        say("Setup OK.")
        return 0
    return run_daemon(py, args.port, not args.no_browser, args.slow_sim)


if __name__ == "__main__":
    sys.exit(main())
