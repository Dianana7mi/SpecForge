# syntax=docker/dockerfile:1
FROM python:3.12-slim-bookworm AS base
COPY --from=ghcr.io/astral-sh/uv:0.11.29 /uv /usr/local/bin/uv
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 UV_LINK_MODE=copy UV_HTTP_TIMEOUT=120 PATH="/app/.venv/bin:$PATH"
WORKDIR /app
RUN useradd --uid 10001 --create-home specforge && mkdir -p /var/lib/specforge/workspaces && chown -R specforge /var/lib/specforge
COPY pyproject.toml uv.lock ./
RUN apt-get update && apt-get install -y --no-install-recommends libglib2.0-0 libgl1 libgomp1 && rm -rf /var/lib/apt/lists/*
ARG UV_CONCURRENT_DOWNLOADS=4
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked --extra rag --no-install-project
COPY app app
COPY alembic.ini ./
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked --extra rag

FROM base AS test
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked --extra rag --extra dev
COPY tests tests
USER specforge
CMD ["pytest", "-q", "-p", "no:cacheprovider", "--run-integration"]

FROM base AS runtime
USER specforge
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]

