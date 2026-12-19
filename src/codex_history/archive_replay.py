"""Replay the archive's shared dictionary and stage selected conversations only."""

from __future__ import annotations

import hashlib
import html
import json
import re
import sqlite3
import tempfile
import zipfile
import io
import zstandard as zstd
from contextlib import closing, contextmanager
from pathlib import Path
from xml.etree import ElementTree as ET

from .archive_index import read, rows, stream
from .conversation import INTERNAL_CONTEXT_PREFIXES
from .parser import _event_fields

FIELD = re.compile(rb'("encrypted_content":\s*")([^"]+)(")')
URI = re.compile(rb"codex-history-artifact://sha256/([0-9a-f]{64})")
HASH = re.compile(r"[a-f0-9]{64}")


def replay(root, selected):
    """Dictionary references span source boundaries, including unselected sources."""
    records = read(root, "records.json")
    if records and "frame_offset" in records[0]:
        from .seal import Prefix

        with (root / "records.jsonl.zst").open("rb") as src:
            for sid in sorted(selected):
                meta = records[sid - 1]
                src.seek(meta["frame_offset"])
                digest = hashlib.sha256()
                size = 0
                limited = Prefix(src, meta["frame_size"])
                with io.BufferedReader(
                    zstd.ZstdDecompressor().stream_reader(limited)
                ) as f:
                    for n in range(1, meta["lines"] + 1):
                        raw = f.readline()
                        if not raw:
                            raise ValueError("Truncated frame")
                        digest.update(raw)
                        size += len(raw)
                        yield sid, n, raw
                    if (
                        f.read(1)
                        or size != meta["size"]
                        or digest.hexdigest() != meta["sha256"]
                    ):
                        raise ValueError(f"Transcript integrity check failed: {sid}")
        return
    values = []

    def expand(match):
        x = match[2]
        if x.startswith(b"@lean:") and x[6:].isdigit():
            idx = int(x[6:])
            if idx >= len(values):
                raise ValueError("Invalid archive dictionary reference")
            return match[1] + values[idx] + match[3]
        if len(x) >= 120:
            values.append(x)
        return match[0]

    with stream(root, "records.jsonl.zst") as f:
        for sid, meta in enumerate(read(root, "records.json"), 1):
            digest = hashlib.sha256()
            size = stored = 0
            for number in range(1, meta["lines"] + 1):
                raw = f.readline()
                if not raw:
                    raise ValueError("Truncated archive")
                stored += len(raw)
                if b"encrypted_content" in raw:
                    raw = FIELD.sub(expand, raw)
                if sid in selected:
                    size += len(raw)
                    digest.update(raw)
                    yield sid, number, raw
            if sid in selected and (
                size != meta["size"]
                or stored != meta["stored"]
                or digest.hexdigest() != meta["sha256"]
            ):
                raise ValueError(f"Transcript integrity check failed: {sid}")
            if sid == max(selected):
                return
    raise ValueError("Session outside archive")


def catalog_supplementary(db, root):
    selected = {r[0] for r in db.execute("SELECT id FROM sessions WHERE turns IS NULL")}
    if not selected:
        return
    for sid, n, data in replay(root, selected):
        if n == 1:
            first = last = title = ""
            turns = 0
        try:
            event = json.loads(data)
        except ValueError:
            event = {}
        ts = event.get("timestamp")
        if isinstance(ts, str) and ts:
            first, last = min(first or ts, ts), max(last, ts)
        p = event.get("payload") or {}
        if isinstance(p, dict):
            turns += p.get("type") == "task_started"
            if not title and p.get("type") in ("user_message", "message"):
                _, _, role, text, _, _ = _event_fields(event)
                if (
                    role == "user"
                    and text.strip()
                    and not text.lstrip().startswith(INTERNAL_CONTEXT_PREFIXES)
                ):
                    title = " ".join(text.split())[:110]
        if n == 1:
            lines = db.execute(
                "SELECT lines FROM sessions WHERE id=?", (sid,)
            ).fetchone()[0]
        if n == lines:
            db.execute(
                "UPDATE sessions SET title=?,first_at=?,last_at=?,turns=? WHERE id=?",
                (title, first or None, last or None, turns, sid),
            )


def export_jsonl(root, sid, target):
    with tempfile.TemporaryFile() as tmp:
        for _, _, data in replay(root, {sid}):
            tmp.write(data)
        tmp.seek(0)
        with target.open("xb") as out:
            while chunk := tmp.read(1024 * 1024):
                out.write(chunk)


