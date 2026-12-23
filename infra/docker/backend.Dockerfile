# One image for the API, the worker and migrations (modular monolith).
FROM python:3.12-slim AS base

COPY --from=ghcr.io/astral-sh/uv:0.14.0 /uv /uvx /bin/

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    UV_PYTHON_DOWNLOADS=never \
    PYTHONUNBUFFERED=1 \
    PATH=/opt/venv/bin:$PATH

WORKDIR /app

# Dependencies first, for layer caching.
COPY backend/pyproject.toml backend/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

COPY backend/ ./
RUN uv sync --frozen --no-dev
COPY data/corpus.yaml /app/data/corpus.yaml
ENV SYNAPSE_CORPUS_FILE=/app/data/corpus.yaml

# Code stays owned by root and read-only for the runtime user.
RUN useradd --system --uid 10001 --no-create-home --shell /usr/sbin/nologin synapse
USER 10001

EXPOSE 8000
CMD ["uvicorn", "synapse.api.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]
