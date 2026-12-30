"""Phase 2 tests: auth, Argon2id hashing, roles, private projects, CSRF, rate limits,
SQLite migrations, saved history, delete my data, background jobs, repo size limits, encrypted GitHub PAT."""

from __future__ import annotations

import shutil
import sqlite3
import subprocess
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import app
from pitch_panel.auth import RATE_LIMITER, get_user_github_token
from pitch_panel.db import get_applied_migrations, init_db
from pitch_panel.repo import read_repo_snapshot

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def env_setup(tmp_path, monkeypatch):
    db_file = tmp_path / "phase2.db"
    monkeypatch.setenv("DB_PATH", str(db_file))
    monkeypatch.setenv("ALLOW_LOCAL_REPOS", "1")
    monkeypatch.delenv("DISABLE_RATE_LIMIT", raising=False)
    app.ALLOWED = {"127.0.0.1", "localhost"}
    RATE_LIMITER.reset()
    init_db(db_file)
    return db_file


@pytest.fixture
def local_git_repo(tmp_path) -> Path:
    repo = tmp_path / "sample_repo"
    repo.mkdir()
    shutil.copy(ROOT / "sample_app" / "main.py", repo / "main.py")
    subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Tester"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "add", "."], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "initial"], cwd=repo, check=True, capture_output=True)
    return repo


def _register_client(email: str, name: str, password: str) -> tuple[TestClient, dict]:
    client = TestClient(app.app)
    res = client.post(
        "/api/auth/register",
        json={"email": email, "display_name": name, "password": password},
    )
    assert res.status_code == 200, res.text
    return client, res.json()


def test_sqlite_migrations_and_argon2_password_hashing(env_setup):
    migrations = get_applied_migrations(env_setup)
    assert [m["version"] for m in migrations] == [1, 2]
    # Re-running init_db is idempotent
    assert init_db(env_setup) == []

    client, data = _register_client("first@company.com", "First Admin", "VerySecurePass!99")
    assert data["user"]["role"] == "admin"

    # Password hash in SQLite must be Argon2id, never plaintext
    conn = sqlite3.connect(env_setup)
    pw_hash = conn.execute("SELECT password_hash FROM users WHERE email = ?", ("first@company.com",)).fetchone()[0]
    conn.close()
    assert pw_hash.startswith("$argon2id$")
    assert "VerySecurePass!99" not in pw_hash

    # Wrong password rejected
    bad = client.post("/api/auth/login", json={"email": "first@company.com", "password": "wrongpassword"})
    assert bad.status_code == 401


def test_roles_and_private_project_isolation_and_csrf(env_setup, local_git_repo):
    admin_client, admin_data = _register_client("admin@company.com", "Admin User", "AdminStrongPass1!")
    emp_client, emp_data = _register_client("emp@company.com", "Employee User", "EmpStrongPass1!")

    assert admin_data["user"]["role"] == "admin"
    assert emp_data["user"]["role"] == "employee"

    # CSRF check: mutating without X-CSRF-Token returns 403
    no_csrf = admin_client.post(
        "/api/projects",
        json={
            "repo": f"file://{local_git_repo}",
            "url": "http://127.0.0.1:8091",
            "description": "Secret internal project",
            "consent": True,
        },
    )
    assert no_csrf.status_code == 403
    assert "csrf" in no_csrf.json()["detail"].lower()

    # With valid CSRF token, Admin creates private project
    created = admin_client.post(
        "/api/projects",
        headers={"X-CSRF-Token": admin_data["csrf_token"]},
        json={
            "repo": f"file://{local_git_repo}",
            "url": "http://127.0.0.1:8091",
            "description": "Secret internal project",
            "consent": True,
        },
    )
    assert created.status_code == 200, created.text
    pid = created.json()["id"]

    # Employee cannot see admin's private project in list or direct GET/DELETE
    assert emp_client.get("/api/projects").json()["projects"] == []
    assert emp_client.get(f"/api/projects/{pid}").status_code == 403
    assert (
        emp_client.delete(f"/api/projects/{pid}", headers={"X-CSRF-Token": emp_data["csrf_token"]}).status_code
        == 403
    )

    # Employee cannot access admin endpoints
    assert emp_client.get("/api/admin/users").status_code == 403
    # Admin can list users and promote employee, but cannot demote last remaining admin
    users_resp = admin_client.get("/api/admin/users")
    assert users_resp.status_code == 200
    assert len(users_resp.json()["users"]) == 2
    demote_self = admin_client.patch(
        f"/api/admin/users/{admin_data['user']['id']}/role",
        headers={"X-CSRF-Token": admin_data["csrf_token"]},
        json={"role": "employee"},
    )
    assert demote_self.status_code == 400


