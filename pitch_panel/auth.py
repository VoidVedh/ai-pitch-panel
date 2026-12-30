"""Authentication (Argon2id), roles, sessions, CSRF protection, rate limiting, and Fernet secret encryption."""

from __future__ import annotations

import collections
import hashlib
import hmac
import os
import re
import secrets
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError
from cryptography.fernet import Fernet, InvalidToken
from fastapi import Depends, HTTPException, Request, Response

from pitch_panel.db import db_conn, get_db_path, utcnow_iso

SESSION_COOKIE = "pitch_panel_session"
SESSION_TTL_DAYS = int(os.getenv("SESSION_TTL_DAYS", "7"))
MIN_PASSWORD_LEN = 10

_PH = PasswordHasher()  # Argon2id defaults (time_cost=3, memory_cost=65536, parallelism=4)
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


# ---------------- Fernet Encryption for Stored Tokens / Test Credentials ----------------

def _get_fernet() -> Fernet:
    env_key = os.getenv("ENCRYPTION_KEY", "").strip()
    if env_key:
        try:
            return Fernet(env_key.encode("utf-8"))
        except Exception as exc:
            raise RuntimeError("Invalid ENCRYPTION_KEY format (must be a url-safe base64 32-byte Fernet key)") from exc

    key_file = get_db_path().parent / ".secret_key"
    key_file.parent.mkdir(parents=True, exist_ok=True)
    if key_file.exists():
        raw = key_file.read_text(encoding="utf-8").strip().encode("utf-8")
        return Fernet(raw)

    generated = Fernet.generate_key()
    fd = os.open(str(key_file), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        os.write(fd, generated)
    finally:
        os.close(fd)
    return Fernet(generated)


def encrypt_secret(plaintext: str) -> str:
    return _get_fernet().encrypt(plaintext.encode("utf-8")).decode("utf-8")


def decrypt_secret(ciphertext: str | None) -> str | None:
    if not ciphertext:
        return None
    try:
        return _get_fernet().decrypt(ciphertext.encode("utf-8")).decode("utf-8")
    except InvalidToken:
        return None


# ---------------- Password & Session Primitives ----------------

def hash_password(password: str) -> str:
    if not isinstance(password, str) or len(password) < MIN_PASSWORD_LEN:
        raise HTTPException(400, f"Password must be at least {MIN_PASSWORD_LEN} characters long.")
    return _PH.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return _PH.verify(password_hash, password)
    except (VerifyMismatchError, InvalidHashError):
        return False


def _hash_session_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def register_user(email: str, display_name: str, password: str) -> dict[str, Any]:
    clean_email = (email or "").strip().lower()
    clean_name = (display_name or "").strip()
    if not _EMAIL_RE.fullmatch(clean_email):
        raise HTTPException(400, "Enter a valid email address.")
    if len(clean_name) < 2 or len(clean_name) > 80:
        raise HTTPException(400, "Display name must be between 2 and 80 characters.")

    pw_hash = hash_password(password)
    uid = uuid.uuid4().hex
    now = utcnow_iso()

    with db_conn() as conn:
        existing = conn.execute("SELECT id FROM users WHERE email = ?", (clean_email,)).fetchone()
        if existing is not None:
            raise HTTPException(409, "An account with this email already exists.")
        user_count = conn.execute("SELECT COUNT(*) AS c FROM users").fetchone()["c"]
        # First registered user becomes admin for initial team bootstrap; all subsequent users are employee.
        role = "admin" if user_count == 0 else "employee"
        conn.execute(
            "INSERT INTO users (id, email, display_name, password_hash, role, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (uid, clean_email, clean_name, pw_hash, role, now),
        )
        return {
            "id": uid,
            "email": clean_email,
            "display_name": clean_name,
            "role": role,
            "has_github_token": False,
            "created_at": now,
        }


def authenticate_user(email: str, password: str) -> dict[str, Any]:
    clean_email = (email or "").strip().lower()
    with db_conn() as conn:
        row = conn.execute("SELECT * FROM users WHERE email = ?", (clean_email,)).fetchone()
    if row is None or not verify_password(password or "", row["password_hash"]):
        raise HTTPException(401, "Invalid email or password.")
    return {
        "id": row["id"],
        "email": row["email"],
        "display_name": row["display_name"],
        "role": row["role"],
        "has_github_token": bool(row["github_token_enc"]),
        "created_at": row["created_at"],
    }


def create_session(user_id: str, response: Response, request: Request) -> str:
    raw_token = secrets.token_urlsafe(32)
    csrf_token = secrets.token_urlsafe(32)
    now = datetime.now(timezone.utc)
    expires = now + timedelta(days=SESSION_TTL_DAYS)

    with db_conn() as conn:
        conn.execute(
            "INSERT INTO sessions (token_hash, user_id, csrf_token, expires_at, created_at) VALUES (?, ?, ?, ?, ?)",
            (_hash_session_token(raw_token), user_id, csrf_token, expires.isoformat(), now.isoformat()),
        )

    secure_flag = (
        os.getenv("SECURE_COOKIES", "").lower() in ("1", "true", "yes")
        or request.url.scheme == "https"
        or request.headers.get("x-forwarded-proto", "").lower() == "https"
    )
    response.set_cookie(
        key=SESSION_COOKIE,
        value=raw_token,
        httponly=True,
        samesite="lax",
        secure=secure_flag,
        max_age=SESSION_TTL_DAYS * 86400,
        path="/",
    )
    return csrf_token


def revoke_session(raw_token: str | None, response: Response) -> None:
    if raw_token:
        with db_conn() as conn:
            conn.execute("DELETE FROM sessions WHERE token_hash = ?", (_hash_session_token(raw_token),))
    response.delete_cookie(SESSION_COOKIE, path="/")


def get_session_user(request: Request) -> dict[str, Any] | None:
    raw_token = request.cookies.get(SESSION_COOKIE)
    if not raw_token:
        return None
    token_hash = _hash_session_token(raw_token)
    with db_conn() as conn:
        row = conn.execute(
            """
            SELECT s.csrf_token, s.expires_at,
                   u.id, u.email, u.display_name, u.role, u.github_token_enc, u.created_at
            FROM sessions s
            JOIN users u ON u.id = s.user_id
            WHERE s.token_hash = ?
            """,
            (token_hash,),
        ).fetchone()
        if row is None:
            return None
        expires = datetime.fromisoformat(row["expires_at"])
        if expires < datetime.now(timezone.utc):
            conn.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash,))
            return None
        return {
            "id": row["id"],
            "email": row["email"],
            "display_name": row["display_name"],
            "role": row["role"],
            "has_github_token": bool(row["github_token_enc"]),
            "github_token_enc": row["github_token_enc"],
            "csrf_token": row["csrf_token"],
            "created_at": row["created_at"],
        }


