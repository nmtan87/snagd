@echo off
REM Starts all of Snagd: web app, poller, tunnel and watchdog, each in its own minimised window.
REM Safe to run again: it stops any copies already running first.
cd /d "%~dp0"
REM stop copies already running: their loop windows first, then the programs themselves
powershell -NoProfile -Command "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match 'start_(web|poller|tunnel)\.cmd|run\.py --loop|snagd\.watchdog|snagd\.webapi' -and $_.ProcessId -ne $PID } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }" >nul 2>&1
taskkill /IM cloudflared.exe /F >nul 2>&1
set SNAGD_QUIET=1
timeout /t 2 >nul
start "Snagd web" /min cmd /c start_web.cmd
timeout /t 8 >nul
start "Snagd poller" /min cmd /c start_poller.cmd
start "Snagd tunnel - app.snagd.uk" /min cmd /c start_tunnel.cmd
start "Snagd watchdog" /min cmd /c "title Snagd watchdog & "C:\Users\nmtan\AppData\Local\Python\pythoncore-3.14-64\python.exe" -m snagd.watchdog"
echo Snagd started: web, poller, tunnel and watchdog are running minimised.
timeout /t 5 >nul
