@echo off
rem Starts Sentinel. Updates first (git pull + uv sync) unless --no-update is given.
rem Updating happens here, before Python starts, so sentinel.exe is never in use.
rem The result goes to Sentinel in SENTINEL_UPDATE, so it is written in sentinel.log.
setlocal
set "SENTINEL_UPDATE=skipped (--no-update)"
set "REPO=%~dp0.."
set "UPDATE=1"
for %%a in (%*) do if /i "%%~a"=="--no-update" set "UPDATE="
if defined UPDATE call :update
uv run --project "%REPO%" --no-sync sentinel %*
exit /b %errorlevel%

:update
pushd "%REPO%"
echo [sentinel] Checking for updates...
git diff --quiet HEAD >nul 2>nul
if errorlevel 1 (
  echo [sentinel] You have local changes, so the update was skipped.
  set "SENTINEL_UPDATE=skipped (local changes)"
  goto :sync
)
set "BEFORE="
for /f %%h in ('git rev-parse --short HEAD 2^>nul') do set "BEFORE=%%h"
git pull --ff-only -q >nul 2>nul
if errorlevel 1 (
  echo [sentinel] Could not get updates from GitHub. Using the current version.
  set "SENTINEL_UPDATE=failed (could not reach GitHub)"
  goto :sync
)
set "AFTER="
for /f %%h in ('git rev-parse --short HEAD 2^>nul') do set "AFTER=%%h"
if "%BEFORE%"=="%AFTER%" (set "SENTINEL_UPDATE=up to date") else (set "SENTINEL_UPDATE=updated %BEFORE% to %AFTER%")
:sync
uv sync -q >nul 2>nul || (
  echo [sentinel] Could not install updates. Close other Sentinel windows, then try again. Using the current version.
  set "SENTINEL_UPDATE=%SENTINEL_UPDATE%; install failed"
)
popd
exit /b 0
