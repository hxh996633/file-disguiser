@echo off
rem ============================================================
rem  File Disguiser - source launcher (needs Python 3 + tkinter)
rem  Prefer the standard system Python (it bundles tkinter).
rem ============================================================
cd /d "%~dp0"

set "PYW=%LOCALAPPDATA%\Programs\Python\Python313\pythonw.exe"
if not exist "%PYW%" set "PYW=%ProgramFiles%\Python313\pythonw.exe"
if not exist "%PYW%" set "PYW=pythonw"

start "" "%PYW%" "disguise_app.py"

if not exist "dist\*.exe" goto noexe
goto :eof

:noexe
echo.
echo NOTE: if nothing shows up, run the packaged build in the dist folder
echo       or install Python 3 from python.org (make sure "tcl/tk" is checked).
echo.
pause
