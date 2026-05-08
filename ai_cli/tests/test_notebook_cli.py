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
