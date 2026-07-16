"""Structured JSON logging + request timing middleware."""
from __future__ import annotations

import json
import logging
import time
import uuid

from starlette.middleware.base import BaseHTTPMiddleware

from app.config import get_settings


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": self.formatTime(record, "%Y-%m-%dT%H:%M:%S%z"),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        for attr in ("request_id", "path", "method", "status", "duration_ms",
                     "campaign_id", "agent", "model", "tokens", "cost_usd"):
            if hasattr(record, attr):
                payload[attr] = getattr(record, attr)
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        return json.dumps(payload)


def setup_logging() -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(get_settings().log_level.upper())


class RequestTimingMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        rid = uuid.uuid4().hex[:8]
        start = time.perf_counter()
        response = await call_next(request)
        logging.getLogger("http").info(
            "request", extra={
                "request_id": rid, "path": request.url.path,
                "method": request.method, "status": response.status_code,
                "duration_ms": round((time.perf_counter() - start) * 1000, 1)})
        response.headers["x-request-id"] = rid
        return response
