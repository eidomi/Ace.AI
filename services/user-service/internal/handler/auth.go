package handler

import (
	"context"
	"crypto/rand"
	"crypto/rsa"
	"crypto/sha256"
	"encoding/base64"
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"net/mail"
	"time"

	"github.com/golang-jwt/jwt/v5"
	"golang.org/x/crypto/argon2"

	"github.com/AceBrowser/user-service/internal/model"
	"github.com/AceBrowser/user-service/internal/store"
)

const (
	accessTokenTTL  = 15 * time.Minute
	refreshTokenTTL = 7 * 24 * time.Hour

	// Argon2id parameters
	argonTime    = 1
	argonMemory  = 64 * 1024
	argonThreads = 4
	argonKeyLen  = 32
	argonSaltLen = 16
)

// AuthHandler handles authentication endpoints.
type AuthHandler struct {
	MySQL      *store.MySQLStore
	Redis      *store.RedisStore
	PrivateKey *rsa.PrivateKey
	PublicKey  *rsa.PublicKey
}

// NewAuthHandler creates a new AuthHandler.
func NewAuthHandler(mysql *store.MySQLStore, redis *store.RedisStore, privateKey *rsa.PrivateKey, publicKey *rsa.PublicKey) *AuthHandler {
	return &AuthHandler{
		MySQL:      mysql,
		Redis:      redis,
		PrivateKey: privateKey,
		PublicKey:  publicKey,
	}
}

// Register handles POST /v1/auth/register.
func (h *AuthHandler) Register(w http.ResponseWriter, r *http.Request) {
	var req model.RegisterRequest
	if err := json.NewDecoder(r.Body).Decode(&req); err != nil {
		WriteError(w, r, http.StatusBadRequest, "INVALID_REQUEST", "invalid JSON body")
		return
	}

	// Validate required fields
	if req.Email == "" {
		WriteError(w, r, http.StatusBadRequest, "VALIDATION_ERROR", "email is required")
		return
	}
	if req.Password == "" {
		WriteError(w, r, http.StatusBadRequest, "VALIDATION_ERROR", "password is required")
		return
	}
	if len(req.Password) < 8 {
		WriteError(w, r, http.StatusBadRequest, "VALIDATION_ERROR", "password must be at least 8 characters")
		return
	}
	if _, err := mail.ParseAddress(req.Email); err != nil {
		WriteError(w, r, http.StatusBadRequest, "VALIDATION_ERROR", "invalid email address")
		return
	}

	// Hash password with Argon2id
	hash, err := HashPassword(req.Password)
	if err != nil {
		WriteError(w, r, http.StatusInternalServerError, "INTERNAL_ERROR", "failed to hash password")
		return
	}

	user := &model.User{
		Email:        req.Email,
		DisplayName:  req.DisplayName,
		PasswordHash: hash,
		Tier:         "free",
	}

	if err := h.MySQL.CreateUser(r.Context(), user); err != nil {
		if errors.Is(err, store.ErrDuplicateEmail) {
			WriteError(w, r, http.StatusConflict, "DUPLICATE_EMAIL", "an account with this email already exists")
			return
		}
		WriteError(w, r, http.StatusInternalServerError, "INTERNAL_ERROR", "failed to create user")
		return
	}

	WriteJSON(w, r, http.StatusCreated, user.ToResponse())
}

