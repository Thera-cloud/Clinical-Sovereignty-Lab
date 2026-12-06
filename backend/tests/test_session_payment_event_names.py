"""Payment events keep their real names instead of being stored as charge_failed."""

from pathlib import Path

from app.services.session_payment_agent import resolve_stored_event

REAL_NAMES = ("invoice_issued", "invoice_reissued", "invoice_voided", "charge_skipped")


def test_real_event_names_are_stored():
    for name in REAL_NAMES:
        stored, err, meta = resolve_stored_event(name, error=None, note="noted")
        assert stored == name
        assert err is None
        assert meta["requested_type"] == name


def test_unknown_event_still_folds_into_charge_failed():
    stored, err, meta = resolve_stored_event("made_up", error="boom", note="")
    assert stored == "charge_failed"
    assert err.startswith("made_up:")
    assert meta["requested_type"] == "made_up"


def test_migration_relabels_mislabeled_rows():
    path = Path(__file__).resolve().parents[1] / "migrations" / "454_session_payment_event_names.sql"
    text = path.read_text(encoding="utf-8")
    for name in REAL_NAMES:
        assert f"'{name}'" in text
    assert "metadata->>'requested_type'" in text
    assert "SET event_type = metadata->>'requested_type'" in text
