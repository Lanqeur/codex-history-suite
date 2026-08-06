from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping

from .config import ProfileConfig


FRESHNESS_SCHEMA = "codex-history-freshness-v1"
COVERAGE_DECISION_SCHEMA = "codex-history-coverage-decision-v1"


def _as_utc(value: str, *, end_of_day: bool = False) -> datetime:
    text = value.strip()
    if text.casefold() == "now":
        return datetime.now(timezone.utc)
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        suffix = "T23:59:59.999999+00:00" if end_of_day else "T00:00:00+00:00"
        text += suffix
    parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _iso(value: datetime | None) -> str | None:
    return value.isoformat(timespec="milliseconds") if value else None


def _relative_start(value: str, now: datetime) -> datetime:
    match = re.fullmatch(r"(\d+)([hdwmy])", value.strip().lower())
    if not match:
        raise SystemExit("--recent must look like 12h, 30d, 8w, 6m, or 1y")
    count, unit = int(match.group(1)), match.group(2)
    days = {"d": 1, "w": 7, "m": 30, "y": 365}.get(unit)
    delta = timedelta(hours=count) if unit == "h" else timedelta(days=count * days)
    return now - delta


def history_freshness(
    config: ProfileConfig,
    *,
    active: Mapping[str, Any] | None,
    now: datetime | None = None,
) -> dict[str, Any]:
    current = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    coverage = active.get("history_coverage") if active else None
    coverage = coverage if isinstance(coverage, Mapping) else {}
    observed_text = str(coverage.get("source_scan_started_at") or "")
    observed = _as_utc(observed_text) if observed_text else None
    clock_skew = bool(observed and observed > current)
    lag = int(max(0.0, (current - observed).total_seconds())) if observed else None
    status = "clock_skew" if clock_skew else ("known" if observed else "unknown")
    return {
        "schema_version": FRESHNESS_SCHEMA,
        "profile": config.name,
        "status": status,
        "current_time": _iso(current),
        "source_observed_through": _iso(observed),
        "source_observation_basis": (
            "source_scan_started_at" if observed else "unavailable"
        ),
        "latest_activity_at": coverage.get("latest_activity_at"),
        "source_snapshot_completed_at": coverage.get(
            "source_snapshot_completed_at"
        ),
        "authority_completed_at": coverage.get("authority_completed_at"),
        "coverage_confidence": coverage.get("coverage_confidence", "unknown"),
        "knowledge_version_id": coverage.get("knowledge_version_id", ""),
        "source_generation_id": coverage.get("source_generation_id", ""),
        "unobserved_duration_seconds": lag,
        "clock_skew_detected": clock_skew,
        "knowledge_base_is_realtime": False,
        "absence_inference_allowed": False,
        "negative_inference_policy": "never_from_search_results_alone",
    }


def evaluate_query_coverage(
    freshness: Mapping[str, Any],
    *,
    since: str = "",
    until: str = "",
    recent: str = "",
    as_of: str = "",
    temporal_intent: str = "",
) -> dict[str, Any]:
    current_text = str(freshness.get("current_time") or "")
    current = _as_utc(current_text) if current_text else datetime.now(timezone.utc)
    observed_text = str(freshness.get("source_observed_through") or "")
    observed = _as_utc(observed_text) if observed_text else None

    if temporal_intent == "current" and (since or until or recent or as_of):
        raise SystemExit(
            "--temporal-intent current cannot be combined with --since, "
            "--until, --recent, or --as-of"
        )
    if as_of and (since or until or recent):
        raise SystemExit(
            "--as-of cannot be combined with --since, --until, or --recent"
        )

    start: datetime | None = None
    end: datetime | None = None
    basis = "unspecified"
    if temporal_intent == "current":
        start = end = current
        basis = "temporal_intent_current"
    elif recent:
        start, end = _relative_start(recent, current), current
        basis = "recent"
    elif as_of:
        end = _as_utc(
            as_of,
            end_of_day=bool(
                re.fullmatch(r"\d{4}-\d{2}-\d{2}", as_of.strip())
            ),
        )
        start = end
        basis = "as_of"
    elif since or until:
        start = _as_utc(since) if since else None
        end = (
            _as_utc(
                until,
                end_of_day=bool(re.fullmatch(r"\d{4}-\d{2}-\d{2}", until.strip())),
            )
            if until
            else current
        )
        basis = "explicit_range"

    if start and end and start > end:
        raise SystemExit("query time range starts after it ends")

    if end is None:
        relation = "unspecified"
        status = (
            "historical_unbounded"
            if temporal_intent == "historical"
            else "temporal_intent_unspecified"
        )
        permitted = True
        reason = (
            "The caller declared historical retrieval without a bounded time range."
            if temporal_intent == "historical"
            else "The caller did not declare a current point or bounded time range."
        )
    elif observed is None or freshness.get("clock_skew_detected"):
        relation = "unknown"
        status = "unknown_watermark"
        permitted = False
        reason = (
            "The library has no reliable source observation watermark or its "
            "clock is ahead of the current runtime."
        )
    elif end <= observed:
        relation = "covered"
        status = "observable"
        permitted = True
        reason = "The requested time lies within the source observation watermark."
    elif start is not None and start >= observed:
        relation = "outside"
        status = "not_observable"
        permitted = False
        reason = "The requested time lies after the source observation watermark."
    else:
        relation = "partial"
        status = "partially_observable"
        permitted = True
        reason = "Only the portion through the source observation watermark is available."

    requested_range = {"start": _iso(start), "end": _iso(end)}
    covered_range = None
    uncovered_range = None
    if observed and end:
        if relation == "partial":
            covered_range = {"start": _iso(start), "end": _iso(observed)}
            uncovered_range = {"start": _iso(observed), "end": _iso(end)}
        elif relation == "outside":
            uncovered_range = {"start": _iso(start), "end": _iso(end)}

    return {
        "schema_version": COVERAGE_DECISION_SCHEMA,
        "status": status,
        "coverage_relation": relation,
        "temporal_basis": basis,
        "temporal_intent": temporal_intent or "unspecified",
        "requested_range": requested_range,
        "source_observed_through": freshness.get("source_observed_through"),
        "covered_range": covered_range,
        "uncovered_range": uncovered_range,
        "search_permitted": permitted,
        "absence_inference_allowed": False,
        "reason": reason,
    }


def query_result_status(
    decision: Mapping[str, Any], *, result_count: int, search_executed: bool
) -> str:
    if not search_executed:
        return str(decision.get("status") or "not_observable")
    if decision.get("coverage_relation") == "partial":
        return "partially_observable"
    return "ok" if result_count else "not_found"


def freshness_notice(freshness: Mapping[str, Any]) -> str:
    return (
        "Codex History freshness: current="
        f"{freshness.get('current_time') or 'unknown'}; "
        "sources_observed_through="
        f"{freshness.get('source_observed_through') or 'unknown'}; "
        "latest_activity="
        f"{freshness.get('latest_activity_at') or 'unknown'}; realtime=false; "
        "empty_search_proves_absence=false"
    )
