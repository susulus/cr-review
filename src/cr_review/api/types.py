"""Types for API responses and review events."""

from __future__ import annotations

import enum
import re
from dataclasses import dataclass, field
from typing import Any

# Match a leading **bold** title on the first line of a markdown comment.
_TITLE_RE = re.compile(r"^\*\*(.+?)\*\*")


class ReviewStatus(enum.Enum):
    """Review progress statuses from review_status events."""

    CONNECTING = "connecting_to_review_service"
    SETTING_UP = "setting_up"
    ANALYZING_FILES = "analyzing_files"
    ANALYZING = "analyzing"
    REVIEWING = "reviewing"
    SUMMARIZING = "summarizing"
    REVIEW_STARTED = "review_started"
    REVIEW_SKIPPED = "review_skipped"
    OTHER = "other"

    @classmethod
    def from_str(cls, s: str) -> ReviewStatus:
        """Parse a status string, falling back to OTHER."""
        for member in cls:
            if member.value == s:
                return member
        return cls.OTHER


@dataclass
class ReviewComment:
    """A single review finding from the API.

    See docs/api-spec.md Section 7.2.
    """

    id: str
    file_name: str
    title: str
    comment: str
    start_line: int
    end_line: int
    severity: str = ""
    comment_type: str = "actionable"
    indicator_types: list[str] = field(default_factory=list)
    codegen_instructions: str = ""
    fingerprint: str = ""
    suggestions: list[str] = field(default_factory=list)
    diff: str = ""
    original_lines: list[str] = field(default_factory=list)
    modified_lines: list[str] = field(default_factory=list)
    has_changes_in_range: bool = False
    file_status: str = "modified"
    action_status: str = "created"
    timestamp: int = 0

    @classmethod
    def from_api(cls, data: dict[str, Any]) -> ReviewComment:
        """Parse a review_comment event payload from the API.

        Handles both field naming conventions:
        - Server format: ``filename``, no ``title`` or ``id`` fields
        - Legacy/test format: ``fileName``, ``title``, ``id``

        When ``title`` is absent, extracts it from the leading
        ``**bold text**`` in the comment markdown.
        """
        # Server uses "filename", legacy used "fileName"
        file_name = str(data.get("filename") or data.get("fileName") or "")

        comment = str(data.get("comment", ""))

        # Server omits "title"; extract from leading **bold** in comment
        title = str(data.get("title", ""))
        if not title and comment:
            m = _TITLE_RE.match(comment)
            if m:
                title = m.group(1).strip().rstrip(".")

        return cls(
            id=str(data.get("id", "")),
            file_name=file_name,
            title=title,
            comment=comment,
            start_line=int(data.get("startLine", 0)),
            end_line=int(data.get("endLine", 0)),
            severity=str(data.get("severity", "")),
            comment_type=str(data.get("type", "actionable")),
            indicator_types=list(data.get("indicatorTypes", [])),
            codegen_instructions=str(data.get("codegenInstructions", "")),
            fingerprint=str(data.get("fingerprint", "")),
            suggestions=list(data.get("suggestions", [])),
            diff=str(data.get("diff", "")),
            original_lines=list(data.get("originalLines", [])),
            modified_lines=list(data.get("modifiedLines", [])),
            has_changes_in_range=bool(data.get("hasChangesInRange", False)),
            file_status=str(data.get("fileStatus", "modified")),
            action_status=str(data.get("actionStatus", "created")),
            timestamp=int(data.get("timestamp", 0)),
        )


@dataclass
class LineRange:
    """Line range within a file."""

    start: int
    end: int
