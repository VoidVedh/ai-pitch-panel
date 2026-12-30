"""Tests for built-in TaskFlow Demo Sandbox, Point-to-File static recheck,
Markdown/JSON report export, and enhanced /api/health telemetry."""

from __future__ import annotations

import json
import socket
import threading
import time

import httpx
import pytest
import uvicorn
from fastapi.testclient import TestClient

import app
from pitch_panel.auth import RATE_LIMITER
from pitch_panel.db import init_db
from pitch_panel.demo_sandbox import DEMO_COMMIT_SHA


@pytest.fixture
def feature_env(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    db_file = data_dir / "pitch_panel.db"
    monkeypatch.setenv("DB_PATH", str(db_file))
    monkeypatch.setenv("CHROMA_DIR", str(data_dir / "chroma"))
    RATE_LIMITER.reset()
    init_db(db_file)
    return data_dir


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def test_security_headers_main_vs_demo_sandbox_and_health(feature_env):
    client = TestClient(app.app)

    # Main UI stays strictly DENY / frame-ancestors 'none'
    r_home = client.get("/")
    assert r_home.status_code == 200
    assert r_home.headers["x-frame-options"] == "DENY"
    assert "frame-ancestors 'none'" in r_home.headers["content-security-policy"]
    assert "frame-src 'self'" in r_home.headers["content-security-policy"]

    # Built-in /demo-app allows SAMEORIGIN framing only and exposes commit header + meta tag
    r_demo = client.get("/demo-app")
    assert r_demo.status_code == 200
    assert r_demo.headers["x-frame-options"] == "SAMEORIGIN"
    assert "frame-ancestors 'self'" in r_demo.headers["content-security-policy"]
    assert r_demo.headers["x-git-commit"] == DEMO_COMMIT_SHA
    assert f'content="{DEMO_COMMIT_SHA}"' in r_demo.text

    # Demo API endpoints behave authentically (working tasks + 500 reports)
    assert client.get("/demo-app/api/v1/health").status_code == 200
    assert client.post("/demo-app/api/v1/tasks", json={"title": "Verify sandbox"}).status_code == 201
    assert client.get("/demo-app/api/v1/reports/summary").status_code == 500

    # Enhanced /api/health telemetry
    h = client.get("/api/health")
    assert h.status_code == 200
    hj = h.json()
    assert hj["status"] == "ok"
    assert hj["database"] == "ok"
    assert hj["local_voice"]["audio_stored"] is False
    assert isinstance(hj["local_mediapipe_ready"], bool)


def test_one_click_demo_project_file_recheck_and_markdown_export(feature_env):
    client = TestClient(app.app)
    reg = client.post(
        "/api/auth/register",
        json={"email": "demo@company.com", "display_name": "Demo User", "password": "DemoStrongPass123!"},
    ).json()
    csrf = reg["csrf_token"]

    # CSRF enforced on /api/projects/demo
    assert client.post("/api/projects/demo").status_code == 403

    # Create demo sandbox project in one click
    res = client.post("/api/projects/demo", headers={"X-CSRF-Token": csrf})
    assert res.status_code == 200, res.text
    proj = res.json()
    pid = proj["id"]
    assert proj["is_demo"] is True
    assert proj["commit_sha"] == DEMO_COMMIT_SHA
    assert proj["has_test_creds"] is True
    assert proj["indexed_chunks"] > 0
    assert "backend/routers/reports.py" in proj["file_paths"]

    paths = {f["path"]: f for f in proj["features"]}
    assert "/demo-app/api/v1/tasks" in paths
    assert "/demo-app/api/v1/reports/summary" in paths
    assert "/demo-app/api/v1/logout" in paths
    assert paths["/demo-app/api/v1/logout"]["risk_level"] == "side_effect"

    # Point-to-File static recheck (read-only, preserves measured_status)
    report_idx = next(i for i, f in enumerate(proj["features"]) if f["path"] == "/demo-app/api/v1/reports/summary")
    orig_measured = proj["features"][report_idx].get("measured_status")

    # Path traversal must be rejected cleanly
    bad_trav = client.post(
        f"/api/projects/{pid}/feature/recheck-file",
        headers={"X-CSRF-Token": csrf},
        json={"index": report_idx, "file_path": "../../etc/passwd"},
    )
    assert bad_trav.status_code == 400

    # Missing file returns 404 with helpful suggestion
    missing = client.post(
        f"/api/projects/{pid}/feature/recheck-file",
        headers={"X-CSRF-Token": csrf},
        json={"index": report_idx, "file_path": "reports.py"},
    )
    assert missing.status_code == 404
    assert "backend/routers/reports.py" in missing.json()["detail"]

    # Valid static recheck succeeds and attaches employee_file_pointer separately
    ok_recheck = client.post(
        f"/api/projects/{pid}/feature/recheck-file",
        headers={"X-CSRF-Token": csrf},
        json={"index": report_idx, "file_path": "backend/routers/reports.py", "symbol_hint": "reports_summary"},
    )
    assert ok_recheck.status_code == 200, ok_recheck.text
    rj = ok_recheck.json()
    assert rj["recheck"]["executed_on_host"] is False
    assert rj["recheck"]["file_path"] == "backend/routers/reports.py"
    assert any("reports_summary" in m["text"] for m in rj["recheck"]["matches"])
    updated_feat = rj["project"]["features"][report_idx]
    assert updated_feat.get("measured_status") == orig_measured
    assert updated_feat["employee_file_pointer"]["file_path"] == "backend/routers/reports.py"

    # Markdown report export
    md_resp = client.get(f"/api/projects/{pid}/report/export?format=md")
    assert md_resp.status_code == 200
    assert md_resp.headers["content-type"].startswith("text/markdown")
    assert "attachment;" in md_resp.headers["content-disposition"]
    assert "# AI Pitch Panel — Rehearsal Report" in md_resp.text
    assert "## Score Breakdown" in md_resp.text
    assert "## Security Hygiene Summary" in md_resp.text
    assert "backend/routers/reports.py" in md_resp.text
    assert "never stored on the server" in md_resp.text

    # JSON report export
    json_resp = client.get(f"/api/projects/{pid}/report/export?format=json")
    assert json_resp.status_code == 200
    parsed = json.loads(json_resp.text)
    assert parsed["project"]["id"] == pid
    assert "readiness_score" in parsed["coaching_report"]

    # Cross-user access blocked on both recheck-file and report export
    other = TestClient(app.app)
    other_reg = other.post(
        "/api/auth/register",
        json={"email": "other@company.com", "display_name": "Other User", "password": "OtherStrongPass123!"},
    ).json()
    assert other.get(f"/api/projects/{pid}/report/export?format=md").status_code == 403
    assert other.post(
        f"/api/projects/{pid}/feature/recheck-file",
        headers={"X-CSRF-Token": other_reg["csrf_token"]},
        json={"index": report_idx, "file_path": "backend/routers/reports.py"},
    ).status_code == 403


def test_demo_sandbox_live_playwright_recheck_end_to_end(feature_env):
    """Run real Playwright demo check against the built-in `/demo-app` served on an ephemeral local port."""
    port = _free_port()
    config = uvicorn.Config(app.app, host="127.0.0.1", port=port, log_level="error")
    server = uvicorn.Server(config)
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    base = f"http://127.0.0.1:{port}"
    try:
        for _ in range(40):
            try:
                if httpx.get(f"{base}/api/health", timeout=1.0).status_code == 200:
                    break
            except Exception:
                time.sleep(0.1)

        with httpx.Client(base_url=base, timeout=60.0) as client:
            reg = client.post(
                "/api/auth/register",
                json={"email": "live@company.com", "display_name": "Live Tester", "password": "LiveStrongPass123!"},
            ).json()
            csrf = reg["csrf_token"]

            proj = client.post("/api/projects/demo", headers={"X-CSRF-Token": csrf}).json()
            pid = proj["id"]
            safe_indices = [
                i for i, f in enumerate(proj["features"])
                if f.get("risk_level") == "safe" and f.get("method") == "get"
            ]
            assert safe_indices

            checked = client.post(
                f"/api/projects/{pid}/recheck",
                headers={"X-CSRF-Token": csrf},
                json={"approved_indices": safe_indices, "use_browser": True},
            )
            assert checked.status_code == 200, checked.text
            data = checked.json()
            assert data["commit_match"] == "matched"
            by_name = {f["name"]: f for f in data["features"]}
            assert by_name["GET /demo-app/api/v1/tasks"]["measured_status"] == "working"
            assert by_name["POST /demo-app/api/v1/tasks"]["measured_status"] == "untested"
            assert by_name["GET /demo-app/api/v1/profile"]["measured_status"] == "working"
            assert by_name["GET /demo-app/api/v1/reports/summary"]["measured_status"] == "partial"
            assert by_name["GET /demo-app/api/v1/logout"]["measured_status"] == "untested"
            assert len(data["screenshots"]) >= 2
    finally:
        server.should_exit = True
        t.join(timeout=5)
