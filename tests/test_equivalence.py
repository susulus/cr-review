"""US-014: Equivalence validation against official CodeRabbit CLI.

Verifies that cr-review produces equivalent review output to
'coderabbit review --plain' for the same diff, using captured API
responses from mitmproxy as reference fixtures.

No runtime dependency on the coderabbit binary — reference output
was captured once and stored as test fixtures.
"""

from __future__ import annotations

import io
import json
import queue
import threading
from typing import TYPE_CHECKING, Any
from unittest import mock

from cr_review.api.client import ReviewClient, ReviewResult
from cr_review.api.types import ReviewComment
from cr_review.api.websocket import WebSocketError
from cr_review.auth.credentials import AuthCredentials, AuthMode, OrgInfo
from cr_review.auth.storage import load_auth, save_auth
from cr_review.auth.token import get_ws_params
from cr_review.cli import main
from cr_review.diff.generate import DiffResult
from cr_review.diff.types import FileEntry

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path


# ---------------------------------------------------------------------------
# Reference data captured from official CLI (coderabbit review --plain v0.3.7)
# via mitmproxy session on 2026-03-05.
#
# The official CLI reviewed a hello.py file with intentional security issues
# and produced 4 findings. The API response events below replicate what
# the server sent over WebSocket during that session.
# ---------------------------------------------------------------------------

# The reference diff that was reviewed
REFERENCE_DIFF = """\
--- a/hello.py
+++ b/hello.py
@@ -1,27 +1,27 @@
+import subprocess
+import os
+
+def run_command(cmd):
+    \"\"\"Execute a shell command and return output.\"\"\"
+    result = subprocess.run(cmd, shell=True, capture_output=True, text=True)
+    return result.stdout
+
+def read_config(path):
+    \"\"\"Read a config file.\"\"\"
+    f = open(path, 'r')
+    data = f.read()
+    return data
+
+def process_user_input(query):
+    \"\"\"Process user search query.\"\"\"
+    sql = f"SELECT * FROM users WHERE name = '{query}'"
+    return sql
+
+def main():
+    password = "admin123"
+    config = read_config("/etc/myapp/config.yaml")
+    user_input = input("Search: ")
+    result = process_user_input(user_input)
+    cmd_output = run_command(f"grep {user_input} /var/log/app.log")
+    print(f"Config: {config}")
+    print(f"Result: {result}")
"""

# API WebSocket events that the server sent during the real review session.
# These are the review_comment events extracted from the captured debug log.

