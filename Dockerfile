FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8080

WORKDIR /app

# Install system dependencies for async DB drivers and health checks
RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml README.md ./
COPY family_trip_planner ./family_trip_planner
COPY evals ./evals

RUN pip install --no-cache-dir ".[gcp]"

# Run as non-root user for container security best practices
RUN useradd --create-home --shell /bin/bash agentuser && \
    mkdir -p /app/data && \
    chown -R agentuser:agentuser /app
USER agentuser

EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD curl -f http://localhost:${PORT}/list-apps || exit 1

CMD ["sh", "-c", "adk api_server --host 0.0.0.0 --port ${PORT} ."]
