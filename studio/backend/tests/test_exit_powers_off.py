"""Every way of closing Studio switches the bench off, and does it before anything else.

These tests start the real daemon in its own process, energize a preset and then close it the way a
person or the operating system would. ``TESSERA_LOG_FILE`` is the witness: the daemon writes one line
when the rails go off on shutdown, and that line is the only thing left once the process is gone.
"""

from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Iterator, List, Optional

import pytest

ROOT = Path(__file__).resolve().parents[3]
HOST = "127.0.0.1"
OFF = "bench de-energized"
SLOW_SIM = {"TESSERA_SIM_DELAY_S": "60"}
WINDOWS = sys.platform == "win32"
posix_only = pytest.mark.skipif(WINDOWS, reason="POSIX signals and terminals")


def _free_port() -> int:
    with socket.socket() as s:
        s.bind((HOST, 0))
        return int(s.getsockname()[1])


class Studio:
    """One Studio process (daemon or launcher) with an energized bench."""

    def __init__(self, tmp: Path, args: List[str], port: int, **popen: Any) -> None:
        self.port = port
        self.log = tmp / "daemon.log"
        env = {k: v for k, v in os.environ.items() if not k.startswith("TESSERA_") and k != "PYTHONUNBUFFERED"}
        env.update(
            TESSERA_LOG_FILE=str(self.log),
            TESSERA_CALIBRATION_DIR=str(tmp / "calibration"),
            TESSERA_RESULTS_LEDGER=str(tmp / "results.ledger"),
            TESSERA_ALLOWED_ORIGINS=f"http://{HOST}:{port}",
            **popen.pop("env", {}),
        )
        popen.setdefault("stdout", subprocess.DEVNULL)
        popen.setdefault("stderr", subprocess.DEVNULL)
        self.proc = subprocess.Popen([sys.executable, *args], cwd=ROOT, env=env, **popen)

    def call(self, path: str, body: Optional[dict] = None, timeout: float = 60) -> dict:
        req = urllib.request.Request(
            f"http://{HOST}:{self.port}{path}",
            data=None if body is None else json.dumps(body).encode(),
            headers={"Content-Type": "application/json", "Origin": f"http://{HOST}:{self.port}"},
        )
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read())

    def energize(self) -> None:
        deadline = time.monotonic() + 60
        while True:
            try:
                self.call("/api/health", timeout=2)
                break
            except OSError:
                assert self.proc.poll() is None, f"Studio exited during startup ({self.proc.returncode})"
                assert time.monotonic() < deadline, "Studio did not start"
                time.sleep(0.2)
        self.call("/api/presets/opamp_feedback_lab", {})
        self.call("/api/energize", {})
        assert self.call("/api/state")["power_enabled"] is True
        assert OFF not in self.log.read_text(encoding="utf-8")

    def start_long_simulation(self) -> None:
        """Leave a request running that will not finish by itself (needs ``SLOW_SIM`` in ``env``)."""
        deck = "* t\nV1 a 0 1\nR1 a 0 1k\n.tran 1u 1m\n.end\n"

        def request() -> None:
            try:
                self.call("/api/spice/run", {"deck_name": "t.cir", "files": {"t.cir": deck}}, timeout=90)
            except OSError:
                pass  # the daemon went away, as these tests want

        threading.Thread(target=request, daemon=True).start()
        deadline = time.monotonic() + 10
        while not self.call("/api/state")["sim_busy"]:
            assert time.monotonic() < deadline, "the simulation did not start"
            time.sleep(0.05)

    def seconds_until_off(self, timeout: float) -> float:
        t0 = time.monotonic()
        while time.monotonic() - t0 < timeout:
            if OFF in self.log.read_text(encoding="utf-8"):
                return time.monotonic() - t0
            time.sleep(0.02)
        pytest.fail(f"The bench was still energized {timeout:g} s after Studio was closed.")


@pytest.fixture
def start(tmp_path: Path) -> Iterator[Any]:
    running: List[Studio] = []

    def _start(args: List[str], port: int, **popen: Any) -> Studio:
        s = Studio(tmp_path, args, port, **popen)
        running.append(s)
        s.energize()
        return s

    yield _start
    for s in running:
        if s.proc.poll() is None:
            s.proc.kill()
        s.proc.wait(10)


def _desktop(start: Any, **popen: Any) -> Studio:
    """The daemon as the desktop app starts it."""
    port = _free_port()
    return start(["studio/desktop/backend_entry.py", "--port", str(port), "--exit-on-stdin-eof"], port,
                 stdin=subprocess.PIPE, **popen)


def _launched(start: Any, **popen: Any) -> Studio:
    """Studio as ``tessera-studio.sh`` / ``.bat`` runs it once the set-up steps are done."""
    port = _free_port()
    code = (
        "import sys, pathlib; from studio import launch; "
        f"sys.exit(launch.run_daemon(pathlib.Path(sys.executable), {port}, browser=False))"
    )
    return start(["-c", code], port, **popen)


def test_closing_the_desktop_app_powers_off(start: Any) -> None:
    s = _desktop(start)
    s.proc.stdin.close()
    s.seconds_until_off(3)
    assert s.proc.wait(10) == 0


