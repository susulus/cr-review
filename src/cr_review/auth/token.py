"""Token management: header construction and automatic refresh.

Handles all three auth modes (SaaS OAuth, self-hosted PAT, API key)
and provides a unified interface for obtaining auth headers.
"""

from __future__ import annotations

import logging

from cr_review.auth.credentials import (
    REFRESH_TIMEOUT_S,
    TRPC_REFRESH_TOKEN,
    AuthCredentials,
    AuthMode,
)
from cr_review.auth.machine_id import get_or_create_machine_id
from cr_review.auth.storage import save_auth
from cr_review.auth.trpc import TRPCError, trpc_query

log = logging.getLogger(__name__)


def get_auth_headers(creds: AuthCredentials) -> dict[str, str]:
    """Build HTTP headers for API requests based on the auth mode.

    Returns the appropriate headers matching the official CLI's behavior.
    """
    machine_id = get_or_create_machine_id()
    headers: dict[str, str] = {
        "X-CodeRabbit-CLI-ClientId": machine_id,
        "X-CodeRabbit-Client": "cli",
    }

    if creds.mode == AuthMode.API_KEY:
        headers["x-coderabbitai-api-key"] = creds.api_key
    elif creds.mode == AuthMode.SELF_HOSTED:
        headers["Authorization"] = f"Bearer {creds.access_token}"
        # Self-hosted mode omits the organization header
    else:
        # SaaS OAuth
        headers["Authorization"] = f"Bearer {creds.access_token}"
        if creds.org_id:
            headers["x-coderabbitai-organization"] = creds.org_id

    return headers


def get_ws_params(creds: AuthCredentials) -> dict[str, str]:
    """Build WebSocket connection parameters based on auth mode."""
    if creds.mode == AuthMode.API_KEY:
        return {"apiKey": creds.api_key}
    if creds.mode == AuthMode.SELF_HOSTED:
        return {"githubPat": creds.pat}
    # SaaS OAuth
    params: dict[str, str] = {"accessToken": creds.access_token}
    if creds.org_id:
        params["organizationId"] = creds.org_id
    return params


def refresh_token_if_needed(creds: AuthCredentials) -> AuthCredentials:
    """Refresh the access token if it has expired.

    The official CLI marks SaaS tokens as "never expires" (expiresIn=0),
    so refresh is rarely needed. This handles the case where refresh
    is required.

    Returns the (possibly updated) credentials.
    """
    if creds.mode != AuthMode.SAAS:
        return creds

    if not creds.refresh_token:
        log.debug("No refresh token available, skipping refresh")
        return creds

    # expiresIn=0 means "never expires" in the official CLI
    if creds.expires_in == 0:
        log.debug("Token marked as never-expiring, skipping refresh")
        return creds

    log.info("Attempting token refresh...")
    try:
        token_data = trpc_query(
            creds.trpc_base_url,
            TRPC_REFRESH_TOKEN,
            {
                "provider": creds.provider,
                "refreshToken": creds.refresh_token,
                "selfHostedDomain": None,
            },
            timeout=REFRESH_TIMEOUT_S,
        )
    except TRPCError as e:
        log.warning("Token refresh failed: %s", e)
        return creds

    new_access = str(token_data.get("accessToken", ""))
    new_refresh = str(token_data.get("refreshToken", ""))
    new_expires = int(token_data.get("expiresIn", 0))

    if new_access:
        creds.access_token = new_access
        log.info("Access token refreshed successfully")

    if new_refresh:
        creds.refresh_token = new_refresh

    creds.expires_in = new_expires
    save_auth(creds)
    return creds


def make_api_key_credentials(api_key: str) -> AuthCredentials:
    """Create credentials for API key authentication mode.

    API key auth is stateless — no storage, no refresh.
    """
    return AuthCredentials(
        mode=AuthMode.API_KEY,
        api_key=api_key,
    )


def make_self_hosted_credentials(
    pat: str,
    self_hosted_url: str,
) -> AuthCredentials:
    """Create and save credentials for self-hosted authentication mode."""
    creds = AuthCredentials(
        mode=AuthMode.SELF_HOSTED,
        pat=pat,
        self_hosted_url=self_hosted_url.rstrip("/"),
    )
    save_auth(creds)
    return creds