def test_encrypted_github_token_and_delete_my_data(env_setup, local_git_repo):
    client, data = _register_client("pat@company.com", "Pat User", "PatSecretPass123!")
    csrf = data["csrf_token"]
    uid = data["user"]["id"]
    raw_pat = "github_" + "pat_11FAKEPRIVATE9999999999999999"

    r = client.post("/api/account/github-token", headers={"X-CSRF-Token": csrf}, json={"token": raw_pat})
    assert r.status_code == 200
    assert r.json()["has_github_token"] is True

    # /api/auth/me exposes boolean only, never raw or ciphertext token
    me = client.get("/api/auth/me").json()
    assert me["user"]["has_github_token"] is True
    assert raw_pat not in str(me)

    # Raw SQLite row must hold Fernet ciphertext, not plaintext
    conn = sqlite3.connect(env_setup)
    enc_val = conn.execute("SELECT github_token_enc FROM users WHERE id = ?", (uid,)).fetchone()[0]
    conn.close()
    assert enc_val and raw_pat not in enc_val
    assert get_user_github_token(uid) == raw_pat

    # Create a project so delete-my-data must cascade-delete it
    created = client.post(
        "/api/projects",
        headers={"X-CSRF-Token": csrf},
        json={
            "repo": f"file://{local_git_repo}",
            "url": "http://127.0.0.1:8091",
            "description": "Will be deleted",
            "consent": True,
        },
    )
    assert created.status_code == 200

    # Delete account with wrong password fails
    bad_del = client.request("DELETE", "/api/account", headers={"X-CSRF-Token": csrf}, json={"password": "nope"})
    assert bad_del.status_code == 401

    # Delete account with right password cascades everything
    ok_del = client.request(
        "DELETE", "/api/account", headers={"X-CSRF-Token": csrf}, json={"password": "PatSecretPass123!"}
    )
    assert ok_del.status_code == 200
    assert ok_del.json()["deleted"] is True
    assert ok_del.json()["deleted_projects"] == 1

    conn = sqlite3.connect(env_setup)
    assert conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM projects").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 0
    conn.close()


def test_background_job_progress_and_repo_size_limit(env_setup, local_git_repo, monkeypatch):
    client, data = _register_client("jobs@company.com", "Jobs User", "JobsStrongPass123!")
    csrf = data["csrf_token"]

    # 1. Background job runs and reaches 100% completed
    res = client.post(
        "/api/projects/jobs",
        headers={"X-CSRF-Token": csrf},
        json={
            "repo": f"file://{local_git_repo}",
            "url": "http://127.0.0.1:8091",
            "description": "Background job project",
            "consent": True,
        },
    )
    assert res.status_code == 202
    jid = res.json()["job_id"]

    job = None
    for _ in range(40):
        job = client.get(f"/api/jobs/{jid}").json()
        if job["status"] in ("completed", "failed"):
            break
        time.sleep(0.1)

    assert job is not None
    assert job["status"] == "completed", job
    assert job["progress"] == 100
    assert job["project_id"]
    assert len(client.get("/api/projects").json()["projects"]) == 1

    # 2. Oversized repo rejected with HTTP 413
    monkeypatch.setenv("MAX_REPO_CLONE_MB", "0.0001")  # ~100 bytes limit
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as exc:
        read_repo_snapshot(f"file://{local_git_repo}")
    assert exc.value.status_code == 413


def test_rate_limiting_returns_429(env_setup):
    client = TestClient(app.app)
    statuses = []
    for i in range(18):
        r = client.post("/api/auth/login", json={"email": "nobody@company.com", "password": f"wrongpass{i:02d}"})
        statuses.append(r.status_code)
    assert 429 in statuses