def image(z, key):
    if not HASH.fullmatch(key):
        raise ValueError("Invalid image SHA-256")
    name = key + ".webp"
    if z.getinfo(name).file_size > 25 * 1024 * 1024:
        raise ValueError("WebP exceeds preview budget")
    data = z.read(name)
    if hashlib.sha256(data).hexdigest() != key or data[8:12] != b"WEBP":
        raise ValueError("Corrupt WebP")
    return data


def sheet_text(xml, strings):
    def cell(c):
        v = c.findtext("{*}v", "")
        if c.get("t") == "s" and v.isdigit() and int(v) < len(strings):
            v = strings[int(v)]
        return c.get("r", "") + " " + (v or "".join(c.itertext()))

    return "\n".join(
        " | ".join(cell(c) for c in row.findall("{*}c"))
        for row in ET.fromstring(xml).iterfind(".//{*}row")
    )


def preview(db, root, prefix, dest):
    matches = db.execute(
        "SELECT DISTINCT source FROM media WHERE source=?", (prefix,)
    ).fetchall()
    if not matches:
        matches = db.execute(
            "SELECT DISTINCT source FROM media WHERE instr(source,?)=1 OR instr(webp,?)=1",
            (prefix, prefix),
        ).fetchall()
    if len(matches) != 1:
        raise ValueError(f"Expected a unique attachment id, found {len(matches)}")
    key = matches[0][0]
    parts = [
        r for n in ("documents", "inline") for r in rows(root, n) if r["id"] == key
    ]
    linked = {p for r in parts for p in r.get("photos", [])}
    photos = {r.get("member"): r["image"][0] for r in parts if "image" in r}
    strings = []
    for r in parts:
        if r.get("member") == "xl/sharedStrings.xml":
            strings = ["".join(x.itertext()) for x in ET.fromstring(r["text"])]
    dest.mkdir(parents=True, exist_ok=False)
    body = [
        "<!doctype html><meta charset=utf-8><title>Archive preview</title>"
        "<style>body{max-width:940px;margin:auto;font:16px/1.6 system-ui;background:white;color:#222}"
        "img{max-width:100%}pre{white-space:pre-wrap;overflow-wrap:anywhere}</style>"
    ]
    used = set()
    with zipfile.ZipFile(root / "images.zip") as z:
        for r in parts:
            n = r.get("member", "")
            if n in linked or n == "xl/sharedStrings.xml":
                continue
            text = r.get("text", "")
            if n.startswith("xl/worksheets/"):
                text = sheet_text(text, strings)
            body.append(
                "<h3>"
                + html.escape(n or str(r.get("page", "")))
                + "</h3><pre>"
                + html.escape(text)
                + "</pre>"
            )
            for h in ([r["image"][0]] if "image" in r else []) + [
                photos[k] for k in r.get("photos", [])
            ]:
                if h not in used:
                    data = image(z, h)
                    (dest / (h + ".webp")).write_bytes(data)
                    used.add(h)
                body.append(f'<img loading="lazy" src="{h}.webp">')
    (dest / "index.html").write_text("\n".join(body), encoding="utf8")
    return {"output": str(dest / "index.html"), "images": len(used), "source": key}


# This temporary subset provides the existing offline viewer and native fork
# with their normal input contract. It is never a live or incremental profile.
STAGING = """
CREATE TABLE threads(thread_id,title,first_activity_at,last_activity_at,turn_count,source_id);
CREATE TABLE source_files(source_id,source_path,content_sha256,snapshot_content_sha256,snapshot_format,snapshot_size_bytes);
CREATE TABLE source_chunks(source_id TEXT,chunk_index,size_bytes,cas_relative_path);
CREATE TABLE canonical_events(event_id,thread_id,turn_id,source_id,line_no,byte_start,byte_end,
    timestamp,event_type,payload_type,role,text,tool_name,call_id,content_sha256,raw_json);
CREATE TABLE turns(turn_id,turn_seq,status);
CREATE TABLE metadata(key,value);
CREATE TABLE artifact_files(sha256,size_bytes,cas_relative_path,artifact_uri,mime_type,extension,source_open_path);
CREATE TABLE artifact_observations(event_id,artifact_sha256,original_path,capture_method);
"""


