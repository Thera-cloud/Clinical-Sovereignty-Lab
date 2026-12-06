-- Real names for invoice and skip events. Prior rows were stored as
-- charge_failed because the name was not on the CHECK list; the true name
-- is in metadata.requested_type. Amounts are not changed.

ALTER TABLE session_payment_events
  DROP CONSTRAINT IF EXISTS session_payment_events_event_type_check;

ALTER TABLE session_payment_events
  ADD CONSTRAINT session_payment_events_event_type_check
  CHECK (event_type = ANY (ARRAY[
    'charge_attempted'::text,
    'charge_succeeded'::text,
    'charge_failed'::text,
    'refund'::text,
    'cancellation'::text,
    'reminder_sent'::text,
    'test_charge_simulated'::text,
    'obligation_created'::text,
    'receipt_issued'::text,
    'invoice_issued'::text,
    'invoice_reissued'::text,
    'invoice_voided'::text,
    'charge_skipped'::text
  ]));

UPDATE session_payment_events
   SET event_type = metadata->>'requested_type'
 WHERE event_type = 'charge_failed'
   AND metadata->>'requested_type' IN (
        'invoice_issued',
        'invoice_reissued',
        'invoice_voided',
        'charge_skipped'
   );
