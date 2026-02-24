-- ================================================================
-- USER SESSIONS (BigQuery equivalent for POC)
-- ================================================================

CREATE TABLE IF NOT EXISTS user_sessions (
    session_id           TEXT        NOT NULL PRIMARY KEY,
    user_id              TEXT        NOT NULL,
    device_id            TEXT        NOT NULL,
    session_start        TIMESTAMPTZ NOT NULL,
    session_end          TIMESTAMPTZ,
    duration_sec         INTEGER,
    event_count          INTEGER     NOT NULL DEFAULT 0,
    page_view_count      INTEGER     NOT NULL DEFAULT 0,
    search_count         INTEGER     NOT NULL DEFAULT 0,
    ai_interaction_count INTEGER     NOT NULL DEFAULT 0,
    ad_click_count       INTEGER     NOT NULL DEFAULT 0,
    total_input_tokens   INTEGER     NOT NULL DEFAULT 0,
    total_output_tokens  INTEGER     NOT NULL DEFAULT 0,
    total_revenue_micros BIGINT      NOT NULL DEFAULT 0,
    country_code         TEXT,
    browser_version      TEXT,
    entry_url            TEXT,
    exit_url             TEXT,
    entry_referrer       TEXT
);

CREATE INDEX IF NOT EXISTS idx_sessions_user ON user_sessions (user_id, session_start DESC);
