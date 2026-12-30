"""Privacy-safe structured JSON logging: zero secrets, zero passwords, zero pitch content."""

from __future__ import annotations

import json
import logging
import os
import re
import time
import uuid
from datetime import datetime, timezone
from typing import Any

# Keys that MUST NEVER be logged in structured extra fields
FORBIDDEN_LOG_KEYS = {
    "pitch", "pitch_text", "text", "answer", "employee_answer", "followup_answer",
    "transcript", "password", "password_hash", "token", "github_token", "csrf_token",
    "cookie", "cookies", "authorization", "secret", "secret_key", "test_account",
    "audio", "video",
}

_INLINE_SECRET_RE = re.compile(
    r"(?:Bearer\s+[A-Za-z0-9._-]+|ghp_\w{20,}|github_pat_[A-Za-z0-9_]{20,}|"
    r"AKIA[0-9A-Z]{16}|sk_live_[A-Za-z0-9]+|eyJ[A-Za-z0-9_-]+\.eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+)"
)


def scrub_log_string(msg: str) -> str:
    return _INLINE_SECRET_RE.sub("[REDACTED]", msg or "")


class SafeJsonFormatter(logging.Formatter):
    """Emits single-line JSON logs scrubbed of secrets and forbidden content fields."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "msg": scrub_log_string(record.getMessage()),
        }
        extra_meta = getattr(record, "safe_meta", None)
        if isinstance(extra_meta, dict):
            for k, v in extra_meta.items():
                if k.lower() in FORBIDDEN_LOG_KEYS:
                    continue
                if isinstance(v, str):
                    payload[k] = scrub_log_string(v)[:200]
                elif isinstance(v, (int, float, bool)) or v is None:
                    payload[k] = v
        return json.dumps(payload, ensure_ascii=False)


def configure_safe_logging() -> logging.Logger:
    logger = logging.getLogger("pitch_panel.access")
    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(SafeJsonFormatter())
        logger.addHandler(handler)
    logger.setLevel(getattr(logging, os.getenv("LOG_LEVEL", "INFO").upper(), logging.INFO))
    logger.propagate = False
    return logger


ACCESS_LOGGER = configure_safe_logging()


async def safe_access_log_middleware(request, call_next):
    """Log HTTP method, path (without query string), status, and duration — never body/pitch/headers."""
    req_id = uuid.uuid4().hex[:12]
    start = time.perf_counter()
    response = await call_next(request)
    dur_ms = round((time.perf_counter() - start) * 1000.0, 1)
    response.headers.setdefault("X-Request-Id", req_id)
    ACCESS_LOGGER.info(
        "http_request",
        extra={
            "safe_meta": {
                "request_id": req_id,
                "method": request.method,
                "path": request.url.path,  # query string deliberately omitted
                "status": response.status_code,
                "duration_ms": dur_ms,
            }
        },
    )
    return response
