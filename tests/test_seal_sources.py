from __future__ import annotations

import json
import os
import subprocess
from pathlib import PureWindowsPath
from types import SimpleNamespace

import pytest

from codex_history import seal_sources


def args(**overrides):
    values = {
        "source": None,
        "device": None,
        "environment": None,
        "distro": None,
        "local_only": False,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def test_explicit_sources_override_autodetection_and_are_json_safe(
    tmp_path, monkeypatch
):
    ready = tmp_path / "ready"
    ready.mkdir()
    missing = tmp_path / "missing"
    monkeypatch.setattr(
        seal_sources,
        "_autodetect",
        lambda *_: pytest.fail("explicit sources must skip autodetection"),
    )

    roots, coverage = seal_sources.sources(
        args(
            source=[ready, missing],
            device="workstation",
            environment="wsl",
            distro="Ubuntu",
        )
    )

    assert roots == [
        {
            "path": ready.resolve(),
            "device": "workstation",
            "environment": "wsl",
            "distro": "Ubuntu",
        }
    ]
    assert [item["status"] for item in coverage] == ["ready", "missing"]
    assert coverage[1]["path"] == str(missing.resolve())
    json.dumps(roots, default=str)
    json.dumps(coverage)


def test_duplicate_paths_are_recorded_as_aliases_without_duplicate_roots(tmp_path):
    root = tmp_path / "codex"
    sessions = root / "sessions"
    sessions.mkdir(parents=True)
    alias = sessions / ".."

    roots, coverage = seal_sources.sources(args(source=[root, alias]))

    assert [item["path"] for item in roots] == [root.resolve()]
    assert [item["status"] for item in coverage] == ["ready", "alias"]
    assert coverage[1]["path"] == str(alias)
    assert coverage[1]["reason"].startswith("resolves to ")


def test_stopped_and_excluded_distros_are_never_resolved_or_probed(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(seal_sources, "_host_environment", lambda: "windows")
    monkeypatch.setattr(seal_sources, "_host_device", lambda: "host-a")
    monkeypatch.setattr(
        seal_sources,
        "_local_homes",
        lambda environment, distro, device: [
            seal_sources._Candidate(tmp_path / "local", device, environment, distro)
        ],
    )
    (tmp_path / "local").mkdir()
    monkeypatch.setattr(
        seal_sources,
        "_wsl_inventory",
        lambda: ({"Ubuntu": False, "docker-desktop": True}, ""),
    )

    def unexpected_share(_distro):
        raise AssertionError("stopped or excluded distro was probed")

    monkeypatch.setattr(seal_sources, "_wsl_share", unexpected_share)
    original_resolve = seal_sources._resolve

    def guarded_resolve(path):
        assert "Ubuntu" not in str(path) and "docker-desktop" not in str(path)
        return original_resolve(path)

    monkeypatch.setattr(seal_sources, "_resolve", guarded_resolve)

    roots, coverage = seal_sources.sources(args())

    assert [item["path"] for item in roots] == [(tmp_path / "local").resolve()]
    stopped = next(item for item in coverage if item["distro"] == "Ubuntu")
    excluded = next(item for item in coverage if item["distro"] == "docker-desktop")
    assert stopped["status"] == "not_running"
    assert excluded["status"] == "excluded"
    assert str(stopped["path"]).startswith("\\\\wsl$\\Ubuntu")


def test_running_wsl_uses_only_default_user_environment_and_custom_codex_home(
    tmp_path, monkeypatch
):
    share = tmp_path / "wsl-share"
    custom = share / "srv" / "codex"
    custom.mkdir(parents=True)
    commands = []

    monkeypatch.setattr(seal_sources, "_host_environment", lambda: "windows")
    monkeypatch.setattr(seal_sources, "_host_device", lambda: "host-a")
    monkeypatch.setattr(
        seal_sources,
        "_local_homes",
        lambda environment, distro, device: [],
    )
    monkeypatch.setattr(
        seal_sources,
        "_wsl_inventory",
        lambda: ({"Ubuntu": True, "StoppedDistro": False, "docker-desktop": True}, ""),
    )
    monkeypatch.setattr(
        seal_sources, "_wsl_share", lambda _distro: (share, "ready", "")
    )

    def fake_run(command):
        commands.append(command)
        if command[:2] == ["--list", "--quiet"]:
            return subprocess.CompletedProcess(
                command, 0, b"Ubuntu\x00\nStoppedDistro\x00\ndocker-desktop\x00\n", b""
            )
        if command[:3] == ["--list", "--running", "--quiet"]:
            return subprocess.CompletedProcess(command, 0, b"Ubuntu\x00\n", b"")
        assert command == [
            "-d",
            "Ubuntu",
            "--exec",
            "/usr/bin/printenv",
            "HOME",
            "CODEX_HOME",
        ]
        return subprocess.CompletedProcess(
            command, 0, b"/home/alice\n/srv/codex\n", b""
        )

    monkeypatch.setattr(seal_sources, "_run_wsl", fake_run)

    roots, coverage = seal_sources.sources(args())

    assert roots == [
        {
            "path": custom.resolve(),
            "device": "host-a",
            "environment": "wsl",
            "distro": "Ubuntu",
        }
    ]
    assert {item["status"] for item in coverage} == {
        "ready",
        "not_running",
        "excluded",
    }
    assert any(
        command[:4] == ["-d", "Ubuntu", "--exec", "/usr/bin/printenv"]
        for command in commands
    )
    assert not any("sh" in command or "-e" in command for command in commands)
    json.dumps(roots, default=str)
    json.dumps(coverage)


def test_local_only_skips_cross_environment_discovery(monkeypatch):
    monkeypatch.setattr(seal_sources, "_host_environment", lambda: "windows")
    monkeypatch.setattr(seal_sources, "_host_device", lambda: "host-a")
    monkeypatch.setattr(
        seal_sources,
        "_local_homes",
        lambda environment, distro, device: [],
    )

    def unexpected(*_):
        raise AssertionError("local_only must not query WSL")

    monkeypatch.setattr(seal_sources, "_windows_wsl_candidates", unexpected)

    assert seal_sources.sources(args(local_only=True)) == ([], [])


def test_nonwindows_autodetection_reports_missing_without_returning_it(
    tmp_path, monkeypatch
):
    ready = tmp_path / "codex"
    ready.mkdir()
    missing = tmp_path / "missing"
    monkeypatch.setattr(seal_sources, "_host_environment", lambda: "linux")
    monkeypatch.setattr(seal_sources, "_host_device", lambda: "linux-a")
    monkeypatch.setattr(
        seal_sources,
        "_local_homes",
        lambda environment, distro, device: [
            seal_sources._Candidate(ready, device, environment, distro),
            seal_sources._Candidate(missing, device, environment, distro),
        ],
    )

    roots, coverage = seal_sources.sources(args())

    assert [item["path"] for item in roots] == [ready.resolve()]
    assert [item["status"] for item in coverage] == ["ready", "missing"]
    assert all(item["environment"] == "linux" for item in coverage)


def test_wsl_unc_root_is_absolute_windows_unc():
    root = seal_sources._wsl_unc_root("Ubuntu")
    value = os.fspath(root)
    assert PureWindowsPath(value).is_absolute()
    assert value.startswith("\\\\wsl$\\Ubuntu")
