@echo off
rem Starts the BuildMetric web app and opens it in the browser (http://localhost:8765).
rem Projects are kept in the "data" folder next to this file. Close this window to stop.
cd /d "%~dp0"
where uv >nul 2>nul
if errorlevel 1 (
  echo uv is not installed. Install it from https://docs.astral.sh/uv/ and run this again.
  pause
  exit /b 1
)
uv run buildmetric serve --data data
pause
