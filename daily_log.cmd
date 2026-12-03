@echo off
REM Snagd daily comp-DB logger. Runs the probe locally (residential IP) so comps.db
REM keeps accumulating. Registered as Windows scheduled task "SnagdDailyLog".
cd /d "C:\Users\nmtan\Documents\Claude\Projects\Snagd\alert-engine"
echo ===== %DATE% %TIME% =====>> daily_log.txt
"C:\Users\nmtan\AppData\Local\Python\pythoncore-3.14-64\python.exe" handtest.py --sources vinted --out daily_latest.csv 1>> daily_log.txt 2>&1
