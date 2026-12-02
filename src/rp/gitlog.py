"""What the code's own history says: which commit is checked out, and what has been committed since another.

Read with the git program, from the folder the bot runs in. Nothing here
changes the repository or talks to a server: "pushed" means what this
checkout last knew of its upstream branch.
"""
from __future__ import annotations

import subprocess
from dataclasses import dataclass, field
from pathlib import Path


def _git(root: Path, *args: str) -> str | None:
    """One git command's output, or None if it failed or git is not there."""
    try:
        done = subprocess.run(
            ["git", "-C", str(root), *args], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout.strip() if done.returncode == 0 else None


def head(root: Path) -> str:
    """The commit that is checked out, or '' where that cannot be told."""
    return _git(root, "rev-parse", "HEAD") or ""


@dataclass
class Since:
    ok: bool = False  # False: git could not answer, and nothing else here means anything
    commits: int = 0  # committed since, on the branch that is checked out
    pushed: int | None = None  # of those, how many the upstream branch has; None if there is no upstream
    subjects: list[str] = field(default_factory=list)  # the newest of them, newest first
    by_date: bool = False  # counted from a date, not from a commit


def since(root: Path, commit: str = "", date: str = "", show: int = 12) -> Since:
    """What has been committed since `commit`; or, where no commit is known, since the start of `date`."""
    if commit and _git(root, "cat-file", "-e", f"{commit}^{{commit}}") is not None:
        span, upstream, by_date = [f"{commit}..HEAD"], [f"{commit}..@{{u}}"], False
    elif date:
        span, upstream, by_date = [f"--since={date} 00:00", "HEAD"], [f"--since={date} 00:00", "@{u}"], True
    else:
        return Since()
    count = _git(root, "rev-list", "--count", *span)
    if count is None:
        return Since()
    pushed = _git(root, "rev-list", "--count", *upstream)
    subjects = _git(root, "log", f"-n{show}", "--format=%s", *span) or ""
    return Since(True, int(count), int(pushed) if pushed is not None else None,
                 [line for line in subjects.splitlines() if line.strip()], by_date)
