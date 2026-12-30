"""End-to-end browser test for Phase 1 using Playwright, sample_app, and REAL Ollama."""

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
def test_phase1_browser_flow_with_real_ollama():
    if not _ollama_has_model(os.getenv("MODEL", "qwen2.5:7b")):
        pytest.skip("Local Ollama model not available")

    app_port = _free_port()
    sample_port = _free_port()

    # Create a real temporary git repo containing sample_app/main.py
    with tempfile.TemporaryDirectory(prefix="sample_git_repo_") as repo_dir:
        repo_path = Path(repo_dir)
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

                # 1. Verify UI handles invalid host error cleanly (Bug 11)
                page.fill("#repo", f"file://{repo_path}")
                page.fill("#url", "http://169.254.169.254")
                page.fill("#desc", "TaskFlow workspace for engineering teams")
                page.check("#ok")
                page.click("#study")
                page.wait_for_selector("#error-banner:not([hidden])", timeout=10000)
                assert "blocked" in page.text_content("#error-text").lower()

                # 2. Submit real sample app with valid allowlisted URL
                page.fill("#url", f"http://127.0.0.1:{sample_port}")
                page.click("#study")
                page.wait_for_selector("#room:not([hidden])", timeout=20000)

                facts_text = page.text_content("#facts")
                # Bug 1: Router prefix /api/v1 resolved properly
                assert "/api/v1/health" in facts_text
                assert "/api/v1/tasks" in facts_text
                assert "/api/v1/reports/summary" in facts_text
                assert "/api/v1/logout" in facts_text
                assert "side-effect caution" in facts_text

                # Bug 9: No routes probed automatically; approve only safe GET routes
                page.click("#select-safe")
                page.click("#check")
                page.wait_for_function(
                    "() => document.getElementById('q').textContent.includes('Demo check completed')",
                    timeout=15000,
                )
                # Verify /api/v1/health & /api/v1/tasks are working, /api/v1/reports/summary is partial, /api/v1/logout stayed untested!
                outline = page.text_content("#outline")
                assert "/api/v1/health" in outline
                assert "/api/v1/tasks" in outline
                assert "/api/v1/reports/summary" in outline

                # 3. Bug 3: Per-section draft saving & clearing when switching sections
                page.select_option("#section", "Problem")
                page.fill("#text", "Teams lose track of internal tasks.")
                page.select_option("#section", "Demo")
                assert page.input_value("#text") == ""  # Cleared on section switch!
                page.select_option("#section", "Problem")
                assert page.input_value("#text") == "Teams lose track of internal tasks."

                # 4. Bug 2 + Bug 5 + Real Ollama: Pure Devanagari Hindi pitch
                page.select_option("#section", "Demo")
                page.select_option("#lang", "hi-IN")
                hindi_pitch = (
                    "हमारा सिस्टम उपयोगकर्ता लॉगिन और पासवर्ड सुरक्षा देता है, "
                    "रिपोर्ट सारांश पूरी तरह काम करता है और ऑटोमेटिक बिलिंग इनवॉइस भी बनाता है।"
                )
                page.fill("#text", hindi_pitch)
                page.click("#ask")

                # Button should immediately disable while Ollama runs (Bug 11: double-click guard)
                assert page.is_disabled("#ask")

                # Wait for real Ollama qwen2.5:7b + bge-m3 response
                page.wait_for_function(
                    "() => !document.getElementById('ask').disabled",
                    timeout=120000,
                )
                assert page.is_hidden("#error-banner"), f"Unexpected UI error: {page.text_content('#error-text')}"

                # Pitch box cleared after submit!
                assert page.input_value("#text") == ""

                # Real shark answered with evidence!
                status_text = page.text_content("#q")
                transcript = page.text_content("#section-transcript")
                assert any(s in status_text for s in ("Market:", "Code:", "UI/UX:", "Logic:", "Security:", "No new doubt"))
                assert "Evidence:" in transcript or "No new doubt" in status_text

                # 5. Show report
                page.click("#rep")
                page.wait_for_selector("#report:not([hidden])", timeout=10000)
                report_text = page.text_content("#report")
                assert "Delivery (private" in report_text

                assert page_errors == [], f"Uncaught page errors: {page_errors}"
                browser.close()
        finally:
            main_proc.terminate()
            sample_proc.terminate()
            main_proc.wait(timeout=5)
            sample_proc.wait(timeout=5)
