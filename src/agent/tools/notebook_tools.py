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


def _resolve_or_create_notebook(
    *,
    codes: List[str],
    notebook_name: Optional[str],
    repo,
    client,
    company_name,           # callable: code -> Chinese name
    persona_text: str,
):
    """Cloud-first state machine.

    Local row only persists after both cloud-create AND persona-configure
    succeed. On either failure, compensate by deleting the cloud notebook;
    if compensation also fails, log an orphan warning and re-raise the
    ORIGINAL exception (not the cleanup exception).
    """
    if notebook_name:
        nb = repo.find_by_theme(notebook_name)
        if nb is not None:
            return nb
        label, label_kind, primary_code = notebook_name, "theme", None
    else:
        # caller has already validated codes has length 1 in the no-name path
        code = codes[0]
        nb = repo.find_by_code(code)
        if nb is not None:
            return nb
        label = f"{company_name(code)} ({code})"
        label_kind, primary_code = "code", code

    notebook_id = client.create_notebook(label)
    try:
        client.configure_persona(notebook_id, persona_text)
        repo.create_active(
            notebook_id=notebook_id,
            label=label,
            label_kind=label_kind,
            code=primary_code,
            persona_set=True,
        )
    except Exception:
        try:
            client.delete_notebook(notebook_id)
        except Exception as cleanup_err:
            logger.error(
                "orphan notebook %s in cloud (cleanup failed: %s)",
                notebook_id, cleanup_err,
            )
        raise
    return repo.find_by_id(notebook_id)
