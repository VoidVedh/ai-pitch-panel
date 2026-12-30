"""Regression tests for strict claim-to-evidence citation matching, partial shark failure reporting,
and rejected test-account login detection."""

from __future__ import annotations

import socket
import threading
import time

import httpx
import uvicorn

import app
from pitch_panel.explorer_worker import run_exploration
from pitch_panel.llm import ClaimExtractionResponse
from pitch_panel.panel import SingleSharkJudgment, match_claims_to_evidence, run_panel_turn


def test_one_common_word_is_not_evidence():
    claim = {"claim": "Users get blockchain fraud detection", "english_terms": ["users", "blockchain", "fraud"]}
    result = match_claims_to_evidence(
        pitch_text=claim["claim"],
        files={"a.py": "# our users\ndef f(): pass\n"},
        features=[],
        llm_caller=lambda *a, **k: ClaimExtractionResponse(claims=[claim]),
        embed_fn=lambda *a, **k: None,
    )
    assert result[0][0]["code_citations"] == []
    assert result[0][0]["evidence_signal"] == "not_found_in_evidence"


def test_failed_shark_is_recorded_in_deliberation():
    def fake_claims(*a, **k):
        return ClaimExtractionResponse(
            claims=[{"claim": "Billing supports Stripe", "english_terms": ["billing", "stripe"]}],
            detected_language="en",
        )

    def fake_shark(shark, sys_p, user_payload, schema):
        if shark == "Logic":
            raise RuntimeError("Simulated malformed JSON from model")
        if shark == "Code":
            return SingleSharkJudgment(
                shark="Code",
                has_doubt=True,
                severity=8,
                claim="Billing supports Stripe",
                evidence="not found in scanned repository",
                question="I couldn't find Stripe billing in the repo — is it planned?",
                better_answer="",
            )
        return SingleSharkJudgment(shark=shark, has_doubt=False, severity=0)

    out = run_panel_turn(
        project_id=None,
        visitor="client",
        section="Demo",
        pitch_text="Billing supports Stripe.",
        files={"app.py": "def health(): return {'ok': True}\n"},
        features=[],
        already_asked=[],
        claim_llm_caller=fake_claims,
        shark_llm_caller=fake_shark,
        moderator_caller=lambda *a, **k: (_ for _ in ()).throw(RuntimeError("use deterministic fallback")),
        embed_fn=lambda *a, **k: None,
    )
    by_shark = {d["shark"]: d for d in out["deliberation"]}
    assert set(by_shark.keys()) == {"Market", "Code", "UI/UX", "Logic", "Security"}
    assert by_shark["Logic"]["has_doubt"] is False
    assert by_shark["Logic"]["evidence"] == "No usable answer from the model"


def test_explorer_worker_detects_rejected_test_login(tmp_path):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        port = int(s.getsockname()[1])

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

        res = run_exploration(
            {
                "base_url": base,
                "allowed_hosts": ["127.0.0.1"],
                "approved_paths": ["/demo-app/api/v1/health"],
                "screenshot_dir": str(tmp_path / "shots"),
                "test_account": {
                    "login_url": "/demo-app/login",
                    "username": "demo@taskflow.local",
                    "password": "WRONG_PASSWORD_999",
                },
            }
        )
        assert res["login"]["performed"] is True
        assert res["login"]["success"] is False
        assert "401" in res["login"]["detail"]
    finally:
        server.should_exit = True
        t.join(timeout=5)
