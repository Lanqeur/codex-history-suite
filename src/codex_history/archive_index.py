"""Disposable, read-only-at-query-time index for a sealed lean archive."""

from __future__ import annotations

import hashlib
import io
import json
import os
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

import zstandard as zstd

from .conversation import _timestamp_in_range
from .util import utc_now

SCHEMA = """
CREATE TABLE meta(key TEXT PRIMARY KEY,value TEXT);
CREATE TABLE sessions(id INTEGER PRIMARY KEY,profile TEXT,thread TEXT,title TEXT,
    first_at TEXT,last_at TEXT,turns INTEGER,sha TEXT,lines INTEGER,bytes INTEGER);
CREATE UNIQUE INDEX identity ON sessions(profile,thread);
CREATE TABLE bodies(id INTEGER PRIMARY KEY,body BLOB);
CREATE VIRTUAL TABLE words USING fts5(body,content='',detail=none,columnsize=0,tokenize='trigram');
CREATE TABLE facts(profile TEXT,id TEXT,tier TEXT,scope TEXT,status TEXT,
    start TEXT,finish TEXT,body INTEGER,refs BLOB,PRIMARY KEY(profile,id)) WITHOUT ROWID;
CREATE INDEX by_body ON facts(body);
CREATE TABLE occurrences(profile TEXT,eid TEXT,session INTEGER,turn INTEGER,lo INTEGER,hi INTEGER);
CREATE INDEX by_evidence ON occurrences(profile,eid);
CREATE TABLE claims(profile TEXT,id TEXT,overview TEXT,scope TEXT,ordinal INTEGER,claim TEXT);
CREATE TABLE support(profile TEXT,claim TEXT,id TEXT,rank INTEGER);
CREATE TABLE relations(profile TEXT,src TEXT,kind TEXT,dst TEXT);
CREATE TABLE media(source TEXT,webp TEXT,page INTEGER,member TEXT);
CREATE INDEX by_source ON media(source);
CREATE TABLE documents(source TEXT,page INTEGER,member TEXT,excerpt BLOB);
CREATE TABLE filenames(profile TEXT,path TEXT,sha TEXT,UNIQUE(profile,path,sha));
CREATE TABLE files(profile TEXT,session INTEGER,path TEXT,sha TEXT);
CREATE INDEX by_session ON files(session);
CREATE TABLE scopes(profile TEXT,id TEXT,title TEXT);
CREATE TABLE members(profile TEXT,scope TEXT,session INTEGER);
"""
FILES = (
    "records.json",
    "records.jsonl.zst",
    "summaries.jsonl.zst",
    "details.jsonl.zst",
    "links.jsonl.zst",
    "documents.jsonl.zst",
    "inline.jsonl.zst",
    "images.zip",
    "index-counts.json",
)


def read(root, name):
    return json.loads((root / name).read_bytes())


def stream(root, name):
    return io.BufferedReader(
        zstd.ZstdDecompressor().stream_reader((root / name).open("rb"))
    )


def rows(root, name):
    with stream(root, name + ".jsonl.zst") as f:
        for line in f:
            yield json.loads(line)


def fingerprint(root):
    stats = [
        (n, (root / n).stat().st_size, (root / n).stat().st_mtime_ns) for n in FILES
    ]
    return hashlib.sha256(
        (root / "checksums.json").read_bytes() + repr(stats).encode()
    ).hexdigest()


def verify_files(root):
    manifest = read(root, "checksums.json")
    required = set(FILES)
    if "archive.json" in manifest or (root / "archive.json").exists():
        required.add("archive.json")
        required.update(manifest)
        if read(root, "archive.json").get("format") != "codex-history-sealed-v1":
            raise ValueError("Unsupported sealed archive format")
    for name in required:
        if (
            Path(name).name != name
            or "\\" in name
            or ":" in name
            or (root / name).is_symlink()
        ):
            raise ValueError("Invalid sealed member path")
        with (root / name).open("rb") as f:
            if hashlib.file_digest(f, "sha256").hexdigest() != manifest.get(name):
                raise ValueError(f"Archive digest mismatch: {name}")


def unpack(data):
    return zstd.ZstdDecompressor().decompress(data).decode()


