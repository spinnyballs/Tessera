"""Run the Studio daemon so that every way of stopping it switches the bench off first.

    python -m studio.backend.serve --port 8000

The launcher and the desktop app both start the daemon through :func:`serve`. A plain
``python -m uvicorn studio.backend.app:app`` also works for development, but it only powers off at the
very end of an orderly shutdown, which is too late or never when:

- a request is still running (uvicorn waits for it first),
- Ctrl+C is pressed twice (uvicorn then skips the shutdown hook),
- the terminal is closed (SIGHUP on Linux and macOS, a console event on Windows; uvicorn handles neither),
- the desktop app closes its pipe and gives the daemon a few seconds to go.

Here the order is always: bench off, then connections, then exit. None of this helps if the process is
killed outright or the computer loses power. Only a watchdog on the board can cover that.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import signal
import sys
import threading
from types import FrameType
from typing import Any, List, Optional

import uvicorn

from studio.backend.logs import get_logger

HOST = "127.0.0.1"
#: Seconds to wait for open connections (a browser tab's WebSocket) once the bench is off.
GRACEFUL_SHUTDOWN_S = 3
#: If the event loop has not switched the bench off by then, the watchdog thread does it.
POWER_OFF_S = 1.0
#: The process ends this long after the bench is off, whatever is still running.
EXIT_S = 8.0

log = get_logger("serve")


class StudioServer(uvicorn.Server):
    """uvicorn, with the bench switched off before the first step of its shutdown."""

    def __init__(self, config: uvicorn.Config, app: Any) -> None:
        super().__init__(config)
        self._app = app
        self._stopping = threading.Lock()
        self.bench_off = threading.Event()

    def request_stop(self) -> None:
        """Stop the daemon. Safe from any thread and from a signal handler; returns at once."""
        self.should_exit = True
        if self._stopping.acquire(blocking=False):
            threading.Thread(target=self._watchdog, name="stop-watchdog", daemon=True).start()

    def handle_exit(self, sig: int, frame: Optional[FrameType]) -> None:
        super().handle_exit(sig, frame)
        self.request_stop()

    async def shutdown(self, sockets: Optional[list] = None) -> None:
        await self._switch_off()
        await super().shutdown(sockets=sockets)
        await self._switch_off()  # again, for a request that was waiting to energize when we stopped

    async def _switch_off(self) -> None:
        await self._app.state.power_off()
        self.bench_off.set()

    def _watchdog(self) -> None:
        if not self.bench_off.wait(POWER_OFF_S):
            log.warning("The daemon is busy; switching the bench off from the watchdog.")
            asyncio.run(self._switch_off())
        threading.Event().wait(EXIT_S)
        log.warning("The daemon did not stop within %g s; ending it now.", EXIT_S)
        last = threading.Thread(target=lambda: asyncio.run(self._switch_off()), daemon=True)
        last.start()
        last.join(POWER_OFF_S)  # a driver that hangs must not keep the process alive
        os._exit(0)


def _stop_when_terminal_closes(server: StudioServer) -> None:
    if sys.platform == "win32":
        _stop_when_console_closes(server)
    elif signal.getsignal(signal.SIGHUP) is not signal.SIG_IGN:  # ignored means nohup: keep running
        signal.signal(signal.SIGHUP, server.handle_exit)


#: SetConsoleCtrlHandler events that end the process when the handler returns: close, log off, shut down.
_CONSOLE_CLOSING = (2, 5, 6)


def _stop_when_console_closes(server: StudioServer) -> None:
    """Windows ends the process as soon as the handler returns (or after about 5 s), so wait in it."""
    import ctypes

    @ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_uint)  # type: ignore[attr-defined,misc]
    def on_event(event: int) -> int:
        if event not in _CONSOLE_CLOSING:
            return 0  # Ctrl+C and Ctrl+Break stay with uvicorn
        server.request_stop()
        server.bench_off.wait(4)
        return 1

    server.console_handler = on_event  # type: ignore[attr-defined]  # Windows keeps only the raw pointer
    ctypes.windll.kernel32.SetConsoleCtrlHandler(on_event, 1)  # type: ignore[attr-defined]


def serve(app: Any, port: int, *, access_log: bool = True, stop_on_stdin_eof: bool = False) -> int:
    """Run ``app`` until it is told to stop; returns the process exit code."""
    config = uvicorn.Config(app, host=HOST, port=port, log_level="info", access_log=access_log,
                            timeout_graceful_shutdown=GRACEFUL_SHUTDOWN_S)
    server = StudioServer(config, app)
    _stop_when_terminal_closes(server)
    if stop_on_stdin_eof:
        threading.Thread(target=_wait_for_stdin_eof, args=(server,), name="stdin-eof-watch", daemon=True).start()
    try:
        server.run()
    except KeyboardInterrupt:
        pass  # uvicorn raises Ctrl+C again after its shutdown
    return 0 if server.started else 3


def _wait_for_stdin_eof(server: StudioServer) -> None:
    """The desktop shell keeps a pipe on our stdin and never writes to it. It closes when the shell exits
    for any reason, a crash included, so no daemon is left holding the port."""
    try:
        while sys.stdin.buffer.read(4096):
            pass
    except (OSError, ValueError):
        pass
    server.request_stop()


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Tessera Studio daemon")
    ap.add_argument("--port", type=int, default=8000)
    args = ap.parse_args(argv)
    from studio.backend.app import app

    return serve(app, args.port)


if __name__ == "__main__":
    sys.exit(main())
