"""API client for CodeRabbit review endpoints.

Implements the full review flow over tRPC/WebSocket:
1. Connect WebSocket to ide.coderabbit.ai/ws
2. Register client session
3. Subscribe to review events
4. Submit files for review
5. Collect review comments until completion
"""

from cr_review.api.client import ReviewClient, ReviewError, ReviewResult
from cr_review.api.types import ReviewComment, ReviewStatus

__all__ = [
    "ReviewClient",
    "ReviewComment",
    "ReviewError",
    "ReviewResult",
    "ReviewStatus",
]
