"""
Event Consumer - Long-running Redis Stream consumer.

Reads browser telemetry events from a Redis Stream, applies privacy filtering,
inserts into PostgreSQL, and updates the feature store.
"""

import json
import os
import signal
import sys
import time
from typing import Any

import psycopg2
import psycopg2.extras
import redis
import structlog

from src.feature_store import FeatureStore
from src.privacy_filter import PrivacyFilter

# Configure structured logging.
structlog.configure(
    processors=[
        structlog.contextvars.merge_contextvars,
        structlog.processors.add_log_level,
        structlog.processors.TimeStamper(fmt="iso"),
        structlog.dev.ConsoleRenderer() if os.getenv("LOG_FORMAT") == "console"
        else structlog.processors.JSONRenderer(),
    ],
    wrapper_class=structlog.make_filtering_bound_logger(0),
    context_class=dict,
    logger_factory=structlog.PrintLoggerFactory(),
)

log = structlog.get_logger()

# Configuration from environment.
REDIS_URL = os.getenv("REDIS_URL", "redis://localhost:6379")
POSTGRES_DSN = os.getenv("POSTGRES_DSN", "postgresql://postgres:postgres@localhost:5432/ace")
STREAM_NAME = os.getenv("STREAM_NAME", "events:browser")
CONSUMER_GROUP = os.getenv("CONSUMER_GROUP", "event-consumers")
CONSUMER_NAME = os.getenv("CONSUMER_NAME", f"consumer-{os.getpid()}")
BATCH_SIZE = int(os.getenv("BATCH_SIZE", "100"))
BLOCK_MS = int(os.getenv("BLOCK_MS", "5000"))

# Graceful shutdown flag.
_shutdown = False


def _handle_signal(signum: int, _frame: Any) -> None:
    """Handle shutdown signals gracefully."""
    global _shutdown
    log.info("shutdown_signal_received", signal=signal.Signals(signum).name)
    _shutdown = True


def _ensure_consumer_group(redis_client: redis.Redis) -> None:
    """Create the consumer group on the stream, ignoring if it already exists."""
    try:
        redis_client.xgroup_create(
            name=STREAM_NAME,
            groupname=CONSUMER_GROUP,
            id="0",
            mkstream=True,
        )
        log.info("consumer_group_created", stream=STREAM_NAME, group=CONSUMER_GROUP)
    except redis.ResponseError as e:
        if "BUSYGROUP" in str(e):
            log.info("consumer_group_exists", stream=STREAM_NAME, group=CONSUMER_GROUP)
        else:
            raise


def _connect_postgres() -> psycopg2.extensions.connection:
    """Connect to PostgreSQL with retry."""
    max_retries = 10
    delay = 2.0

    for attempt in range(1, max_retries + 1):
        try:
            conn = psycopg2.connect(POSTGRES_DSN)
            conn.autocommit = False
            log.info("postgres_connected", dsn=POSTGRES_DSN.split("@")[-1])
            return conn
        except psycopg2.OperationalError as e:
            if attempt == max_retries:
                raise
            log.warn(
                "postgres_connection_failed",
                attempt=attempt,
                max_retries=max_retries,
                error=str(e),
            )
            time.sleep(min(delay * (2 ** (attempt - 1)), 30.0))

    # Unreachable, but satisfies type checker.
    raise RuntimeError("failed to connect to PostgreSQL")


def _connect_redis() -> redis.Redis:
    """Connect to Redis with retry."""
    max_retries = 10
    delay = 2.0

    for attempt in range(1, max_retries + 1):
        try:
            client = redis.from_url(REDIS_URL, decode_responses=True)
            client.ping()
            log.info("redis_connected", url=REDIS_URL)
            return client
        except (redis.ConnectionError, redis.TimeoutError) as e:
            if attempt == max_retries:
                raise
            log.warn(
                "redis_connection_failed",
                attempt=attempt,
                max_retries=max_retries,
                error=str(e),
            )
            time.sleep(min(delay * (2 ** (attempt - 1)), 30.0))

    raise RuntimeError("failed to connect to Redis")


def _batch_insert(
    conn: psycopg2.extensions.connection,
    events: list[dict[str, Any]],
) -> None:
    """Batch insert events into the browser_events table."""
    if not events:
        return

    insert_sql = """
        INSERT INTO browser_events (
            event_id, user_id, device_id, event_time, session_id,
            tab_id, browser_version, country_code, event_type,
            payload, receive_time
        ) VALUES %s
        ON CONFLICT (event_id) DO NOTHING
    """

    values = [
        (
            event.get("event_id"),
            event.get("user_id"),
            event.get("device_id"),
            event.get("event_time"),
            event.get("session_id"),
            event.get("tab_id"),
            event.get("browser_version"),
            event.get("country_code"),
            event.get("event_type"),
            json.dumps(event.get("payload")) if event.get("payload") else None,
            event.get("receive_time"),
        )
        for event in events
    ]

    with conn.cursor() as cur:
        psycopg2.extras.execute_values(cur, insert_sql, values)
    conn.commit()


