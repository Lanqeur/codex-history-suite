from __future__ import annotations

import hashlib
import json
import sqlite3
from types import SimpleNamespace
from typing import Any

from .knowledge import (
    MAX_DETERMINISTIC_ASSET_CHARS,
    _insert_record,
    _turn_text,
    deterministic_asset_claim,
    history_retrieval_turn,
    history_user_assertion_eligible,
    supersede_noncanonical_overviews,
)
from .util import canonical_json, stable_id, utc_now


LEGACY_DERIVED_ASSET = "deterministic-asset-classifier-v1"
OVERPROMOTED_DERIVED_ASSET = "deterministic-user-signal-v2"
ATOMIC_DERIVED_ASSET = "deterministic-user-signal-v3"
ATOMIC_PROMOTION_POLICY = "atomic-user-claim-v1"
INCREMENTAL_LEDGER_METHOD = "incremental-ledger-v1"
REPAIR_SCHEMA_VERSION = "codex-history-pollution-repair-v2"
DIRTY_RECORDS_TABLE = "pollution_repair_dirty_records"


def _metadata(value: str) -> dict[str, Any]:
    try:
        result = json.loads(value)
    except (TypeError, json.JSONDecodeError):
        return {}
    return result if isinstance(result, dict) else {}


def _asset_scope_density(
    connection: sqlite3.Connection, derived_by: str
) -> dict[str, Any]:
    rows = connection.execute(
        "SELECT scope_id,COUNT(*) AS records,COALESCE(SUM(length(text)),0) AS chars "
        "FROM knowledge WHERE tier='asset' "
        "AND json_extract(metadata_json,'$.derived_by')=? "
        "GROUP BY scope_id ORDER BY chars DESC,scope_id",
        (derived_by,),
    ).fetchall()
    total_chars = sum(int(row["chars"]) for row in rows)
    return {
        "max_scope_id": str(rows[0]["scope_id"]) if rows else "",
        "max_scope_records": int(rows[0]["records"]) if rows else 0,
        "max_scope_text_chars": int(rows[0]["chars"]) if rows else 0,
        "max_scope_text_share": (
            round(int(rows[0]["chars"]) / total_chars, 6)
            if rows and total_chars
            else 0.0
        ),
    }


