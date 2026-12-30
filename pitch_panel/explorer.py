"""Isolated Playwright live-app explorer orchestrator, screenshot manager, and commit comparator."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Iterable

from pitch_panel.db import get_db_path
from pitch_panel.probe import can_probe_feature, probe_approved_features
from pitch_panel.security import resolve_and_pin_url

WORKER_SCRIPT = Path(__file__).resolve().parent / "explorer_worker.py"
DEFAULT_EXPLORER_IMAGE = os.getenv("EXPLORER_CONTAINER_IMAGE", "ai-pitch-panel-explorer:latest")


def get_screenshots_dir(project_id: str) -> Path:
    safe_id = re.sub(r"[^a-zA-Z0-9_-]", "", project_id)
    d = get_db_path().parent / "screenshots" / safe_id
    d.mkdir(parents=True, exist_ok=True)
    return d


def delete_project_screenshots(project_id: str) -> None:
    safe_id = re.sub(r"[^a-zA-Z0-9_-]", "", project_id)
    d = get_db_path().parent / "screenshots" / safe_id
    if d.exists():
        shutil.rmtree(d, ignore_errors=True)


def compare_commits(repo_sha: str, deployed_sha: str) -> str:
    """Compare git repo HEAD SHA against live app's reported commit/version string."""
    r = (repo_sha or "").strip().lower()
    d = (deployed_sha or "").strip().lower()
    if not r or not d:
        return "untested"
    # Extract hex SHA if embedded inside a longer version string (e.g. "1.2.0+a1b2c3d")
    m = re.search(r"[0-9a-f]{7,40}", d)
    if not m:
        return "untested"
    d_hex = m.group(0)
    short_len = min(len(r), len(d_hex))
    if short_len < 7:
        return "untested"
    return "matched" if r[:short_len] == d_hex[:short_len] else "mismatch"


def _docker_explorer_available(image: str) -> bool:
    if not shutil.which("docker"):
        return False
    try:
        info = subprocess.run(["docker", "info"], capture_output=True, timeout=4, check=False)
        if info.returncode != 0:
            return False
        img = subprocess.run(["docker", "image", "inspect", image], capture_output=True, timeout=4, check=False)
        return img.returncode == 0
    except subprocess.SubprocessError:
        return False


def _run_worker_in_docker(payload: dict[str, Any], screenshot_dir: Path, image: str) -> dict[str, Any]:
    container_payload = {**payload, "screenshot_dir": "/screenshots"}
    cmd = [
        "docker", "run", "--rm", "-i",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--memory=512m",
        "--pids-limit=128",
        "--read-only",
        "--tmpfs", "/tmp:rw,noexec,nosuid,size=128m",
        "--add-host=host.docker.internal:host-gateway",
        "-v", f"{screenshot_dir.resolve()}:/screenshots:rw",
        image,
    ]
    proc = subprocess.run(
        cmd,
        input=json.dumps(container_payload),
        capture_output=True,
        text=True,
        timeout=90,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"Docker explorer failed: {proc.stderr[:300]}")
    return json.loads(proc.stdout)


def _run_worker_in_subprocess(payload: dict[str, Any]) -> dict[str, Any]:
    # Strip secrets/credentials from child environment while keeping browser cache paths
    safe_env = {
        k: v
        for k, v in os.environ.items()
        if k in ("PATH", "HOME", "TMPDIR", "TEMP", "TMP", "PLAYWRIGHT_BROWSERS_PATH", "LANG", "LC_ALL")
    }
    proc = subprocess.run(
        [sys.executable, str(WORKER_SCRIPT)],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        timeout=90,
        env=safe_env,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"Playwright explorer subprocess failed: {proc.stderr[:300]}")
    return json.loads(proc.stdout)


def explore_approved_workflows(
    *,
    project_id: str,
    base_url: str,
    repo_commit_sha: str,
    features: list[dict[str, Any]],
    approved_indices: list[int] | None = None,
    allowed_hosts: Iterable[str] | None = None,
    test_account: dict[str, Any] | None = None,
    use_browser: bool = True,
) -> dict[str, Any]:
    """Rerun approved routes via isolated Playwright browser (with screenshots & login) and compare deployed commit."""
    # Validate target URL first via strict SSRF/DNS checks
    target = resolve_and_pin_url(base_url, allowed_hosts=allowed_hosts)
    norm_allowed = sorted(set([target.hostname] + [str(h).strip().lower() for h in (allowed_hosts or []) if str(h).strip()]))

    if approved_indices is not None:
        approved_set = set(approved_indices)
        for i, feat in enumerate(features):
            feat["approved"] = i in approved_set

    approved_features = [f for f in features if can_probe_feature(f)]
    approved_paths = [f["path"] for f in approved_features]

    # If no routes are approved AND no test account login requested, touch NOTHING!
    if not approved_paths and not test_account:
        return {
            "isolation_mode": "skipped",
            "routes_checked": 0,
            "screenshots": [],
            "deployed_commit": "",
            "commit_match": "untested",
            "login": {"performed": False, "success": False, "detail": "No approved routes selected"},
            "blocked_requests": [],
        }

    # Fast fallback when browser exploration disabled
    if not use_browser:
        probe_approved_features(base_url, features, approved_indices=approved_indices, allowed_hosts=allowed_hosts)
        return {
            "isolation_mode": "http-probe",
            "routes_checked": len(approved_features),
            "screenshots": [],
            "deployed_commit": "",
            "commit_match": "untested",
            "login": {"performed": False, "success": False, "detail": "HTTP probe mode"},
            "blocked_requests": [],
        }

    screenshot_dir = get_screenshots_dir(project_id)
    payload = {
        "base_url": target.normalized_url,
        "allowed_hosts": norm_allowed,
        "approved_paths": approved_paths,
        "test_account": test_account,
        "screenshot_dir": str(screenshot_dir),
        "timeout_ms": 12000,
    }

    mode_pref = os.getenv("EXPLORER_MODE", "auto").lower()
    image = os.getenv("EXPLORER_CONTAINER_IMAGE", DEFAULT_EXPLORER_IMAGE)

    if mode_pref == "docker" or (mode_pref == "auto" and _docker_explorer_available(image)):
        isolation_mode = "docker-container"
        raw = _run_worker_in_docker(payload, screenshot_dir, image)
    else:
        isolation_mode = "isolated-subprocess"
        raw = _run_worker_in_subprocess(payload)

    # Map measured browser results back onto features WITHOUT clobbering employee_override
    by_path = {r["path"]: r for r in raw.get("routes", [])}
    for feat in approved_features:
        res = by_path.get(feat["path"])
        if not res:
            continue
        measured = res.get("status", "untested")
        feat["measured_status"] = measured
        feat["http_status"] = res.get("http_status")
        feat["probe_note"] = res.get("note", "")
        feat["screenshot"] = res.get("screenshot", "")
        feat["console_errors"] = res.get("console_errors", [])
        feat["page_errors"] = res.get("page_errors", [])
        # Keep measured status separate from employee's manual correction!
        if not feat.get("employee_override"):
            feat["status"] = measured

    deployed_commit = str(raw.get("deployed_commit") or "").strip()
    commit_match = compare_commits(repo_commit_sha, deployed_commit)

    return {
        "isolation_mode": isolation_mode,
        "routes_checked": len(approved_features),
        "screenshots": raw.get("screenshots", []),
        "deployed_commit": deployed_commit,
        "commit_match": commit_match,
        "login": raw.get("login", {}),
        "blocked_requests": raw.get("blocked_requests", []),
    }