def test_power_goes_off_before_waiting_for_a_running_simulation(start: Any) -> None:
    # The desktop app kills the daemon a few seconds after closing it, so power cannot wait its turn
    # behind a request that is still running.
    s = _desktop(start, env=SLOW_SIM)
    s.start_long_simulation()
    s.proc.stdin.close()
    assert s.seconds_until_off(10) < 1.0
    assert s.proc.wait(15) == 0  # and the simulation does not keep the daemon alive


@posix_only
def test_closing_the_terminal_powers_off(start: Any) -> None:
    import pty

    master, slave = pty.openpty()

    def own_terminal() -> None:
        import fcntl
        import termios

        os.setsid()
        fcntl.ioctl(slave, termios.TIOCSCTTY, 0)

    s = _launched(start, stdin=slave, stdout=slave, stderr=slave, preexec_fn=own_terminal)
    os.close(slave)
    os.close(master)  # the terminal window is gone: the kernel hangs up on everything in it
    s.seconds_until_off(5)
    assert s.proc.wait(20) == 0
    with pytest.raises(OSError):
        s.call("/api/health", timeout=2)  # and no daemon is left behind


@posix_only
def test_an_impatient_second_ctrl_c_still_powers_off(start: Any) -> None:
    # While a request is still running, a second Ctrl+C tells the web server to skip its orderly shutdown.
    s = _launched(start, start_new_session=True, env=SLOW_SIM)
    s.start_long_simulation()
    os.killpg(s.proc.pid, signal.SIGINT)
    time.sleep(0.6)
    os.killpg(s.proc.pid, signal.SIGINT)
    s.seconds_until_off(5)


def test_a_stuck_event_loop_does_not_keep_the_bench_on(tmp_path: Path) -> None:
    # A request handler that never yields: the server cannot run its own shutdown any more.
    witness = tmp_path / "off"
    port = _free_port()
    code = f"""
import time
from fastapi import FastAPI
from studio.backend import serve
app = FastAPI()
async def power_off():
    open({str(witness)!r}, "w").close()
app.state.power_off = power_off
@app.get("/stuck")
async def stuck():
    print("stuck", flush=True)
    time.sleep(60)
serve.EXIT_S = 0.5
raise SystemExit(serve.serve(app, {port}, stop_on_stdin_eof=True))
"""
    proc = subprocess.Popen([sys.executable, "-c", code], cwd=ROOT, stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    try:
        def visit() -> None:
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline:
                try:
                    urllib.request.urlopen(f"http://{HOST}:{port}/stuck", timeout=60)
                except (ConnectionRefusedError, urllib.error.URLError):
                    time.sleep(0.1)
                except OSError:
                    return

        threading.Thread(target=visit, daemon=True).start()
        while proc.stdout.readline().strip() != "stuck":
            assert proc.poll() is None
        proc.stdin.close()
        assert proc.wait(10) == 0
        assert witness.exists()
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait(10)


@pytest.mark.skipif(not WINDOWS, reason="Windows console windows")
def test_closing_the_console_window_powers_off(start: Any) -> None:
    s = _launched(start, creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0))
    # Another process has to press the X: this one must keep its own console.
    close_window = f"""
import ctypes
k, u = ctypes.windll.kernel32, ctypes.windll.user32
k.GetConsoleWindow.restype = ctypes.c_void_p
u.PostMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p]
k.FreeConsole()
assert k.AttachConsole({s.proc.pid}), "no console to attach to"
window = k.GetConsoleWindow()
assert window, "the console has no window"
assert u.PostMessageW(window, 0x0010, None, None), "WM_CLOSE was refused"
"""
    subprocess.run([sys.executable, "-c", close_window], check=True, timeout=30)
    s.seconds_until_off(5)


def test_an_energize_request_already_waiting_cannot_leave_the_bench_on() -> None:
    # It can be waiting its turn when Studio closes and run just after the power went off. Lifespan is
    # off here because a second Ctrl+C skips it.
    import asyncio
    from types import SimpleNamespace

    import uvicorn

    from studio.backend.serve import StudioServer

    bench = {"on": True}

    async def scenario() -> None:
        waiting, off_once = asyncio.Event(), asyncio.Event()

        async def power_off() -> None:
            bench["on"] = False
            off_once.set()

        async def app(scope: Any, receive: Any, send: Any) -> None:
            waiting.set()
            await off_once.wait()
            bench["on"] = True
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b""})

        app.state = SimpleNamespace(power_off=power_off)  # type: ignore[attr-defined]
        port = _free_port()
        server = StudioServer(uvicorn.Config(app, host=HOST, port=port, lifespan="off", log_config=None), app)
        running = asyncio.create_task(server._serve())
        while not server.started:
            await asyncio.sleep(0.01)
        _, writer = await asyncio.open_connection(HOST, port)
        writer.write(b"POST /api/energize HTTP/1.1\r\nHost: x\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
        await asyncio.wait_for(waiting.wait(), 5)
        server.should_exit = True
        await asyncio.wait_for(running, 10)
        writer.close()

    asyncio.run(scenario())
    assert bench["on"] is False
