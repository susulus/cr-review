"""Generate git diffs and read file contents for API submission."""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from typing import TYPE_CHECKING

from cr_review.diff.parse import parse_unified_diff

if TYPE_CHECKING:
    from pathlib import Path
from cr_review.diff.types import DiffTarget, DiffTargetKind, FileEntry


class DiffError(Exception):
    """Raised when git diff generation fails."""


@dataclass
class DiffResult:
    """Result of generating a diff.

    Contains the parsed file entries plus metadata needed
    for the review request (commit SHAs, base branch name).
    """

    files: list[FileEntry]
    head_commit_id: str
    base_commit_id: str
    raw_diff: str


def generate_diff(
    target: DiffTarget,
    repo_dir: Path | None = None,
) -> DiffResult:
    """Generate a diff for the given target and parse it into FileEntry objects.

    Args:
        target: What to diff (staged changes, commit range, or branch comparison).
        repo_dir: Git repository root. Defaults to current working directory.

    Returns:
        DiffResult with parsed files and commit metadata.

    Raises:
        DiffError: If git commands fail (not a repo, invalid ref, etc.).
    """
    cwd = str(repo_dir) if repo_dir else None

    raw_diff = _run_git_diff(target, cwd)
    changed_files = _list_changed_files(target, cwd)
    head_sha = _get_head_sha(cwd)
    base_ref = _get_base_ref(target, cwd)

    # Read current file contents for non-deleted files.
    file_contents = _read_file_contents(changed_files, target, cwd)

    files = parse_unified_diff(raw_diff, file_contents)

    return DiffResult(
        files=files,
        head_commit_id=head_sha,
        base_commit_id=base_ref,
        raw_diff=raw_diff,
    )


def _run_git_diff(target: DiffTarget, cwd: str | None) -> str:
    """Run the appropriate git diff command and return raw output."""
    # Force a/ b/ prefixes regardless of user's diff.noprefix setting,
    # since the parser and the CodeRabbit API expect standard unified diff format.
    cmd = ["git", "diff", "--src-prefix=a/", "--dst-prefix=b/"]

    if target.kind == DiffTargetKind.STAGED:
        cmd.append("--cached")
    elif target.kind in (DiffTargetKind.COMMIT_RANGE, DiffTargetKind.BRANCH):
        cmd.append(target.spec)

    # Include renames detection.
    cmd.append("-M")

    return _run_git(cmd, cwd)


def _list_changed_files(target: DiffTarget, cwd: str | None) -> list[str]:
    """List filenames changed in the diff (name-only)."""
    cmd = ["git", "diff", "--name-only"]

    if target.kind == DiffTargetKind.STAGED:
        cmd.append("--cached")
    elif target.kind in (DiffTargetKind.COMMIT_RANGE, DiffTargetKind.BRANCH):
        cmd.append(target.spec)

    output = _run_git(cmd, cwd)
    return [f for f in output.strip().splitlines() if f]


def _get_head_sha(cwd: str | None) -> str:
    """Get the current HEAD commit SHA."""
    return _run_git(["git", "rev-parse", "HEAD"], cwd).strip()


def _get_base_ref(target: DiffTarget, cwd: str | None) -> str:
    """Determine the base reference for the review request.

    The API expects a branch name for baseCommitId when possible.
    """
    if target.kind == DiffTargetKind.STAGED:
        return _get_default_branch(cwd)
    if ".." in target.spec:
        # "main..feature" or "abc123..def456" — use the left side.
        return target.spec.split("..")[0]
    # Single ref like "HEAD~3" — use it directly.
    return target.spec


def _get_default_branch(cwd: str | None) -> str:
    """Read the configured default branch from git config.

    Checks coderabbit.baseBranch → coderabbit.defaultBranch → "main".
    """
    for key in ("coderabbit.baseBranch", "coderabbit.defaultBranch"):
        try:
            value = _run_git(["git", "config", "--get", key], cwd).strip()
            if value:
                return value
        except DiffError:
            continue
    return "main"


def _read_file_contents(
    filenames: list[str],
    target: DiffTarget,
    cwd: str | None,
) -> dict[str, str]:
    """Read the current content of changed files.

    For staged changes, reads from the git index.
    For commit ranges, reads from the head commit.
    """
    contents: dict[str, str] = {}
    for filename in filenames:
        try:
            if target.kind == DiffTargetKind.STAGED:
                # Read from the staging area (index).
                content = _run_git(
                    ["git", "show", f":{filename}"],
                    cwd,
                )
            elif ".." in target.spec:
                # Read from the right side of the range.
                right_ref = target.spec.split("..")[1]
                content = _run_git(
                    ["git", "show", f"{right_ref}:{filename}"],
                    cwd,
                )
            else:
                # Single ref — read from HEAD.
                content = _run_git(
                    ["git", "show", f"HEAD:{filename}"],
                    cwd,
                )
            contents[filename] = content
        except DiffError:
            # File was deleted — no content to read.
            pass
    return contents


def _run_git(cmd: list[str], cwd: str | None) -> str:
    """Run a git command and return stdout.

    Raises DiffError on non-zero exit.
    """
    try:
        result = subprocess.run(  # noqa: S603
            cmd,
            capture_output=True,
            text=True,
            cwd=cwd,
            check=False,
        )
    except FileNotFoundError as e:
        msg = "git is not installed or not in PATH"
        raise DiffError(msg) from e

    if result.returncode != 0:
        msg = f"git command failed: {' '.join(cmd)}\n{result.stderr.strip()}"
        raise DiffError(msg)

    return result.stdout
