"""Machine ID management.

The machine ID is stored in git global config as `coderabbit.machineId`
with the format `cli/{uuid-without-dashes}`.
"""

from __future__ import annotations

import subprocess
import uuid


def get_or_create_machine_id() -> str:
    """Get or create the machine ID from git global config.

    Format: cli/{uuid_hex} (e.g., cli/4118f364aed840308d40c0ff648951b4)
    """
    machine_id = _read_git_config("coderabbit.machineId")
    if machine_id:
        return machine_id

    new_id = f"cli/{uuid.uuid4().hex}"
    _write_git_config("coderabbit.machineId", new_id)
    return new_id


def _read_git_config(key: str) -> str:
    """Read a value from git global config."""
    try:
        cmd = ["git", "config", "--global", key]
        result = subprocess.run(  # noqa: S603
            cmd,
            capture_output=True,
            text=True,
            check=False,
        )
        return result.stdout.strip() if result.returncode == 0 else ""
    except FileNotFoundError:
        return ""


def _write_git_config(key: str, value: str) -> None:
    """Write a value to git global config."""
    cmd = ["git", "config", "--global", key, value]
    subprocess.run(  # noqa: S603
        cmd,
        capture_output=True,
        text=True,
        check=True,
    )
