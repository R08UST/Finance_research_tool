@echo off
setlocal
set "REPO_ROOT=%~dp0.."
for %%I in ("%REPO_ROOT%") do set "REPO_ROOT=%%~fI"
wsl.exe --cd "%REPO_ROOT%" -e .venv/bin/python -m ai_cli %*
exit /b %ERRORLEVEL%
