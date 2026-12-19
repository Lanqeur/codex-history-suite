"""Discover local and cross-environment Codex source roots."""

from __future__ import annotations

import os
import platform
import shutil
import socket
import stat
import subprocess
from dataclasses import dataclass
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any


ENVIRONMENTS = {"windows", "wsl", "linux", "macos", "unknown"}
EXCLUDED_DISTRO_PREFIXES = ("docker", "podman", "rancher-desktop")


@dataclass(frozen=True)
class _Candidate:
    path: Path
    device: str
    environment: str
    distro: str = ""
    original: Path | None = None
    status: str = ""
    reason: str = ""


def _text(value: Any) -> str:
    return "" if value is None else str(value)


def _environment(value: Any) -> str:
    result = _text(value).strip().lower()
    return result if result in ENVIRONMENTS else "unknown"


def _host_environment() -> str:
    if os.environ.get("WSL_DISTRO_NAME") or os.environ.get("WSL_INTEROP"):
        return "wsl"
    if os.name == "nt" or platform.system().lower() == "windows":
        return "windows"
    system = platform.system().lower()
    if system == "darwin":
        return "macos"
    if system == "linux":
        return "linux"
    return "unknown"


def _host_device() -> str:
    return platform.node() or socket.gethostname() or "unknown"


def _expand(path: Any) -> Path:
    return Path(os.path.expanduser(os.fspath(path)))


def _resolve(path: Path) -> tuple[Path, OSError | RuntimeError | None]:
    try:
        return path.resolve(strict=False), None
    except (OSError, RuntimeError, ValueError) as exc:
        try:
            return Path(os.path.abspath(os.fspath(path))), exc
        except (OSError, RuntimeError, ValueError):
            return path, exc


def _path_key(path: Path) -> str:
    return os.path.normcase(os.fspath(path))


def _coverage(
    candidate: _Candidate,
    path: Path,
    status: str,
    reason: str = "",
) -> dict[str, str]:
    result = {
        "path": os.fspath(path),
        "device": candidate.device,
        "environment": candidate.environment,
        "distro": candidate.distro,
        "status": status,
    }
    if reason:
        result["reason"] = reason
    return result


def _probe(path: Path) -> tuple[str, str]:
    try:
        details = path.stat()
    except FileNotFoundError:
        return "missing", "path does not exist"
    except OSError as exc:
        return "inaccessible", type(exc).__name__
    if not stat.S_ISDIR(details.st_mode):
        return "inaccessible", "not a directory"
    try:
        with os.scandir(path):
            pass
    except OSError as exc:
        return "inaccessible", type(exc).__name__
    return "ready", ""


def _same_file(left: Path, right: Path) -> bool:
    try:
        return os.path.samefile(left, right)
    except OSError:
        return False


def _consume(
    candidates: list[_Candidate],
) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    roots: list[dict[str, Any]] = []
    coverage: list[dict[str, str]] = []
    seen: dict[str, Path] = {}
    existing: list[Path] = []
    for candidate in candidates:
        original = candidate.original or candidate.path
        if candidate.status in {"not_running", "excluded"}:
            coverage.append(
                _coverage(candidate, original, candidate.status, candidate.reason)
            )
            continue
        resolved, resolution_error = _resolve(candidate.path)
        key = _path_key(resolved)
        duplicate = seen.get(key)
        if duplicate is None:
            duplicate = next(
                (item for item in existing if _same_file(resolved, item)), None
            )
        if duplicate is not None:
            coverage.append(
                _coverage(
                    candidate,
                    original,
                    "alias",
                    f"resolves to {duplicate}",
                )
            )
            continue

        if candidate.status:
            status, reason = candidate.status, candidate.reason
        elif resolution_error is not None:
            status, reason = "inaccessible", type(resolution_error).__name__
        else:
            status, reason = _probe(resolved)
        coverage.append(_coverage(candidate, resolved, status, reason))
        seen[key] = resolved
        if status == "ready":
            roots.append(
                {
                    "path": resolved,
                    "device": candidate.device,
                    "environment": candidate.environment,
                    "distro": candidate.distro,
                }
            )
            existing.append(resolved)
    return roots, coverage


def _local_homes(environment: str, distro: str, device: str) -> list[_Candidate]:
    configured = os.environ.get("CODEX_HOME")
    paths: list[Path] = []
    if configured:
        paths.append(Path(configured))
    try:
        paths.append(Path.home() / ".codex")
    except (OSError, RuntimeError):
        pass
    return [_Candidate(path, device, environment, distro) for path in paths]


def _decode_wsl_output(raw: bytes) -> str:
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16", errors="replace")
    sample = raw[:100]
    if b"\x00" in sample:
        even_nuls = sum(sample[index] == 0 for index in range(0, len(sample), 2))
        odd_nuls = sum(sample[index] == 0 for index in range(1, len(sample), 2))
        if odd_nuls >= 2 and even_nuls <= 1:
            return raw.decode("utf-16-le", errors="replace")
        if even_nuls >= 2 and odd_nuls <= 1:
            return raw.decode("utf-16-be", errors="replace")
    return raw.decode("utf-8-sig", errors="replace")


