"""Tests for AuthCredentials properties and auth modes."""

from __future__ import annotations

from cr_review.auth.credentials import AuthCredentials, AuthMode, OrgInfo


def test_saas_is_authenticated() -> None:
    """SaaS mode is authenticated when access_token is present."""
    creds = AuthCredentials(mode=AuthMode.SAAS, access_token="token")
    assert creds.is_authenticated

    creds_empty = AuthCredentials(mode=AuthMode.SAAS, access_token="")
    assert not creds_empty.is_authenticated


def test_api_key_is_authenticated() -> None:
    """API key mode is authenticated when api_key is present."""
    creds = AuthCredentials(mode=AuthMode.API_KEY, api_key="key123")
    assert creds.is_authenticated

    creds_empty = AuthCredentials(mode=AuthMode.API_KEY)
    assert not creds_empty.is_authenticated


def test_self_hosted_is_authenticated() -> None:
    """Self-hosted mode needs both PAT and URL."""
    creds = AuthCredentials(
        mode=AuthMode.SELF_HOSTED,
        pat="ghp_token",
        self_hosted_url="https://cr.example.com",
    )
    assert creds.is_authenticated

    # Missing URL
    creds_no_url = AuthCredentials(mode=AuthMode.SELF_HOSTED, pat="ghp_token")
    assert not creds_no_url.is_authenticated

    # Missing PAT
    creds_no_pat = AuthCredentials(
        mode=AuthMode.SELF_HOSTED, self_hosted_url="https://cr.example.com"
    )
    assert not creds_no_pat.is_authenticated


def test_org_id_saas() -> None:
    """SaaS mode returns the org's ID."""
    creds = AuthCredentials(
        mode=AuthMode.SAAS,
        org=OrgInfo(id="org-123", name="test"),
    )
    assert creds.org_id == "org-123"


def test_org_id_self_hosted() -> None:
    """Self-hosted mode always returns 'self-hosted'."""
    creds = AuthCredentials(mode=AuthMode.SELF_HOSTED)
    assert creds.org_id == "self-hosted"


def test_trpc_base_url_saas() -> None:
    """SaaS mode uses the default tRPC URL."""
    creds = AuthCredentials(mode=AuthMode.SAAS)
    assert creds.trpc_base_url == "https://app.coderabbit.ai/trpc"


def test_trpc_base_url_self_hosted() -> None:
    """Self-hosted mode derives tRPC URL from self_hosted_url."""
    creds = AuthCredentials(
        mode=AuthMode.SELF_HOSTED,
        self_hosted_url="https://cr.internal.example.com",
    )
    assert creds.trpc_base_url == "https://cr.internal.example.com/trpc"


def test_ws_url_saas() -> None:
    """SaaS mode uses the default WebSocket URL."""
    creds = AuthCredentials(mode=AuthMode.SAAS)
    assert creds.ws_url == "wss://ide.coderabbit.ai/ws"


def test_ws_url_self_hosted() -> None:
    """Self-hosted derives WebSocket URL from self_hosted_url."""
    creds = AuthCredentials(
        mode=AuthMode.SELF_HOSTED,
        self_hosted_url="https://cr.internal.example.com",
    )
    assert creds.ws_url == "wss://cr.internal.example.com/ws"

    # HTTP should map to ws://
    creds_http = AuthCredentials(
        mode=AuthMode.SELF_HOSTED,
        self_hosted_url="http://cr.local",
    )
    assert creds_http.ws_url == "ws://cr.local/ws"
