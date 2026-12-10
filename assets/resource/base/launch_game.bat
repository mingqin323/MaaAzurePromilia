@echo off
rem MFAAvalonia runs pretask exec relative to resource\base (also its working dir).
rem Go back to the install root (where interface.json is) and start the launcher script.
cd /d "%~dp0..\.."
python agent\launch_game.py %*
exit /b %errorlevel%
