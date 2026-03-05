"""Tests for cr_review.api.client."""

from __future__ import annotations

import json
import socket
import struct
import threading
import time
from typing import Any
from unittest.mock import patch

import pytest

from cr_review.api.client import (
    RateLimitError,
    ReviewClient,
    ReviewError,
    _parse_ws_message,
)
from cr_review.api.types import ReviewStatus
from cr_review.api.websocket import _OP_TEXT, WebSocket
from cr_review.auth.credentials import AuthCredentials, AuthMode, OrgInfo
from cr_review.diff.generate import DiffResult
from cr_review.diff.types import FileEntry


def _make_creds() -> AuthCredentials:
    return AuthCredentials(
        mode=AuthMode.SAAS,
        access_token="test-token",
        user_id="user-123",
        user_name="testuser",
        email="test@example.com",
        org=OrgInfo(id="org-456", name="TestOrg"),
    )


def _make_diff() -> DiffResult:
    return DiffResult(
        files=[
            FileEntry(
                filename="hello.py",
                diff="--- a/hello.py\n+++ b/hello.py\n@@ -1 +1 @@\n-old\n+new",
                new_file=False,
                renamed_file=False,
                deleted_file=False,
                file_content="new\n",
            ),
        ],
        head_commit_id="abc123",
        base_commit_id="main",
        raw_diff="raw diff text",
    )


def _make_server_frame(data: str) -> bytes:
    """Build an unmasked text frame."""
    payload = data.encode("utf-8")
    frame = bytearray()
    frame.append(0x80 | _OP_TEXT)
    length = len(payload)
    if length < 126:
        frame.append(length)
    elif length < 65536:
        frame.append(126)
        frame.extend(struct.pack("!H", length))
    else:
        frame.append(127)
        frame.extend(struct.pack("!Q", length))
    frame.extend(payload)
    return bytes(frame)


class TestParseWsMessage:
    def test_valid_subscription_data(self) -> None:
        raw = json.dumps(
            {
                "id": 2,
                "result": {
                    "type": "data",
                    "data": {"type": "state_update", "data": {"status": "analyzing"}},
                },
            }
        )
        msg = _parse_ws_message(raw)
        assert msg is not None
        assert msg["type"] == "state_update"

    def test_non_json_returns_none(self) -> None:
        assert _parse_ws_message("not json") is None

    def test_ack_message_returns_none(self) -> None:
        # ACK messages don't have result.type == "data"
        raw = json.dumps({"id": 1, "result": {"type": "started"}})
        assert _parse_ws_message(raw) is None

    def test_bare_dict_returns_none(self) -> None:
        raw = json.dumps({"some": "data"})
        assert _parse_ws_message(raw) is None


class TestReviewClientPayload:
    @patch("cr_review.api.client.get_or_create_machine_id", return_value="cli/test123")
    def test_build_review_payload(self, _mock_mid: Any) -> None:
        creds = _make_creds()
        client = ReviewClient(creds)
        diff = _make_diff()

        payload = client._build_review_payload(diff, "review-id-1", "0.1.0", "")
        event = payload["extensionEvent"]

        assert event["userId"] == "user-123"
        assert event["userName"] == "testuser"
        assert event["email"] == "test@example.com"
        assert event["clientId"] == "cli/test123"
        assert event["eventType"] == "REVIEW"
        assert event["reviewId"] == "review-id-1"
        assert event["host"] == "cli"
        assert event["version"] == "0.1.0"
        assert event["orgId"] == "org-456"
        assert event["headCommitId"] == "abc123"
        assert event["baseCommitId"] == "main"
        assert len(event["files"]) == 1
        assert event["files"][0]["filename"] == "hello.py"
        assert event["allFiles"] == event["files"]
        assert event["previousState"] is None

    @patch("cr_review.api.client.get_or_create_machine_id", return_value="cli/test123")
    def test_payload_api_key_mode(self, _mock_mid: Any) -> None:
        creds = AuthCredentials(mode=AuthMode.API_KEY, api_key="key-1")
        client = ReviewClient(creds)
        diff = _make_diff()

        payload = client._build_review_payload(diff, "r1", "0.1.0", "")
        event = payload["extensionEvent"]
        # API key mode uses machine_id as fallback for user fields
        assert event["userId"] == "cli/test123"
        assert event["userName"] == "cli/test123"


