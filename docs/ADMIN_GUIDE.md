# AI Pitch Panel — Administrator Guide

## 1. Architecture Overview
- **Web / API Server**: FastAPI + Uvicorn (`app.py`) serving static assets and local MediaPipe bundles (`/vendor/mediapipe/`).
- **Persistence**: SQLite (`data/pitch_panel.db`) in WAL mode with transactional migrations (`pitch_panel/db.py`), plus persistent ChromaDB vector index (`data/chroma/`) and owner-scoped screenshots (`data/screenshots/`).
- **AI & Voice (100% Local)**:
  - Chat LLM: Ollama (`qwen2.5:3b` for 16 GB hosts, `qwen2.5:7b` for 24–32 GB hosts).
  - Embeddings: Ollama `bge-m3` (100+ languages including English, Hindi, Marathi).
  - STT: `faster-whisper` (`small` int8 CPU default; configurable via `WHISPER_MODEL`).
  - TTS: `piper-tts` local ONNX (`en_US-libritts_r-medium` [CC-BY-4.0], `mr_IN-google-medium` [CC-BY-SA-4.0]).

## 2. Environment Configuration
Copy `.env.example` to `.env` and configure:
- `ALLOWED_HOSTS` (required): Comma-separated hostnames without port (e.g., `staging.company.internal,demo.company.internal`). Cloud metadata IPs/hostnames are always blocked even if added here.
- `ENCRYPTION_KEY`: Generate once with:
  ```bash
  python3 -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
  ```
  Used to Fernet-encrypt user GitHub PATs and project test-account credentials in SQLite. Store securely in your secrets manager; do NOT commit to git.
- `SECURE_COOKIES=1`: Always enable behind HTTPS (default in `docker-compose.yml`).
- `MAX_REPO_CLONE_MB=50`, `MAX_REPO_FILES=400`, `MAX_AUDIO_MB=15`, `MAX_APK_MB=100`: Resource caps.

## 3. HTTPS Deployment
### Option A: Docker Compose + Caddy (Recommended)
1. For internal LAN / localhost: leave `tls internal` in `Caddyfile` and run `docker compose up -d --build`.
2. For public DNS with Let's Encrypt: set `SITE_ADDRESS=pitch.company.com` in `.env`, remove `tls internal` from `Caddyfile`, expose ports 80/443, and run `docker compose up -d --build`.

### Option B: Standalone Uvicorn TLS
```bash
./scripts/generate_local_tls.sh certs pitch.internal
SECURE_COOKIES=1 ALLOWED_HOSTS=staging.internal \
  uvicorn app:app --host 0.0.0.0 --port 8443 \
  --ssl-keyfile certs/server.key --ssl-certfile certs/server.crt
```

## 4. Isolated Playwright Container Explorer
By default (`EXPLORER_MODE=auto`), the live-app explorer runs inside an isolated Docker container when the image is built and the Docker daemon is reachable, falling back to an environment-stripped subprocess with strict Playwright network route interception:
```bash
docker build -f docker/explorer/Dockerfile -t ai-pitch-panel-explorer:latest .
export EXPLORER_MODE=docker
```
Container runs with `--cap-drop=ALL --security-opt=no-new-privileges --memory=512m --pids-limit=128 --read-only`.

## 5. Roles & Access Control
- The **first user** registered on a fresh database receives the `admin` role.
- All subsequent self-registrations receive the `employee` role (role cannot be supplied during signup).
- Projects, screenshots, transcripts, and reports are **private to the project owner**.
- Delivery coaching notes (pauses, fillers, speaking pace, restarts, looking away) are computed client-side only and are **never stored or visible to admins**.
- Admins manage user roles via the Admin panel or `PATCH /api/admin/users/{id}/role`; the last remaining admin cannot be demoted.

## 6. Safe Logging
Structured JSON logs (`pitch_panel/logging_config.py`) record ONLY timestamp, level, request ID, HTTP method, path (query string stripped), HTTP status, and duration. Request bodies, pitch text, answers, passwords, cookies, CSRF tokens, and PATs are never logged.

## 7. Backups & Restore
Online-safe backup (safe while the server is running in SQLite WAL mode):
```bash
./scripts/backup.sh
# Creates mode-0600 backups/pitch-panel-backup-<UTC>.tar.gz
```
Restore (stop the app server first):
```bash
./scripts/restore.sh backups/pitch-panel-backup-<UTC>.tar.gz
```
Back up `ENCRYPTION_KEY` (or `data/.secret_key`) separately in your secrets manager so encrypted tokens remain decryptable after restore.

## 8. Voice Model Licensing Notes
See `docs/VOICE_EVALUATION.md`:
- `faster-whisper` (MIT), `piper-tts` engine (MIT), `en_US-libritts_r-medium` (CC-BY-4.0), and `mr_IN-google-medium` (CC-BY-SA-4.0) are enabled by default.
- `hi_IN-pratham-medium` / `hi_IN-priyamvada-medium` are **CC-BY-NC-SA 4.0 (Non-Commercial)** and disabled by default; set `ALLOW_NONCOMMERCIAL_VOICES=1` ONLY for non-commercial internal evaluations.
- `ai4bharat/indic-conformer-600m-multilingual` (MIT) is gated on Hugging Face and requires accepting terms + setting `HF_TOKEN`.

## 9. Android APK Exploration via Appium
1. Static APK inspection (package, activities, sensitive permissions — no execution) works out of the box.
2. For live emulator checks, run Appium 2 with the `uiautomator2` driver and an isolated Android AVD on localhost:
   ```bash
   npm install -g appium
   appium driver install uiautomator2
   appium --address 127.0.0.1 --port 4723
   ```
   Set `APPIUM_URL=http://127.0.0.1:4723`. Check readiness via `GET /api/android/status`.
