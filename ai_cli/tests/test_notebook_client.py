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