REFERENCE_COMMENTS_API: list[dict[str, Any]] = [
    {
        "id": "ref-c1",
        "fileName": "hello.py",
        "title": "Resource leak: file handle never closed.",
        "comment": (
            "The file opened on line 11 is never closed, leaking file "
            "descriptors. Use a context manager to ensure proper cleanup."
        ),
        "startLine": 9,
        "endLine": 13,
        "type": "potential_issue",
        "indicatorTypes": ["suggestion"],
        "codegenInstructions": (
            "In @hello.py around lines 9 - 13, The read_config function "
            "opens a file without closing it, causing a resource leak; "
            "change read_config to open the file using a context manager "
            "(with open(path, 'r') as f:) and read the contents inside that "
            "block (e.g., data = f.read()) before returning so the file is "
            "always closed even on exceptions."
        ),
        "fingerprint": "fp-resource-leak",
        "suggestions": [],
        "diff": (
            " def read_config(path):\n"
            '     """Read a config file."""\n'
            "-    f = open(path, 'r')\n"
            "-    data = f.read()\n"
            "-    return data\n"
            "+    with open(path, 'r') as f:\n"
            "+        return f.read()"
        ),
        "originalLines": ["f = open(path, 'r')", "data = f.read()", "return data"],
        "modifiedLines": ["with open(path, 'r') as f:", "    return f.read()"],
        "hasChangesInRange": True,
        "fileStatus": "modified",
        "actionStatus": "created",
        "timestamp": 1709600000,
    },
    {
        "id": "ref-c2",
        "fileName": "hello.py",
        "title": "SQL injection vulnerability.",
        "comment": (
            "User input is directly interpolated into the SQL query string, "
            "allowing attackers to manipulate or exfiltrate data "
            "(e.g., input: ' OR '1'='1' --).\n\n"
            "Use parameterized queries instead of string interpolation:"
        ),
        "startLine": 15,
        "endLine": 18,
        "type": "potential_issue",
        "indicatorTypes": ["suggestion"],
        "codegenInstructions": (
            "In @hello.py around lines 15 - 18, The function "
            "process_user_input currently interpolates raw query text into a "
            "SQL string, causing SQL injection; change it to return a "
            "parameterized statement and parameters."
        ),
        "fingerprint": "fp-sql-injection",
        "suggestions": [],
        "diff": (
            "-def process_user_input(query):\n"
            '-    """Process user search query."""\n'
            "-    sql = f\"SELECT * FROM users WHERE name = '{query}'\"\n"
            "-    return sql\n"
            "+def process_user_input(query):\n"
            '+    """Process user search query."""\n'
            '+    sql = "SELECT * FROM users WHERE name = %s"\n'
            "+    return sql, (query,)"
        ),
        "originalLines": [
            "def process_user_input(query):",
            '    """Process user search query."""',
            "    sql = f\"SELECT * FROM users WHERE name = '{query}'\"",
            "    return sql",
        ],
        "modifiedLines": [
            "def process_user_input(query):",
            '    """Process user search query."""',
            '    sql = "SELECT * FROM users WHERE name = %s"',
            "    return sql, (query,)",
        ],
        "hasChangesInRange": True,
        "fileStatus": "modified",
        "actionStatus": "created",
        "timestamp": 1709600001,
    },
    {
        "id": "ref-c3",
        "fileName": "hello.py",
        "title": "Command injection risk with shell=True.",
        "comment": (
            "Using shell=True with untrusted input enables arbitrary command "
            "execution. In main() (line 26), user input is interpolated "
            "directly into the command string, allowing attackers to inject "
            "shell metacharacters (e.g., ; rm -rf /).\n\n"
            "Prefer passing commands as a list without shell=True:"
        ),
        "startLine": 4,
        "endLine": 7,
        "type": "potential_issue",
        "indicatorTypes": ["suggestion"],
        "codegenInstructions": (
            "In @hello.py around lines 4 - 7, The run_command function uses "
            "subprocess.run with shell=True which allows command injection; "
            "change run_command(cmd) to call subprocess.run without shell."
        ),
        "fingerprint": "fp-cmd-injection",
        "suggestions": [],
        "diff": (
            " def run_command(cmd):\n"
            '     """Execute a shell command and return output."""\n'
            "-    result = subprocess.run("
            "cmd, shell=True, capture_output=True, text=True)\n"
            "+    result = subprocess.run(cmd, capture_output=True, text=True)\n"
            "     return result.stdout"
        ),
        "originalLines": [
            "result = subprocess.run(cmd, shell=True, capture_output=True, text=True)"
        ],
        "modifiedLines": [
            "result = subprocess.run(cmd, capture_output=True, text=True)"
        ],
        "hasChangesInRange": True,
        "fileStatus": "modified",
        "actionStatus": "created",
        "timestamp": 1709600002,
    },
    {
        "id": "ref-c4",
        "fileName": "hello.py",
        "title": "Hardcoded secret in source code.",
        "comment": (
            "Line 21 contains a hardcoded password which poses security risks:\n"
            "- Secrets in code get committed to version control\n"
            "- The credential is exposed to anyone with repository access\n\n"
            "Additionally, password is defined but never used."
        ),
        "startLine": 20,
        "endLine": 27,
        "type": "potential_issue",
        "indicatorTypes": ["suggestion"],
        "codegenInstructions": (
            "In @hello.py around lines 20 - 27, Remove the hardcoded secret "
            "by deleting the unused variable password in main and instead load "
            "credentials from a secure source such as an environment variable."
        ),
        "fingerprint": "fp-hardcoded-secret",
        "suggestions": [],
        "diff": (
            " def main():\n"
            '-    password = "admin123"\n'
            '+    password = os.environ.get("MYAPP_PASSWORD")\n'
            "+    if not password:\n"
            '+        raise ValueError("MYAPP_PASSWORD environment variable not set")\n'
            '     config = read_config("/etc/myapp/config.yaml")'
        ),
        "originalLines": ['password = "admin123"'],
        "modifiedLines": [
            'password = os.environ.get("MYAPP_PASSWORD")',
            "if not password:",
            '    raise ValueError("MYAPP_PASSWORD environment variable not set")',
        ],
        "hasChangesInRange": True,
        "fileStatus": "modified",
        "actionStatus": "created",
        "timestamp": 1709600003,
    },
]

