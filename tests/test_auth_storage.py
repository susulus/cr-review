"""Tests for auth credential storage (auth.json read/write)."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING
from unittest.mock import patch

if TYPE_CHECKING:
    from pathlib import Path

from cr_review.auth.credentials import AuthCredentials, AuthMode, OrgInfo
from cr_review.auth.storage import load_auth, save_auth


def test_save_and_load_saas_credentials(tmp_path: Path) -> None:
    """Round-trip: save SaaS OAuth credentials, then load them back."""
    auth_file = tmp_path / "auth.json"
    creds = AuthCredentials(
        mode=AuthMode.SAAS,
        provider="github",
        access_token="eyJ0eXAiOiJKV1QiLCJhbGciOiJSUzI1NiJ9.test",
        refresh_token="refresh_abc123",
        expires_in=0,
        user_id="00000000-0000-0000-0000-000000000001",
        user_name="testuser",
        email="test@example.com",
        org=OrgInfo(
            id="fa5e59d4-56a2-4b0b-b5c5-3bc938637d7b",
            name="test-org",
            provider="github",
            provider_role="admin",
            provider_user_id="12345",
        ),
    )

    save_auth(creds, path=auth_file)
    loaded = load_auth(path=auth_file)

    assert loaded.mode == AuthMode.SAAS
    assert loaded.access_token == creds.access_token
    assert loaded.refresh_token == creds.refresh_token
    assert loaded.user_name == "testuser"
    assert loaded.org is not None
    assert loaded.org.id == "fa5e59d4-56a2-4b0b-b5c5-3bc938637d7b"
    assert loaded.org.name == "test-org"
    assert loaded.is_authenticated


def test_save_and_load_self_hosted_credentials(tmp_path: Path) -> None:
    """Round-trip for self-hosted PAT credentials."""
    auth_file = tmp_path / "auth.json"
    creds = AuthCredentials(
        mode=AuthMode.SELF_HOSTED,
        pat="ghp_testtoken123",
        self_hosted_url="https://cr.internal.example.com",
    )

    save_auth(creds, path=auth_file)
    loaded = load_auth(path=auth_file)

    assert loaded.mode == AuthMode.SELF_HOSTED
    assert loaded.pat == "ghp_testtoken123"
    assert loaded.self_hosted_url == "https://cr.internal.example.com"
    assert loaded.is_authenticated


def test_load_nonexistent_file(tmp_path: Path) -> None:
    """Loading from a missing file returns unauthenticated credentials."""
    auth_file = tmp_path / "nonexistent.json"
    creds = load_auth(path=auth_file)

    assert not creds.is_authenticated
    assert creds.mode == AuthMode.SAAS
    assert creds.access_token == ""


def test_load_malformed_json(tmp_path: Path) -> None:
    """Loading malformed JSON returns unauthenticated credentials."""
    auth_file = tmp_path / "auth.json"
    auth_file.write_text("not valid json {{{")
    creds = load_auth(path=auth_file)

    assert not creds.is_authenticated


def test_file_permissions(tmp_path: Path) -> None:
    """Auth file is saved with 0600 permissions (user read/write only)."""
    auth_file = tmp_path / "auth.json"
    save_auth(AuthCredentials(), path=auth_file)

    mode = auth_file.stat().st_mode & 0o777
    assert mode == 0o600


def test_json_format_matches_official_cli(tmp_path: Path) -> None:
    """Verify the JSON format matches what the official CLI expects."""
    auth_file = tmp_path / "auth.json"
    creds = AuthCredentials(
        mode=AuthMode.SAAS,
        provider="github",
        access_token="token123",
        refresh_token="refresh456",
        expires_in=0,
        org=OrgInfo(id="org-id", name="my-org"),
    )

    save_auth(creds, path=auth_file)
    data = json.loads(auth_file.read_text())

    # Keys should match official CLI's camelCase format
    assert data["authType"] == "saas"
    assert data["provider"] == "github"
    assert data["accessToken"] == "token123"
    assert data["refreshToken"] == "refresh456"
    assert data["expiresIn"] == 0
    assert data["organization"]["id"] == "org-id"
    assert data["organization"]["organization_name"] == "my-org"


def test_load_official_cli_format(tmp_path: Path) -> None:
    """Verify we can load auth.json files created by the official CLI."""
    auth_file = tmp_path / "auth.json"
    # Simulate what the official CLI would write
    official_data = {
        "authType": "saas",
        "provider": "github",
        "accessToken": "eyJ0eXAiOiJKV1QiLCJhbGciOiJSUzI1NiJ9.official",
        "refreshToken": "official_refresh",
        "expiresIn": 0,
        "userId": "00000000-0000-0000-0000-000000000001",
        "userName": "testuser",
        "email": "user@example.com",
        "organization": {
            "id": "fa5e59d4-56a2-4b0b-b5c5-3bc938637d7b",
            "organization_name": "numtide",
            "provider": "github",
            "provider_role": "admin",
            "provider_user_id": "12345",
        },
    }
    auth_file.write_text(json.dumps(official_data))
    loaded = load_auth(path=auth_file)

    assert loaded.is_authenticated
    assert loaded.access_token == "eyJ0eXAiOiJKV1QiLCJhbGciOiJSUzI1NiJ9.official"
    assert loaded.user_name == "testuser"
    assert loaded.org is not None
    assert loaded.org.name == "numtide"
    assert loaded.org.provider_user_id == "12345"


def test_load_official_cli_keychain_format(tmp_path: Path) -> None:
    """Load the real official CLI format: metadata in JSON, tokens in keychain."""
    auth_file = tmp_path / "auth.json"
    # This is the actual format the official CLI writes (no inline tokens)
    official_data = {
        "expiresAt": "never",
        "provider": "github",
        "user": {
            "user_id": "00000000-0000-0000-0000-000000000001",
            "user_name": "testuser",
            "name": "Test User",
            "provider_user_id": "12345",
            "avatar_url": "https://example.com/avatar.png",
            "email": "user@example.com",
        },
        "currentOrg": {
            "id": "fa5e59d4-56a2-4b0b-b5c5-3bc938637d7b",
            "name": "example-org",
            "provider": "github",
            "provider_role": "cr_admin",
            "provider_organization_id": "33221035",
            "role": "admin",
            "cr_role": "cr_admin",
        },
        "organizations": [
            {
                "id": "fa5e59d4-56a2-4b0b-b5c5-3bc938637d7b",
                "name": "example-org",
                "provider": "github",
            },
        ],
    }
    auth_file.write_text(json.dumps(official_data))

    # Mock keychain to return tokens
    def mock_keychain(account: str) -> str:
        secrets = {
            "accessToken": "eyJ_keychain_access_token",
            "refreshToken": "keychain_refresh_token",
        }
        return secrets.get(account, "")

    with patch(
        "cr_review.auth.storage.read_keychain_secret",
        side_effect=mock_keychain,
    ):
        loaded = load_auth(path=auth_file)

    assert loaded.is_authenticated
    assert loaded.mode == AuthMode.SAAS
    assert loaded.access_token == "eyJ_keychain_access_token"
    assert loaded.refresh_token == "keychain_refresh_token"
    assert loaded.user_name == "testuser"
    assert loaded.user_id == "00000000-0000-0000-0000-000000000001"
    assert loaded.email == "user@example.com"
    assert loaded.provider == "github"
    assert loaded.expires_in == 0
    assert loaded.org is not None
    assert loaded.org.id == "fa5e59d4-56a2-4b0b-b5c5-3bc938637d7b"
    assert loaded.org.name == "example-org"
    assert loaded.org.provider == "github"
    assert loaded.org.provider_role == "cr_admin"


def test_load_official_cli_no_keychain_tokens(tmp_path: Path) -> None:
    """Official format without keychain tokens yields unauthenticated creds."""
    auth_file = tmp_path / "auth.json"
    official_data = {
        "expiresAt": "never",
        "provider": "github",
        "user": {"user_name": "testuser", "email": "test@example.com"},
        "currentOrg": {"id": "org-1", "name": "my-org"},
    }
    auth_file.write_text(json.dumps(official_data))

    # Keychain returns nothing
    with patch("cr_review.auth.storage.read_keychain_secret", return_value=""):
        loaded = load_auth(path=auth_file)

    # Metadata is parsed but auth fails without token
    assert not loaded.is_authenticated
    assert loaded.user_name == "testuser"
    assert loaded.org is not None
    assert loaded.org.name == "my-org"


def test_load_official_cli_self_hosted_via_keychain(tmp_path: Path) -> None:
    """Official format with only githubPAT in keychain → self-hosted mode."""
    auth_file = tmp_path / "auth.json"
    official_data = {
        "provider": "github",
        "user": {"user_name": "selfhosted-user"},
        "currentOrg": {"id": "org-sh", "name": "internal"},
    }
    auth_file.write_text(json.dumps(official_data))

    def mock_keychain(account: str) -> str:
        if account == "githubPAT":
            return "ghp_self_hosted_pat"
        return ""

    with patch(
        "cr_review.auth.storage.read_keychain_secret",
        side_effect=mock_keychain,
    ):
        loaded = load_auth(path=auth_file)

    assert loaded.mode == AuthMode.SELF_HOSTED
    assert loaded.pat == "ghp_self_hosted_pat"
    assert loaded.access_token == ""
