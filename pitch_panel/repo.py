"""Safe, non-executing repository reader with proven secret scanning and size limits."""

from __future__ import annotations

import base64
import os
import re
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from fastapi import HTTPException

from pitch_panel.security import scan_and_redact, scan_directory_with_gitleaks

ALLOWED_CODE_EXTENSIONS = {
    ".py", ".js", ".ts", ".jsx", ".tsx", ".mjs", ".cjs",
    ".java", ".kt", ".php", ".go", ".rb", ".rs", ".cs",
    ".html", ".css", ".sql", ".json", ".yaml", ".yml", ".toml", ".md",
}
IGNORED_DIRS = {
    "node_modules", ".git", "dist", "build", ".venv", "venv",
    "__pycache__", ".next", ".nuxt", "target", "vendor", "coverage",
}

_GITHUB_URL_RE = re.compile(r"https://github\.com/[\w.-]+/[\w.-]+(?:\.git)?/?")


def _max_file_bytes() -> int:
    return int(os.getenv("MAX_REPO_FILE_BYTES", str(120_000)))


def _max_total_files() -> int:
    return int(os.getenv("MAX_REPO_FILES", "400"))


def _max_total_bytes() -> int:
    return int(os.getenv("MAX_REPO_TOTAL_BYTES", str(10 * 1024 * 1024)))


def _max_clone_bytes() -> int:
    return int(float(os.getenv("MAX_REPO_CLONE_MB", "50")) * 1024 * 1024)


@dataclass
class RepoSnapshot:
    files: dict[str, str]
    commit_sha: str = ""
    secret_findings: list[dict] = field(default_factory=list)
    skipped_files: int = 0
    total_bytes_scanned: int = 0


def validate_repo_url(repo: str) -> str:
    repo = (repo or "").strip()
    if _GITHUB_URL_RE.fullmatch(repo):
        return repo
    if os.getenv("ALLOW_LOCAL_REPOS", "").lower() in ("1", "true", "yes") and repo.startswith("file://"):
        local_path = Path(repo.removeprefix("file://")).resolve()
        if local_path.is_dir() and (local_path / ".git").exists():
            return str(local_path)
    raise HTTPException(400, "Use a https://github.com/owner/name URL")


def _directory_size_bytes(root: Path) -> int:
    total = 0
    for p in root.rglob("*"):
        if p.is_file() and not p.is_symlink():
            try:
                total += p.stat().st_size
            except OSError:
                pass
    return total


def read_repo_snapshot(
    repo: str,
    *,
    github_token: str | None = None,
    progress_cb: Callable[[int, str], None] | None = None,
) -> RepoSnapshot:
    """Shallow-clone a git repo without executing any hooks/symlinks, enforce size limits, scan & redact secrets."""
    clone_source = validate_repo_url(repo)
    max_file_bytes = _max_file_bytes()
    max_total_files = _max_total_files()
    max_total_bytes = _max_total_bytes()
    max_clone_bytes = _max_clone_bytes()

    with tempfile.TemporaryDirectory(prefix="pitch_repo_") as tmp_dir:
        if progress_cb:
            progress_cb(15, "Cloning repository (shallow, hooks disabled)")

        cmd = [
            "git",
            "-c", "core.symlinks=false",
            "-c", "core.hooksPath=/dev/null",
            "-c", "submodule.recurse=false",
            "clone",
            "--depth", "1",
            "--no-tags",
        ]
        env = {
            **os.environ,
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_LFS_SKIP_SMUDGE": "1",
        }
        if github_token and clone_source.startswith("https://github.com/"):
            basic = base64.b64encode(f"x-access-token:{github_token}".encode("utf-8")).decode("ascii")
            cmd.extend(["-c", f"http.https://github.com/.extraheader=AUTHORIZATION: basic {basic}"])

        cmd.extend([clone_source, tmp_dir])
        try:
            proc = subprocess.run(cmd, capture_output=True, timeout=120, env=env, check=False)
        except subprocess.TimeoutExpired as exc:
            raise HTTPException(408, "Cloning the repository timed out") from exc

        if proc.returncode != 0:
            raise HTTPException(
                400,
                "Could not clone the repository. For private repositories, save a GitHub Personal Access Token in Account Settings.",
            )

        root = Path(tmp_dir)
        clone_bytes = _directory_size_bytes(root)
        if clone_bytes > max_clone_bytes:
            limit_mb = round(max_clone_bytes / (1024 * 1024), 2)
            actual_mb = round(clone_bytes / (1024 * 1024), 2)
            raise HTTPException(
                413,
                f"Repository exceeds maximum allowed size ({actual_mb} MB > {limit_mb} MB limit).",
            )

        sha_proc = subprocess.run(
            ["git", "-C", tmp_dir, "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        commit_sha = sha_proc.stdout.strip() if sha_proc.returncode == 0 else ""

        if progress_cb:
            progress_cb(35, "Scanning repository for secrets")
        gitleaks_by_file = scan_directory_with_gitleaks(root)

        if progress_cb:
            progress_cb(50, "Reading and redacting source files")

        files: dict[str, str] = {}
        all_findings: list[dict] = []
        total_bytes = 0
        skipped = 0

        for p in sorted(root.rglob("*")):
            rel = p.relative_to(root)
            if IGNORED_DIRS & set(rel.parts):
                continue
            if not p.is_file() or p.is_symlink():
                continue
            if p.suffix.lower() not in ALLOWED_CODE_EXTENSIONS:
                continue
            try:
                size = p.stat().st_size
            except OSError:
                continue
            if size > max_file_bytes or len(files) >= max_total_files or (total_bytes + size) > max_total_bytes:
                skipped += 1
                continue

            rel_posix = rel.as_posix()
            raw_text = p.read_text(encoding="utf-8", errors="ignore")
            redacted_text, file_findings = scan_and_redact(
                raw_text,
                filename_hint=rel_posix,
                extra_findings=gitleaks_by_file.get(rel_posix),
            )
            files[rel_posix] = redacted_text
            all_findings.extend(file_findings)
            total_bytes += size

        return RepoSnapshot(
            files=files,
            commit_sha=commit_sha,
            secret_findings=all_findings,
            skipped_files=skipped,
            total_bytes_scanned=total_bytes,
        )
