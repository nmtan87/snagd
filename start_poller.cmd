@echo off
cd /d "%~dp0"
title Snagd poller
:loop
"C:\Users\nmtan\AppData\Local\Python\pythoncore-3.14-64\python.exe" run.py --loop
echo Poller stopped - restarting in 30s
timeout /t 30 >nul
goto loop
