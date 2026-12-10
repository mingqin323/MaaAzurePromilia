@echo off
rem Agent entry for MFAAvalonia: find Python 3 (it is often not on PATH) and run agent\main.py.
rem MFA appends the socket id as the last argument; pass everything through.
call "%~dp0find_python.bat"
if not defined PY (
    echo [agent] Python 3 not found. Install Python 3.10+ and run: pip install maafw
    exit /b 9009
)
%PY% -u "%~dp0main.py" %*
exit /b %errorlevel%