def pollution_audit(connection: sqlite3.Connection) -> dict[str, Any]:
    asset = connection.execute(
        "SELECT COUNT(*),COALESCE(SUM(length(text)),0),"
        "COUNT(DISTINCT json_extract(metadata_json,'$.event_id')) "
        "FROM knowledge WHERE tier='asset' "
        "AND json_extract(metadata_json,'$.derived_by')=?",
        (LEGACY_DERIVED_ASSET,),
    ).fetchone()
    tool_assets = connection.execute(
        "SELECT COUNT(*),COALESCE(SUM(length(k.text)),0) FROM knowledge k "
        "JOIN canonical_events c "
        "ON c.event_id=json_extract(k.metadata_json,'$.event_id') "
        "WHERE k.tier='asset' AND c.role IN ('tool_call','tool_output') "
        "AND json_extract(k.metadata_json,'$.derived_by')=?",
        (LEGACY_DERIVED_ASSET,),
    ).fetchone()
    overpromoted = connection.execute(
        "SELECT COUNT(*),COALESCE(SUM(length(k.text)),0),"
        "COUNT(DISTINCT json_extract(k.metadata_json,'$.event_id')),"
        "COUNT(DISTINCT k.scope_id) FROM knowledge k WHERE k.tier='asset' "
        "AND json_extract(k.metadata_json,'$.derived_by')=?",
        (OVERPROMOTED_DERIVED_ASSET,),
    ).fetchone()
    overpromoted_non_user = connection.execute(
        "SELECT COUNT(*) FROM knowledge k JOIN canonical_events c "
        "ON c.event_id=json_extract(k.metadata_json,'$.event_id') "
        "WHERE k.tier='asset' AND json_extract(k.metadata_json,'$.derived_by')=? "
        "AND c.role!='user'",
        (OVERPROMOTED_DERIVED_ASSET,),
    ).fetchone()[0]
    overpromoted_internal = connection.execute(
        "SELECT COUNT(*) FROM knowledge k WHERE k.tier='asset' "
        "AND json_extract(k.metadata_json,'$.derived_by')=? AND ("
        "lower(k.text) LIKE '%<codex_internal_context%' OR "
        "lower(k.text) LIKE '%<environment_context%' OR "
        "lower(k.text) LIKE '%<permissions instructions%')",
        (OVERPROMOTED_DERIVED_ASSET,),
    ).fetchone()[0]
    overpromoted_multi = connection.execute(
        "SELECT COUNT(*),COALESCE(SUM(records-1),0) FROM ("
        "SELECT json_extract(metadata_json,'$.event_id') AS event_id,"
        "COUNT(*) AS records FROM knowledge WHERE tier='asset' "
        "AND json_extract(metadata_json,'$.derived_by')=? "
        "GROUP BY event_id HAVING COUNT(*)>1)",
        (OVERPROMOTED_DERIVED_ASSET,),
    ).fetchone()
    atomic_invalid = connection.execute(
        "SELECT COUNT(*) FROM knowledge k LEFT JOIN canonical_events c "
        "ON c.event_id=json_extract(k.metadata_json,'$.event_id') "
        "WHERE k.tier='asset' AND json_extract(k.metadata_json,'$.derived_by')=? "
        "AND (c.role IS NULL OR c.role!='user' OR length(k.text)>? "
        "OR COALESCE(json_extract(k.metadata_json,'$.promotion_policy'),'')!=? "
        "OR lower(k.text) LIKE '%<codex_internal_context%' "
        "OR lower(k.text) LIKE '%<environment_context%')",
        (
            ATOMIC_DERIVED_ASSET,
            MAX_DETERMINISTIC_ASSET_CHARS,
            ATOMIC_PROMOTION_POLICY,
        ),
    ).fetchone()[0]
    atomic_multi = connection.execute(
        "SELECT COUNT(*) FROM (SELECT json_extract(metadata_json,'$.event_id') AS event_id "
        "FROM knowledge WHERE tier='asset' "
        "AND json_extract(metadata_json,'$.derived_by')=? "
        "GROUP BY event_id HAVING COUNT(*)>1)",
        (ATOMIC_DERIVED_ASSET,),
    ).fetchone()[0]
    atomic = connection.execute(
        "SELECT COUNT(*),COALESCE(SUM(length(text)),0),"
        "COUNT(DISTINCT json_extract(metadata_json,'$.event_id')),"
        "COUNT(DISTINCT scope_id) FROM knowledge WHERE tier='asset' "
        "AND json_extract(metadata_json,'$.derived_by')=?",
        (ATOMIC_DERIVED_ASSET,),
    ).fetchone()
    ledgers = connection.execute(
        "SELECT COUNT(*),COALESCE(SUM(length(text)),0),COUNT(DISTINCT scope_id) "
        "FROM knowledge WHERE tier='ledger' "
        "AND json_extract(metadata_json,'$.method')=? "
        "AND COALESCE(json_extract(metadata_json,'$.promotion_policy'),'')!='evidence-fence-v1'",
        (INCREMENTAL_LEDGER_METHOD,),
    ).fetchone()
    fact_blocks = connection.execute(
        "SELECT COUNT(*),COALESCE(SUM(length(text)),0) FROM knowledge "
        "WHERE tier='fact_block' "
        "AND COALESCE(json_extract(metadata_json,'$.incremental_append'),0)=1"
    ).fetchone()
    explicitly_quarantined = connection.execute(
        "SELECT COUNT(*) FROM knowledge "
        "WHERE COALESCE(json_extract(metadata_json,'$.promotion_eligible'),1)=0"
    ).fetchone()[0]
    duplicate_overviews = connection.execute(
        "SELECT COUNT(*),COUNT(DISTINCT old.scope_id) FROM knowledge old "
        "WHERE old.tier='overview' AND old.valid_to IS NULL AND EXISTS("
        "SELECT 1 FROM knowledge current WHERE current.scope_id=old.scope_id "
        "AND current.tier='overview' AND current.valid_to IS NULL "
        "AND current.source_locator LIKE 'model-summary:%' "
        "AND current.record_id!=old.record_id)"
    ).fetchone()
    return {
        "schema_version": REPAIR_SCHEMA_VERSION,
        "created_at": utc_now(),
        "legacy_derived_assets": {
            "records": int(asset[0]),
            "text_chars": int(asset[1]),
            "source_events": int(asset[2]),
            "tool_records": int(tool_assets[0]),
            "tool_text_chars": int(tool_assets[1]),
        },
        "overpromoted_user_assets": {
            "records": int(overpromoted[0]),
            "text_chars": int(overpromoted[1]),
            "source_events": int(overpromoted[2]),
            "scopes": int(overpromoted[3]),
            "non_user_records": int(overpromoted_non_user),
            "internal_context_records": int(overpromoted_internal),
            "multi_asset_events": int(overpromoted_multi[0]),
            "duplicate_category_records": int(overpromoted_multi[1]),
            **_asset_scope_density(connection, OVERPROMOTED_DERIVED_ASSET),
        },
        "atomic_user_assets": {
            "records": int(atomic[0]),
            "text_chars": int(atomic[1]),
            "source_events": int(atomic[2]),
            "scopes": int(atomic[3]),
            "invalid_records": int(atomic_invalid),
            "multi_asset_events": int(atomic_multi),
            **_asset_scope_density(connection, ATOMIC_DERIVED_ASSET),
        },
        "incremental_ledgers": {
            "records": int(ledgers[0]),
            "text_chars": int(ledgers[1]),
            "scopes": int(ledgers[2]),
        },
        "incremental_fact_blocks": {
            "records": int(fact_blocks[0]),
            "text_chars": int(fact_blocks[1]),
        },
        "explicitly_quarantined_records": int(explicitly_quarantined),
        "current_overview_duplicates": {
            "records": int(duplicate_overviews[0]),
            "scopes": int(duplicate_overviews[1]),
        },
        "repair_required": bool(
            asset[0]
            or overpromoted[0]
            or atomic_invalid
            or atomic_multi
            or ledgers[0]
            or duplicate_overviews[0]
        ),
    }


