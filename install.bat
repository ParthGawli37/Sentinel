@echo off
rem One-time setup: makes the `sentinel` command work in any new terminal.
setlocal
set "REPO=%~dp0"
if "%REPO:~-1%"=="\" set "REPO=%REPO:~0,-1%"
where uv >nul 2>nul
if errorlevel 1 (
  echo uv is not installed. Install it with:  winget install astral-sh.uv
  echo Then open a new terminal and run install.bat again.
  exit /b 1
)
set "BIN=%LOCALAPPDATA%\Microsoft\WindowsApps"
if not exist "%BIN%" mkdir "%BIN%"
> "%BIN%\sentinel.cmd" echo @echo off
>> "%BIN%\sentinel.cmd" echo call "%REPO%\scripts\sentinel.cmd" %%*
pushd "%REPO%"
uv sync -q
popd
echo.
echo Done. Open a NEW terminal and type:  sentinel
