package handler

import (
	"encoding/json"
	"net/http"
	"time"

	"github.com/redis/go-redis/v9"
)

// HealthHandler handles health check endpoints.
type HealthHandler struct {
	client *redis.Client
}

// NewHealthHandler creates a new HealthHandler.
func NewHealthHandler(client *redis.Client) *HealthHandler {
	return &HealthHandler{client: client}
}

// healthResponse is the JSON body returned by health checks.
type healthResponse struct {
	Status    string `json:"status"`
	Timestamp string `json:"timestamp"`
	Redis     string `json:"redis"`
}

// Handle responds to GET health check requests.
func (h *HealthHandler) Handle(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodGet {
		http.Error(w, `{"error":"method not allowed"}`, http.StatusMethodNotAllowed)
		return
	}

	resp := healthResponse{
		Status:    "healthy",
		Timestamp: time.Now().UTC().Format(time.RFC3339),
		Redis:     "connected",
	}

	ctx := r.Context()
	if err := h.client.Ping(ctx).Err(); err != nil {
		resp.Status = "degraded"
		resp.Redis = "disconnected: " + err.Error()
		w.Header().Set("Content-Type", "application/json")
		w.WriteHeader(http.StatusServiceUnavailable)
		json.NewEncoder(w).Encode(resp)
		return
	}

	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(http.StatusOK)
	json.NewEncoder(w).Encode(resp)
}