def atomic_asset_only_repair(audit: dict[str, Any]) -> bool:
    return bool(
        audit["overpromoted_user_assets"]["records"]
        and not audit["legacy_derived_assets"]["records"]
        and not audit["incremental_ledgers"]["records"]
        and not audit["current_overview_duplicates"]["records"]
        and not audit["atomic_user_assets"]["invalid_records"]
        and not audit["atomic_user_assets"]["multi_asset_events"]
    )


def _protected_authority_fingerprint(
    connection: sqlite3.Connection,
) -> dict[str, Any]:
    digest = hashlib.sha256()
    counts: dict[str, int] = {}
    queries = {
        "source_authority": (
            "SELECT source_id,content_sha256,snapshot_content_sha256,line_count,"
            "source_state FROM source_files ORDER BY source_id"
        ),
        "thread_authority": (
            "SELECT thread_id,source_id,line_count,event_count,turn_count,"
            "first_activity_at,last_activity_at FROM threads ORDER BY thread_id"
        ),
        "overview_knowledge": (
            "SELECT record_id,text,status,status_group,evidence_refs_json,metadata_json,"
            "valid_from,valid_to FROM knowledge WHERE tier='overview' "
            "ORDER BY record_id"
        ),
    }
    for name, statement in queries.items():
        count = 0
        digest.update(name.encode("utf-8"))
        for row in connection.execute(statement):
            digest.update(
                canonical_json([row[index] for index in range(len(row))]).encode(
                    "utf-8"
                )
            )
            digest.update(b"\n")
            count += 1
        counts[name] = count
    aggregates = {
        "evidence": connection.execute(
            "SELECT COUNT(*),COALESCE(SUM(evidence_chars),0),"
            "COALESCE(SUM(occurrence_count),0),MIN(first_occurred_at),"
            "MAX(last_occurred_at) FROM evidence"
        ).fetchone(),
        "evidence_occurrences": connection.execute(
            "SELECT COUNT(*),COUNT(DISTINCT evidence_id),COUNT(DISTINCT thread_id),"
            "COALESCE(SUM(position),0),MIN(occurred_start_at),MAX(occurred_end_at) "
            "FROM evidence_occurrences"
        ).fetchone(),
        "core_knowledge": connection.execute(
            "SELECT COUNT(*),COUNT(DISTINCT scope_id),COALESCE(SUM(evidence_count),0),"
            "MIN(occurred_start_at),MAX(occurred_end_at) FROM knowledge WHERE tier='core'"
        ).fetchone(),
    }
    aggregate_values = {
        name: [row[index] for index in range(len(row))]
        for name, row in aggregates.items()
    }
    digest.update(canonical_json(aggregate_values).encode("utf-8"))
    return {
        "sha256": digest.hexdigest(),
        "counts": counts,
        "aggregates": aggregate_values,
    }


