@echo off
setlocal
if not exist "windows\runtime.zip" exit /b 1
echo Preparing Python for the first start...
set "stage=runtime-%RANDOM%-%RANDOM%"
if not exist "%SystemRoot%\System32\tar.exe" goto uncompress
mkdir "%stage%" || exit /b 1
"%SystemRoot%\System32\tar.exe" -xf windows\runtime.zip -C "%stage%" || exit /b 1
goto ready

:uncompress
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -NonInteractive -Command "$ErrorActionPreference='Stop'; Add-Type -AssemblyName System.IO.Compression.FileSystem; [IO.Compression.ZipFile]::ExtractToDirectory('windows\runtime.zip', $env:stage)" || exit /b 1

:ready
if not exist "%stage%\python.exe" exit /b 1
if not exist "runtime" ren "%stage%" runtime
if not exist "runtime\python.exe" exit /b 1

exit /b 0
