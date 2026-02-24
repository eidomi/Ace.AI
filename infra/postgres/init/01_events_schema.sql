-- ================================================================
-- BROWSER EVENTS (BigQuery equivalent for POC)
-- ================================================================

CREATE TABLE IF NOT EXISTS browser_events (
    event_id        TEXT        NOT NULL PRIMARY KEY,
    user_id         TEXT        NOT NULL,
    device_id       TEXT        NOT NULL,
    event_time      TIMESTAMPTZ NOT NULL,
    receive_time    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    session_id      TEXT        NOT NULL,
    tab_id          TEXT,
    browser_version TEXT,
    country_code    TEXT,
    city            TEXT,
    event_type      TEXT        NOT NULL,

    -- Raw payload (JSONB for POC; production Flink flattens into typed columns)
    payload         JSONB,

    -- Flattened payload fields (NULL for non-applicable types)
    url             TEXT,
    title           TEXT,
    referrer        TEXT,
    load_time_ms    INTEGER,
    scroll_depth    REAL,

    search_query    TEXT,
    search_engine   TEXT,
    clicked_position INTEGER,

    conversation_id TEXT,
    task_type       TEXT,
    model           TEXT,
    input_tokens    INTEGER,
    output_tokens   INTEGER,
    latency_ms      INTEGER,
    cached          BOOLEAN,

    nav_from        TEXT,
    nav_to          TEXT,
    nav_trigger     TEXT,

    perf_metric     TEXT,
    perf_value      REAL,

    ad_id           TEXT,
    campaign_id     TEXT,
    placement       TEXT,
    ad_action       TEXT,
    revenue_micros  BIGINT,
    cost_micros     BIGINT
);

CREATE INDEX IF NOT EXISTS idx_events_user_time ON browser_events (user_id, event_time DESC);
CREATE INDEX IF NOT EXISTS idx_events_type_time ON browser_events (event_type, event_time DESC);
CREATE INDEX IF NOT EXISTS idx_events_session ON browser_events (session_id);
