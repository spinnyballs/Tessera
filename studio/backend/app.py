"""FastAPI + WebSocket HTTP daemon for Tessera Studio v0 / Tessera OS."""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator, Dict, Optional

from fastapi import FastAPI, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from .base import BenchBackend
from .security import LocalOriginGuard, SecurityConfig, cors_kwargs, describe
from .schemas import (
    BoardStateSnapshot,
    CatalogResponse,
    ConnectNetRequest,
    CalibrationRequest,
    NetStackRequest,
    StackPolicyRequest,
    BoardProfileRequest,
    DesignConfirmRequest,
    DesignImportRequest,
    DesignPlaceRequest,
    DesignEvaluateRequest,
    DesignRecombineRequest,
    DesignPartitionRequest,
    DesignRestoreRequest,
    DesignSettingsRequest,
    EstopRequest,
    FuzzerRequest,
    HistoryGroupRequest,
    LogicAnalyzerRequest,
    PlaceTileRequest,
    PinLabelsRequest,
    ProjectTileRegisterRequest,
    ScopeCaptureRequest,
    SetRailRequest,
    SpiceExportRequest,
    SimCancelRequest,
    SpiceRunRequest,
    SupplySettingsRequest,
)
from .errors import StudioHTTPError, classify_error, translate_error
from .logs import configure_logging, get_logger, request_id_var
from .simulated import SimulatedBackend
from .ws_hub import WebSocketHub


log = get_logger("api")
_ws_log = get_logger("ws")


class RequestLogMiddleware:
    """Give every HTTP request an ID (``X-Request-ID``), log it, and log any unhandled error.

    Pure ASGI (no BaseHTTPMiddleware) so it adds nothing to WebSocket traffic or streaming.
    """

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: Dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        incoming = dict(scope.get("headers") or []).get(b"x-request-id", b"").decode("latin-1")[:64]
        rid = incoming if incoming and incoming.replace("-", "").isalnum() else uuid.uuid4().hex[:12]
        token = request_id_var.set(rid)
        scope["tessera_request_id"] = rid  # the outermost 500 handler runs outside this context
        t0 = time.perf_counter()
        status = {"code": 500}

        async def send_with_id(message: Dict[str, Any]) -> None:
            if message["type"] == "http.response.start":
                status["code"] = message["status"]
                message.setdefault("headers", [])
                message["headers"] = list(message["headers"]) + [(b"x-request-id", rid.encode())]
            await send(message)

        try:
            await self.app(scope, receive, send_with_id)
        finally:
            code = status["code"]
            method = scope.get("method", "")
            level = 40 if code >= 500 else 20 if (code >= 400 or method not in ("GET", "HEAD", "OPTIONS")) else 10
            log.log(level, "%s %s -> %d (%.0f ms)", method, scope.get("path"), code, (time.perf_counter() - t0) * 1e3,
                    extra={"method": method, "path": scope.get("path"), "status": code,
                           "duration_ms": round((time.perf_counter() - t0) * 1e3, 1)})
            request_id_var.reset(token)


def _translate_error(exc: Exception, **ctx: Optional[str]) -> HTTPException:
    """Refused request -> HTTP error with the plain ``detail`` plus a structured ``error`` (see errors.py)."""
    return translate_error(exc, **ctx)


