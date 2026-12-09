# Multi-stage container image for BuildMetric (M10f-2): hosted stores + sign-in required.
# Default keeps OCR out of the image; pass `--build-arg INSTALL_OCR=1` to include Tesseract OCR.

FROM python:3.12-slim-bookworm AS builder

COPY --from=ghcr.io/astral-sh/uv:0.11.16 /uv /usr/local/bin/uv

WORKDIR /build

ENV UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1 \
    UV_PROJECT_ENVIRONMENT=/app/.venv

COPY pyproject.toml uv.lock README.md LICENSE LICENSING.md THIRD_PARTY_LICENSES.md ./
COPY src ./src

# Regenerate THIRD_PARTY_LICENSES.md from the Linux wheels installed for this image and verify
# it against uv.lock, then reinstall non-editable so .venv needs no editable source mount.
RUN uv sync --frozen --no-dev --extra hosted \
    && /app/.venv/bin/python -m buildmetric.licences --write \
    && /app/.venv/bin/python -m buildmetric.licences --check \
    && uv sync --frozen --no-dev --extra hosted --no-editable


FROM python:3.12-slim-bookworm

ARG INSTALL_OCR=0
RUN if [ "$INSTALL_OCR" = "1" ]; then \
      apt-get update \
      && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-eng \
      && rm -rf /var/lib/apt/lists/*; \
    fi

RUN useradd --system --uid 10001 --create-home --home-dir /home/buildmetric --shell /usr/sbin/nologin buildmetric

WORKDIR /app
COPY --from=builder /app/.venv /app/.venv
COPY --from=builder /build/LICENSE /build/LICENSING.md /build/THIRD_PARTY_LICENSES.md /app/

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    HOME=/tmp \
    TMPDIR=/tmp \
    BUILDMETRIC_STORE=hosted \
    BUILDMETRIC_AUTH=required \
    BUILDMETRIC_MAX_UPLOAD_MB=90 \
    BUILDMETRIC_AI=off

USER 10001:10001
EXPOSE 8765

# /healthz checks only the web process so Neon free compute stays asleep after 5 idle minutes.
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
  CMD ["python", "-c", "import os, urllib.request; p = os.environ.get('PORT', '8765'); urllib.request.urlopen(f'http://127.0.0.1:{p}/healthz', timeout=4)"]

CMD ["buildmetric", "serve", "--data", "/tmp/buildmetric-data", "--store", "hosted", "--auth", "--host", "0.0.0.0", "--no-browser"]
