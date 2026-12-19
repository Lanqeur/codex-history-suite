"""Streaming, resumable sealing of local Codex rollouts. No live profile required."""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shutil
import tempfile
import zipfile
from collections import Counter
from contextlib import ExitStack, closing, contextmanager
from pathlib import Path, PureWindowsPath, PurePosixPath

import zstandard as zstd

from . import archive_index as idx
from .archive_replay import replay
from .conversation import INTERNAL_CONTEXT_PREFIXES, _parse_timestamp
from .parser import _event_fields, _parent_thread_id
from .seal_media import DATA, Media
from .source import _session_index
from .util import (
    atomic_write_json,
    canonical_json,
    file_lock,
    read_json,
    sha256_bytes,
    sha256_file,
    stable_id,
    utc_now,
)

VERSION = "codex-history-sealed-v1"
BOOTSTRAP = INTERNAL_CONTEXT_PREFIXES + (
    "# AGENTS.md instructions for ",
    "<recommended_plugins>",
    "<app-context>",
    "<environment_context",
    "<skill_instructions>",
    "<permissions_instructions>",
)
MIB = 1024**2
LEVEL = {"lossless": 6, "balanced": 8, "aggressive": 12}


def line(v):
    return (canonical_json(v) + "\n").encode()


class Prefix(io.RawIOBase):
    """Freeze a byte boundary even when the originating chat is still active."""

    def __init__(self, src, size):
        self.src, self.left = src, size

    def readable(self):
        return True

    def readinto(self, buf):
        if not self.left:
            return 0
        n = self.src.readinto(memoryview(buf)[: self.left])
        if not n:
            raise ValueError("Source shortened during sealing")
        self.left -= n
        return n


@contextmanager
def opened(f, size):
    with f.open("rb") as raw:
        limited = Prefix(raw, size)
        if f.suffix == ".zst":
            with io.BufferedReader(
                zstd.ZstdDecompressor().stream_reader(limited)
            ) as src:
                yield src
        else:
            with io.BufferedReader(limited) as src:
                yield src


def provenance(location, meta, archived, f):
    cwd = str(meta.get("cwd") or "")
    normalized = cwd.replace("\\", "/")
    env = location["environment"]
    if normalized.lower().startswith(("//wsl$/", "//wsl.localhost/")):
        execution = "wsl"
    elif re.match(r"^(?:/{2}|[a-zA-Z]:/)", normalized):
        execution = "windows"
    elif normalized.startswith("/"):
        if env == "wsl" or re.match(r"^/mnt/[a-z]/", normalized):
            execution = "wsl"
        elif env == "macos" or normalized.startswith("/Users/"):
            execution = "macos"
        else:
            execution = "linux" if env == "linux" else "posix"
    else:
        execution = "unknown"
    return dict(
        device=location["device"],
        environment=env,
        distro=location.get("distro") or "",
        execution_environment=execution,
        source_root=str(location["path"]),
        project=(
            PureWindowsPath(cwd)
            if execution == "windows"
            else PurePosixPath(normalized)
        ).name,
        cwd=cwd,
        archived=archived,
        filename=f.name,
    )


def _rollouts(root):
    def fail(err):
        raise err

    for parent, dirs, files in os.walk(root, onerror=fail):
        dirs[:] = [
            n
            for n in dirs
            if (Path(parent) / n).resolve().is_relative_to(root.resolve())
        ]
        for name in files:
            if name.startswith("rollout-") and name.endswith((".jsonl", ".jsonl.zst")):
                yield Path(parent) / name