def _turn_events(
    connection: sqlite3.Connection, turn_id: str
) -> list[SimpleNamespace]:
    return [
        SimpleNamespace(**dict(row))
        for row in connection.execute(
            "SELECT event_id,role,text,tool_name,call_id FROM canonical_events "
            "WHERE turn_id=? ORDER BY line_no",
            (turn_id,),
        )
    ]


def _refresh_incremental_fact_blocks(
    connection: sqlite3.Connection, *, build_id: str, reset_model_consolidation: bool
) -> dict[str, Any]:
    rows = connection.execute(
        "SELECT record_id,category,status,status_group,metadata_json FROM knowledge "
        "WHERE tier='fact_block' "
        "AND COALESCE(json_extract(metadata_json,'$.incremental_append'),0)=1 "
        "ORDER BY record_id"
    ).fetchall()
    retrieval_echoes = 0
    filtered_outputs = 0
    eligible = 0
    affected_threads: set[str] = set()
    for row in rows:
        metadata = _metadata(str(row["metadata_json"]))
        turn_id = str(metadata.get("turn_id") or "")
        events = _turn_events(connection, turn_id) if turn_id else []
        retrieval_echo, filtered_event_ids = history_retrieval_turn(events)
        turn = connection.execute(
            "SELECT user_text,assistant_text FROM turns WHERE turn_id=?",
            (turn_id,),
        ).fetchone()
        user_assertion_only = bool(
            turn
            and history_user_assertion_eligible(
                str(turn["user_text"]), retrieval_echo
            )
        )
        if filtered_event_ids or retrieval_echo:
            if turn:
                text = _turn_text(
                    SimpleNamespace(
                        user_text=str(turn["user_text"]),
                        assistant_text=str(turn["assistant_text"]),
                    ),
                    events,
                )
                connection.execute(
                    "UPDATE knowledge SET text=?,category=?,status=?,status_group=? "
                    "WHERE record_id=?",
                    (
                        text,
                        (
                            "user_context"
                            if user_assertion_only
                            else (
                                "retrieval_query"
                                if retrieval_echo
                                else str(row["category"])
                            )
                        ),
                        "stated_intent" if retrieval_echo else str(row["status"]),
                        "planned" if retrieval_echo else str(row["status_group"]),
                        row["record_id"],
                    ),
                )
            filtered_outputs += len(filtered_event_ids)
        metadata["retrieval_echo"] = retrieval_echo
        metadata["retrieval_echo_event_ids"] = sorted(filtered_event_ids)
        metadata["history_user_assertion_only"] = user_assertion_only
        metadata["promotion_eligible"] = not retrieval_echo or user_assertion_only
        metadata["pollution_repair_build_id"] = build_id
        if reset_model_consolidation:
            metadata.pop("model_consolidated_at", None)
        if retrieval_echo and not user_assertion_only:
            retrieval_echoes += 1
            if reset_model_consolidation:
                metadata["model_consolidated_build_id"] = build_id
        else:
            eligible += 1
            if reset_model_consolidation:
                metadata.pop("model_consolidated_build_id", None)
                scope = connection.execute(
                    "SELECT scope_id FROM knowledge WHERE record_id=?", (row["record_id"],)
                ).fetchone()
                if scope:
                    affected_threads.add(str(scope[0]))
        connection.execute(
            "UPDATE knowledge SET metadata_json=?,indexed_at=? WHERE record_id=?",
            (canonical_json(metadata), utc_now(), row["record_id"]),
        )
    return {
        "fact_blocks": len(rows),
        "eligible_fact_blocks": eligible,
        "retrieval_echo_fact_blocks": retrieval_echoes,
        "filtered_history_events": filtered_outputs,
        "eligible_thread_scopes": sorted(affected_threads),
    }


