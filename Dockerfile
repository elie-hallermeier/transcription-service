FROM python:3.12.16-slim-trixie AS build
COPY --from=ghcr.io/astral-sh/uv:0.14.0 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked --no-dev --no-install-project
COPY src ./src
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked --no-dev --no-editable

FROM build AS test
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked
COPY alembic.ini ./
COPY migrations ./migrations
COPY tests ./tests
COPY evaluation ./evaluation
ENV PATH="/app/.venv/bin:$PATH"
CMD ["pytest"]

FROM python:3.12.16-slim-trixie AS runtime
ENV PYTHONUNBUFFERED=1 PATH="/app/.venv/bin:$PATH" HF_HOME=/data/models
# onnxruntime, which runs the voice detection, sends usage telemetry to Microsoft unless told not to.
ENV ORT_DISABLE_TELEMETRY=1
RUN useradd --system --uid 10001 app \
    && mkdir -p /data/media /data/models \
    && chown app /data/media /data/models
WORKDIR /app
COPY --from=build /app/.venv /app/.venv
COPY alembic.ini ./
COPY migrations ./migrations
USER app
EXPOSE 8000
CMD ["uvicorn", "transcription_service.api:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]
