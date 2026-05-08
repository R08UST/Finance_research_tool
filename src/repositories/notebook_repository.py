"""DAO for the NotebookLM research state.

Note: cascade-delete is implemented explicitly in :meth:`delete` (see Task 4)
because :file:`src/storage.py` does not enable ``PRAGMA foreign_keys=ON``.
"""

from __future__ import annotations

import logging
from typing import Optional

import sqlalchemy as sa
from sqlalchemy.orm import Session

from src.storage import NotebookResearch, NotebookSource

logger = logging.getLogger(__name__)


class NotebookRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def find_by_code(self, code: str) -> Optional[NotebookResearch]:
        return (
            self.session.query(NotebookResearch)
            .filter(NotebookResearch.label_kind == "code",
                    NotebookResearch.code == code)
            .one_or_none()
        )

    def find_by_theme(self, name: str) -> Optional[NotebookResearch]:
        return (
            self.session.query(NotebookResearch)
            .filter(NotebookResearch.label_kind == "theme",
                    NotebookResearch.label == name)
            .one_or_none()
        )

    def find_by_id(self, notebook_id: str) -> Optional[NotebookResearch]:
        return (
            self.session.query(NotebookResearch)
            .filter(NotebookResearch.notebook_id == notebook_id)
            .one_or_none()
        )

    def create_active(
        self,
        *,
        notebook_id: str,
        label: str,
        label_kind: str,
        code: Optional[str] = None,
        persona_set: bool = False,
    ) -> NotebookResearch:
        """Create the local row only after the cloud notebook is confirmed.

        Caller must NOT call this until ``client.create_notebook`` and
        ``client.configure_persona`` (if any) have both succeeded.
        """
        if label_kind not in ("code", "theme"):
            raise ValueError(f"label_kind must be 'code' or 'theme', got {label_kind!r}")
        nb = NotebookResearch(
            notebook_id=notebook_id, label=label, label_kind=label_kind,
            code=code, persona_set=persona_set,
        )
        self.session.add(nb)
        return nb

    def record_source(
        self,
        *,
        notebook_id: str,
        content_hash: str,
        source_id: str,
        title: Optional[str] = None,
        date: Optional[str] = None,
        source_url: Optional[str] = None,
        code: Optional[str] = None,
    ) -> NotebookSource:
        src = NotebookSource(
            notebook_id=notebook_id, content_hash=content_hash,
            source_id=source_id, title=title, date=date,
            source_url=source_url, code=code,
        )
        self.session.add(src)
        return src

    def is_source_synced(self, notebook_id: str, content_hash: str) -> bool:
        return (
            self.session.query(NotebookSource)
            .filter(NotebookSource.notebook_id == notebook_id,
                    NotebookSource.content_hash == content_hash)
            .one_or_none()
            is not None
        )

    def update_last_synced(self, notebook_id: str) -> None:
        self.session.query(NotebookResearch).filter(
            NotebookResearch.notebook_id == notebook_id
        ).update({NotebookResearch.last_synced_at: sa.func.now()},
                 synchronize_session=False)

    def list_all(self) -> list[NotebookResearch]:
        return self.session.query(NotebookResearch).all()

    def delete(self, notebook_id: str) -> None:
        """Delete a notebook and all its sources atomically.

        Implemented explicitly because PRAGMA foreign_keys=ON is NOT enabled
        in src/storage.py; ORM relationship cascade would not be enforced.

        Uses :meth:`Session.begin_nested` when an outer transaction already
        exists (SAVEPOINT), or :meth:`Session.begin` when none does. This
        keeps the method composable: callers wrapping :meth:`delete` in their
        own transaction retain full control of commit/rollback, and standalone
        callers get a self-contained atomic operation.
        """
        ctx = (
            self.session.begin_nested()
            if self.session.in_transaction()
            else self.session.begin()
        )
        with ctx:
            self.session.execute(
                sa.delete(NotebookSource).where(
                    NotebookSource.notebook_id == notebook_id
                )
            )
            self.session.execute(
                sa.delete(NotebookResearch).where(
                    NotebookResearch.notebook_id == notebook_id
                )
            )
