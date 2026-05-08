# -*- coding: utf-8 -*-
"""CLI dispatch tests for the 5 notebook-research subcommands.

These tests mock the ``handle_notebook_*_cli`` wrappers so the dispatch path
(argparse -> _cmd_notebook_* -> _emit) is exercised without touching the
DB / browser / NotebookLM. They cover:

- successful dispatch returns exit 0 and a single JSON line on stdout
- multi-code without --notebook-name exits 2 (argparse-level validation)
- --code XOR --notebook-name validation for ask / delete subcommands
"""

import io
import json
from contextlib import redirect_stdout, redirect_stderr
from unittest.mock import patch

from tests.litellm_stub import ensure_litellm_stub

ensure_litellm_stub()

from ai_cli import cli  # noqa: E402


def _run(argv):
    """Run the CLI and capture stdout / stderr.

    Mirrors the pattern in test_cli_contract.py — ``cli.run()`` snapshots
    ``sys.stdout`` into ``_emit_target`` at entry, so ``redirect_stdout``
    is the right hook (assigning to ``cli._emit_target`` before the call
    is overwritten inside ``run()``).
    """
    buf_out, buf_err = io.StringIO(), io.StringIO()
    with redirect_stdout(buf_out), redirect_stderr(buf_err):
        try:
            code = cli.run(argv)
        except SystemExit as e:
            code = int(e.code or 0)
    return code, buf_out.getvalue(), buf_err.getvalue()


def test_notebook_sync_dispatches_to_handler():
    fake = {
        "ok": True,
        "notebook_id": "nb1",
        "added": 0,
        "skipped": 0,
        "total": 0,
        "errors": [],
        "codes": ["600519"],
    }
    with patch(
        "src.agent.tools.notebook_tools.handle_notebook_sync_cli",
        return_value=fake,
    ) as h:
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
    code, out, _ = _run(
        ["notebook-ask", "--code", "600519", "--notebook-name", "x", "--q", "y"]
    )
    assert code == 2


def test_notebook_init_dispatches():
    with patch(
        "src.agent.tools.notebook_tools._handle_notebook_init",
        return_value={"ok": True, "message": "logged in"},
    ):
        code, out, _ = _run(["notebook-init"])
    assert code == 0


def test_notebook_list_dispatches():
    with patch(
        "src.agent.tools.notebook_tools.handle_notebook_list_cli",
        return_value={"ok": True, "total": 0, "items": []},
    ):
        code, out, _ = _run(["notebook-list"])
    assert code == 0


def test_notebook_delete_dispatches():
    with patch(
        "src.agent.tools.notebook_tools.handle_notebook_delete_cli",
        return_value={"ok": True, "deleted": True, "notebook_id": "nb1"},
    ):
        code, out, _ = _run(["notebook-delete", "--code", "600519"])
    assert code == 0


def test_notebook_sync_cli_actually_persists_local_row(tmp_path, monkeypatch):
    """Regression test for the CRITICAL bug found in final review.

    ``handle_notebook_sync_cli`` previously built a ``NotebookRepository``
    on a fresh session and never committed. ``notebook-sync`` would create
    the cloud notebook + upload PDFs successfully and return ``ok=true``,
    but the local SQLite row never persisted. The next sync would find
    nothing locally and create a duplicate cloud notebook (orphan).

    This test exercises the REAL session/repo path (mocking only the
    cloud + IO layers) and verifies the row exists when queried via a
    SECOND fresh session.
    """
    from unittest.mock import MagicMock, patch as _patch
    from pathlib import Path as _Path

    # 1. Point DatabaseManager (and Config) at a temp SQLite file.
    db_file = tmp_path / "test.db"
    monkeypatch.setenv("DATABASE_PATH", str(db_file))

    from src import storage as _storage
    from src import config as _config
    _config.Config.reset_instance()
    _storage.DatabaseManager.reset_instance()

    # Re-instantiate against the temp DB. __init__ already calls
    # Base.metadata.create_all on the engine, so all ORM tables exist.
    _storage.DatabaseManager.get_instance()
    try:
        # 2. Mock cloud + IO layers but exercise the REAL session/repo path.
        from src.services.pdf_downloader import DownloadedPdf, Filing

        fake_client = MagicMock()
        fake_client.create_notebook.return_value = "nb-real-1"
        fake_client.configure_persona.return_value = None
        fake_client.add_pdf_source.return_value = "src-1"

        fake_fetcher = MagicMock()
        fake_fetcher.list_filings.return_value = [
            Filing(
                date="2025-04-28", title="2024 年度报告", type="年报",
                url="http://x/1.pdf", code="600519",
            )
        ]

        fake_downloader = MagicMock()
        fake_downloader.download.return_value = DownloadedPdf(
            path=_Path("/tmp/x.pdf"),
            content_hash="hash1" + "0" * 59,
            bytes_size=1,
        )

        # NotebookLMClient / DisclosureFetcher / PdfDownloader are imported
        # lazily inside _build_deps_for_session, so patch them at their
        # source module rather than at notebook_tools.
        with _patch(
            "src.services.notebook_client.NotebookLMClient",
            return_value=fake_client,
        ), _patch(
            "src.services.disclosure_fetcher.DisclosureFetcher",
            return_value=fake_fetcher,
        ), _patch(
            "src.services.pdf_downloader.PdfDownloader",
            return_value=fake_downloader,
        ):
            from src.agent.tools.notebook_tools import handle_notebook_sync_cli
            result = handle_notebook_sync_cli(
                codes=["600519"], notebook_name=None, years=1, all_=False,
            )

        assert result["ok"] is True, f"sync failed: {result!r}"
        assert result["notebook_id"] == "nb-real-1"

        # 3. CRITICAL: verify the row actually persists across a fresh session.
        # This is the assertion that would have FAILED against the broken code.
        from src.repositories.notebook_repository import NotebookRepository
        fresh_session = _storage.DatabaseManager.get_instance().get_session()
        try:
            repo2 = NotebookRepository(fresh_session)
            nb = repo2.find_by_code("600519")
            assert nb is not None, (
                "BUG: notebook row was not committed; next CLI run will "
                "create a duplicate cloud notebook"
            )
            assert nb.notebook_id == "nb-real-1"
            assert nb.label_kind == "code"
            # The source row should also be persisted.
            from src.storage import NotebookSource
            srcs = fresh_session.query(NotebookSource).filter(
                NotebookSource.notebook_id == "nb-real-1"
            ).all()
            assert len(srcs) == 1, f"expected 1 source row, got {len(srcs)}"
        finally:
            fresh_session.close()
    finally:
        # Reset singletons so other tests pick up their default config.
        _storage.DatabaseManager.reset_instance()
        _config.Config.reset_instance()