# Expected data points from official CLI output (from full_review_debug_output.txt)
# These are the key fields that MUST appear in our output for equivalence.
REFERENCE_OFFICIAL_FINDINGS = [
    {
        "file": "hello.py",
        "start_line": 9,
        "end_line": 13,
        "type": "potential_issue",
        "title": "Resource leak: file handle never closed.",
    },
    {
        "file": "hello.py",
        "start_line": 15,
        "end_line": 18,
        "type": "potential_issue",
        "title": "SQL injection vulnerability.",
    },
    {
        "file": "hello.py",
        "start_line": 4,
        "end_line": 7,
        "type": "potential_issue",
        "title": "Command injection risk with shell=True.",
    },
    {
        "file": "hello.py",
        "start_line": 20,
        "end_line": 27,
        "type": "potential_issue",
        "title": "Hardcoded secret in source code.",
    },
]


# ---------------------------------------------------------------------------
# FakeWebSocket (reused from test_integration.py pattern)
# ---------------------------------------------------------------------------


class FakeWebSocket:
    """Queue-based fake WebSocket for replaying captured WS events."""

    def __init__(
        self,
        ack_messages: Sequence[dict[str, Any]],
        event_messages: Sequence[dict[str, Any]],
    ) -> None:
        self._client_to_server: queue.Queue[str | None] = queue.Queue()
        self._server_to_client: queue.Queue[str | None] = queue.Queue()
        self._acks = list(ack_messages)
        self._events = list(event_messages)
        self._closed = False
        self._received_payloads: list[str] = []
        self._thread = threading.Thread(target=self._server_loop, daemon=True)
        self._thread.start()

    @property
    def received_payloads(self) -> list[str]:
        return self._received_payloads

    def send(self, text: str) -> None:
        if self._closed:
            msg = "WebSocket is closed"
            raise WebSocketError(msg)
        self._client_to_server.put(text)

    def recv(self, timeout: float | None = None) -> str:
        if self._closed:
            msg = "WebSocket is closed"
            raise WebSocketError(msg)
        try:
            msg = self._server_to_client.get(timeout=timeout or 5.0)
        except queue.Empty:
            msg = "WebSocket receive timed out"
            raise WebSocketError(msg) from None
        if msg is None:
            self._closed = True
            msg = "WebSocket closed by server"
            raise WebSocketError(msg)
        return msg

    def close(self) -> None:
        self._closed = True
        self._client_to_server.put(None)

    def _server_loop(self) -> None:
        try:
            # Phase 0: connectionParams (no ACK)
            client_msg = self._client_to_server.get(timeout=5.0)
            if client_msg is None:
                return
            self._received_payloads.append(client_msg)

            # Phase 1: registerClient → ACK
            client_msg = self._client_to_server.get(timeout=5.0)
            if client_msg is None:
                return
            self._received_payloads.append(client_msg)
            if self._acks:
                self._server_to_client.put(json.dumps(self._acks[0]))

            # Phase 2: subscribeToEvents (no ACK)
            client_msg = self._client_to_server.get(timeout=5.0)
            if client_msg is None:
                return
            self._received_payloads.append(client_msg)

            # Phase 3: requestFullReview → ACK
            client_msg = self._client_to_server.get(timeout=5.0)
            if client_msg is None:
                return
            self._received_payloads.append(client_msg)
            if len(self._acks) > 1:
                self._server_to_client.put(json.dumps(self._acks[1]))

            # Phase 4: Stream events
            for event in self._events:
                self._server_to_client.put(json.dumps(event))

            self._server_to_client.put(None)
        except queue.Empty:
            pass


