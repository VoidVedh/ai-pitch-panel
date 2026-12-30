"""Phase 6 browser E2E test: opt-in camera + local MediaPipe FaceLandmarker + real Ollama +
structured report (readiness score, security summary, roadmap, private delivery notes, retry weak sections)."""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx
import pytest
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _wait_ready(url: str, timeout: float = 20.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            r = httpx.get(url, timeout=2.0)
            if r.status_code < 500:
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.25)
    raise RuntimeError(f"Service not ready at {url}")


@pytest.mark.e2e
def test_phase6_browser_camera_mediapipe_report_and_retry_with_real_ollama():
    app_port = _free_port()
    sample_port = _free_port()

    with tempfile.TemporaryDirectory(prefix="p6_e2e_") as work_dir:
        work = Path(work_dir)
        repo_path = work / "sample_repo"
        repo_path.mkdir()
        shutil.copy(ROOT / "sample_app" / "main.py", repo_path / "main.py")
        subprocess.run(["git", "init"], cwd=repo_path, check=True, capture_output=True)
        subprocess.run(["git", "config", "user.name", "Test"], cwd=repo_path, check=True, capture_output=True)
        subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo_path, check=True, capture_output=True)
        subprocess.run(["git", "add", "."], cwd=repo_path, check=True, capture_output=True)
        subprocess.run(["git", "commit", "-m", "init"], cwd=repo_path, check=True, capture_output=True)

        env_main = {
            **os.environ,
            "ALLOWED_HOSTS": "127.0.0.1,localhost",
            "ALLOW_LOCAL_REPOS": "1",
            "DB_PATH": str(work / "p6.db"),
            "VOICES_DIR": str(ROOT / "data" / "voices"),
            "WHISPER_DIR": str(ROOT / "data" / "whisper_models"),
            "MODEL": os.getenv("MODEL", "qwen2.5:3b"),
        }
        sample_proc = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "sample_app.main:app", "--host", "127.0.0.1", "--port", str(sample_port)],
            cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        main_proc = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "app:app", "--host", "127.0.0.1", "--port", str(app_port)],
            cwd=ROOT, env=env_main, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )

        try:
            _wait_ready(f"http://127.0.0.1:{sample_port}/api/v1/health")
            _wait_ready(f"http://127.0.0.1:{app_port}/api/health")

            page_errors: list[str] = []
            mp_requests: list[int] = []
            with sync_playwright() as p:
                browser = p.chromium.launch(
                    headless=True,
                    args=["--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream"],
                )
                context = browser.new_context(permissions=["camera", "microphone"])
                page = context.new_page()
                page.on("pageerror", lambda e: page_errors.append(str(e)))
                page.on("response", lambda r: mp_requests.append(r.status) if "/vendor/mediapipe/" in r.url else None)

                page.goto(f"http://127.0.0.1:{app_port}/", wait_until="networkidle")
                page.fill("#reg-name", "Rohan Deshmukh")
                page.fill("#reg-email", "rohan@company.com")
                page.fill("#reg-password", "RohanStrongPass2026!")
                page.click("#register-btn")
                page.wait_for_selector("#workspace-section:not([hidden])", timeout=10000)

                page.fill("#repo", f"file://{repo_path}")
                page.fill("#url", f"http://127.0.0.1:{sample_port}")
                page.fill("#desc", "TaskFlow engineering dashboard")
                page.check("#ok")
                page.click("#study")
                page.wait_for_selector("#room:not([hidden])", timeout=25000)

                # 1. Opt-in camera via native <dialog> consent -> loads local MediaPipe FaceLandmarker!
                page.click("#cambtn")
                page.wait_for_selector("#camera-consent-dialog[open]", timeout=5000)
                page.click("#camera-consent-dialog button[value='confirm']")
                page.wait_for_selector("#cam:not([hidden])", timeout=10000)
                page.wait_for_function(
                    "() => document.getElementById('gaze-status').textContent.includes('Camera')",
                    timeout=20000,
                )
                assert 200 in mp_requests, f"Expected local /vendor/mediapipe/ requests, got {mp_requests}"

                # 2. Pitch in English with real Ollama
                page.select_option("#section", "Demo")
                page.fill("#text", "Um basically our TaskFlow app runs FastAPI and /api/v1/reports/summary works cleanly.")
                page.click("#ask")
                page.wait_for_function("() => !document.getElementById('ask').disabled", timeout=120000)
                assert page.is_hidden("#error-banner"), page.text_content("#error-text")

                # 3. Open structured report -> verify readiness score, security summary, roadmap, private delivery notes!
                page.click("#rep")
                page.wait_for_selector("#report-panel:not([hidden])", timeout=10000)
                assert "Readiness score:" in page.text_content("#report-readiness")
                assert "Security summary" in page.text_content("#report-security")
                assert "Actionable roadmap" in page.text_content("#report-roadmap")
                del_txt = page.text_content("#report-delivery")
                assert "private — visible only to you" in del_txt
                assert "No emotion detection" in del_txt
                assert "No stutter scoring" in del_txt

                # 4. Retry weak sections starts Attempt #2 cleanly!
                page.click("#retry-weak-btn")
                page.wait_for_function(
                    "() => document.getElementById('q').textContent.includes('New attempt started')",
                    timeout=10000,
                )
                assert "#2 (current)" in page.text_content("#report-progress")

                # Turn off camera cleanly
                page.click("#cambtn")
                assert page.is_hidden("#cam")

                assert page_errors == [], page_errors
                browser.close()
        finally:
            for proc in (main_proc, sample_proc):
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=5)
