#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PYTHON="${ROOT}/.venv/bin/python"
[ -x "$PYTHON" ] || PYTHON="python3"
exec "$PYTHON" "${ROOT}/scripts/backup.py" backup --data-dir "${DATA_DIR:-${ROOT}/data}" --out-dir "${BACKUP_DIR:-${ROOT}/backups}"
