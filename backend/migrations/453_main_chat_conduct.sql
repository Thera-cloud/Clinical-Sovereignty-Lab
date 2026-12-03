-- Session cards beside the standing request. Identity stays on main_chat_stride_state.
-- Additive only. No change to existing columns.

CREATE TABLE IF NOT EXISTS main_chat_conduct_card (
    username    TEXT NOT NULL,
    kind        TEXT NOT NULL,
    body        TEXT NOT NULL DEFAULT '',
    confirmed   BOOLEAN NOT NULL DEFAULT FALSE,
    session_id  TEXT NOT NULL DEFAULT '',
    expires_at  TIMESTAMPTZ,
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (username, kind),
    CONSTRAINT main_chat_conduct_card_kind
        CHECK (kind IN ('role', 'subject', 'circumstance'))
);

CREATE INDEX IF NOT EXISTS idx_main_chat_conduct_card_expires
    ON main_chat_conduct_card (expires_at);
