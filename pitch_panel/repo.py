"""Safe, non-executing repository reader with proven secret scanning and size limits."""

from __future__ import annotations

import os
import re
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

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
MAX_FILE_BYTES = int(os.getenv("MAX_REPO_FILE_BYTES", str(120_000)))
MAX_TOTAL_FILES = int(os.getenv("MAX_REPO_FILES", "400"))
MAX_TOTAL_BYTES = int(os.getenv("MAX_REPO_TOTAL_BYTES", str(10 * 1024 * 1024)))  # 10 MB text cap

_GITHUB_URL_RE = re.compile(r"https://github\.com/[\w.-]+/[\w.-]+(?:\.git)?/?")


@dataclass
class RepoSnapshot:
    files: dict[str, str]
    commit_sha: str = ""
    secret_findings: list[dict] = field(default_factory=list)
    skipped_files: int = 0


def validate_repo_url(repo: str) -> str:
    repo = (repo or "").strip()
    if _GITHUB_URL_RE.fullmatch(repo):
        return repo
    if os.getenv("ALLOW_LOCAL_REPOS", "").lower() in ("1", "true", "yes") and repo.startswith("file://"):
        local_path = Path(repo.removeprefix("file://")).resolve()
        if local_path.is_dir() and (local_path / ".git").exists():
            return str(local_path)
    raise HTTPException(400, "Use a https://github.com/owner/name URL")


def read_repo_snapshot(repo: str, *, github_token: str | None = None) -> RepoSnapshot:
    """Shallow-clone a git repo without executing any hooks/symlinks, scan & redact secrets."""
    clone_source = validate_repo_url(repo)

    with tempfile.TemporaryDirectory(prefix="pitch_repo_") as tmp_dir:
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
            # Pass auth header via git config without embedding token in URL/logs
            import base64

            basic = base64.b64encode(f"x-access-token:{github_token}".encode()).decode()
            cmd.extend(["-c", f"http.https://github.com/.extraheader=AUTHORIZATION: basic {basic}"])

        cmd.extend([clone_source, tmp_dir])
        try:
            proc = subprocess.run(cmd, capture_output=True, timeout=120, env=env, check=False)
        except subprocess.TimeoutExpired as exc:
            raise HTTPException(408, "Cloning the repository timed out") from exc

        if proc.returncode != 0:
            raise HTTPException(400, "Could not clone the repository. Check that the URL is valid and accessible.")

        # Read HEAD commit SHA safely
        sha_proc = subprocess.run(
            ["git", "-C", tmp_dir, "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        commit_sha = sha_proc.stdout.strip() if sha_proc.returncode == 0 else ""

        root = Path(tmp_dir)
        gitleaks_by_file = scan_directory_with_gitleaks(root)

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
            if size > MAX_FILE_BYTES or len(files) >= MAX_TOTAL_FILES or (total_bytes + size) > MAX_TOTAL_BYTES:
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
        )
