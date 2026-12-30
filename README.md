<div align="center">
  <img src="docs/assets/logo.svg" alt="AI Pitch Panel" width="760" />

  <p>
    <a href="https://github.com/VoidVedh/ai-pitch-panel/actions/workflows/ci.yml"><img src="https://github.com/VoidVedh/ai-pitch-panel/actions/workflows/ci.yml/badge.svg" alt="CI" /></a>
    <img src="https://img.shields.io/badge/Python-3.12%2B-3776AB?logo=python&logoColor=white" alt="Python 3.12+" />
    <img src="https://img.shields.io/badge/FastAPI-0.170%2B-009688?logo=fastapi&logoColor=white" alt="FastAPI" />
    <img src="https://img.shields.io/badge/Local%20AI-Ollama%20%2B%20ChromaDB-ffb627" alt="Local AI: Ollama + ChromaDB" />
    <img src="https://img.shields.io/badge/Languages-EN%20%7C%20%E0%A4%B9%E0%A4%BF%E0%A4%A8%E0%A5%8D%E0%A4%A6%E0%A5%80%20%7C%20%E0%A4%AE%E0%A4%B0%E0%A4%BE%E0%A4%A0%E0%A5%80-1b3d4b" alt="Languages: English, Hindi, Marathi" />
    <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-5be09d" alt="License: MIT" /></a>
  </p>

  <p><strong>A self-hosted, evidence-grounded rehearsal coach that prepares engineering teams for external demos — powered by five independent local AI sharks, live Playwright inspection, ChromaDB semantic retrieval, and local multilingual voice.</strong></p>

  <p>
    <a href="#quickstart-docker-compose-recommended">Quickstart</a> ·
    <a href="#screenshots">Screenshots</a> ·
    <a href="#architecture">Architecture</a> ·
    <a href="docs/USER_GUIDE.md">User Guide</a> ·
    <a href="docs/ADMIN_GUIDE.md">Admin Guide</a> ·
    <a href="SECURITY.md">Security</a>
  </p>
</div>

---

## Why AI Pitch Panel?

Employees often walk into external client, investor, technical lead, or auditor demos with slides that drift from what the codebase and live deployment actually do. **AI Pitch Panel** is a **rehearsal coach — never a lie detector**:

1. **Grounds every claim in real evidence** — statically analyzes the repository (never executing submitted code), indexes it into **ChromaDB** with multilingual `bge-m3` embeddings, explores only user-approved live routes in an isolated **Playwright** browser with screenshots, and compares the deployed commit SHA against the repository `HEAD`.
2. **Five independent AI sharks + Moderator** — **Market**, **Code**, **UI/UX**, **Logic**, and **Security** each judge claims independently; a moderator picks the single highest-impact doubt for the chosen visitor persona (`client`, `investor`, `technical lead`, `auditor`), capped at 2 per section with zero repeats and polite *"I couldn't find it yet"* framing.
3. **100% local multilingual voice & ethical coaching** — supports **English**, **Hindi (हिन्दी)**, **Marathi (मराठी)**, and **mixed** code-switched speech while preserving English technical terms. Local **Faster-Whisper** STT, **Piper ONNX** TTS, and **MediaPipe FaceLandmarker** gaze coaching keep every byte on your host — **zero cloud APIs, zero stored audio/video, zero emotion detection, and zero stutter scoring**.

---

## Screenshots

<details open>
<summary><strong>Five-Shark Pitch Room</strong> — SVG shark panel on top, live captured app view in centre, opt-in private camera in corner, active Q&amp;A &amp; transcript below</summary>
<br/>
<img src="docs/assets/pitch-room.png" alt="Five-Shark Pitch Room" width="100%" />
</details>

<details>
<summary><strong>Evidence Fact Sheet &amp; Route Approval</strong> — prefix-aware routes, side-effect caution badges, deployed commit match, ChromaDB index stats, and Playwright screenshots</summary>
<br/>
<img src="docs/assets/fact-sheet.png" alt="Fact Sheet and Route Approval" width="100%" />
</details>

<details>
<summary><strong>Explainable Coaching Report</strong> — 0–100 readiness score with reasons, weak answers + better phrasing, security summary card, roadmap, private delivery notes, and attempt progress</summary>
<br/>
<img src="docs/assets/coaching-report.png" alt="Coaching Report Dashboard" width="100%" />
</details>

---

## Architecture