def require_user(request: Request) -> dict[str, Any]:
    user = get_session_user(request)
    if user is None:
        raise HTTPException(401, "Sign in required.")
    return user


def require_csrf(request: Request, user: dict[str, Any] = Depends(require_user)) -> dict[str, Any]:
    """Enforce session auth AND constant-time CSRF token validation on state-changing routes."""
    if request.method.upper() in ("POST", "PUT", "PATCH", "DELETE"):
        header_token = request.headers.get("X-CSRF-Token", "")
        expected = user.get("csrf_token", "")
        if not header_token or not expected or not hmac.compare_digest(header_token, expected):
            raise HTTPException(403, "Invalid or missing CSRF token. Refresh the page and try again.")
    return user


def require_admin(user: dict[str, Any] = Depends(require_csrf)) -> dict[str, Any]:
    if user.get("role") != "admin":
        raise HTTPException(403, "Administrator access required.")
    return user


def set_user_github_token(user_id: str, token: str | None) -> None:
    enc = encrypt_secret(token.strip()) if token and token.strip() else None
    with db_conn() as conn:
        conn.execute("UPDATE users SET github_token_enc = ? WHERE id = ?", (enc, user_id))


def get_user_github_token(user_id: str) -> str | None:
    with db_conn() as conn:
        row = conn.execute("SELECT github_token_enc FROM users WHERE id = ?", (user_id,)).fetchone()
    if not row or not row["github_token_enc"]:
        return None
    return decrypt_secret(row["github_token_enc"])


def list_all_users_admin() -> list[dict[str, Any]]:
    with db_conn() as conn:
        rows = conn.execute(
            "SELECT id, email, display_name, role, (github_token_enc IS NOT NULL) AS has_github_token, created_at "
            "FROM users ORDER BY created_at ASC"
        ).fetchall()
        return [dict(r) for r in rows]


def update_user_role_admin(target_user_id: str, new_role: str) -> dict[str, Any]:
    if new_role not in ("employee", "admin"):
        raise HTTPException(400, "Role must be 'employee' or 'admin'.")
    with db_conn() as conn:
        row = conn.execute("SELECT id, email, display_name, role FROM users WHERE id = ?", (target_user_id,)).fetchone()
        if row is None:
            raise HTTPException(404, "User not found.")
        if row["role"] == "admin" and new_role == "employee":
            admin_count = conn.execute("SELECT COUNT(*) AS c FROM users WHERE role = 'admin'").fetchone()["c"]
            if admin_count <= 1:
                raise HTTPException(400, "Cannot demote the last remaining admin.")
        conn.execute("UPDATE users SET role = ? WHERE id = ?", (new_role, target_user_id))
        updated = conn.execute(
            "SELECT id, email, display_name, role, created_at FROM users WHERE id = ?", (target_user_id,)
        ).fetchone()
        return dict(updated)


# ---------------- Sliding-Window Rate Limiter ----------------

class RateLimiter:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._buckets: dict[tuple[str, str], collections.deque[float]] = collections.defaultdict(collections.deque)

    def reset(self) -> None:
        with self._lock:
            self._buckets.clear()

    def check(self, key: str, bucket: str, limit: int, window_seconds: int = 60) -> None:
        if os.getenv("DISABLE_RATE_LIMIT", "").lower() in ("1", "true"):
            return
        now = time.monotonic()
        cutoff = now - window_seconds
        with self._lock:
            dq = self._buckets[(key, bucket)]
            while dq and dq[0] <= cutoff:
                dq.popleft()
            if len(dq) >= limit:
                retry_after = max(1, int(window_seconds - (now - dq[0])))
                raise HTTPException(
                    status_code=429,
                    detail=f"Rate limit exceeded for {bucket}. Try again in {retry_after}s.",
                    headers={"Retry-After": str(retry_after)},
                )
            dq.append(now)


RATE_LIMITER = RateLimiter()


def client_ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
    if fwd:
        return fwd
    return request.client.host if request.client else "unknown"


def rate_limit(bucket: str, limit: int, window_seconds: int = 60):
    def _dep(request: Request) -> None:
        RATE_LIMITER.check(client_ip(request), bucket, limit, window_seconds)

    return _dep