def _normalize_current_overviews(
    connection: sqlite3.Connection, *, build_id: str
) -> dict[str, Any]:
    rows = connection.execute(
        "SELECT scope_id,record_id FROM knowledge WHERE tier='overview' "
        "AND valid_to IS NULL AND source_locator LIKE 'model-summary:%' "
        "ORDER BY asserted_at DESC,record_id"
    ).fetchall()
    normalized_scopes: list[str] = []
    superseded: list[str] = []
    seen: set[str] = set()
    for row in rows:
        scope_id = str(row["scope_id"])
        if scope_id in seen:
            continue
        seen.add(scope_id)
        record_ids = supersede_noncanonical_overviews(
            connection,
            scope_id=scope_id,
            current_record_id=str(row["record_id"]),
            build_id=build_id,
        )
        if record_ids:
            normalized_scopes.append(scope_id)
            superseded.extend(record_ids)
    return {
        "normalized_overview_scopes": normalized_scopes,
        "superseded_overview_records": superseded,
    }


def _atomic_asset_rebuild_sources(
    connection: sqlite3.Connection,
) -> list[dict[str, Any]]:
    rows = connection.execute(
        "SELECT a.metadata_json AS asset_metadata,c.event_id,c.role,c.text,"
        "a.scope_id,a.scope_type,a.scope_title,a.status,a.status_group,"
        "a.evidence_refs_json,a.source_path,a.source_locator,a.confidence,"
        "a.occurred_start_at,a.occurred_end_at "
        "FROM knowledge a JOIN canonical_events c "
        "ON c.event_id=json_extract(a.metadata_json,'$.event_id') "
        "WHERE a.tier='asset' AND ("
        "json_extract(a.metadata_json,'$.derived_by')=? OR ("
        "json_extract(a.metadata_json,'$.derived_by')=? AND ("
        "c.role!='user' OR length(a.text)>? "
        "OR COALESCE(json_extract(a.metadata_json,'$.promotion_policy'),'')!=? "
        "OR lower(a.text) LIKE '%<codex_internal_context%' "
        "OR lower(a.text) LIKE '%<environment_context%' OR c.event_id IN ("
        "SELECT json_extract(metadata_json,'$.event_id') FROM knowledge "
        "WHERE tier='asset' AND json_extract(metadata_json,'$.derived_by')=? "
        "GROUP BY json_extract(metadata_json,'$.event_id') HAVING COUNT(*)>1)))) "
        "ORDER BY c.event_id,a.record_id",
        (
            OVERPROMOTED_DERIVED_ASSET,
            ATOMIC_DERIVED_ASSET,
            MAX_DETERMINISTIC_ASSET_CHARS,
            ATOMIC_PROMOTION_POLICY,
            ATOMIC_DERIVED_ASSET,
        ),
    ).fetchall()
    sources: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for row in rows:
        key = (str(row["scope_id"]), str(row["event_id"]))
        if key in seen:
            continue
        seen.add(key)
        sources.append(dict(row))
    return sources


