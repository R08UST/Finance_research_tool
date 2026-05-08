"""Handlers for the notebook-research CLI subcommands.

All handlers return ``dict`` and never raise (per the project's data-layer
convention). The CLI layer wraps these via ``_safe_call``.
"""

from __future__ import annotations

import logging
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)


def _import_playwright():
    from playwright.sync_api import sync_playwright  # type: ignore
    return sync_playwright


# Indirection so tests can patch.
sync_playwright = None  # type: ignore[assignment]


def _ensure_chromium_installed() -> Optional[str]:
    """Return None if chromium is ready; or an error string if install failed."""
    global sync_playwright
    if sync_playwright is None:
        sync_playwright = _import_playwright()

    try:
        with sync_playwright() as p:
            p.chromium.launch(headless=True).close()
        return None
    except Exception as exc:
        if "Executable doesn't exist" not in str(exc) and "playwright install" not in str(exc):
            return f"chromium_launch_failed: {exc}"

    # Run install, capturing output so it does NOT pollute stdout
    logger.info("chromium binary missing; running 'playwright install chromium'...")
    try:
        result = subprocess.run(
            [sys.executable, "-m", "playwright", "install", "chromium"],
            capture_output=True,
            text=True,
            check=False,
            timeout=600,  # 10 min — generous for a 200 MB download on slow links
        )
    except subprocess.TimeoutExpired as exc:
        return (
            "playwright_install_timeout: install exceeded 600 s; "
            "manually run: python -m playwright install chromium"
        )
    except Exception as exc:
        return f"playwright_install_failed: {exc}"

    if result.stdout:
        logger.info("playwright install stdout: %s", result.stdout)
    if result.stderr:
        logger.info("playwright install stderr: %s", result.stderr)
    if result.returncode != 0:
        return (
            "playwright_install_failed: exit "
            f"{result.returncode}; manually run: python -m playwright install chromium"
        )

    # Verify chromium is now usable
    try:
        with sync_playwright() as p:
            p.chromium.launch(headless=True).close()
        return None
    except Exception as exc:
        return f"chromium_still_unusable_after_install: {exc}"


def _run_login_flow() -> Dict[str, Any]:
    """Run the notebooklm-py interactive login flow.

    Returns dict with at minimum ``cookie_path`` on success. Raises on
    library-level failure (caller converts to error dict).
    """
    import notebooklm  # type: ignore
    cookie_path = notebooklm.login_interactive()  # signature may vary; verify in Task 18
    return {"cookie_path": str(cookie_path)}


def _handle_notebook_init() -> Dict[str, Any]:
    err = _ensure_chromium_installed()
    if err is not None:
        return {
            "ok": False,
            "error": err,
            "remediation": "manually run: python -m playwright install chromium",
        }
    try:
        result = _run_login_flow()
    except Exception as exc:
        return {"ok": False, "error": f"login_failed: {exc}"}
    return {"ok": True, "message": "logged in", **result}
