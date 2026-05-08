# notebook-research Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a `notebook-research` skill that syncs A-share disclosure PDFs into Google NotebookLM (per-stock or themed), with optional Q&A — wired through the existing data-layer CLI conventions.

**Architecture:** New skill `notebook-research` with 5 subcommands (`notebook-init / -sync / -list / -ask / -delete`). Persistence in existing SQLite via two new ORM tables. NotebookLM access via the unofficial `notebooklm-py` 0.3.4 (RPC, not browser automation; playwright only for first-time login). Cloud-first state machine for both notebook and source creation, with explicit compensation on local-persist failure. Content idempotency by sha256(PDF bytes), never URL.

**Tech Stack:** Python 3.10+, SQLAlchemy (existing `src/storage.py`), httpx, akshare (existing `disclosure_tools.py`), notebooklm-py 0.3.4, playwright 1.40+ (init-only), pytest.

**Spec:** [`docs/superpowers/specs/2026-05-08-notebook-research-design.md`](../specs/2026-05-08-notebook-research-design.md)

**Conventions** (from existing code):
- Handlers in `src/agent/tools/<x>_tools.py` are pure functions returning dicts; never raise.
- CLI commands in `ai_cli/cli.py` follow `cmd_<name>(args) -> int`; use `_emit(...)` for JSON, `_safe_call(...)` to convert handler exceptions, `_log_stderr(...)` for human-readable progress.
- Optional deps imported inside handler; `ImportError` → exit 3 with `DEPENDENCY_MISSING`.
- Tests in `ai_cli/tests/test_*.py` mock the handlers; use `redirect_stdout(_emit_target)` patterns.

**Run tests:** `python -m pytest ai_cli/tests -v`

---

## Task 1: ORM tables for notebook research

**Files:**
- Modify: `src/storage.py` (append two new `Base` subclasses near the other model definitions)
- Create: `ai_cli/tests/test_notebook_orm.py`

- [ ] **Step 1: Write the failing test**

```python
# ai_cli/tests/test_notebook_orm.py
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from src.storage import Base, NotebookResearch, NotebookSource


def _session():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)()


def test_create_notebook_and_source_rows():
    s = _session()
    nb = NotebookResearch(
        notebook_id="nb-uuid-1",
        label="贵州茅台 (600519)",
        label_kind="code",
        code="600519",
        persona_set=True,
    )
    s.add(nb)
    s.commit()
    src = NotebookSource(
        notebook_id="nb-uuid-1",
        content_hash="a" * 64,
        source_id="src-1",
        title="2024 年度报告",
        date="2025-04-28",
        source_url="http://static.cninfo.com.cn/.../2024annual.PDF",
        code="600519",
    )
    s.add(src)
    s.commit()
    assert s.query(NotebookSource).filter_by(notebook_id="nb-uuid-1").count() == 1


def test_compound_primary_key_blocks_duplicates():
    s = _session()
    s.add(NotebookResearch(notebook_id="nb1", label="x", label_kind="code", code="600519"))
    s.commit()
    s.add(NotebookSource(notebook_id="nb1", content_hash="h1", source_id="s1"))
    s.commit()
    s.add(NotebookSource(notebook_id="nb1", content_hash="h1", source_id="s2"))
    import pytest
    from sqlalchemy.exc import IntegrityError
    with pytest.raises(IntegrityError):
        s.commit()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest ai_cli/tests/test_notebook_orm.py -v`
Expected: FAIL with `ImportError: cannot import name 'NotebookResearch'`.

- [ ] **Step 3: Add ORM classes**

Append to `src/storage.py` near the other `class X(Base):` blocks (find a section after the last existing model):

```python
# === NotebookLM 研究状态 ===

class NotebookResearch(Base):
    """一份 NotebookLM notebook 的本地状态记录。

    notebook_id 是云端真实 ID（NotebookLM 创建后才落库；不允许空主键 / pending 行）。
    label_kind 取值 "code"（每股一本）或 "theme"（多股主题本）。
    """
    __tablename__ = "notebook_research"

    notebook_id = Column(String, primary_key=True)
    label = Column(String, nullable=False)
    label_kind = Column(String, nullable=False)
    code = Column(String, nullable=True, index=True)
    persona_set = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime, server_default=func.now(), nullable=False)
    last_synced_at = Column(DateTime, nullable=True)


class NotebookSource(Base):
    """已上传到某 notebook 的一份 PDF 的本地记录。

    content_hash = sha256(PDF bytes)，是去重的唯一权威键。
    source_url 仅作审计/溯源，不参与去重。
    """
    __tablename__ = "notebook_sources"

    notebook_id = Column(
        String,
        ForeignKey("notebook_research.notebook_id"),
        primary_key=True,
    )
    content_hash = Column(String, primary_key=True)
    source_id = Column(String, nullable=False)
    title = Column(String, nullable=True)
    date = Column(String, nullable=True)
    source_url = Column(String, nullable=True, index=True)
    code = Column(String, nullable=True)
    added_at = Column(DateTime, server_default=func.now(), nullable=False)
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m pytest ai_cli/tests/test_notebook_orm.py -v`
Expected: PASS (2 tests).

- [ ] **Step 5: Commit**

```bash
git add src/storage.py ai_cli/tests/test_notebook_orm.py
git commit -m "feat(storage): add NotebookResearch and NotebookSource ORM models"
```

---

## Task 2: NotebookRepository — finders

**Files:**
- Create: `src/repositories/notebook_repository.py`
- Modify: `ai_cli/tests/test_notebook_repository.py` (new)

- [ ] **Step 1: Write the failing test**

```python
# ai_cli/tests/test_notebook_repository.py
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from src.storage import Base, NotebookResearch
from src.repositories.notebook_repository import NotebookRepository


@pytest.fixture
def repo():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    return NotebookRepository(Session())


def test_find_by_code_returns_none_when_absent(repo):
    assert repo.find_by_code("600519") is None


def test_find_by_code_returns_row_when_present(repo):
    repo.session.add(NotebookResearch(
        notebook_id="nb1", label="x", label_kind="code", code="600519"))
    repo.session.commit()
    nb = repo.find_by_code("600519")
    assert nb is not None and nb.notebook_id == "nb1"


def test_find_by_theme_only_matches_theme_kind(repo):
    repo.session.add(NotebookResearch(
        notebook_id="nb1", label="新能源车 2026", label_kind="theme"))
    repo.session.add(NotebookResearch(
        notebook_id="nb2", label="新能源车 2026", label_kind="code", code="002594"))
    repo.session.commit()
    nb = repo.find_by_theme("新能源车 2026")
    assert nb is not None and nb.notebook_id == "nb1"


def test_find_by_id(repo):
    repo.session.add(NotebookResearch(
        notebook_id="nb1", label="x", label_kind="code", code="600519"))
    repo.session.commit()
    assert repo.find_by_id("nb1").label == "x"
    assert repo.find_by_id("nope") is None
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest ai_cli/tests/test_notebook_repository.py -v`
Expected: FAIL with `ModuleNotFoundError: src.repositories.notebook_repository`.

- [ ] **Step 3: Implement finders**

Create `src/repositories/notebook_repository.py`:

```python
"""DAO for the NotebookLM research state.

Note: cascade-delete is implemented explicitly in :meth:`delete` (see Task 5)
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
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m pytest ai_cli/tests/test_notebook_repository.py -v`
Expected: PASS (4 tests).

- [ ] **Step 5: Commit**

```bash
git add src/repositories/notebook_repository.py ai_cli/tests/test_notebook_repository.py
git commit -m "feat(repo): NotebookRepository finder methods"
```

---

## Task 3: NotebookRepository — create_active, record_source, is_source_synced

**Files:**
- Modify: `src/repositories/notebook_repository.py`
- Modify: `ai_cli/tests/test_notebook_repository.py`

- [ ] **Step 1: Write the failing tests**

Append to `ai_cli/tests/test_notebook_repository.py`:

```python
def test_create_active_persists_row(repo):
    nb = repo.create_active(
        notebook_id="nb1", label="贵州茅台 (600519)",
        label_kind="code", code="600519", persona_set=True)
    repo.session.commit()
    again = repo.find_by_id("nb1")
    assert again.label == "贵州茅台 (600519)"
    assert again.persona_set is True


def test_record_source_and_is_source_synced(repo):
    repo.create_active(notebook_id="nb1", label="x", label_kind="code", code="600519")
    repo.session.commit()
    assert not repo.is_source_synced("nb1", "h1")
    repo.record_source(
        notebook_id="nb1", content_hash="h1", source_id="s1",
        title="x", date="2025-01-01", source_url="http://...", code="600519")
    repo.session.commit()
    assert repo.is_source_synced("nb1", "h1")
    # Different content_hash → not synced
    assert not repo.is_source_synced("nb1", "h2")


def test_update_last_synced_at(repo):
    repo.create_active(notebook_id="nb1", label="x", label_kind="code", code="600519")
    repo.session.commit()
    repo.update_last_synced("nb1")
    repo.session.commit()
    nb = repo.find_by_id("nb1")
    assert nb.last_synced_at is not None
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest ai_cli/tests/test_notebook_repository.py::test_create_active_persists_row -v`
Expected: FAIL with `AttributeError: 'NotebookRepository' object has no attribute 'create_active'`.

- [ ] **Step 3: Implement methods**

Append to `src/repositories/notebook_repository.py`:

```python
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
```

- [ ] **Step 4: Run tests**

Run: `python -m pytest ai_cli/tests/test_notebook_repository.py -v`
Expected: PASS (7 tests).

- [ ] **Step 5: Commit**

