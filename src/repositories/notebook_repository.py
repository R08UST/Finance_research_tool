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
