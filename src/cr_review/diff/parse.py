"""Parse unified diff output into structured file entries."""

from __future__ import annotations

import re

from cr_review.diff.types import FileEntry

# Matches the "diff --git a/path b/path" header line.
_DIFF_HEADER_RE = re.compile(r"^diff --git a/(.+?) b/(.+?)$", re.MULTILINE)


def parse_unified_diff(
    raw_diff: str,
    file_contents: dict[str, str],
) -> list[FileEntry]:
    """Parse raw `git diff` output into FileEntry objects.

    Args:
        raw_diff: Complete output of `git diff` (unified format).
        file_contents: Mapping of filename → full file content for
            files that exist after the change. Deleted files should
            not be present.

    Returns:
        List of FileEntry, one per changed file.
    """
    if not raw_diff.strip():
        return []

    # Split by diff headers, keeping the header in each chunk.
    parts = _DIFF_HEADER_RE.split(raw_diff)
    # parts[0] is text before first header (usually empty).
    # Then groups of (a_path, b_path, diff_body) repeat.
    entries: list[FileEntry] = []
    i = 1
    while i + 2 < len(parts):
        a_path = parts[i]
        b_path = parts[i + 1]
        body = parts[i + 2]
        i += 3

        # Reconstruct the full diff text for this file.
        diff_text = f"diff --git a/{a_path} b/{b_path}{body}"
        # Strip trailing newlines but keep one.
        diff_text = diff_text.rstrip("\n") + "\n"

        new_file = _is_new_file(body)
        deleted_file = _is_deleted_file(body)
        renamed_file = a_path != b_path and not new_file and not deleted_file

        # The canonical filename is b_path (destination after rename).
        filename = b_path

        file_content = file_contents.get(filename, "")

        entries.append(
            FileEntry(
                filename=filename,
                diff=diff_text,
                new_file=new_file,
                renamed_file=renamed_file,
                deleted_file=deleted_file,
                file_content=file_content,
            )
        )

    return entries


def _is_new_file(diff_body: str) -> bool:
    """Check if the diff body indicates a newly created file."""
    return "\nnew file mode" in diff_body or "\n--- /dev/null" in diff_body


def _is_deleted_file(diff_body: str) -> bool:
    """Check if the diff body indicates a deleted file."""
    return "\ndeleted file mode" in diff_body or "\n+++ /dev/null" in diff_body
