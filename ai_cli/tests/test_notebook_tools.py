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
