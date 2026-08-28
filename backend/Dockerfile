# syntax=docker/dockerfile:1
FROM python:3.12-slim

# Node.js is required at runtime: the backend spawns `npx chrome-devtools-mcp`
# as a subprocess to talk to a Chrome browser over the DevTools protocol.
# NOTE: this does NOT bundle a browser. Browser-automation endpoints
# (/api/agent, /api/train/workflows/{id}/run, etc.) need MCP_EXTRA_ARGS set
# to attach to a Chrome reachable from this container (e.g.
# ["--browser-url","http://host.docker.internal:9222"]) — see README notes.
RUN apt-get update && apt-get install -y --no-install-recommends \
        curl ca-certificates gnupg \
    && curl -fsSL https://deb.nodesource.com/setup_20.x | bash - \
    && apt-get install -y --no-install-recommends nodejs \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

RUN useradd --create-home --shell /bin/bash appuser \
    && chown -R appuser:appuser /app
USER appuser

ENV PYTHONUNBUFFERED=1 \
    HOST=0.0.0.0 \
    PORT=8000

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD curl -f http://localhost:8000/health || exit 1

CMD ["python", "run.py"]
