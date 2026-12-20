@echo off
setlocal
title CampusChat - TEMPLATES
pushd "%~dp0" || exit /b 1
if not exist "server.py" goto missing
if not exist "runtime\python.exe" call "windows\setup.bat"
if not exist "runtime\python.exe" goto missing

"runtime\python.exe" -B -X utf8 server.py --templates --port 8001 --open
if errorlevel 1 goto failed
popd
exit /b 0

:missing
echo Please extract the entire project before starting CampusChat.
:failed
echo Could not start CampusChat. See the message above.
popd
pause
exit /b 1