# ---------------------------------------------------------------------------
# WS event helpers
# ---------------------------------------------------------------------------


def _ack(msg_id: int) -> dict[str, Any]:
    return {"id": msg_id, "result": {"type": "started"}}


def _state_update(status: str) -> dict[str, Any]:
    return {
        "id": 2,
        "result": {
            "type": "data",
            "data": {
                "type": "review_status",
                "payload": {"reviewStatus": status},
            },
        },
    }


def _review_comment(data: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": 2,
        "result": {
            "type": "data",
            "data": {"type": "review_comment", "payload": data},
        },
    }


def _review_completed() -> dict[str, Any]:
    return {
        "id": 2,
        "result": {
            "type": "data",
            "data": {"type": "review_completed", "payload": {}},
        },
    }


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


def _make_reference_ws_events() -> list[dict[str, Any]]:
    """Build the full event stream matching the captured session."""
    events: list[dict[str, Any]] = [
        _state_update("setting_up"),
        _state_update("analyzing"),
        _state_update("reviewing"),
    ]
    events.extend(_review_comment(c) for c in REFERENCE_COMMENTS_API)
    events.append(_review_completed())
    return events


def _make_reference_diff_result() -> DiffResult:
    return DiffResult(
        files=[
            FileEntry(
                filename="hello.py",
                diff=REFERENCE_DIFF,
                new_file=True,
                renamed_file=False,
                deleted_file=False,
                file_content="(file content)",
            ),
        ],
        head_commit_id="abc123",
        base_commit_id="main",
        raw_diff=REFERENCE_DIFF,
    )


def _make_oauth_creds() -> AuthCredentials:
    """OAuth creds matching the captured session's auth format."""
    return AuthCredentials(
        mode=AuthMode.SAAS,
        provider="github",
        access_token="tok-test-oauth",
        refresh_token="",
        expires_in=0,
        user_id="user-1",
        user_name="testuser",
        email="user@example.com",
        org=OrgInfo(
            id="fa5e59d4-56a2-4b0b-b5c5-3bc938637d7b",
            name="TestOrg",
            provider="github",
            provider_role="admin",
            provider_user_id="12345",
        ),
    )


# ---------------------------------------------------------------------------
# Tests: ReviewComment parsing equivalence
# ---------------------------------------------------------------------------


class TestCommentParsingEquivalence:
    """Verify ReviewComment.from_api() correctly parses all fields
    from captured API responses, producing data equivalent to the
    official CLI's parsed output."""

    def test_all_reference_comments_parse_correctly(self) -> None:
        """Every captured comment must round-trip through from_api()."""
        for api_data in REFERENCE_COMMENTS_API:
            comment = ReviewComment.from_api(api_data)
            assert comment.id == api_data["id"]
            assert comment.file_name == api_data["fileName"]
            assert comment.title == api_data["title"]
            assert comment.comment == api_data["comment"]
            assert comment.start_line == api_data["startLine"]
            assert comment.end_line == api_data["endLine"]
            assert comment.comment_type == api_data["type"]
            assert comment.fingerprint == api_data["fingerprint"]
            assert comment.has_changes_in_range == api_data["hasChangesInRange"]
            assert comment.file_status == api_data["fileStatus"]
            assert comment.diff == api_data["diff"]
            assert comment.original_lines == api_data["originalLines"]
            assert comment.modified_lines == api_data["modifiedLines"]
            assert comment.codegen_instructions == api_data["codegenInstructions"]

    def test_finding_count_matches_official(self) -> None:
        """Same number of findings as official CLI (4 in reference session)."""
        comments = [ReviewComment.from_api(d) for d in REFERENCE_COMMENTS_API]
        assert len(comments) == 4

    def test_finding_metadata_matches_official(self) -> None:
        """Each finding's file, lines, type, and title match official output."""
        comments = [ReviewComment.from_api(d) for d in REFERENCE_COMMENTS_API]
        for comment, ref in zip(comments, REFERENCE_OFFICIAL_FINDINGS, strict=True):
            assert comment.file_name == ref["file"]
            assert comment.start_line == ref["start_line"]
            assert comment.end_line == ref["end_line"]
            assert comment.comment_type == ref["type"]
            assert comment.title == ref["title"]


