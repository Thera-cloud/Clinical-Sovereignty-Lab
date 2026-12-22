-- CoachN approval record for shared lessons. Additive: one new table, no
-- change to wisdom_extractions and no backfill, so rows approved earlier by
-- the automatic job, a coach or an admin never count as CoachN approvals.
--
-- A lesson may reach shared memory only when approved_at is set here, and only
-- approved_text is shared. The original stays in wisdom_extractions.content.

CREATE TABLE IF NOT EXISTS lesson_reviews (
    extraction_id            UUID PRIMARY KEY
                             REFERENCES wisdom_extractions(id) ON DELETE CASCADE,
    explanation              TEXT,
    ai_source                VARCHAR(40),  -- set when the lesson came from an AI account, e.g. 'claude'
    approved_text            TEXT,
    approved_by              VARCHAR(256),
    approved_by_hardware_id  VARCHAR(256),
    approved_at              TIMESTAMPTZ,
    created_at               TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT lesson_reviews_coachn_only CHECK (
        approved_at IS NULL
        OR (
            approved_text IS NOT NULL
            AND approved_by IS NOT DISTINCT FROM 'CoachN'
            AND approved_by_hardware_id IS NOT DISTINCT FROM 'COACH_COACHN_ID'
        )
    )
);

CREATE INDEX IF NOT EXISTS idx_lesson_reviews_approved_at
    ON lesson_reviews(approved_at)
    WHERE approved_at IS NOT NULL;
