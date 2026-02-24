-- ================================================================
-- AI USAGE AGGREGATION (BigQuery equivalent for POC)
-- ================================================================

CREATE TABLE IF NOT EXISTS ai_usage (
    usage_id        TEXT        NOT NULL PRIMARY KEY,
    user_id         TEXT        NOT NULL,
    conversation_id TEXT        NOT NULL,
    task_type       TEXT        NOT NULL,
    model           TEXT        NOT NULL,
    input_tokens    INTEGER     NOT NULL,
    output_tokens   INTEGER     NOT NULL,
    total_tokens    INTEGER     NOT NULL,
    latency_ms      INTEGER     NOT NULL,
    cached          BOOLEAN     NOT NULL,
    cost_micros     BIGINT      NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    country_code    TEXT,
    browser_version TEXT
);

CREATE INDEX IF NOT EXISTS idx_ai_usage_user ON ai_usage (user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_ai_usage_model ON ai_usage (model, created_at DESC);
