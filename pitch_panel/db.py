"""SQLite persistence layer with transactional schema migrations."""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

DEFAULT_DB_PATH = Path(__file__).resolve().parent.parent / "data" / "pitch_panel.db"

_DB_LOCK = threading.RLock()


def utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def get_db_path() -> Path:
    raw = os.getenv("DB_PATH")
    return Path(raw) if raw else DEFAULT_DB_PATH


MIGRATIONS: list[tuple[int, str, str]] = [
    (
        1,
        "initial_users_sessions_projects_jobs",
        """
        CREATE TABLE IF NOT EXISTS users (
            id TEXT PRIMARY KEY,
            email TEXT NOT NULL UNIQUE,
            display_name TEXT NOT NULL,
            password_hash TEXT NOT NULL,
            role TEXT NOT NULL DEFAULT 'employee' CHECK(role IN ('employee', 'admin')),
            github_token_enc TEXT DEFAULT NULL,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS sessions (
            token_hash TEXT PRIMARY KEY,
            user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            csrf_token TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id);

        CREATE TABLE IF NOT EXISTS projects (
            id TEXT PRIMARY KEY,
            owner_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            repo_url TEXT NOT NULL,
            live_url TEXT NOT NULL,
            description TEXT NOT NULL,
            commit_sha TEXT NOT NULL DEFAULT '',
            deployed_commit TEXT NOT NULL DEFAULT '',
            commit_match TEXT NOT NULL DEFAULT 'untested',
            files_json TEXT NOT NULL DEFAULT '{}',
            features_json TEXT NOT NULL DEFAULT '[]',
            secret_findings_json TEXT NOT NULL DEFAULT '[]',
            drafts_json TEXT NOT NULL DEFAULT '{}',
            screenshots_json TEXT NOT NULL DEFAULT '[]',
            is_private INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_projects_owner ON projects(owner_id);

        CREATE TABLE IF NOT EXISTS attempts (
            id TEXT PRIMARY KEY,
            project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
            user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            visitor TEXT NOT NULL DEFAULT 'client',
            language TEXT NOT NULL DEFAULT 'en-IN',
            readiness_score REAL DEFAULT NULL,
            readiness_reasons_json TEXT NOT NULL DEFAULT '[]',
            roadmap_json TEXT NOT NULL DEFAULT '[]',
            created_at TEXT NOT NULL,
            completed_at TEXT DEFAULT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_attempts_project ON attempts(project_id);

        CREATE TABLE IF NOT EXISTS pitch_turns (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            attempt_id TEXT NOT NULL REFERENCES attempts(id) ON DELETE CASCADE,
            project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
            section TEXT NOT NULL,
            visitor TEXT NOT NULL,
            text TEXT NOT NULL,
            detected_language TEXT NOT NULL DEFAULT 'en',
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_turns_project ON pitch_turns(project_id);

        CREATE TABLE IF NOT EXISTS questions (
            id TEXT PRIMARY KEY,
            attempt_id TEXT NOT NULL REFERENCES attempts(id) ON DELETE CASCADE,
            project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
            section TEXT NOT NULL,
            visitor TEXT NOT NULL,
            shark TEXT NOT NULL,
            claim TEXT NOT NULL,
            evidence TEXT NOT NULL,
            question TEXT NOT NULL,
            better_answer TEXT NOT NULL,
            employee_answer TEXT NOT NULL DEFAULT '',
            answer_verdict TEXT NOT NULL DEFAULT '',
            answer_feedback TEXT NOT NULL DEFAULT '',
            followup_question TEXT NOT NULL DEFAULT '',
            followup_answer TEXT NOT NULL DEFAULT '',
            followup_verdict TEXT NOT NULL DEFAULT '',
            followup_feedback TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_questions_project ON questions(project_id);
        CREATE INDEX IF NOT EXISTS idx_questions_attempt ON questions(attempt_id);

        CREATE TABLE IF NOT EXISTS jobs (
            id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            project_id TEXT DEFAULT NULL,
            kind TEXT NOT NULL,
            status TEXT NOT NULL CHECK(status IN ('queued', 'running', 'completed', 'failed')),
            progress INTEGER NOT NULL DEFAULT 0,
            step TEXT NOT NULL DEFAULT '',
            result_json TEXT NOT NULL DEFAULT '{}',
            error TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_jobs_user ON jobs(user_id);
        """,
    ),
    (
        2,
        "add_project_exploration_and_test_creds",
        """
        ALTER TABLE projects ADD COLUMN exploration_json TEXT NOT NULL DEFAULT '{}';
        ALTER TABLE projects ADD COLUMN test_creds_enc TEXT DEFAULT NULL;
        ALTER TABLE projects ADD COLUMN indexed_chunks INTEGER NOT NULL DEFAULT 0;
        """,
    ),
]


