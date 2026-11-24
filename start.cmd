@echo off
rem Starts the Pixel Office (if it is not running yet) and opens it in the browser.
cd /d "%~dp0"
powershell -NoProfile -Command "try { Invoke-WebRequest http://127.0.0.1:8765/ping -UseBasicParsing -TimeoutSec 2 | Out-Null } catch { Start-Process pythonw -ArgumentList ('\"' + (Join-Path '%~dp0' 'cockpit.py') + '\" server') -WindowStyle Hidden }"
timeout /t 3 /nobreak >nul
start "" http://127.0.0.1:8765/
