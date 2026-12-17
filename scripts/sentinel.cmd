@echo off
rem Starts Sentinel. Updates first (git pull + uv sync) unless --no-update is given.
rem Updating happens here, before Python starts, so sentinel.exe is never in use.
setlocal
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
) else (
  git pull --ff-only -q >nul 2>nul || echo [sentinel] Could not get updates from GitHub. Using the current version.
)
uv sync -q >nul 2>nul || echo [sentinel] Could not install updates. Close other Sentinel windows, then try again. Using the current version.
popd
exit /b 0
