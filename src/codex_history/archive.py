"""Explicit commands for a sealed archive. Never fall back to the live profile."""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
from contextlib import closing
from copy import copy
from itertools import zip_longest
from pathlib import Path

from . import archive_index as idx
from .archive_replay import export_jsonl, preview, replay, staged
from .config import default_data_home
from .conversation import (
    _parse_timestamp,
    _timestamp_in_range,
    build_conversation_export,
    parse_turn_range,
    write_conversation_export,
)
from .session_restore import restore_native_thread
from .util import utc_now


def parser():
    p = argparse.ArgumentParser(prog="codex-history archive")
    selection = p.add_mutually_exclusive_group()
    selection.add_argument("--library", help="Select one alias from archives.json")
    selection.add_argument(
        "--index",
        type=Path,
        default=None,
    )
    sub = p.add_subparsers(dest="action", required=True)
    sub.add_parser("index").add_argument("root", type=Path)
    sub.add_parser("stats")
    sub.add_parser("verify")
    sub.add_parser("families")
    sub.add_parser("sources")
    from .seal_ai import add_parser

    add_parser(sub)
    for action in ("plan", "create"):
        s = sub.add_parser(action)
        s.add_argument(
            "--source",
            type=Path,
            action="append",
        )
        s.add_argument("--device")
        s.add_argument(
            "--environment", choices=["windows", "wsl", "linux", "macos", "unknown"]
        )
        s.add_argument("--distro")
        s.add_argument(
            "--only-execution",
            choices=["windows", "wsl", "linux", "macos", "posix", "unknown"],
        )
        s.add_argument("--local-only", action="store_true")
        s.add_argument("--require-complete", action="store_true")
        s.add_argument(
            "--compression",
            choices=("lossless", "balanced", "aggressive"),
            default="balanced",
        )
        s.add_argument("--since", default="")
        s.add_argument("--until", default="")
        s.add_argument("--thread", action="append", default=[])
        if action == "create":
            s.add_argument("--output", "-o", type=Path, required=True)
            s.add_argument("--allow-root", type=Path, action="append", default=[])
            s.add_argument("--keep-originals", action="store_true")
            s.add_argument("--max-file-mb", type=int, default=64)
            s.add_argument("--resume", action="store_true")
            s.add_argument("--keep-checkpoint", action="store_true")
            s.add_argument("--git", action="append", type=Path, default=[])
            s.add_argument("--mirror", action="append", type=Path, default=[])
    s = sub.add_parser("blob")
    s.add_argument("key")
    s.add_argument("--kind", choices=("original", "video"), default="original")
    s.add_argument("-o", "--output", type=Path, required=True)
    for cmd in (
        "search",
        "list",
        "trace",
        "claims",
        "files",
        "documents",
        "lines",
        "conversation",
        "export",
        "restore",
        "preview",
    ):
        s = sub.add_parser(cmd)
        if cmd in ("search", "list", "trace", "claims", "files", "lines", "documents"):
            s.add_argument("--limit", type=int, default=8 if cmd == "search" else 20)
        if cmd in ("search", "list", "trace", "claims", "files"):
            s.add_argument("--profile", default="")
        if cmd in ("search", "list", "files", "documents"):
            s.add_argument("query", nargs="?", default="")
        if cmd in ("list", "search"):
            for key in ORIGIN_KEYS:
                s.add_argument(
                    "--" + key.replace("_", "-"), action="append", default=[]
                )
        if cmd in ("search", "conversation", "list"):
            s.add_argument("--since", default="")
            s.add_argument("--until", default="")
        if cmd in ("search", "list"):
            s.add_argument("--scope", default="")
        if cmd in ("conversation", "export", "preview"):
            s.add_argument("-o", "--output", type=Path, required=True)
        if cmd in ("trace", "claims", "preview"):
            s.add_argument("key")
        if cmd in ("lines", "export", "restore"):
            s.add_argument("session", type=int)
        if cmd == "lines":
            s.add_argument("span")
            s.add_argument("--raw", action="store_true")
        if cmd == "search":
            s.add_argument("--deep", action="store_true")
            s.add_argument("--tier", default="")
        if cmd == "files":
            s.add_argument("--session", type=int)
        if cmd == "conversation":
            s.add_argument("sessions", type=int, nargs="+")
            s.add_argument("--turn-range", default="")
            s.add_argument("--include-raw", action="store_true")
            s.add_argument("--no-tools", action="store_true")
            s.add_argument("--no-images", action="store_true")
        if cmd == "restore":
            s.add_argument("--map-path", action="append", default=[])
            s.add_argument("--codex-home", type=Path)
            s.add_argument("--codex-bin", type=Path)
            s.add_argument("--cwd", type=Path)
            s.add_argument("--title", default="")
            s.add_argument("--apply", action="store_true")
            s.add_argument("--no-images", action="store_true")
    return p


