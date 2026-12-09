@echo off
setlocal
rem Starts the BuildMetric web app and opens it in the browser (http://localhost:8765).
rem Projects stay in "data" next to this file (override with BUILDMETRIC_DATA). Close this window to stop.
cd /d "%~dp0"

set "DATA_DIR=%BUILDMETRIC_DATA%"
if "%DATA_DIR%"=="" set "DATA_DIR=%~dp0data"
if not exist "%DATA_DIR%" mkdir "%DATA_DIR%"

set "RUNNER="
if exist "%~dp0.venv\Scripts\buildmetric.exe" (
  set "RUNNER=%~dp0.venv\Scripts\buildmetric.exe"
) else (
  where uv >nul 2>nul
  if errorlevel 1 (
    echo BuildMetric could not find .venv\Scripts\buildmetric.exe or "uv".
    echo Install uv from https://docs.astral.sh/uv/ and run "uv sync", then run this again.
    pause
    exit /b 1
  )
  set "RUNNER=uv run buildmetric"
)

if /I "%~1"=="doctor" (
  %RUNNER% doctor --data "%DATA_DIR%"
  set "EC=%ERRORLEVEL%"
  pause
  exit /b %EC%
)

%RUNNER% serve --data "%DATA_DIR%" %*
set "EC=%ERRORLEVEL%"
if not "%EC%"=="0" (
  echo.
  echo BuildMetric exited with code %EC%. Run "BuildMetric.bat doctor" for diagnostics.
)
pause
exit /b %EC%
