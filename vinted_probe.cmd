@echo off
cd /d "%~dp0"
set PY="C:\Users\nmtan\AppData\Local\Python\pythoncore-3.14-64\python.exe"
echo Installing curl_cffi... > vinted_probe_log.txt
%PY% -m pip install -q curl_cffi >> vinted_probe_log.txt 2>&1
%PY% vinted_probe.py >> vinted_probe_log.txt 2>&1
echo DONE >> vinted_probe_log.txt
type vinted_probe_log.txt
timeout /t 20
