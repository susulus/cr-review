"""Minimal tRPC client for CodeRabbit authentication endpoints.

The official CLI uses tRPC over HTTPS. Queries are GET requests with
JSON-encoded input as a query parameter. Mutations are POST requests
with JSON body.
"""

from __future__ import annotations

import json
import logging
import urllib.parse
import urllib.request
from typing import Any, cast

# Return type for tRPC responses — the JSON structure varies per endpoint
# but callers always treat results as dicts.
TRPCResult = dict[str, Any]

log = logging.getLogger(__name__)


class TRPCError(Exception):
    """Error from a tRPC endpoint."""

    def __init__(self, message: str, code: int = 0, http_status: int = 0) -> None:
        super().__init__(message)
        self.code = code
        self.http_status = http_status


def trpc_query(
    base_url: str,
    procedure: str,
    input_data: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 10.0,
) -> TRPCResult:
    """Execute a tRPC query (GET request).

    tRPC queries encode input as JSON in the `input` query parameter.
    """
    url = f"{base_url}/{procedure}"
    if input_data is not None:
        encoded = urllib.parse.quote(json.dumps(input_data))
        url = f"{url}?input={encoded}"

    req = urllib.request.Request(url, method="GET")  # noqa: S310
    req.add_header("Content-Type", "application/json")
    if headers:
        for key, value in headers.items():
            req.add_header(key, value)

    log.debug("tRPC query: GET %s", url)
    return _execute(req, timeout)


def trpc_mutation(
    base_url: str,
    procedure: str,
    input_data: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 10.0,
) -> TRPCResult:
    """Execute a tRPC mutation (POST request)."""
    url = f"{base_url}/{procedure}"
    body = json.dumps(input_data or {}).encode("utf-8")

    req = urllib.request.Request(url, data=body, method="POST")  # noqa: S310
    req.add_header("Content-Type", "application/json")
    if headers:
        for key, value in headers.items():
            req.add_header(key, value)

    log.debug("tRPC mutation: POST %s", url)
    return _execute(req, timeout)


def _execute(req: urllib.request.Request, timeout: float) -> TRPCResult:
    """Execute an HTTP request and parse the tRPC response."""
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")
        try:
            err_data = json.loads(body)
            err = err_data.get("error", {})
            raise TRPCError(
                message=err.get("message", body),
                code=err.get("code", 0),
                http_status=e.code,
            ) from e
        except json.JSONDecodeError:
            raise TRPCError(
                message=body,
                http_status=e.code,
            ) from e
    except urllib.error.URLError as e:
        msg = f"Network error: {e.reason}"
        raise TRPCError(msg) from e

    # tRPC wraps results: { "result": { "data": ... } }
    if isinstance(data, dict) and "result" in data:
        result = data["result"]
        if isinstance(result, dict) and "data" in result:
            return cast("TRPCResult", result["data"])
        return cast("TRPCResult", result)

    # Some endpoints return bare arrays (e.g., getAllOrgs batched)
    if isinstance(data, list) and data:
        first = data[0]
        if isinstance(first, dict) and "result" in first:
            result = first["result"]
            if isinstance(result, dict) and "data" in result:
                return cast("TRPCResult", result["data"])
            return cast("TRPCResult", result)

    return cast("TRPCResult", data)