def _connect(db_path: Path | None = None) -> sqlite3.Connection:
    path = db_path or get_db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=30.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA journal_mode = WAL;")
    conn.execute("PRAGMA busy_timeout = 10000;")
    return conn


@contextmanager
def db_conn(db_path: Path | None = None) -> Iterator[sqlite3.Connection]:
    with _DB_LOCK:
        conn = _connect(db_path)
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()


def init_db(db_path: Path | None = None) -> list[int]:
    """Run all pending SQLite schema migrations transactionally. Returns applied version numbers."""
    applied_now: list[int] = []
    with db_conn(db_path) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS schema_migrations (
                version INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                applied_at TEXT NOT NULL
            );
            """
        )
        rows = conn.execute("SELECT version FROM schema_migrations").fetchall()
        existing = {r["version"] for r in rows}

        for version, name, sql in MIGRATIONS:
            if version in existing:
                continue
            # executescript commits implicitly, so run statements sequentially inside transaction
            for stmt in [s.strip() for s in sql.split(";") if s.strip()]:
                conn.execute(stmt)
            conn.execute(
                "INSERT INTO schema_migrations (version, name, applied_at) VALUES (?, ?, ?)",
                (version, name, utcnow_iso()),
            )
            applied_now.append(version)
    return applied_now


def get_applied_migrations(db_path: Path | None = None) -> list[dict[str, Any]]:
    with db_conn(db_path) as conn:
        rows = conn.execute("SELECT version, name, applied_at FROM schema_migrations ORDER BY version").fetchall()
        return [dict(r) for r in rows]


# ---------------- Project & Attempt Persistence Helpers ----------------

def _deserialize_project(row: sqlite3.Row, conn: sqlite3.Connection) -> dict[str, Any]:
    pid = row["id"]
    turns = conn.execute(
        "SELECT id, attempt_id, section, visitor, text, detected_language, created_at "
        "FROM pitch_turns WHERE project_id = ? ORDER BY id ASC",
        (pid,),
    ).fetchall()
    questions = conn.execute(
        "SELECT id, attempt_id, section, visitor, shark, claim, evidence, question, better_answer, "
        "employee_answer, answer_verdict, answer_feedback, followup_question, followup_answer, "
        "followup_verdict, followup_feedback, created_at "
        "FROM questions WHERE project_id = ? ORDER BY created_at ASC",
        (pid,),
    ).fetchall()
    attempts = conn.execute(
        "SELECT id, visitor, language, readiness_score, readiness_reasons_json, roadmap_json, created_at, completed_at "
        "FROM attempts WHERE project_id = ? ORDER BY created_at DESC",
        (pid,),
    ).fetchall()
    attempt_list = []
    for a in attempts:
        d = dict(a)
        d["readiness_reasons"] = json.loads(d.pop("readiness_reasons_json") or "[]")
        d["roadmap"] = json.loads(d.pop("roadmap_json") or "[]")
        attempt_list.append(d)

    active_attempt_id = attempt_list[0]["id"] if attempt_list else None
    return {
        "id": pid,
        "owner_id": row["owner_id"],
        "repo": row["repo_url"],
        "base": row["live_url"],
        "description": row["description"],
        "commit_sha": row["commit_sha"],
        "deployed_commit": row["deployed_commit"],
        "commit_match": row["commit_match"],
        "files": json.loads(row["files_json"] or "{}"),
        "features": json.loads(row["features_json"] or "[]"),
        "secret_findings": json.loads(row["secret_findings_json"] or "[]"),
        "drafts": json.loads(row["drafts_json"] or "{}"),
        "screenshots": json.loads(row["screenshots_json"] or "[]"),
        "exploration": json.loads(row["exploration_json"] or "{}"),
        "indexed_chunks": int(row["indexed_chunks"] or 0),
        "has_test_creds": bool(row["test_creds_enc"]),
        "test_creds_enc": row["test_creds_enc"],
        "is_private": bool(row["is_private"]),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "pitch_history": [dict(t) for t in turns],
        "questions": [dict(q) for q in questions],
        "attempts": attempt_list,
        "active_attempt_id": active_attempt_id,
    }


def save_new_project(
    *,
    owner_id: str,
    repo_url: str,
    live_url: str,
    description: str,
    commit_sha: str,
    files: dict[str, str],
    features: list[dict[str, Any]],
    secret_findings: list[dict[str, Any]],
    deployed_commit: str = "",
    commit_match: str = "untested",
    screenshots: list[dict[str, Any]] | None = None,
    exploration: dict[str, Any] | None = None,
    indexed_chunks: int = 0,
    test_creds_enc: str | None = None,
    pid: str | None = None,
) -> dict[str, Any]:
    pid = pid or uuid.uuid4().hex
    now = utcnow_iso()
    attempt_id = uuid.uuid4().hex
    with db_conn() as conn:
        conn.execute(
            """
            INSERT INTO projects (
                id, owner_id, repo_url, live_url, description, commit_sha,
                deployed_commit, commit_match, files_json, features_json,
                secret_findings_json, drafts_json, screenshots_json,
                exploration_json, test_creds_enc, indexed_chunks,
                is_private, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '{}', ?, ?, ?, ?, 1, ?, ?)
            """,
            (
                pid,
                owner_id,
                repo_url,
                live_url,
                description,
                commit_sha,
                deployed_commit,
                commit_match,
                json.dumps(files, ensure_ascii=False),
                json.dumps(features, ensure_ascii=False),
                json.dumps(secret_findings, ensure_ascii=False),
                json.dumps(screenshots or [], ensure_ascii=False),
                json.dumps(exploration or {}, ensure_ascii=False),
                test_creds_enc,
                indexed_chunks,
                now,
                now,
            ),
        )
        conn.execute(
            "INSERT INTO attempts (id, project_id, user_id, visitor, language, created_at) VALUES (?, ?, ?, 'client', 'en-IN', ?)",
            (attempt_id, pid, owner_id, now),
        )
        row = conn.execute("SELECT * FROM projects WHERE id = ?", (pid,)).fetchone()
        return _deserialize_project(row, conn)


def load_project(pid: str) -> dict[str, Any] | None:
    with db_conn() as conn:
        row = conn.execute("SELECT * FROM projects WHERE id = ?", (pid,)).fetchone()
        if row is None:
            return None
        return _deserialize_project(row, conn)


def list_user_projects(owner_id: str) -> list[dict[str, Any]]:
    with db_conn() as conn:
        rows = conn.execute(
            """
            SELECT p.id, p.repo_url, p.live_url, p.description, p.commit_sha, p.commit_match,
                   p.created_at, p.updated_at,
                   (SELECT COUNT(*) FROM questions q WHERE q.project_id = p.id) AS question_count,
                   (SELECT COUNT(*) FROM attempts a WHERE a.project_id = p.id) AS attempt_count,
                   (SELECT readiness_score FROM attempts a WHERE a.project_id = p.id AND a.readiness_score IS NOT NULL ORDER BY a.created_at DESC LIMIT 1) AS latest_score
            FROM projects p
            WHERE p.owner_id = ?
            ORDER BY p.updated_at DESC
            """,
            (owner_id,),
        ).fetchall()
        return [dict(r) for r in rows]


def update_project_fields(pid: str, **fields: Any) -> None:
    mapping = {
        "features": ("features_json", True),
        "drafts": ("drafts_json", True),
        "screenshots": ("screenshots_json", True),
        "exploration": ("exploration_json", True),
        "secret_findings": ("secret_findings_json", True),
        "deployed_commit": ("deployed_commit", False),
        "commit_match": ("commit_match", False),
        "indexed_chunks": ("indexed_chunks", False),
        "test_creds_enc": ("test_creds_enc", False),
    }
    sets: list[str] = ["updated_at = ?"]
    vals: list[Any] = [utcnow_iso()]
    for key, val in fields.items():
        if key not in mapping:
            continue
        col, is_json = mapping[key]
        sets.append(f"{col} = ?")
        vals.append(json.dumps(val, ensure_ascii=False) if is_json else val)
    vals.append(pid)
    with db_conn() as conn:
        conn.execute(f"UPDATE projects SET {', '.join(sets)} WHERE id = ?", vals)


def create_new_attempt(project_id: str, user_id: str, visitor: str = "client", language: str = "en-IN") -> str:
    aid = uuid.uuid4().hex
    now = utcnow_iso()
    with db_conn() as conn:
        conn.execute(
            "INSERT INTO attempts (id, project_id, user_id, visitor, language, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (aid, project_id, user_id, visitor, language, now),
        )
        conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (now, project_id))
    return aid


def record_pitch_turn(
    *,
    attempt_id: str,
    project_id: str,
    section: str,
    visitor: str,
    text: str,
    detected_language: str,
) -> int:
    now = utcnow_iso()
    with db_conn() as conn:
        cur = conn.execute(
            "INSERT INTO pitch_turns (attempt_id, project_id, section, visitor, text, detected_language, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (attempt_id, project_id, section, visitor, text, detected_language, now),
        )
        conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (now, project_id))
        return int(cur.lastrowid)


def record_question(
    *,
    attempt_id: str,
    project_id: str,
    section: str,
    visitor: str,
    shark: str,
    claim: str,
    evidence: str,
    question: str,
    better_answer: str,
) -> str:
    qid = uuid.uuid4().hex
    now = utcnow_iso()
    with db_conn() as conn:
        conn.execute(
            """
            INSERT INTO questions (
                id, attempt_id, project_id, section, visitor, shark,
                claim, evidence, question, better_answer, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (qid, attempt_id, project_id, section, visitor, shark, claim, evidence, question, better_answer, now),
        )
        conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (now, project_id))
    return qid


