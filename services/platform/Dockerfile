FROM python:3.12.12-slim
WORKDIR /app
COPY --from=ghcr.io/astral-sh/uv:0.9.13 /uv /usr/local/bin/uv
COPY pyproject.toml uv.lock ./
COPY services/platform/src ./services/platform/src
COPY deploy/pilot-profile.json ./deploy/pilot-profile.json
COPY deploy/model-catalog.json ./deploy/model-catalog.json
RUN uv sync --frozen --no-dev
ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1
RUN useradd --uid 10001 --create-home app
USER app
CMD ["uvicorn", "sdlc_platform.api:app", "--host", "0.0.0.0", "--port", "8000"]

LABEL org.sdlc.build="true"
