"""Integration tests with mocked WebSocket API responses.

Tests the end-to-end review flow from CLI entrypoint through to formatted
output, using a fake WebSocket that replays captured tRPC WS protocol
messages. No network access required.
"""

from __future__ import annotations

import io
import json
import queue
import threading
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any
from unittest import mock

import pytest

from cr_review.api.client import ReviewClient, ReviewError
from cr_review.api.types import ReviewStatus
from cr_review.api.websocket import WebSocketError
from cr_review.auth.credentials import AuthCredentials, AuthMode, OrgInfo
from cr_review.cli import main
from cr_review.diff.generate import DiffResult
from cr_review.diff.types import FileEntry

if TYPE_CHECKING:
    from collections.abc import Sequence


# ---------------------------------------------------------------------------
# Fake WebSocket that replays scripted tRPC WS messages via queues
# ---------------------------------------------------------------------------


class FakeWebSocket:
    """A fake WebSocket that replays scripted server responses.

    Instead of real sockets, uses thread-safe queues for message passing.
    The server-side logic runs in a background thread, reading client
    messages and sending scripted responses following the tRPC WS protocol.

    Protocol flow:
    1. Client sends registerClient mutation → server ACKs (id=1)
    2. Client sends subscribeToEvents subscription → (no ACK)
    3. Client sends requestFullReview mutation → server ACKs (id=3)
    4. Server streams subscription events until review_completed/error
    """

    def __init__(
        self,
        ack_messages: Sequence[dict[str, Any]],
        event_messages: Sequence[dict[str, Any]],
    ) -> None:
        self._client_to_server: queue.Queue[str | None] = queue.Queue()
        self._server_to_client: queue.Queue[str | None] = queue.Queue()
        self._acks = list(ack_messages)
        self._events = list(event_messages)
        self._closed = False
        self._received_payloads: list[str] = []
        self._thread = threading.Thread(target=self._server_loop, daemon=True)
        self._thread.start()

    @property
    def received_payloads(self) -> list[str]:
        """Messages received from the client, for assertions."""
        return self._received_payloads

    def send(self, text: str) -> None:
        """Client sends a message (called by ReviewClient)."""
        if self._closed:
            msg = "WebSocket is closed"
            raise WebSocketError(msg)
        self._client_to_server.put(text)

    def recv(self, timeout: float | None = None) -> str:
        """Client receives a message (called by ReviewClient)."""
        if self._closed:
            msg = "WebSocket is closed"
            raise WebSocketError(msg)
        try:
            msg = self._server_to_client.get(timeout=timeout or 5.0)
        except queue.Empty:
            msg = "WebSocket receive timed out"
            raise WebSocketError(msg) from None
        if msg is None:
            self._closed = True
            msg = "WebSocket closed by server"
            raise WebSocketError(msg)
        return msg

    def close(self) -> None:
        """Client closes the connection."""
        self._closed = True
        # Signal server to stop if it's waiting
        self._client_to_server.put(None)

    def _server_loop(self) -> None:
        """Background thread: simulate the server side of the WS protocol."""
        try:
            # Phase 0: connectionParams message (no ACK)
            client_msg = self._client_to_server.get(timeout=5.0)
            if client_msg is None:
                return
            self._received_payloads.append(client_msg)

            # Phase 1: registerClient mutation → ACK
            client_msg = self._client_to_server.get(timeout=5.0)
            if client_msg is None:
                return
            self._received_payloads.append(client_msg)
            if self._acks:
                self._server_to_client.put(json.dumps(self._acks[0]))

            # Phase 2: subscribeToEvents subscription (no ACK needed for data)
            client_msg = self._client_to_server.get(timeout=5.0)
            if client_msg is None:
                return
            self._received_payloads.append(client_msg)

            # Phase 3: requestFullReview mutation → ACK
            client_msg = self._client_to_server.get(timeout=5.0)
            if client_msg is None:
                return
            self._received_payloads.append(client_msg)
            if len(self._acks) > 1:
                self._server_to_client.put(json.dumps(self._acks[1]))

            # Phase 4: Stream subscription events
            for event in self._events:
                self._server_to_client.put(json.dumps(event))

            # Signal end of stream
            self._server_to_client.put(None)
        except queue.Empty:
            pass


