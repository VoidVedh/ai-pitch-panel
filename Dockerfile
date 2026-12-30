FROM node:22-slim AS mediapipe
WORKDIR /mp
RUN npm pack @mediapipe/tasks-vision && tar -xzf *.tgz

FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright \
    MEDIAPIPE_DIR=/app/vendor_mediapipe

RUN apt-get update && apt-get install -y --no-install-recommends \
      git ca-certificates curl libgomp1 \
    && rm -rf /var/lib/apt/lists/*

# Install gitleaks binary for proven secret scanning alongside detect-secrets
ARG GITLEAKS_VERSION=8.24.2
RUN ARCH=$(dpkg --print-architecture) && \
    GL_ARCH=$([ "$ARCH" = "arm64" ] && echo "arm64" || echo "x64") && \
    curl -fsSL "https://github.com/gitleaks/gitleaks/releases/download/v${GITLEAKS_VERSION}/gitleaks_${GITLEAKS_VERSION}_linux_${GL_ARCH}.tar.gz" \
    | tar -xz -C /usr/local/bin gitleaks || true

WORKDIR /app
COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt \
    && playwright install --with-deps chromium

COPY . /app
COPY --from=mediapipe /mp/package/vision_bundle.mjs /app/vendor_mediapipe/vision_bundle.mjs
COPY --from=mediapipe /mp/package/wasm /app/vendor_mediapipe/wasm
RUN python scripts/fetch_assets.py

# Create unprivileged user and persistent data directory
RUN useradd --create-home --uid 10001 appuser \
    && mkdir -p /app/data /ms-playwright \
    && chown -R appuser:appuser /app /ms-playwright

USER appuser
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
  CMD python -c "import httpx; r = httpx.get('http://127.0.0.1:8000/api/health', timeout=3); assert r.status_code == 200"

CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips=*"]
