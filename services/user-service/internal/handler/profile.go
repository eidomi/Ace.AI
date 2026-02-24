package handler

import (
	"encoding/json"
	"errors"
	"net/http"

	"github.com/AceBrowser/user-service/internal/middleware"
	"github.com/AceBrowser/user-service/internal/model"
	"github.com/AceBrowser/user-service/internal/store"
)

// ProfileHandler handles user profile endpoints.
type ProfileHandler struct {
	MySQL *store.MySQLStore
}

// NewProfileHandler creates a new ProfileHandler.
func NewProfileHandler(mysql *store.MySQLStore) *ProfileHandler {
	return &ProfileHandler{MySQL: mysql}
}

// GetProfile handles GET /v1/users/me.
func (h *ProfileHandler) GetProfile(w http.ResponseWriter, r *http.Request) {
	userID := middleware.UserIDFromContext(r.Context())
	if userID == "" {
		WriteError(w, r, http.StatusUnauthorized, "UNAUTHORIZED", "user not authenticated")
		return
	}

	user, err := h.MySQL.GetUserByID(r.Context(), userID)
	if err != nil {
		if errors.Is(err, store.ErrUserNotFound) {
			WriteError(w, r, http.StatusNotFound, "USER_NOT_FOUND", "user not found")
			return
		}
		WriteError(w, r, http.StatusInternalServerError, "INTERNAL_ERROR", "failed to fetch user profile")
		return
	}

	WriteJSON(w, r, http.StatusOK, user.ToResponse())
}

// UpdateProfile handles PATCH /v1/users/me.
func (h *ProfileHandler) UpdateProfile(w http.ResponseWriter, r *http.Request) {
	userID := middleware.UserIDFromContext(r.Context())
	if userID == "" {
		WriteError(w, r, http.StatusUnauthorized, "UNAUTHORIZED", "user not authenticated")
		return
	}

	var updates model.ProfileUpdate
	if err := json.NewDecoder(r.Body).Decode(&updates); err != nil {
		WriteError(w, r, http.StatusBadRequest, "INVALID_REQUEST", "invalid JSON body")
		return
	}

	if updates.DisplayName == nil && updates.Email == nil {
		WriteError(w, r, http.StatusBadRequest, "VALIDATION_ERROR", "at least one field must be provided")
		return
	}

	if err := h.MySQL.UpdateUser(r.Context(), userID, &updates); err != nil {
		if errors.Is(err, store.ErrUserNotFound) {
			WriteError(w, r, http.StatusNotFound, "USER_NOT_FOUND", "user not found")
			return
		}
		if errors.Is(err, store.ErrDuplicateEmail) {
			WriteError(w, r, http.StatusConflict, "DUPLICATE_EMAIL", "an account with this email already exists")
			return
		}
		WriteError(w, r, http.StatusInternalServerError, "INTERNAL_ERROR", "failed to update profile")
		return
	}

	// Fetch the updated user to return
	user, err := h.MySQL.GetUserByID(r.Context(), userID)
	if err != nil {
		WriteError(w, r, http.StatusInternalServerError, "INTERNAL_ERROR", "failed to fetch updated profile")
		return
	}

	WriteJSON(w, r, http.StatusOK, user.ToResponse())
}