# ---------------------------------------------------------------------------
# Captured API response fixtures (matching real mitmproxy-style recordings)
# ---------------------------------------------------------------------------


def _ack(msg_id: int) -> dict[str, Any]:
    """tRPC WS ACK for a mutation."""
    return {"id": msg_id, "result": {"type": "started"}}


def _state_update(status: str) -> dict[str, Any]:
    """Subscription event: review_status (server format).

    The server sends ``"type": "review_status"`` with the status nested
    under ``"payload": {"reviewStatus": ...}``.
    """
    return {
        "id": 2,
        "result": {
            "type": "data",
            "data": {
                "type": "review_status",
                "payload": {"reviewStatus": status},
            },
        },
    }


@dataclass
class _CommentParams:
    """Parameters for building a review_comment test event."""

    comment_id: str = "c1"
    file_name: str = "main.py"
    title: str = "Use pathlib"
    comment: str = "Consider using pathlib.Path instead of os.path."
    start_line: int = 10
    end_line: int = 10
    comment_type: str = "actionable"


def _review_comment(**kwargs: Any) -> dict[str, Any]:
    """Subscription event: review_comment (server format)."""
    p = _CommentParams(**kwargs)
    return {
        "id": 2,
        "result": {
            "type": "data",
            "data": {
                "type": "review_comment",
                "payload": {
                    "id": p.comment_id,
                    "fileName": p.file_name,
                    "title": p.title,
                    "comment": p.comment,
                    "startLine": p.start_line,
                    "endLine": p.end_line,
                    "type": p.comment_type,
                    "indicatorTypes": ["suggestion"],
                    "codegenInstructions": "",
                    "fingerprint": "fp-abc123",
                    "suggestions": [],
                    "diff": "",
                    "originalLines": ["import os"],
                    "modifiedLines": ["from pathlib import Path"],
                    "hasChangesInRange": True,
                    "fileStatus": "modified",
                    "actionStatus": "created",
                    "timestamp": 1709600000,
                },
            },
        },
    }


def _review_completed() -> dict[str, Any]:
    """Subscription event: review_completed (server format)."""
    return {
        "id": 2,
        "result": {
            "type": "data",
            "data": {
                "type": "review_completed",
                "payload": {},
            },
        },
    }


def _review_error(message: str) -> dict[str, Any]:
    """Subscription event: review_error (server format)."""
    return {
        "id": 2,
        "result": {
            "type": "data",
            "data": {
                "type": "review_error",
                "payload": {"message": message},
            },
        },
    }


def _rate_limit_exceeded(wait_time: str) -> dict[str, Any]:
    """Subscription event: rate_limit_exceeded (server format)."""
    return {
        "id": 2,
        "result": {
            "type": "data",
            "data": {
                "type": "rate_limit_exceeded",
                "payload": {"waitTime": wait_time, "isPaidUser": False},
            },
        },
    }


# ---------------------------------------------------------------------------
# Test fixtures
# ---------------------------------------------------------------------------


def _make_api_key_creds() -> AuthCredentials:
    return AuthCredentials(mode=AuthMode.API_KEY, api_key="test-api-key-123")


def _make_oauth_creds() -> AuthCredentials:
    return AuthCredentials(
        mode=AuthMode.SAAS,
        access_token="tok-oauth-test",
        org=OrgInfo(id="org-42", name="TestOrg"),
        user_id="user-1",
        user_name="testuser",
        email="test@example.com",
    )


def _make_diff_result(
    *,
    filename: str = "main.py",
    diff_text: str = (
        "--- a/main.py\n+++ b/main.py\n"
        "@@ -1 +1 @@\n-import os\n+from pathlib import Path"
    ),
    content: str = "from pathlib import Path\n",
) -> DiffResult:
    return DiffResult(
        files=[
            FileEntry(
                filename=filename,
                diff=diff_text,
                new_file=False,
                renamed_file=False,
                deleted_file=False,
                file_content=content,
            )
        ],
        head_commit_id="abc123def456",
        base_commit_id="main",
        raw_diff=diff_text,
    )


