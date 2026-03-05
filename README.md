# cr-review

CLI tool that submits local diffs to [CodeRabbit](https://coderabbit.ai) for AI code review.

Works with credentials from the official `coderabbit auth login` command — no re-authentication needed.

## Usage

```
cr-review                   # review staged changes
cr-review HEAD~3..HEAD      # review last 3 commits
cr-review main..feature     # review branch diff
cr-review --json            # JSON output
cr-review --api-key KEY     # use API key instead of OAuth
```

## Install

### Nix

```
nix run github:susulus/cr-review
```

Or add to your flake inputs:

```nix
{
  inputs.cr-review.url = "github:susulus/cr-review";
}
```

### pip

```
pip install .
```

Requires Python ≥ 3.13.

## Authentication

cr-review reads credentials saved by the official CodeRabbit CLI:

```
npx @coderabbitai/cli auth login
```

Tokens are read from the macOS Keychain (via `SecItemCopyMatching`) or Linux secret-service (via `secret-tool`) without password prompts.

> **Note:** Linux secret-service support is implemented but has not been tested yet.

Alternatively, pass `--api-key` or set `CODERABBIT_API_KEY`.

## Development

```
nix develop
PYTHONPATH=src pytest tests/
ruff check src/ tests/
mypy src/
```

## License

MIT
