@echo off
REM Moves Snagd from this PC to the London server and switches app.snagd.uk over.
REM Run AFTER deploy/bootstrap.sh has finished on the server.
cd /d "%~dp0"
set /p IP=Server IP address: 
if "%IP%"=="" exit /b 1
set PY="C:\Users\nmtan\AppData\Local\Python\pythoncore-3.14-64\python.exe"
set TUN=%USERPROFILE%\.cloudflared\535b1128-ca17-42a7-855f-c77efa53b74e.json
if not exist "%TUN%" (echo Tunnel credentials not found at %TUN% & pause & exit /b 1)

echo 1/4 Stopping Snagd on this PC...
powershell -NoProfile -Command "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match 'start_(web|poller|tunnel)\.cmd|run\.py --loop|snagd\.watchdog|snagd\.webapi' -and $_.ProcessId -ne $PID } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }" >nul 2>&1
taskkill /IM cloudflared.exe /F >nul 2>&1
del "%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\Snagd.cmd" >nul 2>&1
timeout /t 3 >nul

echo 2/4 Making clean copies of the databases...
if exist migrate rmdir /s /q migrate
mkdir migrate
%PY% -c "import sqlite3;[sqlite3.connect(n).backup(sqlite3.connect('migrate/'+n)) for n in ('snagd.db','comps.db')]"
copy /y .env migrate\.env >nul
copy /y "%TUN%" migrate\tunnel.json >nul

echo 3/4 Copying to the server (it may ask you to confirm the server's fingerprint: type yes)...
ssh root@%IP% "mkdir -p /tmp/snagd-migrate"
scp -q migrate\snagd.db migrate\comps.db migrate\.env migrate\tunnel.json root@%IP%:/tmp/snagd-migrate/
if errorlevel 1 (echo Copy failed - Snagd is stopped here; run start_all.cmd to bring it back. & pause & exit /b 1)

echo 4/4 Finishing on the server...
ssh -t root@%IP% "bash /opt/snagd/app/deploy/finish_migration.sh"
rmdir /s /q migrate
echo.
echo If everything above says "active", Snagd is running on the server. This PC no longer needs to stay on.
pause
