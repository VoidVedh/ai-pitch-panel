#!/usr/bin/env bash
set -euo pipefail
if [ $# -lt 1 ]; then
  echo "Usage: $0 <path-to-backup.tar.gz>" >&2
  exit 1
fi
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PYTHON="${ROOT}/.venv/bin/python"
[ -x "$PYTHON" ] || PYTHON="python3"
exec "$PYTHON" "${ROOT}/scripts/backup.py" restore "$1" --data-dir "${DATA_DIR:-${ROOT}/data}"
