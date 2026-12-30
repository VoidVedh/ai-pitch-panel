"""Phase 7 tests: safe logging (no secrets/pitch text), online SQLite+Chroma backup/restore,
local TLS generation, Docker Compose syntax, and Android APK static inspection + Appium client."""

from __future__ import annotations

import base64
import io
import json
import logging
import os
import stat
import subprocess
import zipfile
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

import app
from pitch_panel.android_explorer import explore_apk_with_appium, get_android_tooling_status, inspect_apk_bytes
from pitch_panel.auth import RATE_LIMITER, register_user
from pitch_panel.db import init_db, load_project, save_new_project
from pitch_panel.indexer import index_project_code, query_project_code
from pitch_panel.logging_config import ACCESS_LOGGER, SafeJsonFormatter, scrub_log_string
from scripts.backup import create_backup, restore_backup

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def p7_env(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    db_file = data_dir / "pitch_panel.db"
    monkeypatch.setenv("DB_PATH", str(db_file))
    monkeypatch.setenv("CHROMA_DIR", str(data_dir / "chroma"))
    RATE_LIMITER.reset()
    init_db(db_file)
    return data_dir


def test_safe_logging_never_leaks_secrets_passwords_or_pitch_text(p7_env, monkeypatch):
    captured: list[str] = []

    class _ListHandler(logging.Handler):
        def emit(self, record):
            captured.append(self.format(record))

    h = _ListHandler()
    h.setFormatter(SafeJsonFormatter())
    ACCESS_LOGGER.addHandler(h)

    try:
        client = TestClient(app.app)
        secret_pw = "UltraSecretPassword!99"
        secret_pat = "github_" + "pat_11LEAKTEST00000000000000000"
        secret_pitch = "CONFIDENTIAL_PROJECT_CODENAME_APOLLO हमारा गुप्त प्रोजेक्ट"

        reg = client.post(
            "/api/auth/register",
            json={"email": "logtest@company.com", "display_name": "Log Tester", "password": secret_pw},
        ).json()
        csrf = reg["csrf_token"]
        uid = reg["user"]["id"]

        client.post("/api/account/github-token", headers={"X-CSRF-Token": csrf}, json={"token": secret_pat})
        proj = save_new_project(
            owner_id=uid,
            repo_url="https://github.com/org/x",
            live_url="http://127.0.0.1:8001",
            description="desc",
            commit_sha="1234567",
            files={},
            features=[],
            secret_findings=[],
        )
        monkeypatch.setattr(
            app,
            "run_panel_turn",
            lambda **kw: {"winner": None, "moderator_reason": "ok", "deliberation": [], "claim_comparisons": [], "detected_language": "mixed"},
        )
        client.post(
            f"/api/projects/{proj['id']}/pitch?token=SHOULD_NOT_APPEAR",
            headers={"X-CSRF-Token": csrf},
            json={"section": "Problem", "text": secret_pitch, "visitor": "client"},
        )
    finally:
        ACCESS_LOGGER.removeHandler(h)

    assert len(captured) >= 3
    joined = "\n".join(captured)
    # Every log line is valid JSON
    for line in captured:
        parsed = json.loads(line)
        assert "ts" in parsed and "method" in parsed and "status" in parsed

    # Zero sensitive data in logs!
    assert secret_pw not in joined
    assert secret_pat not in joined
    assert "CONFIDENTIAL_PROJECT_CODENAME_APOLLO" not in joined
    assert "गुप्त" not in joined
    assert "SHOULD_NOT_APPEAR" not in joined

    # Also test inline scrubbing directly
    assert "ghp_" not in scrub_log_string("Failed with token " + "ghp_" + "1234567890abcdefghijklmno")


def test_online_backup_and_restore_roundtrip(p7_env, tmp_path):
    user = register_user("bak@company.com", "Backup User", "BackupPass1234!")
    proj = save_new_project(
        owner_id=user["id"],
        repo_url="https://github.com/org/demo",
        live_url="http://127.0.0.1:8001",
        description="Important backed up project",
        commit_sha="abcdef123456",
        files={"app.py": "def billing_checkout(): pass\n"},
        features=[],
        secret_findings=[],
    )
    index_project_code(proj["id"], {"app.py": "def billing_checkout(): pass\n"}, embed_fn=lambda t: None)

    out_dir = tmp_path / "backups"
    archive = create_backup(p7_env, out_dir)
    assert archive.is_file()
    mode = stat.S_IMODE(archive.stat().st_mode)
    assert mode == 0o600

    # Wipe DB and Chroma completely
    (p7_env / "pitch_panel.db").unlink()
    assert not (p7_env / "pitch_panel.db").exists()

    # Restore into fresh directory and verify SQLite + ChromaDB intact
    restored_dir = tmp_path / "restored_data"
    restore_backup(archive, restored_dir)
    assert (restored_dir / "pitch_panel.db").is_file()
    assert (restored_dir / "chroma").is_dir()

    os.environ["DB_PATH"] = str(restored_dir / "pitch_panel.db")
    os.environ["CHROMA_DIR"] = str(restored_dir / "chroma")
    reloaded = load_project(proj["id"])
    assert reloaded is not None
    assert reloaded["description"] == "Important backed up project"
    hits = query_project_code(proj["id"], "billing checkout", top_k=2, embed_fn=lambda t: None)
    assert hits


def test_local_tls_cert_generation_and_docker_compose_config(tmp_path):
    cert_dir = tmp_path / "certs"
    proc = subprocess.run(
        [str(ROOT / "scripts" / "generate_local_tls.sh"), str(cert_dir), "localhost"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert (cert_dir / "server.crt").is_file()
    assert (cert_dir / "server.key").is_file()
    assert stat.S_IMODE((cert_dir / "server.key").stat().st_mode) == 0o600

    # Validate docker-compose.yml syntax cleanly with docker-compose / docker compose plugin
    import shutil

    cmd = ["docker-compose", "-f", str(ROOT / "docker-compose.yml"), "config", "--quiet"]
    if not shutil.which("docker-compose"):
        cmd = ["docker", "compose", "-f", str(ROOT / "docker-compose.yml"), "config", "--quiet"]
    dc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    assert dc.returncode == 0, dc.stderr


def _build_synthetic_apk(package: str = "com.acme.taskflow") -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        # Simulate Android binary manifest string pool (UTF-16LE + ASCII strings)
        manifest = (
            b"\x03\x00\x08\x00"
            + package.encode("utf-16le")
            + b"\x00\x00"
            + "com.acme.taskflow.MainActivity".encode("utf-16le")
            + b"\x00\x00"
            + b"android.permission.INTERNET\x00android.permission.CAMERA\x00"
        )
        zf.writestr("AndroidManifest.xml", manifest)
        zf.writestr("classes.dex", b"dex\n035\x00")
    return buf.getvalue()


def test_android_apk_static_inspection_and_appium_client(p7_env, tmp_path):
    apk_bytes = _build_synthetic_apk()

    # 1. Static inspection via API (never executes APK!)
    client = TestClient(app.app)
    reg = client.post(
        "/api/auth/register",
        json={"email": "mob@company.com", "display_name": "Mobile Dev", "password": "MobileStrongPass1!"},
    ).json()
    csrf = reg["csrf_token"]
    uid = reg["user"]["id"]

    st = client.get("/api/android/status")
    assert st.status_code == 200
    assert st.json()["static_apk_inspection_ready"] is True

    proj = save_new_project(
        owner_id=uid,
        repo_url="https://github.com/org/android-app",
        live_url="http://127.0.0.1:8001",
        description="Mobile companion",
        commit_sha="1234567",
        files={},
        features=[],
        secret_findings=[],
    )

    resp = client.post(
        f"/api/projects/{proj['id']}/android/inspect",
        headers={"X-CSRF-Token": csrf},
        files={"apk": ("taskflow.apk", apk_bytes, "application/vnd.android.package-archive")},
        data={"run_appium": "false"},
    )
    assert resp.status_code == 200, resp.text
    info = resp.json()["static_analysis"]
    assert info["package_name"] == "com.acme.taskflow"
    assert "com.acme.taskflow.MainActivity" in info["activities"]
    assert "android.permission.CAMERA" in info["sensitive_permissions"]
    assert info["has_dex"] is True
    assert info["executed_on_host"] is False

    # Reject non-APK upload
    bad = client.post(
        f"/api/projects/{proj['id']}/android/inspect",
        headers={"X-CSRF-Token": csrf},
        files={"apk": ("evil.exe", b"MZ", "application/octet-stream")},
        data={"run_appium": "false"},
    )
    assert bad.status_code == 400

    # 2. Appium W3C WebDriver client against MockTransport (verifies read-only inspection & destructive button skip)
    deleted_sessions: list[str] = []
    tiny_png_b64 = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"\x00" * 32).decode("ascii")

    def appium_handler(req: httpx.Request) -> httpx.Response:
        if req.method == "POST" and req.url.path == "/session":
            return httpx.Response(200, json={"value": {"sessionId": "sess-42"}})
        if req.method == "GET" and req.url.path == "/session/sess-42/screenshot":
            return httpx.Response(200, json={"value": tiny_png_b64})
        if req.method == "GET" and req.url.path == "/session/sess-42/source":
            xml = (
                '<hierarchy><node text="TaskFlow Home"/>'
                '<node text="View Tasks"/>'
                '<node text="Delete All Data"/>'
                '<node content-desc="Logout"/></hierarchy>'
            )
            return httpx.Response(200, json={"value": xml})
        if req.method == "DELETE" and req.url.path == "/session/sess-42":
            deleted_sessions.append("sess-42")
            return httpx.Response(200, json={"value": None})
        return httpx.Response(404)

    apk_path = tmp_path / "taskflow.apk"
    apk_path.write_bytes(apk_bytes)
    with httpx.Client(transport=httpx.MockTransport(appium_handler)) as mock_http:
        res = explore_apk_with_appium(
            project_id=proj["id"],
            apk_path=apk_path,
            package_name="com.acme.taskflow",
            appium_url="http://127.0.0.1:4723",
            client=mock_http,
        )
    assert res["status"] == "working"
    assert res["crashed"] is False
    assert "TaskFlow Home" in res["visible_labels"]
    assert "Delete All Data" in res["skipped_destructive_controls"]
    assert "Logout" in res["skipped_destructive_controls"]
    assert len(res["screenshots"]) == 1
    assert deleted_sessions == ["sess-42"]
