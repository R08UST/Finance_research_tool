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
