"""Phase 3 tests: ChromaDB indexing, isolated Playwright explorer with test accounts & screenshots,
deployed commit vs repo HEAD check, 5-state fact sheet separating measured vs employee override,
and Spring/Django/PHP/Next.js route detection."""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

import app
from pitch_panel.auth import RATE_LIMITER
from pitch_panel.db import init_db
from pitch_panel.explorer import compare_commits
from pitch_panel.indexer import delete_project_index, index_project_code, query_project_code
from pitch_panel.routes_detector import detect_routes

ROOT = Path(__file__).resolve().parent.parent


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _wait_ready(url: str, timeout: float = 15.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            r = httpx.get(url, timeout=2.0)
            if r.status_code < 500:
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.2)
    raise RuntimeError(f"Service not ready at {url}")


@pytest.fixture
def env_p3(tmp_path, monkeypatch):
    db_file = tmp_path / "phase3.db"
    monkeypatch.setenv("DB_PATH", str(db_file))
    monkeypatch.setenv("CHROMA_DIR", str(tmp_path / "chroma"))
    monkeypatch.setenv("ALLOW_LOCAL_REPOS", "1")
    app.ALLOWED = {"127.0.0.1", "localhost"}
    RATE_LIMITER.reset()
    init_db(db_file)
    return tmp_path


def test_chromadb_indexing_query_and_deletion(env_p3):
    files = {
        "auth/tokens.py": "def verify_jwt_signature(token: str):\n    return decode_hs256(token)\n",
        "billing/invoices.py": "def create_stripe_invoice(customer_id: str, amount_cents: int):\n    return charge(customer_id, amount_cents)\n",
        "ui/theme.css": "body { color: #eee; background: #111; }\n",
    }
    info = index_project_code("p3_chroma_test", files, embed_fn=lambda texts: None)
    assert info["indexed_chunks"] >= 3

    hits = query_project_code("p3_chroma_test", "stripe invoice billing charge", top_k=3, embed_fn=lambda texts: None)
    assert hits
    assert any("billing/invoices.py" in h["file"] for h in hits)

    delete_project_index("p3_chroma_test")
    assert query_project_code("p3_chroma_test", "stripe invoice", top_k=3, embed_fn=lambda texts: None) == []


def test_detect_routes_spring_django_php_nextjs():
    files = {
        # Spring Boot
        "src/main/java/com/acme/OrderController.java": (
            '@RestController\n@RequestMapping("/api/v2/orders")\n'
            'public class OrderController {\n'
            '  @GetMapping("/list")\n  public List<Order> list() { return List.of(); }\n'
            '  @PostMapping("/create")\n  public Order create() { return null; }\n'
            '}\n'
        ),
        # Django root urls + included sub-app urls
        "myproj/urls.py": (
            "from django.urls import path, include\n"
            "urlpatterns = [\n"
            "    path('api/v1/', include('billing.urls')),\n"
            "    path('health/', health_view),\n"
            "]\n"
        ),
        "billing/urls.py": (
            "from django.urls import path\n"
            "urlpatterns = [\n"
            "    path('invoices/', invoice_list),\n"
            "]\n"
        ),
        # PHP / Laravel Route::prefix()->group()
        "routes/api.php": (
            "<?php\n"
            "Route::prefix('/v1/reports')->group(function () {\n"
            "    Route::get('/daily', [ReportController::class, 'daily']);\n"
            "});\n"
            "Route::get('/status', [StatusController::class, 'index']);\n"
        ),
        # Next.js App Router + Pages API
        "app/api/projects/route.ts": (
            "export async function GET() { return Response.json([]); }\n"
            "export async function POST() { return Response.json({ok:true}); }\n"
        ),
        "pages/api/health.ts": "export default function handler(req, res) { res.json({ok: true}); }\n",
    }

    routes = detect_routes(files)
    sigs = {(r["framework"], r["method"], r["path"], r["prefix_resolved"]) for r in routes}

    assert ("spring", "get", "/api/v2/orders/list", True) in sigs
    assert ("spring", "post", "/api/v2/orders/create", True) in sigs
    assert ("django", "get", "/health", True) in sigs
    assert ("django", "get", "/api/v1/invoices", True) in sigs
    assert ("php", "get", "/v1/reports/daily", True) in sigs
    assert ("php", "get", "/status", True) in sigs
    assert ("nextjs", "get", "/api/projects", True) in sigs
    assert ("nextjs", "post", "/api/projects", True) in sigs
    assert ("nextjs", "get", "/api/health", True) in sigs


