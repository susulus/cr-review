"""Tests for cr-review CLI argument parsing and entrypoint."""

from __future__ import annotations

import io
import json
from unittest import mock

import pytest

from cr_review.api.client import ReviewError, ReviewResult
from cr_review.api.types import ReviewComment
from cr_review.auth.credentials import AuthCredentials, AuthMode
from cr_review.cli import build_parser, main
from cr_review.diff.generate import DiffError, DiffResult
from cr_review.diff.types import DiffTargetKind, FileEntry

# --- Argument parser tests ---


class TestBuildParser:
    def test_no_args_defaults_to_none_target(self) -> None:
        parser = build_parser()
        args = parser.parse_args([])
        assert args.diff_target is None
        assert args.json_output is False
        assert args.verbose is False
        assert args.config is None

    def test_diff_target_positional(self) -> None:
        parser = build_parser()
        args = parser.parse_args(["HEAD~3..HEAD"])
        assert args.diff_target == "HEAD~3..HEAD"

    def test_branch_diff_target(self) -> None:
        parser = build_parser()
        args = parser.parse_args(["main..feature"])
        assert args.diff_target == "main..feature"

    def test_json_flag(self) -> None:
        parser = build_parser()
        args = parser.parse_args(["--json"])
        assert args.json_output is True

    def test_verbose_flag(self) -> None:
        parser = build_parser()
        args = parser.parse_args(["--verbose"])
        assert args.verbose is True

    def test_verbose_short_flag(self) -> None:
        parser = build_parser()
        args = parser.parse_args(["-v"])
        assert args.verbose is True

    def test_config_flag(self) -> None:
        parser = build_parser()
        args = parser.parse_args(["--config", "/path/to/config.yml"])
        assert args.config == "/path/to/config.yml"

    def test_config_short_flag(self) -> None:
        parser = build_parser()
        args = parser.parse_args(["-c", "/path/to/config.yml"])
        assert args.config == "/path/to/config.yml"

    def test_api_key_flag(self) -> None:
        parser = build_parser()
        args = parser.parse_args(["--api-key", "test-key-123"])
        assert args.api_key == "test-key-123"

    def test_version_flag(self) -> None:
        parser = build_parser()
        with pytest.raises(SystemExit) as exc_info:
            parser.parse_args(["--version"])
        assert exc_info.value.code == 0

    def test_combined_flags(self) -> None:
        parser = build_parser()
        args = parser.parse_args(
            ["--verbose", "--json", "--config", "cfg.yml", "main..dev"]
        )
        assert args.verbose is True
        assert args.json_output is True
        assert args.config == "cfg.yml"
        assert args.diff_target == "main..dev"


# --- Helper fixtures ---


def _make_creds(authenticated: bool = True) -> AuthCredentials:
    if authenticated:
        return AuthCredentials(
            mode=AuthMode.SAAS,
            access_token="tok-123",
            org=mock.MagicMock(id="org-1"),
        )
    return AuthCredentials(mode=AuthMode.SAAS)


def _make_diff_result() -> DiffResult:
    return DiffResult(
        files=[
            FileEntry(
                filename="test.py",
                diff="--- a/test.py\n+++ b/test.py\n@@ -1 +1 @@\n-old\n+new",
                new_file=False,
                renamed_file=False,
                deleted_file=False,
                file_content="new\n",
            )
        ],
        head_commit_id="abc123",
        base_commit_id="main",
        raw_diff="--- a/test.py\n+++ b/test.py",
    )


def _make_review_result(
    *, comments: bool = False, error: str | None = None
) -> ReviewResult:
    result = ReviewResult(completed=True)
    if error:
        result.error = error
        result.completed = False
    if comments:
        result.comments = [
            ReviewComment(
                id="c1",
                file_name="test.py",
                title="Use list comprehension",
                comment="Consider using a list comprehension here.",
                start_line=5,
                end_line=5,
            )
        ]
    return result


# --- Main entrypoint tests ---


_AUTH_PATCH = "cr_review.cli.load_auth"
_REFRESH_PATCH = "cr_review.cli.refresh_token_if_needed"
_DIFF_PATCH = "cr_review.cli.generate_diff"
_CLIENT_PATCH = "cr_review.cli.ReviewClient"


