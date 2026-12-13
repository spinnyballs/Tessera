"""WebSocket connection hub for live Tessera Studio state & event streaming."""

from __future__ import annotations

import asyncio
import os
from typing import Any, Dict, Set

from fastapi import WebSocket

from .logs import get_logger

log = get_logger("ws")

#: Longest a broadcast waits for one client. Callers broadcast while holding the board lock, so a
#: stalled tab must never hold up the daemon (audit BE-02 / SAFE-02); a client that misses this is
#: dropped and reconnects.
DEFAULT_SEND_TIMEOUT_S = float(os.environ.get("TESSERA_WS_SEND_TIMEOUT_S", "2.0"))


class WebSocketHub:
    """Manages active WebSocket clients and broadcasts JSON envelopes concurrently, with a timeout."""

    def __init__(self, send_timeout_s: float = DEFAULT_SEND_TIMEOUT_S) -> None:
        self._connections: Set[WebSocket] = set()
        self._lock = asyncio.Lock()
        self.send_timeout_s = send_timeout_s

    async def connect(self, websocket: WebSocket) -> None:
        await websocket.accept()
        async with self._lock:
            self._connections.add(websocket)

    async def disconnect(self, websocket: WebSocket) -> None:
        async with self._lock:
            self._connections.discard(websocket)

    @property
    def client_count(self) -> int:
        return len(self._connections)

    async def send(self, ws: WebSocket, envelope: Dict[str, Any]) -> bool:
        """Send to one client within the timeout; False if it failed or was too slow."""
        try:
            await asyncio.wait_for(ws.send_json(envelope), timeout=self.send_timeout_s)
            return True
        except asyncio.TimeoutError:
            log.warning("WebSocket client did not take a %s message within %.1f s; dropping it.",
                        envelope.get("type"), self.send_timeout_s)
            return False
        except Exception:
            return False

    async def broadcast(self, msg_type: str, payload: Dict[str, Any]) -> None:
        async with self._lock:
            targets = list(self._connections)
        if not targets:
            return

        envelope = {"type": msg_type, "payload": payload}
        # concurrently: the slowest client bounds the wait, not the sum of all of them
        results = await asyncio.gather(*(self.send(ws, envelope) for ws in targets))
        stale = [ws for ws, ok in zip(targets, results) if not ok]
        if stale:
            async with self._lock:
                for ws in stale:
                    self._connections.discard(ws)
            for ws in stale:
                # close in the background: a stuck client must not hold up the caller here either
                task = asyncio.get_running_loop().create_task(_close_quietly(ws, self.send_timeout_s))
                _BACKGROUND.add(task)
                task.add_done_callback(_BACKGROUND.discard)


_BACKGROUND: Set["asyncio.Task[None]"] = set()


async def _close_quietly(ws: WebSocket, timeout_s: float) -> None:
    try:
        await asyncio.wait_for(ws.close(code=1011), timeout=timeout_s)
    except Exception:
        pass
