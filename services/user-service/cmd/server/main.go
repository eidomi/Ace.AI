package main

import (
	"context"
	"crypto/rand"
	"crypto/rsa"
	"crypto/x509"
	"database/sql"
	"encoding/pem"
	"fmt"
	"log"
	"net/http"
	"os"
	"os/signal"
	"syscall"
	"time"

	"github.com/go-chi/chi/v5"
	chimiddleware "github.com/go-chi/chi/v5/middleware"
	_ "github.com/go-sql-driver/mysql"
	"github.com/redis/go-redis/v9"

	"github.com/AceBrowser/user-service/internal/handler"
	"github.com/AceBrowser/user-service/internal/middleware"
	"github.com/AceBrowser/user-service/internal/store"
)

func main() {
	// Parse environment variables
	mysqlDSN := envOrDefault("MYSQL_DSN", "root:password@tcp(localhost:3306)/ace_users?parseTime=true")
	redisURL := envOrDefault("REDIS_URL", "redis://localhost:6379")
	privateKeyPath := envOrDefault("JWT_PRIVATE_KEY_PATH", "/app/keys/jwt_private.pem")
	publicKeyPath := envOrDefault("JWT_PUBLIC_KEY_PATH", "/app/keys/jwt_public.pem")

	// Generate RSA key pair if not present
	privateKey, publicKey, err := loadOrGenerateKeys(privateKeyPath, publicKeyPath)
	if err != nil {
		log.Fatalf("Failed to load/generate RSA keys: %v", err)
	}
	log.Println("RSA key pair loaded successfully")

	// Connect to MySQL with retry (up to 30s)
	db, err := connectMySQL(mysqlDSN, 30*time.Second)
	if err != nil {
		log.Fatalf("Failed to connect to MySQL: %v", err)
	}
	defer db.Close()
	log.Println("Connected to MySQL")

	// Connect to Redis
	redisOpts, err := redis.ParseURL(redisURL)
	if err != nil {
		log.Fatalf("Failed to parse Redis URL: %v", err)
	}
	redisClient := redis.NewClient(redisOpts)
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	if err := redisClient.Ping(ctx).Err(); err != nil {
		log.Fatalf("Failed to connect to Redis: %v", err)
	}
	defer redisClient.Close()
	log.Println("Connected to Redis")

	// Create stores
	mysqlStore := store.NewMySQLStore(db)
	redisStore := store.NewRedisStore(redisClient)

	// Create handlers
	authHandler := handler.NewAuthHandler(mysqlStore, redisStore, privateKey, publicKey)
	profileHandler := handler.NewProfileHandler(mysqlStore)
	healthHandler := handler.NewHealthHandler(db, redisClient)

	// Create chi router
	r := chi.NewRouter()

	// Global middleware
	r.Use(chimiddleware.RequestID)
	r.Use(chimiddleware.RealIP)
	r.Use(chimiddleware.Logger)
	r.Use(chimiddleware.Recoverer)
	r.Use(chimiddleware.Timeout(30 * time.Second))

	// Public auth routes
	r.Post("/v1/auth/register", authHandler.Register)
	r.Post("/v1/auth/login", authHandler.Login)
	r.Post("/v1/auth/refresh", authHandler.Refresh)
	r.Post("/v1/auth/logout", authHandler.Logout)
	r.Get("/v1/auth/health", healthHandler.Health)

	// Internal routes
	r.Get("/internal/health", healthHandler.Health)
	r.Get("/internal/metrics", healthHandler.Metrics)

	// Protected routes (JWT middleware)
	r.Group(func(r chi.Router) {
		r.Use(middleware.JWTMiddleware(publicKey))
		r.Get("/v1/users/me", profileHandler.GetProfile)
		r.Patch("/v1/users/me", profileHandler.UpdateProfile)
	})

	// Start server
	srv := &http.Server{
		Addr:         ":8080",
		Handler:      r,
		ReadTimeout:  10 * time.Second,
		WriteTimeout: 30 * time.Second,
		IdleTimeout:  60 * time.Second,
	}

	// Graceful shutdown
	done := make(chan os.Signal, 1)
	signal.Notify(done, os.Interrupt, syscall.SIGINT, syscall.SIGTERM)

	go func() {
		log.Println("User service listening on :8080")
		if err := srv.ListenAndServe(); err != nil && err != http.ErrServerClosed {
			log.Fatalf("Server error: %v", err)
		}
	}()

	<-done
	log.Println("Shutting down gracefully...")

	shutdownCtx, shutdownCancel := context.WithTimeout(context.Background(), 10*time.Second)
	defer shutdownCancel()

	if err := srv.Shutdown(shutdownCtx); err != nil {
		log.Fatalf("Server forced to shutdown: %v", err)
	}

	log.Println("Server stopped")
}

