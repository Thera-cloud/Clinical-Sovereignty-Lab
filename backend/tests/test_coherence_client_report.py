"""Offline checks for the client coherence report helpers."""

import os

os.environ.setdefault("JWT_SECRET", "test-only-not-a-real-secret-0123456789abcdef")

from app.routers.coherence_api import (
    _build_report_from_vault,
    _collapse_identical_history,
    _history_span,
    _range_insight,
)
from app.services.nate_commitment_extractor import (
    heuristic_prefilter,
    is_operational_probe_text,
)


def test_collapse_identical_heartbeat_rows():
    history = [
        {"timestamp": "2026-12-01T10:00:00", "C_emo": 0.351, "GAP": 0.14, "Quantum": 0.43},
        {"timestamp": "2026-12-01T10:00:02", "C_emo": 0.351, "GAP": 0.14, "Quantum": 0.43},
        {"timestamp": "2026-12-02T10:00:00", "C_emo": 0.42, "GAP": 0.11, "Quantum": 0.48},
    ]
    collapsed = _collapse_identical_history(history)
    assert len(collapsed) == 2
    assert collapsed[0]["timestamp"] == "2026-12-01T10:00:02"
    assert _history_span(collapsed) > 0.02


def test_vault_report_filters_range_and_builds_insight():
    metrics = {
        "nevedal_state": {
            "C_emo": 0.61,
            "GAP": 0.12,
            "Quantum": 0.55,
            "mood_current": "calm",
            "session_count": 4,
        },
        "history": [
            {"timestamp": "2026-12-01 09:00:00", "C_emo": 0.40, "GAP": 0.20, "Quantum": 0.44, "mood": "sad"},
            {"timestamp": "2026-12-08 09:00:00", "C_emo": 0.52, "GAP": 0.16, "Quantum": 0.50, "mood": "calm"},
            {"timestamp": "2026-12-20 09:00:00", "C_emo": 0.61, "GAP": 0.12, "Quantum": 0.55, "mood": "calm"},
        ],
    }
    report = _build_report_from_vault(metrics, "2026-12-08", "2026-12-20")
    assert report["current"]["C_emo"] == 0.61
    assert report["current"]["session_count"] == 4
    assert len(report["trends"]["C_emo"]["values"]) == 2
    assert report["insight"]["points"] == 2
    assert "readings" in report["insight"]["summary"]
    assert report["history"][0]["C_emo"] == 0.52


def test_range_insight_needs_two_points():
    insight = _range_insight("2026-12-01", "2026-12-07", [0.4])
    assert insight["trend"] == "not_enough_data"
    assert insight["points"] == 1


def test_operational_smoke_text_is_not_a_client_commitment():
    probe = "I am going to therapy next Tuesday afternoon for Phase 5a prod smoke."
    assert is_operational_probe_text(probe) is True
    assert heuristic_prefilter(probe) is False
    assert heuristic_prefilter("I'm going to therapy next Tuesday") is True
