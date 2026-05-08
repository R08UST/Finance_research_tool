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
