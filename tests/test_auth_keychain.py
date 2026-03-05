"""Tests for keychain secret reading."""

from __future__ import annotations

import subprocess
from unittest.mock import MagicMock, patch

import pytest

from cr_review.auth.keychain import (
    SERVICE_NAME,
    _read_linux_secret,
    _read_macos_keychain,
    read_keychain_secret,
)


@pytest.fixture(autouse=True)
def _clear_keychain_cache() -> None:
    """Clear the lru_cache between tests so mocks take effect."""
    read_keychain_secret.cache_clear()


def test_service_name() -> None:
    """Keychain service name matches the official CLI."""
    assert SERVICE_NAME == "@coderabbitai/cli"


def test_macos_keychain_success() -> None:
    """macOS keychain returns token on success."""
    with patch(
        "cr_review.auth.keychain._secitem_copy_matching",
        return_value="my-secret-token",
    ):
        assert _read_macos_keychain("accessToken") == "my-secret-token"


def test_macos_keychain_not_found() -> None:
    """macOS keychain returns empty string when entry is missing."""
    with patch(
        "cr_review.auth.keychain._secitem_copy_matching",
        return_value="",
    ):
        assert _read_macos_keychain("accessToken") == ""


def test_macos_keychain_exception() -> None:
    """Handles exceptions from SecItemCopyMatching gracefully."""
    with patch(
        "cr_review.auth.keychain._secitem_copy_matching",
        side_effect=OSError("framework not found"),
    ):
        assert _read_macos_keychain("accessToken") == ""


def test_linux_secret_success() -> None:
    """Linux secret-tool returns token on success."""
    mock_result = MagicMock()
    mock_result.returncode = 0
    mock_result.stdout = "linux-secret-token\n"

    with patch("cr_review.auth.keychain.subprocess.run", return_value=mock_result):
        assert _read_linux_secret("accessToken") == "linux-secret-token"


def test_linux_secret_not_found() -> None:
    """Linux secret-tool returns empty string when entry is missing."""
    mock_result = MagicMock()
    mock_result.returncode = 1
    mock_result.stdout = ""

    with patch("cr_review.auth.keychain.subprocess.run", return_value=mock_result):
        assert _read_linux_secret("accessToken") == ""


def test_linux_secret_command_not_found() -> None:
    """Handles missing `secret-tool` command gracefully."""
    with patch(
        "cr_review.auth.keychain.subprocess.run",
        side_effect=FileNotFoundError("secret-tool not found"),
    ):
        assert _read_linux_secret("accessToken") == ""


def test_linux_secret_timeout() -> None:
    """Handles timeout gracefully."""
    with patch(
        "cr_review.auth.keychain.subprocess.run",
        side_effect=subprocess.TimeoutExpired("secret-tool", 5),
    ):
        assert _read_linux_secret("accessToken") == ""


def test_read_keychain_secret_dispatches_to_macos() -> None:
    """Dispatches to macOS implementation on Darwin."""
    with (
        patch("cr_review.auth.keychain.platform.system", return_value="Darwin"),
        patch(
            "cr_review.auth.keychain._read_macos_keychain",
            return_value="darwin-token",
        ) as mock_macos,
    ):
        result = read_keychain_secret("accessToken")
        assert result == "darwin-token"
        mock_macos.assert_called_once_with("accessToken")


def test_read_keychain_secret_dispatches_to_linux() -> None:
    """Dispatches to Linux implementation on Linux."""
    with (
        patch("cr_review.auth.keychain.platform.system", return_value="Linux"),
        patch(
            "cr_review.auth.keychain._read_linux_secret",
            return_value="linux-token",
        ) as mock_linux,
    ):
        result = read_keychain_secret("accessToken")
        assert result == "linux-token"
        mock_linux.assert_called_once_with("accessToken")


def test_read_keychain_secret_unsupported_platform() -> None:
    """Returns empty string on unsupported platforms."""
    with patch("cr_review.auth.keychain.platform.system", return_value="Windows"):
        assert read_keychain_secret("accessToken") == ""
