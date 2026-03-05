"""Tests for cr_review.output.formatter."""

import json

from cr_review.api.client import ReviewResult
from cr_review.api.types import ReviewComment
from cr_review.output.formatter import (
    EXIT_ERROR,
    EXIT_ISSUES,
    EXIT_PASS,
    exit_code_for,
    format_review,
    format_review_json,
    print_review,
    print_review_json,
)


def _make_comment(
    *,
    file_name: str = "app.py",
    title: str = "Bug found",
    comment: str = "Fix this.",
    start_line: int = 10,
    end_line: int = 10,
) -> ReviewComment:
    return ReviewComment(
        id="c1",
        file_name=file_name,
        title=title,
        comment=comment,
        start_line=start_line,
        end_line=end_line,
    )


class TestExitCode:
    def test_pass_when_no_issues(self) -> None:
        result = ReviewResult(completed=True)
        assert exit_code_for(result) == EXIT_PASS

    def test_issues_when_comments_present(self) -> None:
        result = ReviewResult(
            comments=[_make_comment()],
            completed=True,
        )
        assert exit_code_for(result) == EXIT_ISSUES

    def test_error_when_error_set(self) -> None:
        result = ReviewResult(error="something broke")
        assert exit_code_for(result) == EXIT_ERROR

    def test_error_when_not_completed(self) -> None:
        result = ReviewResult(completed=False)
        assert exit_code_for(result) == EXIT_ERROR

    def test_error_takes_precedence_over_comments(self) -> None:
        result = ReviewResult(
            comments=[_make_comment()],
            error="oops",
            completed=True,
        )
        assert exit_code_for(result) == EXIT_ERROR


class TestFormatReview:
    def test_no_issues(self) -> None:
        result = ReviewResult(completed=True)
        output = format_review(result)
        assert "No issues found" in output

    def test_error_message(self) -> None:
        result = ReviewResult(error="connection failed")
        output = format_review(result)
        assert "Error: connection failed" in output

    def test_incomplete_review(self) -> None:
        result = ReviewResult(completed=False)
        output = format_review(result)
        assert "did not complete" in output

    def test_single_comment(self) -> None:
        result = ReviewResult(
            comments=[_make_comment(title="SQL injection", comment="Use params.")],
            completed=True,
        )
        output = format_review(result)
        assert "1 issue(s)" in output
        assert "app.py" in output
        assert "SQL injection" in output
        assert "Use params." in output

    def test_line_range_single_line(self) -> None:
        result = ReviewResult(
            comments=[_make_comment(start_line=5, end_line=5)],
            completed=True,
        )
        output = format_review(result)
        assert "L5:" in output

    def test_line_range_multi_line(self) -> None:
        result = ReviewResult(
            comments=[_make_comment(start_line=5, end_line=12)],
            completed=True,
        )
        output = format_review(result)
        assert "L5-12:" in output

    def test_multiple_files_grouped(self) -> None:
        result = ReviewResult(
            comments=[
                _make_comment(file_name="a.py", title="Issue A"),
                _make_comment(file_name="b.py", title="Issue B"),
                _make_comment(file_name="a.py", title="Issue C"),
            ],
            completed=True,
        )
        output = format_review(result)
        assert "3 issue(s)" in output
        # Both files appear
        assert "a.py" in output
        assert "b.py" in output

    def test_multiline_comment_body(self) -> None:
        result = ReviewResult(
            comments=[_make_comment(comment="Line one.\nLine two.")],
            completed=True,
        )
        output = format_review(result)
        assert "Line one." in output
        assert "Line two." in output


class TestPrintReview:
    def test_prints_to_stdout_and_returns_exit_code(self, capsys: object) -> None:
        result = ReviewResult(completed=True)
        code = print_review(result)
        assert code == EXIT_PASS


class TestFormatReviewJson:
    def test_valid_json(self) -> None:
        result = ReviewResult(completed=True)
        output = format_review_json(result)
        parsed = json.loads(output)
        assert isinstance(parsed, dict)

    def test_no_issues(self) -> None:
        result = ReviewResult(completed=True)
        parsed = json.loads(format_review_json(result))
        assert parsed["completed"] is True
        assert parsed["error"] is None
        assert parsed["comments"] == []

    def test_error_included(self) -> None:
        result = ReviewResult(error="connection failed")
        parsed = json.loads(format_review_json(result))
        assert parsed["error"] == "connection failed"
        assert parsed["completed"] is False

    def test_comment_contains_all_fields(self) -> None:
        comment = ReviewComment(
            id="c1",
            file_name="app.py",
            title="SQL injection",
            comment="Use params.",
            start_line=10,
            end_line=15,
            comment_type="actionable",
            indicator_types=["security"],
            codegen_instructions="fix this",
            fingerprint="abc123",
            suggestions=["use parameterized queries"],
            diff="@@ -10,3 +10,3 @@",
            original_lines=["old code"],
            modified_lines=["new code"],
            has_changes_in_range=True,
            file_status="modified",
            action_status="created",
            timestamp=1700000000,
        )
        result = ReviewResult(comments=[comment], completed=True)
        parsed = json.loads(format_review_json(result))

        assert len(parsed["comments"]) == 1
        c = parsed["comments"][0]
        assert c["id"] == "c1"
        assert c["fileName"] == "app.py"
        assert c["title"] == "SQL injection"
        assert c["comment"] == "Use params."
        assert c["startLine"] == 10
        assert c["endLine"] == 15
        assert c["type"] == "actionable"
        assert c["indicatorTypes"] == ["security"]
        assert c["codegenInstructions"] == "fix this"
        assert c["fingerprint"] == "abc123"
        assert c["suggestions"] == ["use parameterized queries"]
        assert c["diff"] == "@@ -10,3 +10,3 @@"
        assert c["originalLines"] == ["old code"]
        assert c["modifiedLines"] == ["new code"]
        assert c["hasChangesInRange"] is True
        assert c["fileStatus"] == "modified"
        assert c["actionStatus"] == "created"
        assert c["timestamp"] == 1700000000

    def test_multiple_comments(self) -> None:
        result = ReviewResult(
            comments=[
                _make_comment(file_name="a.py", title="Issue A"),
                _make_comment(file_name="b.py", title="Issue B"),
            ],
            completed=True,
        )
        parsed = json.loads(format_review_json(result))
        assert len(parsed["comments"]) == 2
        assert parsed["comments"][0]["fileName"] == "a.py"
        assert parsed["comments"][1]["fileName"] == "b.py"

    def test_uses_camel_case_keys(self) -> None:
        """JSON keys must use camelCase matching the API format."""
        result = ReviewResult(
            comments=[_make_comment()],
            completed=True,
        )
        parsed = json.loads(format_review_json(result))
        c = parsed["comments"][0]
        # Verify camelCase, not snake_case
        assert "fileName" in c
        assert "file_name" not in c
        assert "startLine" in c
        assert "start_line" not in c
        assert "endLine" in c
        assert "end_line" not in c


class TestPrintReviewJson:
    def test_prints_json_and_returns_exit_code_pass(self, capsys: object) -> None:
        result = ReviewResult(completed=True)
        code = print_review_json(result)
        assert code == EXIT_PASS

    def test_returns_exit_code_issues(self) -> None:
        result = ReviewResult(comments=[_make_comment()], completed=True)
        code = print_review_json(result)
        assert code == EXIT_ISSUES

    def test_returns_exit_code_error(self) -> None:
        result = ReviewResult(error="boom")
        code = print_review_json(result)
        assert code == EXIT_ERROR
