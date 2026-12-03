@echo off
cd /d "%~dp0"
"C:\Users\nmtan\AppData\Local\Python\pythoncore-3.14-64\python.exe" sources_probe.py > sources_probe_log.txt 2>&1
type sources_probe_log.txt
timeout /t 15