def scan_root(a, location, summary, start, end):
    home = location["path"]
    roots = [
        home / k for k in ("sessions", "archived_sessions") if (home / k).is_dir()
    ] or [home]
    titles = _session_index(home)
    result = []
    for root in roots:
        for f in sorted(_rollouts(root)):
            if (
                f.is_symlink()
                or not f.is_file()
                or not f.name.endswith((".jsonl", ".jsonl.zst"))
            ):
                continue
            if not f.resolve().is_relative_to(root.resolve()):
                continue
            size = f.stat().st_size
            if not size:
                raise ValueError(f"Empty rollout: {f.name}")
            with opened(f, size) as src:
                first = json.loads(src.readline())
            meta = first.get("payload", {})
            thread = meta.get("id", "")
            if first.get("type") != "session_meta" or not re.fullmatch(
                r"[a-zA-Z0-9_-]{1,100}", thread
            ):
                raise ValueError(f"Invalid session header: {f.name}")
            origin = provenance(location, meta, root.name == "archived_sessions", f)
            summary["discovered"] += 1
            if (
                getattr(a, "only_execution", None)
                and origin["execution_environment"] != a.only_execution
            ):
                continue
            if a.thread and not any(thread.startswith(x) for x in a.thread):
                continue
            ts = _parse_timestamp(first.get("timestamp") or meta.get("timestamp") or "")
            if (start and (not ts or ts < start)) or (end and (not ts or ts > end)):
                continue
            result.append(
                dict(
                    file=f,
                    origin=origin,
                    thread=thread,
                    parent=_parent_thread_id(meta),
                    title=titles.get(thread, ""),
                    size=size,
                    archived=root.name == "archived_sessions",
                    start=ts.isoformat() if ts else "",
                )
            )
    summary.update(
        files=len(result),
        threads=len({r["thread"] for r in result}),
        archived=sum(r["archived"] for r in result),
        bytes=sum(r["size"] for r in result),
        excluded=summary["discovered"] - len(result),
        execution=dict(Counter(r["origin"]["execution_environment"] for r in result)),
    )
    return result


def discover(a):
    from .seal_sources import sources

    return discover_locations(a, *sources(a))


def discover_locations(a, locations, coverage):
    start, end = _parse_timestamp(a.since), _parse_timestamp(a.until, end_of_day=True)
    if start and end and start > end:
        raise ValueError("Invalid date range")
    a.coverage = coverage
    a.source_paths = [loc["path"] for loc in locations]
    result = []
    for loc in locations:
        summary = next(
            (
                s
                for s in coverage
                if s["status"] == "ready"
                and Path(s["path"]).resolve() == loc["path"].resolve()
            ),
            None,
        )
        if summary is None:
            summary = {**loc, "path": str(loc["path"]), "status": "ready"}
            coverage.append(summary)
        summary["discovered"] = 0
        try:
            result.extend(scan_root(a, loc, summary, start, end))
        except OSError as exc:
            summary.update(status="inaccessible", reason=type(exc).__name__)
    gaps = [
        s
        for s in coverage
        if s["status"] not in ("ready", "alias", "excluded", "ignored", "skipped")
    ]
    a.coverage_complete = not gaps
    if (
        not result
        or (a.require_complete and gaps)
        or (a.source and any(s["status"] in ("missing", "inaccessible") for s in gaps))
    ):
        raise ValueError(
            "No matching rollouts or incomplete sources: " + canonical_json(coverage)
        )
    return sorted(result, key=lambda r: (r["start"], r["thread"], str(r["file"])))


def plan(a):
    files = discover(a)
    total = media = duplicates = events = 0
    unique = set()
    prompts = 0
    for r in files:
        with opened(r["file"], r["size"]) as src:
            for raw in src:
                total += len(raw)
                events += 1
                if b";base64," in raw:
                    for m in DATA.finditer(raw):
                        k = sha256_bytes(m[2])
                        if k in unique:
                            duplicates += len(m[2])
                        unique.add(k)
                        media += len(m[2])
                if b"user_message" in raw or b"agent_message" in raw:
                    prompts += min(len(raw), 2400)
    ratio = {"aggressive": 0.09, "balanced": 0.28, "lossless": 1.1}[a.compression]
    estimated = int((total - media) * 0.25 + (media - duplicates) * ratio)
    return dict(
        coverage=a.coverage,
        coverage_complete=a.coverage_complete,
        files=len(files),
        threads=len({r["thread"] for r in files}),
        events=events,
        source_bytes=sum(r["size"] for r in files),
        expanded_bytes=total,
        inline_base64_bytes=media,
        unique_media_candidates=len(unique),
        repeated_base64_bytes=duplicates,
        estimated_archive_bytes=estimated,
        estimated_index_bytes=int((total - media) * 0.3),
        estimate_basis="Heuristic, excludes explicitly selected local files and Git. See enhance --plan for AI.",
        estimated_message_tokens=prompts // 3,
        model_calls=0,
        cost_cny=0,
    )


