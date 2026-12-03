@echo off
cd /d "%~dp0"
title Snagd web
"C:\Users\nmtan\AppData\Local\Python\pythoncore-3.14-64\python.exe" -m pip install -q -r requirements.txt
if not exist .env copy .env.example .env
"C:\Users\nmtan\AppData\Local\Python\pythoncore-3.14-64\python.exe" -m snagd.keys --write
REM stop any older copy still holding port 8000 (closing its window doesn't always stop it)
for /f "tokens=5" %%p in ('netstat -ano ^| findstr ":8000 " ^| findstr LISTENING') do (
  echo Stopping old web app, process %%p
  taskkill /PID %%p /F >nul 2>&1
)
timeout /t 2 >nul
echo Snagd web app on http://localhost:8000
if not defined SNAGD_QUIET start "" http://localhost:8000
echo Logging to web_log.txt (close this window to stop)
"C:\Users\nmtan\AppData\Local\Python\pythoncore-3.14-64\python.exe" -m uvicorn snagd.webapi:app --port 8000 >> web_log.txt 2>&1
pause