# ---------------------------------------------------------------------------
# Tests: Full review flow equivalence via FakeWebSocket
# ---------------------------------------------------------------------------


class TestReviewFlowEquivalence:
    """Run cr-review's ReviewClient against captured WS events and
    verify the result matches what the official CLI displayed."""

    def _run_review(self, creds: AuthCredentials) -> ReviewResult:
        """Execute a review using captured reference events."""
        fake_ws = FakeWebSocket(
            ack_messages=[_ack(1), _ack(3)],
            event_messages=_make_reference_ws_events(),
        )
        client = ReviewClient(creds)
        diff = _make_reference_diff_result()

        with mock.patch("cr_review.api.client.WebSocket") as mock_ws_cls:
            mock_ws_cls.connect.return_value = fake_ws
            return client.submit_review(diff, version="0.1.0")

    def test_review_completes_successfully(self) -> None:
        result = self._run_review(_make_oauth_creds())
        assert result.completed is True
        assert result.error is None

    def test_comment_count_matches_official(self) -> None:
        """Official CLI reported '4 findings' — we must match."""
        result = self._run_review(_make_oauth_creds())
        assert len(result.comments) == 4

    def test_all_findings_present_with_correct_metadata(self) -> None:
        """Each finding from the official output appears in our result."""
        result = self._run_review(_make_oauth_creds())
        for ref in REFERENCE_OFFICIAL_FINDINGS:
            matching = [
                c
                for c in result.comments
                if c.file_name == ref["file"]
                and c.start_line == ref["start_line"]
                and c.end_line == ref["end_line"]
                and c.title == ref["title"]
            ]
            assert len(matching) == 1, (
                f"Expected exactly one comment matching {ref}, found {len(matching)}"
            )

    def test_status_progression_matches_official(self) -> None:
        """Official CLI showed: Setting up → Analyzing → Reviewing."""
        statuses: list[str] = []
        result = self._run_review(_make_oauth_creds())
        statuses = [s.value for s in result.statuses]
        assert "setting_up" in statuses
        assert "analyzing" in statuses
        assert "reviewing" in statuses

    def test_api_key_auth_produces_equivalent_result(self) -> None:
        """API key auth should yield identical review content."""
        api_key_creds = AuthCredentials(mode=AuthMode.API_KEY, api_key="test-api-key")
        result = self._run_review(api_key_creds)
        assert result.completed is True
        assert len(result.comments) == 4
        # Same findings regardless of auth mode
        titles = {c.title for c in result.comments}
        ref_titles = {r["title"] for r in REFERENCE_OFFICIAL_FINDINGS}
        assert titles == ref_titles


# ---------------------------------------------------------------------------
# Tests: Plain text output equivalence
# ---------------------------------------------------------------------------


class TestPlainTextEquivalence:
    """Verify cr-review's plain text output contains all the key
    information that 'coderabbit review --plain' displays."""

    def _get_plain_output(self) -> str:
        """Run the full pipeline and capture plain text output."""
        fake_ws = FakeWebSocket(
            ack_messages=[_ack(1), _ack(3)],
            event_messages=_make_reference_ws_events(),
        )
        with (
            mock.patch(
                "cr_review.cli.generate_diff",
                return_value=_make_reference_diff_result(),
            ),
            mock.patch("cr_review.api.client.WebSocket") as mock_ws_cls,
            mock.patch("sys.stdout", new_callable=io.StringIO) as mock_stdout,
        ):
            mock_ws_cls.connect.return_value = fake_ws
            code = main(["--api-key", "test-key"])

        assert code == 1  # issues found
        return mock_stdout.getvalue()

    def test_issue_count_in_output(self) -> None:
        """Output must report 4 issues, matching official '4 findings'."""
        output = self._get_plain_output()
        assert "4 issue(s)" in output

    def test_all_files_mentioned(self) -> None:
        """Every file from findings appears in the output."""
        output = self._get_plain_output()
        assert "hello.py" in output

    def test_all_titles_present(self) -> None:
        """Every finding title appears in the output."""
        output = self._get_plain_output()
        for ref in REFERENCE_OFFICIAL_FINDINGS:
            assert ref["title"] in output, f"Title not found in output: {ref['title']}"

    def test_line_ranges_present(self) -> None:
        """Line ranges from findings appear in the output."""
        output = self._get_plain_output()
        # Our format: L9-13, L15-18, L4-7, L20-27
        assert "L9-13" in output
        assert "L15-18" in output
        assert "L4-7" in output
        assert "L20-27" in output

    def test_comment_bodies_present(self) -> None:
        """Key phrases from comment bodies appear in the output."""
        output = self._get_plain_output()
        assert "file handle never closed" in output or "resource leak" in output.lower()
        assert "SQL injection" in output or "sql injection" in output.lower()
        assert "shell=True" in output
        assert "hardcoded" in output.lower()