def writer(dest, level=5):
    return zstd.ZstdCompressor(level=level, write_checksum=True).stream_writer(
        dest.open("wb")
    )


def record(thread, eid, text, tier, status, ts, role):
    return dict(
        record_id=stable_id("record", eid, role),
        scope_id=thread,
        tier=tier,
        status=status,
        text=text,
        category=role,
        occurred_start_at=ts,
        occurred_end_at=ts,
        evidence_refs_json=canonical_json([eid]),
    )


def parse_one(spec, folder, a):
    folder.mkdir(exist_ok=True)
    media = Media(
        folder / "media", a.compression, a.allow_root, a.keep_originals, a.max_file_mb
    )
    src_hash = hashlib.sha256()
    digest = hashlib.sha256()
    title = spec["title"]
    first = last = None
    turns = size = lines = 0
    invalid = []
    roles = Counter()
    thread = spec["thread"]
    with (
        opened(spec["file"], spec["size"]) as src,
        writer(folder / "events", LEVEL[a.compression]) as out,
        writer(folder / "facts") as facts,
    ):
        for raw in src:
            try:
                event = json.loads(raw)
                if not isinstance(event, dict):
                    raise ValueError()
            except ValueError:
                if not raw.endswith(b"\n"):
                    raise ValueError(
                        "Incomplete JSON at source boundary; retry after the turn finishes"
                    )
                invalid.append(lines + 1)
                event = {}
            src_hash.update(raw)
            lines += 1
            data = media.externalize(raw) if event else raw
            if data != raw:
                event = json.loads(data)
            if raw != data and a.compression == "lossless":
                raise ValueError("Lossless mismatch")
            digest.update(data)
            size += len(data)
            out.write(data)
            ts = event.get("timestamp")
            if ts:
                first = min(first or ts, ts)
                last = max(last or ts, ts)
            _, kind, role, text, tool, _ = _event_fields(event)
            if kind == "task_started":
                turns += 1
            if role not in {"user", "assistant", "goal", "tool_call", "tool_output"}:
                continue
            if text.lstrip().startswith(BOOTSTRAP):
                continue
            if role.startswith("tool_"):
                text = (tool + " " + text).strip()
            if not text:
                continue
            roles[role] += 1
            if role == "user" and not title:
                title = text[:110]
            if role in {"user", "assistant"} and media.roots:
                media.references(text)
            eid = stable_id("ev", thread, lines, sha256_bytes(data))
            facts.write(line([eid, lines, turns, role, ts, text]))
    if not lines:
        raise ValueError("Empty snapshot")
    if (
        spec["file"].stat().st_size < spec["size"]
        or sha256_file(spec["file"], spec["size"]) != spec["prefix"]
    ):
        raise ValueError("Source changed while reading; rerun with --resume")
    meta = dict(
        thread=thread,
        parent=spec["parent"],
        title=title or thread,
        first=first,
        last=last,
        archived=spec["archived"],
        turns=turns,
        roles=roles,
        lines=lines,
        size=size,
        original_sha256=src_hash.hexdigest(),
        sha256=digest.hexdigest(),
        stored=size,
        prefix=spec["prefix"],
        invalid_lines=invalid,
        converted=media.replacements,
        issues=media.problems,
        invalid_base64_fragments=media.invalid_fragments,
    )
    atomic_write_json(
        folder / "media.json", dict(entries=media.entries, paths=media.paths)
    )
    atomic_write_json(
        folder / "done.json",
        dict(
            meta=meta,
            checks={
                p.relative_to(folder).as_posix(): sha256_file(p)
                for p in folder.rglob("*")
                if p.is_file() and p.name != "done.json"
            },
        ),
    )
    return meta


