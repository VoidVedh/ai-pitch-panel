"""Phase 5 browser E2E test: Marathi & mixed language rehearsal with real Ollama + local Piper TTS in Chromium."""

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
def test_phase5_browser_marathi_and_local_tts_with_real_ollama():
    app_port = _free_port()
    sample_port = _free_port()

    with tempfile.TemporaryDirectory(prefix="p5_e2e_") as work_dir:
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
            "DB_PATH": str(work / "p5.db"),
            "VOICES_DIR": str(ROOT / "data" / "voices"),
            "WHISPER_DIR": str(ROOT / "data" / "whisper_models"),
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

            tts_responses: list[int] = []
            page_errors: list[str] = []
            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                page = browser.new_page()
                page.on("pageerror", lambda e: page_errors.append(str(e)))
                page.on("response", lambda r: tts_responses.append(r.status) if "/api/voice/speak" in r.url else None)

                page.goto(f"http://127.0.0.1:{app_port}/", wait_until="networkidle")
                page.fill("#reg-name", "Sneha Kulkarni")
                page.fill("#reg-email", "sneha@company.com")
                page.fill("#reg-password", "SnehaStrongPass2026!")
                page.click("#register-btn")
                page.wait_for_selector("#workspace-section:not([hidden])", timeout=10000)

                page.fill("#repo", f"file://{repo_path}")
                page.fill("#url", f"http://127.0.0.1:{sample_port}")
                page.fill("#desc", "TaskFlow Marathi demo")
                page.check("#ok")
                page.click("#study")
                page.wait_for_selector("#room:not([hidden])", timeout=25000)

                assert "local Faster-Whisper STT" in page.text_content("#voice-privacy-note")

                # Pitch in Marathi + English technical terms!
                page.select_option("#lang", "mr-IN")
                page.select_option("#section", "Demo")
                page.fill("#text", "आमचा FastAPI अ‍ॅप tasks आणि reports summary देतो आणि HTTPS security वापरतो.")
                page.click("#ask")
                page.wait_for_function("() => !document.getElementById('ask').disabled", timeout=180000)
                assert page.is_hidden("#error-banner"), page.text_content("#error-text")

                # Wait briefly for local Piper TTS fetch if a shark spoke
                if not page.is_hidden("#active-question-box"):
                    page.wait_for_timeout(2000)
                    assert 200 in tts_responses, f"Expected local Piper TTS 200 response, got {tts_responses}"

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
