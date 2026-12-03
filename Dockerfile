FROM python:3.12-slim AS dependencies

WORKDIR /app

ENV UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never

RUN pip install --no-cache-dir uv==0.11.17
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked --no-dev --no-install-project

FROM python:3.12-slim

WORKDIR /app
ENV PATH="/app/.venv/bin:$PATH"

COPY --from=dependencies /app/.venv /app/.venv
COPY alembic.ini ./
COPY src ./src
COPY scripts ./scripts

EXPOSE 8000

CMD ["uvicorn", "src.app.application:app", "--host", "0.0.0.0", "--port", "8000"]
