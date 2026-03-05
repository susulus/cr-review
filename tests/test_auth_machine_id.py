"""Tests for machine ID management."""

from __future__ import annotations

from unittest.mock import patch

from cr_review.auth.machine_id import get_or_create_machine_id


def test_returns_existing_machine_id() -> None:
    """Returns an existing machine ID from git config."""
    with patch(
        "cr_review.auth.machine_id._read_git_config",
        return_value="cli/4118f364aed840308d40c0ff648951b4",
    ):
        result = get_or_create_machine_id()
    assert result == "cli/4118f364aed840308d40c0ff648951b4"


def test_creates_new_machine_id() -> None:
    """Creates and stores a new machine ID when none exists."""
    with (
        patch("cr_review.auth.machine_id._read_git_config", return_value=""),
        patch("cr_review.auth.machine_id._write_git_config") as mock_write,
    ):
        result = get_or_create_machine_id()

    assert result.startswith("cli/")
    assert len(result) == 4 + 32  # "cli/" + 32 hex chars
    mock_write.assert_called_once_with("coderabbit.machineId", result)


def test_machine_id_format() -> None:
    """Machine ID follows the format cli/{32-hex-chars}."""
    with (
        patch("cr_review.auth.machine_id._read_git_config", return_value=""),
        patch("cr_review.auth.machine_id._write_git_config"),
    ):
        result = get_or_create_machine_id()

    prefix, hex_part = result.split("/", 1)
    assert prefix == "cli"
    assert len(hex_part) == 32
    int(hex_part, 16)  # validates it's hex
