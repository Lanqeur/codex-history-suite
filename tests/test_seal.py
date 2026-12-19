import base64
import io
import json
import shutil
import subprocess
import tarfile
import zipfile

import pytest
import zstandard
from PIL import Image
from codex_history import archive, seal, seal_ai
from codex_history.seal_media import video
from codex_history.util import sha256_file


@pytest.fixture
def sources(tmp_path):
    home = tmp_path / "home"
    (home / "sessions").mkdir(parents=True)
    (home / "archived_sessions").mkdir()
    im = io.BytesIO()
    Image.new("RGB", (1400, 200), "red").save(im, format="PNG")
    uri = "data:image/png;base64," + base64.b64encode(im.getvalue()).decode()

    def rollout(t, day, parent=None):
        rows = [
            ("session_meta", dict(id=t, forked_from_id=parent)),
            ("event_msg", dict(type="task_started")),
            (
                "event_msg",
                dict(type="user_message", message="Release archive", images=[uri]),
            ),
            (
                "response_item",
                dict(type="function_call", name="sample", arguments="sample_command"),
            ),
            ("event_msg", dict(type="agent_message", message="Report: old result")),
            ("event_msg", dict(type="task_complete")),
        ]
        return b"".join(
            seal.line(dict(timestamp=f"2026-06-0{day}T00:00:00Z", type=k, payload=v))
            for k, v in rows
        )

    first = rollout("one", 1)
    (home / "sessions/rollout-a.jsonl").write_bytes(first)
    (home / "sessions/rollout-b.jsonl.zst").write_bytes(
        zstandard.ZstdCompressor().compress(first)
    )
    (home / "archived_sessions/rollout-c.jsonl").write_bytes(rollout("two", 2, "one"))
    (home / "sessions/rollout-other.jsonl").write_bytes(rollout("one", 3))
    return home


def call(*argv):
    from contextlib import redirect_stdout

    out = io.StringIO()
    with redirect_stdout(out):
        archive.main(list(map(str, argv)))
    return json.loads(out.getvalue())


@pytest.mark.parametrize("mode", ["balanced", "aggressive", "lossless"])
def test_round_trip(sources, tmp_path, mode):
    dest = tmp_path / mode
    first = sources / "sessions/rollout-a.jsonl"
    orig = sha256_file(first)
    assert call("plan", "--source", sources)["files"] == 4
    report = call("create", "--source", sources, "-o", dest, "--compression", mode)
    assert (report["sessions"], report["threads"], report["exact_duplicates"]) == (
        3,
        2,
        1,
    )
    assert report["families"] == 1
    assert sha256_file(first) == orig

    def query(*args):
        return call("--index", report["index"], *args)["result"]

    assert query("verify")["verified"]
    assert query("families")
    assert len(query("list", "--scope", "family-one")) == 3
    hit = query("search", "sample_command", "--deep", "--scope", "family-one")[0]
    assert (
        query("trace", hit["id"], "--profile", hit["profile"])["evidence"][0]["lo"] == 4
    )
    path = tmp_path / "out"
    query("export", 1, "-o", path)
    assert (sha256_file(path) == orig) == (mode == "lossless")
    assert (
        query("conversation", 1, "-o", tmp_path / "test.html")["embedded_images"] == 1
    )
    assert len(zipfile.ZipFile(dest / "images.zip").namelist()) == 1
    with pytest.raises(FileExistsError):
        call("create", "--source", sources, "-o", dest)
    with pytest.raises(FileExistsError):
        call(
            "--index",
            report["index"],
            "create",
            "--source",
            sources,
            "-o",
            tmp_path / "new",
        )


def test_resume(sources, tmp_path, monkeypatch):
    target = tmp_path / "archive"
    args = ["create", "--source", sources, "--until", "2026-06-02", "-o", target]
    with monkeypatch.context() as m:

        def fail(*_):
            raise RuntimeError("interrupted")

        m.setattr(seal, "seal_parts", fail)
        with pytest.raises(RuntimeError, match="interrupted"):
            call(*args)
    assert not target.exists()
    report = call(*args, "--resume")
    assert report["reused_sessions"] == 3 and report["sessions"] == 2


def test_media_allowlist(sources, tmp_path):
    allowed = tmp_path / "docs"
    allowed.mkdir()
    private = tmp_path / "excluded.txt"
    private.write_text("private")
    doc = allowed / "test.txt"
    doc.write_text("example manual")
    src = sources / "sessions/rollout-a.jsonl"
    src.write_bytes(
        src.read_bytes()
        + seal.line(
            dict(
                type="event_msg",
                payload=dict(
                    type="user_message", message=f"Read '{doc}' and '{private}'"
                ),
            )
        )
    )
    report = call(
        "create",
        "--source",
        sources,
        "-o",
        tmp_path / "out",
        "--allow-root",
        allowed,
        "--keep-originals",
    )

    def q(*args):
        return call("--index", report["index"], *args)["result"]

    assert q("documents", "manual")
    assert not q("documents", "private")
    digest = sha256_file(doc)
    q("blob", digest, "-o", tmp_path / "copy")
    assert (tmp_path / "copy").read_bytes() == doc.read_bytes()
    with pytest.raises(ValueError):
        q("blob", sha256_file(private), "-o", tmp_path / "bad")


