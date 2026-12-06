FROM python:3.11-slim

WORKDIR /app

COPY pyproject.toml ./
RUN pip install --no-cache-dir fastapi "uvicorn[standard]" httpx openai pydantic-settings python-dotenv pyyaml

COPY app ./app
COPY knowledge ./knowledge

ENV DATA_DIR=/data/coach_data \
    KNOWLEDGE_DIR=/app/knowledge \
    PYTHONUNBUFFERED=1

EXPOSE 8090

CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8090"]