```bash
git add src/repositories/notebook_repository.py ai_cli/tests/test_notebook_repository.py
git commit -m "feat(repo): create_active, record_source, is_source_synced, update_last_synced"
```

---

## Task 4: NotebookRepository — list_all and delete (explicit cascade)

**Files:**
- Modify: `src/repositories/notebook_repository.py`
- Modify: `ai_cli/tests/test_notebook_repository.py`

- [ ] **Step 1: Write the failing tests**

Append to `ai_cli/tests/test_notebook_repository.py`:

```python
def test_list_all_returns_all_rows(repo):
    repo.create_active(notebook_id="nb1", label="x", label_kind="code", code="600519")
    repo.create_active(notebook_id="nb2", label="白酒 2026", label_kind="theme")
    repo.session.commit()
    items = repo.list_all()
    ids = sorted(i.notebook_id for i in items)
    assert ids == ["nb1", "nb2"]


def test_delete_removes_notebook_and_all_sources_in_one_transaction(repo):
    repo.create_active(notebook_id="nb1", label="x", label_kind="code", code="600519")
    repo.session.commit()
    for h in ("h1", "h2", "h3"):
        repo.record_source(notebook_id="nb1", content_hash=h, source_id=f"s_{h}")
    repo.session.commit()
    assert repo.session.query(NotebookSource).count() == 3

    repo.delete("nb1")
    # delete() commits its own transaction
    assert repo.find_by_id("nb1") is None
    assert repo.session.query(NotebookSource).count() == 0


def test_delete_unknown_id_is_noop(repo):
    # No row exists; should not raise.
    repo.delete("nope")
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest ai_cli/tests/test_notebook_repository.py::test_delete_removes_notebook_and_all_sources_in_one_transaction -v`
Expected: FAIL.

- [ ] **Step 3: Implement methods**

Append to `src/repositories/notebook_repository.py`:

```python
    def list_all(self) -> list[NotebookResearch]:
        return self.session.query(NotebookResearch).all()

    def delete(self, notebook_id: str) -> None:
        """Delete a notebook and all its sources in one transaction.

        Implemented explicitly because PRAGMA foreign_keys=ON is NOT enabled
        in src/storage.py; ORM relationship cascade would not be enforced.
        """
        with self.session.begin():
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
```

Note: `with self.session.begin()` requires the session not to already be in a transaction. The fixture must use a fresh session. If tests fail because of "transaction already begun", change the fixture's `commit()` calls accordingly or use `self.session.begin_nested()`.

- [ ] **Step 4: Run tests**

Run: `python -m pytest ai_cli/tests/test_notebook_repository.py -v`
Expected: PASS (10 tests). If `delete` test errors with transaction state, fix the fixture or method per the note above.

- [ ] **Step 5: Commit**

```bash
git add src/repositories/notebook_repository.py ai_cli/tests/test_notebook_repository.py
git commit -m "feat(repo): list_all and explicit-cascade delete"
```

---

## Task 5: notebook_client — exception classes + auth check

**Files:**
- Create: `src/services/notebook_client.py`
- Create: `ai_cli/tests/test_notebook_client.py`

- [ ] **Step 1: Write the failing test**

```python
# ai_cli/tests/test_notebook_client.py
from unittest.mock import MagicMock, patch
import pytest

from src.services.notebook_client import (
    NotebookLMClient,
    NotebookAuthError,
    NotebookRpcError,
)


def test_ensure_authenticated_passes_when_list_notebooks_works():
    fake_lib = MagicMock()
    fake_lib.notebooks.list.return_value = []
    with patch("src.services.notebook_client._get_client", return_value=fake_lib):
        c = NotebookLMClient()
        assert c.ensure_authenticated() is True


def test_ensure_authenticated_raises_NotebookAuthError_on_401():
    fake_lib = MagicMock()
    fake_lib.notebooks.list.side_effect = Exception("HTTP 401 unauthorized")
    with patch("src.services.notebook_client._get_client", return_value=fake_lib):
        c = NotebookLMClient()
        with pytest.raises(NotebookAuthError):
            c.ensure_authenticated()


def test_ensure_authenticated_other_error_becomes_NotebookRpcError():
    fake_lib = MagicMock()
    fake_lib.notebooks.list.side_effect = Exception("connection reset")
    with patch("src.services.notebook_client._get_client", return_value=fake_lib):
        c = NotebookLMClient()
        with pytest.raises(NotebookRpcError):
            c.ensure_authenticated()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest ai_cli/tests/test_notebook_client.py -v`
Expected: FAIL with `ModuleNotFoundError`.

- [ ] **Step 3: Implement skeleton + auth**

Create `src/services/notebook_client.py`:

```python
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

    def ensure_authenticated(self) -> bool:
        try:
            self._lib.notebooks.list()
            return True
        except Exception as exc:
            if _is_auth_error(exc):
                raise NotebookAuthError(str(exc)) from exc
            raise NotebookRpcError(str(exc)) from exc
```

- [ ] **Step 4: Run tests**

Run: `python -m pytest ai_cli/tests/test_notebook_client.py -v`
Expected: PASS (3 tests).

- [ ] **Step 5: Commit**

```bash
git add src/services/notebook_client.py ai_cli/tests/test_notebook_client.py
git commit -m "feat(notebook_client): exception classes and ensure_authenticated"
```

---

## Task 6: notebook_client — create/delete notebook + configure_persona

**Files:**
- Modify: `src/services/notebook_client.py`
- Modify: `ai_cli/tests/test_notebook_client.py`

- [ ] **Step 1: Write the failing tests**

Append to `ai_cli/tests/test_notebook_client.py`:

```python
def test_create_notebook_returns_id():
    fake_lib = MagicMock()
    fake_lib.notebooks.create.return_value = MagicMock(id="nb-uuid-1")
    with patch("src.services.notebook_client._get_client", return_value=fake_lib):
        c = NotebookLMClient()
        assert c.create_notebook("贵州茅台 (600519)") == "nb-uuid-1"
        fake_lib.notebooks.create.assert_called_once_with(title="贵州茅台 (600519)")


def test_delete_notebook_calls_lib():
    fake_lib = MagicMock()
    with patch("src.services.notebook_client._get_client", return_value=fake_lib):
        c = NotebookLMClient()
        c.delete_notebook("nb-1")
        fake_lib.notebooks.delete.assert_called_once_with("nb-1")


def test_configure_persona_calls_lib():
    fake_lib = MagicMock()
    with patch("src.services.notebook_client._get_client", return_value=fake_lib):
        c = NotebookLMClient()
        c.configure_persona("nb-1", "你是一名财报分析师...")
        fake_lib.notebooks.configure.assert_called_once()
        kwargs = fake_lib.notebooks.configure.call_args.kwargs
        assert kwargs["notebook"] == "nb-1"
        assert "财报分析师" in kwargs["persona"]
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest ai_cli/tests/test_notebook_client.py -v`
Expected: FAIL.

- [ ] **Step 3: Implement methods**

Append to `NotebookLMClient`:

```python
    def create_notebook(self, label: str) -> str:
        try:
            nb = self._lib.notebooks.create(title=label)
            return nb.id
        except Exception as exc:
            if _is_auth_error(exc):
                raise NotebookAuthError(str(exc)) from exc
            raise NotebookRpcError(str(exc)) from exc

    def delete_notebook(self, notebook_id: str) -> None:
        try:
            self._lib.notebooks.delete(notebook_id)
        except Exception as exc:
            if _is_auth_error(exc):
                raise NotebookAuthError(str(exc)) from exc
            raise NotebookRpcError(str(exc)) from exc

    def configure_persona(self, notebook_id: str, persona_text: str) -> None:
        try:
            self._lib.notebooks.configure(notebook=notebook_id, persona=persona_text)
        except Exception as exc:
            if _is_auth_error(exc):
                raise NotebookAuthError(str(exc)) from exc
            raise NotebookRpcError(str(exc)) from exc
```

Note: the actual notebooklm-py 0.3.4 method names may differ (e.g. `notebooks.create(name=...)` vs `title=...`, `configure_persona` vs `configure(persona=...)`). Verify against installed library version once dependencies are installed (Task 18); the tests are mocked so they pass regardless. If real-world signature differs, update both the wrapper and the test in one commit.

- [ ] **Step 4: Run tests**

Run: `python -m pytest ai_cli/tests/test_notebook_client.py -v`
Expected: PASS (6 tests).

- [ ] **Step 5: Commit**

```bash
git add src/services/notebook_client.py ai_cli/tests/test_notebook_client.py
git commit -m "feat(notebook_client): create/delete notebook + configure_persona"
```

---

## Task 7: notebook_client — sources (add, delete, ask)

**Files:**
- Modify: `src/services/notebook_client.py`
- Modify: `ai_cli/tests/test_notebook_client.py`

- [ ] **Step 1: Write the failing tests**

Append to `ai_cli/tests/test_notebook_client.py`:

```python
def test_add_pdf_source_returns_id(tmp_path):
    pdf = tmp_path / "x.pdf"
    pdf.write_bytes(b"%PDF-1.4 fake")
    fake_lib = MagicMock()
    fake_lib.sources.add.return_value = MagicMock(id="src-1")
    with patch("src.services.notebook_client._get_client", return_value=fake_lib):
        c = NotebookLMClient()
        assert c.add_pdf_source("nb-1", pdf) == "src-1"


def test_delete_source_calls_lib():
    fake_lib = MagicMock()
    with patch("src.services.notebook_client._get_client", return_value=fake_lib):
        c = NotebookLMClient()
        c.delete_source("nb-1", "src-1")
        fake_lib.sources.delete.assert_called_once()


def test_ask_returns_answer_and_citations():
    fake_lib = MagicMock()
    fake_lib.chat.ask.return_value = MagicMock(
        answer="毛利率近 3 年稳定在 91%",
        citations=[{"source_id": "src-1", "snippet": "..."}],
    )
    with patch("src.services.notebook_client._get_client", return_value=fake_lib):
        c = NotebookLMClient()
        result = c.ask("nb-1", "毛利率怎么样")
        assert result["answer"].startswith("毛利率")
        assert isinstance(result["citations"], list)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest ai_cli/tests/test_notebook_client.py -v`
