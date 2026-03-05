"""CodeRabbit review API client.

Implements the full review flow:
1. Connect WebSocket
2. Register client (vsCode.registerClient)
3. Subscribe to events (vsCode.subscribeToEvents)
4. Submit review (vsCode.requestFullReview)
5. Collect comments until review_completed or review_error
"""

from __future__ import annotations

import json
import logging
import re
import sys
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from cr_review.api.types import ReviewComment, ReviewStatus
from cr_review.api.websocket import WebSocket, WebSocketError
from cr_review.auth.machine_id import get_or_create_machine_id
from cr_review.auth.token import get_ws_params

if TYPE_CHECKING:
    from cr_review.auth.credentials import AuthCredentials
    from cr_review.diff.generate import DiffResult

log = logging.getLogger(__name__)

# tRPC WS message IDs
_REGISTER_ID = 1
_SUBSCRIBE_ID = 2
_REVIEW_ID = 3

# Timeouts
_WS_CONNECT_TIMEOUT = 30.0
_REVIEW_TIMEOUT = 3600.0  # 1 hour, per API spec

# Retry configuration
_MAX_RETRIES = 3
_MAX_RATE_LIMIT_RETRIES = 5
_RETRY_BACKOFF_BASE = 2.0
_TRANSIENT_HTTP_CODES = {502, 503, 504}

# Rate limit pattern: "please try after X minutes and Y seconds"
_RATE_LIMIT_RE = re.compile(r"try after (\d+)\s*minutes?\s*and\s*(\d+)\s*seconds?")


