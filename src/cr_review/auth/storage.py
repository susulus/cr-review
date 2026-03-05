"""Token storage in ~/.coderabbit/auth.json.

Supports two JSON layouts:

1. **cr-review's own format** (written by save_auth):
   Top-level keys: authType, accessToken, refreshToken, ...

2. **Official CodeRabbit CLI format** (written by `coderabbit auth login`):
   Top-level keys: expiresAt, provider, user{...}, currentOrg{...},
   organizations[...].  Tokens live in the system keychain, not in the file.

When loading, we detect which format is present and handle both.
"""

from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

from cr_review.auth.credentials import (
    AUTH_DIR,
    AUTH_FILE,
    AuthCredentials,
    AuthMode,
    OrgInfo,
)
from cr_review.auth.keychain import read_keychain_secret

log = logging.getLogger(__name__)


def load_auth(path: Path | None = None) -> AuthCredentials:
    """Load authentication credentials from auth.json.

    Returns default (unauthenticated) credentials if file doesn't exist
    or is malformed.
    """
    auth_file = path or AUTH_FILE
    if not auth_file.exists():
        log.debug("Auth file not found: %s", auth_file)
        return AuthCredentials()

    try:
        data = json.loads(auth_file.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as e:
        log.warning("Failed to read auth file %s: %s", auth_file, e)
        return AuthCredentials()

    # Detect official CLI format by presence of "user" or "currentOrg" keys
    if "user" in data or "currentOrg" in data:
        return _deserialize_official(data)

    return _deserialize(data)


def save_auth(creds: AuthCredentials, path: Path | None = None) -> None:
    """Save authentication credentials to auth.json.

    Creates ~/.coderabbit/ directory if it doesn't exist.
    Sets file permissions to 0600 (user read/write only).
    """
    auth_file = path or AUTH_FILE
    auth_dir = auth_file.parent
    if auth_dir == AUTH_DIR:
        auth_dir.mkdir(parents=True, exist_ok=True)

    data = _serialize(creds)
    auth_file.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    auth_file.chmod(0o600)
    log.debug("Saved auth credentials to %s", auth_file)


def _serialize(creds: AuthCredentials) -> dict[str, object]:
    """Convert credentials to the JSON format used by the official CLI."""
    data: dict[str, object] = {
        "authType": creds.mode.value,
        "provider": creds.provider,
        "accessToken": creds.access_token,
        "refreshToken": creds.refresh_token,
        "expiresIn": creds.expires_in,
        "userId": creds.user_id,
        "userName": creds.user_name,
        "email": creds.email,
    }

    if creds.org:
        data["organization"] = {
            "id": creds.org.id,
            "organization_name": creds.org.name,
            "provider": creds.org.provider,
            "provider_role": creds.org.provider_role,
            "provider_user_id": creds.org.provider_user_id,
        }

    if creds.mode == AuthMode.SELF_HOSTED:
        data["selfHostedUrl"] = creds.self_hosted_url
        data["pat"] = creds.pat

    return data


def _deserialize(data: dict[str, object]) -> AuthCredentials:
    """Parse auth.json data into AuthCredentials."""
    auth_type_raw = data.get("authType", "saas")
    try:
        mode = AuthMode(str(auth_type_raw))
    except ValueError:
        log.warning("Unknown auth type: %s, defaulting to saas", auth_type_raw)
        mode = AuthMode.SAAS

    org_data = data.get("organization")
    org = None
    if isinstance(org_data, dict):
        org = OrgInfo(
            id=str(org_data.get("id", "")),
            name=str(org_data.get("organization_name", "")),
            provider=str(org_data.get("provider", "github")),
            provider_role=str(org_data.get("provider_role", "")),
            provider_user_id=str(org_data.get("provider_user_id", "")),
        )

    return AuthCredentials(
        mode=mode,
        provider=str(data.get("provider", "github")),
        access_token=str(data.get("accessToken", "")),
        refresh_token=str(data.get("refreshToken", "")),
        expires_in=int(str(data.get("expiresIn", 0))),
        user_id=str(data.get("userId", "")),
        user_name=str(data.get("userName", "")),
        email=str(data.get("email", "")),
        org=org,
        self_hosted_url=str(data.get("selfHostedUrl", "")),
        pat=str(data.get("pat", "")),
    )


def _deserialize_official(data: dict[str, object]) -> AuthCredentials:
    """Parse the official CodeRabbit CLI's auth.json format.

    The official CLI (Bun-based) stores user/org metadata in the JSON
    file and tokens in the system keychain under service
    ``@coderabbitai/cli``.
    """
    provider = str(data.get("provider", "github"))

    # User info is nested under "user"
    user_data = data.get("user")
    user_id = ""
    user_name = ""
    email = ""
    if isinstance(user_data, dict):
        user_id = str(user_data.get("user_id", ""))
        user_name = str(user_data.get("user_name", ""))
        email = str(user_data.get("email", ""))

    # Organization info is under "currentOrg"
    org_data = data.get("currentOrg")
    org = None
    if isinstance(org_data, dict):
        org = OrgInfo(
            id=str(org_data.get("id", "")),
            name=str(org_data.get("name", "")),
            provider=str(org_data.get("provider", "github")),
            provider_role=str(org_data.get("provider_role", "")),
            provider_user_id=str(org_data.get("provider_user_id", "")),
        )

    # Tokens come from the system keychain
    access_token = read_keychain_secret("accessToken")
    refresh_token = read_keychain_secret("refreshToken")
    github_pat = read_keychain_secret("githubPAT")

    # Determine auth mode
    mode = AuthMode.SELF_HOSTED if github_pat and not access_token else AuthMode.SAAS

    # expiresAt is either "never" or a timestamp; we always treat as 0
    # (never expires) since token refresh is handled separately.
    expires_in = 0

    return AuthCredentials(
        mode=mode,
        provider=provider,
        access_token=access_token,
        refresh_token=refresh_token,
        expires_in=expires_in,
        user_id=user_id,
        user_name=user_name,
        email=email,
        org=org,
        pat=github_pat,
    )