def _make_fake_ws(
    ack_messages: Sequence[dict[str, Any]],
    event_messages: Sequence[dict[str, Any]],
) -> FakeWebSocket:
    return FakeWebSocket(ack_messages, event_messages)


# ---------------------------------------------------------------------------
# Integration tests: ReviewClient with fake WebSocket
# ---------------------------------------------------------------------------


class TestReviewClientIntegration:
    """Test ReviewClient against a fake WebSocket replaying captured responses."""

    def test_successful_review_with_comments(self) -> None:
        """Full review flow: connect, register, subscribe, review, complete."""
        fake_ws = _make_fake_ws(
            ack_messages=[_ack(1), _ack(3)],
            event_messages=[
                _state_update("analyzing"),
                _state_update("reviewing"),
                _review_comment(),
                _review_completed(),
            ],
        )

        creds = _make_api_key_creds()
        client = ReviewClient(creds)
        diff = _make_diff_result()

        with mock.patch("cr_review.api.client.WebSocket") as mock_ws_cls:
            mock_ws_cls.connect.return_value = fake_ws
            result = client.submit_review(diff, version="0.1.0")

        assert result.completed is True
        assert len(result.comments) == 1
        assert result.comments[0].file_name == "main.py"
        assert result.comments[0].title == "Use pathlib"
        assert result.comments[0].fingerprint == "fp-abc123"
        assert result.error is None

    def test_successful_review_no_comments(self) -> None:
        """Clean code: review completes with no issues found."""
        fake_ws = _make_fake_ws(
            ack_messages=[_ack(1), _ack(3)],
            event_messages=[
                _state_update("analyzing"),
                _state_update("reviewing"),
                _review_completed(),
            ],
        )

        creds = _make_api_key_creds()
        client = ReviewClient(creds)
        diff = _make_diff_result()

        with mock.patch("cr_review.api.client.WebSocket") as mock_ws_cls:
            mock_ws_cls.connect.return_value = fake_ws
            result = client.submit_review(diff, version="0.1.0")

        assert result.completed is True
        assert len(result.comments) == 0
        assert result.error is None

    def test_review_with_multiple_comments(self) -> None:
        """Review returning multiple comments across different files."""
        fake_ws = _make_fake_ws(
            ack_messages=[_ack(1), _ack(3)],
            event_messages=[
                _state_update("analyzing"),
                _review_comment(
                    comment_id="c1",
                    file_name="main.py",
                    title="Use pathlib",
                    start_line=10,
                    end_line=10,
                ),
                _review_comment(
                    comment_id="c2",
                    file_name="utils.py",
                    title="Missing type annotation",
                    comment="Add return type annotation.",
                    start_line=25,
                    end_line=30,
                ),
                _review_comment(
                    comment_id="c3",
                    file_name="main.py",
                    title="Unused import",
                    comment="Remove unused import 'sys'.",
                    start_line=1,
                    end_line=1,
                ),
                _review_completed(),
            ],
        )

        creds = _make_api_key_creds()
        client = ReviewClient(creds)
        diff = _make_diff_result()

        with mock.patch("cr_review.api.client.WebSocket") as mock_ws_cls:
            mock_ws_cls.connect.return_value = fake_ws
            result = client.submit_review(diff, version="0.1.0")

        assert result.completed is True
        assert len(result.comments) == 3
        filenames = [c.file_name for c in result.comments]
        assert "main.py" in filenames
        assert "utils.py" in filenames

    def test_review_error_from_server(self) -> None:
        """Server sends a review_error event (non-rate-limit)."""
        fake_ws = _make_fake_ws(
            ack_messages=[_ack(1), _ack(3)],
            event_messages=[
                _state_update("analyzing"),
                _review_error("Internal server error: model unavailable"),
            ],
        )

        creds = _make_api_key_creds()
        client = ReviewClient(creds)
        diff = _make_diff_result()

        with mock.patch("cr_review.api.client.WebSocket") as mock_ws_cls:
            mock_ws_cls.connect.return_value = fake_ws
            with pytest.raises(ReviewError, match="model unavailable"):
                client.submit_review(diff, version="0.1.0")

    def test_status_callback_receives_all_statuses(self) -> None:
        """Status callback should be called for each state_update event."""
        fake_ws = _make_fake_ws(
            ack_messages=[_ack(1), _ack(3)],
            event_messages=[
                _state_update("analyzing_files"),
                _state_update("analyzing"),
                _state_update("reviewing"),
                _state_update("summarizing"),
                _review_completed(),
            ],
        )

        statuses_received: list[ReviewStatus] = []
        creds = _make_api_key_creds()
        client = ReviewClient(creds, status_callback=statuses_received.append)
        diff = _make_diff_result()

        with mock.patch("cr_review.api.client.WebSocket") as mock_ws_cls:
            mock_ws_cls.connect.return_value = fake_ws
            result = client.submit_review(diff, version="0.1.0")

        assert result.completed is True
        assert len(statuses_received) == 4
        assert statuses_received[0] == ReviewStatus.ANALYZING_FILES
        assert statuses_received[1] == ReviewStatus.ANALYZING
        assert statuses_received[2] == ReviewStatus.REVIEWING
        assert statuses_received[3] == ReviewStatus.SUMMARIZING

    def test_payload_contains_expected_fields(self) -> None:
        """Verify the requestFullReview payload has all required API fields."""
        fake_ws = _make_fake_ws(
            ack_messages=[_ack(1), _ack(3)],
            event_messages=[_review_completed()],
        )

        creds = _make_oauth_creds()
        client = ReviewClient(creds)
        diff = _make_diff_result()

        with mock.patch("cr_review.api.client.WebSocket") as mock_ws_cls:
            mock_ws_cls.connect.return_value = fake_ws
            client.submit_review(diff, version="1.2.3")

        # The fourth client payload is the requestFullReview mutation
        # (0=connectionParams, 1=register, 2=subscribe, 3=review)
        assert len(fake_ws.received_payloads) == 4
        review_msg = json.loads(fake_ws.received_payloads[3])
        assert review_msg["method"] == "mutation"
        assert review_msg["params"]["path"] == "vsCode.requestFullReview"

        event = review_msg["params"]["input"]["extensionEvent"]
        assert event["userId"] == "user-1"
        assert event["userName"] == "testuser"
        assert event["email"] == "test@example.com"
        assert event["eventType"] == "REVIEW"
        assert event["version"] == "1.2.3"
        assert event["host"] == "cli"
        assert event["headCommitId"] == "abc123def456"
        assert event["baseCommitId"] == "main"
        assert len(event["files"]) == 1