// Login handles POST /v1/auth/login.
func (h *AuthHandler) Login(w http.ResponseWriter, r *http.Request) {
	var req model.LoginRequest
	if err := json.NewDecoder(r.Body).Decode(&req); err != nil {
		WriteError(w, r, http.StatusBadRequest, "INVALID_REQUEST", "invalid JSON body")
		return
	}

	if req.Email == "" || req.Password == "" {
		WriteError(w, r, http.StatusBadRequest, "VALIDATION_ERROR", "email and password are required")
		return
	}

	user, err := h.MySQL.GetUserByEmail(r.Context(), req.Email)
	if err != nil {
		if errors.Is(err, store.ErrUserNotFound) {
			WriteError(w, r, http.StatusUnauthorized, "INVALID_CREDENTIALS", "invalid email or password")
			return
		}
		WriteError(w, r, http.StatusInternalServerError, "INTERNAL_ERROR", "failed to look up user")
		return
	}

	if !VerifyPassword(req.Password, user.PasswordHash) {
		WriteError(w, r, http.StatusUnauthorized, "INVALID_CREDENTIALS", "invalid email or password")
		return
	}

	// Generate access token (JWT RS256)
	accessToken, err := h.generateAccessToken(user)
	if err != nil {
		WriteError(w, r, http.StatusInternalServerError, "INTERNAL_ERROR", "failed to generate access token")
		return
	}

	// Generate refresh token (random 32 bytes, store SHA256 hash in Redis)
	refreshToken, err := h.generateRefreshToken(r.Context(), user.ID)
	if err != nil {
		WriteError(w, r, http.StatusInternalServerError, "INTERNAL_ERROR", "failed to generate refresh token")
		return
	}

	resp := model.LoginResponse{
		AccessToken:  accessToken,
		RefreshToken: refreshToken,
		ExpiresIn:    int(accessTokenTTL.Seconds()),
		TokenType:    "Bearer",
		User:         user.ToResponse(),
	}

	WriteJSON(w, r, http.StatusOK, resp)
}

// Refresh handles POST /v1/auth/refresh.
func (h *AuthHandler) Refresh(w http.ResponseWriter, r *http.Request) {
	var req model.RefreshRequest
	if err := json.NewDecoder(r.Body).Decode(&req); err != nil {
		WriteError(w, r, http.StatusBadRequest, "INVALID_REQUEST", "invalid JSON body")
		return
	}

	if req.RefreshToken == "" {
		WriteError(w, r, http.StatusBadRequest, "VALIDATION_ERROR", "refresh_token is required")
		return
	}

	// Hash the provided refresh token to look it up in Redis
	tokenHash := hashRefreshToken(req.RefreshToken)

	userID, err := h.Redis.GetRefreshToken(r.Context(), tokenHash)
	if err != nil {
		WriteError(w, r, http.StatusUnauthorized, "INVALID_TOKEN", "invalid or expired refresh token")
		return
	}

	// Delete old token (rotation)
	if err := h.Redis.DeleteRefreshToken(r.Context(), tokenHash); err != nil {
		WriteError(w, r, http.StatusInternalServerError, "INTERNAL_ERROR", "failed to rotate refresh token")
		return
	}

	user, err := h.MySQL.GetUserByID(r.Context(), userID)
	if err != nil {
		WriteError(w, r, http.StatusUnauthorized, "INVALID_TOKEN", "user not found")
		return
	}

	// Generate new tokens
	accessToken, err := h.generateAccessToken(user)
	if err != nil {
		WriteError(w, r, http.StatusInternalServerError, "INTERNAL_ERROR", "failed to generate access token")
		return
	}

	refreshToken, err := h.generateRefreshToken(r.Context(), user.ID)
	if err != nil {
		WriteError(w, r, http.StatusInternalServerError, "INTERNAL_ERROR", "failed to generate refresh token")
		return
	}

	resp := model.LoginResponse{
		AccessToken:  accessToken,
		RefreshToken: refreshToken,
		ExpiresIn:    int(accessTokenTTL.Seconds()),
		TokenType:    "Bearer",
		User:         user.ToResponse(),
	}

	WriteJSON(w, r, http.StatusOK, resp)
}

// Logout handles POST /v1/auth/logout.
func (h *AuthHandler) Logout(w http.ResponseWriter, r *http.Request) {
	var req model.RefreshRequest
	if err := json.NewDecoder(r.Body).Decode(&req); err != nil {
		WriteError(w, r, http.StatusBadRequest, "INVALID_REQUEST", "invalid JSON body")
		return
	}

	if req.RefreshToken == "" {
		WriteError(w, r, http.StatusBadRequest, "VALIDATION_ERROR", "refresh_token is required")
		return
	}

	tokenHash := hashRefreshToken(req.RefreshToken)
	// Best-effort deletion: even if token doesn't exist, respond success
	_ = h.Redis.DeleteRefreshToken(r.Context(), tokenHash)

	WriteJSON(w, r, http.StatusOK, map[string]string{"message": "logged out successfully"})
}