def populate(db, root):
    from collections import Counter

    ids = {}
    for i, item in enumerate(read(root, "records.json"), 1):
        p, thread = item["profile"], item["thread"]
        ids[p, thread] = i
        db.execute(
            "INSERT INTO sessions VALUES(?,?,?,?,?,?,?,?,?,?)",
            (
                i,
                p,
                thread,
                "",
                None,
                None,
                None,
                item["sha256"],
                item["lines"],
                item["size"],
            ),
        )
    for name in ("documents", "inline"):
        for d in rows(root, name):
            db.execute(
                "INSERT INTO media VALUES(?,?,?,?)",
                (
                    d["id"],
                    (d.get("image") or [None])[0],
                    d.get("page"),
                    d.get("member"),
                ),
            )
            if d.get("text"):
                db.execute(
                    "INSERT INTO documents VALUES(?,?,?,?)",
                    (
                        d["id"],
                        d.get("page"),
                        d.get("member"),
                        zstd.ZstdCompressor().compress(d["text"].encode()),
                    ),
                )
    media_ids = {x[0] for x in db.execute("SELECT DISTINCT source FROM media")}
    counts = Counter()
    for row in rows(root, "links"):
        p, table, d = row["profile"], row["table"], row["data"]
        counts[f"links.{p}.{table}"] += 1
        sid = ids.get((p, d.get("thread_id")))
        if table == "threads":
            db.execute(
                "UPDATE sessions SET title=?,first_at=?,last_at=?,turns=? WHERE id=?",
                (
                    d["title"],
                    d["first_activity_at"],
                    d["last_activity_at"],
                    d["turn_count"],
                    sid,
                ),
            )
        elif table == "evidence_occurrences":
            db.execute(
                "INSERT INTO occurrences VALUES(?,?,?,?,?,?)",
                (
                    p,
                    d["evidence_id"],
                    sid,
                    d["turn_seq"],
                    d["start_line"],
                    d["end_line"],
                ),
            )
        elif table == "overview_claims":
            db.execute(
                "INSERT INTO claims VALUES(?,?,?,?,?,?)",
                (
                    p,
                    d["claim_id"],
                    d["overview_record_id"],
                    d["scope_id"],
                    d["ordinal"],
                    d["claim_text"],
                ),
            )
        elif table == "overview_claim_records":
            db.execute(
                "INSERT INTO support VALUES(?,?,?,?)",
                (p, d["claim_id"], d["record_id"], d["rank"]),
            )
        elif table == "knowledge_relations":
            db.execute(
                "INSERT INTO relations VALUES(?,?,?,?)",
                (p, d["source_record_id"], d["relation_type"], d["target_record_id"]),
            )
        elif table == "artifact_paths" and d["sha256"] in media_ids:
            db.execute(
                "INSERT OR IGNORE INTO filenames VALUES(?,?,?)",
                (p, d["path"], d["sha256"]),
            )
        elif table == "artifact_observations":
            db.execute(
                "INSERT INTO files VALUES(?,?,?,?)",
                (p, sid, d["original_path"], d["artifact_sha256"]),
            )
        elif table == "scopes":
            db.execute(
                "INSERT INTO scopes VALUES(?,?,?)", (p, d["scope_id"], d["scope_title"])
            )
        elif table == "scope_threads":
            db.execute("INSERT INTO members VALUES(?,?,?)", (p, d["scope_id"], sid))
    from .archive_replay import catalog_supplementary

    catalog_supplementary(db, root)
    bodies = {}
    pack = zstd.ZstdCompressor(level=4).compress
    for name in ("summaries", "details"):
        for row in rows(root, name):
            p, d = row["profile"], row["data"]
            counts[f"{name}.{p}.knowledge"] += 1
            text = d["text"]
            key = hashlib.sha256(text.encode()).digest()
            if key not in bodies:
                num = len(bodies) + 1
                bodies[key] = num
                db.execute("INSERT INTO bodies VALUES(?,?)", (num, pack(text.encode())))
                db.execute(
                    "INSERT INTO words(rowid,body) VALUES(?,?)", (num, text.casefold())
                )
            db.execute(
                "INSERT INTO facts VALUES(?,?,?,?,?,?,?,?,?)",
                (
                    p,
                    d["record_id"],
                    d["tier"],
                    d["scope_id"],
                    d["status"],
                    d["occurred_start_at"],
                    d["occurred_end_at"],
                    bodies[key],
                    pack(d["evidence_refs_json"].encode()),
                ),
            )
    if counts != Counter(read(root, "index-counts.json")):
        raise ValueError("Archive row counts do not match index-counts.json")
    db.execute("INSERT INTO words(words) VALUES('optimize')")
    db.execute("INSERT INTO words(words) VALUES('integrity-check')")
    if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
        raise ValueError("Archive index integrity check failed")