# ---------------------------------------------------------------------------
# Integration tests: Full CLI → output pipeline
# ---------------------------------------------------------------------------

_AUTH_PATCH = "cr_review.cli.load_auth"
_REFRESH_PATCH = "cr_review.cli.refresh_token_if_needed"
_DIFF_PATCH = "cr_review.cli.generate_diff"
_WS_PATCH = "cr_review.api.client.WebSocket"


class TestCLIIntegration:
    """End-to-end CLI tests with mocked API responses.

    These test the full pipeline: CLI args → auth → diff → API client → output.
    Only the WebSocket transport and git/auth storage are mocked.
    """

    def test_cli_review_with_issues_plain_text(self) -> None:
        """CLI with issues should print plain text output and exit 1."""
        fake_ws = _make_fake_ws(
            ack_messages=[_ack(1), _ack(3)],
            event_messages=[
                _state_update("reviewing"),
                _review_comment(
                    file_name="app.py",
                    title="Security: SQL injection risk",
                    comment="Use parameterized queries.",
                    start_line=42,
                    end_line=45,
                ),
                _review_completed(),
            ],
        )

        with (
            mock.patch(_DIFF_PATCH, return_value=_make_diff_result()),
            mock.patch(_WS_PATCH) as mock_ws_cls,
            mock.patch("sys.stdout", new_callable=io.StringIO) as mock_stdout,
        ):
            mock_ws_cls.connect.return_value = fake_ws
            code = main(["--api-key", "test-key"])

        assert code == 1
        output = mock_stdout.getvalue()
        assert "1 issue(s)" in output
        assert "app.py" in output
        assert "SQL injection" in output
        assert "parameterized queries" in output

    def test_cli_review_clean_code(self) -> None:
        """CLI with no issues should print clean message and exit 0."""
        fake_ws = _make_fake_ws(
            ack_messages=[_ack(1), _ack(3)],
            event_messages=[
                _state_update("reviewing"),
                _review_completed(),
            ],
        )

        with (
            mock.patch(_DIFF_PATCH, return_value=_make_diff_result()),
            mock.patch(_WS_PATCH) as mock_ws_cls,
            mock.patch("sys.stdout", new_callable=io.StringIO) as mock_stdout,
        ):
            mock_ws_cls.connect.return_value = fake_ws
            code = main(["--api-key", "test-key"])

        assert code == 0
        output = mock_stdout.getvalue()
        assert "No issues found" in output

    def test_cli_review_json_output(self) -> None:
        """CLI --json should produce valid JSON with all comment fields."""
        fake_ws = _make_fake_ws(
            ack_messages=[_ack(1), _ack(3)],
            event_messages=[
                _review_comment(
                    comment_id="json-test-1",
                    file_name="config.py",
                    title="Hardcoded secret",
                    comment="Use environment variables for secrets.",
                    start_line=5,
                    end_line=5,
                ),
                _review_completed(),
            ],
        )

        with (
            mock.patch(_DIFF_PATCH, return_value=_make_diff_result()),
            mock.patch(_WS_PATCH) as mock_ws_cls,
            mock.patch("sys.stdout", new_callable=io.StringIO) as mock_stdout,
        ):
            mock_ws_cls.connect.return_value = fake_ws
            code = main(["--api-key", "test-key", "--json"])

        assert code == 1
        result = json.loads(mock_stdout.getvalue())
        assert result["completed"] is True
        assert result["error"] is None
        assert len(result["comments"]) == 1
        c = result["comments"][0]
        assert c["id"] == "json-test-1"
        assert c["fileName"] == "config.py"
        assert c["title"] == "Hardcoded secret"
        assert c["startLine"] == 5
        assert c["endLine"] == 5
        assert c["fingerprint"] == "fp-abc123"
        assert c["hasChangesInRange"] is True
        assert c["fileStatus"] == "modified"
        assert c["actionStatus"] == "created"

    def test_cli_review_with_oauth_creds(self) -> None:
        """CLI with stored OAuth credentials should work end-to-end."""
        fake_ws = _make_fake_ws(
            ack_messages=[_ack(1), _ack(3)],
            event_messages=[_review_completed()],
        )

        creds = _make_oauth_creds()
        with (
            mock.patch(_AUTH_PATCH, return_value=creds),
            mock.patch(_REFRESH_PATCH, return_value=creds),
            mock.patch(_DIFF_PATCH, return_value=_make_diff_result()),
            mock.patch(_WS_PATCH) as mock_ws_cls,
            mock.patch("sys.stdout", new_callable=io.StringIO),
        ):
            mock_ws_cls.connect.return_value = fake_ws
            code = main([])

        assert code == 0

    def test_cli_review_error_produces_exit_2(self) -> None:
        """CLI should exit 2 when the API returns a review_error."""
        fake_ws = _make_fake_ws(
            ack_messages=[_ack(1), _ack(3)],
            event_messages=[
                _review_error("Quota exceeded"),
            ],
        )

        with (
            mock.patch(_DIFF_PATCH, return_value=_make_diff_result()),
            mock.patch(_WS_PATCH) as mock_ws_cls,
            mock.patch("sys.stderr", new_callable=io.StringIO) as mock_stderr,
        ):
            mock_ws_cls.connect.return_value = fake_ws
            code = main(["--api-key", "test-key"])

        assert code == 2
        assert "Quota exceeded" in mock_stderr.getvalue()

    def test_cli_no_changes_skips_api(self) -> None:
        """CLI with no diff changes should not call the API at all."""
        empty_diff = DiffResult(
            files=[], head_commit_id="abc", base_commit_id="main", raw_diff=""
        )
        with (
            mock.patch(_DIFF_PATCH, return_value=empty_diff),
            mock.patch(_WS_PATCH) as mock_ws_cls,
            mock.patch("sys.stdout", new_callable=io.StringIO) as mock_stdout,
        ):
            code = main(["--api-key", "test-key"])

        # WebSocket should never be called
        mock_ws_cls.connect.assert_not_called()
        assert code == 0
        assert "No changes" in mock_stdout.getvalue()