// generateAccessToken creates an RS256-signed JWT with standard claims.
func (h *AuthHandler) generateAccessToken(user *model.User) (string, error) {
	now := time.Now()
	claims := jwt.MapClaims{
		"sub":   user.ID,
		"email": user.Email,
		"tier":  user.Tier,
		"iss":   "ace-user-service",
		"aud":   "ace-ai-gateway",
		"iat":   now.Unix(),
		"exp":   now.Add(accessTokenTTL).Unix(),
	}

	token := jwt.NewWithClaims(jwt.SigningMethodRS256, claims)
	signed, err := token.SignedString(h.PrivateKey)
	if err != nil {
		return "", fmt.Errorf("sign access token: %w", err)
	}
	return signed, nil
}

// generateRefreshToken creates a random 32-byte token, stores its SHA256 hash in Redis,
// and returns the base64url-encoded raw token to the client.
func (h *AuthHandler) generateRefreshToken(ctx context.Context, userID string) (string, error) {
	raw := make([]byte, 32)
	if _, err := rand.Read(raw); err != nil {
		return "", fmt.Errorf("generate random bytes: %w", err)
	}

	tokenStr := base64.URLEncoding.EncodeToString(raw)
	tokenHash := hashRefreshToken(tokenStr)

	if err := h.Redis.StoreRefreshToken(ctx, userID, tokenHash, refreshTokenTTL); err != nil {
		return "", fmt.Errorf("store refresh token: %w", err)
	}

	return tokenStr, nil
}

// hashRefreshToken returns the hex-encoded SHA256 hash of a refresh token string.
func hashRefreshToken(token string) string {
	h := sha256.Sum256([]byte(token))
	return fmt.Sprintf("%x", h)
}

// HashPassword hashes a password using Argon2id with a random salt.
func HashPassword(password string) (string, error) {
	salt := make([]byte, argonSaltLen)
	if _, err := rand.Read(salt); err != nil {
		return "", fmt.Errorf("generate salt: %w", err)
	}

	hash := argon2.IDKey([]byte(password), salt, argonTime, argonMemory, argonThreads, argonKeyLen)

	// Encode as: $argon2id$v=19$m=65536,t=1,p=4$<salt>$<hash>
	saltB64 := base64.RawStdEncoding.EncodeToString(salt)
	hashB64 := base64.RawStdEncoding.EncodeToString(hash)

	return fmt.Sprintf("$argon2id$v=19$m=%d,t=%d,p=%d$%s$%s",
		argonMemory, argonTime, argonThreads, saltB64, hashB64), nil
}

// VerifyPassword checks a password against an Argon2id hash string.
func VerifyPassword(password, encoded string) bool {
	// Parse the encoded hash
	var memory uint32
	var time uint32
	var threads uint8
	var saltB64, hashB64 string

	_, err := fmt.Sscanf(encoded, "$argon2id$v=19$m=%d,t=%d,p=%d$%s",
		&memory, &time, &threads, &saltB64)
	if err != nil {
		return false
	}

	// The Sscanf above captures salt$hash as one string; split them
	parts := splitLast(saltB64, "$")
	if parts == nil {
		return false
	}
	saltB64 = parts[0]
	hashB64 = parts[1]

	salt, err := base64.RawStdEncoding.DecodeString(saltB64)
	if err != nil {
		return false
	}

	expectedHash, err := base64.RawStdEncoding.DecodeString(hashB64)
	if err != nil {
		return false
	}

	computedHash := argon2.IDKey([]byte(password), salt, time, memory, threads, argonKeyLen)

	// Constant-time comparison
	if len(computedHash) != len(expectedHash) {
		return false
	}
	var diff byte
	for i := range computedHash {
		diff |= computedHash[i] ^ expectedHash[i]
	}
	return diff == 0
}

// splitLast splits a string on the last occurrence of sep.
func splitLast(s, sep string) []string {
	for i := len(s) - 1; i >= 0; i-- {
		if string(s[i]) == sep {
			return []string{s[:i], s[i+1:]}
		}
	}
	return nil
}
