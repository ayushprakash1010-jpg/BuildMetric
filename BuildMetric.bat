@echo off
setlocal
rem Starts the BuildMetric web app and opens it in the browser (http://localhost:8765).
rem Projects stay in "data" next to this file (override with BUILDMETRIC_DATA). Close this window to stop.
rem "BuildMetric.bat doctor" checks the setup instead of starting the app.
rem With uv installed, "uv run" first brings the environment up to date (after a git pull, say);
rem without uv, the .venv made by an earlier "uv sync" is used as it is.
rem No ( ) blocks below: a path expanded inside one breaks on a folder such as "Program Files (x86)",
rem and %%ERRORLEVEL%% inside one is read before the command runs. Labels and goto instead.
cd /d "%~dp0"

set "DATA_DIR=%BUILDMETRIC_DATA%"
if not defined DATA_DIR set "DATA_DIR=%~dp0data"
if not exist "%DATA_DIR%\" mkdir "%DATA_DIR%"

where uv >nul 2>nul
if not errorlevel 1 goto use_uv
if exist "%~dp0.venv\Scripts\buildmetric.exe" goto use_venv
echo BuildMetric could not find "uv" or .venv\Scripts\buildmetric.exe.
echo Install uv from https://docs.astral.sh/uv/ and run "uv sync", then run this again.
set "EC=1"
goto end

:use_uv
set RUNNER=uv run buildmetric
goto run

:use_venv
echo uv was not found: running .venv as it is. Run "uv sync" after updating BuildMetric.
set RUNNER="%~dp0.venv\Scripts\buildmetric.exe"
goto run

:run
if /I "%~1"=="doctor" goto doctor
call %RUNNER% serve --data "%DATA_DIR%" %*
set "EC=%ERRORLEVEL%"
if "%EC%"=="0" goto end
echo.
echo BuildMetric exited with code %EC%. Run "BuildMetric.bat doctor" for diagnostics.
goto end

:doctor
call %RUNNER% doctor --data "%DATA_DIR%"
set "EC=%ERRORLEVEL%"

:end
pause
exit /b %EC%
