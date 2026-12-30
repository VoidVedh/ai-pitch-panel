# AI Pitch Panel

AI Pitch Panel is a private, self-hosted rehearsal coach for employees preparing to pitch engineering projects to external visitors (clients, investors, technical leads, or auditors).

Employees submit a GitHub repository and an allowlisted live app URL, review an evidence-backed fact sheet and pitch outline, and rehearse in **English**, **Hindi (हिन्दी)**, **Marathi (मराठी)**, or **mixed** speech in front of **five independent AI sharks** (**Market**, **Code**, **UI/UX**, **Logic**, **Security**) moderated into concise, non-accusatory questions grounded in repository code and live-app observations.

---

## Security & Privacy Guarantees
- **Submitted code is never executed** (shallow `git clone` with symlinks and hooks disabled).
- **Allowlisted hosts only** (`ALLOWED_HOSTS`), with DNS-rebinding IP pinning, IPv4-mapped IPv6 unwrapping, and unconditional blocking of cloud metadata addresses (`169.254.169.254`, `169.254.170.2`, `100.100.100.200`, `fd00:ec2::254`, `metadata.google.internal`).
- **Explicit route approval**: live endpoints are never probed automatically; side-effectful GET paths (e.g., `/logout`, `/delete`) are flagged and require explicit opt-in.
- **Proven secret scanning**: `detect-secrets` + `gitleaks` redact secrets before storage or LLM calls without damaging normal code.
- **Local-only AI & Voice**: Ollama (`qwen2.5:3b` / `qwen2.5:7b` + `bge-m3`), ChromaDB, local Faster-Whisper STT, local Piper ONNX TTS, and local MediaPipe FaceLandmarker.
- **Ethical coaching**: No emotion detection, no stutter scoring, zero audio/video stored on server or disk, and delivery coaching notes remain strictly private on the employee's screen.

---

## Quickstart A: One-Command Docker Compose (Recommended, with HTTPS)

Requires Docker and Docker Compose v2.

```bash
cp .env.example .env
# Edit .env to set ALLOWED_HOSTS (and ENCRYPTION_KEY for production)
docker compose up -d --build
```

What starts automatically:
- `ollama` + `ollama-init` (pulls `qwen2.5:3b` and `bge-m3` automatically into a persistent volume)
- `app` (FastAPI backend + SQLite migrations + ChromaDB + Playwright + local STT/TTS)
- `caddy` (HTTPS reverse proxy with automatic TLS)

Open **https://localhost:8443** (accept the local internal TLS certificate in your browser on localhost, or set `SITE_ADDRESS=pitch.yourcompany.com` in `.env` and remove `tls internal` in `Caddyfile` for Let's Encrypt).

---

## Quickstart B: Local Installation (macOS / Linux)

Requires **Python 3.12**, **git**, **Node.js** (only to fetch local MediaPipe WASM bundle), and **Ollama**.

```bash
# 1. Create virtual environment and install dependencies
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
playwright install chromium

# 2. Fetch local MediaPipe FaceLandmarker assets (Apache 2.0, served locally)
python scripts/fetch_assets.py

# 3. Start Ollama and pull models that fit your RAM
#    16 GB RAM: qwen2.5:3b (~1.9 GB) + bge-m3 (~1.2 GB)
#    24+ GB RAM: qwen2.5:7b (~4.7 GB) + bge-m3 (~1.2 GB)
ollama serve &
ollama pull qwen2.5:3b
ollama pull bge-m3

# 4. Run the server (allowlist ONLY hosts you have permission to test)
ALLOWED_HOSTS=localhost,127.0.0.1 MODEL=qwen2.5:3b uvicorn app:app --host 127.0.0.1 --port 8000
```

For local HTTPS without Docker:
```bash
./scripts/generate_local_tls.sh certs localhost
SECURE_COOKIES=1 ALLOWED_HOSTS=localhost,127.0.0.1 MODEL=qwen2.5:3b \
  uvicorn app:app --host 127.0.0.1 --port 8443 \
  --ssl-keyfile certs/server.key --ssl-certfile certs/server.crt
```

Open **http://127.0.0.1:8000** (or **https://localhost:8443**), register the first user (assigned `admin` role automatically; subsequent users are `employee`), submit a project, approve safe routes, rehearse in English/Hindi/Marathi/Mixed, and read your saved report.

---

## Running the Sample App & Tests

Run the included sample target app (`sample_app/main.py`, featuring router prefixes, working/broken endpoints, a test-account login flow, and a side-effectful `/api/v1/logout`):
```bash
uvicorn sample_app.main:app --host 127.0.0.1 --port 8001
```

Run automated tests:
```bash
# Python unit, security, DB, ChromaDB, Playwright explorer, panel, voice, report, backup, logging & Android APK tests
python -m pytest -v -m "not e2e"

# Client-side JS unit tests (audio RMS silence detector, MediaPipe pose/looking-away, stutter-free coaching)
node --test tests/test_frontend_phase1.mjs tests/test_phase6_coaching.mjs

# End-to-end Playwright browser tests with real local Ollama
MODEL=qwen2.5:3b python -m pytest -v -m e2e
```

---

## Documentation
- **[User Guide](docs/USER_GUIDE.md)** — How employees register, submit projects, rehearse in EN/HI/MR, use local voice/camera coaching, and retry weak sections.
- **[Admin Guide](docs/ADMIN_GUIDE.md)** — Deployment, HTTPS, backups/restore, secret management, role management, isolated Playwright Docker explorer, Android Appium setup, and safe logging.
- **[Voice & Indic Model Evaluation](docs/VOICE_EVALUATION.md)** — Hardware benchmarks and license audit for Faster-Whisper, AI4Bharat IndicConformer, and Piper ONNX TTS voices.
- **[Engineering Status](STATUS.md)** — Phase completion log, verified test results, and items requiring human verification.
