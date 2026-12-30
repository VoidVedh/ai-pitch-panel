"""Phase 1 test suite covering every known bug fix."""

from __future__ import annotations

import concurrent.futures
import json
import socket
import time
from typing import Any

import httpx
import pytest
from fastapi import HTTPException

import app
from pitch_panel.budget import build_budgeted_payload, chunk_text, estimate_tokens
from pitch_panel.llm import ClaimExtractionResponse, ExtractedClaim, SharkQuestionResponse, call_ollama_structured
from pitch_panel.probe import probe_approved_features
from pitch_panel.retrieval import retrieve_code_evidence
from pitch_panel.routes_detector import detect_routes
from pitch_panel.security import resolve_and_pin_url, safe_http_get, scan_and_redact


# ---------------------------------------------------------------------------
# Bug 8: URL checks — allowlist, IPv4-mapped, cloud metadata, DNS errors, DNS rebinding
# ---------------------------------------------------------------------------

def test_blocks_unlisted_and_metadata():
    app.ALLOWED = {
        "169.254.169.254",
        "169.254.170.2",
        "100.100.100.200",
        "fd00:ec2::254",
        "metadata.google.internal",
        "::ffff:169.254.169.254",
    }
    blocked_urls = [
        "http://example.com",
        "http://169.254.169.254/latest/meta-data/",
        "http://169.254.170.2/v2/credentials",
        "http://100.100.100.200/latest/meta-data/",
        "http://[fd00:ec2::254]/latest/meta-data/",
        "http://metadata.google.internal/computeMetadata/v1/",
        "http://[::ffff:169.254.169.254]/latest/meta-data/",
        "http://[::ffff:100.100.100.200]/",
        "http://0.0.0.0:8000/",
        "http://user:pass@127.0.0.1/",
        "file:///etc/passwd",
    ]
    for u in blocked_urls:
        with pytest.raises(HTTPException) as exc:
            app.check_url(u)
        assert exc.value.status_code == 400


def test_url_dns_error_returns_clean_400(monkeypatch):
    app.ALLOWED = {"nonexistent.example.invalid"}

    def failing_getaddrinfo(*args, **kwargs):
        raise socket.gaierror(8, "nodename nor servname provided")

    monkeypatch.setattr(socket, "getaddrinfo", failing_getaddrinfo)
    with pytest.raises(HTTPException) as exc:
        app.check_url("https://nonexistent.example.invalid/health")
    assert exc.value.status_code == 400
    assert "resolve" in exc.value.detail.lower()


def test_url_blocks_ipv4_mapped_and_external_dns_rebinding(monkeypatch):
    app.ALLOWED = {"rebind.example.com"}

    # External domain resolving to IPv4-mapped metadata address -> blocked
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *a, **kw: [(socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("::ffff:169.254.169.254", 80, 0, 0))],
    )
    with pytest.raises(HTTPException) as exc:
        app.check_url("http://rebind.example.com/health")
    assert exc.value.status_code == 400

    # External domain resolving to loopback (127.0.0.1) -> blocked (rebinding to internal host)
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *a, **kw: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 80))],
    )
    with pytest.raises(HTTPException) as exc2:
        app.check_url("http://rebind.example.com/health")
    assert exc2.value.status_code == 400


def test_safe_http_get_pins_resolved_ip_against_dns_rebinding(monkeypatch):
    """Even if a second DNS lookup would return 169.254.169.254, safe_http_get connects to the pinned safe IP."""
    calls = {"dns": 0}
    seen_requests: list[tuple[str, dict[str, str]]] = []

    def flipping_dns(*args, **kwargs):
        calls["dns"] += 1
        if calls["dns"] == 1:
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 80))]
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("169.254.169.254", 80))]

    monkeypatch.setattr(socket, "getaddrinfo", flipping_dns)

    def handler(request: httpx.Request) -> httpx.Response:
        seen_requests.append((str(request.url), dict(request.headers)))
        return httpx.Response(200, text="ok")

    transport = httpx.MockTransport(handler)
    with httpx.Client(transport=transport) as mock_client:
        resp = safe_http_get(
            "http://app.example.com/health",
            allowed_hosts={"app.example.com"},
            client=mock_client,
        )
    assert resp.status_code == 200
    assert calls["dns"] == 1  # DNS resolved strictly ONCE
    assert seen_requests[0][0].startswith("http://93.184.216.34/health")
    assert seen_requests[0][1]["host"] == "app.example.com"


