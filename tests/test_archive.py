import hashlib
import json
from pathlib import Path
from zipfile import ZipFile

import pytest
import zstandard

from codex_history import archive_index as index
from codex_history.archive import main
from codex_history.archive_replay import replay
from conftest import transcript_rows


def encode(v):
    return json.dumps(v, ensure_ascii=False).encode() + b"\n"


@pytest.fixture
def sealed(tmp_path):
    p = tmp_path / "sealed"
    p.mkdir()

    def store(name, data):
        (p / (name + ".jsonl.zst")).write_bytes(
            zstandard.ZstdCompressor().compress(data)
        )

    metas = []
    records = b""
    for i in (1, 2):
        events = transcript_rows(
            f"id-{i}", timestamp="2026-01-01T00:00:00Z", label="old"
        )
        events[1]["payload"]["encrypted_content"] = "x" * 150
        data = b"".join(map(encode, events))
        packed = data.replace(b"x" * 150, b"@lean:0") if i == 2 else data
        metas.append(
            dict(
                profile="main",
                thread=f"id-{i}",
                lines=len(events),
                stored=len(packed),
                size=len(data),
                sha256=hashlib.sha256(data).hexdigest(),
            )
        )
        records += packed
    store("records", records)
    (p / "records.json").write_bytes(encode(metas))

    def row(table, **kw):
        return encode(dict(profile="main", table=table, data=kw))

    store(
        "links",
        row(
            "evidence_occurrences",
            thread_id="id-2",
            evidence_id="E",
            turn_seq=1,
            start_line=2,
            end_line=4,
        ),
    )
    store(
        "summaries",
        row(
            "knowledge",
            record_id="K",
            scope_id="title",
            tier="ledger",
            status="planned",
            occurred_start_at="2026-01-01",
            occurred_end_at="2026-01-03",
            text="任务甲 ABCd",
            evidence_refs_json='["E"]',
        ),
    )
    for name in ("documents", "inline", "details"):
        store(name, b"")
    (p / "index-counts.json").write_bytes(
        encode({"summaries.main.knowledge": 1, "links.main.evidence_occurrences": 1})
    )
    with ZipFile(p / "images.zip", "w"):
        pass
    (p / "checksums.json").write_bytes(
        encode(
            {n: hashlib.sha256((p / n).read_bytes()).hexdigest() for n in index.FILES}
        )
    )
    return p


def test_federated_archives(sealed, tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("CODEX_HISTORY_HOME", str(tmp_path))
    monkeypatch.delenv("CODEX_HISTORY_ARCHIVE_INDEX", raising=False)
    paths = {name: str(tmp_path / name) for name in ("one", "two", "offline")}
    for name in ("one", "two"):
        index.build(sealed, Path(paths[name]))
    (tmp_path / "archives.json").write_text(json.dumps(paths), encoding="utf-8")

    def run(*args):
        assert main(list(args)) == 0
        return json.loads(capsys.readouterr().out)

    hits = run("search", "ABCD")
    assert [r["library"] for r in hits["result"]] == ["one", "two"]
    assert hits["partial"] and "error" in hits["libraries"]["offline"]
    assert not hits["absence_inference_allowed"]
    assert [r["library"] for r in run("list", "--limit", "3")["result"]] == [
        "one",
        "two",
        "one",
    ]
    assert run("--library", "one", "trace", "K")["result"]["evidence"]
    assert run("--index", paths["two"], "stats")["mode"] == "sealed_archive"
    for args in (
        ["trace", "K"],
        ["restore", "1"],
        ["files", "--session", "1"],
        ["index", str(sealed)],
        ["--library", "missing", "stats"],
    ):
        with pytest.raises(ValueError):
            main(args)
    with pytest.raises(ValueError, match="offline"):
        main(["verify"])
    monkeypatch.setenv("CODEX_HISTORY_ARCHIVE_INDEX", paths["two"])
    assert run("stats")["mode"] == "sealed_archive"


def test_archive(sealed, tmp_path, capsys):
    target = tmp_path / "lookup.db"

    def run(*args):
        assert main(["--index", str(target), *map(str, args)]) == 0
        payload = json.loads(capsys.readouterr().out)
        assert payload["absence_inference_allowed"] is False
        return payload["result"]

    assert run("index", sealed)["sessions"] == 2
    assert run("verify")["verified"]
    assert run("search", "任务 abcd")[0]["id"] == "K"
    assert not run("search", "任务 title")
    assert not run("search", "abcd", "--until", "2026-01-02")
    assert not run("search", "abcd", "--until", "2026-01-03T07:59:59.999999+08:00")
    assert run("search", "abcd", "--until", "2026-01-03T08:00:00+08:00")
    assert not run("search", "abcd", "--since", "2026-01-01T00:00:00.000001Z")
    assert run("search", "abcd", "--since", "2026-01-01")
    assert run("trace", "K")["evidence"][0]["session"] == 2
    assert run("lines", 2, "2:4")["limited"] is False
    result = run("conversation", 2, "--turn-range", "1", "-o", tmp_path / "sample.html")
    assert result["roles"]["user"]
    dest = tmp_path / "output.jsonl"
    assert (
        run("export", 2, "-o", dest)["sha256"]
        == hashlib.sha256(dest.read_bytes()).hexdigest()
    )
    assert b"@lean:0" not in dest.read_bytes()
    with pytest.raises(FileExistsError):
        run("export", 2, "-o", dest)
    (sealed / "records.jsonl.zst").write_bytes(b"bad")
    with pytest.raises(ValueError, match="changed"):
        run("stats")
    with pytest.raises(ValueError, match="digest"):
        run("index", sealed)


def test_tampered_record(sealed):
    meta = index.read(sealed, "records.json")
    meta[0]["sha256"] = "0" * 64
    (sealed / "records.json").write_bytes(encode(meta))
    with pytest.raises(ValueError, match="integrity"):
        list(replay(sealed, {1}))


def test_explicit_only():
    skills = Path(__file__).resolve().parents[1] / "skills"
    for name in ("codex-history", "build-codex-history", "restore-codex-session"):
        assert (
            "allow_implicit_invocation: false"
            in (skills / name / "agents/openai.yaml").read_text()
        )
