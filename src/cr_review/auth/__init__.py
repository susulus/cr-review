"""Authentication module for cr-review.

Supports three authentication modes matching the official CodeRabbit CLI:
- SaaS OAuth (browser-based flow)
- Self-hosted (GitHub PAT + instance URL)
- API key (passed via --api-key flag)
"""

from cr_review.auth.credentials import AuthCredentials, AuthMode
from cr_review.auth.machine_id import get_or_create_machine_id
from cr_review.auth.storage import load_auth, save_auth
from cr_review.auth.token import get_auth_headers, refresh_token_if_needed

__all__ = [
    "AuthCredentials",
    "AuthMode",
    "get_auth_headers",
    "get_or_create_machine_id",
    "load_auth",
    "refresh_token_if_needed",
    "save_auth",
]
