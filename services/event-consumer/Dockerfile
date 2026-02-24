FROM python:3.12-slim

# Install build dependencies for psycopg2-binary.
RUN apt-get update && \
    apt-get install -y --no-install-recommends libpq-dev && \
    rm -rf /var/lib/apt/lists/*

# Create non-root user.
RUN groupadd -r appgroup && useradd -r -g appgroup -d /app -s /sbin/nologin appuser

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY src/ ./src/

RUN chown -R appuser:appgroup /app

USER appuser

ENV PYTHONUNBUFFERED=1

CMD ["python", "-m", "src.consumer"]
