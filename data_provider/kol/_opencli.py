"""Thin subprocess wrapper around the `opencli` binary.

OpenCLI runs through a local daemon talking to a Chrome extension that reuses
the user's logged-in session, so no API keys are needed but the daemon and
extension must be alive (`opencli doctor` to check).
"""

from __future__ import annotations

import json
import platform
import shutil
import subprocess
from typing import Any

DEFAULT_TIMEOUT = 180  # OpenCLI page-driven calls can be slow on a cold tab


class OpenCLIError(RuntimeError):
    """Raised when an opencli call fails or returns non-JSON output."""


def _is_wsl_with_windows_opencli() -> bool:
    """True when running on Linux/WSL but opencli lives under /mnt/c.

    The npm-installed opencli shim invokes `node`, which isn't on a WSL
    Linux PATH by default — calling via cmd.exe interop sidesteps that.
    """
    if platform.system() != "Linux":
        return False
    found = shutil.which("opencli")
    return bool(found and found.startswith("/mnt/"))


def _resolve_command(args: list[str]) -> list[str]:
    bin_path = shutil.which("opencli")
    if not bin_path:
        raise OpenCLIError(
            "opencli binary not found on PATH. Install with `npm i -g @jackwener/opencli`."
        )
    if _is_wsl_with_windows_opencli():
        # The npm-installed opencli shim is a portable `#!/bin/sh` script that
        # invokes `node` against the CLI's JS entrypoint. Two ways to drive it
        # from WSL when opencli lives under /mnt/c:
        #   1. If `node` is on the WSL Linux PATH, run the shim directly — JS
        #      is portable, and the daemon is a separate Windows process the
        #      CLI just talks to over localhost:19825.
        #   2. Otherwise fall back to `cmd.exe /c opencli` interop, which
        #      resolves against Windows PATH where node is installed.
        # Some WSL distros disable interop (`appendWindowsPath=false` plus no
        # binfmt registration), so cmd.exe isn't always reachable — we have to
        # prefer path (1) when possible.
        if shutil.which("node"):
            return [bin_path, *args]
        if shutil.which("cmd.exe"):
            return ["cmd.exe", "/c", "opencli", *args]
        raise OpenCLIError(
            "opencli is at a Windows path but neither `node` (to run the shim) "
            "nor `cmd.exe` (for WSL interop) is reachable. Install nodejs in "
            "WSL or enable WSL interop."
        )
    return [bin_path, *args]


def run_json(args: list[str], timeout: int = DEFAULT_TIMEOUT) -> Any:
    """Run `opencli <args> -f json` and parse stdout as JSON.

    Raises OpenCLIError on non-zero exit or unparseable output.
    """
    cmd = _resolve_command([*args, "-f", "json"])
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=timeout,
        encoding="utf-8",
        errors="replace",
    )
    if proc.returncode != 0:
        raise OpenCLIError(
            f"opencli failed (exit {proc.returncode}): {' '.join(cmd)}\n"
            f"stderr: {proc.stderr.strip()}"
        )
    stdout = proc.stdout.strip()
    if not stdout:
        raise OpenCLIError(f"opencli returned empty output: {' '.join(cmd)}")
    try:
        return json.loads(stdout)
    except json.JSONDecodeError as exc:
        raise OpenCLIError(
            f"opencli output not valid JSON ({exc}): {' '.join(cmd)}\n"
            f"stdout head: {stdout[:500]}"
        ) from exc


def doctor_ok() -> bool:
    """Best-effort check that the daemon + extension are connected."""
    try:
        proc = subprocess.run(
            _resolve_command(["doctor"]),
            capture_output=True,
            text=True,
            timeout=20,
            encoding="utf-8",
            errors="replace",
        )
    except (subprocess.TimeoutExpired, OpenCLIError):
        return False
    out = (proc.stdout or "") + (proc.stderr or "")
    return "Everything looks good" in out
