@echo off
setlocal
title German Job Filter
cd /d "%~dp0"
set "HOME_DIR=%LOCALAPPDATA%\GermanJobFilter"
set "PY=%HOME_DIR%\venv\Scripts\python.exe"
if exist "%PY%" goto install

set "BOOT="
for %%V in (3.13 3.12 3.11 3) do if not defined BOOT call :try py -%%V
for %%N in (python python3) do if not defined BOOT call :try %%N
if not defined BOOT (
  echo Python 3.11 or newer was not found.
  echo Install it from https://www.python.org/downloads/windows/ and tick "Add python.exe to PATH".
  echo Then double-click this file again.
  pause
  exit /b 1
)
echo Preparing the job filter. This happens once and takes a minute or two...
%BOOT% -m venv "%HOME_DIR%\venv"
if errorlevel 1 goto failed

:install
rem Install again only when the program changed.
fc /b pyproject.toml "%HOME_DIR%\installed.toml" >nul 2>nul
if not errorlevel 1 goto start
"%PY%" -m pip install --quiet --disable-pip-version-check -e .
if errorlevel 1 goto failed
copy /y pyproject.toml "%HOME_DIR%\installed.toml" >nul

:start
"%PY%" -m jobfilter setup
if errorlevel 1 pause
exit /b 0

:try
%* -c "import sys; raise SystemExit(sys.version_info < (3, 11))" >nul 2>nul
if not errorlevel 1 set "BOOT=%*"
exit /b 0

:failed
echo.
echo The installation did not work. The lines above show why.
pause
exit /b 1
