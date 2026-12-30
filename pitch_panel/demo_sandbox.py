"""Built-in safe TaskFlow demo sandbox and read-only 'Point to File' static recheck.

Security invariants:
- The demo sandbox serves a self-contained sample app under `/demo-app` so any new user
  can try the full AI Pitch Panel pipeline (static analysis, prefix-resolved routes,
  ChromaDB indexing, Playwright exploration with test account + screenshots, commit SHA
  check, 5-shark rehearsal, and readiness report) in one click without running a second
  server or exposing external URLs.
- `static_recheck_file` inspects ONLY the already-redacted in-memory source snapshot
  stored in SQLite. It never reads host files or executes submitted code.
"""

from __future__ import annotations

import datetime as dt
import re
from typing import Any

from fastapi import APIRouter, Cookie, Form, HTTPException, Response
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

DEMO_REPO_URL = "https://github.com/VoidVedh/taskflow-demo-sandbox"
DEMO_COMMIT_SHA = "d3a07f1b4c2e"
DEMO_DESCRIPTION = (
    "TaskFlow — Internal engineering task tracker with authenticated workspace, "
    "task list API, health monitoring, and a reporting module."
)
DEMO_TEST_ACCOUNT = {
    "login_url": "/demo-app/login",
    "username": "demo@taskflow.local",
    "password": "DemoPass123!",
}

_DEMO_TASKS: list[dict[str, Any]] = [
    {"id": 1, "title": "Prepare Q4 client architecture walkthrough", "done": True},
    {"id": 2, "title": "Audit API authentication & session expiry", "done": False},
    {"id": 3, "title": "Configure automated reporting service", "done": False},
]

_SYMBOL_PATTERNS = (
    re.compile(r"^\s*(?:async\s+)?def\s+([A-Za-z_]\w*)\s*\("),
    re.compile(r"^\s*class\s+([A-Za-z_]\w*)"),
    re.compile(r"^\s*@(?:app|router|api_v1|[a-zA-Z_]\w*)\.(?:get|post|put|patch|delete|route)\("),
    re.compile(r"^\s*(?:export\s+)?(?:async\s+)?function\s+([A-Za-z_$][\w$]*)\s*\("),
    re.compile(r"^\s*(?:app|router)\.(?:get|post|put|patch|delete|use)\("),
    re.compile(r"^\s*@(?:Get|Post|Put|Delete|Request)Mapping\("),
    re.compile(r"^\s*Route::(?:get|post|put|patch|delete)\("),
)


