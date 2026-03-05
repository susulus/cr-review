"""Git diff generation and parsing for CodeRabbit API submission."""

from cr_review.diff.generate import generate_diff
from cr_review.diff.parse import parse_unified_diff
from cr_review.diff.types import DiffTarget, DiffTargetKind, FileEntry

__all__ = [
    "DiffTarget",
    "DiffTargetKind",
    "FileEntry",
    "generate_diff",
    "parse_unified_diff",
]
