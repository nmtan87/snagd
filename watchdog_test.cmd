@echo off
cd /d "%~dp0"
"C:\Users\nmtan\AppData\Local\Python\pythoncore-3.14-64\python.exe" -m snagd.watchdog test-alert
echo Sent. Check your phone.
timeout /t 10