// envOrDefault returns the environment variable value or a default.
func envOrDefault(key, defaultVal string) string {
	if val := os.Getenv(key); val != "" {
		return val
	}
	return defaultVal
}

// connectMySQL attempts to connect to MySQL with retry logic.
func connectMySQL(dsn string, timeout time.Duration) (*sql.DB, error) {
	db, err := sql.Open("mysql", dsn)
	if err != nil {
		return nil, fmt.Errorf("open mysql: %w", err)
	}

	db.SetMaxOpenConns(25)
	db.SetMaxIdleConns(5)
	db.SetConnMaxLifetime(5 * time.Minute)

	deadline := time.Now().Add(timeout)
	for {
		err = db.Ping()
		if err == nil {
			return db, nil
		}
		if time.Now().After(deadline) {
			return nil, fmt.Errorf("mysql connection timeout after %v: %w", timeout, err)
		}
		log.Printf("Waiting for MySQL... (%v)", err)
		time.Sleep(2 * time.Second)
	}
}

// loadOrGenerateKeys loads RSA keys from disk, or generates a new pair if not found.
func loadOrGenerateKeys(privatePath, publicPath string) (*rsa.PrivateKey, *rsa.PublicKey, error) {
	// Try to load existing keys
	if privateKey, publicKey, err := loadKeys(privatePath, publicPath); err == nil {
		return privateKey, publicKey, nil
	}

	log.Println("RSA key pair not found, generating new keys...")

	// Generate new RSA-2048 key pair
	privateKey, err := rsa.GenerateKey(rand.Reader, 2048)
	if err != nil {
		return nil, nil, fmt.Errorf("generate RSA key: %w", err)
	}

	// Write private key
	privateKeyBytes := x509.MarshalPKCS1PrivateKey(privateKey)
	privatePEM := pem.EncodeToMemory(&pem.Block{
		Type:  "RSA PRIVATE KEY",
		Bytes: privateKeyBytes,
	})
	if err := os.WriteFile(privatePath, privatePEM, 0600); err != nil {
		return nil, nil, fmt.Errorf("write private key: %w", err)
	}

	// Write public key
	publicKeyBytes, err := x509.MarshalPKIXPublicKey(&privateKey.PublicKey)
	if err != nil {
		return nil, nil, fmt.Errorf("marshal public key: %w", err)
	}
	publicPEM := pem.EncodeToMemory(&pem.Block{
		Type:  "PUBLIC KEY",
		Bytes: publicKeyBytes,
	})
	if err := os.WriteFile(publicPath, publicPEM, 0644); err != nil {
		return nil, nil, fmt.Errorf("write public key: %w", err)
	}

	log.Printf("Generated RSA key pair at %s and %s", privatePath, publicPath)
	return privateKey, &privateKey.PublicKey, nil
}

// loadKeys reads RSA keys from PEM files.
func loadKeys(privatePath, publicPath string) (*rsa.PrivateKey, *rsa.PublicKey, error) {
	// Read private key
	privateData, err := os.ReadFile(privatePath)
	if err != nil {
		return nil, nil, fmt.Errorf("read private key: %w", err)
	}
	privateBlock, _ := pem.Decode(privateData)
	if privateBlock == nil {
		return nil, nil, fmt.Errorf("failed to decode private key PEM")
	}
	privateKey, err := x509.ParsePKCS1PrivateKey(privateBlock.Bytes)
	if err != nil {
		return nil, nil, fmt.Errorf("parse private key: %w", err)
	}

	// Read public key
	publicData, err := os.ReadFile(publicPath)
	if err != nil {
		return nil, nil, fmt.Errorf("read public key: %w", err)
	}
	publicBlock, _ := pem.Decode(publicData)
	if publicBlock == nil {
		return nil, nil, fmt.Errorf("failed to decode public key PEM")
	}
	publicKeyIface, err := x509.ParsePKIXPublicKey(publicBlock.Bytes)
	if err != nil {
		return nil, nil, fmt.Errorf("parse public key: %w", err)
	}
	publicKey, ok := publicKeyIface.(*rsa.PublicKey)
	if !ok {
		return nil, nil, fmt.Errorf("public key is not RSA")
	}

	return privateKey, publicKey, nil
}
