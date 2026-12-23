from __future__ import annotations

import logging
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from pistomp_recovery.constants import DEVICE_BRANCH, FACTORY_BRANCH

logger = logging.getLogger(__name__)


class GitError(Exception):
    pass


def git(*args: str, cwd: str | Path, check: bool = True) -> str:
    result: subprocess.CompletedProcess[str] = subprocess.run(
        ["git"] + list(args),
        cwd=str(cwd),
        capture_output=True,
        text=True,
    )
    if check and result.returncode != 0:
        raise GitError(f"git {' '.join(args)}: {result.stderr.strip()}")
    return result.stdout.strip()


def is_repo(path: Path) -> bool:
    return (path / ".git").is_dir() or (path / "HEAD").exists()


def init_repo(path: Path) -> None:
    if not (path / ".git").is_dir():
        path.mkdir(parents=True, exist_ok=True)
        git("init", "--initial-branch", DEVICE_BRANCH, cwd=path)
        git("config", "user.email", "recovery@pistomp.local", cwd=path)
        git("config", "user.name", "pistomp-recovery", cwd=path)


def add_and_commit(path: Path, message: str, rel_path: str | None = None) -> str | None:
    """Commit all changes, or only those under ``rel_path``.

    Returns the commit hash, or None if nothing changed.
    """
    scope: list[str] = ["--", rel_path] if rel_path is not None else []
    # `git add` fails on a path git has never seen; the status check covers that.
    git("add", "-A", *scope, cwd=path, check=not scope)
    status: str = git("status", "--porcelain", *scope, cwd=path, check=False)
    if not status:
        logger.debug("No changes to commit in %s", path)
        return None
    git(
        "-c",
        "user.email=recovery@pistomp.local",
        "-c",
        "user.name=pistomp-recovery",
        "commit",
        "-m",
        message,
        *scope,
        cwd=path,
    )
    return git("rev-parse", "HEAD", cwd=path)


def factory_ref(path: Path) -> str:
    """Return the ref that represents factory state for this repo.

    Reads the ``pistomp.factory-ref`` git config set at image build time
    (e.g. ``origin/main``). Falls back to the ``FACTORY_BRANCH`` constant for
    repos that were locally initialised without a remote (e.g. config facet).
    """
    ref: str = git("config", "--local", "pistomp.factory-ref", cwd=path, check=False)
    return ref if ref else FACTORY_BRANCH


def rollback(path: Path, ref: str | None = None) -> None:
    target_ref: str = ref if ref else factory_ref(path)
    git("checkout", DEVICE_BRANCH, cwd=path)
    git("checkout", target_ref, "--", ".", cwd=path)
    add_and_commit(path, f"rollback to {target_ref}")


def rollback_path(path: Path, rel_path: str, ref: str | None = None) -> None:
    """Restore a single path from factory state (or a specific ref)."""
    source_ref: str = ref if ref else factory_ref(path)
    git("rm", "-rq", "--", rel_path, cwd=path, check=False)
    git("checkout", source_ref, "--", rel_path, cwd=path)
    git("clean", "-fd", "--", rel_path, cwd=path)
    add_and_commit(path, f"rollback {rel_path} to {source_ref}", rel_path)


def create_factory_branch(path: Path) -> None:
    if DEVICE_BRANCH == "main" or DEVICE_BRANCH == "master":
        git("checkout", "-b", FACTORY_BRANCH, cwd=path)
    else:
        current: str = git("branch", "--show-current", cwd=path, check=False)
        if current != FACTORY_BRANCH:
            git("branch", FACTORY_BRANCH, cwd=path)
    git("checkout", DEVICE_BRANCH, cwd=path)


def branch_exists(path: Path, branch: str) -> bool:
    """Return True if the named branch exists in the repo."""
    result: str = git("branch", "--list", branch, cwd=path, check=False)
    return bool(result.strip())


def matches_ref(path: Path, rel_path: str, ref: str) -> bool:
    """Return True if HEAD's content for *rel_path* equals *ref*'s content.

    ``git diff --quiet`` exits 0 when there are no differences.
    """
    result: subprocess.CompletedProcess[str] = subprocess.run(
        ["git", "diff", "--quiet", ref, "HEAD", "--", rel_path],
        cwd=str(path),
        capture_output=True,
        text=True,
    )
    return result.returncode == 0


def is_at_factory(path: Path, rel_path: str) -> bool:
    """Return True if HEAD's content for *rel_path* matches factory state."""
    return matches_ref(path, rel_path, factory_ref(path))


def last_commit_time(path: Path) -> datetime | None:
    """Return the commit time of HEAD, or None if no commits exist."""
    result: str = git("log", "-1", "--format=%ct", cwd=path, check=False)
    if not result:
        return None
    try:
        return datetime.fromtimestamp(int(result), tz=timezone.utc)
    except (ValueError, OSError):
        return None


def last_commit_time_for_path(path: Path, rel_path: str) -> datetime | None:
    """Return the commit time of the last commit that touched ``rel_path``."""
    result: str = git("log", "-1", "--format=%ct", "--", rel_path, cwd=path, check=False)
    if not result:
        return None
    try:
        return datetime.fromtimestamp(int(result), tz=timezone.utc)
    except (ValueError, OSError):
        return None


def last_commit_for_path(path: Path, rel_path: str) -> str | None:
    """Return the commit hash of the last commit that touched ``rel_path``."""
    result: str = git("log", "-1", "--format=%H", "--", rel_path, cwd=path, check=False)
    if not result:
        return None
    return result


def local_status(path: Path) -> tuple[str, bool] | None:
    """Return (short_hash, is_dirty) for the repo at path, or None if no commits exist."""
    short_hash: str = git("rev-parse", "--short=7", "HEAD", cwd=path, check=False)
    if not short_hash:
        return None
    status: str = git("status", "--porcelain", cwd=path, check=False)
    return (short_hash, bool(status))