def build(root: Path, target: Path):
    if target.resolve().is_relative_to(root.resolve()):
        raise ValueError("Keep the disposable index outside the sealed archive")
    stamp = fingerprint(root)
    verify_files(root)
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        with closing(open_index(target)) as old:
            if old.execute("PRAGMA application_id").fetchone()[0] != 0x43484131:
                raise ValueError("Refusing to replace an unrelated database")
            bound = old.execute("SELECT value FROM meta WHERE key='root'").fetchone()
            if not bound or Path(bound[0]).resolve() != root.resolve():
                raise ValueError(
                    "Index belongs to a different archive. Choose a new --index."
                )
    with tempfile.TemporaryDirectory(dir=target.parent) as folder:
        temp = Path(folder) / "index.db"
        with closing(sqlite3.connect(temp)) as db:
            db.executescript(
                "PRAGMA journal_mode=OFF; PRAGMA cache_size=-16000;"
                "PRAGMA application_id=0x43484131;" + SCHEMA
            )
            populate(db, root)
            if stamp != fingerprint(root):
                raise ValueError("Archive changed during indexing")
            db.executemany(
                "INSERT INTO meta VALUES(?,?)",
                [("root", str(root)), ("fingerprint", stamp), ("built_at", utc_now())],
            )
            db.commit()
            db.execute("VACUUM")
        os.replace(temp, target)


def open_index(target):
    db = sqlite3.connect(target.resolve().as_uri() + "?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    return db


def search(
    db,
    query,
    *,
    deep=False,
    scope="",
    profile="",
    since=None,
    until=None,
    limit=8,
    tier="",
    origins=None,
):
    terms = list(dict.fromkeys(query.casefold().split()))
    if not terms:
        raise ValueError("Provide at least one non-empty search term")
    params = []
    filters = []
    for column, value in (("scope", scope), ("profile", profile), ("tier", tier)):
        if value:
            if column == "scope":
                filters.append(
                    "(f.scope=? OR f.scope IN (SELECT thread FROM sessions JOIN members ON session=id WHERE members.scope=? AND members.profile=f.profile))"
                )
                params.extend([value, value])
            else:
                filters.append("f." + column + "=?")
                params.append(value)
    if not (deep or tier):
        filters.append("f.tier NOT IN ('core','fact_block')")
    # FTS detail=none can only match individual trigrams. Check complete terms
    # against the actual body, including one- and two-character terms.
    grams = list(dict.fromkeys(t[i : i + 3] for t in terms for i in range(len(t) - 2)))[
        :48
    ]
    if grams:
        filters.append("f.body IN (SELECT rowid FROM words WHERE words MATCH ?)")
        params.append(" AND ".join('"' + g.replace('"', '""') + '"' for g in grams))
    where = " AND ".join(filters) or "1"
    sql = f"""SELECT f.profile,f.id,f.tier,f.scope,f.status,f.start,f.finish,f.body,b.body AS packed
              FROM facts f JOIN bodies b ON b.id=f.body WHERE {where}
              ORDER BY CASE f.tier WHEN 'overview' THEN 1 WHEN 'asset' THEN 2 WHEN 'ledger' THEN 3
                       WHEN 'fact_block' THEN 4 ELSE 5 END,f.finish DESC,f.id"""
    seen = set()
    for r in db.execute(sql, params):
        origin_key = r["profile"], r["scope"]
        if origins is not None and origin_key not in origins:
            continue
        # SQLite julianday can round 23:59:59.999999 up to the next midnight.
        if not _timestamp_in_range(r["start"], since, None):
            continue
        if not _timestamp_in_range(r["finish"], None, until):
            continue
        key = (r["profile"], r["scope"], r["body"], r["status"])
        if key in seen:
            continue
        text = unpack(r["packed"])
        low = text.casefold()
        if not all(t in low for t in terms):
            continue
        seen.add(key)
        pos = max(0, low.find(terms[0]) - 90)
        yield {
            **{k: r[k] for k in r.keys() if k not in ("packed", "body")},
            "excerpt": text[pos : pos + 360],
            "origins": origins[origin_key] if origins is not None else [],
        }
        if len(seen) >= limit:
            break
