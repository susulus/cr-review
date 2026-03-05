"""Authentication credential types and configuration constants."""

from __future__ import annotations

import enum
from dataclasses import dataclass, field
from pathlib import Path


class AuthMode(enum.Enum):
    """Authentication modes supported by CodeRabbit CLI."""

    SAAS = "saas"
    SELF_HOSTED = "self_hosted"
    API_KEY = "api_key"


# Base URLs
TRPC_BASE_URL = "https://app.coderabbit.ai/trpc"
WEBSOCKET_URL = "wss://ide.coderabbit.ai/ws"

# OAuth constants
OAUTH_LOGIN_URL = "https://app.coderabbit.ai/login"
OAUTH_REDIRECT_URI = "coderabbit-cli://auth-callback"

# Auth file location (matches official CLI)
AUTH_DIR = Path.home() / ".coderabbit"
AUTH_FILE = AUTH_DIR / "auth.json"

# tRPC endpoints
TRPC_GET_TOKENS = "accessToken.getAccessAndRefreshToken"
TRPC_REFRESH_TOKEN = "accessToken.refreshToken"  # noqa: S105
TRPC_GET_ORGS = "organizations.getAllOrgs"

# Timeouts
AUTH_TIMEOUT_MS = 30_000
REFRESH_TIMEOUT_S = 5


@dataclass
class OrgInfo:
    """Organization information from CodeRabbit."""

    id: str
    name: str
    provider: str = "github"
    provider_role: str = ""
    provider_user_id: str = ""


@dataclass
class AuthCredentials:
    """Stored authentication credentials.

    Matches the structure in ~/.coderabbit/auth.json used by the official CLI.
    """

    mode: AuthMode = AuthMode.SAAS
    provider: str = "github"
    access_token: str = ""
    refresh_token: str = ""
    expires_in: int = 0
    user_id: str = ""
    user_name: str = ""
    email: str = ""
    org: OrgInfo | None = None
    self_hosted_url: str = ""
    pat: str = ""
    api_key: str = ""
    # API key mode doesn't persist — it's passed per invocation
    extra: dict[str, object] = field(default_factory=dict)

    @property
    def is_authenticated(self) -> bool:
        """Check if credentials are sufficient for API calls."""
        if self.mode == AuthMode.API_KEY:
            return bool(self.api_key)
        if self.mode == AuthMode.SELF_HOSTED:
            return bool(self.pat and self.self_hosted_url)
        # SaaS OAuth
        return bool(self.access_token)

    @property
    def org_id(self) -> str:
        """Return org ID or 'self-hosted' for self-hosted mode."""
        if self.mode == AuthMode.SELF_HOSTED:
            return "self-hosted"
        return self.org.id if self.org else ""

    @property
    def trpc_base_url(self) -> str:
        """Return the tRPC base URL for the current auth mode."""
        if self.mode == AuthMode.SELF_HOSTED and self.self_hosted_url:
            return f"{self.self_hosted_url.rstrip('/')}/trpc"
        return TRPC_BASE_URL

    @property
    def ws_url(self) -> str:
        """Return the WebSocket URL for the current auth mode."""
        if self.mode == AuthMode.SELF_HOSTED and self.self_hosted_url:
            url = self.self_hosted_url.rstrip("/")
            url = url.replace("https://", "wss://").replace("http://", "ws://")
            return f"{url}/ws"
        return WEBSOCKET_URL
