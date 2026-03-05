"""OAuth browser-based authentication flow.

Replicates the official CLI's OAuth flow:
1. Generate a random state parameter
2. Open the browser to CodeRabbit's login page
3. Listen on a local HTTP server for the callback
4. Exchange the authorization code for tokens via tRPC
5. Fetch orgs and let user select one
6. Save credentials
"""

from __future__ import annotations

import http.server
import logging
import threading
import uuid
import webbrowser
from typing import ClassVar
from urllib.parse import parse_qs, urlparse

from cr_review.auth.credentials import (
    AUTH_TIMEOUT_MS,
    OAUTH_LOGIN_URL,
    TRPC_BASE_URL,
    TRPC_GET_ORGS,
    TRPC_GET_TOKENS,
    AuthCredentials,
    AuthMode,
    OrgInfo,
)
from cr_review.auth.storage import save_auth
from cr_review.auth.trpc import TRPCError, trpc_query

log = logging.getLogger(__name__)

# Local callback server port — we intercept the custom URI redirect
# by having the browser show a page that posts the params to localhost.
CALLBACK_PORT = 19256


class _CallbackHandler(http.server.BaseHTTPRequestHandler):
    """HTTP handler that captures OAuth callback parameters."""

    callback_params: ClassVar[dict[str, str]] = {}
    callback_received = threading.Event()

    def do_GET(self) -> None:
        """Handle the OAuth callback redirect."""
        parsed = urlparse(self.path)
        params = parse_qs(parsed.query)

        # Extract single-value params
        for key in ("code", "provider", "state", "redirect_uri", "selfHostedDomain"):
            values = params.get(key, [])
            if values:
                _CallbackHandler.callback_params[key] = values[0]

        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(
            b"<html><body><h2>Authentication successful!</h2>"
            b"<p>You can close this tab and return to the terminal.</p>"
            b"</body></html>"
        )
        _CallbackHandler.callback_received.set()

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        """Suppress default HTTP server logging."""
        log.debug(format, *args)


def login_oauth(
    base_url: str = TRPC_BASE_URL,
    timeout_ms: int = AUTH_TIMEOUT_MS,
) -> AuthCredentials:
    """Run the full OAuth login flow.

    Opens the user's browser, waits for callback, exchanges code for tokens,
    fetches organizations, and returns complete credentials.

    Raises TRPCError on API failures, TimeoutError if callback not received.
    """
    state = str(uuid.uuid4())

    # Reset callback state
    _CallbackHandler.callback_params = {}
    _CallbackHandler.callback_received.clear()

    # Start local server to receive the callback
    server = http.server.HTTPServer(("127.0.0.1", CALLBACK_PORT), _CallbackHandler)
    server_thread = threading.Thread(target=server.handle_request, daemon=True)
    server_thread.start()

    # The official CLI uses a custom URI scheme (coderabbit-cli://auth-callback).
    # Since we can't register a custom URI handler portably, we redirect to
    # localhost instead and have our callback page forward the params.
    redirect_uri = f"http://127.0.0.1:{CALLBACK_PORT}/callback"

    login_url = (
        f"{OAUTH_LOGIN_URL}?client=cli&state={state}&redirect_uri={redirect_uri}"
    )

    log.info("Opening browser for authentication...")
    log.debug("Login URL: %s", login_url)
    webbrowser.open(login_url)

    # Wait for callback
    timeout_s = timeout_ms / 1000
    if not _CallbackHandler.callback_received.wait(timeout=timeout_s):
        server.server_close()
        msg = f"Authentication timed out after {timeout_s}s. Please try again."
        raise TimeoutError(msg)
    server.server_close()

    params = _CallbackHandler.callback_params
    log.debug("Callback received with params: %s", list(params.keys()))

    # Validate state
    if params.get("state") != state:
        msg = f"State mismatch: expected {state}, got {params.get('state')}"
        raise TRPCError(msg)

    code = params.get("code", "")
    provider = params.get("provider", "github")
    self_hosted_domain = params.get("selfHostedDomain")

    if not code:
        msg = "No authorization code received in callback"
        raise TRPCError(msg)

    # Exchange code for tokens
    token_data = trpc_query(
        base_url,
        TRPC_GET_TOKENS,
        {
            "code": code,
            "redirectUri": redirect_uri,
            "provider": provider,
            "selfHostedDomain": self_hosted_domain,
        },
    )

    access_token = str(token_data.get("accessToken", ""))
    refresh_token = str(token_data.get("refreshToken", ""))
    expires_in = int(token_data.get("expiresIn", 0))

    if not access_token:
        msg = "No access token in token exchange response"
        raise TRPCError(msg)

    # Fetch organizations
    auth_headers = {"Authorization": f"Bearer {access_token}"}
    orgs_data = trpc_query(base_url, TRPC_GET_ORGS, headers=auth_headers)

    org = _select_org(orgs_data)

    creds = AuthCredentials(
        mode=AuthMode.SAAS,
        provider=provider,
        access_token=access_token,
        refresh_token=refresh_token,
        expires_in=expires_in,
        org=org,
    )

    save_auth(creds)
    log.info("Authentication successful! Organization: %s", org.name if org else "none")
    return creds


def _select_org(orgs_data: object) -> OrgInfo | None:
    """Select an organization from the list.

    If there's only one org, select it automatically.
    If multiple, prompt the user interactively.
    """
    if not isinstance(orgs_data, list) or not orgs_data:
        return None

    orgs = [
        OrgInfo(
            id=str(o.get("id", "")),
            name=str(o.get("organization_name", "")),
            provider=str(o.get("provider", "github")),
            provider_role=str(o.get("provider_role", "")),
            provider_user_id=str(o.get("provider_user_id", "")),
        )
        for o in orgs_data
        if isinstance(o, dict)
    ]

    if not orgs:
        return None

    if len(orgs) == 1:
        return orgs[0]

    # Multiple orgs — prompt user
    print("\nAvailable organizations:")
    for i, org in enumerate(orgs, 1):
        print(f"  {i}. {org.name}")

    while True:
        try:
            choice = input(f"\nSelect organization (1-{len(orgs)}): ").strip()
            idx = int(choice) - 1
            if 0 <= idx < len(orgs):
                return orgs[idx]
        except (ValueError, EOFError):
            pass
        print(f"Please enter a number between 1 and {len(orgs)}")
