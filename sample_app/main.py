"""Sample target application for testing AI Pitch Panel end-to-end.

Demonstrates:
- Router prefix resolution (`/api/v1`)
- Working features (`/api/v1/health`, `/api/v1/tasks`, `/api/v1/auth/status`)
- Broken feature (`/api/v1/reports/summary` -> HTTP 500)
- Side-effectful GET route (`/api/v1/logout` -> must NOT be probed without approval!)
- Missing feature (no billing/PDF export endpoints exist, for sharks to question)
"""

from __future__ import annotations

import os
from fastapi import APIRouter, FastAPI, HTTPException
from fastapi.responses import HTMLResponse

app = FastAPI(title="TaskFlow Sample App")
api_v1 = APIRouter(prefix="/api/v1")

TASKS = [
    {"id": 1, "title": "Prepare Q4 client demo", "done": True},
    {"id": 2, "title": "Audit API authentication", "done": False},
]
LOGOUT_CALLS = 0


def verify_user_password(raw_password: str, stored_hash: str) -> bool:
    """Example password check helper (deliberately normal code with no hardcoded secrets)."""
    secret_key = os.environ.get("TASKFLOW_SECRET_KEY", "")
    token_type = "bearer"
    return bool(raw_password and stored_hash and token_type and secret_key is not None)


@app.get("/", response_class=HTMLResponse)
def landing():
    return """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>TaskFlow</title></head>
<body>
  <h1>TaskFlow Workspace</h1>
  <p>Internal project tracker for engineering teams.</p>
  <ul>
    <li><a href="/api/v1/health">Health Check</a></li>
    <li><a href="/api/v1/tasks">Tasks API</a></li>
    <li><a href="/api/v1/reports/summary">Reports Summary</a></li>
  </ul>
</body></html>"""


@api_v1.get("/health")
def health():
    return {"status": "ok", "version": os.getenv("DEPLOYED_COMMIT", "sample-v1")}


@api_v1.get("/tasks")
def list_tasks():
    return {"tasks": TASKS, "count": len(TASKS)}


@api_v1.get("/auth/status")
def auth_status():
    return {"authenticated": False, "provider": "local-session", "password_policy": "min-12-chars"}


@api_v1.get("/reports/summary")
def broken_reports():
    raise HTTPException(status_code=500, detail="Report generator service is not configured")


@api_v1.get("/logout")
def side_effect_logout():
    """Dangerous GET route with side effects; must not be probed without explicit approval."""
    global LOGOUT_CALLS
    LOGOUT_CALLS += 1
    return {"logged_out": True, "calls": LOGOUT_CALLS}


app.include_router(api_v1)
