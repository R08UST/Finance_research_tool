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

from src.services.notebook_client import NotebookAuthError, NotebookRpcError
from src.services.pdf_downloader import PdfDownloadError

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
        nb = repo.create_active(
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
    # ``find_by_id`` would round-trip through the DB, but the session is
    # configured with ``autoflush=False`` (see src/storage.py); the just-added
    # row would not yet be visible to a query in the same session. Return the
    # in-memory entity from ``create_active`` directly — it carries the
    # ``notebook_id`` and ``label_kind`` the caller needs, and will be
    # flushed/committed by the surrounding ``session_scope``.
    return nb


def _handle_notebook_sync(
    *,
    codes: List[str],
    notebook_name: Optional[str],
    years: int,
    all_: bool,
    repo,
    client,
    fetcher,
    downloader,
    pdf_root: Path,
    persona_text: str,
    company_name,
) -> Dict[str, Any]:
    if not codes:
        return {"ok": False, "error": "codes_required"}
    if len(codes) > 1 and not notebook_name:
        return {
            "ok": False,
            "error": "notebook_name_required",
            "message": "--notebook-name required when syncing >1 code",
        }

    try:
        notebook = _resolve_or_create_notebook(
            codes=codes, notebook_name=notebook_name,
            repo=repo, client=client, company_name=company_name,
            persona_text=persona_text,
        )
    except NotebookAuthError as exc:
        return {"ok": False, "error": "auth_expired",
                "remediation": "run: python -m ai_cli notebook-init",
                "detail": str(exc)}
    except NotebookRpcError as exc:
        return {"ok": False, "error": "notebook_create_failed", "detail": str(exc)}

    added = 0
    skipped = 0
    errors: List[Dict[str, Any]] = []

    for code in codes:
        try:
            filings = fetcher.list_filings(code, years=years, only_main=not all_)
        except Exception as exc:
            errors.append({"code": code, "stage": "fetch", "error": str(exc)})
            continue

        for filing in filings:
            try:
                dl = downloader.download(filing, pdf_root / code)
            except PdfDownloadError as exc:
                errors.append({"code": code, "title": filing.title,
                               "stage": "download", "error": str(exc)})
                continue

            if repo.is_source_synced(notebook.notebook_id, dl.content_hash):
                skipped += 1
                continue

            try:
                source_id = client.add_pdf_source(notebook.notebook_id, dl.path)
            except NotebookAuthError as exc:
                # auth errors abort the whole sync
                return _auth_expired_payload(
                    notebook=notebook, added=added, skipped=skipped,
                    errors=errors, detail=str(exc),
                )
            except NotebookRpcError as exc:
                errors.append({"code": code, "title": filing.title,
                               "stage": "upload", "error": str(exc)})
                continue

            try:
                repo.record_source(
                    notebook_id=notebook.notebook_id,
                    content_hash=dl.content_hash, source_id=source_id,
                    title=filing.title, date=filing.date,
                    source_url=filing.url, code=code,
                )
            except Exception as record_err:
                try:
                    client.delete_source(notebook.notebook_id, source_id)
                except Exception as cleanup_err:
                    logger.error(
                        "orphan source %s/%s in cloud (cleanup failed: %s)",
                        notebook.notebook_id, source_id, cleanup_err,
                    )
                errors.append({"code": code, "title": filing.title,
                               "stage": "record", "error": str(record_err)})
                continue

            added += 1

    if added > 0 or skipped > 0:
        repo.update_last_synced(notebook.notebook_id)

    return {
        "ok": True,
        "notebook_id": notebook.notebook_id,
        "notebook_url": f"https://notebooklm.google.com/notebook/{notebook.notebook_id}",
        "codes": codes,
        "added": added,
        "skipped": skipped,
        "total": added + skipped,
        "errors": errors,
    }


def _auth_expired_payload(*, notebook, added, skipped, errors, detail):
    return {
        "ok": False,
        "error": "auth_expired",
        "remediation": "run: python -m ai_cli notebook-init",
        "detail": detail,
        "notebook_id": notebook.notebook_id if notebook else None,
        "added": added, "skipped": skipped, "errors": errors,
    }


def _handle_notebook_list(*, repo) -> Dict[str, Any]:
    items = []
    for nb in repo.list_all():
        items.append({
            "notebook_id": nb.notebook_id,
            "label": nb.label,
            "label_kind": nb.label_kind,
            "code": nb.code,
            "last_synced_at": str(nb.last_synced_at) if nb.last_synced_at else None,
            "created_at": str(nb.created_at) if nb.created_at else None,
            "url": f"https://notebooklm.google.com/notebook/{nb.notebook_id}",
        })
    return {"ok": True, "total": len(items), "items": items}


def _resolve_target_notebook(*, code, notebook_name, repo):
    if code and notebook_name:
        return None, "code_and_name_mutually_exclusive"
    if not code and not notebook_name:
        return None, "code_or_name_required"
    nb = repo.find_by_code(code) if code else repo.find_by_theme(notebook_name)
    if nb is None:
        return None, "not_found"
    return nb, None


def _handle_notebook_delete(*, code, notebook_name, repo, client) -> Dict[str, Any]:
    nb, err = _resolve_target_notebook(code=code, notebook_name=notebook_name, repo=repo)
    if err:
        return {"ok": False, "error": err}
    try:
        client.delete_notebook(nb.notebook_id)
    except NotebookAuthError as exc:
        return {"ok": False, "error": "auth_expired",
                "remediation": "run: python -m ai_cli notebook-init",
                "detail": str(exc)}
    except NotebookRpcError as exc:
        # Surface but still attempt local cleanup so user can re-create cleanly
        logger.warning("cloud delete failed for %s: %s", nb.notebook_id, exc)
    repo.delete(nb.notebook_id)
    return {"ok": True, "notebook_id": nb.notebook_id, "deleted": True}


def _handle_notebook_ask(*, code, notebook_name, question, repo, client) -> Dict[str, Any]:
    nb, err = _resolve_target_notebook(code=code, notebook_name=notebook_name, repo=repo)
    if err:
        return {"ok": False, "error": err}
    try:
        result = client.ask(nb.notebook_id, question)
    except NotebookAuthError as exc:
        return {"ok": False, "error": "auth_expired",
                "remediation": "run: python -m ai_cli notebook-init",
                "detail": str(exc)}
    except NotebookRpcError as exc:
        return {"ok": False, "error": "ask_failed", "detail": str(exc)}
    return {
        "ok": True,
        "notebook_id": nb.notebook_id,
        "question": question,
        "answer": result.get("answer", ""),
        "citations": result.get("citations", []),
    }


# === CLI-facing wrappers ===
#
# The underscore handlers above are deliberately dependency-injected so they
# can be unit-tested with fakes. The wrappers here build the real session /
# repo / client / fetcher / downloader and forward the call. The CLI layer
# (ai_cli/cli.py) imports only these public ``handle_*_cli`` functions.


def _open_session_scope():
    """Yield a transactional session scoped to one CLI invocation.

    Delegates to ``DatabaseManager.session_scope`` (defined in
    ``src/storage.py``), which is the canonical project context manager:
    commits on normal exit, rolls back on exception, always closes the
    session. Use with a ``with`` statement::

        with _open_session_scope() as session:
            ...

    This is the fix for the CRITICAL bug where the previous wrappers
    built a ``NotebookRepository`` on a fresh, never-committed session
    and the local row was lost after a successful cloud sync.
    """
    from src.storage import DatabaseManager
    return DatabaseManager.get_instance().session_scope()


def _build_deps_for_session(session):
    """Build handler dependencies bound to a specific session.

    The session must be supplied by the caller (typically via
    :func:`_open_session_scope`) so commit/rollback semantics live at
    the CLI wrapper boundary, not inside the repository.
    """
    from src.repositories.notebook_repository import NotebookRepository
    from src.services.notebook_client import NotebookLMClient
    from src.services.disclosure_fetcher import DisclosureFetcher
    from src.services.pdf_downloader import PdfDownloader

    return {
        "repo": NotebookRepository(session),
        "client": NotebookLMClient(),
        "fetcher": DisclosureFetcher(),
        "downloader": PdfDownloader(),
    }


def _load_persona_text() -> str:
    p = (
        Path(__file__).resolve().parents[3]
        / "ai_cli" / "skills" / "notebook-research"
        / "references" / "persona_prompt.md"
    )
    return p.read_text(encoding="utf-8") if p.exists() else ""


def _company_name(code: str) -> str:
    """Best-effort code -> Chinese name; falls back to the code itself.

    The project ships a ``STOCK_NAME_MAP`` dict in
    ``src/data/stock_mapping.py`` but no ``lookup_name`` function. We try
    the dict lookup and degrade gracefully on any import error so this
    helper never raises.
    """
    try:
        from src.data.stock_mapping import STOCK_NAME_MAP  # type: ignore
        return STOCK_NAME_MAP.get(code) or code
    except Exception:
        return code


def handle_notebook_sync_cli(*, codes, notebook_name, years, all_):
    with _open_session_scope() as session:
        deps = _build_deps_for_session(session)
        return _handle_notebook_sync(
            codes=codes,
            notebook_name=notebook_name,
            years=years,
            all_=all_,
            pdf_root=Path("data/pdfs"),
            persona_text=_load_persona_text(),
            company_name=_company_name,
            **deps,
        )


def handle_notebook_list_cli():
    from src.repositories.notebook_repository import NotebookRepository
    with _open_session_scope() as session:
        return _handle_notebook_list(repo=NotebookRepository(session))


def handle_notebook_delete_cli(*, code, notebook_name):
    from src.repositories.notebook_repository import NotebookRepository
    from src.services.notebook_client import NotebookLMClient
    with _open_session_scope() as session:
        return _handle_notebook_delete(
            code=code,
            notebook_name=notebook_name,
            repo=NotebookRepository(session),
            client=NotebookLMClient(),
        )


def handle_notebook_ask_cli(*, code, notebook_name, question):
    from src.repositories.notebook_repository import NotebookRepository
    from src.services.notebook_client import NotebookLMClient
    with _open_session_scope() as session:
        return _handle_notebook_ask(
            code=code,
            notebook_name=notebook_name,
            question=question,
            repo=NotebookRepository(session),
            client=NotebookLMClient(),
        )
