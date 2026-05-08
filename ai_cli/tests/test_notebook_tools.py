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
    # Lock the contract: auth-abort payload exposes partial counters so the
    # user can see how far we got before having to re-auth.
    assert result.get("added") == 0
    assert result.get("skipped") == 0
    assert "errors" in result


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
