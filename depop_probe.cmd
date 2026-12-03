@echo off
cd /d "%~dp0"
"C:\Users\nmtan\AppData\Local\Python\pythoncore-3.14-64\python.exe" depop_probe.py > depop_probe_log.txt 2>&1
type depop_probe_log.txt
timeout /t 15