```mermaid
flowchart TB
    subgraph Browser["Browser (Private Client-Side)"]
        UI["Five-Shark Pitch Room<br/>WCAG AA · Responsive · Strict CSP"]
        MP["Local MediaPipe FaceLandmarker<br/>(Looking-Away Only · No Blendshapes)"]
        AUD["Web Audio RMS Silence<br/>& MediaRecorder"]
    end

    subgraph Server["AI Pitch Panel Server (FastAPI + SQLite WAL)"]
        AUTH["Argon2id Auth · RBAC · CSRF<br/>Rate Limits · Fernet Encryption"]
        JOBS["Background Jobs + Repo Scanner<br/>(detect-secrets + gitleaks · No Exec)"]
        ROUTES["Multi-Framework Route Detector<br/>FastAPI · Flask · Express · Django<br/>Spring · PHP · Next.js"]
        PANEL["5-Shark Panel + Moderator<br/>Claim Match · Answer Judge · Follow-Up"]
        REPORT["Readiness Score · Security Card<br/>Roadmap · Attempt Progress"]
        VOICE["Local Voice (In-Memory Only)<br/>Faster-Whisper STT · Piper ONNX TTS"]
    end

    subgraph LocalInfra["Local Engines (Zero External Cloud Calls)"]
        OLLAMA["Ollama<br/>qwen2.5:3b / 7b + bge-m3"]
        CHROMA["ChromaDB<br/>Persistent Vector Index"]
        PW["Isolated Playwright Explorer<br/>(Docker / Sandbox · Screenshots · Commit Check)"]
        APPIUM["Optional Android APK Inspector<br/>& Appium W3C Client"]
    end

    UI <--> AUTH
    MP -. "Private to employee only<br/>(never uploaded)" .-> UI
    AUD -- "Ephemeral audio" --> VOICE
    AUTH --> JOBS & PANEL & REPORT
    JOBS --> ROUTES & CHROMA
    PANEL <--> CHROMA & OLLAMA
    AUTH -- "Approved routes only" --> PW & APPIUM
```

---

## Feature Highlights

| Area | Capabilities |
| :--- | :--- |
| **Route & Evidence Engine** | Prefix-aware AST/parser detection across **FastAPI**, **Flask Blueprints**, **Express**, **Django (`include()`)**, **Spring Boot**, **PHP/Laravel**, and **Next.js**. Unresolved prefixes stay `untested`. Includes a **one-click built-in TaskFlow Demo Sandbox** (`/demo-app`), **"Point to File"** read-only static rechecks on any fact-sheet item, isolated Playwright exploration with encrypted test-account login, PNG screenshots, deployed commit vs repo `HEAD` check, and 5-state fact sheets keeping `measured_status` separate from employee overrides. |
| **Five-Shark Panel** | Claim extraction -> per-claim evidence matching -> 5 separate shark evaluations (`Market`, `Code`, `UI/UX`, `Logic`, `Security`) with Ollama KV-cache prefix reuse -> visitor-weighted moderator (`client`, `investor`, `technical lead`, `auditor`), strict Pydantic validation + single retry, token budgeting & chunking, answer evaluation, and max-1 follow-up. |
| **Multilingual Local Voice** | English, Hindi (हिन्दी), Marathi (मराठी), and mixed speech preserving English technical terms. Local **Faster-Whisper** in-memory STT and license-checked **Piper ONNX** TTS (`en_US-libritts_r-medium` CC-BY-4.0, `mr_IN-google-medium` CC-BY-SA-4.0), with typed input and on-screen text fallbacks. |
| **Ethical Coaching & Report** | Opt-in local MediaPipe gaze monitor (`outputFaceBlendshapes: false`), acoustic RMS silence pauses, multilingual fillers, WPM, and deliberate restarts (**stuttering is never scored**). Explainable 0–100 readiness score, weak answers + better phrasing, security summary card, roadmap, progress across attempts, one-click retry weak sections, **accessible Copy Outline**, and **downloadable Markdown / JSON coaching reports** (excluding private browser delivery metrics). |
| **Production Security** | Never executes submitted repos or APKs; DNS-rebinding IP pinning + IPv4-mapped/metadata SSRF blocking; explicit user approval before GET probing; Argon2id + HttpOnly cookies + CSRF + rate limiting + Fernet encryption; privacy-safe JSON logs (zero secrets/pitch text); "Delete my data"; online SQLite/Chroma backup & restore. |
| **Mobile Companion** | Safe static Android `.apk` analyzer (package, activities, sensitive permissions without host execution) and read-only W3C WebDriver **Appium** explorer skipping destructive controls. |

---

## Quickstart: Docker Compose (Recommended)

Requires Docker and Docker Compose v2. One command launches Ollama, auto-pulls models, starts the FastAPI app with SQLite migrations, and serves HTTPS via Caddy:

```bash
git clone https://github.com/VoidVedh/ai-pitch-panel.git
cd ai-pitch-panel
cp .env.example .env
# Edit .env to configure ALLOWED_HOSTS (and ENCRYPTION_KEY for production)
docker compose up -d --build
```

Open **https://localhost:8443** (accept Caddy's local internal TLS cert on localhost, or configure `SITE_ADDRESS=pitch.yourcompany.com` in `.env` for automatic Let's Encrypt HTTPS).

---

## Quickstart: Local Development (macOS / Linux)

