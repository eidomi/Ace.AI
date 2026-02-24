package handler

import (
	"encoding/json"
	"log/slog"
	"net/http"
	"time"

	"github.com/AceBrowser/telemetry-ingestion/internal/dedup"
	"github.com/AceBrowser/telemetry-ingestion/internal/model"
	"github.com/AceBrowser/telemetry-ingestion/internal/publisher"
)

const maxBatchSize = 1000

// IngestHandler handles incoming telemetry event batches.
type IngestHandler struct {
	dedup     *dedup.Checker
	publisher *publisher.Publisher
}

// NewIngestHandler creates a new IngestHandler.
func NewIngestHandler(d *dedup.Checker, p *publisher.Publisher) *IngestHandler {
	return &IngestHandler{
		dedup:     d,
		publisher: p,
	}
}

// HandleBatch processes POST /v1/events/batch requests.
// It accepts a JSON array of BrowserEvent, deduplicates, and publishes new events to the Redis Stream.
func (h *IngestHandler) HandleBatch(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodPost {
		http.Error(w, `{"error":"method not allowed"}`, http.StatusMethodNotAllowed)
		return
	}

	var batch model.EventBatch
	if err := json.NewDecoder(r.Body).Decode(&batch); err != nil {
		slog.Warn("invalid request body", "error", err)
		w.Header().Set("Content-Type", "application/json")
		w.WriteHeader(http.StatusBadRequest)
		json.NewEncoder(w).Encode(map[string]string{"error": "invalid JSON: " + err.Error()})
		return
	}
	events := batch.Events

	if len(events) == 0 {
		w.Header().Set("Content-Type", "application/json")
		json.NewEncoder(w).Encode(model.BatchResponse{})
		return
	}

	if len(events) > maxBatchSize {
		w.Header().Set("Content-Type", "application/json")
		w.WriteHeader(http.StatusRequestEntityTooLarge)
		json.NewEncoder(w).Encode(map[string]string{
			"error": "batch exceeds maximum size of 1000 events",
		})
		return
	}

	ctx := r.Context()
	receiveTime := time.Now().UTC().Format(time.RFC3339Nano)

	var accepted, deduplicated, errors int
	var toPublish []model.BrowserEvent

	for i := range events {
		isDup, err := h.dedup.IsDuplicate(ctx, events[i])
		if err != nil {
			// IsDuplicate fails open, so this shouldn't happen, but handle defensively.
			slog.Error("unexpected dedup error", "error", err, "event_id", events[i].EventID)
			errors++
			continue
		}

		if isDup {
			deduplicated++
			continue
		}

		events[i].ReceiveTime = receiveTime
		toPublish = append(toPublish, events[i])
	}

	// Publish all non-duplicate events in a batch.
	if len(toPublish) > 0 {
		if err := h.publisher.PublishBatch(ctx, toPublish); err != nil {
			slog.Error("batch publish failed", "error", err, "count", len(toPublish))
			// Count all unpublished events as errors.
			errors += len(toPublish)
		} else {
			accepted = len(toPublish)
		}
	}

	resp := model.BatchResponse{
		Accepted:     accepted,
		Deduplicated: deduplicated,
		Errors:       errors,
	}

	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(http.StatusOK)
	json.NewEncoder(w).Encode(resp)
}
