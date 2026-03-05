"""Types for git diff generation and API submission."""

from __future__ import annotations

import enum
from dataclasses import dataclass


class DiffTargetKind(enum.Enum):
    """What kind of diff to generate."""

    STAGED = "staged"
    COMMIT_RANGE = "commit_range"
    BRANCH = "branch"


@dataclass(frozen=True)
class DiffTarget:
    """Specifies which changes to diff.

    Examples:
        DiffTarget.staged()           — staged changes (default)
        DiffTarget.commit_range("HEAD~3..HEAD")
        DiffTarget.branch("main..feature")
    """

    kind: DiffTargetKind
    spec: str = ""

    @classmethod
    def staged(cls) -> DiffTarget:
        return cls(kind=DiffTargetKind.STAGED)

    @classmethod
    def commit_range(cls, spec: str) -> DiffTarget:
        return cls(kind=DiffTargetKind.COMMIT_RANGE, spec=spec)

    @classmethod
    def branch(cls, spec: str) -> DiffTarget:
        return cls(kind=DiffTargetKind.BRANCH, spec=spec)

    @classmethod
    def from_arg(cls, arg: str | None) -> DiffTarget:
        """Parse a CLI argument into a DiffTarget.

        None or empty string → staged changes.
        Contains '..' → branch or commit range.
        """
        if not arg:
            return cls.staged()
        if ".." not in arg:
            return cls.commit_range(arg)
        # Both branch and commit range use the same .. syntax;
        # we call it commit_range since git handles both transparently.
        return cls.commit_range(arg)


@dataclass
class FileEntry:
    """A file entry matching the CodeRabbit API FileEntry schema.

    See docs/api-spec.md Section 7.1.
    """

    filename: str
    diff: str
    new_file: bool
    renamed_file: bool
    deleted_file: bool
    file_content: str

    def to_api_dict(self) -> dict[str, str | bool]:
        """Serialize to the API JSON format (camelCase keys)."""
        return {
            "filename": self.filename,
            "diff": self.diff,
            "newFile": self.new_file,
            "renamedFile": self.renamed_file,
            "deletedFile": self.deleted_file,
            "fileContent": self.file_content,
        }
