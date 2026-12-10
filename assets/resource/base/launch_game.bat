@echo off
rem MFAAvalonia runs pretask exec relative to resource\base (also its working dir) and does not search PATH.
rem Go back to the install root (where interface.json is) and start the launcher script.
cd /d "%~dp0..\.."
call "%~dp0..\..\agent\find_python.bat"
if not defined PY (
    echo [launch_game] Python 3 not found. Install Python 3.10+ and run: pip install maafw
    exit /b 9009
)
%PY% agent\launch_game.py %*
exit /b %errorlevel%