def test_budget_and_resume(sources, tmp_path, monkeypatch):
    src = tmp_path / "base"
    call("create", "--source", sources, "-o", src)
    calls = []

    def complete(a, prompt):
        item = json.loads(prompt.splitlines()[-1])[0]
        calls.append(item["id"])
        return (
            {
                "items": [
                    {"ids": [item["id"]], "status": "reported", "text": "Cited summary"}
                ]
            },
            dict(prompt_tokens=100, completion_tokens=100),
            "test",
        )

    monkeypatch.setattr(seal_ai, "complete", complete)
    args = [
        "enhance",
        src,
        "--model",
        "test",
        "--endpoint",
        "http://127.0.0.1:1/v1",
        "--input-price",
        "2",
        "--output-price",
        "5",
        "-o",
        tmp_path / "ai",
    ]
    assert call(*args)["model_calls"] == 0
    with pytest.raises(ValueError):
        call(*args, "--apply", "--max-cost-cny", "3")
    args += ["--apply", "--allow-send"]
    with pytest.raises(ValueError):
        call(*args, "--max-cost-cny", "0")
    assert not calls
    with pytest.raises(ValueError):
        call(*args, "--max-cost-cny", "1", "--max-calls", "1")
    assert len(calls) == 1
    rep = call(*args, "--max-cost-cny", "1", "--resume")
    assert rep["model_calls"] == len(calls) == 4
    assert call("--index", rep["index"], "search", "Cited")["result"]
    assert sha256_file(src / "images.zip") == sha256_file(tmp_path / "ai/images.zip")


def test_git_delta(tmp_path):
    if not shutil.which("git"):
        pytest.skip("requires git")
    from codex_history.seal_git import snapshot

    src = tmp_path / "repo"
    mirror = tmp_path / "mirror"
    src.mkdir()

    def git(p, *args, **kw):
        return subprocess.check_output(["git", "-C", str(p), *args], **kw)

    git(src, "init", "-q")
    for name in ("first", "second"):
        (src / name).write_text(name)
        git(src, "add", name)
        git(
            src,
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.invalid",
            "commit",
            "-qm",
            name,
        )
        if name == "first":
            git(src, "clone", "-q", "--mirror", str(src), str(mirror))
    (src / "extra").write_text("private local")
    report = snapshot(tmp_path, [src], [mirror])[0]
    git(mirror, "index-pack", "--stdin", input=(tmp_path / report["pack"]).read_bytes())
    assert git(mirror, "show", report["head"] + ":second") == b"second"
    with tarfile.open(tmp_path / report["worktree"]) as tar:
        assert tar.extractfile("extra").read() == b"private local"


def test_webm(tmp_path):
    exe = pytest.importorskip("imageio_ffmpeg").get_ffmpeg_exe()
    dest = tmp_path / "demo.mp4"
    subprocess.run(
        [
            exe,
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=size=64x64:duration=0.2",
            str(dest),
        ],
        check=True,
    )
    assert video(dest.read_bytes()).startswith(bytes.fromhex("1a45dfa3"))


def test_index_ownership_and_reasoning(sources, tmp_path):
    from types import SimpleNamespace

    assert (
        seal_ai.token_limit(SimpleNamespace(max_tokens=None, reasoning_effort="max"))
        >= 8192
    )
    a = call("create", "--source", sources, "-o", tmp_path / "a")
    b = call("create", "--source", sources, "-o", tmp_path / "b")
    with pytest.raises(ValueError, match="different archive"):
        call("--index", a["index"], "index", b["archive"])
    assert call("--index", a["index"], "verify")["result"]["verified"]


def test_independent_native_copy(sources, tmp_path):
    from codex_history.session_restore import _independent_copy

    path = sources / "archived_sessions/rollout-c.jsonl"
    original = path.read_bytes()
    key, copy = _independent_copy(path, tmp_path, tmp_path)
    head, *body = copy.read_bytes().splitlines()
    meta = json.loads(head)["payload"]
    assert meta["id"] == key != "two" and not meta.get("forked_from_id")
    assert body == original.splitlines()[1:] and path.read_bytes() == original


def test_checkpoint_preserves_unrelated_files(sources, tmp_path):
    output = tmp_path / "out"
    args = ["create", "--source", sources, "--output", output, "--keep-checkpoint"]
    call(*args)
    part = next((tmp_path / "out.partial").glob("part-*"))
    foreign = part / "notes.txt"
    foreign.write_text("keep")
    with pytest.raises(ValueError, match="Unexpected checkpoint"):
        seal.valid(part)
    assert foreign.read_text() == "keep"