def valid(folder):
    if folder.is_symlink() or folder.resolve() != folder:
        raise ValueError("Unsafe checkpoint directory")
    if not folder.exists():
        return False
    files = set()
    for p in folder.rglob("*"):
        n = p.relative_to(folder).as_posix()
        if (
            p.is_symlink()
            or p.resolve() != p
            or not (
                n in {"done.json", "events", "facts", "media.json", "media"}
                or re.fullmatch(r"media/[a-f0-9]{64}\.(webp|webm|original)", n)
            )
        ):
            raise ValueError("Unexpected checkpoint entry; choose a fresh destination")
        if p.is_file() and n != "done.json":
            files.add(n)
    done = read_json(folder / "done.json")
    return bool(
        done
        and files == set(done["checks"])
        and {"events", "facts", "media.json"} <= files
        and all(sha256_file(folder / n) == v for n, v in done["checks"].items())
    )


def family(thread, parents):
    seen = set()
    while thread in parents and parents[thread]:
        if thread in seen:
            return min(seen)
        seen.add(thread)
        thread = parents[thread]
    return thread


def seal_parts(parts, root, a):
    counts = Counter()
    metas = []
    found = {}
    duplicates = 0
    parents = {m["thread"]: m["parent"] for _, m in parts}
    media_ids = set()
    versions = Counter()
    with ExitStack() as stack:
        packed = stack.enter_context((root / "records.jsonl.zst").open("wb"))
        z = stack.enter_context(zipfile.ZipFile(root / "images.zip", "w"))
        streams = {
            k: stack.enter_context(writer(root / (k + ".jsonl.zst")))
            for k in ("summaries", "details", "links", "inline", "documents")
        }

        def emit(name, table, d):
            counts[f"{name}.{profile}.{table}"] += 1
            streams[name].write(line(dict(profile=profile, table=table, data=d)))

        groups = set()
        for folder, m in parts:
            thread = m["thread"]
            ident = (thread, m["original_sha256"])
            if ident in found:
                duplicates += 1
                found[ident]["origins"].extend(m["origins"])
                continue
            versions[thread] += 1
            profile = (
                "local" if versions[thread] == 1 else f"version-{versions[thread]}"
            )
            fam = "family-" + family(thread, parents)
            offset = packed.tell()
            with (folder / "events").open("rb") as f:
                shutil.copyfileobj(f, packed, 1024 * 1024)
            metas.append(
                dict(
                    m,
                    profile=profile,
                    family=fam,
                    frame_offset=offset,
                    frame_size=packed.tell() - offset,
                )
            )
            found[ident] = metas[-1]
            emit(
                "links",
                "threads",
                dict(
                    thread_id=thread,
                    title=m["title"],
                    first_activity_at=m["first"],
                    last_activity_at=m["last"],
                    turn_count=m["turns"],
                    parent_thread_id=m["parent"],
                ),
            )
            if (profile, fam) not in groups:
                emit("links", "scopes", dict(scope_id=fam, scope_title=fam))
                groups.add((profile, fam))
            emit("links", "scope_threads", dict(scope_id=fam, thread_id=thread))
            with idx.stream(folder, "facts") as src:
                for raw in src:
                    eid, n, turn, role, ts, text = json.loads(raw)
                    emit(
                        "links",
                        "evidence_occurrences",
                        dict(
                            thread_id=thread,
                            evidence_id=eid,
                            turn_seq=turn,
                            start_line=n,
                            end_line=n,
                        ),
                    )
                    tier = "asset" if role in ("user", "assistant", "goal") else "core"
                    status = {
                        "user": "requested",
                        "assistant": "reported",
                        "tool_call": "invoked",
                    }.get(role, "observed")
                    emit(
                        "summaries" if tier == "asset" else "details",
                        "knowledge",
                        record(thread, eid, text, tier, status, ts, role),
                    )
            entries = read_json(folder / "media.json")
            for key, items in entries["entries"].items():
                emit(
                    "links",
                    "artifact_observations",
                    dict(thread_id=thread, original_path="", artifact_sha256=key),
                )
                if key in media_ids:
                    continue
                media_ids.add(key)
                for item in items:
                    streams[
                        "inline"
                        if "image" in item
                        and "page" not in item
                        and "member" not in item
                        else "documents"
                    ].write(line(item))
                    for name in (
                        item.get("original"),
                        item.get("video"),
                        item["image"][0] + ".webp" if item.get("image") else None,
                    ):
                        if name and not re.fullmatch(
                            r"[a-f0-9]{64}\.(webp|webm|original)", name
                        ):
                            raise ValueError("Unsafe media member")
                        if name and name not in z.NameToInfo:
                            z.write(folder / "media" / name, name)
            for name, key in entries["paths"].items():
                emit("links", "artifact_paths", dict(path=name, sha256=key))
                emit(
                    "links",
                    "artifact_observations",
                    dict(thread_id=thread, original_path=name, artifact_sha256=key),
                )
    atomic_write_json(root / "records.json", metas)
    atomic_write_json(root / "index-counts.json", counts)
    return dict(
        format=VERSION,
        coverage=a.coverage,
        coverage_complete=a.coverage_complete,
        created_at=utc_now(),
        compression=a.compression,
        mode="extractive",
        files=len(parts),
        sessions=len(metas),
        threads=len(versions),
        exact_duplicates=duplicates,
        families=len({m["family"] for m in metas}),
        events=sum(m["lines"] for m in metas),
        normalized_bytes=sum(m["size"] for m in metas),
        unique_attachments=len(media_ids),
        converted=sum(m["converted"] for m in metas),
        attachment_issues=sum(len(m["issues"]) for m in metas),
        invalid_base64_fragments=sum(
            m.get("invalid_base64_fragments", 0) for m in metas
        ),
        malformed_lines=sum(len(m["invalid_lines"]) for m in metas),
        model_calls=0,
    )


