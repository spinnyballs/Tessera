#!/usr/bin/env python3
"""End-to-end check of a built (or installed) Studio daemon, the way the desktop app runs it.

Starts ``tessera-backend`` like the shell does (``--exit-on-stdin-eof``, stdin on a pipe), then
over HTTP: serves the UI, opens the event WebSocket, loads the dual-fan preset on the 24-bay
board, runs an ngspice scope lab, imports the dual-fan deck, splits it and evaluates the
Sub-CCTs in ngspice. Finally it energizes a bench, closes stdin and checks the daemon switches it off
and exits on its own.

Usage: python smoke_test.py PATH/TO/tessera-backend[.exe] [--require-bundled-ngspice]
Standard library only. CI runs it on the frozen build and, on Windows, on the installed app.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
DECK = ROOT / "docs" / "designs" / "dual-fan-demo" / "dual_fan_demo.cir"
HOST = "127.0.0.1"


def free_port() -> int:
    with socket.socket() as s:
        s.bind((HOST, 0))
        return s.getsockname()[1]


class Daemon:
    def __init__(self, exe: str, port: int) -> None:
        self.base = f"http://{HOST}:{port}"
        self.port = port
        env = {k: v for k, v in os.environ.items() if not k.startswith("TESSERA_")}
        self.log = Path(tempfile.mkdtemp(prefix="tessera-smoke-")) / "daemon.log"
        env["TESSERA_LOG_FILE"] = str(self.log)
        self.proc = subprocess.Popen([exe, "--port", str(port), "--exit-on-stdin-eof"], stdin=subprocess.PIPE, env=env)

    def call(self, method: str, path: str, body: object = None, timeout: float = 60) -> dict:
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(self.base + path, data=data, method=method)
        req.add_header("Origin", self.base)  # what the app's webview sends
        if data is not None:
            req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                raw = r.read().decode()
        except urllib.error.HTTPError as exc:
            raise SystemExit(f"FAIL {method} {path}: HTTP {exc.code} {exc.read().decode()[:400]}")
        return json.loads(raw) if raw.lstrip().startswith(("{", "[")) else {"text": raw}

    def wait_healthy(self, timeout: float = 90) -> dict:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.proc.poll() is not None:
                raise SystemExit(f"FAIL daemon exited during startup (code {self.proc.returncode})")
            try:
                return self.call("GET", "/api/health", timeout=2)
            except (urllib.error.URLError, OSError, SystemExit):
                time.sleep(0.5)
        raise SystemExit("FAIL /api/health did not answer")


def ws_handshake(port: int) -> str:
    key = base64.b64encode(os.urandom(16)).decode()
    with socket.create_connection((HOST, port), timeout=10) as s:
        s.sendall(
            (
                f"GET /ws/events HTTP/1.1\r\nHost: {HOST}:{port}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\nOrigin: http://{HOST}:{port}\r\n\r\n"
            ).encode()
        )
        return s.recv(4096).decode(errors="replace").split("\r\n", 1)[0]


def step(name: str) -> None:
    print(f"[smoke] {name}", flush=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("exe")
    ap.add_argument("--require-bundled-ngspice", action="store_true", help="fail unless ngspice comes from the bundle")
    args = ap.parse_args()

    if args.require_bundled_ngspice:
        out = subprocess.run([args.exe, "--check"], capture_output=True, text=True, timeout=120).stdout
        print(out, end="")
        line = next((ln for ln in out.splitlines() if ln.startswith("ngspice:")), "")
        if "_internal" not in line or "missing" in line:
            raise SystemExit("FAIL ngspice is not the bundled copy")

    d = Daemon(args.exe, free_port())
    t0 = time.monotonic()
    try:
        health = d.wait_healthy()
        step(f"healthy after {time.monotonic() - t0:.1f} s ({health['backend_mode']})")

        page = d.call("GET", "/")["text"]
        assert '<div id="root">' in page, "web UI not served"
        step("web UI served")

        status = ws_handshake(d.port)
        assert " 101 " in status, f"WebSocket upgrade refused: {status}"
        step("event WebSocket opens")

        state = d.call("POST", "/api/presets/dual_fan_demo")["state"]
        assert state["routing"]["success"], state["routing"].get("failed_nets")
        step(f"dual-fan preset: {len(state['seated_tiles'])} tiles, all nets routed")

        scope = d.call("POST", "/api/instruments/scope", {"mode": "opamp_parasitics"}, timeout=300)
        assert scope.get("cases"), f"scope lab returned no cases: {str(scope)[:300]}"
        step(f"ngspice scope lab ran ({len(scope['cases'])} cases)")

        view = d.call(
            "POST", "/api/design/import",
            {"main": DECK.name, "files": {DECK.name: DECK.read_text(encoding="utf-8")}, "make_tiles": True},
        )["design"]
        step(f"imported {DECK.name}: {view['summary']['top_level_parts']} top-level parts")

        part = d.call("POST", "/api/design/partition", {}, timeout=300)["design"]["partition"]
        n = len(part["subccts"])
        step(f"split into {n} Sub-CCTs")

        t1 = time.monotonic()
        ev = d.call("POST", "/api/design/evaluate", {"analyses": [".tran 1u 2m"]}, timeout=900)
        step(f"evaluated {n} Sub-CCTs in ngspice ({time.monotonic() - t1:.0f} s)")
        assert ev.get("design", {}).get("evaluation"), "no evaluation in the response"

        d.call("POST", "/api/presets/opamp_feedback_lab")
        d.call("POST", "/api/energize")
        assert d.call("GET", "/api/state")["power_enabled"], "the preset did not energize"
        step("bench energized")
    finally:
        if d.proc.poll() is None and d.proc.stdin:
            d.proc.stdin.close()  # what happens when the app closes or crashes
            try:
                d.proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                d.proc.kill()
                raise SystemExit("FAIL daemon kept running after stdin closed")
    step(f"daemon exited on its own when stdin closed (code {d.proc.returncode})")
    assert "bench de-energized" in d.log.read_text(encoding="utf-8"), "FAIL the daemon left the bench energized"
    step("bench switched off on the way out")
    print("[smoke] PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
