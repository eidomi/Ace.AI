# ============================================================
# Stage 1: Builder
# Install dependencies into a virtualenv for clean COPY later.
# ============================================================
FROM python:3.12-slim AS builder

WORKDIR /build

# System deps for compilation (mysqlclient, grpcio, etc.)
RUN apt-get update && \
    apt-get install -y --no-install-recommends gcc libpq-dev default-libmysqlclient-dev pkg-config && \
    rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN python -m venv /opt/venv && \
    /opt/venv/bin/pip install --no-cache-dir --upgrade pip setuptools wheel && \
    /opt/venv/bin/pip install --no-cache-dir -r requirements.txt

# ============================================================
# Stage 2: Runtime
# Minimal image with only runtime deps. Non-root user.
# ============================================================
FROM python:3.12-slim AS runtime

# Runtime-only system libraries
RUN apt-get update && \
    apt-get install -y --no-install-recommends libpq5 curl default-mysql-client && \
    rm -rf /var/lib/apt/lists/*

# Non-root user for security. UID 1000 is conventional.
RUN groupadd --gid 1000 ace && \
    useradd --uid 1000 --gid ace --shell /bin/false --create-home ace

# Copy virtualenv from builder
COPY --from=builder /opt/venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH" \
    PYTHONPATH="/app/src" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /app

# Copy application code
COPY --chown=ace:ace src/ ./src/

USER ace

# Health check -- used by both Docker and Kubernetes liveness probe.
HEALTHCHECK --interval=15s --timeout=3s --start-period=10s --retries=3 \
    CMD curl -f http://localhost:8000/internal/health || exit 1

EXPOSE 8000

# uvicorn with uvloop and httptools for performance.
# --timeout-graceful-shutdown: on SIGTERM, stop accepting new connections
# and give in-flight SSE streams this long to finish before force-kill.
CMD ["uvicorn", "ai_gateway.main:app", \
     "--host", "0.0.0.0", \
     "--port", "8000", \
     "--workers", "4", \
     "--loop", "uvloop", \
     "--http", "httptools", \
     "--timeout-graceful-shutdown", "25", \
     "--access-log", \
     "--log-level", "info"]