Requires **Python 3.12+**, **git**, **Node.js** (to fetch local MediaPipe WASM assets), and **Ollama**.

```bash
git clone https://github.com/VoidVedh/ai-pitch-panel.git
cd ai-pitch-panel

# 1. Install Python dependencies, Playwright Chromium, and local MediaPipe assets
make setup

# 2. Start Ollama and pull local models that fit your RAM
#    16 GB RAM: qwen2.5:3b (~1.9 GB) + bge-m3 (~1.2 GB)
#    24+ GB RAM: qwen2.5:7b (~4.7 GB) + bge-m3 (~1.2 GB)
ollama serve &
ollama pull qwen2.5:3b
ollama pull bge-m3

# 3. Start the web server (allowlist ONLY hosts you have permission to test)
make dev
```

Want to try it immediately with zero setup? Sign in and click **Load Demo Project (TaskFlow)** right on the intake page to launch the built-in `/demo-app` sandbox (working tasks API, authenticated profile, failing `500` reports endpoint, side-effect `GET /logout` caution, and matched commit SHA) — or launch the standalone sample app in a second terminal:

```bash
make sample   # Runs sample_app/main.py on http://127.0.0.1:8001
```

For local HTTPS without Docker:

```bash
make tls
SECURE_COOKIES=1 ALLOWED_HOSTS=localhost,127.0.0.1 MODEL=qwen2.5:3b \
  .venv/bin/uvicorn app:app --host 127.0.0.1 --port 8443 \
  --ssl-keyfile certs/server.key --ssl-certfile certs/server.crt
```

---

## Project Structure

```text
ai-pitch-panel/
├── app.py                        # FastAPI entrypoint, security headers, API routes
├── pitch_panel/
│   ├── auth.py                   # Argon2id, RBAC, sessions, CSRF, rate limiter, Fernet encryption
│   ├── db.py                     # SQLite WAL persistence & transactional migrations
│   ├── security.py               # detect-secrets + gitleaks redaction & DNS-pinned SSRF protection
│   ├── routes_detector.py        # Multi-framework prefix-aware static route detector
│   ├── repo.py                   # Non-executing git clone + size caps
│   ├── indexer.py                # Persistent ChromaDB multilingual code indexer
│   ├── explorer.py               # Isolated Playwright orchestrator, screenshots & commit check
│   ├── explorer_worker.py        # Hardened browser worker (Docker container or sandboxed subprocess)
│   ├── panel.py                  # Claim-evidence match, 5 independent sharks, moderator, follow-up
│   ├── retrieval.py              # Cross-lingual semantic + English technical term retrieval
│   ├── llm.py                    # Ollama structured JSON client + strict Pydantic validation & retry
│   ├── budget.py                 # Token budgeting & sentence/code chunking
│   ├── voice.py                  # Local Faster-Whisper STT & Piper ONNX TTS (in-memory only)
│   ├── report.py                 # Explainable readiness score, security summary, roadmap, progress
│   ├── android_explorer.py       # Static APK inspector & read-only Appium W3C client
│   └── logging_config.py         # Privacy-safe structured JSON access logging
├── static/
│   ├── index.html                # Responsive, WCAG AA five-shark pitch room UI
│   └── js/                       # app.js, audio_metrics.js, coaching.js (MediaPipe + stutter-free)
├── sample_app/main.py            # Realistic sample FastAPI app for local testing & demos
├── scripts/                      # fetch_assets.py, backup.{py,sh}, restore.sh, generate_local_tls.sh
├── docker/explorer/Dockerfile    # Unprivileged isolated Playwright container image
├── Dockerfile & docker-compose.yml & Caddyfile
├── docs/                         # USER_GUIDE.md, ADMIN_GUIDE.md, VOICE_EVALUATION.md, assets/
└── tests/                        # Unit, JS, integration, and real-Ollama Playwright E2E suites
```

---

## Running Tests

```bash
# Fast unit, security, DB, ChromaDB, Playwright explorer, voice, report, backup & JS tests
make test

# End-to-end Playwright browser tests against real local Ollama (EN, HI, MR)
make test-e2e
```

---

## Documentation & Policies

- **[User Guide](docs/USER_GUIDE.md)** — Walkthrough for employees rehearsing in English, Hindi, Marathi, or mixed speech.
- **[Admin Guide](docs/ADMIN_GUIDE.md)** — Production deployment, HTTPS, backups/restore, isolated Docker explorer, and Appium setup.
- **[Voice & Indic Model Evaluation](docs/VOICE_EVALUATION.md)** — Hardware fit and license audit for STT and TTS models.
- **[Security Policy](SECURITY.md)** — Threat model, built-in controls, and vulnerability disclosure.
- **[Contributing Guide](CONTRIBUTING.md)** · **[Changelog](CHANGELOG.md)** · **[Engineering Status](STATUS.md)** · **[MIT License](LICENSE)**
