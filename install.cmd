@echo off
setlocal
set "installer=%~dp0install.py"
if not exist "%installer%" goto missing
python.exe -I -B -X utf8 -c "import sys; sys.exit(not (sys.version_info >= (3,10) and sys.maxsize > 2**32))" >nul 2>&1
if not errorlevel 1 goto python
py.exe -3 -I -B -X utf8 -c "import sys; sys.exit(not (sys.version_info >= (3,10) and sys.maxsize > 2**32))" >nul 2>&1
if not errorlevel 1 goto py
echo Install 64-bit Python 3.12 and try again.
goto fail
:missing
echo Please extract the entire ZIP first.
goto fail
:python
python.exe -I -B -X utf8 "%installer%"
goto done
:py
py.exe -3 -I -B -X utf8 "%installer%"
:done
if errorlevel 1 goto fail
echo Installation complete. You may close this window.
pause
exit /b 0
:fail
echo Installation incomplete. See the included guide.
pause
exit /b 1