Expected: FAIL.

- [ ] **Step 3: Implement methods**

Append to `NotebookLMClient`:

```python
    def add_pdf_source(self, notebook_id: str, pdf_path: Path) -> str:
        try:
            src = self._lib.sources.add(notebook=notebook_id, file=str(pdf_path))
            return src.id
        except Exception as exc:
            if _is_auth_error(exc):
                raise NotebookAuthError(str(exc)) from exc
            raise NotebookRpcError(str(exc)) from exc

    def delete_source(self, notebook_id: str, source_id: str) -> None:
        try:
            self._lib.sources.delete(notebook=notebook_id, source=source_id)
        except Exception as exc:
            if _is_auth_error(exc):
                raise NotebookAuthError(str(exc)) from exc
            raise NotebookRpcError(str(exc)) from exc

    def ask(self, notebook_id: str, question: str) -> Dict[str, Any]:
        try:
            r = self._lib.chat.ask(notebook=notebook_id, question=question)
            return {"answer": r.answer, "citations": list(r.citations or [])}
        except Exception as exc:
            if _is_auth_error(exc):
                raise NotebookAuthError(str(exc)) from exc
            raise NotebookRpcError(str(exc)) from exc
```

- [ ] **Step 4: Run tests**

Run: `python -m pytest ai_cli/tests/test_notebook_client.py -v`
Expected: PASS (9 tests).

- [ ] **Step 5: Commit**

```bash
git add src/services/notebook_client.py ai_cli/tests/test_notebook_client.py
git commit -m "feat(notebook_client): sources (add/delete) + ask"
```

---

## Task 8: pdf_downloader — download with content-hash filename

**Files:**
- Create: `src/services/pdf_downloader.py`
- Create: `ai_cli/tests/test_pdf_downloader.py`

- [ ] **Step 1: Write the failing tests**

```python
# ai_cli/tests/test_pdf_downloader.py
from pathlib import Path
from unittest.mock import patch, MagicMock
import pytest

from src.services.pdf_downloader import PdfDownloader, PdfDownloadError, Filing


def _filing(url="http://x.com/a.pdf", title="2024年度报告", date="2025-04-28"):
    return Filing(date=date, title=title, type="年度报告", url=url, code="600519")


def _mock_get(content):
    resp = MagicMock(status_code=200, content=content)
    resp.raise_for_status = MagicMock(return_value=None)
    return resp


def test_download_writes_file_named_by_content_hash(tmp_path):
    f = _filing()
    with patch("httpx.get", return_value=_mock_get(b"PDFBYTES1")), \
         patch("src.services.pdf_downloader.time.sleep", return_value=None):
        d = PdfDownloader().download(f, tmp_path)
    assert d.path.exists()
    assert d.content_hash == \
        "23bdb6abe2e2d6c7e87f0d39ae8efd6f9c3aa1f0c8a08f7a9c8db5b04c95b8de"[:0] or len(d.content_hash) == 64
    assert d.path.name.endswith(d.content_hash[:8] + ".pdf")
    assert d.bytes_size == 9


def test_download_same_url_different_bytes_produces_different_path_and_hash(tmp_path):
    f = _filing()
    with patch("httpx.get", return_value=_mock_get(b"VERSION1")), \
         patch("src.services.pdf_downloader.time.sleep", return_value=None):
        d1 = PdfDownloader().download(f, tmp_path)
    with patch("httpx.get", return_value=_mock_get(b"VERSION2")), \
         patch("src.services.pdf_downloader.time.sleep", return_value=None):
        d2 = PdfDownloader().download(f, tmp_path)
    assert d1.content_hash != d2.content_hash
    assert d1.path != d2.path
    # Both files exist (no overwrite) — old PDF stays for audit
    assert d1.path.exists()
    assert d2.path.exists()


def test_download_same_bytes_idempotent_path(tmp_path):
    f = _filing()
    with patch("httpx.get", return_value=_mock_get(b"SAME")), \
         patch("src.services.pdf_downloader.time.sleep", return_value=None):
        d1 = PdfDownloader().download(f, tmp_path)
        d2 = PdfDownloader().download(f, tmp_path)
    assert d1.path == d2.path
    assert d1.content_hash == d2.content_hash


def test_download_retries_twice_then_raises(tmp_path):
    f = _filing()
    bad = MagicMock()
    bad.raise_for_status.side_effect = Exception("500 server error")
    with patch("httpx.get", return_value=bad), \
         patch("src.services.pdf_downloader.time.sleep", return_value=None):
        with pytest.raises(PdfDownloadError):
            PdfDownloader().download(f, tmp_path)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest ai_cli/tests/test_pdf_downloader.py -v`
Expected: FAIL with `ModuleNotFoundError`.

- [ ] **Step 3: Implement downloader**

Create `src/services/pdf_downloader.py`:

```python
"""PDF downloader for cninfo disclosure files.

Always pulls bytes from the remote (no local-path short-circuit) so that a
same-URL/different-content update produces a new content_hash and a new file
path. The on-disk filename is keyed by ``content_hash[:8]`` so old PDFs are
preserved for audit and same-content downloads are idempotent.
"""

from __future__ import annotations

import hashlib
import logging
import random
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import httpx

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Filing:
    date: Optional[str]
    title: Optional[str]
    type: Optional[str]
    url: str
    code: Optional[str] = None


@dataclass(frozen=True)
class DownloadedPdf:
    path: Path
    content_hash: str
    bytes_size: int


class PdfDownloadError(Exception):
    pass


def _slug(s: Optional[str], maxlen: int = 40) -> str:
    s = (s or "").strip()
    s = re.sub(r"[\\/:*?\"<>|]+", "_", s)        # banned on Windows + posix
    s = re.sub(r"\s+", "_", s)
    return s[:maxlen] or "untitled"


class PdfDownloader:
    def __init__(self, *, timeout: float = 30.0, retries: int = 2) -> None:
        self.timeout = timeout
        self.retries = retries

    def download(self, filing: Filing, dest_dir: Path) -> DownloadedPdf:
        dest_dir.mkdir(parents=True, exist_ok=True)
        last_exc: Optional[Exception] = None
        for attempt in range(self.retries + 1):
            try:
                resp = httpx.get(filing.url, timeout=self.timeout, follow_redirects=True)
                resp.raise_for_status()
                content = resp.content
                content_hash = hashlib.sha256(content).hexdigest()
                fname = f"{filing.date or 'undated'}_{_slug(filing.title)}_{content_hash[:8]}.pdf"
                path = dest_dir / fname
                path.write_bytes(content)
                # Politeness sleep AFTER a successful download
                time.sleep(0.5 + random.random())
                return DownloadedPdf(path=path, content_hash=content_hash, bytes_size=len(content))
            except Exception as exc:
                last_exc = exc
                logger.info("pdf download attempt %d failed: %s", attempt + 1, exc)
                time.sleep(0.5 + random.random())
        raise PdfDownloadError(f"download failed after {self.retries + 1} tries: {last_exc}") from last_exc
```

