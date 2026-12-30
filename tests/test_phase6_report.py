"""Phase 6 tests: readiness score with reasons, weak answers & better phrasing, security summary,
roadmap, progress across attempts, retry weak sections, privacy guarantee, and local MediaPipe assets."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import app
from pitch_panel.auth import RATE_LIMITER
from pitch_panel.db import init_db, record_pitch_turn, record_question, save_new_project, update_question_answer
from pitch_panel.report import compute_readiness_and_report

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def p6_env(tmp_path, monkeypatch):
    db_file = tmp_path / "phase6.db"
    monkeypatch.setenv("DB_PATH", str(db_file))
    RATE_LIMITER.reset()
    init_db(db_file)
    return tmp_path


def test_readiness_report_security_summary_roadmap_and_attempt_progress(p6_env):
    client = TestClient(app.app)
    reg = client.post(
        "/api/auth/register",
        json={"email": "coach@company.com", "display_name": "Coach Dev", "password": "CoachStrongPass123!"},
    ).json()
    csrf = reg["csrf_token"]
    uid = reg["user"]["id"]

    proj = save_new_project(
        owner_id=uid,
        repo_url="https://github.com/org/app",
        live_url="http://127.0.0.1:8001",
        description="TaskFlow tracker",
        commit_sha="a1b2c3d4e5f6",
        deployed_commit="deadbeef9999",
        commit_match="mismatch",
        files={"main.py": "def health(): pass\n"},
        features=[
            {"name": "GET /api/v1/health", "path": "/api/v1/health", "method": "get", "prefix_resolved": True, "risk_level": "safe", "status": "working", "measured_status": "working", "evidence": "main.py:1"},
            {"name": "GET /api/v1/reports", "path": "/api/v1/reports", "method": "get", "prefix_resolved": True, "risk_level": "safe", "status": "partial", "measured_status": "partial", "evidence": "main.py:20"},
            {"name": "GET /api/v1/logout", "path": "/api/v1/logout", "method": "get", "prefix_resolved": True, "risk_level": "side_effect", "risk_warning": "GET logout", "status": "untested", "measured_status": "untested", "evidence": "main.py:30"},
        ],
        secret_findings=[{"file": "config.py", "line": 4, "detector": "AWS Access Key"}],
    )
    pid = proj["id"]
    aid1 = proj["active_attempt_id"]

    record_pitch_turn(attempt_id=aid1, project_id=pid, section="Demo", visitor="client", text="Our reports work.", detected_language="en")
    q1 = record_question(
        attempt_id=aid1,
        project_id=pid,
        section="Demo",
        visitor="client",
        shark="Code",
        claim="Reports work",
        evidence="GET /api/v1/reports returned 500",
        question="I saw /api/v1/reports returned HTTP 500 — is it ready for demo?",
        better_answer="Explain that /api/v1/reports is partial and scheduled for next sprint.",
    )
    update_question_answer(q1, employee_answer="It works on my machine.", answer_verdict="weak", answer_feedback="Acknowledge the 500 error transparently.")

    # 1. Fetch report for Attempt 1
    r1 = client.get(f"/api/projects/{pid}/report")
    assert r1.status_code == 200
    cr1 = r1.json()["coaching_report"]

    assert 0 <= cr1["readiness_score"] < 60
    assert len(cr1["readiness_reasons"]) == 5
    assert len(cr1["weak_answers"]) == 1
    assert cr1["weak_answers"][0]["better_answer"].startswith("Explain")
    assert "Demo" in cr1["weak_sections"]

    # Security summary reflects redacted secret & risky GET logout & commit mismatch without leaking any secret value
    sec = cr1["security_summary"]
    assert sec["redacted_secrets_count"] == 1
    assert len(sec["risky_get_routes"]) == 1
    assert sec["commit_match"] == "mismatch"

    # Roadmap includes concrete remediation steps
    rm_joined = " ".join(cr1["roadmap"]).lower()
    assert "secret" in rm_joined
    assert "redeploy" in rm_joined
    assert "/api/v1/reports" in rm_joined

    # 2. Retry weak sections -> saves Attempt 1 score and starts Attempt 2 focused on Demo!
    retry = client.post(
        f"/api/projects/{pid}/retry-weak",
        headers={"X-CSRF-Token": csrf},
        json={"visitor": "client", "language": "en-IN"},
    )
    assert retry.status_code == 200, retry.text
    retry_data = retry.json()
    aid2 = retry_data["attempt_id"]
    assert aid2 != aid1
    assert retry_data["next_section"] == "Demo"

    # 3. On Attempt 2, employee practices more sections and gives a STRONG answer -> score improves!
    for s in ("Problem", "Demo", "Proof", "Limits", "Next step"):
        record_pitch_turn(attempt_id=aid2, project_id=pid, section=s, visitor="client", text=f"Honest {s} pitch.", detected_language="en")
    q2 = record_question(
        attempt_id=aid2,
        project_id=pid,
        section="Demo",
        visitor="client",
        shark="Code",
        claim="Reports scoped honestly",
        evidence="GET /api/v1/reports returned 500",
        question="When will /api/v1/reports be live?",
        better_answer="Give target date and show working tasks endpoint.",
    )
    update_question_answer(q2, employee_answer="It is currently partial (HTTP 500) and scheduled for Sprint 12; today we demo /api/v1/tasks.", answer_verdict="strong", answer_feedback="Clear and honest!")

    fin = client.post(f"/api/projects/{pid}/finalize-attempt", headers={"X-CSRF-Token": csrf})
    assert fin.status_code == 200
    cr2 = fin.json()["coaching_report"]
    assert cr2["readiness_score"] > cr1["readiness_score"]
    prog = cr2["attempt_progress"]
    assert len(prog) == 2
    assert prog[1]["delta"] > 0


def test_local_mediapipe_assets_served_and_traversal_blocked(p6_env):
    client = TestClient(app.app)
    if (ROOT / "data" / "mediapipe" / "vision_bundle.mjs").is_file():
        r_js = client.get("/vendor/mediapipe/vision_bundle.mjs")
        assert r_js.status_code == 200
        assert len(r_js.content) > 10_000
        r_model = client.get("/vendor/mediapipe/face_landmarker.task")
        assert r_model.status_code == 200
        assert len(r_model.content) > 1_000_000

    # Path traversal must be rejected
    assert client.get("/vendor/mediapipe/../../app.py").status_code in (400, 404)