def resolve(db, sid):
    row = db.execute("SELECT * FROM sessions WHERE id=?", (sid,)).fetchone()
    if not row:
        raise ValueError("Unknown archive session number")
    return row


def links(db, a):
    key, p, limit = a.key, a.profile, a.limit
    if a.action == "claims":
        matches = db.execute(
            "SELECT * FROM claims WHERE (overview=? OR scope=? OR id=?) AND (?='' OR profile=?) "
            "ORDER BY profile,overview,ordinal LIMIT ?",
            (key, key, key, p, p, limit),
        )
        return [
            {
                **dict(r),
                "records": [
                    v[0]
                    for v in db.execute(
                        "SELECT id FROM support WHERE profile=? AND claim=? ORDER BY rank",
                        (r["profile"], r["id"]),
                    )
                ],
            }
            for r in matches
        ]
    facts = db.execute(
        "SELECT f.*,b.body AS data FROM facts f JOIN bodies b ON b.id=f.body "
        "WHERE f.id=? AND (?='' OR f.profile=?)",
        (key, p, p),
    ).fetchall()
    if len(facts) > 1:
        raise ValueError("Ambiguous record, specify --profile")
    result = {}
    if facts:
        r = facts[0]
        p = r["profile"]
        refs = json.loads(idx.unpack(r["refs"]))
        result = {k: r[k] for k in r.keys() if k not in ("refs", "data", "body")}
        result.update(
            text=idx.unpack(r["data"])[:4000],
            ref_count=len(refs),
            refs=refs[:limit],
            relations=[
                dict(v)
                for v in db.execute(
                    "SELECT src,kind,dst FROM relations WHERE profile=? AND (src=? OR dst=?) LIMIT ?",
                    (p, key, key, limit),
                )
            ],
        )
    else:
        refs = [key]
    evidence = []
    for ref in refs:
        if not isinstance(ref, str):
            continue
        for row in db.execute(
            "SELECT o.*,s.thread,s.lines FROM occurrences o JOIN sessions s ON s.id=o.session "
            "WHERE eid=? AND (?='' OR o.profile=?) ORDER BY session,lo LIMIT ?",
            (ref, p, p, limit - len(evidence)),
        ):
            item = dict(row)
            item["outside_source"] = not 1 <= row["lo"] <= row["hi"] <= row["lines"]
            evidence.append(item)
        if len(evidence) >= limit:
            break
    result["evidence"] = evidence
    return result


ORIGIN_KEYS = ("device", "environment", "distro", "execution_environment", "project")


def origins(root, a):
    filters = {
        k: {v.casefold() for v in getattr(a, k)} for k in ORIGIN_KEYS if getattr(a, k)
    }
    records = idx.read(root, "records.json")
    if filters and not any(r.get("origins") for r in records):
        raise ValueError(
            "This archive predates source provenance; cannot apply source filters"
        )
    matches = {}
    for r in records:
        items = [
            o
            for o in r.get("origins", [])
            if all(
                str(o.get(k, "")).casefold() in choices
                for k, choices in filters.items()
            )
        ]
        if items or not filters:
            matches[r["profile"], r["thread"]] = items
    # Never use a mixed-family overview to satisfy a narrower source filter.
    groups = {}
    for r in records:
        if r.get("family"):
            groups.setdefault((r["profile"], r["family"]), []).append(
                (r["profile"], r["thread"])
            )
    for group, members in groups.items():
        if all(k in matches for k in members):
            matches[group] = [o for k in members for o in matches[k]]
    return matches if filters or any(r.get("origins") for r in records) else None


