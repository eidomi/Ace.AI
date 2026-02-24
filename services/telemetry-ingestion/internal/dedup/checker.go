package dedup

import (
	"context"
	"crypto/sha256"
	"fmt"
	"log/slog"
	"time"

	"github.com/AceBrowser/telemetry-ingestion/internal/model"
	"github.com/redis/go-redis/v9"
)

const (
	dedupTTL    = 5 * time.Minute
	dedupPrefix = "dedup:"
)

// Checker performs event deduplication using Redis SETNX.
type Checker struct {
	client *redis.Client
}

// NewChecker creates a new dedup Checker with the given Redis client.
func NewChecker(client *redis.Client) *Checker {
	return &Checker{client: client}
}

// Fingerprint computes a deterministic SHA-256 fingerprint for an event.
// The fingerprint is based on user_id, event_type, and timestamp truncated to 1-second granularity.
func Fingerprint(event model.BrowserEvent) string {
	// Truncate timestamp to 1-second resolution to catch near-duplicates.
	truncated := event.EventTime
	if t, err := time.Parse(time.RFC3339Nano, event.EventTime); err == nil {
		truncated = t.Truncate(time.Second).Format(time.RFC3339)
	}

	input := fmt.Sprintf("%s:%s:%s", event.UserID, event.EventType, truncated)
	hash := sha256.Sum256([]byte(input))
	return fmt.Sprintf("%x", hash)[:32]
}

// IsDuplicate checks whether the event has already been seen within the TTL window.
// It uses Redis SETNX so the first occurrence wins. On Redis error it fails open (returns false).
func (c *Checker) IsDuplicate(ctx context.Context, event model.BrowserEvent) (bool, error) {
	fp := Fingerprint(event)
	key := dedupPrefix + fp

	ok, err := c.client.SetNX(ctx, key, "1", dedupTTL).Result()
	if err != nil {
		// Fail open: treat Redis errors as "not a duplicate" so we don't drop events.
		slog.Warn("dedup redis error, failing open", "error", err, "event_id", event.EventID)
		return false, nil
	}

	// SetNX returns true when the key was set (i.e. first time seen -> NOT a duplicate).
	return !ok, nil
}
