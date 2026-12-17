FROM python:3.11-slim

WORKDIR /app

COPY --from=ghcr.io/astral-sh/uv:0.13.4 /uv /usr/local/bin/uv
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project --no-cache
ENV PATH="/app/.venv/bin:$PATH" TZ=Asia/Shanghai

COPY app ./app
COPY knowledge ./knowledge

ENV DATA_DIR=/data/coach_data \
    KNOWLEDGE_DIR=/app/knowledge \
    PYTHONUNBUFFERED=1

EXPOSE 8090

CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8090"]
