"""End-to-end browser test covering Phase 1 + Phase 2 with Playwright, sample_app, SQLite persistence, and REAL Ollama."""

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
    raise RuntimeError(f"Service did not become ready at {url}")


def _ollama_has_model(model: str) -> bool:
    try:
        r = httpx.get("http://127.0.0.1:11434/api/tags", timeout=3.0)
        names = [m.get("name", "") for m in r.json().get("models", [])]
        return any(n == model or n.startswith(model + ":") for n in names)
    except Exception:
        return False


@pytest.mark.e2e
def test_phase1_and_phase2_browser_flow_with_real_ollama():
    if not _ollama_has_model(os.getenv("MODEL", "qwen2.5:7b")):
        pytest.skip("Local Ollama model not available")

    app_port = _free_port()
    sample_port = _free_port()

    with tempfile.TemporaryDirectory(prefix="sample_e2e_") as work_dir:
        work = Path(work_dir)
        repo_path = work / "sample_repo"
        repo_path.mkdir()
        db_path = work / "e2e.db"

        shutil.copy(ROOT / "sample_app" / "main.py", repo_path / "main.py")
        subprocess.run(["git", "init"], cwd=repo_path, check=True, capture_output=True)
        subprocess.run(["git", "config", "user.name", "Test"], cwd=repo_path, check=True, capture_output=True)
        subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo_path, check=True, capture_output=True)
        subprocess.run(["git", "add", "."], cwd=repo_path, check=True, capture_output=True)
        subprocess.run(["git", "commit", "-m", "init sample"], cwd=repo_path, check=True, capture_output=True)

        env_main = {
            **os.environ,
            "ALLOWED_HOSTS": "127.0.0.1,localhost",
            "ALLOW_LOCAL_REPOS": "1",
            "DB_PATH": str(db_path),
        }
        sample_proc = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "sample_app.main:app", "--host", "127.0.0.1", "--port", str(sample_port)],
            cwd=ROOT,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        main_proc = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "app:app", "--host", "127.0.0.1", "--port", str(app_port)],
            cwd=ROOT,
            env=env_main,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )

        try:
            _wait_ready(f"http://127.0.0.1:{sample_port}/api/v1/health")
            _wait_ready(f"http://127.0.0.1:{app_port}/api/health")

            page_errors: list[str] = []
            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                page = browser.new_page()
                page.on("pageerror", lambda err: page_errors.append(str(err)))

                page.goto(f"http://127.0.0.1:{app_port}/", wait_until="networkidle")

                # 1. Phase 2: Register a real account via UI
                page.wait_for_selector("#auth-section:not([hidden])", timeout=10000)
                page.fill("#reg-name", "Priya Sharma")
                page.fill("#reg-email", "priya@company.com")
                page.fill("#reg-password", "PriyaSecurePass2026!")
                page.click("#register-btn")
                page.wait_for_selector("#workspace-section:not([hidden])", timeout=10000)
                assert "Priya Sharma" in page.text_content("#user-greeting")

                # 2. Verify UI handles blocked metadata URL cleanly
                page.fill("#repo", f"file://{repo_path}")
                page.fill("#url", "http://169.254.169.254")
                page.fill("#desc", "TaskFlow workspace for engineering teams")
                page.check("#ok")
                page.click("#study")
                page.wait_for_selector("#error-banner:not([hidden])", timeout=10000)
                assert "blocked" in page.text_content("#error-text").lower()

                # 3. Submit real project via background job with progress polling
                page.fill("#url", f"http://127.0.0.1:{sample_port}")
                page.click("#study")
                page.wait_for_selector("#room:not([hidden])", timeout=25000)

                facts_text = page.text_content("#facts")
                assert "/api/v1/health" in facts_text
                assert "/api/v1/tasks" in facts_text
                assert "/api/v1/reports/summary" in facts_text
                assert "/api/v1/logout" in facts_text
                assert "side-effect caution" in facts_text

                # 4. Approve ONLY safe GET routes and run demo check (with Playwright screenshots & commit check)
                page.click("#select-safe")
                page.click("#check")
                page.wait_for_function(
                    "() => document.getElementById('q').textContent.includes('Demo check completed')",
                    timeout=35000,
                )
                outline = page.text_content("#outline")
                assert "/api/v1/health" in outline
                assert "/api/v1/reports/summary" in outline
                assert "ChromaDB indexed chunks:" in page.text_content("#evidence-meta")
                assert page.locator("#screenshots-gallery img").count() >= 1

                # 5. Per-section draft saving & clearing
                page.select_option("#section", "Problem")
                page.fill("#text", "Teams lose track of internal tasks.")
                page.select_option("#section", "Demo")
                assert page.input_value("#text") == ""
                page.select_option("#section", "Problem")
                assert page.input_value("#text") == "Teams lose track of internal tasks."

                # 6. Pure Devanagari pitch with REAL Ollama 5-shark panel + moderator
                page.select_option("#section", "Demo")
                page.select_option("#lang", "hi-IN")
                hindi_pitch = (
                    "हमारा सिस्टम उपयोगकर्ता लॉगिन और पासवर्ड सुरक्षा देता है, "
                    "रिपोर्ट सारांश पूरी तरह काम करता है और ऑटोमेटिक बिलिंग इनवॉइस भी बनाता है।"
                )
                page.fill("#text", hindi_pitch)
                page.click("#ask")
                assert page.is_disabled("#ask")

                page.wait_for_function(
                    "() => !document.getElementById('ask').disabled",
                    timeout=180000,
                )
                assert page.is_hidden("#error-banner"), f"Unexpected UI error: {page.text_content('#error-text')}"
                assert page.input_value("#text") == ""

                # If a shark asked a question, verify the Answer box works with real Ollama too!
                if not page.is_hidden("#active-question-box"):
                    page.fill("#answer-input", "रिपोर्ट सारांश अभी partial है और बिलिंग हमारी next sprint roadmap में है।")
                    page.click("#answer-submit")
                    page.wait_for_function(
                        "() => !document.getElementById('answer-submit').disabled",
                        timeout=120000,
                    )
                    assert page.is_hidden("#error-banner"), f"Answer error: {page.text_content('#error-text')}"
                    assert not page.is_hidden("#aq-feedback")

                # 7. Reload page -> verify SQLite session & saved project history persist!
                page.reload(wait_until="networkidle")
                page.wait_for_selector("#workspace-section:not([hidden])", timeout=10000)
                assert "TaskFlow workspace" in page.text_content("#projects-list")
                page.click("#projects-list button:has-text('Open')")
                page.wait_for_selector("#room:not([hidden])", timeout=10000)
                assert "Saved session transcript" in page.text_content("#section-transcript")

                # 8. Delete my data via UI dialog
                page.click("#delete-account-open")
                page.wait_for_selector("#delete-account-dialog[open]", timeout=5000)
                page.fill("#delete-account-pw", "PriyaSecurePass2026!")
                page.click("#delete-account-confirm-btn")
                page.wait_for_selector("#auth-section:not([hidden])", timeout=10000)

                assert page_errors == [], f"Uncaught page errors: {page_errors}"
                browser.close()
        finally:
            for proc in (main_proc, sample_proc):
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=5)
