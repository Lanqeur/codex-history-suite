from __future__ import annotations

import json
from datetime import datetime, timezone

from codex_history.freshness import evaluate_query_coverage, history_freshness
from codex_history import query as query_module
from codex_history.query import main as query_main
from codex_history.schema import connect, initialize


NOW = datetime(2026, 8, 6, 10, 30, tzinfo=timezone.utc)


def _active(*, observed: str = "2026-07-31T02:20:21.756Z") -> dict:
    return {
        "source_generation_id": "generation-test",
        "history_coverage": {
            "source_generation_id": "generation-test",
            "source_scan_started_at": observed,
            "source_snapshot_completed_at": "2026-07-31T02:21:00Z",
            "authority_completed_at": "2026-07-31T02:37:00Z",
            "latest_activity_at": "2026-07-30T06:07:13.980Z",
            "coverage_confidence": "canonical",
            "knowledge_version_id": "coverage-test",
        },
    }


def test_freshness_distinguishes_current_partial_and_historical_windows(
    portable_profile,
):
    config, _codex_home = portable_profile
    freshness = history_freshness(config, active=_active(), now=NOW)
    assert freshness["status"] == "known"
    assert freshness["knowledge_base_is_realtime"] is False
    assert freshness["absence_inference_allowed"] is False

    current = evaluate_query_coverage(freshness, temporal_intent="current")
    assert current["coverage_relation"] == "outside"
    assert current["search_permitted"] is False

    partial = evaluate_query_coverage(freshness, recent="30d")
    assert partial["coverage_relation"] == "partial"
    assert partial["search_permitted"] is True
    assert partial["uncovered_range"]["start"] == freshness["source_observed_through"]

    outside = evaluate_query_coverage(freshness, recent="3d")
    assert outside["coverage_relation"] == "outside"
    assert outside["search_permitted"] is False

    historical = evaluate_query_coverage(
        freshness,
        since="2026-07-20",
        until="2026-07-25",
    )
    assert historical["coverage_relation"] == "covered"
    assert historical["search_permitted"] is True
    assert historical["absence_inference_allowed"] is False

    unbounded = evaluate_query_coverage(
        freshness,
        temporal_intent="historical",
    )
    assert unbounded["coverage_relation"] == "unspecified"
    assert unbounded["status"] == "historical_unbounded"
    assert unbounded["search_permitted"] is True


def test_missing_watermark_suppresses_time_sensitive_search(portable_profile):
    config, _codex_home = portable_profile
    freshness = history_freshness(config, active={}, now=NOW)
    decision = evaluate_query_coverage(freshness, temporal_intent="current")
    assert decision["coverage_relation"] == "unknown"
    assert decision["status"] == "unknown_watermark"
    assert decision["search_permitted"] is False


def test_query_envelope_suppresses_outside_search_and_preserves_legacy_json(
    tmp_path,
    monkeypatch,
    capsys,
):
    database = tmp_path / "history.sqlite3"
    connection = connect(database)
    initialize(connection)
    connection.close()
    freshness = {
        "schema_version": "codex-history-freshness-v1",
        "profile": "test",
        "status": "known",
        "current_time": NOW.isoformat(),
        "source_observed_through": "2026-07-31T02:20:21.756+00:00",
        "latest_activity_at": "2026-07-30T06:07:13.980Z",
        "knowledge_base_is_realtime": False,
        "absence_inference_allowed": False,
    }
    monkeypatch.setenv("CODEX_HISTORY_FRESHNESS", json.dumps(freshness))

    original_search = query_module.search_records

    def unexpected_search(*_args, **_kwargs):
        raise AssertionError("outside coverage must stop before retrieval")

    monkeypatch.setattr(query_module, "search_records", unexpected_search)

    assert query_main(
        [
            "--db",
            str(database),
            "search",
            "current work",
            "--temporal-intent",
            "current",
            "--retrieval",
            "lexical",
            "--envelope",
            "--json",
        ]
    ) == 0
    captured = capsys.readouterr()
    value = json.loads(captured.out)
    assert value["result_status"] == "not_observable"
    assert value["search_executed"] is False
    assert value["result_count"] == 0
    assert value["absence_inference_allowed"] is False
    assert value["freshness"]["source_observed_through"] == (
        freshness["source_observed_through"]
    )
    assert captured.err == ""

    monkeypatch.setattr(query_module, "search_records", original_search)
    assert query_main(
        [
            "--db",
            str(database),
            "search",
            "historical work",
            "--until",
            "2026-07-25",
            "--retrieval",
            "lexical",
            "--json",
        ]
    ) == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out) == []
