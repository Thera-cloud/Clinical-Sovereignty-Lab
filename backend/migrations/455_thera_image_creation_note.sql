-- Theraworld creation note, written when the image is made.
-- The live writer also stores the same sentence in crystal_domains_used,
-- so a panel still keeps its note if this column is not applied yet.
ALTER TABLE sse_panel_log ADD COLUMN IF NOT EXISTS creation_note TEXT;

UPDATE sse_panel_log
   SET creation_note = crystal_domains_used->>'creation_note'
 WHERE creation_note IS NULL
   AND jsonb_typeof(crystal_domains_used) = 'object'
   AND COALESCE(crystal_domains_used->>'creation_note', '') <> '';
