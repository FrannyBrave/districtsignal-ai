# syntax=docker/dockerfile:1

FROM python:3.12-slim AS builder

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /build

COPY requirements.txt .
RUN python -m pip install --upgrade pip && \
    pip wheel --wheel-dir /wheels -r requirements.txt


FROM python:3.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DEMO_MODE=true \
    HUBSPOT_ALLOW_WRITES=false \
    CLAUDE_EXTRACTION_ENABLED=false \
    DATABASE_PATH=/app/runtime/districtsignal.db

WORKDIR /app

RUN groupadd --system districtsignal && \
    useradd --system --gid districtsignal --create-home districtsignal

COPY --from=builder /wheels /wheels
RUN python -m pip install --no-cache-dir --no-index --find-links=/wheels /wheels/* && \
    rm -rf /wheels

COPY --chown=districtsignal:districtsignal pyproject.toml ./
COPY --chown=districtsignal:districtsignal app ./app
COPY --chown=districtsignal:districtsignal ui ./ui
COPY --chown=districtsignal:districtsignal data ./data
COPY --chown=districtsignal:districtsignal scripts ./scripts
COPY --chown=districtsignal:districtsignal .streamlit ./.streamlit

RUN mkdir -p /app/runtime && chown -R districtsignal:districtsignal /app/runtime

USER districtsignal

EXPOSE 8010

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8010/health', timeout=3)" || exit 1

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8010"]