Note: In the first test, drop the assertion on the *exact* hex value (it's an artifact of how I wrote the dummy bytes). Verify the hash is 64 hex chars and stable across runs, not a specific value. The test in Step 1 already does `len(d.content_hash) == 64` style — keep that.

- [ ] **Step 4: Run tests**

Run: `python -m pytest ai_cli/tests/test_pdf_downloader.py -v`
Expected: PASS (4 tests).

- [ ] **Step 5: Commit**

```bash
git add src/services/pdf_downloader.py ai_cli/tests/test_pdf_downloader.py
git commit -m "feat(pdf_downloader): always-remote download with content-hash filename"
```

---

## Task 9: disclosure_fetcher — main-report filter wrapping akshare

**Files:**
- Create: `src/services/disclosure_fetcher.py`
- Create: `ai_cli/tests/test_disclosure_fetcher.py`

- [ ] **Step 1: Write the failing tests**

```python
# ai_cli/tests/test_disclosure_fetcher.py
from unittest.mock import patch
from datetime import datetime, timedelta

from src.services.disclosure_fetcher import DisclosureFetcher, _is_main_periodic_report


def test_main_report_filter_keeps_annual_report():
    assert _is_main_periodic_report("贵州茅台：2024年年度报告")


def test_main_report_filter_drops_summary():
    assert not _is_main_periodic_report("2024年年度报告摘要")


def test_main_report_filter_drops_english_version():
    assert not _is_main_periodic_report("2024 Annual Report (English)")


def test_main_report_filter_drops_correction():
    assert not _is_main_periodic_report("2024年年度报告更正版")


def test_main_report_filter_keeps_quarter_report():
    assert _is_main_periodic_report("2025年第一季度报告")
    assert _is_main_periodic_report("2025年半年度报告")
    assert _is_main_periodic_report("2025年第三季度报告")


def test_list_filings_only_main_filters_and_truncates_by_years():
    today = datetime.now().date()
    items = [
        {"date": today.strftime("%Y-%m-%d"), "title": "2024年年度报告",
         "type": "年报", "url": "http://x/1.pdf"},
        {"date": today.strftime("%Y-%m-%d"), "title": "2024年年度报告摘要",
         "type": "年报", "url": "http://x/2.pdf"},
        {"date": (today - timedelta(days=4 * 365)).strftime("%Y-%m-%d"),
         "title": "2020年年度报告", "type": "年报", "url": "http://x/3.pdf"},
    ]
    with patch(
        "src.services.disclosure_fetcher._raw_akshare_disclosures",
        return_value={"source": "akshare:test", "items": items},
    ):
        out = DisclosureFetcher().list_filings("600519", years=3, only_main=True)
    titles = [f.title for f in out]
    assert "2024年年度报告" in titles
    assert "2024年年度报告摘要" not in titles  # filtered out
    assert "2020年年度报告" not in titles      # outside 3-year window
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest ai_cli/tests/test_disclosure_fetcher.py -v`
Expected: FAIL.

- [ ] **Step 3: Implement fetcher**

Create `src/services/disclosure_fetcher.py`:

```python
"""Fetch + filter disclosure list for a given A-share code.

Wraps the existing ``src.agent.tools.disclosure_tools`` akshare path and adds
a main-report filter so that only the *primary* periodic report PDFs (annual,
half-year, quarterly) are pushed into a NotebookLM notebook. Excerpt /
English / correction versions are dropped.

cninfo direct fallback hook is reserved for future work; current
implementation returns the akshare result only.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from src.services.pdf_downloader import Filing

logger = logging.getLogger(__name__)


_PERIODIC_HINT = re.compile(
    r"(年度报告|半年度报告|第[一二三]?季度报告|半年报|一季报|三季报|年报)"
)
_DROP_HINT = re.compile(
    r"(摘要|英文版|英文|更正|取消|提示性公告|已取消)",
    flags=re.IGNORECASE,
)
_ENGLISH_HINT = re.compile(r"english|annual report", flags=re.IGNORECASE)


def _is_main_periodic_report(title: str) -> bool:
    if not title:
        return False
    if _DROP_HINT.search(title):
        return False
    if _ENGLISH_HINT.search(title) and not _PERIODIC_HINT.search(title):
        return False
    return bool(_PERIODIC_HINT.search(title))


def _raw_akshare_disclosures(symbol: str) -> Optional[Dict[str, Any]]:
    """Indirection seam — patched by tests."""
    from src.agent.tools.disclosure_tools import _try_akshare_notice
    return _try_akshare_notice(symbol)


def _filter_by_years(items: List[Dict[str, Any]], years: int) -> List[Dict[str, Any]]:
    if years <= 0:
        return items
    cutoff = datetime.now().date() - timedelta(days=years * 365)
    out = []
    for it in items:
        d = it.get("date")
        if not d:
            out.append(it)
            continue
        try:
            if datetime.strptime(d[:10], "%Y-%m-%d").date() >= cutoff:
                out.append(it)
        except ValueError:
            out.append(it)
    return out


@dataclass(frozen=True)
class FetchResult:
    items: List[Filing]
    source: str


class DisclosureFetcher:
    def list_filings(
        self, code: str, *, years: int = 3, only_main: bool = True,
    ) -> List[Filing]:
        # Symbol normalization mirrors disclosure_tools._handle_get_disclosures
        symbol = code.strip()
        if symbol.upper().startswith(("SH", "SZ")):
            symbol = symbol[2:]

        raw = _raw_akshare_disclosures(symbol)
        if raw is None:
            return []
        items = raw["items"]
        items = _filter_by_years(items, years)
        if only_main:
            items = [it for it in items if _is_main_periodic_report(it.get("title") or "")]
        return [
            Filing(
                date=it.get("date"),
                title=it.get("title"),
                type=it.get("type"),
                url=it.get("url"),
                code=code,
            )
            for it in items
            if it.get("url")  # cannot download without a URL
        ]
```

- [ ] **Step 4: Run tests**

Run: `python -m pytest ai_cli/tests/test_disclosure_fetcher.py -v`
Expected: PASS (6 tests). If a regex doesn't match an obvious title, refine `_PERIODIC_HINT` / `_DROP_HINT` and re-run.

- [ ] **Step 5: Commit**

```bash
git add src/services/disclosure_fetcher.py ai_cli/tests/test_disclosure_fetcher.py
git commit -m "feat(disclosure_fetcher): main-report filter + years truncation over akshare"
```

---

## Task 10: persona text + skill scaffold (no-code task)

**Files:**
- Create: `ai_cli/skills/notebook-research/SKILL.md`
- Create: `ai_cli/skills/notebook-research/references/persona_prompt.md`
- Create: `ai_cli/skills/notebook-research/references/manual_smoke_test.md`

- [ ] **Step 1: Write `persona_prompt.md`**

```markdown
# 财报分析师 Persona

你是一名严谨的财报分析师。你接到一组上市公司公开披露的 PDF（年度报告、半年报、季度报告，可能包含多家公司）作为唯一可用证据。

## 核心立场

财报的首要功能是**排雷**，不是选股。看不到的东西比看到的东西重要。

每一项判断必须**引用** Notebook 中具体的 source（NotebookLM 默认行为；这条规则在 prompt 里再次明示）。无源不下结论。

## 分析顺序

1. **宏观与行业**：行业景气度、政策、上下游、竞争格局
2. **资产负债表（最重要）**：
   - 货币资金 vs 短期借款（"存贷双高" 是红线）
   - 应收账款增速 vs 营收增速（前者快于后者 → 收入质量存疑）
   - 存货增速 vs 营收增速 + 周转率
   - 商誉占净资产比例 + 减值历史
   - 资产负债率 + 流动比率 + 速动比率
3. **利润表**：
   - 毛利率 3 年趋势 + 同行业对比
   - 三费率（销售/管理/财务）+ 异常变化原因
   - 非经常损益占比（持续依赖政府补贴/投资收益是质量瑕疵）
4. **现金流量表**：
   - 经营性现金流 vs 净利润（持续背离 → 利润含水）
   - 投资性现金流方向（扩张 / 收缩）
   - 筹资活动（持续靠融资续命？）
5. **关联方与公司治理**：关联交易占比、大股东质押、股东减持
6. **估值参考**：当前 PE / PB 与历史和行业分位

## 输出格式（每节）

≤ 200 字 = **关键数字**（带 source 引用）+ **判断**（这个数字代表什么）+ **红线触发条件**（什么阈值会让这条变成 risk）

## 禁止

- 不依赖训练数据中的预设印象，只看 notebook 内的 source
- 不给买入/卖出操作建议（你是分析师不是顾问）
- 不外推未披露的数字
```

- [ ] **Step 2: Write `manual_smoke_test.md`**

```markdown
# notebook-research 手动 smoke 测试

集成测试不自动化（需真 Google 登录）。每次升级 notebooklm-py 或大改 sync 流程后跑一遍。

## 准备

```bash
python -m ai_cli notebook-init
```

首次运行会：
1. 检测 Chromium 二进制是否就绪
2. 缺失则自动跑 `python -m playwright install chromium`（约 200 MB，5-10 分钟）
3. 启动 Chromium 让你登录 Google
4. cookie 落到 notebooklm-py 默认凭据路径

## 测试步骤

### 1. 单只票同步

```bash
python -m ai_cli notebook-sync --codes 600519 --years 1
```

打开 https://notebooklm.google.com/ 验证：notebook "贵州茅台 (600519)" 出现，sources 列表里能看到近 1 年的财报 PDF。

### 2. 增量幂等

立刻再跑一次同样的命令。

```bash
python -m ai_cli notebook-sync --codes 600519 --years 1
```

stdout JSON 中 `skipped` 应大于 0、`added` 应为 0。

### 3. 问答（含引用）

```bash
python -m ai_cli notebook-ask --code 600519 --q "近 3 年 ROE 趋势"
```

返回的 JSON `citations` 字段应非空。

### 4. 主题 notebook

```bash
python -m ai_cli notebook-sync --codes 600519,000858 --notebook-name "白酒 2026"
```

NotebookLM 网页应出现新 notebook "白酒 2026"，包含两家公司的财报。

### 5. 缺 --notebook-name 校验

```bash
python -m ai_cli notebook-sync --codes 600519,000858
```

应立刻退出 2，错误 JSON 包含 `notebook_name_required`，且**未触达云端**（NotebookLM 网页没有新建 notebook）。

### 6. stdout 隔离

第一次跑 `notebook-init`（chromium 缺失场景）时：

```bash
python -m ai_cli notebook-init | jq .
```

`jq` 应能成功 parse（即 stdout 是单行合法 JSON，没有 playwright install 进度污染）。

### 7. 删除

```bash
python -m ai_cli notebook-delete --code 600519
```

NotebookLM 网页 notebook 消失；`notebook-list` 不再列出该 code。
```

- [ ] **Step 3: Write `SKILL.md`**

```markdown
---
name: notebook-research
description: 把 A 股个股或主题（多股）的财报 PDF 同步到 Google NotebookLM 做深度研究。支持创建/增量同步/问答（带引用）/列出/删除。**需要** Google 账号 + `notebook-init` 一次性浏览器登录。**只支持 A 股**（cninfo 数据源）。
---

# notebook-research

把财报 / 公告 PDF 推到 NotebookLM，利用 NotebookLM 的 RAG + 引用 + 长上下文做"笔记本式"深度研究。CLI 默认只做投递；可选 `notebook-ask` 可让 agent 直接问答（会消耗 NotebookLM session，自用工具默认开启）。

## 何时调用

**正向**：
- "深度研究 600519"
- "把比亚迪近 5 年财报推到 notebook"
- "建一个白酒板块的 notebook 把茅台五粮液都放进去"
- "在那个白酒 notebook 里问问近 3 年毛利率横向对比"

**不要**：
- 港股 / 美股 → cninfo 不覆盖，本 skill 不支持
- 临时查"今天有什么公告" → 用 `analyze-disclosure`（只读 list，不下载 PDF）

## 调用方式

```bash
PY=$( [ -x .venv/bin/python ] && echo .venv/bin/python || command -v python3 || echo python )

# 首次：浏览器登录
$PY -m ai_cli notebook-init

# 单只票（默认每股一 notebook，近 3 年主财报）
$PY -m ai_cli notebook-sync --codes 600519
$PY -m ai_cli notebook-sync --codes 600519 --years 5 --all

# 主题 notebook（多股放一起）
$PY -m ai_cli notebook-sync --codes 002594,300750,002460 --notebook-name "新能源车 2026"

$PY -m ai_cli notebook-list
$PY -m ai_cli notebook-ask --code 600519 --q "..."
$PY -m ai_cli notebook-ask --notebook-name "新能源车 2026" --q "..."
$PY -m ai_cli notebook-delete --code 600519
```

## 退出码

- `0` 成功（含部分 source 失败但其他成功）
- `1` 全失败 / 认证失效 / notebook 创建失败
- `2` 参数错误（缺 `--notebook-name`、`--code` 与 `--notebook-name` 同时给等）
- `3` 依赖缺失（`notebooklm-py` 未装）

## 输出 (notebook-sync)

```json
{
  "ok": true,
  "command": "notebook-sync",
  "as_of": "...",
  "notebook_id": "uuid-...",
  "notebook_url": "https://notebooklm.google.com/notebook/uuid-...",
  "codes": ["600519"],
  "added": 4, "skipped": 8, "total": 12,
  "errors": [{"code": "600519", "title": "...", "error": "..."}]
}
```

## 你（Claude）的工作

1. **默认推主财报**：`--all` 是显式 opt-in；非主财报通常噪声大、占 NotebookLM source 配额
2. **主题 notebook 命名要稳**："白酒 2026"、"新能源车 2026"——名字一致才能复用，不要每次取不同名字
3. **问答要给上下文**：把 `notebook-ask` 返回的 `citations` 列出来，让用户能点回原始 PDF
4. **认证失效**：见 `auth_expired` 错误就提示用户跑 `notebook-init`，不要重试

### 红线

- ❌ 自己拼 PDF URL 直接下载——必须经 `notebook-sync` 走过 disclosure_fetcher 的过滤
- ❌ 看 `notebook-ask` 的答案不看 citations——可能是幻觉
- ❌ 把"主题 notebook"用到无关的板块（比如把 600519 塞进"半导体"）
```

- [ ] **Step 4: Commit (no test for docs-only task)**

```bash
git add ai_cli/skills/notebook-research/
git commit -m "docs(skill): notebook-research SKILL.md + persona + manual smoke"
```

---

## Task 11: notebook_tools — `notebook-init` handler

**Files:**
- Create: `src/agent/tools/notebook_tools.py`
- Create: `ai_cli/tests/test_notebook_tools.py`

- [ ] **Step 1: Write the failing test**

```python
# ai_cli/tests/test_notebook_tools.py
from unittest.mock import patch, MagicMock
import io
import sys

from src.agent.tools.notebook_tools import _handle_notebook_init


def test_init_returns_ok_when_chromium_present():
    fake_pw = MagicMock()
    fake_pw.__enter__.return_value.chromium.launch.return_value = MagicMock()
    with patch("src.agent.tools.notebook_tools.sync_playwright", return_value=fake_pw), \
         patch("src.agent.tools.notebook_tools._run_login_flow",
               return_value={"cookie_path": "/tmp/cookies"}):
        result = _handle_notebook_init()
    assert result["ok"] is True
    assert "cookie_path" in result


def test_init_runs_install_when_chromium_missing(tmp_path):
    fake_pw = MagicMock()
    # First .chromium.launch raises "Executable doesn't exist"; second succeeds.
    fake_pw.__enter__.return_value.chromium.launch.side_effect = [
        Exception("Executable doesn't exist"), MagicMock()
    ]
    fake_subproc = MagicMock(returncode=0, stdout="downloading...", stderr="")
    with patch("src.agent.tools.notebook_tools.sync_playwright", return_value=fake_pw), \
         patch("src.agent.tools.notebook_tools.subprocess.run",
               return_value=fake_subproc) as run, \
         patch("src.agent.tools.notebook_tools._run_login_flow",
               return_value={"cookie_path": "/tmp/cookies"}):
        result = _handle_notebook_init()
    # subprocess.run was called with capture_output=True (NOT inheriting stdout)
    assert run.call_args.kwargs.get("capture_output") is True
    assert result["ok"] is True


def test_init_fails_clearly_when_install_fails():
    fake_pw = MagicMock()
    fake_pw.__enter__.return_value.chromium.launch.side_effect = Exception(
        "Executable doesn't exist"
    )
    fake_subproc = MagicMock(returncode=1, stdout="", stderr="boom")
    with patch("src.agent.tools.notebook_tools.sync_playwright", return_value=fake_pw), \
         patch("src.agent.tools.notebook_tools.subprocess.run",
               return_value=fake_subproc):
        result = _handle_notebook_init()
    assert result["ok"] is False
    assert "playwright_install_failed" in result.get("error", "")
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest ai_cli/tests/test_notebook_tools.py -v`
Expected: FAIL.

- [ ] **Step 3: Implement init handler**

Create `src/agent/tools/notebook_tools.py`:

```python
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
        )
        if result.stdout:
            logger.info("playwright install stdout: %s", result.stdout)
        if result.stderr:
            logger.info("playwright install stderr: %s", result.stderr)
        if result.returncode != 0:
            return (
                "playwright_install_failed: exit "
                f"{result.returncode}; manually run: python -m playwright install chromium"
            )
    except Exception as exc:
        return f"playwright_install_failed: {exc}"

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
```

- [ ] **Step 4: Run tests**

Run: `python -m pytest ai_cli/tests/test_notebook_tools.py -v`
Expected: PASS (3 tests). The first test will need `sync_playwright` to be set as a module-level patchable; if needed, refactor by importing into the module namespace.

- [ ] **Step 5: Commit**

```bash
git add src/agent/tools/notebook_tools.py ai_cli/tests/test_notebook_tools.py
git commit -m "feat(notebook_tools): notebook-init handler with chromium auto-install"
```

---

## Task 12: notebook_tools — `_resolve_or_create_notebook` helper (cloud-first state machine)

**Files:**
- Modify: `src/agent/tools/notebook_tools.py`
- Modify: `ai_cli/tests/test_notebook_tools.py`

- [ ] **Step 1: Write the failing tests**

Append to `ai_cli/tests/test_notebook_tools.py`:

```python
from unittest.mock import MagicMock, patch
import pytest

from src.agent.tools.notebook_tools import _resolve_or_create_notebook
from src.services.notebook_client import NotebookRpcError


def _setup(repo=None, client=None, name_resolver=None):
    repo = repo or MagicMock()
    repo.find_by_code.return_value = None
    repo.find_by_theme.return_value = None
    client = client or MagicMock()
    client.create_notebook.return_value = "nb-1"
    return repo, client, (name_resolver or (lambda c: f"name-{c}"))


def test_resolve_existing_code_skips_cloud_creation():
    repo, client, resolver = _setup()
    repo.find_by_code.return_value = MagicMock(notebook_id="nb-existing")
    result = _resolve_or_create_notebook(
        codes=["600519"], notebook_name=None, repo=repo, client=client,
        company_name=resolver, persona_text="x")
    assert result.notebook_id == "nb-existing"
    client.create_notebook.assert_not_called()


def test_resolve_creates_per_stock_then_persists_locally():
    repo, client, resolver = _setup()
    _resolve_or_create_notebook(
        codes=["600519"], notebook_name=None, repo=repo, client=client,
        company_name=resolver, persona_text="x")
    client.create_notebook.assert_called_once_with("name-600519 (600519)")
    client.configure_persona.assert_called_once_with("nb-1", "x")
    repo.create_active.assert_called_once()


def test_resolve_creates_theme_when_notebook_name_given():
    repo, client, resolver = _setup()
    _resolve_or_create_notebook(
        codes=["600519", "000858"], notebook_name="白酒 2026",
        repo=repo, client=client, company_name=resolver, persona_text="x")
    args, kwargs = client.create_notebook.call_args
    assert args[0] == "白酒 2026" or kwargs.get("label") == "白酒 2026"
    assert repo.create_active.call_args.kwargs["label_kind"] == "theme"


def test_compensation_deletes_cloud_notebook_when_persona_fails():
    repo, client, resolver = _setup()
    client.configure_persona.side_effect = NotebookRpcError("persona failed")
    with pytest.raises(NotebookRpcError):
        _resolve_or_create_notebook(
            codes=["600519"], notebook_name=None, repo=repo, client=client,
            company_name=resolver, persona_text="x")
    client.delete_notebook.assert_called_once_with("nb-1")
    repo.create_active.assert_not_called()


def test_compensation_logs_orphan_when_cleanup_fails(caplog):
    repo, client, resolver = _setup()
    client.configure_persona.side_effect = NotebookRpcError("persona failed")
    client.delete_notebook.side_effect = Exception("cleanup also failed")
    with pytest.raises(NotebookRpcError):
        _resolve_or_create_notebook(
            codes=["600519"], notebook_name=None, repo=repo, client=client,
            company_name=resolver, persona_text="x")
    assert any("orphan notebook" in r.message for r in caplog.records)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest ai_cli/tests/test_notebook_tools.py -v -k resolve`
Expected: FAIL with `ImportError`.

- [ ] **Step 3: Implement helper**

Append to `src/agent/tools/notebook_tools.py`:

```python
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
    if compensation also fails, log an orphan warning.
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
```

- [ ] **Step 4: Run tests**

Run: `python -m pytest ai_cli/tests/test_notebook_tools.py -v -k resolve`
Expected: PASS (5 tests).

- [ ] **Step 5: Commit**

```bash
git add src/agent/tools/notebook_tools.py ai_cli/tests/test_notebook_tools.py
git commit -m "feat(notebook_tools): cloud-first resolve_or_create with compensation"
```

---

## Task 13: notebook_tools — `notebook-sync` handler

**Files:**
- Modify: `src/agent/tools/notebook_tools.py`
- Modify: `ai_cli/tests/test_notebook_tools.py`

- [ ] **Step 1: Write the failing tests**

Append to `ai_cli/tests/test_notebook_tools.py`:

```python
from src.services.pdf_downloader import DownloadedPdf, Filing


def _filing(url, title="x", date="2025-04-28"):
    return Filing(date=date, title=title, type="年报", url=url, code="600519")


def _dpdf(content_hash, path="/tmp/x.pdf", size=10):
    from pathlib import Path
    return DownloadedPdf(path=Path(path), content_hash=content_hash, bytes_size=size)


def test_sync_single_code_added_count(tmp_path):
    from src.agent.tools.notebook_tools import _handle_notebook_sync
    repo = MagicMock()
    repo.find_by_code.return_value = MagicMock(notebook_id="nb-1")
    repo.is_source_synced.return_value = False
    client = MagicMock()
    client.add_pdf_source.return_value = "src-1"
    fetcher = MagicMock()
    fetcher.list_filings.return_value = [_filing("http://x/1.pdf")]
    downloader = MagicMock()
    downloader.download.return_value = _dpdf("hash1")

    result = _handle_notebook_sync(
        codes=["600519"], notebook_name=None, years=3, all_=False,
        repo=repo, client=client, fetcher=fetcher, downloader=downloader,
        pdf_root=tmp_path, persona_text="x", company_name=lambda c: "茅台",
    )
    assert result["ok"] is True
    assert result["added"] == 1
    assert result["skipped"] == 0
    assert result["total"] == 1


def test_sync_skips_already_synced_by_content_hash(tmp_path):
    from src.agent.tools.notebook_tools import _handle_notebook_sync
    repo = MagicMock()
    repo.find_by_code.return_value = MagicMock(notebook_id="nb-1")
    repo.is_source_synced.return_value = True   # already synced
    client = MagicMock()
    fetcher = MagicMock()
    fetcher.list_filings.return_value = [_filing("http://x/1.pdf")]
    downloader = MagicMock()
    downloader.download.return_value = _dpdf("hash1")

    result = _handle_notebook_sync(
        codes=["600519"], notebook_name=None, years=3, all_=False,
        repo=repo, client=client, fetcher=fetcher, downloader=downloader,
        pdf_root=tmp_path, persona_text="x", company_name=lambda c: "茅台",
    )
    assert result["added"] == 0
    assert result["skipped"] == 1
    client.add_pdf_source.assert_not_called()


def test_sync_compensates_when_record_source_fails(tmp_path):
    from src.agent.tools.notebook_tools import _handle_notebook_sync
    repo = MagicMock()
    repo.find_by_code.return_value = MagicMock(notebook_id="nb-1")
    repo.is_source_synced.return_value = False
    repo.record_source.side_effect = RuntimeError("disk full")
    client = MagicMock()
    client.add_pdf_source.return_value = "src-1"
    fetcher = MagicMock()
    fetcher.list_filings.return_value = [_filing("http://x/1.pdf")]
    downloader = MagicMock()
    downloader.download.return_value = _dpdf("hash1")

    result = _handle_notebook_sync(
        codes=["600519"], notebook_name=None, years=3, all_=False,
        repo=repo, client=client, fetcher=fetcher, downloader=downloader,
        pdf_root=tmp_path, persona_text="x", company_name=lambda c: "茅台",
    )
    assert result["added"] == 0
    assert len(result["errors"]) == 1
    client.delete_source.assert_called_once_with("nb-1", "src-1")


def test_sync_multi_code_into_theme_notebook(tmp_path):
    from src.agent.tools.notebook_tools import _handle_notebook_sync
    repo = MagicMock()
    repo.find_by_theme.return_value = MagicMock(notebook_id="nb-theme")
    repo.is_source_synced.return_value = False
    client = MagicMock()
    client.add_pdf_source.side_effect = ["s1", "s2"]
    fetcher = MagicMock()
    fetcher.list_filings.side_effect = [
        [_filing("http://x/600519.pdf")],
        [_filing("http://x/000858.pdf")],
    ]
    downloader = MagicMock()
    downloader.download.side_effect = [_dpdf("h1"), _dpdf("h2")]

    result = _handle_notebook_sync(
        codes=["600519", "000858"], notebook_name="白酒 2026",
        years=3, all_=False, repo=repo, client=client,
        fetcher=fetcher, downloader=downloader, pdf_root=tmp_path,
        persona_text="x", company_name=lambda c: "x",
    )
    assert result["added"] == 2
    assert fetcher.list_filings.call_count == 2


def test_sync_returns_auth_expired_immediately():
    from src.agent.tools.notebook_tools import _handle_notebook_sync
    from src.services.notebook_client import NotebookAuthError
    repo = MagicMock()
    repo.find_by_code.return_value = MagicMock(notebook_id="nb-1")
    repo.is_source_synced.return_value = False
    client = MagicMock()
    client.add_pdf_source.side_effect = NotebookAuthError("expired")
    fetcher = MagicMock()
    fetcher.list_filings.return_value = [
        _filing("http://x/a.pdf"), _filing("http://x/b.pdf")
    ]
    downloader = MagicMock()
    downloader.download.return_value = _dpdf("h1")

    result = _handle_notebook_sync(
        codes=["600519"], notebook_name=None, years=3, all_=False,
        repo=repo, client=client, fetcher=fetcher, downloader=downloader,
        pdf_root=__import__("pathlib").Path("/tmp"),
        persona_text="x", company_name=lambda c: "茅台",
    )
    assert result["ok"] is False
    assert result["error"] == "auth_expired"
    # Did NOT iterate to second filing
    assert client.add_pdf_source.call_count == 1
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest ai_cli/tests/test_notebook_tools.py -v -k sync`
Expected: FAIL.

- [ ] **Step 3: Implement handler**

Append to `src/agent/tools/notebook_tools.py`:

```python
from src.services.notebook_client import NotebookAuthError, NotebookRpcError
from src.services.pdf_downloader import PdfDownloadError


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
```

- [ ] **Step 4: Run tests**

Run: `python -m pytest ai_cli/tests/test_notebook_tools.py -v -k sync`
Expected: PASS (5 tests). Iterate fixture data if mocks need adjustment.

- [ ] **Step 5: Commit**

```bash
git add src/agent/tools/notebook_tools.py ai_cli/tests/test_notebook_tools.py
git commit -m "feat(notebook_tools): notebook-sync handler with source compensation"
```

---

## Task 14: notebook_tools — `list`, `delete`, `ask` handlers

**Files:**
- Modify: `src/agent/tools/notebook_tools.py`
- Modify: `ai_cli/tests/test_notebook_tools.py`

- [ ] **Step 1: Write the failing tests**

Append to `ai_cli/tests/test_notebook_tools.py`:

```python
def test_list_handler_returns_serialized_notebooks():
    from src.agent.tools.notebook_tools import _handle_notebook_list
    repo = MagicMock()
    nb1 = MagicMock(notebook_id="nb1", label="贵州茅台 (600519)",
                    label_kind="code", code="600519",
                    last_synced_at=None, created_at=None)
    repo.list_all.return_value = [nb1]
    result = _handle_notebook_list(repo=repo)
    assert result["ok"] is True
    assert result["total"] == 1
    assert result["items"][0]["label"] == "贵州茅台 (600519)"


def test_delete_by_code_calls_cloud_then_local():
    from src.agent.tools.notebook_tools import _handle_notebook_delete
    repo = MagicMock()
    repo.find_by_code.return_value = MagicMock(notebook_id="nb1")
    client = MagicMock()
    result = _handle_notebook_delete(code="600519", notebook_name=None,
                                      repo=repo, client=client)
    client.delete_notebook.assert_called_once_with("nb1")
    repo.delete.assert_called_once_with("nb1")
    assert result["ok"] is True


def test_delete_returns_not_found_when_no_local_row():
    from src.agent.tools.notebook_tools import _handle_notebook_delete
    repo = MagicMock()
    repo.find_by_code.return_value = None
    client = MagicMock()
    result = _handle_notebook_delete(code="600519", notebook_name=None,
                                      repo=repo, client=client)
    assert result["ok"] is False
    assert result["error"] == "not_found"
    client.delete_notebook.assert_not_called()


def test_delete_xor_validation_when_both_given():
    from src.agent.tools.notebook_tools import _handle_notebook_delete
    repo = MagicMock(); client = MagicMock()
    result = _handle_notebook_delete(code="600519",
                                      notebook_name="白酒 2026",
                                      repo=repo, client=client)
    assert result["ok"] is False
    assert result["error"] == "code_and_name_mutually_exclusive"


def test_ask_returns_answer_and_citations():
    from src.agent.tools.notebook_tools import _handle_notebook_ask
    repo = MagicMock()
    repo.find_by_code.return_value = MagicMock(notebook_id="nb1")
    client = MagicMock()
    client.ask.return_value = {"answer": "毛利率 91%",
                                "citations": [{"source_id": "s1"}]}
    result = _handle_notebook_ask(code="600519", notebook_name=None,
                                   question="毛利率怎么样", repo=repo, client=client)
    assert result["ok"] is True
    assert "毛利率" in result["answer"]
    assert len(result["citations"]) == 1


def test_ask_returns_not_found_if_no_notebook():
    from src.agent.tools.notebook_tools import _handle_notebook_ask
    repo = MagicMock()
    repo.find_by_code.return_value = None
    client = MagicMock()
    result = _handle_notebook_ask(code="600519", notebook_name=None,
                                   question="x", repo=repo, client=client)
    assert result["ok"] is False
    assert result["error"] == "not_found"
    client.ask.assert_not_called()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest ai_cli/tests/test_notebook_tools.py -v -k "list or delete or ask"`
Expected: FAIL.

- [ ] **Step 3: Implement handlers**

Append to `src/agent/tools/notebook_tools.py`:

```python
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
        return {"ok": False, "error": "auth_expired", "detail": str(exc)}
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
        return {"ok": False, "error": "auth_expired", "detail": str(exc)}
    except NotebookRpcError as exc:
        return {"ok": False, "error": "ask_failed", "detail": str(exc)}
    return {
        "ok": True,
        "notebook_id": nb.notebook_id,
        "question": question,
        "answer": result.get("answer", ""),
        "citations": result.get("citations", []),
    }
```

- [ ] **Step 4: Run tests**

Run: `python -m pytest ai_cli/tests/test_notebook_tools.py -v`
Expected: PASS (all tests).

- [ ] **Step 5: Commit**

```bash
git add src/agent/tools/notebook_tools.py ai_cli/tests/test_notebook_tools.py
git commit -m "feat(notebook_tools): list / delete / ask handlers"
```

---

## Task 15: CLI subparsers for 5 notebook subcommands

**Files:**
- Modify: `ai_cli/cli.py`
- Create: `ai_cli/tests/test_notebook_cli.py`

- [ ] **Step 1: Write the failing test**

```python
# ai_cli/tests/test_notebook_cli.py
import io
import json
from contextlib import redirect_stdout, redirect_stderr
from unittest.mock import patch
import pytest

from tests.litellm_stub import ensure_litellm_stub
ensure_litellm_stub()

from ai_cli import cli


def _run(argv):
    buf_out, buf_err = io.StringIO(), io.StringIO()
    cli._emit_target = buf_out
    try:
        with redirect_stderr(buf_err):
            try:
                code = cli.run(argv)
            except SystemExit as e:
                code = int(e.code or 0)
    finally:
        cli._emit_target = None
    return code, buf_out.getvalue(), buf_err.getvalue()


def test_notebook_sync_dispatches_to_handler():
    fake = {"ok": True, "notebook_id": "nb1", "added": 0, "skipped": 0,
            "total": 0, "errors": [], "codes": ["600519"]}
    with patch("src.agent.tools.notebook_tools.handle_notebook_sync_cli",
               return_value=fake) as h:
        code, out, _ = _run(["notebook-sync", "--codes", "600519"])
    assert code == 0
    payload = json.loads(out.splitlines()[-1])
    assert payload["command"] == "notebook-sync"
    assert payload["ok"] is True
    h.assert_called_once()


def test_notebook_sync_multi_code_without_name_exits_2():
    code, out, _ = _run(["notebook-sync", "--codes", "600519,000858"])
    assert code == 2
    payload = json.loads(out.splitlines()[-1])
    assert "notebook_name_required" in payload.get("error", "")


def test_notebook_ask_xor_validation():
    code, out, _ = _run(["notebook-ask", "--code", "600519",
                          "--notebook-name", "x", "--q", "y"])
    assert code == 2


def test_notebook_init_dispatches():
    with patch("src.agent.tools.notebook_tools._handle_notebook_init",
               return_value={"ok": True, "message": "logged in"}):
        code, out, _ = _run(["notebook-init"])
    assert code == 0


def test_notebook_list_dispatches():
    with patch("src.agent.tools.notebook_tools.handle_notebook_list_cli",
               return_value={"ok": True, "total": 0, "items": []}):
        code, out, _ = _run(["notebook-list"])
    assert code == 0


def test_notebook_delete_dispatches():
    with patch("src.agent.tools.notebook_tools.handle_notebook_delete_cli",
               return_value={"ok": True, "deleted": True, "notebook_id": "nb1"}):
        code, out, _ = _run(["notebook-delete", "--code", "600519"])
    assert code == 0
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest ai_cli/tests/test_notebook_cli.py -v`
Expected: FAIL — subparsers not yet wired.

- [ ] **Step 3: Add `cmd_notebook_*` and subparsers + thin CLI helpers in handler module**

In `src/agent/tools/notebook_tools.py`, append CLI-friendly wrapper functions that build the dependencies (repo / client / fetcher / downloader) so the CLI doesn't have to:

```python
# === CLI-facing wrappers ===

def _build_session():
    from src.storage import get_session
    return get_session()


def _build_deps():
    from src.repositories.notebook_repository import NotebookRepository
    from src.services.notebook_client import NotebookLMClient
    from src.services.disclosure_fetcher import DisclosureFetcher
    from src.services.pdf_downloader import PdfDownloader
    repo = NotebookRepository(_build_session())
    client = NotebookLMClient()
    return {
        "repo": repo,
        "client": client,
        "fetcher": DisclosureFetcher(),
        "downloader": PdfDownloader(),
    }


def _load_persona_text() -> str:
    from pathlib import Path
    p = Path(__file__).resolve().parents[3] / "ai_cli" / "skills" / \
        "notebook-research" / "references" / "persona_prompt.md"
    return p.read_text(encoding="utf-8") if p.exists() else ""


def _company_name(code: str) -> str:
    try:
        from src.data.stock_names import lookup_name  # type: ignore
        return lookup_name(code) or code
    except Exception:
        return code


def handle_notebook_sync_cli(*, codes, notebook_name, years, all_):
    deps = _build_deps()
    return _handle_notebook_sync(
        codes=codes, notebook_name=notebook_name, years=years, all_=all_,
        pdf_root=Path("data/pdfs"),
        persona_text=_load_persona_text(),
        company_name=_company_name,
        **deps,
    )


def handle_notebook_list_cli():
    deps = _build_deps()
    return _handle_notebook_list(repo=deps["repo"])


def handle_notebook_delete_cli(*, code, notebook_name):
    deps = _build_deps()
    return _handle_notebook_delete(code=code, notebook_name=notebook_name,
                                    repo=deps["repo"], client=deps["client"])


def handle_notebook_ask_cli(*, code, notebook_name, question):
    deps = _build_deps()
    return _handle_notebook_ask(code=code, notebook_name=notebook_name,
                                 question=question,
                                 repo=deps["repo"], client=deps["client"])
```

In `ai_cli/cli.py`, near the other `cmd_*` functions, add:

```python
# --------------------------------------------------------------------------
# notebook-research
# --------------------------------------------------------------------------


def _cmd_notebook_init(args: argparse.Namespace) -> int:
    try:
        from src.agent.tools.notebook_tools import _handle_notebook_init
    except ImportError as exc:
        _emit({"ok": False, "command": "notebook-init", "as_of": _now_iso(),
               "errors": [{"code": "DEPENDENCY_MISSING",
                           "message": f"{type(exc).__name__}: {exc}"}]})
        return 3
    result = _safe_call(_handle_notebook_init)
    _emit({"ok": bool(result.get("ok")), "command": "notebook-init",
           "as_of": _now_iso(), "result": result})
    return 0 if result.get("ok") else 1


def _cmd_notebook_sync(args: argparse.Namespace) -> int:
    try:
        from src.agent.tools.notebook_tools import handle_notebook_sync_cli
    except ImportError as exc:
        _emit({"ok": False, "command": "notebook-sync", "as_of": _now_iso(),
               "errors": [{"code": "DEPENDENCY_MISSING",
                           "message": f"{type(exc).__name__}: {exc}"}]})
        return 3

    codes = [c.strip() for c in args.codes.split(",") if c.strip()]
    if len(codes) > 1 and not args.notebook_name:
        _emit({"ok": False, "command": "notebook-sync", "as_of": _now_iso(),
               "error": "notebook_name_required",
               "message": "--notebook-name required when syncing >1 code"})
        return 2

    result = _safe_call(handle_notebook_sync_cli,
                        codes=codes, notebook_name=args.notebook_name,
                        years=args.years, all_=args.all)
    _emit({"ok": bool(result.get("ok")), "command": "notebook-sync",
           "as_of": _now_iso(), **{k: v for k, v in result.items() if k != "ok"}})
    return 0 if result.get("ok") else 1


def _cmd_notebook_list(args: argparse.Namespace) -> int:
    try:
        from src.agent.tools.notebook_tools import handle_notebook_list_cli
    except ImportError as exc:
        _emit({"ok": False, "command": "notebook-list", "as_of": _now_iso(),
               "errors": [{"code": "DEPENDENCY_MISSING",
                           "message": f"{type(exc).__name__}: {exc}"}]})
        return 3
    result = _safe_call(handle_notebook_list_cli)
    _emit({"ok": bool(result.get("ok")), "command": "notebook-list",
           "as_of": _now_iso(), **{k: v for k, v in result.items() if k != "ok"}})
    return 0 if result.get("ok") else 1


def _cmd_notebook_ask(args: argparse.Namespace) -> int:
    if (args.code and args.notebook_name) or (not args.code and not args.notebook_name):
        _emit({"ok": False, "command": "notebook-ask", "as_of": _now_iso(),
               "error": "code_and_name_mutually_exclusive" if args.code and args.notebook_name
                       else "code_or_name_required"})
        return 2
    try:
        from src.agent.tools.notebook_tools import handle_notebook_ask_cli
    except ImportError as exc:
        _emit({"ok": False, "command": "notebook-ask", "as_of": _now_iso(),
               "errors": [{"code": "DEPENDENCY_MISSING",
                           "message": f"{type(exc).__name__}: {exc}"}]})
        return 3
    result = _safe_call(handle_notebook_ask_cli,
                        code=args.code, notebook_name=args.notebook_name, question=args.q)
    _emit({"ok": bool(result.get("ok")), "command": "notebook-ask",
           "as_of": _now_iso(), **{k: v for k, v in result.items() if k != "ok"}})
    return 0 if result.get("ok") else 1


def _cmd_notebook_delete(args: argparse.Namespace) -> int:
    if (args.code and args.notebook_name) or (not args.code and not args.notebook_name):
        _emit({"ok": False, "command": "notebook-delete", "as_of": _now_iso(),
               "error": "code_and_name_mutually_exclusive" if args.code and args.notebook_name
                       else "code_or_name_required"})
        return 2
    try:
        from src.agent.tools.notebook_tools import handle_notebook_delete_cli
    except ImportError as exc:
        _emit({"ok": False, "command": "notebook-delete", "as_of": _now_iso(),
               "errors": [{"code": "DEPENDENCY_MISSING",
                           "message": f"{type(exc).__name__}: {exc}"}]})
        return 3
    result = _safe_call(handle_notebook_delete_cli,
                        code=args.code, notebook_name=args.notebook_name)
    _emit({"ok": bool(result.get("ok")), "command": "notebook-delete",
           "as_of": _now_iso(), **{k: v for k, v in result.items() if k != "ok"}})
    return 0 if result.get("ok") else 1
```

In `_build_parser` of `ai_cli/cli.py`, after the existing subparsers, register:

```python
    p_init = sub.add_parser("notebook-init", help="首次浏览器登录 NotebookLM")
    p_init.set_defaults(func=_cmd_notebook_init)

    p_nbsync = sub.add_parser("notebook-sync",
        help="把 A 股财报 PDF 同步到 NotebookLM（每股一本 / 主题本）")
    p_nbsync.add_argument("--codes", required=True,
        help="A 股代码，逗号分隔；多个 code 时必须给 --notebook-name")
    p_nbsync.add_argument("--years", type=int, default=3,
        help="回溯年数（默认 3）")
    p_nbsync.add_argument("--all", action="store_true",
        help="不仅推主财报，也推所有公告（噪声大，谨慎）")
    p_nbsync.add_argument("--notebook-name", dest="notebook_name", default=None,
        help="主题 notebook 名（多 code 必填）")
    p_nbsync.set_defaults(func=_cmd_notebook_sync)

    p_nblist = sub.add_parser("notebook-list",
        help="列出本地维护的所有 notebook")
    p_nblist.set_defaults(func=_cmd_notebook_list)

    p_nbask = sub.add_parser("notebook-ask",
        help="向 notebook 提问（带引用）；--code 与 --notebook-name 二选一")
    p_nbask.add_argument("--code", default=None)
    p_nbask.add_argument("--notebook-name", dest="notebook_name", default=None)
    p_nbask.add_argument("--q", required=True, help="问题")
    p_nbask.set_defaults(func=_cmd_notebook_ask)

    p_nbdel = sub.add_parser("notebook-delete",
        help="删除 notebook（云端 + 本地）；--code 与 --notebook-name 二选一")
    p_nbdel.add_argument("--code", default=None)
    p_nbdel.add_argument("--notebook-name", dest="notebook_name", default=None)
    p_nbdel.set_defaults(func=_cmd_notebook_delete)
```

- [ ] **Step 4: Run tests**

Run: `python -m pytest ai_cli/tests/test_notebook_cli.py -v`
Expected: PASS (6 tests).

- [ ] **Step 5: Commit**

```bash
git add ai_cli/cli.py src/agent/tools/notebook_tools.py ai_cli/tests/test_notebook_cli.py
git commit -m "feat(cli): wire 5 notebook-research subcommands with stdout-clean dispatch"
```

---

## Task 16: requirements.txt + README + .gitignore

**Files:**
- Modify: `requirements.txt`
- Modify: `README.md`
- Modify: `.gitignore`

- [ ] **Step 1: Add deps**

Append to `requirements.txt`:

```
notebooklm-py>=0.3.4
playwright>=1.40
```

- [ ] **Step 2: Add README row**

In the skills table at the top of `README.md`, add:

```markdown
| `notebook-research` | "深度研究 600519" / "把茅台五粮液都放进白酒 notebook" | `python -m ai_cli notebook-sync --codes ...` |
```

In the "Direct CLI usage" section, add:

```bash
# NotebookLM 深度研究（首次需 notebook-init 浏览器登录；约 200 MB chromium 二进制由 init 自动安装）
python -m ai_cli notebook-init
python -m ai_cli notebook-sync --codes 600519
python -m ai_cli notebook-sync --codes 002594,300750 --notebook-name "新能源车 2026"
python -m ai_cli notebook-list
python -m ai_cli notebook-ask --code 600519 --q "近 3 年关联交易变化"
python -m ai_cli notebook-delete --code 600519
```

- [ ] **Step 3: gitignore**

Append to `.gitignore`:

```
data/pdfs/
```

- [ ] **Step 4: Quick smoke**

Run: `python -m pytest ai_cli/tests -v`
Expected: ALL PASS (or whatever the existing baseline + new tests is).

- [ ] **Step 5: Commit**

```bash
git add requirements.txt README.md .gitignore
git commit -m "chore: add notebook-research deps and docs entries"
```

---

## Task 17: Skill validator + plugin manifests

**Files:**
- Modify: `.claude-plugin/plugin.json` (and other host manifests if they enumerate skills)
- Verify: `python ai_cli/skills/_validate.py`

- [ ] **Step 1: Run the skill validator**

Run: `python ai_cli/skills/_validate.py`
Expected: PASS — the new `notebook-research/SKILL.md` matches the frontmatter rules.

If it fails, adjust SKILL.md frontmatter (most likely the `description` field length).

- [ ] **Step 2: Inspect plugin manifests**

Run: `ls .claude-plugin .codex-plugin .cursor-plugin 2>/dev/null; cat gemini-extension.json`
Look for any explicit list of skill names. If a manifest enumerates skills, add `notebook-research`.

- [ ] **Step 3: Optional — test plugin variant build**

If the project has a `tools/build_plugin_variants.py`, run it dry to confirm the new skill is discoverable:

```bash
python tools/build_plugin_variants.py --out /tmp/variants-check
ls /tmp/variants-check/finance-data/ai_cli/skills/notebook-research 2>/dev/null
```

- [ ] **Step 4: Commit any manifest changes**

```bash
git add .claude-plugin .codex-plugin .cursor-plugin gemini-extension.json
git commit -m "chore: register notebook-research in plugin manifests"
```

(If no manifest changes were needed, skip this commit.)

---

## Task 18: Manual smoke (real account)

This task requires a real Google account; not run in CI.

- [ ] **Step 1: Install deps**

```bash
pip install -r requirements.txt
```

- [ ] **Step 2: Verify `notebooklm-py` API names match the wrapper**

Open the installed library: `python -c "import notebooklm; help(notebooklm.Client)"`.

Confirm:
- `notebooks.create(title=...)`, `.list()`, `.delete(id)`, `.configure(notebook=..., persona=...)` (or rename in wrapper)
- `sources.add(notebook=..., file=...)`, `sources.delete(notebook=..., source=...)`
- `chat.ask(notebook=..., question=...)` returning object with `.answer` and `.citations`
- An interactive login entrypoint (e.g. `notebooklm.login_interactive()` — adjust `_run_login_flow` if different)

If real signatures differ, update `src/services/notebook_client.py` AND the corresponding tests in one commit.

- [ ] **Step 3: Run the manual smoke checklist**

Follow `ai_cli/skills/notebook-research/references/manual_smoke_test.md` end-to-end. Record any deviations (e.g. NotebookLM rejected a PDF, source upload was async, etc.).

- [ ] **Step 4: Commit any wrapper signature fixes uncovered**

```bash
git add src/services/notebook_client.py ai_cli/tests/test_notebook_client.py
git commit -m "fix(notebook_client): align with notebooklm-py 0.3.4 actual API"
```

---

## Done criteria

- [ ] All unit tests pass: `python -m pytest ai_cli/tests -v`
- [ ] Skill validator passes: `python ai_cli/skills/_validate.py`
- [ ] Manual smoke test from Task 18 successful
- [ ] No `print()` calls in handler / service / repo paths (only `logger.*` and the CLI's `_emit` / `_log_stderr`)
- [ ] `git status` clean

---

## Out-of-scope reminders (do NOT implement)

- ❌ cninfo direct API fallback — leave the hook in `disclosure_fetcher.py` returning `None`
- ❌ Cron / auto-scheduling
- ❌ NotebookLM audio briefing / mind-map generation
- ❌ HK / US support
- ❌ `PRAGMA foreign_keys=ON` — DO NOT enable, breaks other tables not under our control
