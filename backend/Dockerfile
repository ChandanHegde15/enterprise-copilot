# API image for Render (built by Render from the repository; FINAL_PLAN.md §5b step 3).
# Build context: backend/

# ---------------------------------------------------------------- 1. dependencies
FROM python:3.12-slim AS deps
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1 PYTHONDONTWRITEBYTECODE=1
RUN python -m venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH
WORKDIR /build
# Only pyproject.toml first, so code changes reuse this layer. The empty package lets pip
# resolve the project; the app itself runs from /srv/app, not from site-packages.
COPY pyproject.toml ./
RUN mkdir app && touch app/__init__.py \
    && pip install . \
    && pip uninstall -y enterprise-copilot-backend

# ---------------------------------------------------------------- 2. search models
FROM deps AS models
COPY app ./app
# Dense + sparse models only: the reranker is off on the 512 MB server.
RUN MODEL_CACHE_DIR=/models python -m app.download_models

# ---------------------------------------------------------------- 3. runtime
FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PATH=/opt/venv/bin:$PATH \
    ENV=production \
    MODEL_CACHE_DIR=/models \
    HF_HUB_OFFLINE=1 \
    MALLOC_ARENA_MAX=2 \
    PORT=8000
RUN useradd --create-home --uid 10001 app
WORKDIR /srv
COPY --from=deps /opt/venv /opt/venv
COPY --from=models --chown=app:app /models /models
COPY alembic.ini ./
COPY app ./app
USER app
EXPOSE 8000
# MALLOC_ARENA_MAX=2: fewer glibc memory arenas for the embedding threads (lower RSS on 512 MB).
# Migrations first (a failure stops the deploy), then one worker: the server has 512 MB.
# --proxy-headers: Render's proxy terminates HTTPS, so the request scheme and client IP
# come from X-Forwarded-* headers.
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn app.main:create_app --factory --host 0.0.0.0 --port \"$PORT\" --workers 1 --proxy-headers --forwarded-allow-ips '*' --no-server-header"]