def get_demo_repo_files() -> dict[str, str]:
    """Return the multi-file source snapshot matching the built-in `/demo-app` sandbox."""
    return {
        "README.md": (
            "# TaskFlow Workspace\n\n"
            "Internal engineering project tracker built with FastAPI.\n"
            "- Working: workspace landing page, task list & creation, demo login, authenticated profile, health check.\n"
            "- Partial: `/demo-app/api/v1/reports/summary` (template engine not yet configured — returns HTTP 500).\n"
            "- Caution: `/demo-app/api/v1/logout` uses GET (should be migrated to POST with CSRF).\n"
            "- Planned (not yet implemented): Team Billing, PDF Invoice Export, SSO SAML.\n"
        ),
        "backend/main.py": (
            "from fastapi import FastAPI\n"
            "from backend.routers import tasks, reports, auth\n\n"
            "app = FastAPI(title='TaskFlow Workspace')\n"
            "app.include_router(tasks.router, prefix='/demo-app/api/v1')\n"
            "app.include_router(reports.router, prefix='/demo-app/api/v1')\n"
            "app.include_router(auth.router, prefix='/demo-app/api/v1')\n\n"
            "@app.get('/demo-app')\n"
            "def landing():\n"
            "    return {'app': 'TaskFlow', 'commit': 'd3a07f1b4c2e'}\n\n"
            "@app.get('/demo-app/login')\n"
            "def login_page():\n"
            "    return {'page': 'login'}\n"
        ),
        "backend/routers/tasks.py": (
            "from fastapi import APIRouter\n\n"
            "router = APIRouter()\n\n"
            "@router.get('/health')\n"
            "def health():\n"
            "    return {'status': 'ok', 'commit_sha': 'd3a07f1b4c2e'}\n\n"
            "@router.get('/tasks')\n"
            "def list_tasks():\n"
            "    '''Return current engineering tasks.'''\n"
            "    return {'tasks': [], 'count': 3}\n\n"
            "@router.post('/tasks')\n"
            "def create_task(title: str):\n"
            "    '''Create a new task item in the workspace.'''\n"
            "    return {'title': title, 'created': True}\n"
        ),
        "backend/routers/reports.py": (
            "from fastapi import APIRouter, HTTPException\n\n"
            "router = APIRouter()\n\n"
            "@router.get('/reports/summary')\n"
            "def reports_summary():\n"
            "    '''Summary report endpoint — currently returns 500 because the report template engine is pending.'''\n"
            "    raise HTTPException(status_code=500, detail='Report generator service is not configured')\n"
        ),
        "backend/routers/auth.py": (
            "import os\n"
            "from fastapi import APIRouter, Cookie, HTTPException\n\n"
            "router = APIRouter()\n\n"
            "def verify_user_password(raw_password: str, stored_hash: str) -> bool:\n"
            "    secret_key = os.environ.get('TASKFLOW_SECRET_KEY', '')\n"
            "    token_type = 'bearer'\n"
            "    return bool(raw_password and stored_hash and token_type and secret_key is not None)\n\n"
            "@router.get('/auth/status')\n"
            "def auth_status():\n"
            "    return {'authenticated': False, 'provider': 'local-session', 'password_policy': 'min-12-chars'}\n\n"
            "@router.get('/profile')\n"
            "def user_profile(taskflow_session: str | None = Cookie(default=None)):\n"
            "    if taskflow_session != 'valid-demo-user':\n"
            "        raise HTTPException(status_code=401, detail='Login required')\n"
            "    return {'user': 'demo@taskflow.local', 'role': 'tester'}\n\n"
            "@router.get('/logout')\n"
            "def side_effect_logout():\n"
            "    '''State-changing GET route flagged for side-effect caution.'''\n"
            "    return {'logged_out': True}\n"
        ),
    }


def _demo_headers() -> dict[str, str]:
    return {"X-Git-Commit": DEMO_COMMIT_SHA}


