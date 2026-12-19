"""Optional local-only Git snapshots; never contact a remote or run a checkout."""

import os
import subprocess
import tarfile
from pathlib import Path


def environment():
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    return {
        **env,
        "GIT_NO_LAZY_FETCH": "1",
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_ALLOW_PROTOCOL": "",
    }


def git(repo, *args, **options):
    return subprocess.check_output(
        ["git", "--no-replace-objects", "-C", str(repo), *args],
        env=environment(),
        stderr=subprocess.PIPE,
        **options,
    )


def objects(repo):
    return set(
        git(
            repo, "rev-list", "--objects", "--all", "HEAD", "--no-object-names"
        ).splitlines()
    )


def snapshot(root, repos, mirrors):
    if mirrors and len(repos) != len(mirrors):
        raise ValueError("Pass one verified local --mirror per --git")
    reports = []
    for n, repo in enumerate(repos):
        repo = repo.resolve(strict=True)
        if (
            Path(git(repo, "rev-parse", "--show-toplevel").decode().strip()).resolve()
            != repo
        ):
            raise ValueError("Pass a repository root")
        if git(repo, "rev-parse", "--is-shallow-repository").strip() != b"false":
            raise ValueError("Shallow checkout: fetch full history separately first")
        missing = objects(repo)
        mirror = None
        if mirrors:
            mirror = mirrors[n].resolve(strict=True)
            if git(mirror, "rev-parse", "--is-bare-repository").strip() != b"true":
                raise ValueError("Expected a bare mirror")
            missing -= objects(mirror)
        target = root / f"repo-{n}.pack"
        if missing:
            with target.open("xb") as f:
                subprocess.run(
                    [
                        "git",
                        "--no-replace-objects",
                        "-C",
                        str(repo),
                        "pack-objects",
                        "--stdout",
                        "--threads=1",
                    ],
                    input=b"\n".join(sorted(missing)) + b"\n",
                    env=environment(),
                    stdout=f,
                    check=True,
                )
        # Store actual bytes, not a diff that might trigger external diff drivers.
        changed = set(
            git(
                repo,
                "diff",
                "--no-ext-diff",
                "--no-textconv",
                "--name-only",
                "-z",
                "HEAD",
            ).split(b"\0")
        )
        changed.update(
            git(repo, "ls-files", "--others", "--exclude-standard", "-z").split(b"\0")
        )
        removed = []
        with tarfile.open(root / f"repo-{n}-changes.tar.gz", "w:gz") as tar:
            for rel in sorted(changed - {b""}):
                name = os.fsdecode(rel)
                p = repo / name
                if p.is_symlink() or not p.resolve().is_relative_to(repo):
                    raise ValueError("Cannot safely capture changed link")
                if not p.exists():
                    removed.append(name)
                elif p.is_file():
                    tar.add(p, arcname=name, recursive=False)
                else:
                    raise ValueError(
                        "Changed submodule or non-file requires separate capture"
                    )
        reports.append(
            dict(
                name=repo.name,
                head=git(repo, "rev-parse", "HEAD").decode().strip(),
                refs=git(repo, "show-ref").decode().splitlines(),
                objects=len(missing),
                removed=removed,
                requires_mirror=bool(mirror),
                pack=target.name if missing else None,
                worktree=f"repo-{n}-changes.tar.gz",
            )
        )
    return reports
