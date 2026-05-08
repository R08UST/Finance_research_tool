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
    from src.storage import NotebookSource
    assert repo.session.query(NotebookSource).count() == 3

    repo.delete("nb1")
    # delete() commits its own transaction
    assert repo.find_by_id("nb1") is None
    assert repo.session.query(NotebookSource).count() == 0


def test_delete_unknown_id_is_noop(repo):
    # No row exists; should not raise.
    repo.delete("nope")


def test_delete_does_not_commit_unrelated_pending_writes(repo):
    """delete() must not silently commit other pending session writes.

    Regression guard for the inline-commit footgun discovered in Task 4 review.
    Before the fix, delete() ended with self.session.commit(), which would
    persist any pending writes the caller had queued in the same session.
    After the fix, delete() uses begin_nested() (SAVEPOINT) when an outer
    transaction is already in progress, so the caller retains full control
    of commit/rollback.
    """
    # Seed: one notebook, then commit so the next operations create a fresh
    # autobegun outer transaction.
    repo.create_active(notebook_id="nb1", label="x", label_kind="code", code="600519")
    repo.session.commit()

    # Pending uncommitted write the caller cares about (some other row).
    repo.create_active(notebook_id="nb2", label="y", label_kind="code", code="000858")
    # Do NOT commit. Now invoke delete on the unrelated row.
    repo.delete("nb1")

    # Roll back the caller's outer transaction. nb2 must NOT have been committed
    # by delete()'s internal flow. Standard SAVEPOINT semantics also mean nb1's
    # deletion (which happened inside the outer tx via a released SAVEPOINT) is
    # undone by the outer rollback -- the caller fully owns the outer tx.
    repo.session.rollback()

    # The contract: delete() did not silently commit the caller's pending write.
    assert repo.find_by_id("nb2") is None  # nb2 was rolled back (delete didn't commit it)
    # And the outer rollback also undid nb1's deletion (caller owns outer tx).
    assert repo.find_by_id("nb1") is not None  # nb1 came back via outer rollback
