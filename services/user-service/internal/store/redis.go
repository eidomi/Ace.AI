package store

import (
	"context"
	"encoding/json"
	"fmt"
	"time"

	"github.com/redis/go-redis/v9"
)

// Session represents an active user session stored in Redis.
type Session struct {
	UserID    string    `json:"user_id"`
	IP        string    `json:"ip"`
	UserAgent string    `json:"user_agent"`
	CreatedAt time.Time `json:"created_at"`
}

// RedisStore handles all Redis operations for tokens and sessions.
type RedisStore struct {
	Client *redis.Client
}

// NewRedisStore creates a new RedisStore.
func NewRedisStore(client *redis.Client) *RedisStore {
	return &RedisStore{Client: client}
}

// StoreRefreshToken stores a refresh token hash in Redis with the given TTL.
// Key format: refresh:{tokenHash} -> userID
func (s *RedisStore) StoreRefreshToken(ctx context.Context, userID string, tokenHash string, ttl time.Duration) error {
	key := fmt.Sprintf("refresh:%s", tokenHash)
	err := s.Client.Set(ctx, key, userID, ttl).Err()
	if err != nil {
		return fmt.Errorf("store refresh token: %w", err)
	}
	return nil
}

// GetRefreshToken retrieves the user ID associated with a refresh token hash.
func (s *RedisStore) GetRefreshToken(ctx context.Context, tokenHash string) (string, error) {
	key := fmt.Sprintf("refresh:%s", tokenHash)
	userID, err := s.Client.Get(ctx, key).Result()
	if err != nil {
		if err == redis.Nil {
			return "", fmt.Errorf("refresh token not found")
		}
		return "", fmt.Errorf("get refresh token: %w", err)
	}
	return userID, nil
}

// DeleteRefreshToken removes a refresh token hash from Redis.
func (s *RedisStore) DeleteRefreshToken(ctx context.Context, tokenHash string) error {
	key := fmt.Sprintf("refresh:%s", tokenHash)
	err := s.Client.Del(ctx, key).Err()
	if err != nil {
		return fmt.Errorf("delete refresh token: %w", err)
	}
	return nil
}

// StoreSession stores a user session in Redis.
// Key format: session:{userID} -> JSON session data
func (s *RedisStore) StoreSession(ctx context.Context, userID string, session Session) error {
	key := fmt.Sprintf("session:%s", userID)
	data, err := json.Marshal(session)
	if err != nil {
		return fmt.Errorf("marshal session: %w", err)
	}
	err = s.Client.Set(ctx, key, data, 24*time.Hour).Err()
	if err != nil {
		return fmt.Errorf("store session: %w", err)
	}
	return nil
}