def _rebuild_atomic_user_assets(
    connection: sqlite3.Connection,
    *,
    sources: list[dict[str, Any]],
    build_id: str,
) -> dict[str, Any]:
    inserted = 0
    skipped = 0
    text_chars = 0
    scopes: set[str] = set()
    for source in sources:
        claim = deterministic_asset_claim(
            SimpleNamespace(role=str(source["role"]), text=str(source["text"]))
        )
        if not claim:
            skipped += 1
            continue
        asset_type, asset_text = claim
        old_metadata = _metadata(str(source["asset_metadata"]))
        metadata = {
            "derived_by": ATOMIC_DERIVED_ASSET,
            "promotion_policy": ATOMIC_PROMOTION_POLICY,
            "event_id": str(source["event_id"]),
            "retrieval_eligible": True,
            "pollution_repair_build_id": build_id,
        }
        for key in ("incremental_append", "ingest_build_id"):
            if key in old_metadata:
                metadata[key] = old_metadata[key]
        _insert_record(
            connection,
            record_id=stable_id(
                "record",
                "asset",
                asset_type,
                str(source["scope_id"]),
                str(source["event_id"]),
            ),
            tier="asset",
            asset_type=asset_type,
            scope_id=str(source["scope_id"]),
            scope_type=str(source["scope_type"]),
            scope_title=str(source["scope_title"]),
            category=asset_type,
            text=asset_text,
            status=str(source["status"]),
            status_group=str(source["status_group"]),
            evidence_refs=list(json.loads(str(source["evidence_refs_json"]))),
            source_path=str(source["source_path"]),
            source_locator=str(source["source_locator"]),
            confidence=str(source["confidence"]),
            occurred_start_at=source["occurred_start_at"],
            occurred_end_at=source["occurred_end_at"],
            metadata=metadata,
        )
        inserted += 1
        text_chars += len(asset_text)
        scopes.add(str(source["scope_id"]))
    return {
        "atomic_asset_source_events": len(sources),
        "rebuilt_atomic_assets": inserted,
        "skipped_nonclaim_events": skipped,
        "rebuilt_atomic_asset_text_chars": text_chars,
        "rebuilt_atomic_asset_scopes": sorted(scopes),
    }


