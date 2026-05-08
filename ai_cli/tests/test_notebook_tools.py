from unittest.mock import patch, MagicMock
import io
import logging
import sys

import pytest

from src.agent.tools.notebook_tools import (
    _handle_notebook_init,
    _resolve_or_create_notebook,
)
from src.services.notebook_client import NotebookRpcError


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


def test_init_returns_clear_error_when_install_times_out():
    import subprocess as _sp
    fake_pw = MagicMock()
    fake_pw.__enter__.return_value.chromium.launch.side_effect = Exception(
        "Executable doesn't exist"
    )
    with patch("src.agent.tools.notebook_tools.sync_playwright", return_value=fake_pw), \
         patch("src.agent.tools.notebook_tools.subprocess.run",
               side_effect=_sp.TimeoutExpired(cmd="...", timeout=600)):
        result = _handle_notebook_init()
    assert result["ok"] is False
    assert "playwright_install_timeout" in result.get("error", "")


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
    with caplog.at_level(logging.ERROR, logger="src.agent.tools.notebook_tools"):
        with pytest.raises(NotebookRpcError):
            _resolve_or_create_notebook(
                codes=["600519"], notebook_name=None, repo=repo, client=client,
                company_name=resolver, persona_text="x")
    assert any("orphan notebook" in r.message for r in caplog.records)
