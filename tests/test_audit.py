from __future__ import annotations

from pathlib import Path

from codex_history.audit import (
    LOGICAL_DIGEST_SCHEMA_VERSION,
    LOGICAL_TABLES,
    logical_digest,
)
from codex_history.pipeline import build_full
from codex_history.schema import connect


def test_logical_digest_streams_canonical_events_without_temp_sort(
    portable_profile,
):
    config, _codex_home = portable_profile
    built = build_full(config)
    connection = connect(Path(built["database"]))
    try:
        columns = LOGICAL_TABLES["canonical_events"]
        plan = connection.execute(
            f"EXPLAIN QUERY PLAN SELECT {','.join(columns)} FROM canonical_events "
            "ORDER BY source_id,line_no"
        ).fetchall()
        detail = " ".join(str(row["detail"]) for row in plan)
        assert "USE TEMP B-TREE" not in detail
        digest = logical_digest(connection)
        assert digest["schema_version"] == LOGICAL_DIGEST_SCHEMA_VERSION
        assert len(digest["tables"]["canonical_events"]["sha256"]) == 64
    finally:
        connection.close()
