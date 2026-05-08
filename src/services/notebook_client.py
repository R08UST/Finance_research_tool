"""Thin wrapper around the unofficial ``notebooklm-py`` library.

Centralizes RPC calls so that exception classification (auth vs rpc vs other)
is consistent for every callsite in this codebase.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Dict, List

logger = logging.getLogger(__name__)


class NotebookAuthError(Exception):
    """Raised when NotebookLM credentials are missing/expired.

    Maps to the ``auth_expired`` / ``auth_required`` JSON error in CLI output.
    """


class NotebookRpcError(Exception):
    """Raised when a NotebookLM RPC call fails for any non-auth reason.

    Single-source failures of this type cause the affected entry to be
    skipped and recorded in ``errors[]`` without poisoning the whole sync.
    """


def _get_client():
    """Lazy-import the notebooklm library so test code can monkeypatch this."""
    import notebooklm  # type: ignore
    return notebooklm.Client()


def _is_auth_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return any(s in msg for s in ("401", "403", "unauthorized", "forbidden", "not logged in"))


class NotebookLMClient:
    def __init__(self) -> None:
        self._lib = _get_client()

    def _call(self, fn, *args, **kwargs):
        """Call a notebooklm RPC and classify its exceptions.

        Centralizes the auth-vs-rpc try/except shape used by every public
        method on this class.
        """
        try:
            return fn(*args, **kwargs)
        except Exception as exc:
            if _is_auth_error(exc):
                raise NotebookAuthError(str(exc)) from exc
            raise NotebookRpcError(str(exc)) from exc

    def ensure_authenticated(self) -> bool:
        self._call(self._lib.notebooks.list)
        return True

    def create_notebook(self, label: str) -> str:
        nb = self._call(self._lib.notebooks.create, title=label)
        return nb.id

    def delete_notebook(self, notebook_id: str) -> None:
        self._call(self._lib.notebooks.delete, notebook_id)

    def configure_persona(self, notebook_id: str, persona_text: str) -> None:
        self._call(
            self._lib.notebooks.configure,
            notebook=notebook_id,
            persona=persona_text,
        )

    def add_pdf_source(self, notebook_id: str, pdf_path: Path) -> str:
        src = self._call(self._lib.sources.add, notebook=notebook_id, file=str(pdf_path))
        return src.id

    def delete_source(self, notebook_id: str, source_id: str) -> None:
        self._call(self._lib.sources.delete, notebook=notebook_id, source=source_id)

    def ask(self, notebook_id: str, question: str) -> Dict[str, Any]:
        r = self._call(self._lib.chat.ask, notebook=notebook_id, question=question)
        return {"answer": r.answer, "citations": list(r.citations or [])}