def test_commit_comparison():
    assert compare_commits("a1b2c3d4e5f67890", "a1b2c3d") == "matched"
    assert compare_commits("a1b2c3d4e5f67890", "v2.1+a1b2c3d4") == "matched"
    assert compare_commits("a1b2c3d4e5f67890", "deadbeef1234") == "mismatch"
    assert compare_commits("a1b2c3d4e5f67890", "") == "untested"
    assert compare_commits("a1b2c3d4e5f67890", "sample-v1") == "untested"


def test_playwright_explorer_test_account_screenshots_commit_and_override_separation(env_p3):
    # Create a real git repo for sample_app and get its HEAD commit SHA
    repo = env_p3 / "sample_git"
    repo.mkdir()
    shutil.copy(ROOT / "sample_app" / "main.py", repo / "main.py")
    subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "T"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "t@e.com"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "add", "."], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)
    head_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()

    sample_port = _free_port()
    sample_env = {**os.environ, "DEPLOYED_COMMIT": head_sha[:12]}
    sample_proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "sample_app.main:app", "--host", "127.0.0.1", "--port", str(sample_port)],
        cwd=ROOT,
        env=sample_env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )

    try:
        _wait_ready(f"http://127.0.0.1:{sample_port}/api/v1/health")

        client = TestClient(app.app)
        reg = client.post(
            "/api/auth/register",
            json={"email": "evi@company.com", "display_name": "Evi Dev", "password": "StrongPassword123!"},
        ).json()
        csrf = reg["csrf_token"]

        # Submit project WITH encrypted test account credentials
        created = client.post(
            "/api/projects",
            headers={"X-CSRF-Token": csrf},
            json={
                "repo": f"file://{repo}",
                "url": f"http://127.0.0.1:{sample_port}",
                "description": "TaskFlow with auth",
                "consent": True,
                "test_account": {
                    "login_url": "/login",
                    "username": "demo@taskflow.local",
                    "password": "DemoPass123!",
                },
            },
        )
        assert created.status_code == 200, created.text
        proj = created.json()
        pid = proj["id"]
        assert proj["indexed_chunks"] >= 1
        assert proj["has_test_creds"] is True
        assert "DemoPass123!" not in str(proj)

        # Find indices of safe routes (/api/v1/health, /api/v1/profile, /api/v1/reports/summary)
        # Deliberately DO NOT approve /api/v1/logout!
        path_to_idx = {f["path"]: i for i, f in enumerate(proj["features"])}
        approve = [path_to_idx["/api/v1/health"], path_to_idx["/api/v1/profile"], path_to_idx["/api/v1/reports/summary"]]

        # Employee sets manual override "planned" on /api/v1/reports/summary BEFORE demo check
        override_resp = client.post(
            f"/api/projects/{pid}/feature",
            headers={"X-CSRF-Token": csrf},
            json={"index": path_to_idx["/api/v1/reports/summary"], "status": "planned", "note": "Scheduled for Sprint 12"},
        )
        assert override_resp.status_code == 200

        # Run Demo Check with real Playwright explorer + test account login + screenshots!
        recheck = client.post(
            f"/api/projects/{pid}/recheck",
            headers={"X-CSRF-Token": csrf},
            json={"approved_indices": approve, "use_browser": True},
        )
        assert recheck.status_code == 200, recheck.text
        after = recheck.json()

        # Verify commit SHA matched repo HEAD!
        assert after["commit_match"] == "matched"
        assert after["deployed_commit"].startswith(head_sha[:7])
        assert after["exploration"]["login"]["performed"] is True
        assert after["exploration"]["login"]["success"] is True

        # Verify screenshots were captured and are served to owner
        assert len(after["screenshots"]) >= 3
        shot_url = after["screenshots"][0]["url"]
        shot_resp = client.get(shot_url)
        assert shot_resp.status_code == 200
        assert shot_resp.content[:8] == b"\x89PNG\r\n\x1a\n"

        # Verify authenticated /api/v1/profile worked thanks to test-account login!
        by_path = {f["path"]: f for f in after["features"]}
        assert by_path["/api/v1/health"]["measured_status"] == "working"
        assert by_path["/api/v1/profile"]["measured_status"] == "working"

        # Verify measured_status ("partial") stayed SEPARATE from employee_override ("planned")!
        rep_feat = by_path["/api/v1/reports/summary"]
        assert rep_feat["measured_status"] == "partial"
        assert rep_feat["employee_override"] == "planned"
        assert rep_feat["status"] == "planned"

        # Verify unapproved /api/v1/logout was NEVER touched
        assert by_path["/api/v1/logout"]["measured_status"] == "untested"

        # Another user cannot fetch owner's private screenshots (403)
        other = TestClient(app.app)
        other.post(
            "/api/auth/register",
            json={"email": "other@company.com", "display_name": "Other User", "password": "OtherStrongPass123!"},
        )
        assert other.get(shot_url).status_code == 403
    finally:
        sample_proc.terminate()
        sample_proc.wait(timeout=5)
