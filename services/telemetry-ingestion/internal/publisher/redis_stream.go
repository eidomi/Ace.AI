package publisher

import (
	"context"
	"fmt"
	"hash/fnv"
	"log/slog"

	"github.com/AceBrowser/telemetry-ingestion/internal/model"
	"github.com/redis/go-redis/v9"
)

// Publisher writes events to a Redis Stream.
type Publisher struct {
	client     *redis.Client
	streamName string
}

// NewPublisher creates a new Publisher targeting the given Redis Stream.
func NewPublisher(client *redis.Client, streamName string) *Publisher {
	return &Publisher{
		client:     client,
		streamName: streamName,
	}
}

// partitionKey computes a stable partition key (user_id_hash % 200) for ordering.
func partitionKey(userID string) int {
	h := fnv.New32a()
	h.Write([]byte(userID))
	return int(h.Sum32() % 200)
}

// Publish writes a single event to the Redis Stream via XADD.
func (p *Publisher) Publish(ctx context.Context, event model.BrowserEvent) error {
	fields := map[string]interface{}{
		"event_id":        event.EventID,
		"user_id":         event.UserID,
		"device_id":       event.DeviceID,
		"event_time":      event.EventTime,
		"session_id":      event.SessionID,
		"tab_id":          event.TabID,
		"browser_version": event.BrowserVersion,
		"country_code":    event.CountryCode,
		"event_type":      event.EventType,
		"receive_time":    event.ReceiveTime,
		"partition":       partitionKey(event.UserID),
	}

	if event.Payload != nil {
		fields["payload"] = string(event.Payload)
	}

	_, err := p.client.XAdd(ctx, &redis.XAddArgs{
		Stream: p.streamName,
		ID:     "*", // Auto-generate stream ID
		Values: fields,
	}).Result()

	if err != nil {
		slog.Error("failed to publish event to stream",
			"error", err,
			"event_id", event.EventID,
			"stream", p.streamName,
		)
		return fmt.Errorf("publish event %s: %w", event.EventID, err)
	}

	return nil
}

// PublishBatch writes multiple events to the Redis Stream using a pipeline for efficiency.
func (p *Publisher) PublishBatch(ctx context.Context, events []model.BrowserEvent) error {
	if len(events) == 0 {
		return nil
	}

	pipe := p.client.Pipeline()

	for _, event := range events {
		fields := map[string]interface{}{
			"event_id":        event.EventID,
			"user_id":         event.UserID,
			"device_id":       event.DeviceID,
			"event_time":      event.EventTime,
			"session_id":      event.SessionID,
			"tab_id":          event.TabID,
			"browser_version": event.BrowserVersion,
			"country_code":    event.CountryCode,
			"event_type":      event.EventType,
			"receive_time":    event.ReceiveTime,
			"partition":       partitionKey(event.UserID),
		}

		if event.Payload != nil {
			fields["payload"] = string(event.Payload)
		}

		pipe.XAdd(ctx, &redis.XAddArgs{
			Stream: p.streamName,
			ID:     "*",
			Values: fields,
		})
	}

	_, err := pipe.Exec(ctx)
	if err != nil {
		slog.Error("failed to publish batch to stream",
			"error", err,
			"count", len(events),
			"stream", p.streamName,
		)
		return fmt.Errorf("publish batch of %d events: %w", len(events), err)
	}

	return nil
}