def _run_wsl(arguments: list[str]) -> subprocess.CompletedProcess[bytes] | None:
    command = ["wsl.exe", *arguments]
    kwargs: dict[str, Any] = {
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "check": False,
        "timeout": 10,
    }
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        return subprocess.run(command, **kwargs)
    except (FileNotFoundError, OSError, subprocess.SubprocessError):
        return None


def _wsl_names(result: subprocess.CompletedProcess[bytes] | None) -> list[str] | None:
    if result is None or result.returncode != 0 or result.stdout is None:
        return None
    names = []
    for line in _decode_wsl_output(result.stdout).splitlines():
        name = line.replace("\x00", "").strip().lstrip("*").strip()
        if name and name.lower() != "name":
            names.append(name)
    return names


def _wsl_inventory() -> tuple[dict[str, bool], str]:
    all_result = _run_wsl(["--list", "--quiet"])
    if all_result is None and shutil.which("wsl.exe") is None:
        return {}, ""
    names = _wsl_names(all_result)
    if names is None:
        return {}, "WSL distribution list is unavailable"
    running_result = _run_wsl(["--list", "--running", "--quiet"])
    running_names = _wsl_names(running_result)
    if running_names is None:
        return {}, "WSL running distribution list is unavailable"
    running = {name.casefold() for name in running_names}
    return {name: name.casefold() in running for name in dict.fromkeys(names)}, ""


def _excluded_distro(name: str) -> bool:
    return name.casefold().startswith(EXCLUDED_DISTRO_PREFIXES)


def _wsl_share(distro: str) -> tuple[Path, str, str]:
    preferred = _wsl_unc_root(distro)
    alternatives = (preferred, Path("\\\\wsl.localhost\\" + distro + "\\"))
    failures: list[tuple[Path, str, str]] = []
    for path in alternatives:
        status, reason = _probe(path)
        if status == "ready":
            return path, status, reason
        failures.append((path, status, reason))
    inaccessible = next((item for item in failures if item[1] == "inaccessible"), None)
    return inaccessible or failures[0]


def _mapped_home(share: Path, value: str) -> Path | None:
    home = PurePosixPath(value)
    if not home.is_absolute() or str(home) in {"/", ""}:
        return None
    result = share
    for part in home.parts[1:]:
        if part in ("", "."):
            continue
        if part == ".." or "\\" in part or ":" in part:
            return None
        result /= part
    return result


def _wsl_unc_root(distro: str) -> Path:
    return Path("\\\\wsl$\\" + distro + "\\")


def _wsl_default_homes(distro: str, share: Path) -> tuple[list[Path], str]:
    result = _run_wsl(
        ["-d", distro, "--exec", "/usr/bin/printenv", "HOME", "CODEX_HOME"]
    )
    if result is None or result.returncode not in (0, 1) or result.stdout is None:
        return [], "default user environment is unavailable"
    values = _decode_wsl_output(result.stdout).splitlines()
    home_value = values[0].strip() if values else ""
    codex_value = values[1].strip() if len(values) > 1 else ""
    if not home_value:
        return [], "default user HOME is unavailable"
    home = _mapped_home(share, home_value)
    if home is None:
        return [], "default user HOME is outside the distribution"
    paths = []
    if codex_value:
        codex = PurePosixPath(codex_value)
        mapped = _mapped_home(share, str(PurePosixPath(home_value) / codex))
        if mapped is None:
            return [], "invalid CODEX_HOME"
        paths.append(mapped)
    else:
        paths.append(home / ".codex")
    return paths, ""


def _windows_wsl_candidates(
    device: str, local_only: bool
) -> tuple[list[_Candidate], list[_Candidate]]:
    if local_only:
        return [], []
    inventory, inventory_error = _wsl_inventory()
    candidates: list[_Candidate] = []
    coverage: list[_Candidate] = []
    if inventory_error:
        coverage.append(
            _Candidate(
                Path("\\\\wsl$"),
                device,
                "wsl",
                status="inaccessible",
                reason=inventory_error,
            )
        )
    for distro in sorted(inventory, key=str.casefold):
        if _excluded_distro(distro):
            coverage.append(
                _Candidate(
                    _wsl_unc_root(distro),
                    device,
                    "wsl",
                    distro,
                    status="excluded",
                    reason="container or runtime distribution excluded",
                )
            )
            continue
        if not inventory[distro]:
            coverage.append(
                _Candidate(
                    _wsl_unc_root(distro),
                    device,
                    "wsl",
                    distro,
                    status="not_running",
                    reason="distribution is not running",
                )
            )
            continue
        share, share_status, share_reason = _wsl_share(distro)
        if share_status != "ready":
            coverage.append(
                _Candidate(
                    share,
                    device,
                    "wsl",
                    distro,
                    status=share_status,
                    reason=share_reason,
                )
            )
            continue
        homes, home_error = _wsl_default_homes(distro, share)
        if not homes:
            coverage.append(
                _Candidate(
                    share,
                    device,
                    "wsl",
                    distro,
                    status="inaccessible",
                    reason=home_error,
                )
            )
            continue
        candidates.extend(_Candidate(home, device, "wsl", distro) for home in homes)
    return candidates, coverage


