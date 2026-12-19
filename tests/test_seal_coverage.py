import json
from pathlib import Path

import pytest
from codex_history import seal, seal_ai, archive


def test_native_restore_does_not_inherit_foreign_identity(tmp_path):
    from codex_history.session_restore import _independent_copy

    source = tmp_path / "old"
    source.write_bytes(
        seal.line(
            dict(
                type="session_meta",
                payload=dict(
                    id="thread",
                    session_id="session",
                    source={"subagent": {"thread_spawn": {"parent_thread_id": "old"}}},
                    thread_source="subagent",
                    agent_path="/sub",
                    creator_user_id="old",
                    creator_account_id="old",
                    cwd="/old",
                    runtime_workspace_roots=["/old", "/other"],
                ),
            )
        )
    )
    key, path = _independent_copy(source, tmp_path, Path.cwd())
    meta = json.loads(path.read_bytes())["payload"]
    assert meta["session_id"] == meta["id"] == key
    assert meta["thread_source"] == "user" and "agent_path" not in meta
    assert meta["runtime_workspace_roots"] == [str(Path.cwd())]
    assert not any(field.startswith("creator_") for field in meta)


def source(tmp_path, name, kind, cwd, version):
    home = tmp_path / name
    (home / "sessions").mkdir(parents=True)
    data = seal.line(
        dict(
            type="session_meta",
            timestamp="2026-01-01T00:00:00Z",
            payload=dict(id="same", cwd=cwd),
        )
    )
    data += seal.line(
        dict(
            type="event_msg",
            timestamp="2026-01-01T00:00:03Z",
            payload=dict(type="user_message", message=version),
        )
    )
    (home / "sessions/rollout-first.jsonl").write_bytes(data)
    return dict(
        path=home.resolve(),
        device=name,
        environment=kind,
        distro="Ubuntu" if kind == "wsl" else "",
    )


def test_mapping_boundaries(tmp_path):
    from codex_history.session_restore import _map_path

    rules = archive.mappings(["D:/=" + str(tmp_path), "D:/project=" + str(tmp_path)])
    assert Path(_map_path(r"d:\project\src", rules)) == tmp_path.resolve() / "src"
    assert _map_path("/old/work2", [("/old/work", str(tmp_path))]) == "/old/work2"
    with pytest.raises(ValueError):
        _map_path("D:/project/../other", rules)
    with pytest.raises(ValueError):
        archive.mappings(["bad"])


def test_reader_origins_before_limit(tmp_path, capsys):
    sources = [
        source(tmp_path, "first", "windows", "D:/app", "alpha proof"),
        source(tmp_path, "later", "wsl", "/mnt/d/app", "beta proof"),
    ]
    root = tmp_path / "two"
    a = archive.parser().parse_args(["create", "-o", str(root)])
    result = seal.create(a, files=seal.discover_locations(a, sources, []))

    def q(*args):
        archive.main(["--index", result["index"], *args])
        return json.loads(capsys.readouterr().out)["result"]

    assert q("sources")["coverage_complete"]
    assert q("list", "--environment", "wsl", "--limit", "1")[0]["id"] == 2
    assert not q("list", "--device", "first", "--environment", "wsl")
    assert not q("list", "--until", "2025-12-31")
    assert not q(
        "search", "proof", "--device", "later", "--execution-environment", "windows"
    )
    hits = q(
        "search", "proof", "--distro", "ubuntu", "--project", "app", "--limit", "1"
    )
    assert hits[0]["origins"][0]["device"] == "later"
    assert hits[0]["excerpt"] == "beta proof"


def test_conflicting_and_identical_rollouts(tmp_path):
    locations = [
        source(tmp_path, "one", "windows", r"D:\work\repo", "first"),
        source(tmp_path, "two", "wsl", r"D:\work\repo", "first"),
        source(tmp_path, "three", "wsl", "/home/user/repo", "second"),
    ]
    dest = tmp_path / "sealed"
    args = archive.parser().parse_args(["create", "-o", str(dest)])
    args.require_complete = True
    files = seal.discover_locations(args, locations, [])
    result = seal.create(args, files=files)
    assert (
        result["files"],
        result["sessions"],
        result["threads"],
        result["exact_duplicates"],
    ) == (3, 2, 1, 1)
    records = json.loads((dest / "records.json").read_bytes())
    same = next(x for x in records if len(x["origins"]) == 2)
    assert {o["environment"] for o in same["origins"]} == {"windows", "wsl"}
    assert all(
        o["execution_environment"] == "windows" and o["project"] == "repo"
        for o in same["origins"]
    )
    args.only_execution = "wsl"
    assert len(seal.discover_locations(args, locations, [])) == 1
    with pytest.raises(ValueError, match="incomplete"):
        seal.discover_locations(
            args, locations, [dict(status="inaccessible", path="unknown")]
        )


def test_full_batches_and_retry(tmp_path, monkeypatch):
    locations = [
        source(tmp_path, "one", "linux", "/home/user/app", "A" * 20000 + "end")
    ]
    dest = tmp_path / "archive"
    a = archive.parser().parse_args(["create", "-o", str(dest)])
    a.require_complete = True
    seal.create(a, files=seal.discover_locations(a, locations, []))
    tasks = list(
        seal_ai.tasks(dest, json.loads((dest / "records.json").read_bytes()), True)
    )
    assert "".join(x["text"] for _, b in tasks for x in b) == "A" * 20000 + "end"
    calls = []

    def reply(a, prompt):
        calls.append(1)
        if len(calls) == 1:
            raise OSError("transient")
        ids = [x["id"] for x in json.loads(prompt.splitlines()[-1])]
        return (
            {"items": [dict(text="evidence", ids=ids, status="reported")]},
            {"prompt_tokens": 50, "completion_tokens": 5},
            "local",
        )

    monkeypatch.setattr(seal_ai, "complete", reply)
    args = archive.parser().parse_args(
        [
            "enhance",
            str(dest),
            "--model",
            "local",
            "--endpoint",
            "http://localhost/v1",
            "--max-cost-cny",
            "0",
            "--input-price",
            "0",
            "--output-price",
            "0",
            "--apply",
            "--allow-send",
            "--full-messages",
            "--workers",
            "2",
            "--retries",
            "1",
            "-o",
            str(tmp_path / "ai"),
        ]
    )
    result = seal_ai.enrich(args)
    assert result["completed_calls"] == 1 and result["model_calls"] == 2
    assert result["full_messages"] and result["enhanced_sessions"] == [1]
    refs = next(seal.idx.rows(tmp_path / "ai", "summaries"))["data"]["record_id"]
    assert any(
        x["data"].get("record_id") == refs
        for x in seal.idx.rows(tmp_path / "ai", "links")
    )