# ---------------------------------------------------------------------------
# Tests: JSON output equivalence
# ---------------------------------------------------------------------------


class TestJsonOutputEquivalence:
    """Verify JSON output contains all fields needed for equivalence."""

    def _get_json_output(self) -> dict[str, Any]:
        fake_ws = FakeWebSocket(
            ack_messages=[_ack(1), _ack(3)],
            event_messages=_make_reference_ws_events(),
        )
        with (
            mock.patch(
                "cr_review.cli.generate_diff",
                return_value=_make_reference_diff_result(),
            ),
            mock.patch("cr_review.api.client.WebSocket") as mock_ws_cls,
            mock.patch("sys.stdout", new_callable=io.StringIO) as mock_stdout,
        ):
            mock_ws_cls.connect.return_value = fake_ws
            code = main(["--api-key", "test-key", "--json"])

        assert code == 1
        return json.loads(mock_stdout.getvalue())

    def test_json_has_all_comments(self) -> None:
        data = self._get_json_output()
        assert data["completed"] is True
        assert data["error"] is None
        assert len(data["comments"]) == 4

    def test_json_comment_fields_match_api(self) -> None:
        """Each JSON comment has all 18 fields matching the API response."""
        data = self._get_json_output()
        for json_comment, api_data in zip(
            data["comments"], REFERENCE_COMMENTS_API, strict=True
        ):
            assert json_comment["id"] == api_data["id"]
            assert json_comment["fileName"] == api_data["fileName"]
            assert json_comment["title"] == api_data["title"]
            assert json_comment["comment"] == api_data["comment"]
            assert json_comment["startLine"] == api_data["startLine"]
            assert json_comment["endLine"] == api_data["endLine"]
            assert json_comment["type"] == api_data["type"]
            assert json_comment["fingerprint"] == api_data["fingerprint"]
            assert json_comment["diff"] == api_data["diff"]
            assert json_comment["originalLines"] == api_data["originalLines"]
            assert json_comment["modifiedLines"] == api_data["modifiedLines"]
            assert json_comment["hasChangesInRange"] == api_data["hasChangesInRange"]
            assert json_comment["fileStatus"] == api_data["fileStatus"]
            assert json_comment["actionStatus"] == api_data["actionStatus"]
            assert (
                json_comment["codegenInstructions"] == api_data["codegenInstructions"]
            )

    def test_json_camel_case_keys(self) -> None:
        """All JSON keys use camelCase matching the API format."""
        data = self._get_json_output()
        expected_top_keys = {"completed", "error", "summary", "comments"}
        assert set(data.keys()) == expected_top_keys

        expected_comment_keys = {
            "id",
            "fileName",
            "title",
            "comment",
            "startLine",
            "endLine",
            "type",
            "indicatorTypes",
            "codegenInstructions",
            "fingerprint",
            "suggestions",
            "diff",
            "originalLines",
            "modifiedLines",
            "hasChangesInRange",
            "fileStatus",
            "severity",
            "actionStatus",
            "timestamp",
        }
        for comment in data["comments"]:
            assert set(comment.keys()) == expected_comment_keys