# ---------------------------------------------------------------------------
# Bug 7: Proven secret scanner (redacts real secrets, does NOT damage normal code)
# ---------------------------------------------------------------------------

def test_redacts_secrets_without_damaging_normal_code():
    sample = "\n".join(
        [
            'password_hash = bcrypt.hashpw(raw_password, salt)',
            'token_type = "bearer"',
            'secret_key = os.environ.get("SECRET_KEY")',
            'api_key_header = Header(alias="X-API-Key")',
            'password = "hunter2abc"',
            'aws_access = "' + 'AKIA' + 'IOSFODNN7EXAMPLE"',
            'gh_pat = "' + 'ghp_' + '1234567890abcdefghijklmnopqrstuvwxyz1234"',
            'gh_fine = "' + 'github_' + 'pat_11AAAAAA0123456789_abcdefghijklmnop"',
            'stripe_live = "' + 'sk_' + 'live_51H7xYzAbCdEfGhIjKlMnOpQrStUvWxYz123456"',
            'db_url = "postgresql://admin:Sup3rS3cretP@ss@db.internal:5432/prod"',
            'jwt = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N_XgL0n3I9PlFUP0THsR8U"',
            '-----BEGIN ' + 'RSA PRIVATE KEY-----',
            'MIIEowIBAAKCAQEAnFakeKeyBody1234567890abcdef',
            '-----END ' + 'RSA PRIVATE KEY-----',
        ]
    )
    redacted, findings = scan_and_redact(sample, filename_hint="auth.py")

    # Normal code must remain completely intact!
    assert "bcrypt.hashpw(raw_password, salt)" in redacted
    assert 'token_type = "bearer"' in redacted
    assert 'os.environ.get("SECRET_KEY")' in redacted
    assert 'Header(alias="X-API-Key")' in redacted

    # Real secrets must ALL be gone!
    for secret_val in (
        "hunter2abc",
        "AKIA" + "IOSFODNN7EXAMPLE",
        "ghp_" + "1234567890abcdefghijklmnopqrstuvwxyz1234",
        "github_" + "pat_11AAAAAA0123456789_abcdefghijklmnop",
        "sk_" + "live_51H7xYzAbCdEfGhIjKlMnOpQrStUvWxYz123456",
        "Sup3rS3cretP@ss",
        "dozjgNryP4J3jVmNHl0w5N_XgL0n3I9PlFUP0THsR8U",
        "MIIEowIBAAKCAQEAnFakeKeyBody1234567890abcdef",
    ):
        assert secret_val not in redacted
    assert len(findings) >= 6
    # Findings metadata must never leak secret values
    assert all("secret_value" not in f for f in findings)


# ---------------------------------------------------------------------------
# Bug 1: Prefix-aware route detection (FastAPI, Express, Flask) & unresolved -> untested
# ---------------------------------------------------------------------------