def create_app(
    backend: Optional[BenchBackend] = None,
    *,
    serve_static: bool = True,
    security: Optional[SecurityConfig] = None,
) -> FastAPI:
    """Create the Tessera Studio FastAPI application backed by any ``BenchBackend`` implementation.

    ``security`` defaults to :meth:`SecurityConfig.from_env` (local Studio origins only,
    localhost ``Host`` headers only, optional ``TESSERA_API_TOKEN`` session token).
    """
    configure_logging()
    holder: Dict[str, BenchBackend] = {}

    async def power_off() -> None:
        """Rails off before the process goes away (audit X-04). Safe to call twice."""
        try:
            await asyncio.wait_for(holder["backend"].safe_shutdown(), timeout=5.0)
        except Exception:
            log.exception("Safe shutdown failed")

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        log.info("Tessera Studio daemon started (%s backend).", holder["backend"].backend_mode)
        yield
        await power_off()
        log.info("Tessera Studio daemon stopped.")

    app = FastAPI(
        title="Tessera Studio / BenchBackend API",
        version="0.11.0",
        description="Pluggable Control OS daemon for the Tessera Electronic Development Station",
        lifespan=lifespan,
    )

    sec = security or SecurityConfig.from_env()
    # Strict local-Studio CORS grants (no wildcard, no credentials) ...
    app.add_middleware(CORSMiddleware, **cors_kwargs(sec))
    # ... wrapped by the Host / Origin / Fetch-Metadata / token guard (outermost, so it
    # also covers simple cross-site POSTs and WebSocket upgrades that CORS never blocks).
    app.add_middleware(LocalOriginGuard, config=sec)
    # outermost: requests refused by the guard are logged and carry a request ID too
    app.add_middleware(RequestLogMiddleware)
    app.state.security = sec
    app.state.power_off = power_off  # studio/backend/serve.py calls it before anything else on the way out

    hub = WebSocketHub()
    active_backend: BenchBackend = backend or SimulatedBackend(load_default_preset=False)
    active_backend.set_broadcaster(hub.broadcast)
    holder["backend"] = active_backend

    async def _report_500(request: Request, exc: BaseException, error: Dict[str, Any]) -> str:
        rid = request.scope.get("tessera_request_id") or request_id_var.get() or "-"
        error["request_id"] = rid
        log.error("500 on %s %s: %s", request.method, request.url.path, exc,
                  exc_info=(type(exc), exc, exc.__traceback__), extra={"request_id": rid})
        try:
            await active_backend.report_error(
                f"Daemon error on {request.method} {request.url.path}: {str(exc).splitlines()[0] if str(exc) else type(exc).__name__} "
                f"(request {rid}; details in the daemon log).",
                {"request_id": rid, "path": request.url.path, "exception": type(exc).__name__},
            )
        except Exception:
            log.exception("Could not record the error in the event log")
        return rid

    @app.exception_handler(StudioHTTPError)
    async def _studio_error(request: Request, exc: StudioHTTPError) -> JSONResponse:
        if exc.status_code >= 500:
            await _report_500(request, exc.__cause__ or exc, exc.error)
        return JSONResponse({"detail": exc.detail, "error": exc.error}, status_code=exc.status_code, headers=exc.headers)

    @app.exception_handler(Exception)
    async def _unhandled_error(request: Request, exc: Exception) -> JSONResponse:
        status, error, _headers = classify_error(exc)
        status = 500 if status < 500 else status
        rid = await _report_500(request, exc, error)
        # this handler runs outside RequestLogMiddleware, so add the ID header here
        return JSONResponse({"detail": "Internal daemon error", "error": error}, status_code=status,
                            headers={"X-Request-ID": rid})

    app.state.backend = active_backend
    app.state.ws_hub = hub

    # ------------------------------------------------------------------
    # Health, Catalog, State & Event Log
    # ------------------------------------------------------------------

    @app.get("/api/health")
    async def health() -> Dict[str, Any]:
        return {
            "status": "ok",
            "backend_mode": active_backend.backend_mode,
            "ws_clients": hub.client_count,
            "sim_delay_s": getattr(active_backend, "sim_delay_s", 0.0),
            "security": describe(sec),
        }

    @app.get("/api/catalog", response_model=CatalogResponse)
    async def get_catalog() -> CatalogResponse:
        return await active_backend.get_catalog()

    @app.get("/api/state", response_model=BoardStateSnapshot)
    async def get_state() -> BoardStateSnapshot:
        return await active_backend.get_state()

    @app.get("/api/events")
    async def get_events(limit: int = Query(default=100, ge=1, le=250)) -> Dict[str, Any]:
        events = await active_backend.get_events(limit=limit)
        return {"events": [e.model_dump() for e in events]}

    # ------------------------------------------------------------------
    # Board Configuration Endpoints
    # ------------------------------------------------------------------

    @app.post("/api/tiles")
    async def place_tile(req: PlaceTileRequest) -> Dict[str, Any]:
        try:
            return await active_backend.place_tile(req)
        except Exception as exc:
            raise _translate_error(exc, bay_id=req.bay_id) from exc

    @app.delete("/api/tiles/{bay_id}")
    async def remove_tile(bay_id: str) -> Dict[str, Any]:
        try:
            return await active_backend.remove_tile(bay_id)
        except Exception as exc:
            raise _translate_error(exc, bay_id=bay_id) from exc

    @app.put("/api/tiles/{bay_id}/pin-labels")
    async def set_pin_labels(bay_id: str, req: PinLabelsRequest) -> Dict[str, Any]:
        try:
            return await active_backend.set_pin_labels(bay_id, req)
        except Exception as exc:
            raise _translate_error(exc, bay_id=bay_id) from exc

    @app.post("/api/rails")
    async def set_rail(req: SetRailRequest) -> Dict[str, Any]:
        try:
            return await active_backend.set_rail(req)
        except Exception as exc:
            raise _translate_error(exc, bay_id=req.bay_id) from exc

    @app.delete("/api/rails/{bay_id}")
    async def clear_rail(
        bay_id: str,
        rail_name: Optional[str] = Query(default=None),
    ) -> Dict[str, Any]:
        try:
            return await active_backend.clear_rail(bay_id, rail_name=rail_name)
        except Exception as exc:
            raise _translate_error(exc, bay_id=bay_id) from exc

    @app.post("/api/nets")
    async def connect_net(req: ConnectNetRequest) -> Dict[str, Any]:
        try:
            return await active_backend.connect_net(req)
        except Exception as exc:
            raise _translate_error(exc, net_name=req.name) from exc

    @app.delete("/api/nets/{net_name}")
    async def disconnect_net(net_name: str) -> Dict[str, Any]:
        try:
            return await active_backend.disconnect_net(net_name)
        except Exception as exc:
            raise _translate_error(exc, net_name=net_name) from exc

    @app.post("/api/route")
    async def route_all(fresh: bool = Query(default=False)) -> Dict[str, Any]:
        """Route all nets. Sticky (nets keep their lanes) unless ``?fresh=true``."""
        try:
            return await active_backend.route_all(fresh=fresh)
        except Exception as exc:
            raise _translate_error(exc) from exc

    @app.put("/api/nets/{net_name}/stack")
    async def set_net_stack(net_name: str, req: NetStackRequest) -> Dict[str, Any]:
        try:
            return await active_backend.set_net_stack(net_name, req.paths)
        except Exception as exc:
            raise _translate_error(exc, net_name=net_name) from exc

    @app.put("/api/routing/stacking")
    async def set_stack_policy(req: StackPolicyRequest) -> Dict[str, Any]:
        try:
            return await active_backend.set_stack_policy(req)
        except Exception as exc:
            raise _translate_error(exc) from exc

    @app.get("/api/calibration")
    async def get_calibration() -> Dict[str, Any]:
        try:
            return await active_backend.get_calibration()
        except Exception as exc:
            raise _translate_error(exc) from exc

    @app.put("/api/calibration")
    async def set_calibration(req: CalibrationRequest) -> Dict[str, Any]:
        try:
            return await active_backend.set_calibration(req.table)
        except Exception as exc:
            raise _translate_error(exc) from exc

    @app.delete("/api/calibration")
    async def reset_calibration() -> Dict[str, Any]:
        """Back to datasheet switch resistance (removes this board's stored table)."""
        try:
            return await active_backend.set_calibration(None)
        except Exception as exc:
            raise _translate_error(exc) from exc

    @app.post("/api/erc")
    async def run_erc() -> Dict[str, Any]:
        try:
            return await active_backend.run_erc()
        except Exception as exc:
            raise _translate_error(exc) from exc

    # ------------------------------------------------------------------
    # Undo / redo (history.py): board and design edits only, never power or simulations
    # ------------------------------------------------------------------

    @app.get("/api/history")
    async def get_history() -> Dict[str, Any]:
        try:
            return await active_backend.get_history()
        except Exception as exc:
            raise _translate_error(exc) from exc

    @app.post("/api/history/undo")
    async def undo() -> Dict[str, Any]:
        try:
            return await active_backend.undo()
        except Exception as exc:
            raise _translate_error(exc) from exc

    @app.post("/api/history/redo")
    async def redo() -> Dict[str, Any]:
        try:
            return await active_backend.redo()
        except Exception as exc:
            raise _translate_error(exc) from exc

    @app.post("/api/history/group")
    async def history_group(req: HistoryGroupRequest) -> Dict[str, Any]:
        try:
            return await active_backend.history_group(req.action, req.label)
        except Exception as exc:
            raise _translate_error(exc) from exc

    # ------------------------------------------------------------------
    # Safety / Power / Presets
    # ------------------------------------------------------------------

    @app.post("/api/energize")
    async def energize() -> Dict[str, Any]:
        try:
            return await active_backend.energize()
        except Exception as exc:
            raise _translate_error(exc) from exc

    @app.post("/api/de-energize")
    async def de_energize() -> Dict[str, Any]:
        try:
            return await active_backend.de_energize()
        except Exception as exc:
            raise _translate_error(exc) from exc

    @app.post("/api/estop")
    async def estop(req: Optional[EstopRequest] = None) -> Dict[str, Any]:
        # Never waits for the board lock or a slow client (see SimulatedBackend.estop)
        reason = req.reason if req is not None else "operator_estop"
        return await active_backend.estop(reason=reason)

    @app.post("/api/estop/clear")
    async def clear_estop() -> Dict[str, Any]:
        return await active_backend.clear_estop()

    @app.post("/api/reset")
    async def reset_board() -> Dict[str, Any]:
        try:
            return await active_backend.reset_board()
        except Exception as exc:
            raise _translate_error(exc) from exc

    @app.post("/api/board-profile")
    async def set_board_profile(req: BoardProfileRequest) -> Dict[str, Any]:
        try:
            return await active_backend.set_board_profile(req.profile_id)
        except Exception as exc:
            raise _translate_error(exc) from exc

    @app.post("/api/supply")
    async def set_supply(req: SupplySettingsRequest) -> Dict[str, Any]:
        try:
            return await active_backend.set_supply(req.model_dump(exclude_none=True))
        except Exception as exc:
            raise _translate_error(exc) from exc

    @app.post("/api/presets/{preset_id}")
    async def load_preset(preset_id: str) -> Dict[str, Any]:
        try:
            return await active_backend.load_preset(preset_id)
        except Exception as exc:
            raise _translate_error(exc) from exc

    # ------------------------------------------------------------------
    # SPICE Back-Annotation & On-Demand Live Instruments
    # ------------------------------------------------------------------

    @app.post("/api/spice/export")
    async def export_spice(req: Optional[SpiceExportRequest] = None) -> Dict[str, Any]:
        try:
            return await active_backend.export_spice(req or SpiceExportRequest())
        except Exception as exc:
            raise _translate_error(exc) from exc

    @app.post("/api/sim/cancel")
    async def cancel_sim(req: Optional[SimCancelRequest] = None) -> Dict[str, Any]:
        try:
            return await active_backend.cancel_sim((req or SimCancelRequest()).job_id)
        except Exception as exc:
            raise _translate_error(exc) from exc

    @app.post("/api/spice/run")
    async def run_spice_deck(req: SpiceRunRequest) -> Dict[str, Any]:
        try:
            return await active_backend.run_spice_deck(req)
        except Exception as exc:
            raise _translate_error(exc) from exc

    # ------------------------------------------------------------------
    # Design import pipeline (ADR-002)
    # ------------------------------------------------------------------

    @app.post("/api/design/import")
    async def import_design(req: DesignImportRequest) -> Dict[str, Any]:
        try:
            return {"design": await active_backend.import_design(req)}
        except Exception as exc:
            raise _translate_error(exc) from exc

    @app.post("/api/design/confirm")
    async def confirm_design(req: Optional[DesignConfirmRequest] = None) -> Dict[str, Any]:
        try:
            return await active_backend.confirm_design(req or DesignConfirmRequest())
        except Exception as exc:
            raise _translate_error(exc) from exc

    @app.post("/api/design/tiles")
    async def make_design_tiles() -> Dict[str, Any]:
        try:
            return await active_backend.make_design_tiles()
        except Exception as exc:
            raise _translate_error(exc) from exc

    @app.get("/api/design")
    async def get_design() -> Dict[str, Any]:
        try:
            return await active_backend.get_design()
        except Exception as exc:
            raise _translate_error(exc) from exc

    @app.delete("/api/design")
    async def clear_design() -> Dict[str, Any]:
        try:
            return await active_backend.clear_design()
        except Exception as exc:
            raise _translate_error(exc) from exc

    @app.post("/api/design/settings")
    async def update_design_settings(req: DesignSettingsRequest) -> Dict[str, Any]:
        try:
            return await active_backend.update_design_settings(req)
        except Exception as exc:
            raise _translate_error(exc) from exc

    @app.post("/api/design/place")
    async def place_design(req: Optional[DesignPlaceRequest] = None) -> Dict[str, Any]:
        try:
            return await active_backend.place_design(req or DesignPlaceRequest())
        except Exception as exc:
            raise _translate_error(exc) from exc

    @app.post("/api/design/partition")
    async def partition_design(req: Optional[DesignPartitionRequest] = None) -> Dict[str, Any]:
        try:
            return await active_backend.partition_design(req or DesignPartitionRequest())
        except Exception as exc:
            raise _translate_error(exc) from exc

    @app.post("/api/design/evaluate")
    async def evaluate_design(req: Optional[DesignEvaluateRequest] = None) -> Dict[str, Any]:
        try:
            return await active_backend.evaluate_design(req or DesignEvaluateRequest())
        except Exception as exc:
            raise _translate_error(exc) from exc

    @app.post("/api/design/recombine")
    async def recombine_design(req: Optional[DesignRecombineRequest] = None) -> Dict[str, Any]:
        try:
            return await active_backend.recombine_design(req or DesignRecombineRequest())
        except Exception as exc:
            raise _translate_error(exc) from exc

    @app.get("/api/design/report")
    async def design_report() -> Dict[str, Any]:
        try:
            return await active_backend.design_report()
        except Exception as exc:
            raise _translate_error(exc) from exc

    @app.post("/api/design/subcct/{index}/load")
    async def load_subcct(index: int) -> Dict[str, Any]:
        try:
            return await active_backend.load_subcct(index)
        except Exception as exc:
            raise _translate_error(exc) from exc

    @app.get("/api/design/subcct/{index}/deck")
    async def subcct_deck(index: int, mode: str = "matrix") -> Dict[str, Any]:
        try:
            return await active_backend.subcct_deck(index, mode)
        except Exception as exc:
            raise _translate_error(exc) from exc

    @app.get("/api/design/deck")
    async def design_deck() -> Dict[str, Any]:
        try:
            return await active_backend.design_deck()
        except Exception as exc:
            raise _translate_error(exc) from exc

    @app.get("/api/design/workspace")
    async def export_design() -> Dict[str, Any]:
        try:
            return await active_backend.export_design()
        except Exception as exc:
            raise _translate_error(exc) from exc

    @app.put("/api/design/workspace")
    async def restore_design(req: DesignRestoreRequest) -> Dict[str, Any]:
        try:
            return await active_backend.restore_design(req)
        except Exception as exc:
            raise _translate_error(exc) from exc

    # ADR-003 project tiles: build sheet, registration, check before power
    @app.get("/api/design/project-tiles")
    async def project_tiles() -> Dict[str, Any]:
        try:
            return await active_backend.project_tiles()
        except Exception as exc:
            raise _translate_error(exc) from exc

    @app.get("/api/design/project-tiles/build-sheet")
    async def build_sheet() -> Dict[str, Any]:
        try:
            return await active_backend.build_sheet()
        except Exception as exc:
            raise _translate_error(exc) from exc

    @app.post("/api/design/project-tiles")
    async def register_project_tile(req: ProjectTileRegisterRequest) -> Dict[str, Any]:
        try:
            return await active_backend.register_project_tile(req)
        except Exception as exc:
            raise _translate_error(exc) from exc

    @app.put("/api/design/project-tiles/{tile_id}/pin-labels")
    async def set_project_tile_pin_labels(tile_id: str, req: PinLabelsRequest) -> Dict[str, Any]:
        try:
            return await active_backend.set_project_tile_pin_labels(tile_id, req)
        except Exception as exc:
            raise _translate_error(exc) from exc

    @app.delete("/api/design/project-tiles/{tile_id}")
    async def remove_project_tile(tile_id: str) -> Dict[str, Any]:
        try:
            return await active_backend.remove_project_tile(tile_id)
        except Exception as exc:
            raise _translate_error(exc) from exc

    @app.post("/api/instruments/scope")
    async def capture_scope(req: ScopeCaptureRequest) -> Dict[str, Any]:
        try:
            return await active_backend.capture_scope(req)
        except Exception as exc:
            raise _translate_error(exc) from exc

    @app.post("/api/instruments/fuzzer")
    async def run_fuzzer(req: FuzzerRequest) -> Dict[str, Any]:
        try:
            return await active_backend.run_fuzzer(req)
        except Exception as exc:
            raise _translate_error(exc) from exc

    @app.post("/api/instruments/logic-analyzer")
    async def capture_logic_analyzer(req: Optional[LogicAnalyzerRequest] = None) -> Dict[str, Any]:
        try:
            return await active_backend.capture_logic_analyzer(req or LogicAnalyzerRequest())
        except Exception as exc:
            raise _translate_error(exc) from exc

    # ------------------------------------------------------------------
    # WebSocket Live State & Safety Stream
    # ------------------------------------------------------------------

    async def _ws_estop(raw: str) -> None:
        reason = "operator_estop"
        try:
            body = json.loads(raw)
            if isinstance(body, dict) and isinstance(body.get("reason"), str):
                reason = body["reason"][:128] or reason
        except ValueError:
            pass
        await active_backend.estop(reason=reason)

    @app.websocket("/ws/events")
    async def ws_events(websocket: WebSocket) -> None:
        await hub.connect(websocket)
        try:
            snap = await active_backend.get_state()
            await hub.send(websocket, {"type": "state_snapshot", "payload": snap.model_dump()})
            while True:
                msg = (await websocket.receive_text()).strip()
                if msg.lower() == "ping":
                    # Keep-alive / ping echo
                    await hub.send(websocket, {"type": "sim_status", "payload": {"pong": True}})
                elif msg.lower() == "estop" or msg.startswith("{") and '"estop"' in msg:
                    # E-STOP over the already-open socket: no new HTTP request to queue behind
                    # long simulation requests (FE-03). Text "estop" or {"type": "estop", "reason": ...}.
                    try:
                        is_estop = msg.lower() == "estop" or json.loads(msg).get("type") == "estop"
                    except (ValueError, AttributeError):
                        is_estop = False
                    if is_estop:
                        await _ws_estop(msg)
        except WebSocketDisconnect:
            await hub.disconnect(websocket)
        except Exception:
            _ws_log.debug("WebSocket closed", exc_info=True)
            await hub.disconnect(websocket)

    # Optional single-command kiosk static SPA mount (when studio/web/dist is built)
    dist_dir = Path(__file__).resolve().parents[1] / "web" / "dist"
    if serve_static and dist_dir.is_dir():
        app.mount("/", StaticFiles(directory=str(dist_dir), html=True), name="studio-web")

    return app


app = create_app()


if __name__ == "__main__":
    from studio.backend.serve import serve

    raise SystemExit(serve(app, 8000))
