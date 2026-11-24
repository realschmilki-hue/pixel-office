@echo off
rem Starts the Pixel Office automatically every time you log in to Windows.
rem To remove it again: schtasks /delete /tn "Pixel Office" /f
for /f "delims=" %%p in ('where pythonw 2^>nul') do set PYW=%%p& goto found
echo pythonw was not found. Please install Python from python.org and tick "Add python.exe to PATH".
pause
exit /b 1
:found
schtasks /create /tn "Pixel Office" /tr "\"%PYW%\" \"%~dp0cockpit.py\" server" /sc onlogon /rl limited /f
schtasks /run /tn "Pixel Office" >nul
echo Done. The Pixel Office now starts when you log in: http://127.0.0.1:8765/
pause