def _windows_user_candidates(device: str, local_only: bool) -> list[_Candidate]:
    if local_only:
        return []
    users = Path("/mnt/c/Users")
    preferred = [os.environ.get("WIN_USERNAME") or os.environ.get("USERNAME")]
    preferred = [
        n
        for n in preferred
        if n and n not in (".", "..") and "/" not in n and "\\" not in n
    ]
    # Only the current Windows account is relevant; never enumerate other accounts.
    names = list(dict.fromkeys(preferred))
    if not names:
        # WSL normally does not export USERNAME. Query only the host account,
        # without shell profiles, autorun hooks, or enumerating other users.
        try:
            result = subprocess.run(
                [
                    "/mnt/c/Windows/System32/cmd.exe",
                    "/d",
                    "/u",
                    "/c",
                    "echo",
                    "%USERPROFILE%",
                ],
                cwd="/mnt/c",
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                timeout=6,
                check=True,
            )
            profile = result.stdout.decode("utf-16-le").strip()
            win = PureWindowsPath(profile)
            if win.is_absolute() and len(win.drive) == 2 and ".." not in win.parts:
                path = Path("/mnt", win.drive[0].lower(), *win.parts[1:], ".codex")
                return [_Candidate(path, device, "windows")]
        except (OSError, UnicodeError, subprocess.SubprocessError):
            pass
        return [
            _Candidate(
                users,
                device,
                "windows",
                status="inaccessible",
                reason="Windows profile unavailable; supply --source or WIN_USERNAME",
            )
        ]
    excluded = {"all users", "default", "default user", "public"}
    paths = [
        users / name / ".codex"
        for name in dict.fromkeys(names)
        if name.casefold() not in excluded
    ]
    return [_Candidate(path, device, "windows", "") for path in paths]


def _autodetect(device: str, local_only: bool) -> list[_Candidate]:
    environment = _host_environment()
    distro = os.environ.get("WSL_DISTRO_NAME", "") if environment == "wsl" else ""
    candidates = _local_homes(environment, distro, device)
    if environment == "windows" and not local_only:
        wsl_candidates, wsl_coverage = _windows_wsl_candidates(device, local_only)
        candidates.extend(wsl_candidates)
        candidates.extend(wsl_coverage)
    elif environment == "wsl" and not local_only:
        candidates.extend(_windows_user_candidates(device, local_only))
    return candidates


def _explicit_environment(path: Path, fallback: str) -> tuple[str, str]:
    value = os.fspath(path).replace("/", "\\")
    lowered = value.casefold()
    for prefix in ("\\\\wsl$\\", "\\\\wsl.localhost\\"):
        if lowered.startswith(prefix):
            remainder = value[len(prefix) :]
            distro = remainder.split("\\", 1)[0]
            return "wsl", distro
    if (
        fallback == "wsl"
        and len(value) > 6
        and value.startswith("\\mnt\\")
        and value[6] == "\\"
    ):
        return "windows", ""
    if (
        fallback in {"windows", "wsl"}
        and len(value) >= 3
        and value[1:3] in (":\\", ":/")
    ):
        return "windows", ""
    return (
        fallback,
        os.environ.get("WSL_DISTRO_NAME", "") if fallback == "wsl" else "",
    )


def sources(a: Any) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    """Return usable source roots and JSON-safe discovery coverage."""
    device = _text(getattr(a, "device", None)) or _host_device()
    requested_environment = getattr(a, "environment", None)
    requested_distro = getattr(a, "distro", None)
    local_only = bool(getattr(a, "local_only", False))
    explicit = getattr(a, "source", None)

    if explicit is not None:
        paths = explicit if isinstance(explicit, (list, tuple)) else [explicit]
        fallback = (
            _environment(requested_environment)
            if requested_environment
            else _host_environment()
        )
        candidates = []
        for value in paths:
            original = _expand(value)
            environment, inferred_distro = _explicit_environment(original, fallback)
            if requested_environment:
                environment = _environment(requested_environment)
            distro = (
                _text(requested_distro)
                if requested_distro is not None
                else inferred_distro
            )
            candidates.append(
                _Candidate(original, device, environment, distro, original=original)
            )
    else:
        candidates = _autodetect(device, local_only)
        if requested_environment or requested_distro is not None:
            candidates = [
                _Candidate(
                    item.path,
                    item.device,
                    _environment(requested_environment)
                    if requested_environment
                    else item.environment,
                    _text(requested_distro)
                    if requested_distro is not None
                    else item.distro,
                    item.original,
                    item.status,
                    item.reason,
                )
                for item in candidates
            ]
    return _consume(candidates)