def _remove_polluted_derived_records(
    connection: sqlite3.Connection,
) -> dict[str, int]:
    legacy_assets = int(
        connection.execute(
            "SELECT COUNT(*) FROM knowledge WHERE tier='asset' "
            "AND json_extract(metadata_json,'$.derived_by')=?",
            (LEGACY_DERIVED_ASSET,),
        ).fetchone()[0]
    )
    overpromoted_assets = int(
        connection.execute(
            "SELECT COUNT(*) FROM knowledge WHERE tier='asset' "
            "AND json_extract(metadata_json,'$.derived_by')=?",
            (OVERPROMOTED_DERIVED_ASSET,),
        ).fetchone()[0]
    )
    connection.execute(
        f"CREATE TEMP TABLE {DIRTY_RECORDS_TABLE}("
        "record_id TEXT PRIMARY KEY,tier TEXT NOT NULL)"
    )
    connection.execute(
        f"INSERT INTO {DIRTY_RECORDS_TABLE}(record_id,tier) "
        "SELECT record_id,tier FROM knowledge WHERE "
        "(tier='asset' AND json_extract(metadata_json,'$.derived_by') IN (?,?)) OR "
        "(tier='ledger' AND json_extract(metadata_json,'$.method')=? "
        "AND COALESCE(json_extract(metadata_json,'$.promotion_policy'),'')!='evidence-fence-v1')",
        (
            LEGACY_DERIVED_ASSET,
            OVERPROMOTED_DERIVED_ASSET,
            INCREMENTAL_LEDGER_METHOD,
        ),
    )
    connection.execute(
        f"INSERT OR IGNORE INTO {DIRTY_RECORDS_TABLE}(record_id,tier) "
        "SELECT k.record_id,k.tier FROM knowledge k LEFT JOIN canonical_events c "
        "ON c.event_id=json_extract(k.metadata_json,'$.event_id') "
        "WHERE k.tier='asset' AND json_extract(k.metadata_json,'$.derived_by')=? "
        "AND (c.role IS NULL OR c.role!='user' OR length(k.text)>? "
        "OR COALESCE(json_extract(k.metadata_json,'$.promotion_policy'),'')!=? "
        "OR lower(k.text) LIKE '%<codex_internal_context%' "
        "OR lower(k.text) LIKE '%<environment_context%' "
        "OR json_extract(k.metadata_json,'$.event_id') IN ("
        "SELECT json_extract(metadata_json,'$.event_id') FROM knowledge "
        "WHERE tier='asset' AND json_extract(metadata_json,'$.derived_by')=? "
        "GROUP BY json_extract(metadata_json,'$.event_id') HAVING COUNT(*)>1))",
        (
            ATOMIC_DERIVED_ASSET,
            MAX_DETERMINISTIC_ASSET_CHARS,
            ATOMIC_PROMOTION_POLICY,
            ATOMIC_DERIVED_ASSET,
        ),
    )
    counts = {
        str(row["tier"]): int(row["count"])
        for row in connection.execute(
            f"SELECT tier,COUNT(*) AS count FROM {DIRTY_RECORDS_TABLE} GROUP BY tier"
        )
    }
    dependent_rows: dict[str, int] = {}
    dependent_deletes = {
        "overview_claim_records": (
            "DELETE FROM overview_claim_records WHERE record_id IN "
            f"(SELECT record_id FROM {DIRTY_RECORDS_TABLE})"
        ),
        "knowledge_relations": (
            "DELETE FROM knowledge_relations WHERE source_record_id IN "
            f"(SELECT record_id FROM {DIRTY_RECORDS_TABLE}) OR target_record_id IN "
            f"(SELECT record_id FROM {DIRTY_RECORDS_TABLE})"
        ),
        "relation_candidates": (
            "DELETE FROM relation_candidates WHERE source_record_id IN "
            f"(SELECT record_id FROM {DIRTY_RECORDS_TABLE}) OR target_record_id IN "
            f"(SELECT record_id FROM {DIRTY_RECORDS_TABLE})"
        ),
        "knowledge_versions": (
            "DELETE FROM knowledge_versions WHERE record_id IN "
            f"(SELECT record_id FROM {DIRTY_RECORDS_TABLE})"
        ),
    }
    for table, statement in dependent_deletes.items():
        dependent_rows[table] = int(connection.execute(statement).rowcount)
    removed = int(
        connection.execute(
            "DELETE FROM knowledge WHERE record_id IN "
            f"(SELECT record_id FROM {DIRTY_RECORDS_TABLE})"
        ).rowcount
    )
    connection.execute(f"DROP TABLE {DIRTY_RECORDS_TABLE}")
    return {
        "removed_legacy_derived_assets": legacy_assets,
        "removed_overpromoted_user_assets": overpromoted_assets,
        "removed_derived_assets": counts.get("asset", 0),
        "removed_incremental_ledgers": counts.get("ledger", 0),
        "removed_polluted_records": removed,
        "removed_dependent_rows": dependent_rows,
    }