# ---------------------------------------------------------------------------
# Tests: Auth compatibility for existing CodeRabbit users
# ---------------------------------------------------------------------------


class TestAuthCompatibility:
    """Verify cr-review can use auth.json files created by the official CLI."""

    def test_load_official_cli_auth_json(self, tmp_path: Path) -> None:
        """Load an auth.json file matching the official CLI's format."""
        auth_file = tmp_path / "auth.json"
        # This is the exact format the official CLI writes (camelCase keys)
        auth_data = {
            "authType": "saas",
            "provider": "github",
            "accessToken": "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.test",
            "refreshToken": "",
            "expiresIn": 0,
            "userId": "user-12345",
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
        auth_file.write_text(json.dumps(auth_data, indent=2))

        creds = load_auth(auth_file)

        assert creds.is_authenticated is True
        assert creds.mode == AuthMode.SAAS
        assert creds.provider == "github"
        assert creds.access_token == "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.test"
        assert creds.user_name == "testuser"
        assert creds.email == "user@example.com"
        assert creds.org is not None
        assert creds.org.id == "fa5e59d4-56a2-4b0b-b5c5-3bc938637d7b"
        assert creds.org.name == "numtide"
        assert creds.expires_in == 0  # "never expires" convention

    def test_round_trip_preserves_official_format(self, tmp_path: Path) -> None:
        """Save then load should produce identical credentials."""
        auth_file = tmp_path / "auth.json"
        original = _make_oauth_creds()

        save_auth(original, auth_file)
        loaded = load_auth(auth_file)

        assert loaded.mode == original.mode
        assert loaded.access_token == original.access_token
        assert loaded.user_name == original.user_name
        assert loaded.email == original.email
        assert loaded.org is not None
        assert original.org is not None
        assert loaded.org.id == original.org.id
        assert loaded.org.name == original.org.name
        assert loaded.expires_in == original.expires_in

    def test_saved_file_uses_camel_case_keys(self, tmp_path: Path) -> None:
        """Our saved auth.json uses the same camelCase keys as official CLI."""
        auth_file = tmp_path / "auth.json"
        save_auth(_make_oauth_creds(), auth_file)

        raw_data = json.loads(auth_file.read_text())
        # Verify key names match official CLI format
        assert "authType" in raw_data
        assert "accessToken" in raw_data
        assert "refreshToken" in raw_data
        assert "expiresIn" in raw_data
        assert "userId" in raw_data
        assert "userName" in raw_data
        assert "organization" in raw_data
        org = raw_data["organization"]
        assert "organization_name" in org
        assert "provider_user_id" in org

    def test_self_hosted_auth_compatibility(self, tmp_path: Path) -> None:
        """Self-hosted auth format is compatible."""
        auth_file = tmp_path / "auth.json"
        auth_data = {
            "authType": "self_hosted",
            "selfHostedUrl": "https://coderabbit.mycompany.com",
            "pat": "ghp_myPersonalAccessToken123",
            "provider": "github",
            "accessToken": "",
            "refreshToken": "",
            "expiresIn": 0,
            "userId": "",
            "userName": "",
            "email": "",
        }
        auth_file.write_text(json.dumps(auth_data))

        creds = load_auth(auth_file)
        assert creds.is_authenticated is True
        assert creds.mode == AuthMode.SELF_HOSTED
        assert creds.self_hosted_url == "https://coderabbit.mycompany.com"
        assert creds.pat == "ghp_myPersonalAccessToken123"

    def test_ws_url_matches_official(self) -> None:
        """WebSocket URL for SaaS mode matches official CLI."""
        creds = _make_oauth_creds()
        assert creds.ws_url == "wss://ide.coderabbit.ai/ws"

    def test_ws_params_for_oauth_match_official(self) -> None:
        """WS auth params match what official CLI sends."""
        creds = _make_oauth_creds()
        params = get_ws_params(creds)
        assert "accessToken" in params
        assert "organizationId" in params
        assert params["accessToken"] == creds.access_token
        assert params["organizationId"] == creds.org_id