def test_route_detection_handles_fastapi_flask_express_prefixes_and_unresolved():
    files = {
        # FastAPI multi-file router with both APIRouter(prefix) and include_router(prefix)
        "backend/main.py": (
            "from fastapi import FastAPI\n"
            "from backend.routes import users\n"
            "from backend.routes.dynamic import dyn_router\n"
            "app = FastAPI()\n"
            "app.include_router(users.router, prefix='/api/v1')\n"
            "app.include_router(dyn_router, prefix=get_runtime_prefix())\n"
        ),
        "backend/routes/users.py": (
            "from fastapi import APIRouter\n"
            "router = APIRouter(prefix='/users')\n"
            "@router.get('/list')\n"
            "def list_users(): return []\n"
        ),
        "backend/routes/dynamic.py": (
            "from fastapi import APIRouter\n"
            "dyn_router = APIRouter()\n"
            "@dyn_router.get('/secret-path')\n"
            "def dyn_ep(): return {}\n"
        ),
        "backend/routes/unmounted.py": (
            "from fastapi import APIRouter\n"
            "orphan = APIRouter(prefix='/orphan')\n"
            "@orphan.get('/ping')\n"
            "def ping(): return 'pong'\n"
        ),
        # Flask Blueprint with url_prefix and register_blueprint
        "flask_app/server.py": (
            "from flask import Flask\n"
            "from flask_app.admin_bp import bp\n"
            "app = Flask(__name__)\n"
            "app.register_blueprint(bp, url_prefix='/v2/admin')\n"
        ),
        "flask_app/admin_bp.py": (
            "from flask import Blueprint\n"
            "bp = Blueprint('admin', __name__, url_prefix='/old')\n"
            "@bp.route('/metrics', methods=['GET'])\n"
            "def metrics(): return {}\n"
        ),
        # Express multi-file router with app.use('/api/v1', ...)
        "web/server.js": (
            "const express = require('express');\n"
            "const itemsRouter = require('./routes/items');\n"
            "const app = express();\n"
            "app.use('/api/v1', itemsRouter);\n"
        ),
        "web/routes/items.js": (
            "const express = require('express');\n"
            "const router = express.Router();\n"
            "router.get('/catalog', (req, res) => res.json([]));\n"
            "module.exports = router;\n"
        ),
    }

    routes = detect_routes(files)
    by_path = {(r["framework"], r["path"]): r for r in routes}

    # FastAPI resolved prefix: /api/v1 + /users + /list
    assert ("fastapi", "/api/v1/users/list") in by_path
    assert by_path[("fastapi", "/api/v1/users/list")]["prefix_resolved"] is True

    # Flask resolved prefix: register_blueprint overrides Blueprint default -> /v2/admin/metrics
    assert ("flask", "/v2/admin/metrics") in by_path
    assert by_path[("flask", "/v2/admin/metrics")]["prefix_resolved"] is True

    # Express resolved prefix: /api/v1 + /catalog
    assert ("express", "/api/v1/catalog") in by_path
    assert by_path[("express", "/api/v1/catalog")]["prefix_resolved"] is True

    # Dynamic prefix and unmounted router MUST be marked unresolved & untested
    dyn_routes = [r for r in routes if "secret-path" in r["path"]]
    assert dyn_routes and dyn_routes[0]["prefix_resolved"] is False
    assert dyn_routes[0]["status"] == "untested"

    orphan_routes = [r for r in routes if "ping" in r["path"]]
    assert orphan_routes and orphan_routes[0]["prefix_resolved"] is False
    assert orphan_routes[0]["status"] == "untested"

    # Attempting to probe unresolved routes even if approved=True keeps them untested
    for r in dyn_routes + orphan_routes:
        r["approved"] = True
    probe_approved_features("http://127.0.0.1:9999", routes, allowed_hosts={"127.0.0.1"})
    assert dyn_routes[0]["status"] == "untested"
    assert orphan_routes[0]["status"] == "untested"


# ---------------------------------------------------------------------------
# Bug 2: Pure Devanagari pitch retrieves code evidence via claim + English term search
# ---------------------------------------------------------------------------

def test_devanagari_only_pitch_finds_code_evidence():
    files = {
        "auth/login.py": (
            "def authenticate_user(username: str, raw_password: str) -> bool:\n"
            "    return verify_password_hash(username, raw_password)\n"
        ),
        "ui/colors.css": "body { background: #fff; color: #000; }\n",
        "reports/export.py": (
            "def generate_report_pdf(project_id: str) -> bytes:\n"
            "    return render_summary(project_id)\n"
        ),
    }

    # 100% Devanagari Hindi pitch (zero Latin letters!)
    hindi_pitch = "हमारा सिस्टम उपयोगकर्ता लॉगिन और पासवर्ड सुरक्षा के साथ रिपोर्ट डाउनलोड करता है।"

    # Fake claim extractor mimicking real LLM returning English technical terms
    def fake_llm_caller(system, user, schema):
        return ClaimExtractionResponse(
            detected_language="hi",
            claims=[
                ExtractedClaim(
                    claim="System provides user login and password security",
                    english_terms=["login", "password", "authenticate_user", "verify_password_hash"],
                    category="security",
                ),
                ExtractedClaim(
                    claim="System downloads reports",
                    english_terms=["report", "export", "generate_report_pdf"],
                    category="feature",
                ),
            ],
        )

    snippets_list, claims_res = retrieve_code_evidence(
        files,
        hindi_pitch,
        llm_caller=fake_llm_caller,
        embed_fn=lambda texts: None,  # test even when embeddings are offline
    )
    joined = "\n".join(snippets_list)
    assert claims_res.detected_language == "hi"
    assert "auth/login.py" in joined
    assert "reports/export.py" in joined

    # Also verify pure Devanagari Marathi pitch WITHOUT LLM (fallback Indic technical bridge!)
    marathi_pitch = "आमचा अ‍ॅप वापरकर्ता लॉगिन, पासवर्ड सुरक्षित ठेवतो आणि अहवाल तयार करतो."
    snippets_fallback, _ = retrieve_code_evidence(
        files,
        marathi_pitch,
        llm_caller=lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("offline")),
        embed_fn=lambda texts: None,
    )
    joined_mr = "\n".join(snippets_fallback)
    assert "auth/login.py" in joined_mr
    assert "reports/export.py" in joined_mr


