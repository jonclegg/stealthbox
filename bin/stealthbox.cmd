@echo off
rem The stealthbox command for cmd.exe. install.ps1 puts this file and stealthbox.ps1 in
rem %USERPROFILE%\.stealthbox2\bin and that folder on your PATH. All the work is in
rem stealthbox.ps1, which hands every argument on exactly as it received it.
rem
rem cmd.exe splits a line at an unquoted & | < > ^ before this file sees it. Put double quotes
rem around an argument that has one of them: stealthbox chat "a & b". Or skip cmd.exe and run
rem the script, which receives its arguments untouched:
rem   powershell -NoProfile -ExecutionPolicy Bypass -File "%USERPROFILE%\.stealthbox2\bin\stealthbox.ps1" chat "a & b"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0stealthbox.ps1" %*
exit /b %errorlevel%
