-- AI dependent session monitor.
-- Emails carry only the event, tokens left, and a signed link.
-- summary and key_points stay in this table and open after sign-in.

CREATE TABLE IF NOT EXISTS ai_session_cursors (
    dependent_username TEXT PRIMARY KEY,
    last_history_id    BIGINT NOT NULL DEFAULT 0,
    bootstrapped_at    TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS ai_chat_sessions (
    id                   TEXT PRIMARY KEY,
    dependent_username   TEXT NOT NULL,
    hoh_username         TEXT NOT NULL DEFAULT '',
    started_at           TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    ended_at             TIMESTAMPTZ,
    end_reason           TEXT,
    last_activity_at     TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    history_at_start     BIGINT NOT NULL DEFAULT 0,
    history_high_water   BIGINT NOT NULL DEFAULT 0,
    tokens_left_at_start INTEGER,
    tokens_left_at_end   INTEGER,
    start_notified_at    TIMESTAMPTZ,
    end_notified_at      TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS idx_ai_chat_sessions_open
    ON ai_chat_sessions (dependent_username)
    WHERE ended_at IS NULL;

CREATE TABLE IF NOT EXISTS ai_session_notices (
    id                  TEXT PRIMARY KEY,
    dependent_username  TEXT NOT NULL,
    hoh_username        TEXT NOT NULL DEFAULT '',
    notice_type         TEXT NOT NULL,
    session_id          TEXT,
    tokens_left         INTEGER,
    summary             TEXT NOT NULL DEFAULT '',
    key_points          JSONB NOT NULL DEFAULT '[]'::jsonb,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_ai_session_notices_dep
    ON ai_session_notices (dependent_username, notice_type, created_at DESC);