# ---------------------------------------------------------------------------
# Bug 5: Strict schema validation with single retry and clear failure
# ---------------------------------------------------------------------------

def test_model_output_validation_retries_once_and_succeeds():
    responses = iter(
        [
            # Attempt 1: invalid shark name & missing required fields
            json.dumps({"shark": "Finance", "question": "How much?"}),
            # Attempt 2: valid strict schema
            json.dumps(
                {
                    "shark": "Market",
                    "claim": "Users need automated pitch feedback",
                    "evidence": "sample_app/main.py:1",
                    "question": "How do you differentiate from existing presentation coaches?",
                    "better_answer": "Explain how live code and app verification differs from generic speech coaching.",
                }
            ),
        ]
    )
    calls = {"count": 0}

    def fake_transport(messages, *, json_schema, num_ctx):
        calls["count"] += 1
        return next(responses)

    result = call_ollama_structured("sys", "usr", SharkQuestionResponse, max_retries=1, transport_fn=fake_transport)
    assert calls["count"] == 2
    assert result.shark == "Market"
    assert "differentiate" in result.question


def test_model_output_validation_fails_clearly_after_one_retry():
    calls = {"count": 0}

    def always_bad(messages, *, json_schema, num_ctx):
        calls["count"] += 1
        return "not valid json at all {"

    with pytest.raises(HTTPException) as exc:
        call_ollama_structured("sys", "usr", SharkQuestionResponse, max_retries=1, transport_fn=always_bad)
    assert calls["count"] == 2  # initial attempt + 1 retry
    assert exc.value.status_code == 502
    assert "schema validation" in exc.value.detail.lower()


# ---------------------------------------------------------------------------
# Bug 6: Concurrent clicks cannot exceed two questions per section
# ---------------------------------------------------------------------------

def test_two_questions_per_section_and_concurrency_safe(monkeypatch):
    app.DB["t_conc"] = {
        "files": {},
        "features": [],
        "questions": [],
        "drafts": {},
        "pitch_history": [],
    }
    counter = {"n": 0}

    def slow_model(system, user):
        time.sleep(0.04)
        counter["n"] += 1
        return {
            "shark": "Code",
            "claim": f"claim {counter['n']}",
            "evidence": "app.py:1",
            "question": f"unique question {counter['n']}?",
            "better_answer": "Provide code evidence.",
        }

    monkeypatch.setattr(app, "ask_model", slow_model)
    monkeypatch.setattr(
        app,
        "retrieve_code_evidence",
        lambda files, text: ([], ClaimExtractionResponse(detected_language="en", claims=[])),
    )

    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        futs = [
            pool.submit(app.pitch, "t_conc", app.Pitch(section="Demo", text=f"pitch attempt {i}"))
            for i in range(6)
        ]
        results = [f.result() for f in futs]

    asked_in_demo = [q for q in app.DB["t_conc"]["questions"] if q["section"] == "Demo"]
    assert len(asked_in_demo) == 2
    returned_sharks = [r for r in results if r.get("shark") is not None]
    assert len(returned_sharks) == 2


# ---------------------------------------------------------------------------
# Bug 3: Per-section draft saving and clearing after submit (backend)
# ---------------------------------------------------------------------------

def test_section_drafts_saved_separately_and_cleared_on_submit(monkeypatch):
    app.DB["t_draft"] = {
        "files": {},
        "features": [],
        "questions": [],
        "drafts": {},
        "pitch_history": [],
    }
    app.save_draft("t_draft", app.DraftSaveRequest(section="Problem", text="Problem text"))
    app.save_draft("t_draft", app.DraftSaveRequest(section="Demo", text="Demo text"))
    assert app.DB["t_draft"]["drafts"]["Problem"] == "Problem text"
    assert app.DB["t_draft"]["drafts"]["Demo"] == "Demo text"

    monkeypatch.setattr(
        app,
        "retrieve_code_evidence",
        lambda files, text: ([], ClaimExtractionResponse(detected_language="en", claims=[])),
    )
    monkeypatch.setattr(
        app,
        "ask_model",
        lambda *a: {
            "shark": "Logic",
            "claim": "Problem text",
            "evidence": "untested",
            "question": "How often do users encounter this?",
            "better_answer": "Share measured frequency.",
        },
    )
    app.pitch("t_draft", app.Pitch(section="Problem", text="Problem text"))
    # Problem draft cleared after submission, Demo draft remains untouched!
    assert app.DB["t_draft"]["drafts"]["Problem"] == ""
    assert app.DB["t_draft"]["drafts"]["Demo"] == "Demo text"


