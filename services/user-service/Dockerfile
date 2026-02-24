# ---- Builder Stage ----
FROM golang:1.22-alpine AS builder

RUN apk add --no-cache git ca-certificates

WORKDIR /build

# Copy all source files
COPY . .

# Resolve dependencies (go.sum may be empty)
RUN go mod tidy

# Build static binary
RUN CGO_ENABLED=0 go build \
    -ldflags="-w -s" \
    -o /build/user-service \
    ./cmd/server

# ---- Runtime Stage ----
FROM alpine:3.19

RUN apk add --no-cache ca-certificates curl openssl \
    && addgroup -S appgroup \
    && adduser -S appuser -G appgroup

WORKDIR /app

COPY --from=builder /build/user-service .

# Create directory for JWT keys
RUN mkdir -p /app/keys && chown -R appuser:appgroup /app/keys

USER appuser

ENV MYSQL_DSN="" \
    REDIS_URL="redis://localhost:6379" \
    JWT_PRIVATE_KEY_PATH="/app/keys/jwt_private.pem" \
    JWT_PUBLIC_KEY_PATH="/app/keys/jwt_public.pem"

EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD curl -f http://localhost:8080/internal/health || exit 1

ENTRYPOINT ["./user-service"]
