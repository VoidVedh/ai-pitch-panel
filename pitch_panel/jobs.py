"""Background job manager with SQLite progress tracking."""

from __future__ import annotations

import json
import uuid
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable

from fastapi import HTTPException

from pitch_panel.db import db_conn, utcnow_iso

_EXECUTOR = ThreadPoolExecutor(max_workers=4, thread_name_prefix="pitch_job_")


def create_job(user_id: str, kind: str, initial_step: str = "Queued") -> str:
    jid = uuid.uuid4().hex
    now = utcnow_iso()
    with db_conn() as conn:
        conn.execute(
            """
            INSERT INTO jobs (id, user_id, kind, status, progress, step, result_json, error, created_at, updated_at)
            VALUES (?, ?, ?, 'queued', 0, ?, '{}', '', ?, ?)
            """,
            (jid, user_id, kind, initial_step, now, now),
        )
    return jid


def update_job(
    jid: str,
    *,
    status: str | None = None,
    progress: int | None = None,
    step: str | None = None,
    project_id: str | None = None,
    result: dict[str, Any] | None = None,
    error: str | None = None,
) -> None:
    sets = ["updated_at = ?"]
    vals: list[Any] = [utcnow_iso()]
    if status is not None:
        sets.append("status = ?")
        vals.append(status)
    if progress is not None:
        sets.append("progress = ?")
        vals.append(max(0, min(100, int(progress))))
    if step is not None:
        sets.append("step = ?")
        vals.append(step)
    if project_id is not None:
        sets.append("project_id = ?")
        vals.append(project_id)
    if result is not None:
        sets.append("result_json = ?")
        vals.append(json.dumps(result, ensure_ascii=False))
    if error is not None:
        sets.append("error = ?")
        vals.append(error[:1000])
    vals.append(jid)
    with db_conn() as conn:
        conn.execute(f"UPDATE jobs SET {', '.join(sets)} WHERE id = ?", vals)


def get_job(jid: str, user_id: str) -> dict[str, Any]:
    with db_conn() as conn:
        row = conn.execute("SELECT * FROM jobs WHERE id = ? AND user_id = ?", (jid, user_id)).fetchone()
    if row is None:
        raise HTTPException(404, "Job not found.")
    d = dict(row)
    d["result"] = json.loads(d.pop("result_json") or "{}")
    return d


def list_user_jobs(user_id: str, limit: int = 20) -> list[dict[str, Any]]:
    with db_conn() as conn:
        rows = conn.execute(
            "SELECT id, project_id, kind, status, progress, step, error, created_at, updated_at "
            "FROM jobs WHERE user_id = ? ORDER BY created_at DESC LIMIT ?",
            (user_id, limit),
        ).fetchall()
    return [dict(r) for r in rows]


def submit_background_job(
    user_id: str,
    kind: str,
    fn: Callable[[Callable[[int, str], None]], dict[str, Any]],
) -> str:
    """Enqueue a callable that receives `report_progress(pct, step)` and returns a result dict."""
    jid = create_job(user_id, kind, initial_step="Queued")

    def _runner() -> None:
        def report_progress(pct: int, step: str) -> None:
            update_job(jid, status="running", progress=pct, step=step)

        try:
            update_job(jid, status="running", progress=5, step="Starting")
            res = fn(report_progress)
            pid = res.get("id") or res.get("project_id")
            update_job(
                jid,
                status="completed",
                progress=100,
                step="Done",
                project_id=pid,
                result=res,
            )
        except HTTPException as exc:
            update_job(jid, status="failed", step="Failed", error=str(exc.detail))
        except Exception as exc:
            update_job(jid, status="failed", step="Failed", error=f"Unexpected job error: {exc}")

    _EXECUTOR.submit(_runner)
    return jid