class TestCollectEvents:
    """Test event collection using a socket pair to simulate the server."""

    def _make_ws_pair(self) -> tuple[WebSocket, socket.socket]:
        c, s = socket.socketpair()
        c.settimeout(5.0)
        s.settimeout(5.0)
        ws = WebSocket(c)
        ws._buffer = b""
        return ws, s

    def _send_event(
        self, server: socket.socket, event_type: str, data: dict[str, Any]
    ) -> None:
        """Send a tRPC subscription event frame."""
        msg = json.dumps(
            {
                "id": 2,
                "result": {
                    "type": "data",
                    "data": {"type": event_type, "data": data},
                },
            }
        )
        server.sendall(_make_server_frame(msg))

    @patch("cr_review.api.client.get_or_create_machine_id", return_value="cli/test123")
    def test_collect_state_updates_and_completion(self, _mock_mid: Any) -> None:
        ws, server = self._make_ws_pair()
        creds = _make_creds()
        client = ReviewClient(creds)

        statuses_received: list[ReviewStatus] = []

        def on_status(s: ReviewStatus) -> None:
            statuses_received.append(s)

        client._status_callback = on_status

        # Send events from server in a thread
        def send_events() -> None:
            time.sleep(0.05)
            self._send_event(server, "state_update", {"status": "setting_up"})
            time.sleep(0.05)
            self._send_event(server, "state_update", {"status": "reviewing"})
            time.sleep(0.05)
            self._send_event(
                server,
                "review_comment",
                {
                    "id": "c1",
                    "fileName": "test.py",
                    "title": "Issue found",
                    "comment": "Details",
                    "startLine": 1,
                    "endLine": 2,
                },
            )
            time.sleep(0.05)
            self._send_event(server, "review_completed", {})

        t = threading.Thread(target=send_events)
        t.start()

        try:
            result = client._collect_events(ws)
            assert result.completed is True
            assert len(result.comments) == 1
            assert result.comments[0].title == "Issue found"
            assert ReviewStatus.SETTING_UP in result.statuses
            assert ReviewStatus.REVIEWING in result.statuses
            assert statuses_received == [
                ReviewStatus.SETTING_UP,
                ReviewStatus.REVIEWING,
            ]
        finally:
            t.join(timeout=5)
            ws.close()
            server.close()

    @patch("cr_review.api.client.get_or_create_machine_id", return_value="cli/test123")
    def test_collect_review_error(self, _mock_mid: Any) -> None:
        ws, server = self._make_ws_pair()
        creds = _make_creds()
        client = ReviewClient(creds)

        def send_error() -> None:
            time.sleep(0.05)
            self._send_event(
                server, "review_error", {"message": "Something went wrong"}
            )

        t = threading.Thread(target=send_error)
        t.start()

        try:
            with pytest.raises(ReviewError, match="Something went wrong"):
                client._collect_events(ws)
        finally:
            t.join(timeout=5)
            ws.close()
            server.close()

    @patch("cr_review.api.client.get_or_create_machine_id", return_value="cli/test123")
    def test_collect_rate_limit_error(self, _mock_mid: Any) -> None:
        ws, server = self._make_ws_pair()
        creds = _make_creds()
        client = ReviewClient(creds)

        def send_rate_limit() -> None:
            time.sleep(0.05)
            self._send_event(
                server,
                "review_error",
                {
                    "message": (
                        "Rate limit exceeded, please try after 5 minutes and 30 seconds"
                    )
                },
            )

        t = threading.Thread(target=send_rate_limit)
        t.start()

        try:
            with pytest.raises(RateLimitError) as exc_info:
                client._collect_events(ws)
            assert exc_info.value.wait_seconds == 330
        finally:
            t.join(timeout=5)
            ws.close()
            server.close()


class TestWsExpectAck:
    def _make_ws_pair(self) -> tuple[WebSocket, socket.socket]:
        c, s = socket.socketpair()
        c.settimeout(5.0)
        s.settimeout(5.0)
        ws = WebSocket(c)
        ws._buffer = b""
        return ws, s

    @patch("cr_review.api.client.get_or_create_machine_id", return_value="cli/test123")
    def test_ack_success(self, _mock_mid: Any) -> None:
        ws, server = self._make_ws_pair()
        creds = _make_creds()
        client = ReviewClient(creds)

        def send_ack() -> None:
            time.sleep(0.05)
            msg = json.dumps({"id": 1, "result": {"type": "started"}})
            server.sendall(_make_server_frame(msg))

        t = threading.Thread(target=send_ack)
        t.start()

        try:
            client._ws_expect_ack(ws, 1)  # Should not raise
        finally:
            t.join(timeout=5)
            ws.close()
            server.close()

    @patch("cr_review.api.client.get_or_create_machine_id", return_value="cli/test123")
    def test_ack_with_error(self, _mock_mid: Any) -> None:
        ws, server = self._make_ws_pair()
        creds = _make_creds()
        client = ReviewClient(creds)

        def send_error() -> None:
            time.sleep(0.05)
            msg = json.dumps({"id": 1, "error": {"message": "Auth failed"}})
            server.sendall(_make_server_frame(msg))

        t = threading.Thread(target=send_error)
        t.start()

        try:
            with pytest.raises(ReviewError, match="Auth failed"):
                client._ws_expect_ack(ws, 1)
        finally:
            t.join(timeout=5)
            ws.close()
            server.close()
