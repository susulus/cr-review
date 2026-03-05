# CodeRabbit API Specification — Diff Review

**Version:** Based on CodeRabbit CLI v0.3.7 reverse engineering (US-001, US-002)
**Date:** 2026-03-05
**Protocol:** tRPC over HTTPS + WebSocket

______________________________________________________________________

## Table of Contents

1. [Base URLs](#1-base-urls)
1. [Authentication](#2-authentication)
1. [HTTP Headers](#3-http-headers)
1. [Review Flow Sequence](#4-review-flow-sequence)
1. [Endpoint Reference](#5-endpoint-reference)
1. [WebSocket Protocol](#6-websocket-protocol)
1. [Request/Response Schemas](#7-requestresponse-schemas)
1. [Error Handling](#8-error-handling)
1. [Rate Limiting](#9-rate-limiting)
1. [Configuration](#10-configuration)

______________________________________________________________________

## 1. Base URLs

| Service | URL | Protocol |
|---------|-----|----------|
| tRPC API | `https://app.coderabbit.ai/trpc` | HTTPS |
| WebSocket | `wss://ide.coderabbit.ai/ws` | WSS |
| Version check | `https://cli.coderabbit.ai/releases/latest/VERSION` | HTTPS |

### Self-Hosted URLs

Derived from user-provided `selfHostedUrl`:

- HTTP API: `{selfHostedUrl}/trpc`
- WebSocket: `{selfHostedUrl}` with protocol `http(s)` → `ws(s)` + `/ws`

______________________________________________________________________

## 2. Authentication

Three authentication modes are supported. All diff review operations require
one of these.

### 2.1 SaaS (OAuth)

**Step 1 — Initiate OAuth:**

Open browser to:

```
https://app.coderabbit.ai/login?client=cli&state={randomUUID}&redirect_uri=coderabbit-cli%3A%2F%2Fauth-callback
```

**Step 2 — Callback:**

Browser redirects to `coderabbit-cli://auth-callback` with query params:

- `code` — authorization code
- `provider` — OAuth provider (e.g., `"github"`)
- `redirect_uri` — the redirect URI used
- `state` — must match original state
- `selfHostedDomain` — (optional)

**Step 3 — Token exchange:**

```
tRPC query: accessToken.getAccessAndRefreshToken
```

```json
{
  "code": "<authorization-code>",
  "redirectUri": "coderabbit-cli://auth-callback",
  "provider": "github",
  "selfHostedDomain": null
}
```

**Response:**

```json
{
  "accessToken": "<jwt>",
  "refreshToken": "<jwt>",
  "expiresIn": <seconds>
}
```

> **Note:** In practice, SaaS tokens are marked "never expires" — no refresh
> is needed. The refresh endpoint exists but may not be exercised.

**Step 4 — Token refresh (if needed):**

```
tRPC query: accessToken.refreshToken
```

```json
{
  "provider": "github",
  "refreshToken": "<refresh-token>",
  "selfHostedDomain": null
}
```

### 2.2 Self-Hosted (PAT)

User provides a GitHub Personal Access Token and self-hosted instance URL.
Stored as auth type `"self_hosted"` with `selfHostedUrl` and `pat` fields.

### 2.3 API Key

Pass `--api-key <key>` flag. Sent via header `x-coderabbitai-api-key`.
Requires `--plain` or `--prompt-only` mode (no interactive mode).

### Token Storage

| Location | Purpose |
|----------|---------|
| Bun `globalThis.Bun.secrets` (service: `@coderabbitai/cli`) | Primary: system keychain |
| `~/.coderabbit/auth.json` | Fallback: JSON config file |

Keychain stores: `accessToken`, `refreshToken`, `githubPAT`.
Config file stores: auth type, provider, user info, org info, selfHostedUrl.

### Machine ID

Stored in git global config: `git config --global coderabbit.machineId`
Format: `cli/{uuid-without-dashes}` (e.g., `cli/4118f364aed840308d40c0ff648951b4`)

______________________________________________________________________

## 3. HTTP Headers

### 3.1 tRPC HTTP Headers (SaaS OAuth)

```http
Authorization: Bearer {accessToken}
x-coderabbitai-organization: {orgId}
X-CodeRabbit-CLI-ClientId: {machineId}
X-CodeRabbit-Client: cli
```

### 3.2 tRPC HTTP Headers (API Key)

```http
x-coderabbitai-api-key: {apiKey}
X-CodeRabbit-CLI-ClientId: {machineId}
X-CodeRabbit-Client: cli
```

### 3.3 tRPC HTTP Headers (Self-Hosted)

Same as SaaS but **without** `x-coderabbitai-organization` header.

### 3.4 WebSocket Handshake Headers

The WebSocket HTTP upgrade request requires these headers. The server returns
**403 Forbidden** if `X-CodeRabbit-CLI-ClientId` or `X-CodeRabbit-CLI-Version`
are missing.

```http
X-CodeRabbit-Client: cli
X-CodeRabbit-CLI-Version: {cliVersion}
X-CodeRabbit-CLI-ClientId: {machineId}
```

In API key mode, additionally:

```http
x-coderabbitai-api-key: {apiKey}
```

In SaaS mode with an org selected:

```http
X-CodeRabbit-Organization: {orgId}
```

> **Note:** Auth credentials (accessToken, organizationId, etc.) are **not**
> sent as HTTP headers during the WebSocket handshake. They are sent as a
> `connectionParams` message after the connection is established (see
> [Section 6](#6-websocket-protocol)).

______________________________________________________________________

## 4. Review Flow Sequence

```
Client                                    Server
  |                                         |
  |--- WebSocket CONNECT -----------------→|  wss://ide.coderabbit.ai/ws?connectionParams=1
  |    (headers: X-CodeRabbit-Client,       |
  |     X-CodeRabbit-CLI-Version,           |
  |     X-CodeRabbit-CLI-ClientId)          |
  |←-- 101 Switching Protocols ------------|  (~180ms)
  |                                         |
  |--- connectionParams message ----------→|  {accessToken, organizationId}
  |                                         |
  |--- vsCode.registerClient (mutation) --→|  (no input)
  |←-- OK {clientId: "<server-uuid>"} -----|
  |                                         |
  |--- vsCode.subscribeToEvents (sub) ----→|  {clientId: "<machineId>"}
  |←-- Subscription Opened ---------------|
  |                                         |
  |--- vsCode.requestFullReview (mut) ----→|  Submit files for review
  |←-- OK --------------------------------|
  |                                         |
  |    [Server processes review]            |
  |                                         |
  |←-- review_status: "setting_up" --------|
  |←-- review_status: "analyzing" ---------|
  |←-- review_status: "reviewing" ---------|
  |←-- ping -------------------------------|  Every ~30s
  |--- pong ------------------------------→|
  |                                         |
  |←-- review_comment --------------------|  (×N, one per finding)
  |←-- review_completed ------------------|
  |                                         |
  |--- WebSocket CLOSE -------------------→|  Code 1000 (clean)
```

**Timeout:** 1 hour (3,600,000 ms).
**Typical duration:** ~80 seconds for small files.

______________________________________________________________________

## 5. Endpoint Reference

### 5.1 `vsCode.registerClient` — Mutation

Registers the CLI client session before starting a review.

**Input:** None (empty — the server assigns a `clientId`).

**Response:**

```json
{
  "clientId": "<server-assigned-uuid>"
}
```

> **Note:** The server-assigned `clientId` is distinct from the machine ID.
> The `subscribeToEvents` and `requestFullReview` calls use the **machine ID**
> (from `git config coderabbit.machineId`), not this server-assigned UUID.

______________________________________________________________________

### 5.2 `vsCode.subscribeToEvents` — Subscription (WebSocket)

Opens a WebSocket subscription to receive review lifecycle events.

**Input:**

```json
{
  "clientId": "cli/<machine-id-hex>"
}
```

**Events received:** See [Section 7.3 — WebSocket Event Types](#73-websocket-event-types).

______________________________________________________________________

### 5.3 `vsCode.requestFullReview` — Mutation

Submits files for code review. This is the core endpoint.

**Input:** See [Section 7.1 — Review Request Schema](#71-review-request-schema).

**Response:** Acknowledgment. Results delivered via WebSocket subscription.

______________________________________________________________________

### 5.4 `accessToken.getAccessAndRefreshToken` — Query

Exchanges OAuth authorization code for access/refresh tokens.

**Input:**

```json
{
  "code": "<authorization-code>",
  "redirectUri": "coderabbit-cli://auth-callback",
  "provider": "github",
  "selfHostedDomain": null
}
```

**Response:**

```json
{
  "accessToken": "<jwt>",
  "refreshToken": "<jwt>",
  "expiresIn": 0
}
```

______________________________________________________________________

### 5.5 `accessToken.refreshToken` — Query

Refreshes an expired access token. Timeout: 5 seconds.

**Input:**

```json
{
  "provider": "github",
  "refreshToken": "<refresh-token>",
  "selfHostedDomain": null
}
```

**Response:** Same shape as `getAccessAndRefreshToken`.

______________________________________________________________________

### 5.6 `organizations.getAllOrgs` — Query

Lists organizations the user belongs to. Used during auth to select org.

**Input:** None (empty).

**Response:**

```json
[
  {
    "id": "<org-uuid>",
    "organization_name": "<name>",
    "provider": "github",
    "provider_role": "<role>",
    "provider_user_id": "<user-id>"
  }
]
```

> **Note:** This is a tRPC **query** (GET). Sending POST returns 405.

______________________________________________________________________

### 5.7 `users.getOrCreateExtensionProfile` — Mutation

Creates or retrieves the user's extension profile.

**Input/Response:** Not fully captured; used during first-time setup.

______________________________________________________________________

### 5.8 `audit_logs.create` / `audit_logs.createMany` — Mutations

Write audit log entries. Not required for diff review flow.

______________________________________________________________________

## 6. WebSocket Protocol

### Connection

**URL:** `wss://ide.coderabbit.ai/ws?connectionParams=1`

The `?connectionParams=1` query parameter signals to the server that the
client will send authentication credentials as a `connectionParams` message
after the WebSocket handshake (rather than as URL query parameters).

**Required HTTP headers** during the WebSocket upgrade (see [Section 3.4](#34-websocket-handshake-headers)):

```http
X-CodeRabbit-Client: cli
X-CodeRabbit-CLI-Version: 0.3.7
X-CodeRabbit-CLI-ClientId: cli/4118f364aed840308d40c0ff648951b4
```

> **Important:** The server returns **403 Forbidden** if
> `X-CodeRabbit-CLI-ClientId` or `X-CodeRabbit-CLI-Version` are missing from
> the handshake headers.

### Authentication via connectionParams

After the WebSocket connection is established, the client sends a
`connectionParams` message with the appropriate credentials:

**Message format:**

```json
{"method": "connectionParams", "data": <params>}
```

**Parameters by auth mode:**

| Auth Mode | Parameters |
|-----------|------------|
| SaaS | `{"accessToken": "<token>", "organizationId": "<org-uuid>"}` |
| Self-Hosted | `{"githubPat": "<pat>"}` |
| API Key | `{"apiKey": "<key>"}` |

**Example (SaaS):**

```json
{"method": "connectionParams", "data": {"accessToken": "<oauth-access-token>", "organizationId": "<org-uuid>"}}
```

This message must be sent **before** any tRPC mutations or subscriptions.
The server responds with "No token provided" (HTTP 401) if tRPC calls are
made without prior `connectionParams`.

### Heartbeat

- Server sends `ping` every ~30 seconds
- Client must respond with `pong`
- Connection closes if heartbeat fails

### Transport

tRPC v10+ over WebSocket. The tRPC WS link uses a protocol where
`connectionParams` are sent as a post-connect message (signaled by
`?connectionParams=1` in the URL), similar to `graphql-ws`'s
`connection_init` message.

______________________________________________________________________

## 7. Request/Response Schemas

### 7.1 Review Request Schema

Sent to `vsCode.requestFullReview`:

```typescript
interface ReviewRequest {
  extensionEvent: {
    userId: string;            // User UUID or machineId
    userName: string;          // Username or machineId
    email: string;             // User email
    clientId: string;          // "cli/<machine-id-hex>"
    eventType: "REVIEW";       // Always "REVIEW"
    reviewId: string;          // UUID, generated per review
    files: FileEntry[];        // Files to review
    hostUrl: string;           // Self-hosted URL or ""
    provider: string;          // "github" (default)
    providerUserId: string;    // Provider user ID or machineId
    remoteUrl: string;         // Git remote origin URL or ""
    host: "cli";               // Always "cli"
    version: string;           // CLI version (e.g., "0.3.7")
    orgId: string;             // Org UUID or "self-hosted"
    headCommitId: string;      // Current commit SHA
    baseCommitId: string;      // Base branch NAME (not SHA)
    allFiles: FileEntry[];     // Same as files for full review
    previousState: object | null; // For incremental reviews
  };
}

interface FileEntry {
  filename: string;      // Relative file path
  diff: string;          // Unified diff (git diff output)
  newFile: boolean;      // true if file is new
  renamedFile: boolean;  // true if file was renamed
  deletedFile: boolean;  // true if file was deleted
  fileContent: string;   // Complete current file content (post-change)
}
```

**Key details:**

- `diff` uses standard unified diff format (git diff output)
- `fileContent` is the **full** current file content, not just changed lines
- `baseCommitId` is the branch **name** (e.g., `"main"`), not a commit SHA
- `headCommitId` is the actual commit SHA
- Config files (`.coderabbit.yaml`) are included in the `files` array if present
- `previousState` enables incremental reviews (contains prior `internalState`)
- Max diff size: **20 MB**

**Example payload (captured):**

```json
{
  "extensionEvent": {
    "userId": "00000000-0000-0000-0000-000000000001",
    "userName": "testuser",
    "email": "user@example.com",
    "clientId": "cli/4118f364aed840308d40c0ff648951b4",
    "eventType": "REVIEW",
    "reviewId": "a1b2c3d4-...",
    "files": [
      {
        "filename": "hello.py",
        "diff": "diff --git hello.py hello.py\nindex 3bd1fc8..ed89caa 100644\n--- hello.py\n+++ hello.py\n@@ -1 +1,30 @@\n-def hello(): print('world')\n+import os\n...",
        "newFile": false,
        "renamedFile": false,
        "deletedFile": false,
        "fileContent": "import os\nimport subprocess\n\ndef run_command(cmd):\n..."
      }
    ],
    "hostUrl": "",
    "provider": "github",
    "providerUserId": "12345",
    "remoteUrl": "",
    "host": "cli",
    "version": "0.3.7",
    "orgId": "fa5e59d4-56a2-4b0b-b5c5-3bc938637d7b",
    "headCommitId": "abc123...",
    "baseCommitId": "main",
    "allFiles": ["<same as files for full review>"],
    "previousState": null
  }
}
```

### 7.2 Review Comment Schema

Each `review_comment` WebSocket event payload contains:

```typescript
interface ReviewComment {
  filename: string;            // Relative file path (lowercase, NOT camelCase)
  startLine: number;           // Start line in file
  endLine: number;             // End line in file
  type: "actionable";          // Comment type
  severity: string;            // "critical", "warning", etc.
  comment: string;             // Full markdown: **bold title** + explanation + fix
  codegenInstructions: string; // Natural language fix instructions for AI agents
  suggestions: string[];       // Code replacement suggestions (may be empty)
  indicatorTypes: string[];    // e.g., ["potential_issue"]
  analysis: object | null;     // Static analysis data (may be null)
  toolOutputs: object;         // Tool output data (may be empty)
  fingerprint: string;         // Unique ID (may be empty string)
}
```

> **Note on field naming:** The server uses lowercase `filename` (not
> camelCase `fileName`). The `title` and `id` fields from earlier API
> versions are no longer present — the title is embedded as leading
> `**bold text**` in the `comment` markdown.
```

**Example (captured):**

````json
{
  "type": "review_comment",
  "payload": {
    "filename": "coderabbit-cli/test_vuln2.py",
    "startLine": 13,
    "endLine": 15,
    "type": "actionable",
    "severity": "critical",
    "comment": "**Critical: SQL injection vulnerability via string interpolation.**\n\nConstructing SQL with f-string interpolation allows attackers to inject malicious SQL...\n\n<details>\n<summary>🔒 Proposed fix: use parameterized queries</summary>\n\n```diff\n def execute_query(db, user_input):\n-    sql = f\"DELETE FROM users WHERE id = '{user_input}'\"\n-    db.execute(sql)\n+    sql = \"DELETE FROM users WHERE id = ?\"\n+    db.execute(sql, (user_input,))\n```\n</details>",
    "codegenInstructions": "Verify each finding against the current code and only fix it if needed.\n\nIn @coderabbit-cli/test_vuln2.py around lines 13 - 15, The execute_query function constructs SQL via f-string which allows SQL injection; change it to use a parameterized query...",
    "suggestions": [],
    "indicatorTypes": ["potential_issue"],
    "analysis": null,
    "toolOutputs": {},
    "fingerprint": ""
  },
  "reviewId": "c3a13e4a-0e68-46f8-b206-32c632f3ca08"
}
````

### 7.3 WebSocket Event Types

All subscription events have this tRPC envelope:

```json
{"id": 2, "result": {"type": "data", "data": {"type": "<event_type>", "payload": {...}, "reviewId": "<uuid>"}}}
```

| Event | Description | Payload |
|-------|-------------|---------|
| `product_settings` | User tier info (sent first) | `{ isPaidUser: boolean }` |
| `review_status` | Review progress update | `{ reviewStatus: "<status>", timestamp: number }` |
| `review_comment` | Individual review finding | See [ReviewComment schema](#72-review-comment-schema) |
| `review_completed` | Review finished successfully | `{ summary: "<markdown>", timestamp: number }` |
| `review_skipped` | No files to review | `{ reason: "<message>", timestamp: number }` |
| `review_error` | Error during review | `{ message: "<error>" }` |
| `rate_limit_exceeded` | Rate limit hit | `{ waitTime: "<N minutes and M seconds>", isPaidUser: boolean }` |

### Review Progress Statuses (in `review_status`)

| Status | Meaning |
|--------|---------|
| `connecting_to_review_service` | WebSocket connecting |
| `setting_up` | Server preparing review |
| `analyzing_files` | Analyzing file contents |
| `analyzing` | General analysis phase |
| `reviewing` | Generating review comments |
| `summarizing` | Generating summary |
| `review_started` | Review processing started |
| `review_skipped` | Review was skipped |
| `other` | Unspecified status |

### 7.4 Review Completed Payload

The `review_completed` event includes a markdown summary with:
- Actionable comment count
- Nitpick comments (included in summary only, not as separate events)
- A consolidated AI agent prompt covering all findings
- Review configuration and run metadata

```typescript
interface ReviewCompletedPayload {
  summary: string;     // Full markdown summary (see below)
  timestamp: number;   // Unix timestamp in milliseconds
}
```

The `summary` field contains structured markdown with:

- `🤖 Prompt for AI Agents` blocks with natural-language fix instructions
- `🧹 Nitpick comments` for minor issues not sent as individual events
- `ℹ️ Review info` with configuration, plan, and run ID

### 7.5 Internal State (for incremental reviews)

Used by the official CLI for incremental reviews via `previousState`:

```typescript
interface InternalState {
  prObjectives: string;            // Empty for CLI reviews
  rawSummaryMap: {                 // Per-file AI summaries
    [filename: string]: string;    // Markdown summary
  };
  rawSummary: string;              // Concatenated summaries
  reviewedCommitIds: string[];     // Commit SHAs reviewed
  crReviewed: boolean;             // Always true after review
}
```

______________________________________________________________________

## 8. Error Handling

### tRPC Error Format

```json
{
  "error": {
    "message": "<human-readable error>",
    "code": -32005,
    "data": {
      "code": "METHOD_NOT_SUPPORTED",
      "httpStatus": 405,
      "path": "organizations.getAllOrgs"
    }
  }
}
```

Error codes follow JSON-RPC 2.0 conventions.

### WebSocket Errors

Errors during review are delivered as `review_error` events on the WebSocket
subscription, **not** as HTTP error codes.

### Error Propagation

On failure, the CLI processes errors through multiple handlers:

1. Review error handler
1. Review failure handler
1. CLI error handler
1. Init/startup error handler

This results in 3-4 `cli_error` telemetry events for a single failure.

______________________________________________________________________

## 9. Rate Limiting

- **Mechanism:** Server-side, enforced via WebSocket subscription
- **Window:** ~20 minutes per user/organization (free tier)
- **Error delivery:** `rate_limit_exceeded` WebSocket event (not HTTP 429)
- **Payload:** `{ "waitTime": "20 minutes and 45 seconds", "isPaidUser": false }`
- **Timing:** Rate check happens **after** WebSocket connects and review is submitted;
  the server typically sends `product_settings` and `review_status: setting_up`
  before the rate limit event

### Official CLI behavior

The official CLI does **not** retry on rate limits — it exits immediately
with code 1.

### cr-review behavior

cr-review parses the `waitTime` string from the `rate_limit_exceeded` payload
and sleeps for the specified duration before retrying (up to 5 attempts).
Progress is printed to stderr so the user knows the process is alive:

```
Setting up review…
Rate limited — waiting 16m 1s…
```

### Example (captured)

```json
{
  "id": 2,
  "result": {
    "type": "data",
    "data": {
      "type": "rate_limit_exceeded",
      "payload": {
        "waitTime": "16 minutes and 1 seconds",
        "isPaidUser": false
      },
      "reviewId": "3bbc9695-35d5-4ef0-80cf-78e483f961ba"
    }
  }
}
```

### waitTime format

The `waitTime` field is a human-readable string:

```
"<N> minutes and <M> seconds"
```

Parse with regex: `(\d+)\s*minutes?\s*and\s*(\d+)\s*seconds?`

______________________________________________________________________

## 10. Configuration

### Project Config Files

Searched in working directory (first match wins):

1. `.coderabbit.yaml`
1. `.coderabbit.yml`
1. `coderabbit.yaml`
1. `coderabbit.yml`

Config files are sent as part of the review payload in the `files` array.

### Git Config Keys

| Key | Purpose |
|-----|---------|
| `coderabbit.machineId` | Persistent machine identifier |
| `coderabbit.baseBranch` | Configured base branch |
| `coderabbit.defaultBranch` | Default branch name |

Base branch detection: reads `coderabbit.baseBranch` → `coderabbit.defaultBranch` → falls back to `main`.

### Environment Variables

| Variable | Default | Purpose |
|----------|---------|---------|
| `CODERABBIT_LOG_LEVEL` | `info` | Log level (debug/info/warn/error) |
| `CODERABBIT_LOG_TRANSPORT` | `file` | Log output (file/console) |
| `CR_CLI_LOG_FILE` | (auto) | Custom log file path |
| `CR_CLI_AUTH_TIMEOUT` | `30000` | Auth timeout in ms |
| `CR_CLI_AUTH_DEBUG` | `false` | Enable auth debug logging |
| `CR_CLI_TELEMETRY_DISABLED` | `false` | Disable PostHog telemetry |
| `CODERABBIT_CLI_DISABLE_AUTO_UPDATE` | `false` | Disable auto-update |

### Data Directories

| Path | Purpose |
|------|---------|
| `~/.coderabbit/auth.json` | Authentication config |
| `~/.coderabbit/logs/` | Application logs (max 10 files) |
| `~/.coderabbit/reviews/` | Saved review sessions |