def mappings(values):
    pairs = []
    for value in values:
        source, sep, dest = value.partition("=")
        if not sep or not source.strip() or not dest.strip():
            raise ValueError("Expected --map-path FROM=TO")
        pairs.append((source, str(Path(dest).expanduser().resolve(strict=True))))
    return pairs


def command(db, root, a):
    cmd = a.action
    if cmd == "sources":
        metadata = (
            idx.read(root, "archive.json") if (root / "archive.json").is_file() else {}
        )
        return {
            "coverage": metadata.get("coverage", []),
            "coverage_complete": metadata.get("coverage_complete"),
            "created_at": metadata.get("created_at"),
        }
    if cmd == "blob":
        from .seal_media import extract_blob

        return extract_blob(root, a.key, a.output, a.kind)
    if cmd == "families":
        return [
            dict(r)
            for r in db.execute(
                "SELECT profile,scope,group_concat(session) sessions FROM members GROUP BY profile,scope ORDER BY profile,scope"
            )
        ]
    limit = getattr(a, "limit", 20)
    if not 1 <= limit <= 500:
        raise ValueError("--limit must be in 1..500")
    if cmd in ("stats", "index", "verify"):
        if cmd == "verify":
            idx.verify_files(root)
            if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise ValueError("Index damaged")
            for _ in replay(
                root, {r[0] for r in db.execute("SELECT id FROM sessions")}
            ):
                pass
        return {
            "verified": True if cmd == "verify" else None,
            "index_bytes": a.index.stat().st_size,
            "sessions": db.execute("SELECT count(*) FROM sessions").fetchone()[0],
            "tiers": dict(db.execute("SELECT tier,count(*) FROM facts GROUP BY tier")),
            "occurrences": db.execute("SELECT count(*) FROM occurrences").fetchone()[0],
            "claims": db.execute("SELECT count(*) FROM claims").fetchone()[0],
        }
    if cmd in ("search", "conversation", "list"):
        start = _parse_timestamp(a.since)
        end = _parse_timestamp(a.until, end_of_day=True)
        if start and end and start > end:
            raise ValueError("Inverted date range")
    if cmd == "list":
        match = origins(root, a)
        result = []
        for r in db.execute(
            "SELECT id,profile,thread,substr(title,1,110) title,turns,lines,first_at,last_at FROM sessions "
            "WHERE (?='' OR profile=?) AND (?='' OR id IN (SELECT session FROM members WHERE scope=?)) "
            "AND (instr(lower(title),lower(?)) OR instr(thread,?)) ORDER BY id",
            (a.profile, a.profile, a.scope, a.scope, a.query, a.query),
        ):
            key = r["profile"], r["thread"]
            if match is not None and key not in match:
                continue
            if not _timestamp_in_range(
                r["first_at"], start, None
            ) or not _timestamp_in_range(r["last_at"], None, end):
                continue
            result.append(dict(r, origins=match[key] if match is not None else []))
            if len(result) >= limit:
                break
        return result
    if cmd == "search":
        return list(
            idx.search(
                db,
                a.query,
                profile=a.profile,
                scope=a.scope,
                tier=a.tier,
                deep=a.deep,
                origins=origins(root, a),
                since=start,
                until=end,
                limit=limit,
            )
        )
    if cmd in ("trace", "claims"):
        return links(db, a)
    if cmd == "documents":
        if not a.query.strip():
            raise ValueError("Provide document text")
        result = []
        for doc in db.execute("SELECT * FROM documents"):
            text = idx.unpack(doc["excerpt"])
            pos = text.casefold().find(a.query.casefold())
            if pos >= 0:
                result.append(
                    {
                        "source": doc["source"],
                        "page": doc["page"],
                        "member": doc["member"],
                        "excerpt": text[max(0, pos - 70) : pos + 150],
                    }
                )
            if len(result) >= limit:
                break
        return result
    if cmd == "files":
        files = db.execute(
            "SELECT DISTINCT session,substr(path,-200) path,sha FROM files "
            "WHERE (? IS NULL OR session=?) AND (?='' OR profile=?) "
            "AND (instr(lower(path),lower(?)) OR instr(sha,?)=1) LIMIT ?",
            (a.session, a.session, a.profile, a.profile, a.query, a.query, limit),
        )
        result = [dict(r) for r in files]
        if not a.session and len(result) < limit:
            result.extend(
                dict(r)
                for r in db.execute(
                    "SELECT DISTINCT substr(path,-200) path,sha FROM filenames WHERE (?='' OR profile=?) "
                    "AND (instr(lower(path),lower(?)) OR instr(sha,?)=1) LIMIT ?",
                    (a.profile, a.profile, a.query, a.query, limit - len(result)),
                )
            )
        if not a.session and not a.profile and len(result) < limit:
            result.extend(
                dict(r)
                for r in db.execute(
                    "SELECT source,count(webp) previews FROM media WHERE instr(source,?)=1 "
                    "GROUP BY source LIMIT ?",
                    (a.query, limit - len(result)),
                )
            )
        from zipfile import ZipFile

        with ZipFile(root / "images.zip") as z:
            for item in result:
                sha = item.get("sha", item.get("source", ""))
                item["original_available"] = sha + ".original" in z.NameToInfo
        if (root / "archive.json").exists():
            by_id = {item.get("sha", item.get("source")): item for item in result}
            for d in idx.rows(root, "documents"):
                if "video" in d and d["id"] in by_id:
                    by_id[d["id"]]["video_blob"] = d["video"].split(".")[0]
        return result
    if cmd == "preview":
        return preview(db, root, a.key, a.output)
    if cmd == "conversation":
        sessions = [resolve(db, i) for i in a.sessions]
        turns = parse_turn_range(a.turn_range)
        if len(sessions) > 8 or (
            not a.turn_range and sum(r["bytes"] for r in sessions) > 160 * 1024**2
        ):
            raise ValueError("Select fewer sessions or a bounded turn range")
        if a.output.suffix.lower() not in (".html", ".json"):
            raise ValueError("Output must be .html or .json")
        with staged(db, root, sessions, turn_range=turns, embed=not a.no_images) as (
            con,
            tmp,
            invalid,
        ):
            payload = build_conversation_export(
                con,
                tmp,
                selectors=[r["thread"] for r in sessions],
                turn_range=turns,
                since=a.since,
                until=a.until,
                include_raw=a.include_raw,
                include_tools=not a.no_tools,
                artifact_roots=[tmp],
                embed_images=not a.no_images,
                title="Codex History Archive",
            )
            payload["authority"]["archive_invalid_lines"] = invalid
            result = write_conversation_export(
                payload, a.output, output_format=a.output.suffix.lower()[1:]
            )
            return {**result, "invalid_lines": invalid}
    r = resolve(db, a.session)
    if cmd == "lines":
        span = parse_turn_range(a.span)
        lo, hi = span.start or 1, span.end or r["lines"]
        if lo > r["lines"]:
            raise ValueError("Start line outside source")
        events = []
        for _, n, raw in replay(root, {a.session}):
            if lo <= n <= hi and len(events) < limit:
                text = raw.decode(errors="replace").rstrip()
                events.append({"line": n, "event": text if a.raw else text[:480]})
        return {
            "thread": r["thread"],
            "end_outside_source": hi > r["lines"],
            "limited": len(events) < min(hi, r["lines"]) - lo + 1,
            "events": events,
        }
    if cmd == "export":
        export_jsonl(root, a.session, a.output)
        return {"output": str(a.output), "sha256": r["sha"], "lines": r["lines"]}
    if cmd == "restore":
        with staged(db, root, [r], native=True, embed=not a.no_images) as (con, tmp, _):
            return restore_native_thread(
                con,
                tmp,
                selector=r["thread"],
                artifact_roots=[tmp],
                codex_home=a.codex_home,
                codex_bin=a.codex_bin,
                path_mappings=mappings(a.map_path) if not a.cwd else [],
                cwd=a.cwd,
                title=a.title,
                image_mode="none" if a.no_images else "deduplicated",
                dry_run=not a.apply,
            )
    raise ValueError("Unsupported command")


