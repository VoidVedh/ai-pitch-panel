# Changelog

All notable changes to **AI Pitch Panel** are documented in this file.

## [1.1.0] — 2026-12-30

### Added
- **One-Click TaskFlow Demo Sandbox (`POST /api/projects/demo` + `/demo-app`)**: Built-in self-contained sandbox app and multi-file repo snapshot so new users can experience static route detection, ChromaDB indexing, authenticated Playwright demo checks, interactive sandbox preview, 5-shark pitching, and readiness reporting in one click without running a second server.
- **"Point to File" Read-Only Static Recheck (`POST /api/projects/{pid}/feature/recheck-file`)**: Native accessible `<dialog>` with repository path autocomplete letting employees attach static file/line pointers to fact-sheet items without modifying `measured_status` or executing code.
- **Downloadable Coaching Reports (`GET /api/projects/{pid}/report/export`) & Accessible Copy Outline**: Export shareable Markdown (`.md`) or JSON reports (strictly excluding private client-side delivery metrics and secret values), plus one-click accessible Pitch Outline copying.
- **Pitch Room UX Upgrades**: Interactive 5-section stepper pills synced with section guides and a live `X / 2` doubt meter, plus a stage switcher toggling between captured Playwright screenshots and a sandboxed live preview.
- **Enhanced Health Telemetry (`GET /api/health`)**: Reports database health, local voice engine status (`audio_stored: false`), local MediaPipe asset availability, and optional `?deep=1` Ollama reachability.

## [1.0.0] — 2026-12-30

### Added
- **Multi-Framework Prefix-Aware Route Detection**: Static AST/parser route discovery for FastAPI, Flask Blueprints, Express, Django (`include()`), Spring Boot, PHP/Laravel (`Route::prefix()->group()`), and Next.js App/Pages routers. Unresolved router prefixes remain `untested`.
- **Hardened Security Foundation**: Argon2id authentication, `admin`/`employee` RBAC, private project isolation, constant-time CSRF protection, sliding-window rate limits, Fernet-encrypted GitHub PAT & test-account storage, SQLite WAL with transactional migrations, background analysis jobs with progress, repo size caps, and "Delete my data".
- **SSRF & Secret Hygiene**: Single-resolution IP-pinned HTTP client preventing DNS rebinding, IPv4-mapped/6to4/Teredo IPv6 unwrapping, unconditional cloud metadata blocking, explicit user approval before GET probing, and `detect-secrets` + `gitleaks` redaction.
- **Evidence Engine**: Persistent ChromaDB indexing with `bge-m3` multilingual embeddings, isolated Playwright live-app explorer (Docker container + hardened subprocess) with test-account login and PNG screenshots, deployed commit vs repo HEAD verification, and 5-state fact sheets keeping `measured_status` separate from employee overrides.
- **Five-Shark Panel**: Claim extraction and evidence matching, five independent shark evaluations (`Market`, `Code`, `UI/UX`, `Logic`, `Security`) with Ollama KV-cache prefix reuse, visitor-aware moderator (`client`, `investor`, `technical lead`, `auditor`), duplicate suppression, non-accusatory coaching guardrails, answer grading, and max-1 follow-up.
- **Local Multilingual Voice**: English, Hindi (हिन्दी), Marathi (मराठी), and mixed speech preserving English technical terms; local server-side Faster-Whisper STT and Piper ONNX TTS with zero stored audio and typed/on-screen text fallbacks.
- **Ethical Coaching & Report**: Opt-in local MediaPipe FaceLandmarker looking-away monitor (`outputFaceBlendshapes: false`, zero emotion detection), audio RMS silence tracking, multilingual filler & restart detection (stuttering never scored), explainable 0–100 readiness score, weak answers + better phrasing, security summary card, roadmap, attempt progress tracking, and retry weak sections.
- **Production Shipping**: Responsive, WCAG AA accessible five-shark pitch room UI, privacy-safe JSON access logging, one-command Docker Compose with Caddy HTTPS, online SQLite/Chroma backup & restore scripts, Android APK static analyzer + Appium W3C client, and Admin/User guides.