def update_question_answer(
    qid: str,
    *,
    employee_answer: str | None = None,
    answer_verdict: str | None = None,
    answer_feedback: str | None = None,
    followup_question: str | None = None,
    followup_answer: str | None = None,
    followup_verdict: str | None = None,
    followup_feedback: str | None = None,
) -> None:
    updates: list[str] = []
    vals: list[Any] = []
    for col, val in (
        ("employee_answer", employee_answer),
        ("answer_verdict", answer_verdict),
        ("answer_feedback", answer_feedback),
        ("followup_question", followup_question),
        ("followup_answer", followup_answer),
        ("followup_verdict", followup_verdict),
        ("followup_feedback", followup_feedback),
    ):
        if val is not None:
            updates.append(f"{col} = ?")
            vals.append(val)
    if not updates:
        return
    vals.append(qid)
    with db_conn() as conn:
        conn.execute(f"UPDATE questions SET {', '.join(updates)} WHERE id = ?", vals)


def save_attempt_score(
    attempt_id: str,
    *,
    readiness_score: float,
    readiness_reasons: list[dict[str, Any]],
    roadmap: list[str],
) -> None:
    now = utcnow_iso()
    with db_conn() as conn:
        conn.execute(
            "UPDATE attempts SET readiness_score = ?, readiness_reasons_json = ?, roadmap_json = ?, completed_at = ? WHERE id = ?",
            (
                readiness_score,
                json.dumps(readiness_reasons, ensure_ascii=False),
                json.dumps(roadmap, ensure_ascii=False),
                now,
                attempt_id,
            ),
        )


def delete_project_record(pid: str, owner_id: str) -> bool:
    with db_conn() as conn:
        cur = conn.execute("DELETE FROM projects WHERE id = ? AND owner_id = ?", (pid, owner_id))
        return cur.rowcount > 0


def delete_user_completely(user_id: str) -> list[str]:
    """Delete user and cascade-delete all sessions, projects, attempts, turns, questions, and jobs.

    Returns deleted project IDs so callers can also purge vector indices and screenshot files.
    """
    with db_conn() as conn:
        pids = [r["id"] for r in conn.execute("SELECT id FROM projects WHERE owner_id = ?", (user_id,)).fetchall()]
        conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
        return pids
