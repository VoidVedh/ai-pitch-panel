#!/usr/bin/env bash
set -euo pipefail
OUT_DIR="${1:-certs}"
HOST="${2:-localhost}"
mkdir -p "$OUT_DIR"
openssl req -x509 -newkey rsa:2048 -nodes \
  -keyout "${OUT_DIR}/server.key" \
  -out "${OUT_DIR}/server.crt" \
  -days 365 \
  -subj "/CN=${HOST}" \
  -addext "subjectAltName=DNS:${HOST},IP:127.0.0.1"
chmod 600 "${OUT_DIR}/server.key"
echo "Generated local TLS cert & key in ${OUT_DIR}/ (valid 365 days for ${HOST} & 127.0.0.1)."
echo "Run HTTPS locally with:"
echo "  SECURE_COOKIES=1 uvicorn app:app --host 127.0.0.1 --port 8443 --ssl-keyfile ${OUT_DIR}/server.key --ssl-certfile ${OUT_DIR}/server.crt"