def finish(root, report):
    atomic_write_json(root / "archive.json", report)
    atomic_write_json(
        root / "checksums.json",
        {
            p.name: sha256_file(p)
            for p in root.iterdir()
            if p.is_file() and p.name != "checksums.json"
        },
    )
    idx.verify_files(root)
    with zipfile.ZipFile(root / "images.zip") as z:
        for name in z.namelist():
            if sha256_bytes(z.read(name)) != name.split(".")[0]:
                raise ValueError("Bad media content")
    for _ in replay(root, set(range(1, len(idx.read(root, "records.json")) + 1))):
        pass


def publish(root, output, index, report):
    finish(root, report)
    if output.exists() or index.exists():
        raise FileExistsError("Output or index already exists")
    # Build against the staged tree, then relocate only its path binding.
    with tempfile.TemporaryDirectory(dir=index.parent) as folder:
        staged = Path(folder) / "new.sqlite3"
        idx.build(root, staged)
        import sqlite3

        with closing(sqlite3.connect(staged)) as db:
            db.execute("UPDATE meta SET value=? WHERE key='root'", (str(output),))
            db.commit()
        if output.exists() or index.exists():
            raise FileExistsError("Destination changed")
        root.rename(output)
        try:
            os.link(staged, index)
        except OSError:
            if index.exists():
                raise
            with staged.open("rb") as src, index.open("xb") as dst:
                shutil.copyfileobj(src, dst)
    return dict(
        report,
        archive=str(output),
        index=str(index),
        verified=True,
        archive_bytes=sum(p.stat().st_size for p in output.iterdir() if p.is_file()),
        index_bytes=index.stat().st_size,
    )