# ---------------------------------------------------------------------------
# Bug 9: GET probing requires explicit approval (never triggers /logout or /delete automatically)
# ---------------------------------------------------------------------------

def test_probing_requires_explicit_approval_and_skips_unapproved_side_effects(monkeypatch):
    probed_urls: list[str] = []

    def fake_safe_get(url, **kwargs):
        probed_urls.append(url)
        return httpx.Response(200, text="ok")

    monkeypatch.setattr("pitch_panel.probe.safe_http_get", fake_safe_get)

    sample_files = {
        "main.py": (
            "from fastapi import FastAPI\n"
            "app = FastAPI()\n"
            "@app.get('/health')\n"
            "def health(): return {'ok': True}\n"
            "@app.get('/logout')\n"
            "def logout(): return {'out': True}\n"
            "@app.get('/delete-all')\n"
            "def delete_all(): return {'deleted': True}\n"
        )
    }

    # 1. Feature detection makes ZERO live HTTP calls
    detected = app.features(sample_files, "http://127.0.0.1:8099")
    assert probed_urls == []
    assert all(f["approved"] is False for f in detected)
    assert all(f["status"] == "untested" for f in detected)

    by_path = {f["path"]: (i, f) for i, f in enumerate(detected)}
    assert by_path["/health"][1]["risk_level"] == "safe"
    assert by_path["/logout"][1]["risk_level"] == "side_effect"
    assert by_path["/delete-all"][1]["risk_level"] == "side_effect"

    # 2. Recheck with NO approvals probes nothing
    probe_approved_features("http://127.0.0.1:8099", detected, approved_indices=[], allowed_hosts={"127.0.0.1"})
    assert probed_urls == []

    # 3. Approve ONLY /health -> probes /health, NEVER touches /logout or /delete-all
    health_idx = by_path["/health"][0]
    probe_approved_features("http://127.0.0.1:8099", detected, approved_indices=[health_idx], allowed_hosts={"127.0.0.1"})
    assert probed_urls == ["http://127.0.0.1:8099/health"]
    assert by_path["/health"][1]["status"] == "working"
    assert by_path["/logout"][1]["status"] == "untested"
    assert by_path["/delete-all"][1]["status"] == "untested"


# ---------------------------------------------------------------------------
# Bug 10: Token budgeting and chunking prevents silent context window overflow
# ---------------------------------------------------------------------------

def test_token_budget_and_chunking_prevents_context_overflow():
    system_prompt = "System instructions that must NEVER be truncated. " * 25
    huge_features = [
        {"name": f"GET /api/v1/resource_{i}", "status": "working", "evidence": f"src/routes/r{i}.py:{i}"}
        for i in range(400)
    ]
    huge_code = [f"### file_{i}.py:1-40\n" + ("def handler():\n    return {'ok': True}\n" * 20) for i in range(80)]
    huge_pitch = ("हमारा सिस्टम बहुत तेज़ और सुरक्षित है। " * 300) + ("Our app handles enterprise workloads. " * 300)
    huge_asked = [f"Previous question number {i} about architecture and security?" for i in range(100)]

    # Pitch chunks split cleanly within budget
    chunks = chunk_text(huge_pitch, max_tokens=600, overlap_tokens=60)
    assert len(chunks) > 3
    assert all(estimate_tokens(c) <= 650 for c in chunks)

    # Full prompt stays strictly inside num_ctx - reserved_response
    num_ctx = 4096
    reserved = 1024
    user_json, stats = build_budgeted_payload(
        system_prompt,
        features=huge_features,
        code_snippets=huge_code,
        already_asked=huge_asked,
        pitch_text=huge_pitch,
        num_ctx=num_ctx,
        reserved_response=reserved,
    )
    assert stats["total_prompt_tokens"] <= (num_ctx - reserved)
    assert stats["truncated"] is True
    assert json.loads(user_json)["pitch"]
