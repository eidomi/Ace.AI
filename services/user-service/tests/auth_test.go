package tests

import (
	"crypto/rand"
	"crypto/rsa"
	"testing"
	"time"

	"github.com/golang-jwt/jwt/v5"

	"github.com/AceBrowser/user-service/internal/handler"
)

// TestArgon2idHashAndVerify tests the Argon2id password hashing and verification cycle.
func TestArgon2idHashAndVerify(t *testing.T) {
	password := "my-secure-password-123!"

	// Hash the password
	hashed, err := handler.HashPassword(password)
	if err != nil {
		t.Fatalf("HashPassword failed: %v", err)
	}

	// Verify that the hash is non-empty
	if hashed == "" {
		t.Fatal("HashPassword returned empty string")
	}

	// Verify correct password
	if !handler.VerifyPassword(password, hashed) {
		t.Error("VerifyPassword returned false for correct password")
	}

	// Verify wrong password fails
	if handler.VerifyPassword("wrong-password", hashed) {
		t.Error("VerifyPassword returned true for wrong password")
	}

	// Verify empty password fails
	if handler.VerifyPassword("", hashed) {
		t.Error("VerifyPassword returned true for empty password")
	}
}

// TestArgon2idDifferentHashesPerCall ensures each hash is unique (different salt).
func TestArgon2idDifferentHashesPerCall(t *testing.T) {
	password := "same-password"

	hash1, err := handler.HashPassword(password)
	if err != nil {
		t.Fatalf("HashPassword (1) failed: %v", err)
	}

	hash2, err := handler.HashPassword(password)
	if err != nil {
		t.Fatalf("HashPassword (2) failed: %v", err)
	}

	if hash1 == hash2 {
		t.Error("Two hashes of the same password should differ (different salts)")
	}

	// Both should still verify
	if !handler.VerifyPassword(password, hash1) {
		t.Error("VerifyPassword failed for hash1")
	}
	if !handler.VerifyPassword(password, hash2) {
		t.Error("VerifyPassword failed for hash2")
	}
}

// TestJWTGenerationAndValidation tests the JWT RS256 sign/verify cycle.
func TestJWTGenerationAndValidation(t *testing.T) {
	// Generate a test RSA key pair
	privateKey, err := rsa.GenerateKey(rand.Reader, 2048)
	if err != nil {
		t.Fatalf("Failed to generate RSA key: %v", err)
	}
	publicKey := &privateKey.PublicKey

	// Create JWT claims
	userID := "test-user-id-123"
	email := "test@example.com"
	tier := "free"
	now := time.Now()

	claims := jwt.MapClaims{
		"sub":   userID,
		"email": email,
		"tier":  tier,
		"iat":   now.Unix(),
		"exp":   now.Add(15 * time.Minute).Unix(),
	}

	// Sign the token
	token := jwt.NewWithClaims(jwt.SigningMethodRS256, claims)
	tokenString, err := token.SignedString(privateKey)
	if err != nil {
		t.Fatalf("Failed to sign token: %v", err)
	}

	if tokenString == "" {
		t.Fatal("Signed token is empty")
	}

	// Parse and validate the token
	parsed, err := jwt.Parse(tokenString, func(token *jwt.Token) (interface{}, error) {
		if _, ok := token.Method.(*jwt.SigningMethodRSA); !ok {
			t.Fatalf("Unexpected signing method: %v", token.Header["alg"])
		}
		return publicKey, nil
	})
	if err != nil {
		t.Fatalf("Failed to parse token: %v", err)
	}

	if !parsed.Valid {
		t.Error("Parsed token is not valid")
	}

	// Validate claims
	parsedClaims, ok := parsed.Claims.(jwt.MapClaims)
	if !ok {
		t.Fatal("Failed to cast claims")
	}

	if sub, _ := parsedClaims["sub"].(string); sub != userID {
		t.Errorf("Expected sub=%q, got %q", userID, sub)
	}
	if e, _ := parsedClaims["email"].(string); e != email {
		t.Errorf("Expected email=%q, got %q", email, e)
	}
	if ti, _ := parsedClaims["tier"].(string); ti != tier {
		t.Errorf("Expected tier=%q, got %q", tier, ti)
	}
}

// TestJWTExpiredToken verifies that expired tokens are rejected.
func TestJWTExpiredToken(t *testing.T) {
	privateKey, err := rsa.GenerateKey(rand.Reader, 2048)
	if err != nil {
		t.Fatalf("Failed to generate RSA key: %v", err)
	}
	publicKey := &privateKey.PublicKey

	// Create an already-expired token
	claims := jwt.MapClaims{
		"sub":   "user-123",
		"email": "test@example.com",
		"tier":  "free",
		"iat":   time.Now().Add(-1 * time.Hour).Unix(),
		"exp":   time.Now().Add(-30 * time.Minute).Unix(),
	}

	token := jwt.NewWithClaims(jwt.SigningMethodRS256, claims)
	tokenString, err := token.SignedString(privateKey)
	if err != nil {
		t.Fatalf("Failed to sign token: %v", err)
	}

	// Try to parse - should fail
	_, err = jwt.Parse(tokenString, func(token *jwt.Token) (interface{}, error) {
		return publicKey, nil
	})
	if err == nil {
		t.Error("Expected error for expired token, got nil")
	}
}

// TestJWTWrongKey verifies that tokens signed with a different key are rejected.
func TestJWTWrongKey(t *testing.T) {
	// Sign with one key
	signingKey, err := rsa.GenerateKey(rand.Reader, 2048)
	if err != nil {
		t.Fatalf("Failed to generate signing key: %v", err)
	}

	// Verify with a different key
	verifyKey, err := rsa.GenerateKey(rand.Reader, 2048)
	if err != nil {
		t.Fatalf("Failed to generate verify key: %v", err)
	}

	claims := jwt.MapClaims{
		"sub": "user-123",
		"exp": time.Now().Add(15 * time.Minute).Unix(),
	}

	token := jwt.NewWithClaims(jwt.SigningMethodRS256, claims)
	tokenString, err := token.SignedString(signingKey)
	if err != nil {
		t.Fatalf("Failed to sign token: %v", err)
	}

	// Try to parse with wrong public key - should fail
	_, err = jwt.Parse(tokenString, func(token *jwt.Token) (interface{}, error) {
		return &verifyKey.PublicKey, nil
	})
	if err == nil {
		t.Error("Expected error when verifying with wrong key, got nil")
	}
}
