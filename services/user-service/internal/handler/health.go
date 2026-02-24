package handler

import (
	"context"
	"database/sql"
	"net/http"
	"time"

	"github.com/redis/go-redis/v9"
)

// HealthHandler handles health check endpoints.
type HealthHandler struct {
	DB    *sql.DB
	Redis *redis.Client
}

// NewHealthHandler creates a new HealthHandler.
func NewHealthHandler(db *sql.DB, redisClient *redis.Client) *HealthHandler {
	return &HealthHandler{
		DB:    db,
		Redis: redisClient,
	}
}

// Health handles GET /internal/health and GET /v1/auth/health.
func (h *HealthHandler) Health(w http.ResponseWriter, r *http.Request) {
	ctx, cancel := context.WithTimeout(r.Context(), 5*time.Second)
	defer cancel()

	checks := map[string]string{}
	overall := "healthy"

	// Check MySQL
	if err := h.DB.PingContext(ctx); err != nil {
		checks["mysql"] = "unhealthy: " + err.Error()
		overall = "unhealthy"
	} else {
		checks["mysql"] = "healthy"
	}

	// Check Redis
	if err := h.Redis.Ping(ctx).Err(); err != nil {
		checks["redis"] = "unhealthy: " + err.Error()
		overall = "unhealthy"
	} else {
		checks["redis"] = "healthy"
	}

	result := map[string]interface{}{
		"status": overall,
		"checks": checks,
	}

	status := http.StatusOK
	if overall != "healthy" {
		status = http.StatusServiceUnavailable
	}

	WriteJSON(w, r, status, result)
}

// Metrics handles GET /internal/metrics (placeholder).
func (h *HealthHandler) Metrics(w http.ResponseWriter, r *http.Request) {
	WriteJSON(w, r, http.StatusOK, map[string]string{
		"status": "placeholder",
	})
}