def build_demo_router() -> APIRouter:
    """Create the mounted `/demo-app` sandbox FastAPI router."""
    router = APIRouter(prefix="/demo-app", tags=["demo-sandbox"])

    @router.get("", response_class=HTMLResponse)
    @router.get("/", response_class=HTMLResponse)
    def demo_landing():
        items_html = "".join(
            f"<li><strong>{'✓' if t['done'] else '○'}</strong> {t['title']}</li>"
            for t in _DEMO_TASKS[:15]
        )
        html = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="git-commit" content="{DEMO_COMMIT_SHA}">
  <title>TaskFlow Workspace (Demo Sandbox)</title>
  <style>
    body {{ font-family: system-ui, -apple-system, sans-serif; background: #0f172a; color: #e2e8f0; margin: 0; padding: 1.25rem; line-height: 1.5; }}
    main {{ max-width: 44rem; margin: 0 auto; background: #1e293b; border: 1px solid #334155; border-radius: 12px; padding: 1.25rem 1.5rem; }}
    h1 {{ margin: 0 0 .35rem; font-size: 1.35rem; color: #f8fafc; }}
    .meta {{ color: #94a3b8; font-size: .88rem; margin-bottom: 1rem; }}
    .bar {{ display: flex; flex-wrap: wrap; gap: .5rem; margin: .85rem 0; }}
    input {{ flex: 1; min-width: 12rem; padding: .5rem .7rem; border-radius: 6px; border: 1px solid #475569; background: #0f172a; color: #f8fafc; font: inherit; }}
    button {{ padding: .5rem .9rem; border-radius: 6px; border: 0; background: #f59e0b; color: #0f172a; font-weight: 600; cursor: pointer; font: inherit; }}
    button.sec {{ background: #334155; color: #e2e8f0; }}
    ul {{ padding-left: 1.15rem; }}
    li {{ margin: .35rem 0; }}
    .links {{ display: flex; flex-wrap: wrap; gap: .75rem; margin-top: 1rem; font-size: .9rem; }}
    a {{ color: #93c5fd; }}
    #demo-msg {{ margin-top: .65rem; padding: .5rem .75rem; border-radius: 6px; background: #0f172a; color: #fde68a; font-size: .9rem; }}
  </style>
</head>
<body>
  <main>
    <h1>TaskFlow Workspace</h1>
    <div class="meta">Built-in safe rehearsal sandbox · Commit <code>{DEMO_COMMIT_SHA}</code></div>
    <p>Track engineering tasks, inspect API health, and test how AI Pitch Panel detects working vs. failing routes.</p>
    <div class="bar">
      <input id="new-task" type="text" placeholder="Add a demo task (e.g. Verify Q4 roadmap)" aria-label="New task title">
      <button type="button" id="add-btn">Create Task</button>
      <button type="button" id="report-btn" class="sec">Test Reports API</button>
    </div>
    <ul id="task-list">{items_html}</ul>
    <div id="demo-msg" role="status">Ready · Try creating a task or clicking "Test Reports API".</div>
    <div class="links">
      <a href="/demo-app/login">Demo Sign In</a>
      <a href="/demo-app/api/v1/health">Health API</a>
      <a href="/demo-app/api/v1/tasks">Tasks API</a>
      <a href="/demo-app/api/v1/profile">Auth Profile</a>
      <a href="/demo-app/api/v1/reports/summary">Reports API (500)</a>
    </div>
  </main>
  <script>
    document.getElementById('add-btn').addEventListener('click', async () => {{
      const input = document.getElementById('new-task');
      const title = input.value.trim();
      const msg = document.getElementById('demo-msg');
      if (!title) {{ msg.textContent = 'Enter a task title first.'; return; }}
      const res = await fetch('/demo-app/api/v1/tasks', {{
        method: 'POST',
        headers: {{ 'Content-Type': 'application/json' }},
        body: JSON.stringify({{ title }})
      }});
      if (res.ok) {{
        const data = await res.json();
        const li = document.createElement('li');
        li.textContent = '○ ' + data.title;
        document.getElementById('task-list').append(li);
        input.value = '';
        msg.textContent = 'Created task via POST /demo-app/api/v1/tasks (HTTP 201).';
      }} else {{
        msg.textContent = 'Failed to create task (HTTP ' + res.status + ').';
      }}
    }});
    document.getElementById('report-btn').addEventListener('click', async () => {{
      const msg = document.getElementById('demo-msg');
      const res = await fetch('/demo-app/api/v1/reports/summary');
      const data = await res.json().catch(() => ({{}}));
      msg.textContent = res.ok
        ? 'Reports summary loaded.'
        : 'HTTP ' + res.status + ': ' + (data.detail || 'Reports service unavailable');
    }});
  </script>
</body>
</html>"""
        return HTMLResponse(html, headers=_demo_headers())

    @router.get("/login", response_class=HTMLResponse)
    def demo_login_page():
        html = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="git-commit" content="{DEMO_COMMIT_SHA}">
  <title>TaskFlow Sign In</title>
  <style>
    body {{ font-family: system-ui, sans-serif; background: #0f172a; color: #e2e8f0; padding: 2rem; }}
    form {{ max-width: 24rem; margin: 0 auto; background: #1e293b; padding: 1.5rem; border-radius: 10px; border: 1px solid #334155; display: grid; gap: .75rem; }}
    input, button {{ font: inherit; padding: .55rem .7rem; border-radius: 6px; }}
    input {{ border: 1px solid #475569; background: #0f172a; color: #f8fafc; }}
    button {{ border: 0; background: #f59e0b; color: #0f172a; font-weight: 600; cursor: pointer; }}
  </style>
</head>
<body>
  <form method="post" action="/demo-app/api/v1/login">
    <h1 style="margin:0;font-size:1.25rem;">TaskFlow Demo Sign In</h1>
    <label for="username">Email</label>
    <input id="username" name="username" type="email" value="demo@taskflow.local" required>
    <label for="password">Password</label>
    <input id="password" name="password" type="password" value="DemoPass123!" required>
    <button type="submit">Sign in</button>
  </form>
</body>
</html>"""
        return HTMLResponse(html, headers=_demo_headers())

    @router.post("/api/v1/login")
    def demo_login_submit(username: str = Form(...), password: str = Form(...)):
        if username == DEMO_TEST_ACCOUNT["username"] and password == DEMO_TEST_ACCOUNT["password"]:
            resp = RedirectResponse(url="/demo-app/api/v1/profile", status_code=303)
            resp.set_cookie("taskflow_session", "valid-demo-user", httponly=True, samesite="lax")
            resp.headers["X-Git-Commit"] = DEMO_COMMIT_SHA
            return resp
        raise HTTPException(status_code=401, detail="Invalid demo credentials")

    @router.get("/api/v1/profile")
    def demo_profile(response: Response, taskflow_session: str | None = Cookie(default=None)):
        response.headers["X-Git-Commit"] = DEMO_COMMIT_SHA
        if taskflow_session != "valid-demo-user":
            raise HTTPException(status_code=401, detail="Login required")
        return {"user": DEMO_TEST_ACCOUNT["username"], "role": "tester", "tasks_assigned": len(_DEMO_TASKS)}

    @router.get("/api/v1/health")
    def demo_health(response: Response):
        response.headers["X-Git-Commit"] = DEMO_COMMIT_SHA
        return {"status": "ok", "commit_sha": DEMO_COMMIT_SHA}

    @router.get("/api/v1/tasks")
    def demo_list_tasks(response: Response):
        response.headers["X-Git-Commit"] = DEMO_COMMIT_SHA
        return {"tasks": _DEMO_TASKS[:20], "count": len(_DEMO_TASKS)}

    @router.post("/api/v1/tasks", status_code=201)
    def demo_create_task(payload: dict[str, Any], response: Response):
        response.headers["X-Git-Commit"] = DEMO_COMMIT_SHA
        title = str(payload.get("title", "")).strip()[:120]
        if not title:
            raise HTTPException(status_code=400, detail="Task title is required.")
        item = {"id": len(_DEMO_TASKS) + 1, "title": title, "done": False}
        if len(_DEMO_TASKS) < 30:
            _DEMO_TASKS.append(item)
        return item

    @router.get("/api/v1/auth/status")
    def demo_auth_status(response: Response):
        response.headers["X-Git-Commit"] = DEMO_COMMIT_SHA
        return {"authenticated": False, "provider": "local-session", "password_policy": "min-12-chars"}

    @router.get("/api/v1/reports/summary")
    def demo_broken_reports():
        return JSONResponse(
            {"detail": "Report generator service is not configured"},
            status_code=500,
            headers=_demo_headers(),
        )

    @router.get("/api/v1/logout")
    def demo_side_effect_logout(response: Response):
        response.headers["X-Git-Commit"] = DEMO_COMMIT_SHA
        return {"logged_out": True, "warning": "GET route with side effect"}

    return router


def static_recheck_file(
    files: dict[str, str],
    file_path: str,
    symbol_hint: str = "",
) -> dict[str, Any]:
    """Read-only static recheck of a specific file inside a project's stored redacted snapshot.

    Never reads host disk and never executes code. Rejects path traversal and missing paths.
    """
    clean = (file_path or "").strip().replace("\\", "/").lstrip("/")
    if not clean or ".." in clean.split("/") or clean.startswith("~"):
        raise HTTPException(400, "Invalid relative repository file path.")

    if clean not in files:
        # Case-insensitive or suffix match fallback for employee convenience
        low = clean.lower()
        exact_ci = [k for k in files if k.lower() == low]
        if exact_ci:
            clean = exact_ci[0]
        else:
            suggestions = [k for k in sorted(files) if low in k.lower()][:5]
            hint = f" Did you mean: {', '.join(suggestions)}?" if suggestions else ""
            raise HTTPException(404, f"File '{clean}' was not found in the scanned repository snapshot.{hint}")

    content = files[clean]
    lines = content.splitlines()
    hint_low = (symbol_hint or "").strip().lower()

    matches: list[dict[str, Any]] = []
    for lineno, line in enumerate(lines, start=1):
        stripped = line.strip()
        if not stripped:
            continue
        is_symbol = any(pat.search(line) for pat in _SYMBOL_PATTERNS)
        is_hint = bool(hint_low and hint_low in stripped.lower())
        if is_symbol or is_hint:
            matches.append({"line": lineno, "text": stripped[:180], "matched_hint": is_hint})
            if len(matches) >= 12:
                break

    if not matches and lines:
        for lineno, line in enumerate(lines[:5], start=1):
            if line.strip():
                matches.append({"line": lineno, "text": line.strip()[:180], "matched_hint": False})

    return {
        "file_path": clean,
        "line_count": len(lines),
        "matches": matches,
        "checked_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "executed_on_host": False,
    }