@contextmanager
def staged(db, root, sessions, *, native=False, turn_range=None, embed=True):
    ids = {r["id"]: r for r in sessions}
    if len({r["thread"] for r in sessions}) != len(sessions):
        raise ValueError("Select only one version per thread")
    with (
        tempfile.TemporaryDirectory(prefix="archive-") as tmp,
        closing(sqlite3.connect(":memory:")) as con,
    ):
        folder = Path(tmp)
        con.row_factory = sqlite3.Row
        con.executescript(STAGING)
        mappings = {
            s: h
            for s, h in db.execute(
                "SELECT source,webp FROM media WHERE page IS NULL AND member IS NULL AND webp IS NOT NULL"
            )
        }
        seen = set()
        invalid = []

        def preview_uri(match):
            import base64

            try:
                key = hashlib.sha256(
                    base64.b64decode(match[2], validate=True)
                ).hexdigest()
            except ValueError:
                return match[0]
            return (
                b"codex-history-artifact://sha256/" + key.encode()
                if key in mappings
                else match[0]
            )

        def mapped(m):
            key = m[1].decode()
            value = mappings.get(key, key)
            if not HASH.fullmatch(value):
                raise ValueError("Bad attachment mapping")
            return b"codex-history-artifact://sha256/" + value.encode()

        with zipfile.ZipFile(root / "images.zip") as z:
            for sid, number, raw in replay(root, ids):
                r = ids[sid]
                thread = r["thread"]
                if number == 1:
                    seq, active, offset, chunk, buf = -1, False, 0, 0, bytearray()
                    if not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", thread):
                        raise ValueError("Invalid thread identifier")
                if b";base64," in raw:
                    from .seal_media import DATA

                    raw = DATA.sub(preview_uri, raw)
                line = URI.sub(mapped, raw) if native and embed else raw
                if embed and b"codex-history-artifact://" in raw:
                    for h in URI.findall(raw):
                        old = h.decode()
                        if old not in mappings or old in seen:
                            continue
                        seen.add(old)
                        new = mappings[old]
                        data = image(z, new)
                        name = new + ".webp"
                        (folder / name).write_bytes(data)
                        key = new if native else old
                        con.execute(
                            "INSERT INTO artifact_files VALUES(?,?,?,?,?,?,?)",
                            (
                                key,
                                len(data),
                                name,
                                "codex-history-artifact://sha256/" + key,
                                "image/webp",
                                ".webp",
                                name,
                            ),
                        )
                if not native:
                    try:
                        event = json.loads(raw)
                    except ValueError:
                        invalid.append([sid, number])
                        event = {}
                    ev, kind, role, text, tool, call = _event_fields(event)
                    if kind == "task_started" or (
                        not active
                        and role in ("user", "assistant", "tool_call", "tool_output")
                    ):
                        seq += 1
                        active = True
                        con.execute(
                            "INSERT INTO turns VALUES(?,?,?)",
                            (f"{sid}-{seq}", seq, "incomplete"),
                        )
                    tid = f"{sid}-{seq}" if active else None
                    if kind in ("task_complete", "turn_aborted"):
                        con.execute(
                            "UPDATE turns SET status=? WHERE turn_id=?", (kind, tid)
                        )
                        active = False
                    if role in (
                        "user",
                        "assistant",
                        "tool_call",
                        "tool_output",
                        "goal",
                    ) and (
                        not turn_range or turn_range.contains(seq + 1 if tid else None)
                    ):
                        eid = f"archive-{sid}-{number}"
                        con.execute(
                            "INSERT INTO canonical_events VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                            (
                                eid,
                                thread,
                                tid,
                                sid,
                                number,
                                offset,
                                offset + len(line),
                                event.get("timestamp"),
                                ev,
                                kind,
                                role,
                                text,
                                tool,
                                call,
                                hashlib.sha256(raw).hexdigest(),
                                "",
                            ),
                        )
                        for h in set(URI.findall(raw)):
                            con.execute(
                                "INSERT INTO artifact_observations VALUES(?,?,?,?)",
                                (eid, h.decode(), "", "archive_uri"),
                            )
                    else:
                        line = b""
                buf.extend(line)
                offset += len(line)
                end = number == r["lines"]
                if len(buf) >= 4194304 or (end and buf):
                    name = f"{sid}-{chunk}.bin"
                    (folder / name).write_bytes(buf)
                    con.execute(
                        "INSERT INTO source_chunks VALUES(?,?,?,?)",
                        (sid, chunk, len(buf), name),
                    )
                    chunk += 1
                    buf.clear()
                if end:
                    con.execute(
                        "INSERT INTO threads VALUES(?,?,?,?,?,?)",
                        (
                            thread,
                            r["title"] or thread,
                            r["first_at"],
                            r["last_at"],
                            r["turns"] or seq + 1,
                            sid,
                        ),
                    )
                    con.execute(
                        "INSERT INTO source_files VALUES(?,?,?,?,?,?)",
                        (sid, f"archive:{sid}", r["sha"], r["sha"], "lean", r["bytes"]),
                    )
        yield con, folder, invalid
