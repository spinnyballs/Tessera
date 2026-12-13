"""Daemon logging: one ``tessera.studio`` logger tree, request IDs, and the event log mirrored to it.

Before this every 500 vanished and the event console lived only in memory (audit BE-11 / X-17).
Now every request gets an ID (``X-Request-ID``, taken from the client if it sent one), every
unhandled error is logged with its traceback and that ID, and every event-console record
(E-STOP, ERC blocks, energize, ...) is written to the log too, so a run leaves a trail.

Settings (environment):

``TESSERA_LOG_LEVEL``   DEBUG, INFO (default), WARNING, ...
``TESSERA_LOG_FORMAT``  ``text`` (default) or ``json`` (one JSON object per line)
``TESSERA_LOG_FILE``    also append to this file (the safety trail survives a restart)
"""

from __future__ import annotations

import contextvars
import json
import logging
import os
import sys
import time
from typing import Any, Dict, Optional

ROOT = "tessera.studio"

#: The current HTTP request's ID, for log lines written while handling it.
request_id_var: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar("tessera_request_id", default=None)

# Event-console severities -> logging levels
_EVENT_LEVELS = {
    "DEBUG": logging.DEBUG,
    "INFO": logging.INFO,
    "SIM": logging.INFO,
    "WARN": logging.WARNING,
    "ERC_BLOCK": logging.WARNING,
    "ERROR": logging.ERROR,
    "ESTOP": logging.CRITICAL,
}

_EXTRA_FIELDS = ("request_id", "method", "path", "status", "duration_ms", "event_id", "source", "severity")


def get_logger(name: str = "") -> logging.Logger:
    return logging.getLogger(f"{ROOT}.{name}" if name else ROOT)


class _RequestIdFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        if not getattr(record, "request_id", None):
            record.request_id = request_id_var.get()
        return True


class JsonFormatter(logging.Formatter):
    """One JSON object per line: time, level, logger, message, request_id and any known extras."""

    def format(self, record: logging.LogRecord) -> str:
        out: Dict[str, Any] = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(record.created)) + f".{int(record.msecs):03d}Z",
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        for k in _EXTRA_FIELDS:
            v = getattr(record, k, None)
            if v is not None:
                out[k] = v
        if record.exc_info:
            out["exc"] = self.formatException(record.exc_info)
        return json.dumps(out, default=str)


class TextFormatter(logging.Formatter):
    def __init__(self) -> None:
        super().__init__("%(asctime)s %(levelname)-8s %(name)s [%(request_id)s] %(message)s")


_configured = False


def configure_logging(*, force: bool = False) -> logging.Logger:
    """Attach handlers to the ``tessera.studio`` logger once (idempotent). Never touches the root logger."""
    global _configured
    logger = logging.getLogger(ROOT)
    if _configured and not force:
        return logger
    for h in list(logger.handlers):
        if getattr(h, "_tessera", False):
            logger.removeHandler(h)
    level = os.environ.get("TESSERA_LOG_LEVEL", "INFO").upper()
    logger.setLevel(getattr(logging, level, logging.INFO))
    fmt: logging.Formatter = JsonFormatter() if os.environ.get("TESSERA_LOG_FORMAT", "text").lower() == "json" else TextFormatter()
    handlers: list[logging.Handler] = [logging.StreamHandler(sys.stderr)]
    path = os.environ.get("TESSERA_LOG_FILE")
    if path:
        try:
            handlers.append(logging.FileHandler(path, encoding="utf-8"))
        except OSError as exc:  # a bad path must not stop the daemon
            logger.warning("TESSERA_LOG_FILE %r cannot be opened (%s); logging to stderr only.", path, exc)
    for h in handlers:
        h.setFormatter(fmt)
        h.addFilter(_RequestIdFilter())
        h._tessera = True  # type: ignore[attr-defined]
        logger.addHandler(h)
    _configured = True
    return logger


_events_log = get_logger("events")


def log_event(rec: Any) -> None:
    """Mirror one event-console record (``EventRecord``) to the log."""
    level = _EVENT_LEVELS.get(getattr(rec, "severity", "INFO"), logging.INFO)
    if not _events_log.isEnabledFor(level):
        return
    _events_log.log(
        level,
        "[%s] %s",
        rec.source,
        rec.message,
        extra={"event_id": rec.id, "source": rec.source, "severity": rec.severity},
    )
