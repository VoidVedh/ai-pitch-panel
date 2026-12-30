"""Phase 7 final 'DONE MEANS' E2E verification:
A brand-new user registers, submits a real project, gets an accurate fact sheet with live screenshots,
rehearses in ALL THREE LANGUAGES (English, Hindi, Marathi) with real local Ollama & local Piper TTS,
checks responsive/accessible 5-shark pitch room layout (desktop + mobile), and reads a saved report after reload."""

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
def test_phase7_done_means_all_three_languages_accessible_responsive_saved_report():
    app_port = _free_port()
    sample_port = _free_port()

    with tempfile.TemporaryDirectory(prefix="p7_final_") as work_dir:
        work = Path(work_dir)
        repo_path = work / "sample_repo"
        repo_path.mkdir()
        shutil.copy(ROOT / "sample_app" / "main.py", repo_path / "main.py")
        subprocess.run(["git", "init"], cwd=repo_path, check=True, capture_output=True)
        subprocess.run(["git", "config", "user.name", "Test"], cwd=repo_path, check=True, capture_output=True)
        subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo_path, check=True, capture_output=True)
        subprocess.run(["git", "add", "."], cwd=repo_path, check=True, capture_output=True)
        subprocess.run(["git", "commit", "-m", "init"], cwd=repo_path, check=True, capture_output=True)
        head_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo_path, text=True).strip()

        env_sample = {**os.environ, "DEPLOYED_COMMIT": head_sha[:12]}
        env_main = {
            **os.environ,
            "ALLOWED_HOSTS": "127.0.0.1,localhost",
            "ALLOW_LOCAL_REPOS": "1",
            "DB_PATH": str(work / "final.db"),
            "CHROMA_DIR": str(work / "chroma"),
            "VOICES_DIR": str(ROOT / "data" / "voices"),
            "WHISPER_DIR": str(ROOT / "data" / "whisper_models"),
            "MODEL": os.getenv("MODEL", "qwen2.5:3b"),
        }
        sample_proc = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "sample_app.main:app", "--host", "127.0.0.1", "--port", str(sample_port)],
            cwd=ROOT, env=env_sample, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        main_proc = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "app:app", "--host", "127.0.0.1", "--port", str(app_port)],
            cwd=ROOT, env=env_main, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )

        try:
            _wait_ready(f"http://127.0.0.1:{sample_port}/api/v1/health")
            _wait_ready(f"http://127.0.0.1:{app_port}/api/health")

            page_errors: list[str] = []
            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                page = browser.new_page(viewport={"width": 1280, "height": 860})
                page.on("pageerror", lambda e: page_errors.append(str(e)))

                page.goto(f"http://127.0.0.1:{app_port}/", wait_until="networkidle")

                # Accessibility checks: landmarks, skip link, 5 SVG shark avatars, labels for inputs
                assert page.locator("header").count() == 1
                assert page.locator("main").count() == 1
                assert page.locator("footer").count() == 1
                assert page.locator(".skip-link").count() == 1
                assert page.locator("#panel .shark svg").count() == 5

                # 1. Register new employee
                page.fill("#reg-name", "Ananya Joshi")
                page.fill("#reg-email", "ananya@company.com")
                page.fill("#reg-password", "AnanyaStrongPass2026!")
                page.click("#register-btn")
                page.wait_for_selector("#workspace-section:not([hidden])", timeout=10000)

                # 2. Submit real project & get accurate fact sheet
                page.fill("#repo", f"file://{repo_path}")
                page.fill("#url", f"http://127.0.0.1:{sample_port}")
                page.fill("#desc", "TaskFlow internal project tracker for engineering teams")
                page.check("#ok")
                page.click("#study")
                page.wait_for_selector("#room:not([hidden])", timeout=25000)

                # Approve safe GET routes and run Demo Check
                page.click("#select-safe")
                page.click("#check")
                page.wait_for_function(
                    "() => document.getElementById('q').textContent.includes('Demo check completed')",
                    timeout=35000,
                )
                assert "(matched)" in page.text_content("#evidence-meta")
                # Centre App View stage displays captured screenshot!
                assert not page.is_hidden("#stage-img")

                # Check accessibility: every visible input/select/textarea inside #room has accessible label
                unlabeled = page.evaluate("""() => {
                    const controls = Array.from(document.querySelectorAll('#room input, #room select, #room textarea'))
                      .filter(el => el.offsetParent !== null);
                    return controls.filter(el => {
                      const hasLabel = el.id && document.querySelector(`label[for="${el.id}"]`);
                      const wrapped = el.closest('label');
                      const aria = el.getAttribute('aria-label') || el.getAttribute('aria-labelledby');
                      return !(hasLabel || wrapped || aria);
                    }).map(el => el.outerHTML.slice(0, 80));
                }""")
                assert unlabeled == [], f"Unlabeled form controls: {unlabeled}"

                # 3. Rehearse in ALL THREE LANGUAGES with real Ollama!
                pitches = [
                    ("Problem", "en-IN", "Engineering teams struggle to track internal tasks and demo readiness before client visits."),
                    ("Demo", "hi-IN", "हमारा FastAPI अ‍ॅप /api/v1/tasks दिखाता है और reports summary अभी partial है।"),
                    ("Next step", "mr-IN", "पुढच्या sprint मध्ये आम्ही reports summary आणि HTTPS deployment पूर्ण करू."),
                ]
                for sec, lang, text in pitches:
                    page.select_option("#section", sec)
                    page.select_option("#lang", lang)
                    page.fill("#text", text)
                    page.click("#ask")
                    page.wait_for_function("() => !document.getElementById('ask').disabled", timeout=150000)
                    assert page.is_hidden("#error-banner"), f"Error on {sec}/{lang}: {page.text_content('#error-text')}"

                # 4. Save attempt score, reload page, reopen saved project, and read saved report!
                page.click("#rep")
                page.wait_for_selector("#report-panel:not([hidden])", timeout=10000)
                page.click("#save-attempt-btn")
                page.wait_for_function(
                    "() => document.getElementById('q').textContent.includes('Attempt readiness score saved')",
                    timeout=10000,
                )

                page.reload(wait_until="networkidle")
                page.wait_for_selector("#projects-list button:has-text('Open')", timeout=10000)
                page.click("#projects-list button:has-text('Open')")
                page.wait_for_selector("#room:not([hidden])", timeout=10000)
                page.click("#rep")
                page.wait_for_selector("#report-panel:not([hidden])", timeout=10000)
                assert "Readiness score:" in page.text_content("#report-readiness")
                assert "Security summary" in page.text_content("#report-security")
                assert "Actionable roadmap" in page.text_content("#report-roadmap")
                assert "Progress across attempts" in page.text_content("#report-progress")

                # 5. Responsive check: zero horizontal overflow on desktop (1280px) AND mobile (375px)!
                overflow_desktop = page.evaluate("() => document.documentElement.scrollWidth > document.documentElement.clientWidth")
                assert not overflow_desktop, "Horizontal overflow detected on desktop viewport"
                page.set_viewport_size({"width": 375, "height": 812})
                page.wait_for_timeout(200)
                overflow_mobile = page.evaluate("() => document.documentElement.scrollWidth > document.documentElement.clientWidth")
                assert not overflow_mobile, "Horizontal overflow detected on 375px mobile viewport"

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
