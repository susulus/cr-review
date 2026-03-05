"""Output formatting for review results (plain text and JSON)."""

from __future__ import annotations

import json
import sys
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from cr_review.api.client import ReviewResult
    from cr_review.api.types import ReviewComment

# Exit codes
EXIT_PASS = 0
EXIT_ISSUES = 1
EXIT_ERROR = 2


def format_review(result: ReviewResult) -> str:
    """Format a ReviewResult as readable plain text.

    Returns a string suitable for printing to stdout.
    """
    if result.error:
        return f"Error: {result.error}\n"

    if not result.completed:
        return "Error: Review did not complete.\n"

    if not result.comments:
        return "No issues found.\n"

    lines: list[str] = []
    lines.append(f"Found {len(result.comments)} issue(s):\n")

    # Group comments by file
    by_file: dict[str, list[ReviewComment]] = {}
    for comment in result.comments:
        by_file.setdefault(comment.file_name, []).append(comment)

    for file_name, comments in by_file.items():
        lines.append(f"  {file_name}")
        for comment in comments:
            _format_comment(comment, lines)

    return "\n".join(lines)


def _format_comment(comment: ReviewComment, lines: list[str]) -> None:
    """Append formatted lines for a single review comment."""
    location = _format_location(comment)
    severity = f"[{comment.severity}] " if comment.severity else ""
    lines.append(f"    {location} {severity}{comment.title}")
    if comment.comment:
        lines.extend(f"      {line}" for line in comment.comment.splitlines())
    if comment.codegen_instructions:
        lines.append("")
        lines.append("      🤖 AI agent prompt:")
        lines.extend(
            f"        {line}" for line in comment.codegen_instructions.splitlines()
        )
    lines.append("")


def exit_code_for(result: ReviewResult) -> int:
    """Return the appropriate exit code for a review result.

    - 0: no issues found
    - 1: issues found
    - 2: error
    """
    if result.error or not result.completed:
        return EXIT_ERROR
    if result.comments:
        return EXIT_ISSUES
    return EXIT_PASS


def print_review(result: ReviewResult) -> int:
    """Print formatted review to stdout and return the exit code."""
    sys.stdout.write(format_review(result))
    return exit_code_for(result)


def _comment_to_dict(comment: ReviewComment) -> dict[str, Any]:
    """Serialize a ReviewComment to a JSON-compatible dict with all fields."""
    return {
        "id": comment.id,
        "fileName": comment.file_name,
        "title": comment.title,
        "comment": comment.comment,
        "startLine": comment.start_line,
        "endLine": comment.end_line,
        "severity": comment.severity,
        "type": comment.comment_type,
        "indicatorTypes": comment.indicator_types,
        "codegenInstructions": comment.codegen_instructions,
        "fingerprint": comment.fingerprint,
        "suggestions": comment.suggestions,
        "diff": comment.diff,
        "originalLines": comment.original_lines,
        "modifiedLines": comment.modified_lines,
        "hasChangesInRange": comment.has_changes_in_range,
        "fileStatus": comment.file_status,
        "actionStatus": comment.action_status,
        "timestamp": comment.timestamp,
    }


def format_review_json(result: ReviewResult) -> str:
    """Format a ReviewResult as a JSON string.

    Returns a JSON string containing all review details.
    """
    output: dict[str, Any] = {
        "completed": result.completed,
        "error": result.error,
        "summary": result.summary,
        "comments": [_comment_to_dict(c) for c in result.comments],
    }
    return json.dumps(output, indent=2)


def print_review_json(result: ReviewResult) -> int:
    """Print JSON-formatted review to stdout and return the exit code."""
    sys.stdout.write(format_review_json(result) + "\n")
    return exit_code_for(result)


def _format_location(comment: ReviewComment) -> str:
    """Format the line range for display."""
    if comment.start_line == comment.end_line:
        return f"L{comment.start_line}:"
    return f"L{comment.start_line}-{comment.end_line}:"
