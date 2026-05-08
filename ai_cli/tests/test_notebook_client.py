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