class TestMainEntrypoint:
    def test_no_args_reviews_staged(self) -> None:
        """cr-review with no args should create a staged DiffTarget."""
        creds = _make_creds()
        with (
            mock.patch(_AUTH_PATCH, return_value=creds),
            mock.patch(_REFRESH_PATCH, return_value=creds),
            mock.patch(_DIFF_PATCH, return_value=_make_diff_result()) as mock_diff,
            mock.patch(_CLIENT_PATCH) as mock_client_cls,
        ):
            mock_client_cls.return_value.submit_review.return_value = (
                _make_review_result()
            )
            code = main([])

        assert code == 0
        call_args = mock_diff.call_args
        target = call_args[0][0]
        assert target.kind == DiffTargetKind.STAGED

    def test_commit_range_target(self) -> None:
        """cr-review HEAD~3..HEAD should parse as commit range."""
        creds = _make_creds()
        with (
            mock.patch(_AUTH_PATCH, return_value=creds),
            mock.patch(_REFRESH_PATCH, return_value=creds),
            mock.patch(_DIFF_PATCH, return_value=_make_diff_result()) as mock_diff,
            mock.patch(_CLIENT_PATCH) as mock_client_cls,
        ):
            mock_client_cls.return_value.submit_review.return_value = (
                _make_review_result()
            )
            main(["HEAD~3..HEAD"])

        target = mock_diff.call_args[0][0]
        assert target.kind == DiffTargetKind.COMMIT_RANGE
        assert target.spec == "HEAD~3..HEAD"

    def test_branch_diff_target(self) -> None:
        """cr-review main..feature should parse as commit range (branch diff)."""
        creds = _make_creds()
        with (
            mock.patch(_AUTH_PATCH, return_value=creds),
            mock.patch(_REFRESH_PATCH, return_value=creds),
            mock.patch(_DIFF_PATCH, return_value=_make_diff_result()) as mock_diff,
            mock.patch(_CLIENT_PATCH) as mock_client_cls,
        ):
            mock_client_cls.return_value.submit_review.return_value = (
                _make_review_result()
            )
            main(["main..feature"])

        target = mock_diff.call_args[0][0]
        assert target.spec == "main..feature"

    def test_not_authenticated_error(self) -> None:
        """Should exit with error when not authenticated."""
        creds = _make_creds(authenticated=False)
        with mock.patch(_AUTH_PATCH, return_value=creds):
            code = main([])
        assert code == 2

    def test_api_key_overrides_stored_creds(self) -> None:
        """--api-key should bypass stored credentials."""
        with (
            mock.patch(_DIFF_PATCH, return_value=_make_diff_result()),
            mock.patch(_CLIENT_PATCH) as mock_client_cls,
        ):
            mock_client_cls.return_value.submit_review.return_value = (
                _make_review_result()
            )
            code = main(["--api-key", "my-key"])

        assert code == 0
        # Verify the client was created with API key credentials
        init_call = mock_client_cls.call_args
        creds_used = init_call[0][0]
        assert creds_used.mode == AuthMode.API_KEY
        assert creds_used.api_key == "my-key"

    def test_diff_error_exits_with_error_code(self) -> None:
        """DiffError should result in exit code 2."""
        creds = _make_creds()
        with (
            mock.patch(_AUTH_PATCH, return_value=creds),
            mock.patch(_REFRESH_PATCH, return_value=creds),
            mock.patch(_DIFF_PATCH, side_effect=DiffError("not a git repo")),
        ):
            code = main([])
        assert code == 2

    def test_no_changes_exits_zero(self) -> None:
        """No changed files should exit with 0."""
        creds = _make_creds()
        empty_diff = DiffResult(
            files=[], head_commit_id="abc", base_commit_id="main", raw_diff=""
        )
        with (
            mock.patch(_AUTH_PATCH, return_value=creds),
            mock.patch(_REFRESH_PATCH, return_value=creds),
            mock.patch(_DIFF_PATCH, return_value=empty_diff),
        ):
            code = main([])
        assert code == 0

    def test_review_error_exits_with_error_code(self) -> None:
        """ReviewError should result in exit code 2."""
        creds = _make_creds()
        with (
            mock.patch(_AUTH_PATCH, return_value=creds),
            mock.patch(_REFRESH_PATCH, return_value=creds),
            mock.patch(_DIFF_PATCH, return_value=_make_diff_result()),
            mock.patch(_CLIENT_PATCH) as mock_client_cls,
        ):
            mock_client_cls.return_value.submit_review.side_effect = ReviewError(
                "connection failed"
            )
            code = main([])
        assert code == 2

    def test_issues_found_exits_one(self) -> None:
        """Review with comments should exit with code 1."""
        creds = _make_creds()
        with (
            mock.patch(_AUTH_PATCH, return_value=creds),
            mock.patch(_REFRESH_PATCH, return_value=creds),
            mock.patch(_DIFF_PATCH, return_value=_make_diff_result()),
            mock.patch(_CLIENT_PATCH) as mock_client_cls,
        ):
            mock_client_cls.return_value.submit_review.return_value = (
                _make_review_result(comments=True)
            )
            code = main([])
        assert code == 1

    def test_json_output_mode(self) -> None:
        """--json should produce valid JSON output."""
        creds = _make_creds()
        with (
            mock.patch(_AUTH_PATCH, return_value=creds),
            mock.patch(_REFRESH_PATCH, return_value=creds),
            mock.patch(_DIFF_PATCH, return_value=_make_diff_result()),
            mock.patch(_CLIENT_PATCH) as mock_client_cls,
            mock.patch("sys.stdout", new_callable=io.StringIO) as mock_stdout,
        ):
            mock_client_cls.return_value.submit_review.return_value = (
                _make_review_result(comments=True)
            )
            code = main(["--json"])

        output = json.loads(mock_stdout.getvalue())
        assert output["completed"] is True
        assert len(output["comments"]) == 1
        assert output["comments"][0]["fileName"] == "test.py"
        assert code == 1

    def test_verbose_calls_configure_logging(self) -> None:
        """--verbose should configure logging at DEBUG level."""
        creds = _make_creds()
        empty_diff = DiffResult(
            files=[], head_commit_id="abc", base_commit_id="main", raw_diff=""
        )
        with (
            mock.patch(_AUTH_PATCH, return_value=creds),
            mock.patch(_REFRESH_PATCH, return_value=creds),
            mock.patch(_DIFF_PATCH, return_value=empty_diff),
            mock.patch("cr_review.cli._configure_logging") as mock_log_cfg,
        ):
            main(["--verbose"])
        mock_log_cfg.assert_called_once_with(verbose=True)

    def test_version_prints_version(self) -> None:
        """--version should print version and exit."""
        with pytest.raises(SystemExit) as exc_info:
            main(["--version"])
        assert exc_info.value.code == 0
