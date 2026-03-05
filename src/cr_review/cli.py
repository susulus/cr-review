"""CLI entrypoint for cr-review.

Usage:
    cr-review [OPTIONS] [DIFF_TARGET]

DIFF_TARGET defaults to staged changes when omitted.
Examples:
    cr-review                   Review staged changes
    cr-review HEAD~3..HEAD      Review last 3 commits
    cr-review main..feature     Review branch diff
"""

from __future__ import annotations

import argparse
import logging
import sys

from cr_review import __version__
from cr_review.api.client import ReviewClient, ReviewError
from cr_review.api.types import ReviewStatus
from cr_review.auth import load_auth, refresh_token_if_needed
from cr_review.auth.token import make_api_key_credentials
from cr_review.diff import DiffTarget
from cr_review.diff.generate import DiffError, generate_diff
from cr_review.output import EXIT_ERROR, print_review, print_review_json


def build_parser() -> argparse.ArgumentParser:
    """Build the argument parser for cr-review."""
    parser = argparse.ArgumentParser(
        prog="cr-review",
        description="Review code changes using CodeRabbit AI.",
        epilog=(
            "Examples:\n"
            "  cr-review                   Review staged changes\n"
            "  cr-review HEAD~3..HEAD      Review last 3 commits\n"
            "  cr-review main..feature     Review branch diff\n"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "diff_target",
        nargs="?",
        default=None,
        metavar="DIFF_TARGET",
        help="Diff spec (e.g. HEAD~3..HEAD, main..feature). "
        "Defaults to staged changes.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="json_output",
        help="Output results as JSON.",
    )
    parser.add_argument(
        "--verbose",
        "-v",
        action="store_true",
        help="Show API request details.",
    )
    parser.add_argument(
        "--config",
        "-c",
        metavar="PATH",
        default=None,
        help="Path to a configuration file.",
    )
    parser.add_argument(
        "--api-key",
        metavar="KEY",
        default=None,
        help="CodeRabbit API key (overrides stored credentials).",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )
    return parser


_STATUS_LABELS: dict[ReviewStatus, str] = {
    ReviewStatus.CONNECTING: "Connecting…",
    ReviewStatus.SETTING_UP: "Setting up review…",
    ReviewStatus.ANALYZING_FILES: "Analyzing files…",
    ReviewStatus.ANALYZING: "Analyzing…",
    ReviewStatus.REVIEWING: "Reviewing…",
    ReviewStatus.SUMMARIZING: "Summarizing…",
}


def _print_status(status: ReviewStatus) -> None:
    """Print review progress to stderr so the user knows we're alive."""
    label = _STATUS_LABELS.get(status)
    if label:
        print(label, file=sys.stderr, flush=True)


def _configure_logging(*, verbose: bool) -> None:
    """Set up logging based on verbosity."""
    level = logging.DEBUG if verbose else logging.WARNING
    logging.basicConfig(
        level=level,
        format="%(name)s: %(message)s",
        stream=sys.stderr,
    )


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint. Returns the process exit code."""
    parser = build_parser()
    args = parser.parse_args(argv)

    _configure_logging(verbose=args.verbose)
    log = logging.getLogger(__name__)

    # Resolve credentials
    if args.api_key:
        creds = make_api_key_credentials(args.api_key)
    else:
        creds = load_auth()
        if not creds.is_authenticated:
            print(
                "Error: Not authenticated. Run 'coderabbit auth' or pass --api-key.",
                file=sys.stderr,
            )
            return EXIT_ERROR
        creds = refresh_token_if_needed(creds)

    # Parse diff target
    target = DiffTarget.from_arg(args.diff_target)
    log.debug("Diff target: %s", target)

    # Generate diff
    try:
        diff_result = generate_diff(target)
    except DiffError as e:
        print(f"Error: {e}", file=sys.stderr)
        return EXIT_ERROR

    if not diff_result.files:
        print("No changes to review.")
        return 0

    # Submit review
    try:
        client = ReviewClient(creds, status_callback=_print_status)
        result = client.submit_review(diff_result, version=__version__)
    except ReviewError as e:
        print(f"Error: {e}", file=sys.stderr)
        return EXIT_ERROR

    # Output results
    if args.json_output:
        return print_review_json(result)

    return print_review(result)


def _cli() -> None:
    """Wrapper that calls sys.exit with the return code."""
    sys.exit(main())


if __name__ == "__main__":
    _cli()