def create(a, *, files=None):
    if files is None:
        files = discover(a)
    a.allow_root = [p.resolve(strict=True) for p in a.allow_root]
    output, index = destinations(a)
    if a.mirror and len(a.git) != len(a.mirror):
        raise ValueError("Pass one verified local --mirror per --git")
    if any(
        output.is_relative_to(p) or index.is_relative_to(p)
        for p in [
            *a.source_paths,
            *(f["file"].parent.resolve() for f in files),
            *(p.resolve(strict=True) for p in a.git + a.mirror),
        ]
    ):
        raise ValueError("Choose destinations outside your Codex sources")
    if a.max_file_mb < 1:
        raise ValueError("Invalid file size")
    work = output.with_name(output.name + ".partial")
    options = dict(
        compression=a.compression,
        roots=list(map(str, a.allow_root)),
        keep=a.keep_originals,
        limit=a.max_file_mb,
        format=VERSION,
    )
    if (
        index.is_relative_to(work)
        or work.resolve() != work
        or (
            work.exists()
            and (
                not a.resume
                or work.is_symlink()
                or read_json(work / "options.json") != options
            )
        )
    ):
        raise ValueError(
            "Existing checkpoint; use --resume with identical options or a new output"
        )
    work.mkdir(exist_ok=True)
    atomic_write_json(work / "options.json", options)
    parts = []
    reused = 0
    with file_lock(work / "building.lock"):
        for r in files:
            r["prefix"] = sha256_file(r["file"], r["size"])
            key = stable_id("part", r["prefix"], r["archived"], r["title"])
            folder = work / key
            if valid(folder) and not a.allow_root:
                meta = read_json(folder / "done.json")["meta"]
                reused += 1
            else:
                with tempfile.TemporaryDirectory(dir=work) as temp:
                    path = Path(temp) / "part"
                    meta = parse_one(r, path, a)
                    if folder.exists():
                        if folder.is_symlink() or folder.parent != work:
                            raise ValueError("Unsafe checkpoint")
                        folder.rename(Path(temp) / "old")
                    path.rename(folder)
            origin = dict(r["origin"], prefix=r["prefix"], bytes=r["size"])
            parts.append((folder, dict(meta, origins=[origin])))
        with tempfile.TemporaryDirectory(dir=output.parent) as td:
            root = Path(td) / "bundle"
            root.mkdir()
            report = seal_parts(parts, root, a)
            if a.git:
                from .seal_git import snapshot

                report["repositories"] = snapshot(root, a.git, a.mirror)
            result = publish(root, output, index, report)
    # Only clean this run's generated files. Never recursively delete a user-supplied directory.
    if not a.keep_checkpoint:
        for folder, _ in parts:
            if not folder.exists():
                continue
            for name in read_json(folder / "done.json")["checks"]:
                (folder / name).unlink()
            (folder / "done.json").unlink()
            (folder / "media").rmdir()
            folder.rmdir()
        if list(work.iterdir()) == [work / "options.json"]:
            (work / "options.json").unlink()
            work.rmdir()
    return dict(result, reused_sessions=reused)


def destinations(a):
    if a.output.expanduser().is_symlink() or (
        a.index and a.index.expanduser().is_symlink()
    ):
        raise ValueError("Choose non-link destinations")
    output = a.output.expanduser().resolve()
    index = (
        a.index.expanduser().resolve()
        if a.index
        else output.with_name(output.name + ".sqlite3")
    )
    if (
        output.exists()
        or index.exists()
        or index.is_relative_to(output)
        or output.is_relative_to(index)
    ):
        raise FileExistsError("Choose NEW independent output and index paths")
    output.parent.mkdir(parents=True, exist_ok=True)
    index.parent.mkdir(parents=True, exist_ok=True)
    return output, index
