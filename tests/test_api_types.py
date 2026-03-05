"""Tests for cr_review.api.types."""

from cr_review.api.types import ReviewComment, ReviewStatus


class TestReviewStatus:
    def test_from_known_string(self) -> None:
        assert ReviewStatus.from_str("setting_up") == ReviewStatus.SETTING_UP

    def test_from_unknown_string_returns_other(self) -> None:
        assert ReviewStatus.from_str("unknown_status") == ReviewStatus.OTHER

    def test_all_known_statuses_round_trip(self) -> None:
        for status in ReviewStatus:
            assert ReviewStatus.from_str(status.value) == status


class TestReviewComment:
    def test_from_api_full_payload(self) -> None:
        data = {
            "id": "abc-123",
            "fileName": "hello.py",
            "title": "SQL injection vulnerability.",
            "comment": "User input is directly interpolated...",
            "startLine": 15,
            "endLine": 18,
            "type": "actionable",
            "indicatorTypes": ["potential_issue"],
            "codegenInstructions": "Fix the SQL query",
            "fingerprint": "phantom:poseidon:tarantula",
            "suggestions": ["use parameterized queries"],
            "diff": "[No changes in specified line range]",
            "originalLines": [],
            "modifiedLines": [],
            "lineRange": {"start": 15, "end": 18},
            "hasChangesInRange": False,
            "fileStatus": "modified",
            "actionStatus": "created",
            "timestamp": 1772672555482,
        }
        comment = ReviewComment.from_api(data)
        assert comment.id == "abc-123"
        assert comment.file_name == "hello.py"
        assert comment.title == "SQL injection vulnerability."
        assert comment.start_line == 15
        assert comment.end_line == 18
        assert comment.indicator_types == ["potential_issue"]
        assert comment.fingerprint == "phantom:poseidon:tarantula"
        assert comment.has_changes_in_range is False
        assert comment.timestamp == 1772672555482

    def test_from_api_minimal_payload(self) -> None:
        data = {
            "id": "x",
            "fileName": "test.py",
            "title": "Issue",
            "comment": "Details",
            "startLine": 1,
            "endLine": 1,
        }
        comment = ReviewComment.from_api(data)
        assert comment.id == "x"
        assert comment.comment_type == "actionable"  # default
        assert comment.suggestions == []
        assert comment.file_status == "modified"  # default

    def test_from_api_missing_fields_use_defaults(self) -> None:
        comment = ReviewComment.from_api({})
        assert comment.id == ""
        assert comment.file_name == ""
        assert comment.start_line == 0
        assert comment.indicator_types == []
