package model

import "encoding/json"

// BrowserEvent represents a single telemetry event from the Ace Browser.
type BrowserEvent struct {
	EventID        string          `json:"event_id"`
	UserID         string          `json:"user_id"`
	DeviceID       string          `json:"device_id"`
	EventTime      string          `json:"event_time"`
	SessionID      string          `json:"session_id"`
	TabID          string          `json:"tab_id"`
	BrowserVersion string          `json:"browser_version"`
	CountryCode    string          `json:"country_code"`
	EventType      string          `json:"event_type"`
	Payload        json.RawMessage `json:"payload"`

	// ReceiveTime is set server-side when the event is accepted.
	ReceiveTime string `json:"receive_time,omitempty"`
}

// EventBatch represents a batch of browser events sent by the client.
type EventBatch struct {
	Events    []BrowserEvent `json:"events"`
	BatchID   string         `json:"batch_id"`
	SeqNumber int            `json:"seq_number"`
}

// BatchResponse is returned to the client after processing a batch.
type BatchResponse struct {
	Accepted     int `json:"accepted"`
	Deduplicated int `json:"deduplicated"`
	Errors       int `json:"errors"`
}