def prepare_pollution_repair(
    connection: sqlite3.Connection, *, build_id: str
) -> dict[str, Any]:
    before = pollution_audit(connection)
    asset_only_repair = atomic_asset_only_repair(before)
    protected_before = _protected_authority_fingerprint(connection)
    asset_sources = _atomic_asset_rebuild_sources(connection)
    affected_scopes = {
        str(row[0])
        for row in connection.execute(
            "SELECT DISTINCT scope_id FROM knowledge WHERE tier='ledger' "
            "AND json_extract(metadata_json,'$.method')=? "
            "AND COALESCE(json_extract(metadata_json,'$.promotion_policy'),'')!='evidence-fence-v1'",
            (INCREMENTAL_LEDGER_METHOD,),
        )
    }
    removal = _remove_polluted_derived_records(connection)
    atomic_assets = _rebuild_atomic_user_assets(
        connection,
        sources=asset_sources,
        build_id=build_id,
    )
    if asset_only_repair:
        fact_blocks = {
            "fact_blocks": 0,
            "existing_incremental_fact_blocks": int(
                before["incremental_fact_blocks"]["records"]
            ),
            "eligible_fact_blocks": 0,
            "retrieval_echo_fact_blocks": 0,
            "filtered_history_events": 0,
            "eligible_thread_scopes": [],
            "fact_block_refresh_skipped": True,
        }
        overview_lifecycle = {
            "normalized_overview_scopes": [],
            "superseded_overview_records": [],
            "overview_normalization_skipped": True,
        }
    else:
        fact_blocks = _refresh_incremental_fact_blocks(
            connection,
            build_id=build_id,
            reset_model_consolidation=bool(before["incremental_ledgers"]["records"]),
        )
        overview_lifecycle = _normalize_current_overviews(
            connection, build_id=build_id
        )
    protected_after = _protected_authority_fingerprint(connection)
    protected_authority_unchanged = protected_before == protected_after
    if asset_only_repair and not protected_authority_unchanged:
        raise RuntimeError(
            "Atomic asset migration changed protected Core/Overview/Evidence authority"
        )
    return {
        "schema_version": REPAIR_SCHEMA_VERSION,
        "before": before,
        "affected_scopes": sorted(affected_scopes),
        "asset_only_repair": asset_only_repair,
        "protected_authority_before": protected_before,
        "protected_authority_after": protected_after,
        "protected_authority_unchanged": protected_authority_unchanged,
        **removal,
        **atomic_assets,
        **fact_blocks,
        **overview_lifecycle,
    }


def finalize_pollution_repair(
    connection: sqlite3.Connection,
    *,
    build_id: str,
    affected_scopes: list[str],
) -> dict[str, Any]:
    refreshed: list[str] = []
    quarantined: list[str] = []
    for scope_id in affected_scopes:
        current = connection.execute(
            "SELECT record_id,metadata_json FROM knowledge WHERE scope_id=? "
            "AND tier='overview' AND source_locator LIKE 'model-summary:%' "
            "ORDER BY asserted_at DESC LIMIT 1",
            (scope_id,),
        ).fetchone()
        if current and _metadata(str(current["metadata_json"])).get("build_id") == build_id:
            refreshed.append(scope_id)
            continue
        rows = connection.execute(
            "SELECT record_id,metadata_json FROM knowledge WHERE scope_id=? "
            "AND tier IN ('overview','asset') AND source_locator LIKE 'model-summary:%'",
            (scope_id,),
        ).fetchall()
        for row in rows:
            metadata = _metadata(str(row["metadata_json"]))
            metadata["retrieval_eligible"] = False
            metadata["quarantine_reason"] = "pollution-repair-no-eligible-source-facts"
            metadata["pollution_repair_build_id"] = build_id
            connection.execute(
                "UPDATE knowledge SET metadata_json=?,indexed_at=? WHERE record_id=?",
                (canonical_json(metadata), utc_now(), row["record_id"]),
            )
        if rows:
            quarantined.append(scope_id)
    connection.execute(
        "UPDATE semantic_documents SET record_count=(SELECT COUNT(*) FROM semantic_document_records sr "
        "WHERE sr.document_id=semantic_documents.document_id)"
    )
    connection.execute(
        "DELETE FROM semantic_documents WHERE document_id NOT IN "
        "(SELECT DISTINCT document_id FROM semantic_document_records)"
    )
    connection.execute(
        "INSERT INTO metadata(key,value) VALUES('last_pollution_repair_build_id',?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (build_id,),
    )
    connection.execute(
        "INSERT INTO metadata(key,value) VALUES('retrieval_pollution_policy','evidence-fence-v1') "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value"
    )
    return {
        "refreshed_scopes": refreshed,
        "quarantined_scopes": quarantined,
        "after": pollution_audit(connection),
    }