class ReviewError(Exception):
    """Error during the review process."""

    def __init__(self, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.retryable = retryable


class RateLimitError(ReviewError):
    """Rate limit exceeded. Contains the wait time in seconds."""

    def __init__(self, message: str, wait_seconds: int) -> None:
        super().__init__(message, retryable=True)
        self.wait_seconds = wait_seconds


@dataclass
class ReviewResult:
    """Complete result of a code review."""

    comments: list[ReviewComment] = field(default_factory=list)
    statuses: list[ReviewStatus] = field(default_factory=list)
    completed: bool = False
    error: str | None = None
    summary: str = ""


StatusCallback = Callable[[ReviewStatus], None]


class ReviewClient:
    """Client for the CodeRabbit review API.

    Usage:
        client = ReviewClient(credentials)
        result = client.submit_review(diff_result, version="0.1.0")
    """

    def __init__(
        self,
        credentials: AuthCredentials,
        status_callback: StatusCallback | None = None,
    ) -> None:
        self._creds = credentials
        self._status_callback = status_callback
        self._machine_id = get_or_create_machine_id()

    def submit_review(
        self,
        diff: DiffResult,
        version: str = "0.1.0",
        remote_url: str = "",
    ) -> ReviewResult:
        """Submit files for review and wait for results.

        Handles retries for transient failures and rate limiting.

        Args:
            diff: The diff result containing files and metadata.
            version: CLI version string for the API.
            remote_url: Git remote URL (empty string if not available).

        Returns:
            ReviewResult with comments and completion status.

        Raises:
            ReviewError: On non-retryable failures after exhausting retries.
        """
        last_error: ReviewError | None = None
        max_attempts = _MAX_RETRIES

        for attempt in range(1, max_attempts + 1):
            try:
                return self._do_review(diff, version, remote_url)
            except RateLimitError as e:
                # Rate limits get more retries since the wait is
                # server-specified and will eventually clear.
                max_attempts = max(max_attempts, _MAX_RATE_LIMIT_RETRIES)
                if attempt < max_attempts:
                    mins, secs = divmod(e.wait_seconds, 60)
                    log.warning(
                        "Rate limited — waiting %dm %ds before retry (attempt %d/%d)",
                        mins,
                        secs,
                        attempt,
                        max_attempts,
                    )
                    print(
                        f"Rate limited — waiting {mins}m {secs}s…",
                        file=sys.stderr,
                        flush=True,
                    )
                    time.sleep(e.wait_seconds)
                    last_error = e
                    continue
                raise
            except ReviewError as e:
                if not e.retryable or attempt >= max_attempts:
                    raise
                backoff = _RETRY_BACKOFF_BASE ** (attempt - 1)
                log.warning(
                    "Transient error (attempt %d/%d), retrying in %.1fs: %s",
                    attempt,
                    max_attempts,
                    backoff,
                    e,
                )
                time.sleep(backoff)
                last_error = e

        # Should not reach here, but satisfy the type checker
        if last_error is None:  # pragma: no cover
            last_error = ReviewError("Unexpected: no error recorded")
        raise last_error

    def _do_review(
        self,
        diff: DiffResult,
        version: str,
        remote_url: str,
    ) -> ReviewResult:
        """Execute a single review attempt over WebSocket.

        Uses the tRPC WS protocol:
        1. Connect with ``?connectionParams=1`` in the URL
        2. Send auth params as a ``connectionParams`` WS message
        3. Then proceed with tRPC mutations/subscriptions
        """
        ws_url = self._creds.ws_url
        # tRPC WS protocol: signal that connectionParams will be sent
        separator = "&" if "?" in ws_url else "?"
        ws_url = f"{ws_url}{separator}connectionParams=1"

        try:
            ws = WebSocket.connect(
                ws_url,
                extra_headers=_ws_headers(self._machine_id),
                timeout=_WS_CONNECT_TIMEOUT,
            )
        except WebSocketError as e:
            msg = f"Failed to connect to review service: {e}"
            raise ReviewError(
                msg,
                retryable=True,
            ) from e

        try:
            # Send auth via tRPC connectionParams message (NOT URL query)
            ws_params = get_ws_params(self._creds)
            _ws_send_connection_params(ws, ws_params)
            return self._run_review_session(ws, diff, version, remote_url)
        finally:
            ws.close()

    def _run_review_session(
        self,
        ws: WebSocket,
        diff: DiffResult,
        version: str,
        remote_url: str,
    ) -> ReviewResult:
        """Run the full review protocol on an open WebSocket."""
        # Step 1: Register client (no input — server assigns a clientId)
        self._ws_send_mutation(ws, _REGISTER_ID, "vsCode.registerClient")
        self._ws_expect_ack(ws, _REGISTER_ID)

        # Step 2: Subscribe to events (uses machine ID, not server clientId)
        self._ws_send_subscription(
            ws,
            _SUBSCRIBE_ID,
            "vsCode.subscribeToEvents",
            {"clientId": self._machine_id},
        )

        # Step 3: Submit review
        review_id = str(uuid.uuid4())
        payload = self._build_review_payload(diff, review_id, version, remote_url)
        self._ws_send_mutation(
            ws,
            _REVIEW_ID,
            "vsCode.requestFullReview",
            payload,
        )
        self._ws_expect_ack(ws, _REVIEW_ID)

        # Step 4: Collect events until completion
        return self._collect_events(ws)

    def _build_review_payload(
        self,
        diff: DiffResult,
        review_id: str,
        version: str,
        remote_url: str,
    ) -> dict[str, Any]:
        """Build the vsCode.requestFullReview input payload."""
        files = [f.to_api_dict() for f in diff.files]
        return {
            "extensionEvent": {
                "userId": self._creds.user_id or self._machine_id,
                "userName": self._creds.user_name or self._machine_id,
                "email": self._creds.email or "",
                "clientId": self._machine_id,
                "eventType": "REVIEW",
                "reviewId": review_id,
                "files": files,
                "hostUrl": self._creds.self_hosted_url or "",
                "provider": self._creds.provider,
                "providerUserId": (
                    self._creds.extra.get("providerUserId", "") or self._machine_id
                ),
                "remoteUrl": remote_url,
                "host": "cli",
                "version": version,
                "orgId": self._creds.org_id,
                "headCommitId": diff.head_commit_id,
                "baseCommitId": diff.base_commit_id,
                "allFiles": files,
                "previousState": None,
            },
        }

    def _collect_events(self, ws: WebSocket) -> ReviewResult:
        """Listen for WebSocket events until review completes or errors."""
        result = ReviewResult()
        deadline = time.monotonic() + _REVIEW_TIMEOUT

        while time.monotonic() < deadline:
            remaining = deadline - time.monotonic()
            try:
                raw = ws.recv(timeout=min(remaining, 60.0))
            except WebSocketError as e:
                if "timed out" in str(e) and time.monotonic() < deadline:
                    continue
                msg = f"WebSocket error during review: {e}"
                raise ReviewError(msg, retryable=True) from e

            parsed = _parse_ws_message(raw)
            if parsed is None:
                continue

            done = self._handle_event(parsed, result)
            if done:
                return result

        msg = "Review timed out after 1 hour"
        raise ReviewError(msg, retryable=False)

    def _handle_event(
        self,
        event: dict[str, Any],
        result: ReviewResult,
    ) -> bool:
        """Dispatch a single WS event. Return True when review is done."""
        event_type = event.get("type")
        # Server nests data under "payload"; legacy format uses "data".
        payload = event.get("payload") or event.get("data") or {}

        if event_type in ("review_status", "state_update"):
            self._on_status(payload, result)
        elif event_type == "review_comment":
            self._on_comment(payload, result)
        elif event_type == "review_completed":
            result.completed = True
            result.summary = str(payload.get("summary", ""))
            log.info("Review completed with %d comments", len(result.comments))
            return True
        elif event_type in ("review_error", "rate_limit_exceeded"):
            _raise_review_error(event_type, payload, result)
        elif event_type == "product_settings":
            log.debug("Product settings: %s", payload)
        return False

    def _on_status(
        self,
        payload: dict[str, Any],
        result: ReviewResult,
    ) -> None:
        status_str = str(
            payload.get("reviewStatus") or payload.get("status") or "other"
        )
        status = ReviewStatus.from_str(status_str)
        result.statuses.append(status)
        log.debug("Review status: %s", status.value)
        if self._status_callback:
            self._status_callback(status)

    @staticmethod
    def _on_comment(payload: dict[str, Any], result: ReviewResult) -> None:
        comment = ReviewComment.from_api(payload)
        result.comments.append(comment)
        log.debug(
            "Review comment: %s (%s:%d-%d)",
            comment.title,
            comment.file_name,
            comment.start_line,
            comment.end_line,
        )

    @staticmethod
    def _ws_send_mutation(
        ws: WebSocket,
        msg_id: int,
        method: str,
        input_data: dict[str, Any] | None = None,
    ) -> None:
        """Send a tRPC mutation over WebSocket."""
        params: dict[str, Any] = {"path": method}
        if input_data is not None:
            params["input"] = input_data
        msg: dict[str, Any] = {
            "id": msg_id,
            "method": "mutation",
            "params": params,
        }
        ws.send(json.dumps(msg))
        log.debug("WS mutation: %s (id=%d)", method, msg_id)

    @staticmethod
    def _ws_send_subscription(
        ws: WebSocket,
        msg_id: int,
        method: str,
        input_data: dict[str, Any],
    ) -> None:
        """Send a tRPC subscription over WebSocket."""
        msg = {
            "id": msg_id,
            "method": "subscription",
            "params": {
                "path": method,
                "input": input_data,
            },
        }
        ws.send(json.dumps(msg))
        log.debug("WS subscription: %s (id=%d)", method, msg_id)

    @staticmethod
    def _ws_expect_ack(ws: WebSocket, msg_id: int) -> None:
        """Wait for an acknowledgment for the given message ID."""
        # tRPC WS responds with {"id": N, "result": {"type": "data", ...}}
        # or just {"id": N, "result": ...}
        deadline = time.monotonic() + 30.0
        while time.monotonic() < deadline:
            try:
                raw = ws.recv(timeout=10.0)
            except WebSocketError as e:
                msg = f"No acknowledgment for message {msg_id}: {e}"
                raise ReviewError(
                    msg,
                    retryable=True,
                ) from e

            try:
                data = json.loads(raw)
            except json.JSONDecodeError:
                continue

            if isinstance(data, dict) and data.get("id") == msg_id:
                if "error" in data:
                    err = data["error"]
                    err_msg = (
                        err.get("message", str(err))
                        if isinstance(err, dict)
                        else str(err)
                    )
                    msg = f"Server rejected request: {err_msg}"
                    raise ReviewError(msg)
                log.debug("ACK received for message %d", msg_id)
                return

        msg = f"Timeout waiting for acknowledgment of message {msg_id}"
        raise ReviewError(
            msg,
            retryable=True,
        )


def _raise_review_error(
    event_type: str | None,
    payload: dict[str, Any],
    result: ReviewResult,
) -> None:
    """Handle review_error / rate_limit_exceeded events."""
    error_msg = str(
        payload.get("waitTime") or payload.get("message") or "Unknown review error"
    )
    if event_type == "rate_limit_exceeded":
        error_msg = f"Rate limit exceeded, please try after {error_msg}"
    result.error = error_msg

    rate_match = _RATE_LIMIT_RE.search(error_msg)
    if rate_match:
        minutes = int(rate_match.group(1))
        seconds = int(rate_match.group(2))
        wait = minutes * 60 + seconds
        raise RateLimitError(error_msg, wait)

    raise ReviewError(error_msg)


def _ws_headers(machine_id: str) -> dict[str, str]:
    """Extra headers for the WebSocket handshake.

    The CodeRabbit WS server requires X-CodeRabbit-CLI-ClientId and
    X-CodeRabbit-CLI-Version headers for the HTTP upgrade to succeed.
    Without them the server returns 403 Forbidden.
    """
    return {
        "X-CodeRabbit-Client": "cli",
        "X-CodeRabbit-CLI-Version": "0.3.7",
        "X-CodeRabbit-CLI-ClientId": machine_id,
    }


def _ws_send_connection_params(ws: WebSocket, params: dict[str, str]) -> None:
    """Send tRPC connectionParams message after WebSocket open.

    The tRPC WS link sends auth credentials (accessToken, organizationId,
    etc.) as a ``connectionParams`` message rather than URL query params.
    The server expects this when ``?connectionParams=1`` is in the URL.
    """
    msg = json.dumps({"method": "connectionParams", "data": params})
    ws.send(msg)
    log.debug("WS connectionParams sent (keys: %s)", list(params.keys()))


def _parse_ws_message(raw: str) -> dict[str, Any] | None:
    """Parse a tRPC WS message and extract the event data.

    tRPC WS subscription messages have the format:
    {"id": N, "result": {"type": "data", "data": {...}}}

    The inner data contains our review events with "type" and "data" fields.
    """
    try:
        msg = json.loads(raw)
    except json.JSONDecodeError:
        log.debug("Non-JSON WS message: %s", raw[:200])
        return None

    if not isinstance(msg, dict):
        return None

    # Extract from tRPC subscription wrapper
    result = msg.get("result")
    if isinstance(result, dict):
        result_type = result.get("type")
        if result_type == "data":
            inner = result.get("data")
            if isinstance(inner, dict):
                return dict(inner)

    return None
