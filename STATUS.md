# AI Pitch Panel — Engineering Status & Plan

## Machine & Model Selection
- **OS**: macOS (Darwin 27.2.0, arm64)
- **CPU / GPU**: Apple M2 (8-core CPU, 8-core GPU, Metal 4)
- **RAM**: 16 GB Unified Memory (~69 GB disk available)
- **Available local tooling**: Python 3.12.13 (`.venv`), `uv`, Node.js v24.10.0, Docker CLI + Colima (stopped by default), `gitleaks`, Homebrew (`ollama` installing).
- **Selected Models (fit comfortably inside 16 GB Unified Memory)**:
  - **Chat / Reasoning LLM**: `qwen2.5:7b` via Ollama (~4.7 GB quantized, Apache 2.0) — strong JSON schema compliance, code analysis, and multilingual (English, Hindi, Marathi / Devanagari) support.
  - **Multilingual Embeddings**: `bge-m3` via Ollama (~1.2 GB, MIT) — cross-lingual dense embeddings for matching Devanagari/Hindi/Marathi claims against English source code in ChromaDB.
  - **Local STT (Phase 5)**: Evaluate `faster-whisper` (`small` / `medium`, MIT, int8 CPU) vs Indic models (e.g., AI4Bharat IndicConformer / IndicWhisper — license & M2 CPU latency to be verified in Phase 5).
  - **Local TTS (Phase 5)**: Evaluate `piper-tts` (MIT, ONNX) for English/Hindi + Marathi support check, with browser speech / on-screen text fallback.

## Baseline Verification
- Untouched `test_app.py`: **PASSED** (3/3 tests in Python 3.12 `.venv`).
- Untouched `app.py` server startup: **PASSED** (`HTTP 200` on `/`).
- Real Ollama inference: **VERIFIED** (`ollama 0.40.26` running locally on Metal; pulled `qwen2.5:7b` [4.7 GB] and `bge-m3:latest` [1.2 GB]; generating ~16 tokens/s).

## Implementation Plan

| Phase | Scope | Status | Test / Verification |
| :--- | :--- | :--- | :--- |
| **Phase 1** | Fix all 11 known bugs (prefix-aware route detection, multilingual/Devanagari claim extraction & semantic/translated code search, per-section pitch persistence & clearing, Web Audio silence detection + SpeechRecognition auto-restart, strict Pydantic LLM output validation + 1 retry, per-project section locking against concurrent double-click race, proven secret scanner via `detect-secrets` + `gitleaks`, hardened SSRF/DNS-rebinding/IPv4-mapped/metadata URL checks, explicit user approval before GET probing, context token budgeting & chunking, UI loading/error/double-click states). Added `sample_app/`. | `done` | **PASSED**: `test_app.py` (13/13), `tests/test_frontend_phase1.mjs` (4/4), `tests/test_browser_phase1_e2e.py` (1/1 Playwright + real Ollama `qwen2.5:7b` + `bge-m3`) |
| **Phase 2** | Real foundation: user registration/login with Argon2id hashed passwords, roles (`employee`, `admin`), private projects with ownership checks, CSRF tokens, rate limiting, SQLite with schema migrations, saved pitch/attempt history, "delete my data", background analysis jobs with progress, repo size/file limits, encrypted private GitHub PAT storage (Fernet/AES). | `done` | **PASSED**: `test_app.py` (13/13), `tests/test_phase2_foundation.py` (5/5), `tests/test_frontend_phase1.mjs` (4/4), `tests/test_browser_phase1_e2e.py` (1/1 Playwright + real Ollama + SQLite reload persistence + delete my data) |
| **Phase 3** | Real evidence: ChromaDB repo indexing with multilingual embeddings (`bge-m3` / fallback), isolated Playwright live-app explorer (in Docker container when Docker/Colima is running, or isolated subprocess sandbox with screenshots & test account creds), deployed commit vs repo HEAD verification, 5-state fact sheet (`working`, `partial`, `planned`, `untested`, `not found`) keeping measured status separate from employee overrides, demo check rerunning approved workflows; Spring/Django/PHP/Next.js/FastAPI/Express/Flask route detection. | `done` | **PASSED**: `test_app.py` (13/13), `tests/test_phase2_foundation.py` (5/5), `tests/test_phase3_evidence.py` (4/4 incl. ChromaDB, Playwright test-account login, PNG screenshots, commit match, override separation, Spring/Django/PHP/Next.js), `tests/test_frontend_phase1.mjs` (4/4), `tests/test_browser_phase1_e2e.py` (1/1 Playwright + real Ollama). Note: Docker container explorer image (`docker/explorer/Dockerfile`) runtime test is `untested` until Colima/Docker daemon is started in Phase 7. |
| **Phase 4** | Real panel: claim extraction -> evidence matching -> 5 independent shark evaluations (Market, Code, UI/UX, Logic, Security) -> moderator selecting top doubt (max 2/section, no repeats, evidence-cited), visitor personas (`client`, `investor`, `technical lead`, `auditor`), answer evaluation + up to 1 follow-up, non-accusatory phrasing ("I couldn't find it"). | `done` | **PASSED**: `test_app.py` (13/13), `tests/test_phase2_foundation.py` (5/5), `tests/test_phase3_evidence.py` (4/4), `tests/test_phase4_panel.py` (3/3), `tests/test_frontend_phase1.mjs` (4/4), `tests/test_browser_phase1_e2e.py` (1/1 Playwright + real Ollama 5-shark panel + answer evaluation in Hindi/Devanagari). Fixed Ollama GBNF stall by using fast `format="json"` + KV-cache shared system prefix + strict Pydantic validation & retry. |
| **Phase 5** | Languages & local voice: English, Hindi, Marathi & code-switched speech preserving English technical terms; local server-side STT (no browser cloud STT by default), Indic model evaluation (license + M2 benchmark), local server-side TTS, typed input & on-screen text fallback. | `in_progress` | `untested` |
| **Phase 6** | Coaching & report: opt-in camera with explicit consent; client-side MediaPipe FaceLandmarker looking-away detection; audio-based pauses, fillers, WPM, restarts; strict policy enforcement (no emotion detection, no stutter scoring, zero audio/video storage, delivery notes strictly private to employee). Rich report: weak answers, better phrasing, explainable readiness score, security summary card, roadmap, progress across attempts, retry weak sections. | `pending` | `untested` |
| **Phase 7** | Ship: 5-shark pitch room layout (avatars top, live app / screenshot view centre, camera corner, transcript below), responsive & accessible (WCAG AA), single-command Docker Compose, HTTPS setup (Caddy/self-signed TLS), safe structured logging (zero secrets/pitch text), backup/restore scripts, Admin Guide, User Guide, Android APK support via Appium. | `pending` | `untested` |

## Human Input / Hardware Notes
- **Ollama**: Installing via Homebrew locally; will pull `qwen2.5:7b` and `bge-m3`.
- **Docker / Colima**: Installed via Homebrew but stopped; will start Colima for isolated Playwright container and Docker Compose verification in Phases 3 & 7 (if Colima cannot start in this sandbox, will mark Docker runtime tests `untested` and note why).
- **Android APK / Appium (Phase 7)**: Requires an Android SDK/emulator or physical Android device; will check availability and mark live device execution `untested` if no device/emulator is attached.
- **Camera / Microphone Hardware**: Automated browser tests use synthetic audio/video streams (`--use-fake-device-for-media-stream`); real webcam/mic testing on physical hardware will remain for human verification.