def libraries():
    path = default_data_home() / "archives.json"
    if not path.exists():
        return {}
    config = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(config, dict) or not config:
        raise ValueError("archives.json must map library names to absolute index paths")
    result = {}
    for name, value in config.items():
        if (
            not name
            or name.startswith("-")
            or not isinstance(value, str)
            or not Path(value).is_absolute()
        ):
            raise ValueError("Invalid library alias or relative path in archives.json")
        index = Path(value).resolve()
        if index in result.values():
            raise ValueError("Duplicate library index in archives.json")
        result[name] = index
    return result


def read_index(a):
    if not a.index.is_file():
        raise FileNotFoundError(
            "No sealed index. Explicitly run archive index PATH first."
        )
    with closing(idx.open_index(a.index)) as db:
        meta = dict(db.execute("SELECT * FROM meta"))
        root = Path(meta["root"])
        if idx.fingerprint(root) != meta["fingerprint"]:
            raise ValueError("Archive changed. Verify and explicitly reindex.")
        coverage = dict(
            db.execute("SELECT profile,max(last_at) FROM sessions GROUP BY profile")
        )
        return {
            "mode": "sealed_archive",
            "current_time": utc_now(),
            "latest_indexed_activity": coverage,
            "knowledge_profiles": [
                r[0] for r in db.execute("SELECT DISTINCT profile FROM facts")
            ],
            "absence_inference_allowed": False,
            "result": command(db, root, a),
        }


