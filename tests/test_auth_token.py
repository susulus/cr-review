"""Tests for token management: header construction and refresh."""

from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread
from typing import TYPE_CHECKING, Any
from unittest.mock import patch

if TYPE_CHECKING:
    from pathlib import Path

from cr_review.auth.credentials import AuthCredentials, AuthMode, OrgInfo
from cr_review.auth.token import (
    get_auth_headers,
    get_ws_params,
    make_api_key_credentials,
    make_self_hosted_credentials,
    refresh_token_if_needed,
)


def test_saas_headers() -> None:
    """SaaS OAuth headers include Bearer token and org ID."""
    creds = AuthCredentials(
        mode=AuthMode.SAAS,
        access_token="jwt_token_123",
        org=OrgInfo(id="org-uuid", name="test-org"),
    )

    mock_target = "cr_review.auth.token.get_or_create_machine_id"
    with patch(mock_target, return_value="cli/abc123"):
        headers = get_auth_headers(creds)

    assert headers["Authorization"] == "Bearer jwt_token_123"
    assert headers["x-coderabbitai-organization"] == "org-uuid"
    assert headers["X-CodeRabbit-CLI-ClientId"] == "cli/abc123"
    assert headers["X-CodeRabbit-Client"] == "cli"


def test_api_key_headers() -> None:
    """API key mode uses x-coderabbitai-api-key header."""
    creds = AuthCredentials(mode=AuthMode.API_KEY, api_key="apikey_xyz")

    with patch("cr_review.auth.token.get_or_create_machine_id", return_value="cli/abc"):
        headers = get_auth_headers(creds)

    assert headers["x-coderabbitai-api-key"] == "apikey_xyz"
    assert "Authorization" not in headers
    assert "x-coderabbitai-organization" not in headers


def test_self_hosted_headers() -> None:
    """Self-hosted mode has Bearer token but no organization header."""
    creds = AuthCredentials(
        mode=AuthMode.SELF_HOSTED,
        access_token="sh_token",
        self_hosted_url="https://cr.example.com",
    )

    with patch("cr_review.auth.token.get_or_create_machine_id", return_value="cli/abc"):
        headers = get_auth_headers(creds)

    assert headers["Authorization"] == "Bearer sh_token"
    assert "x-coderabbitai-organization" not in headers


def test_ws_params_saas() -> None:
    """SaaS WebSocket params include accessToken and organizationId."""
    creds = AuthCredentials(
        mode=AuthMode.SAAS,
        access_token="ws_token",
        org=OrgInfo(id="org-1", name="test"),
    )
    params = get_ws_params(creds)
    assert params["accessToken"] == "ws_token"
    assert params["organizationId"] == "org-1"


def test_ws_params_api_key() -> None:
    """API key WebSocket params."""
    creds = AuthCredentials(mode=AuthMode.API_KEY, api_key="key")
    params = get_ws_params(creds)
    assert params == {"apiKey": "key"}


def test_ws_params_self_hosted() -> None:
    """Self-hosted WebSocket params use githubPat."""
    creds = AuthCredentials(mode=AuthMode.SELF_HOSTED, pat="ghp_test")
    params = get_ws_params(creds)
    assert params == {"githubPat": "ghp_test"}


def test_make_api_key_credentials() -> None:
    """API key credentials are stateless."""
    creds = make_api_key_credentials("my_api_key")
    assert creds.mode == AuthMode.API_KEY
    assert creds.api_key == "my_api_key"
    assert creds.is_authenticated


def test_make_self_hosted_credentials() -> None:
    """Self-hosted credentials are saved to disk."""
    with patch("cr_review.auth.token.save_auth") as mock_save:
        creds = make_self_hosted_credentials(
            pat="ghp_abc",
            self_hosted_url="https://cr.example.com/",
        )
        mock_save.assert_called_once_with(creds)

    assert creds.mode == AuthMode.SELF_HOSTED
    assert creds.pat == "ghp_abc"
    assert creds.self_hosted_url == "https://cr.example.com"  # trailing slash stripped
    assert creds.is_authenticated


def test_refresh_skips_non_saas() -> None:
    """Refresh is a no-op for non-SaaS modes."""
    creds = AuthCredentials(mode=AuthMode.API_KEY, api_key="key")
    result = refresh_token_if_needed(creds)
    assert result is creds  # unchanged


def test_refresh_skips_never_expiring() -> None:
    """Refresh is skipped when expiresIn=0 (never expires)."""
    creds = AuthCredentials(
        mode=AuthMode.SAAS,
        access_token="token",
        refresh_token="refresh",
        expires_in=0,
    )
    result = refresh_token_if_needed(creds)
    assert result.access_token == "token"  # unchanged


def test_refresh_calls_trpc(tmp_path: Path) -> None:
    """Token refresh calls the tRPC endpoint and updates credentials."""

    class _Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            response: dict[str, Any] = {
                "result": {
                    "data": {
                        "accessToken": "new_access_token",
                        "refreshToken": "new_refresh_token",
                        "expiresIn": 0,
                    }
                }
            }
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(response).encode())

        def log_message(self, fmt: str, *args: Any) -> None:
            pass

    server = HTTPServer(("127.0.0.1", 0), _Handler)
    port = server.server_address[1]
    thread = Thread(target=server.handle_request, daemon=True)
    thread.start()

    creds = AuthCredentials(
        mode=AuthMode.SAAS,
        access_token="old_token",
        refresh_token="old_refresh",
        expires_in=3600,  # non-zero triggers refresh
    )
    # Override the tRPC base URL to point at our mock server
    creds.self_hosted_url = ""  # ensure we use TRPC_BASE_URL
    mock_url = f"http://127.0.0.1:{port}"
    with (
        patch("cr_review.auth.token.save_auth"),
        patch.object(
            type(creds),
            "trpc_base_url",
            new_callable=lambda: property(lambda self: mock_url),
        ),
    ):
        result = refresh_token_if_needed(creds)

    assert result.access_token == "new_access_token"
    assert result.refresh_token == "new_refresh_token"
    assert result.expires_in == 0
    server.server_close()
