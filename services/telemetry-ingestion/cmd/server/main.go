package main

import (
	"context"
	"fmt"
	"log/slog"
	"net/http"
	"os"
	"os/signal"
	"syscall"
	"time"

	"github.com/AceBrowser/telemetry-ingestion/internal/dedup"
	"github.com/AceBrowser/telemetry-ingestion/internal/handler"
	"github.com/AceBrowser/telemetry-ingestion/internal/publisher"
	"github.com/redis/go-redis/v9"
)

func main() {
	// Structured logging.
	slog.SetDefault(slog.New(slog.NewJSONHandler(os.Stdout, &slog.HandlerOptions{Level: slog.LevelInfo})))

	// Parse environment variables.
	redisURL := os.Getenv("REDIS_URL")
	if redisURL == "" {
		redisURL = "redis://localhost:6379"
	}

	streamName := os.Getenv("STREAM_NAME")
	if streamName == "" {
		streamName = "events:browser"
	}

	// Parse Redis URL into options.
	opts, err := redis.ParseURL(redisURL)
	if err != nil {
		slog.Error("invalid REDIS_URL", "error", err, "url", redisURL)
		os.Exit(1)
	}

	// Connect to Redis with retry.
	client := redis.NewClient(opts)
	if err := connectWithRetry(client, 10, 2*time.Second); err != nil {
		slog.Error("failed to connect to Redis after retries", "error", err)
		os.Exit(1)
	}
	defer client.Close()
	slog.Info("connected to Redis", "url", redisURL)

	// Initialize components.
	dedupChecker := dedup.NewChecker(client)
	pub := publisher.NewPublisher(client, streamName)
	ingestHandler := handler.NewIngestHandler(dedupChecker, pub)
	healthHandler := handler.NewHealthHandler(client)

	// Set up routes.
	mux := http.NewServeMux()
	mux.HandleFunc("/v1/events/batch", ingestHandler.HandleBatch)
	mux.HandleFunc("/v1/events/health", healthHandler.Handle)
	mux.HandleFunc("/internal/health", healthHandler.Handle)
	mux.HandleFunc("/internal/metrics", func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		w.WriteHeader(http.StatusOK)
		fmt.Fprint(w, `{"status":"placeholder","message":"metrics endpoint not yet implemented"}`)
	})

	// Create HTTP server.
	srv := &http.Server{
		Addr:         ":8081",
		Handler:      mux,
		ReadTimeout:  10 * time.Second,
		WriteTimeout: 30 * time.Second,
		IdleTimeout:  60 * time.Second,
	}

	// Start server in a goroutine.
	go func() {
		slog.Info("starting telemetry ingestion server", "addr", srv.Addr, "stream", streamName)
		if err := srv.ListenAndServe(); err != nil && err != http.ErrServerClosed {
			slog.Error("server error", "error", err)
			os.Exit(1)
		}
	}()

	// Graceful shutdown on SIGINT / SIGTERM.
	quit := make(chan os.Signal, 1)
	signal.Notify(quit, syscall.SIGINT, syscall.SIGTERM)
	sig := <-quit
	slog.Info("received shutdown signal", "signal", sig.String())

	ctx, cancel := context.WithTimeout(context.Background(), 15*time.Second)
	defer cancel()

	if err := srv.Shutdown(ctx); err != nil {
		slog.Error("forced shutdown", "error", err)
		os.Exit(1)
	}

	slog.Info("server stopped gracefully")
}

// connectWithRetry attempts to ping Redis with exponential backoff.
func connectWithRetry(client *redis.Client, maxRetries int, baseDelay time.Duration) error {
	ctx := context.Background()
	var lastErr error

	for i := 0; i < maxRetries; i++ {
		if err := client.Ping(ctx).Err(); err != nil {
			lastErr = err
			delay := baseDelay * time.Duration(1<<uint(i))
			if delay > 30*time.Second {
				delay = 30 * time.Second
			}
			slog.Warn("Redis connection failed, retrying",
				"attempt", i+1,
				"max_retries", maxRetries,
				"delay", delay.String(),
				"error", err,
			)
			time.Sleep(delay)
			continue
		}
		return nil
	}

	return fmt.Errorf("could not connect to Redis after %d retries: %w", maxRetries, lastErr)
}