def federated(a, indexes):
    ranked = a.action in {"search", "list", "documents", "files"}
    if (not ranked and a.action not in {"stats", "sources", "families", "verify"}) or (
        a.action == "files" and a.session is not None
    ):
        raise ValueError(
            "Select the source with archive --library NAME or --index PATH"
        )
    if ranked and not 1 <= a.limit <= 500:
        raise ValueError("--limit must be in 1..500")
    status, results, streams = {}, {}, []
    for name, path in indexes.items():
        query = copy(a)
        query.index = path
        try:
            payload = read_index(query)
        except (OSError, sqlite3.Error, ValueError, KeyError) as exc:
            if a.action == "verify":
                raise ValueError(f"{name}: {exc}") from exc
            status[name] = {"error": str(exc)}
            continue
        rows = payload.pop("result")
        status[name] = {"latest_indexed_activity": payload["latest_indexed_activity"]}
        if ranked:
            status[name]["candidates"] = len(rows)
            streams.append([dict(row, library=name) for row in rows])
        else:
            results[name] = rows
    if not any("error" not in item for item in status.values()):
        raise ValueError("No library queried successfully: " + json.dumps(status))
    if ranked:
        # Preserve each index's ranking without comparing scores across corpora.
        results = [
            row for group in zip_longest(*streams) for row in group if row is not None
        ][: a.limit]
    return dict(
        mode="sealed_federation",
        current_time=utc_now(),
        libraries=status,
        partial=any("error" in item for item in status.values()),
        absence_inference_allowed=False,
        result=results,
    )


def main(argv):
    a = parser().parse_args(argv)
    if a.library is not None and a.action in {"plan", "create", "enhance", "index"}:
        raise ValueError("--library selects an existing archive, not a build target")
    if a.action == "enhance":
        from .seal_ai import enrich

        print(json.dumps(enrich(a), ensure_ascii=False, indent=2))
        return 0
    if a.action in ("plan", "create"):
        from .seal import create, plan

        result = plan(a) if a.action == "plan" else create(a)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    if a.library is not None:
        indexes = libraries()
        if a.library not in indexes:
            raise ValueError(f"Unknown archive library: {a.library}")
        a.index = indexes[a.library]
    elif not a.index and not os.environ.get("CODEX_HISTORY_ARCHIVE_INDEX"):
        indexes = libraries()
        if indexes:
            print(json.dumps(federated(a, indexes), ensure_ascii=False, indent=2))
            return 0
    if not a.index:
        a.index = Path(
            os.environ.get(
                "CODEX_HISTORY_ARCHIVE_INDEX", default_data_home() / "archive.sqlite3"
            )
        )
    a.index = a.index.expanduser().resolve()
    if a.action == "index":
        idx.build(a.root.expanduser().resolve(), a.index)
    payload = read_index(a)
    if a.library:
        payload["library"] = a.library
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0
