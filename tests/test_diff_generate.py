"""Integration tests for diff generation using real git repos."""

from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING

import pytest

from cr_review.diff.generate import DiffError, DiffResult, generate_diff

if TYPE_CHECKING:
    from pathlib import Path
from cr_review.diff.types import DiffTarget


def _git(args: list[str], cwd: Path) -> str:
    cmd = ["git", *args]
    result = subprocess.run(  # noqa: S603
        cmd,
        capture_output=True,
        text=True,
        cwd=cwd,
        check=True,
    )
    return result.stdout


def _init_repo(tmp_path: Path) -> Path:
    """Create a minimal git repo with one commit."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(["init", "-b", "main"], repo)
    _git(["config", "user.email", "test@test.com"], repo)
    _git(["config", "user.name", "Test"], repo)
    (repo / "readme.txt").write_text("initial\n")
    _git(["add", "readme.txt"], repo)
    _git(["commit", "-m", "initial"], repo)
    return repo


def test_staged_changes(tmp_path: Path) -> None:
    """Staged changes are detected and parsed correctly."""
    repo = _init_repo(tmp_path)

    # Modify and stage a file.
    (repo / "readme.txt").write_text("modified\n")
    _git(["add", "readme.txt"], repo)

    result = generate_diff(DiffTarget.staged(), repo_dir=repo)
    assert isinstance(result, DiffResult)
    assert len(result.files) == 1
    assert result.files[0].filename == "readme.txt"
    assert result.files[0].file_content == "modified\n"
    assert not result.files[0].new_file
    assert not result.files[0].deleted_file
    assert result.head_commit_id  # non-empty SHA


def test_staged_new_file(tmp_path: Path) -> None:
    """Staged new file is detected as new."""
    repo = _init_repo(tmp_path)

    (repo / "new.py").write_text("print('hi')\n")
    _git(["add", "new.py"], repo)

    result = generate_diff(DiffTarget.staged(), repo_dir=repo)
    assert len(result.files) == 1
    assert result.files[0].new_file
    assert result.files[0].file_content == "print('hi')\n"


def test_staged_deleted_file(tmp_path: Path) -> None:
    """Staged deletion is detected."""
    repo = _init_repo(tmp_path)

    _git(["rm", "readme.txt"], repo)

    result = generate_diff(DiffTarget.staged(), repo_dir=repo)
    assert len(result.files) == 1
    assert result.files[0].deleted_file
    assert result.files[0].file_content == ""


def test_commit_range(tmp_path: Path) -> None:
    """Commit range diff works."""
    repo = _init_repo(tmp_path)

    # Make a second commit.
    (repo / "readme.txt").write_text("updated\n")
    _git(["add", "readme.txt"], repo)
    _git(["commit", "-m", "update"], repo)

    result = generate_diff(DiffTarget.commit_range("HEAD~1..HEAD"), repo_dir=repo)
    assert len(result.files) == 1
    assert result.files[0].filename == "readme.txt"
    assert result.files[0].file_content == "updated\n"
    assert result.base_commit_id == "HEAD~1"


def test_branch_comparison(tmp_path: Path) -> None:
    """Branch comparison diff works."""
    repo = _init_repo(tmp_path)

    # Create a feature branch with a change.
    _git(["checkout", "-b", "feature"], repo)
    (repo / "feature.py").write_text("def feature(): pass\n")
    _git(["add", "feature.py"], repo)
    _git(["commit", "-m", "add feature"], repo)

    result = generate_diff(DiffTarget.commit_range("main..feature"), repo_dir=repo)
    assert len(result.files) == 1
    assert result.files[0].filename == "feature.py"
    assert result.files[0].new_file
    assert result.base_commit_id == "main"


def test_no_staged_changes(tmp_path: Path) -> None:
    """No staged changes returns empty file list."""
    repo = _init_repo(tmp_path)

    result = generate_diff(DiffTarget.staged(), repo_dir=repo)
    assert result.files == []
    assert result.head_commit_id  # still has a HEAD


def test_invalid_repo_raises(tmp_path: Path) -> None:
    """Non-git directory raises DiffError."""
    not_a_repo = tmp_path / "empty"
    not_a_repo.mkdir()

    with pytest.raises(DiffError):
        generate_diff(DiffTarget.staged(), repo_dir=not_a_repo)


def test_default_branch_fallback(tmp_path: Path) -> None:
    """base_commit_id falls back to 'main' for staged changes."""
    repo = _init_repo(tmp_path)

    (repo / "readme.txt").write_text("changed\n")
    _git(["add", "readme.txt"], repo)

    result = generate_diff(DiffTarget.staged(), repo_dir=repo)
    assert result.base_commit_id == "main"


def test_api_dict_round_trip(tmp_path: Path) -> None:
    """FileEntry.to_api_dict() produces correct structure after generate."""
    repo = _init_repo(tmp_path)

    (repo / "api.py").write_text("x = 1\n")
    _git(["add", "api.py"], repo)

    result = generate_diff(DiffTarget.staged(), repo_dir=repo)
    assert len(result.files) == 1

    d = result.files[0].to_api_dict()
    assert d["filename"] == "api.py"
    assert d["newFile"] is True
    assert d["deletedFile"] is False
    assert d["renamedFile"] is False
    assert d["fileContent"] == "x = 1\n"
    assert isinstance(d["diff"], str)
    assert "diff --git" in d["diff"]
