"""Phase 4 tests: claim-evidence comparison, 5 separate shark evaluations, moderator selection,
visitor personas, duplicate suppression, non-accusatory tone, answer evaluation, and max-1 follow-up."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

import app
from pitch_panel.auth import RATE_LIMITER, register_user
from pitch_panel.db import init_db, save_new_project
from pitch_panel.llm import ClaimExtractionResponse, ExtractedClaim
from pitch_panel.panel import (
    ALL_SHARKS,
    AnswerJudgmentResponse,
    ModeratorSelection,
    SingleSharkJudgment,
    enforce_non_accusatory_tone,
    is_duplicate_question,
    run_panel_turn,
)


@pytest.fixture
def p4_db(tmp_path, monkeypatch):
    db_file = tmp_path / "phase4.db"
    monkeypatch.setenv("DB_PATH", str(db_file))
    monkeypatch.setenv("CHROMA_DIR", str(tmp_path / "chroma"))
    RATE_LIMITER.reset()
    init_db(db_file)
    return db_file


def test_non_accusatory_guardrail_and_duplicate_suppression():
    raw = "You lied about billing — that's a fake feature and a false claim!"
    cleaned = enforce_non_accusatory_tone(raw)
    assert "lied" not in cleaned.lower()
    assert "fake feature" not in cleaned.lower()
    assert "false claim" not in cleaned.lower()
    assert "couldn't find" in cleaned.lower()

    asked = ["I couldn't find billing invoice generation in main.py — where is it implemented?"]
    assert is_duplicate_question(
        "I couldn't find billing invoice generation in main.py — where is it implemented?",
        asked,
    )
    assert is_duplicate_question(
        "Where is billing invoice generation implemented in main.py? I couldn't find it.",
        asked,
    )
    assert not is_duplicate_question("How do you enforce password complexity and rate limiting on login?", asked)


def test_five_sharks_evaluate_independently_and_moderator_selects_for_visitor():
    sharks_called: list[str] = []

    def fake_claims(sys_p, text, schema):
        return ClaimExtractionResponse(
            detected_language="en",
            claims=[
                ExtractedClaim(
                    claim="Reports summary works end to end",
                    english_terms=["reports", "summary"],
                    category="feature",
                ),
                ExtractedClaim(
                    claim="All endpoints use strict RBAC security",
                    english_terms=["rbac", "security", "auth", "role"],
                    category="security",
                ),
            ],
        )

    def fake_shark(shark, sys_p, user_payload, schema):
        sharks_called.append(shark)
        if shark == "Security":
            return SingleSharkJudgment(
                shark="Security",
                has_doubt=True,
                severity=9,
                claim="All endpoints use strict RBAC security",
                evidence="main.py:1-10 (no role check found on /api/v1/tasks)",
                question="I couldn't find role checks on /api/v1/tasks — how are permissions enforced?",
                better_answer="Explain which endpoints are public vs role-protected and show the middleware.",
            )
        if shark == "Code":
            return SingleSharkJudgment(
                shark="Code",
                has_doubt=True,
                severity=8,
                claim="Reports summary works end to end",
                evidence="GET /api/v1/reports/summary measured partial (HTTP 500)",
                question="I saw /api/v1/reports/summary returned HTTP 500 during demo check — is that still in progress?",
                better_answer="Be upfront that reports summary is partial and show the working tasks endpoint first.",
            )
        return SingleSharkJudgment(shark=shark, has_doubt=False, severity=0)

    def fake_moderator(sys_p, mod_input, schema):
        assert "auditor" in sys_p.lower()
        return ModeratorSelection(selected_shark="Security", reason="Critical access control question for auditor.")

    files = {"main.py": "def list_tasks():\n    return []\n"}
    features = [
        {"name": "GET /api/v1/reports/summary", "path": "/api/v1/reports/summary", "measured_status": "partial", "status": "partial", "evidence": "main.py:50"},
    ]

    result = run_panel_turn(
        project_id="p4_test",
        visitor="auditor",
        section="Demo",
        pitch_text="Our reports summary works end to end and every endpoint uses strict RBAC security.",
        files=files,
        features=features,
        already_asked=[],
        claim_llm_caller=fake_claims,
        shark_llm_caller=fake_shark,
        moderator_caller=fake_moderator,
        embed_fn=lambda t: None,
    )

    # All 5 sharks MUST have evaluated separately!
    assert sharks_called == list(ALL_SHARKS)
    assert len(result["deliberation"]) == 5
    assert result["winner"]["shark"] == "Security"
    assert "main.py" in result["winner"]["evidence"]
    # Claim-evidence comparison captured the mismatch on reports/summary
    signals = {c["claim"]: c["evidence_signal"] for c in result["claim_comparisons"]}
    assert signals["Reports summary works end to end"] == "mismatch_with_measured_app"


def test_answer_evaluation_and_single_followup_limit(p4_db, monkeypatch):
    client = TestClient(app.app)
    reg = client.post(
        "/api/auth/register",
        json={"email": "panel@company.com", "display_name": "Panel Dev", "password": "StrongPassword123!"},
    ).json()
    csrf = reg["csrf_token"]
    uid = reg["user"]["id"]

    proj = save_new_project(
        owner_id=uid,
        repo_url="https://github.com/org/app",
        live_url="http://127.0.0.1:8001",
        description="Demo app",
        commit_sha="abc1234",
        files={"auth.py": "def check_auth(): pass\n"},
        features=[],
        secret_findings=[],
    )
    pid = proj["id"]

    monkeypatch.setattr(
        app,
        "run_panel_turn",
        lambda **kw: {
            "winner": {
                "shark": "Security",
                "claim": "Encrypted tokens",
                "evidence": "auth.py:1",
                "question": "I couldn't find key rotation in auth.py — how do you protect stored tokens?",
                "better_answer": "Explain Fernet encryption and env-managed keys.",
            },
            "moderator_reason": "Top security doubt",
            "deliberation": [],
            "claim_comparisons": [],
            "detected_language": "en",
        },
    )

    # 1. Pitch produces a shark question
    p_resp = client.post(
        f"/api/projects/{pid}/pitch",
        headers={"X-CSRF-Token": csrf},
        json={"section": "Proof", "text": "We encrypt all user tokens.", "visitor": "auditor"},
    )
    assert p_resp.status_code == 200
    qid = p_resp.json()["id"]

    # 2. Employee submits a weak/partial answer -> shark asks ONE follow-up
    monkeypatch.setattr(
        app,
        "evaluate_employee_answer",
        lambda **kw: AnswerJudgmentResponse(
            verdict="partial" if kw["allow_followup"] else "strong",
            feedback="Good start, but specify which cipher and where the key lives." if kw["allow_followup"] else "Clear, evidence-backed explanation!",
            better_answer="We encrypt tokens with Fernet (AES + HMAC) using ENCRYPTION_KEY from env.",
            needs_followup=kw["allow_followup"],
            followup_question="Where is the encryption key stored outside the repository?" if kw["allow_followup"] else "",
        ),
    )

    ans1 = client.post(
        f"/api/projects/{pid}/questions/{qid}/answer",
        headers={"X-CSRF-Token": csrf},
        json={"answer": "We encrypt them in SQLite."},
    )
    assert ans1.status_code == 200
    body1 = ans1.json()
    assert body1["verdict"] == "partial"
    assert body1["needs_followup"] is True
    assert "encryption key" in body1["followup_question"].lower()

    # Re-answering initial question is blocked
    dup_ans = client.post(
        f"/api/projects/{pid}/questions/{qid}/answer",
        headers={"X-CSRF-Token": csrf},
        json={"answer": "Second try"},
    )
    assert dup_ans.status_code == 400

    # 3. Employee answers the single allowed follow-up
    fu1 = client.post(
        f"/api/projects/{pid}/questions/{qid}/followup",
        headers={"X-CSRF-Token": csrf},
        json={"answer": "The Fernet key is injected via the ENCRYPTION_KEY environment variable."},
    )
    assert fu1.status_code == 200
    assert fu1.json()["verdict"] == "strong"
    assert fu1.json()["needs_followup"] is False

    # 4. Attempting a second follow-up is strictly rejected (max 1 follow-up!)
    fu2 = client.post(
        f"/api/projects/{pid}/questions/{qid}/followup",
        headers={"X-CSRF-Token": csrf},
        json={"answer": "Another follow-up"},
    )
    assert fu2.status_code == 400
    assert "one follow-up" in fu2.json()["detail"].lower()
