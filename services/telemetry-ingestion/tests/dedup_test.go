package tests

import (
	"testing"

	"github.com/AceBrowser/telemetry-ingestion/internal/dedup"
	"github.com/AceBrowser/telemetry-ingestion/internal/model"
)

func TestFingerprintDeterminism(t *testing.T) {
	event := model.BrowserEvent{
		EventID:   "evt-001",
		UserID:    "user-123",
		EventType: "page_view",
		EventTime: "2026-02-24T10:30:00.123Z",
	}

	fp1 := dedup.Fingerprint(event)
	fp2 := dedup.Fingerprint(event)

	if fp1 != fp2 {
		t.Errorf("fingerprint is not deterministic: got %q and %q", fp1, fp2)
	}

	if len(fp1) != 32 {
		t.Errorf("expected fingerprint length 32, got %d", len(fp1))
	}
}

func TestSameEventSameFingerprint(t *testing.T) {
	// Two events with same user_id, event_type, and timestamp within same second
	// should produce the same fingerprint.
	event1 := model.BrowserEvent{
		EventID:   "evt-001",
		UserID:    "user-456",
		EventType: "search",
		EventTime: "2026-02-24T12:00:00.100Z",
	}

	event2 := model.BrowserEvent{
		EventID:   "evt-002", // Different event ID
		UserID:    "user-456",
		EventType: "search",
		EventTime: "2026-02-24T12:00:00.900Z", // Same second, different milliseconds
	}

	fp1 := dedup.Fingerprint(event1)
	fp2 := dedup.Fingerprint(event2)

	if fp1 != fp2 {
		t.Errorf("same user/type/second should produce same fingerprint: got %q and %q", fp1, fp2)
	}
}

func TestDifferentEventsProduceDifferentFingerprints(t *testing.T) {
	base := model.BrowserEvent{
		EventID:   "evt-001",
		UserID:    "user-789",
		EventType: "page_view",
		EventTime: "2026-02-24T14:00:00.000Z",
	}

	tests := []struct {
		name  string
		event model.BrowserEvent
	}{
		{
			name: "different user_id",
			event: model.BrowserEvent{
				EventID:   "evt-001",
				UserID:    "user-999",
				EventType: "page_view",
				EventTime: "2026-02-24T14:00:00.000Z",
			},
		},
		{
			name: "different event_type",
			event: model.BrowserEvent{
				EventID:   "evt-001",
				UserID:    "user-789",
				EventType: "search",
				EventTime: "2026-02-24T14:00:00.000Z",
			},
		},
		{
			name: "different timestamp (different second)",
			event: model.BrowserEvent{
				EventID:   "evt-001",
				UserID:    "user-789",
				EventType: "page_view",
				EventTime: "2026-02-24T14:00:01.000Z",
			},
		},
	}

	baseFP := dedup.Fingerprint(base)

	for _, tc := range tests {
		t.Run(tc.name, func(t *testing.T) {
			fp := dedup.Fingerprint(tc.event)
			if fp == baseFP {
				t.Errorf("expected different fingerprint for %s, but both are %q", tc.name, fp)
			}
		})
	}
}
