package store

import (
	"context"
	"database/sql"
	"errors"
	"fmt"
	"strings"
	"time"

	"github.com/go-sql-driver/mysql"
	"github.com/google/uuid"

	"github.com/AceBrowser/user-service/internal/model"
)

// Sentinel errors for store operations.
var (
	ErrUserNotFound     = errors.New("user not found")
	ErrDuplicateEmail   = errors.New("email already exists")
	ErrNoFieldsToUpdate = errors.New("no fields to update")
)

// MySQLStore handles all MySQL persistence for users.
type MySQLStore struct {
	DB *sql.DB
}

// NewMySQLStore creates a new MySQLStore.
func NewMySQLStore(db *sql.DB) *MySQLStore {
	return &MySQLStore{DB: db}
}

// CreateUser inserts a new user record with a UUIDv4 primary key.
func (s *MySQLStore) CreateUser(ctx context.Context, user *model.User) error {
	user.ID = uuid.New().String()
	now := time.Now().UTC()
	user.CreatedAt = now
	user.UpdatedAt = now

	if user.Tier == "" {
		user.Tier = "free"
	}

	query := `
		INSERT INTO users (id, email, display_name, password_hash, tier, email_verified, created_at, updated_at)
		VALUES (?, ?, ?, ?, ?, ?, ?, ?)
	`
	_, err := s.DB.ExecContext(ctx, query,
		user.ID, user.Email, user.DisplayName, user.PasswordHash,
		user.Tier, user.EmailVerified, user.CreatedAt, user.UpdatedAt,
	)
	if err != nil {
		var mysqlErr *mysql.MySQLError
		if errors.As(err, &mysqlErr) && mysqlErr.Number == 1062 {
			return ErrDuplicateEmail
		}
		return fmt.Errorf("insert user: %w", err)
	}
	return nil
}

// GetUserByEmail retrieves a user by their email address.
func (s *MySQLStore) GetUserByEmail(ctx context.Context, email string) (*model.User, error) {
	query := `
		SELECT id, email, display_name, password_hash, tier, email_verified, created_at, updated_at
		FROM users WHERE email = ?
	`
	user := &model.User{}
	err := s.DB.QueryRowContext(ctx, query, email).Scan(
		&user.ID, &user.Email, &user.DisplayName, &user.PasswordHash,
		&user.Tier, &user.EmailVerified, &user.CreatedAt, &user.UpdatedAt,
	)
	if err != nil {
		if errors.Is(err, sql.ErrNoRows) {
			return nil, ErrUserNotFound
		}
		return nil, fmt.Errorf("get user by email: %w", err)
	}
	return user, nil
}

// GetUserByID retrieves a user by their UUID.
func (s *MySQLStore) GetUserByID(ctx context.Context, id string) (*model.User, error) {
	query := `
		SELECT id, email, display_name, password_hash, tier, email_verified, created_at, updated_at
		FROM users WHERE id = ?
	`
	user := &model.User{}
	err := s.DB.QueryRowContext(ctx, query, id).Scan(
		&user.ID, &user.Email, &user.DisplayName, &user.PasswordHash,
		&user.Tier, &user.EmailVerified, &user.CreatedAt, &user.UpdatedAt,
	)
	if err != nil {
		if errors.Is(err, sql.ErrNoRows) {
			return nil, ErrUserNotFound
		}
		return nil, fmt.Errorf("get user by id: %w", err)
	}
	return user, nil
}

// UpdateUser applies a partial update to an existing user record.
func (s *MySQLStore) UpdateUser(ctx context.Context, id string, updates *model.ProfileUpdate) error {
	setClauses := []string{}
	args := []interface{}{}

	if updates.DisplayName != nil {
		setClauses = append(setClauses, "display_name = ?")
		args = append(args, *updates.DisplayName)
	}
	if updates.Email != nil {
		setClauses = append(setClauses, "email = ?")
		args = append(args, *updates.Email)
	}

	if len(setClauses) == 0 {
		return ErrNoFieldsToUpdate
	}

	setClauses = append(setClauses, "updated_at = ?")
	args = append(args, time.Now().UTC())
	args = append(args, id)

	query := fmt.Sprintf("UPDATE users SET %s WHERE id = ?", strings.Join(setClauses, ", "))
	result, err := s.DB.ExecContext(ctx, query, args...)
	if err != nil {
		var mysqlErr *mysql.MySQLError
		if errors.As(err, &mysqlErr) && mysqlErr.Number == 1062 {
			return ErrDuplicateEmail
		}
		return fmt.Errorf("update user: %w", err)
	}

	rows, err := result.RowsAffected()
	if err != nil {
		return fmt.Errorf("update user rows affected: %w", err)
	}
	if rows == 0 {
		return ErrUserNotFound
	}
	return nil
}
