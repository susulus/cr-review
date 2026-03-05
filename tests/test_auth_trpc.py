"""Tests for the tRPC client."""

from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread
from typing import Any, ClassVar
from urllib.parse import parse_qs, urlparse

import pytest

from cr_review.auth.trpc import TRPCError, trpc_query


class _MockHandler(BaseHTTPRequestHandler):
    """Mock tRPC server that echoes back the request."""

    response_data: ClassVar[dict[str, Any]] = {}
    last_path: str = ""
    last_input: dict[str, Any] | None = None

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        _MockHandler.last_path = parsed.path

        qs = parse_qs(parsed.query)
        if "input" in qs:
            _MockHandler.last_input = json.loads(qs["input"][0])

        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(_MockHandler.response_data).encode())

    def log_message(self, fmt: str, *args: Any) -> None:
        pass


@pytest.fixture
def mock_server() -> tuple[str, HTTPServer]:
    """Start a mock HTTP server and return (base_url, server)."""
    _MockHandler.response_data = {}
    _MockHandler.last_path = ""
    _MockHandler.last_input = None

    server = HTTPServer(("127.0.0.1", 0), _MockHandler)
    port = server.server_address[1]
    thread = Thread(target=server.handle_request, daemon=True)
    thread.start()
    return f"http://127.0.0.1:{port}", server


def test_trpc_query_unwraps_result(
    mock_server: tuple[str, HTTPServer],
) -> None:
    """tRPC query unwraps result.data from response."""
    base_url, server = mock_server
    _MockHandler.response_data = {
        "result": {
            "data": {"accessToken": "token123", "expiresIn": 0},
        }
    }

    endpoint = "accessToken.getAccessAndRefreshToken"
    result = trpc_query(base_url, endpoint, {"code": "abc"})
    assert result == {"accessToken": "token123", "expiresIn": 0}
    assert _MockHandler.last_path == "/accessToken.getAccessAndRefreshToken"
    assert _MockHandler.last_input == {"code": "abc"}
    server.server_close()


def test_trpc_query_handles_batched_response(
    mock_server: tuple[str, HTTPServer],
) -> None:
    """tRPC query handles batched response (array of results)."""
    base_url, server = mock_server
    _MockHandler.response_data = [
        {
            "result": {
                "data": [{"id": "org-1", "organization_name": "test"}],
            }
        }
    ]

    result = trpc_query(base_url, "organizations.getAllOrgs")
    assert result == [{"id": "org-1", "organization_name": "test"}]
    server.server_close()


def test_trpc_query_connection_error() -> None:
    """tRPC query raises TRPCError on connection failure."""
    with pytest.raises(TRPCError, match="Network error"):
        trpc_query("http://127.0.0.1:1", "test.endpoint", timeout=1.0)
