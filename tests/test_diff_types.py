"""Tests for diff types and DiffTarget parsing."""

from __future__ import annotations

from cr_review.diff.types import DiffTarget, DiffTargetKind, FileEntry


def test_staged_target() -> None:
    """DiffTarget.staged() creates a STAGED target."""
    t = DiffTarget.staged()
    assert t.kind == DiffTargetKind.STAGED
    assert t.spec == ""


def test_commit_range_target() -> None:
    """DiffTarget.commit_range() preserves the spec."""
    t = DiffTarget.commit_range("HEAD~3..HEAD")
    assert t.kind == DiffTargetKind.COMMIT_RANGE
    assert t.spec == "HEAD~3..HEAD"


def test_branch_target() -> None:
    """DiffTarget.branch() preserves the spec."""
    t = DiffTarget.branch("main..feature")
    assert t.kind == DiffTargetKind.BRANCH
    assert t.spec == "main..feature"


def test_from_arg_none() -> None:
    """from_arg(None) returns staged."""
    assert DiffTarget.from_arg(None) == DiffTarget.staged()


def test_from_arg_empty() -> None:
    """from_arg('') returns staged."""
    assert DiffTarget.from_arg("") == DiffTarget.staged()


def test_from_arg_range() -> None:
    """from_arg with '..' returns commit_range."""
    t = DiffTarget.from_arg("main..feature")
    assert t.kind == DiffTargetKind.COMMIT_RANGE
    assert t.spec == "main..feature"


def test_from_arg_single_ref() -> None:
    """from_arg with a single ref (no ..) returns commit_range."""
    t = DiffTarget.from_arg("HEAD~3")
    assert t.kind == DiffTargetKind.COMMIT_RANGE
    assert t.spec == "HEAD~3"


def test_file_entry_to_api_dict() -> None:
    """FileEntry.to_api_dict() uses camelCase keys."""
    entry = FileEntry(
        filename="src/main.py",
        diff="diff --git a/src/main.py b/src/main.py\n...",
        new_file=True,
        renamed_file=False,
        deleted_file=False,
        file_content="print('hello')\n",
    )
    d = entry.to_api_dict()
    assert d == {
        "filename": "src/main.py",
        "diff": "diff --git a/src/main.py b/src/main.py\n...",
        "newFile": True,
        "renamedFile": False,
        "deletedFile": False,
        "fileContent": "print('hello')\n",
    }
