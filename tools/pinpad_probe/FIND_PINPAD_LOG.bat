@echo off
REM Vaidya - find where the micro-ATM program leaves its errors. Double-click this file.
REM Read-only: changes nothing and sends nothing. It writes pinpad-probe.txt next to this file.
REM The file has program names, file names and Windows event IDs only - no customer data, no message text.
cd /d "%~dp0"
echo Please wait, this can take a few minutes on a slow PC...
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0pinpad_probe.ps1"
echo.
echo Done. Send the file  pinpad-probe.txt  from this folder to your admin.
pause
