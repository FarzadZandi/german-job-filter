@echo off
setlocal
title German Job Filter
cd /d "%~dp0"
set "HOME_DIR=%LOCALAPPDATA%\GermanJobFilter"
set "PY=%HOME_DIR%\venv\Scripts\python.exe"
call :store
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
call :store
if not exist "%PY%" (
  echo The job filter's Python was made, but Windows put it where it cannot be found.
  goto failed
)

:install
rem Install again when the program changed or this folder is a new copy of it.
fc /b pyproject.toml "%HOME_DIR%\installed.toml" >nul 2>nul
if errorlevel 1 goto reinstall
set "FROM="
if exist "%HOME_DIR%\installed_from.txt" set /p FROM=<"%HOME_DIR%\installed_from.txt"
if /i "%FROM%"=="%CD%" goto start
:reinstall
"%PY%" -m pip install --quiet --disable-pip-version-check -e .
if errorlevel 1 goto failed
copy /y pyproject.toml "%HOME_DIR%\installed.toml" >nul
>"%HOME_DIR%\installed_from.txt" echo %CD%

:start
rem A shortcut with the app's logo in this folder; it can be pinned to the taskbar or the Start menu.
if not exist "%CD%\German Job Filter.lnk" (
  if not exist cache mkdir cache
  "%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -Command "$s=(New-Object -ComObject WScript.Shell).CreateShortcut('%CD%\German Job Filter.lnk');$s.TargetPath='%CD%\Start (Windows).bat';$s.WorkingDirectory='%CD%';$s.IconLocation='%CD%\jobfilter\data\logo.ico';$s.WindowStyle=7;$s.Save()" >nul 2>"cache\shortcut_error.txt"
)
"%PY%" -m jobfilter setup
if errorlevel 1 pause
exit /b 0

:store
rem Python from the Microsoft Store keeps what it writes in AppData\Local in its own hidden folder.
if exist "%PY%" exit /b 0
for /d %%D in ("%LOCALAPPDATA%\Packages\PythonSoftwareFoundation.Python.*") do (
  if exist "%%D\LocalCache\Local\GermanJobFilter\venv\Scripts\python.exe" (
    set "HOME_DIR=%%D\LocalCache\Local\GermanJobFilter"
    set "PY=%%D\LocalCache\Local\GermanJobFilter\venv\Scripts\python.exe"
  )
)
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