def _parse_stream_message(message_data: dict[str, str]) -> dict[str, Any]:
    """Parse a Redis Stream message into an event dict."""
    event = dict(message_data)

    # Parse the payload field back from JSON string if present.
    if "payload" in event and event["payload"]:
        try:
            event["payload"] = json.loads(event["payload"])
        except (json.JSONDecodeError, TypeError):
            pass  # Keep as string if not valid JSON.

    return event


def run() -> None:
    """Main consumer loop."""
    global _shutdown

    # Register signal handlers for graceful shutdown.
    signal.signal(signal.SIGINT, _handle_signal)
    signal.signal(signal.SIGTERM, _handle_signal)

    log.info(
        "consumer_starting",
        stream=STREAM_NAME,
        group=CONSUMER_GROUP,
        consumer=CONSUMER_NAME,
        batch_size=BATCH_SIZE,
        block_ms=BLOCK_MS,
    )

    # Connect to dependencies.
    redis_client = _connect_redis()
    pg_conn = _connect_postgres()
    privacy_filter = PrivacyFilter()
    feature_store = FeatureStore(redis_client)

    # Ensure consumer group exists.
    _ensure_consumer_group(redis_client)

    log.info("consumer_ready", consumer=CONSUMER_NAME)

    while not _shutdown:
        try:
            # Read from the stream. Use ">" to read only new messages for this group.
            messages = redis_client.xreadgroup(
                groupname=CONSUMER_GROUP,
                consumername=CONSUMER_NAME,
                streams={STREAM_NAME: ">"},
                count=BATCH_SIZE,
                block=BLOCK_MS,
            )

            if not messages:
                continue

            # messages format: [(stream_name, [(message_id, {field: value}), ...])]
            for stream_name, stream_messages in messages:
                accepted_events: list[dict[str, Any]] = []
                message_ids: list[str] = []

                for message_id, message_data in stream_messages:
                    event = _parse_stream_message(message_data)

                    # Apply privacy filter.
                    filtered_event = privacy_filter.filter(event)
                    if filtered_event is None:
                        # Blocked event type -- ACK but don't store.
                        message_ids.append(message_id)
                        log.debug(
                            "event_blocked",
                            event_type=event.get("event_type"),
                            event_id=event.get("event_id"),
                        )
                        continue

                    accepted_events.append(filtered_event)
                    message_ids.append(message_id)

                # Batch insert accepted events into PostgreSQL.
                if accepted_events:
                    try:
                        _batch_insert(pg_conn, accepted_events)
                        log.info("batch_inserted", count=len(accepted_events))
                    except psycopg2.Error as e:
                        log.error("postgres_insert_failed", error=str(e), count=len(accepted_events))
                        # Reconnect on connection errors.
                        try:
                            pg_conn.rollback()
                        except Exception:
                            pass
                        try:
                            pg_conn.close()
                        except Exception:
                            pass
                        pg_conn = _connect_postgres()
                        # Retry the batch once.
                        try:
                            _batch_insert(pg_conn, accepted_events)
                            log.info("batch_inserted_retry", count=len(accepted_events))
                        except psycopg2.Error as retry_err:
                            log.error(
                                "postgres_insert_retry_failed",
                                error=str(retry_err),
                                count=len(accepted_events),
                            )
                            # Don't ACK -- messages will be redelivered.
                            continue

                    # Update feature store for accepted events.
                    for event in accepted_events:
                        try:
                            user_id = event.get("user_id")
                            if user_id:
                                feature_store.update_purchase_intent(user_id, event)
                        except Exception as e:
                            # Feature store updates are best-effort.
                            log.warn(
                                "feature_store_update_failed",
                                error=str(e),
                                user_id=event.get("user_id"),
                            )

                # ACK all processed messages (both accepted and blocked).
                if message_ids:
                    redis_client.xack(STREAM_NAME, CONSUMER_GROUP, *message_ids)
                    log.debug("messages_acked", count=len(message_ids))

        except (redis.ConnectionError, redis.TimeoutError) as e:
            log.error("redis_connection_lost", error=str(e))
            time.sleep(5.0)
            try:
                redis_client = _connect_redis()
                _ensure_consumer_group(redis_client)
                feature_store = FeatureStore(redis_client)
            except Exception as reconnect_err:
                log.error("redis_reconnect_failed", error=str(reconnect_err))
                time.sleep(10.0)

        except Exception as e:
            log.error("consumer_loop_error", error=str(e), error_type=type(e).__name__)
            time.sleep(1.0)

    # Clean shutdown.
    log.info("consumer_shutting_down", consumer=CONSUMER_NAME)
    try:
        pg_conn.close()
    except Exception:
        pass
    try:
        redis_client.close()
    except Exception:
        pass
    log.info("consumer_stopped")


if __name__ == "__main__":
    run()
