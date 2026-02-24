package handler

import (
	"encoding/json"
	"net/http"

	"github.com/google/uuid"

	"github.com/AceBrowser/user-service/internal/model"
)

// WriteJSON writes a JSON success response with the standard envelope.
func WriteJSON(w http.ResponseWriter, r *http.Request, status int, data interface{}) {
	resp := model.Response{
		Data: data,
		Meta: model.Meta{
			RequestID: requestID(r),
		},
	}
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	json.NewEncoder(w).Encode(resp)
}

// WriteError writes a JSON error response with the standard envelope.
func WriteError(w http.ResponseWriter, r *http.Request, status int, code string, message string) {
	resp := model.ErrorResponse{
		Error: model.ErrorDetail{
			Code:    code,
			Message: message,
		},
		Meta: model.Meta{
			RequestID: requestID(r),
		},
	}
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	json.NewEncoder(w).Encode(resp)
}

// requestID extracts or generates a request ID.
func requestID(r *http.Request) string {
	if id := r.Header.Get("X-Request-ID"); id != "" {
		return id
	}
	return uuid.New().String()
}
