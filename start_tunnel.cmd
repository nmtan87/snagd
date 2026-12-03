@echo off
REM Puts the Snagd app online at https://app.snagd.uk via a Cloudflare tunnel to this PC.
REM First run: installs cloudflared, asks you to sign in to Cloudflare, creates the tunnel.
REM Later runs: just brings the tunnel up. Keep start_web.cmd and start_poller.cmd running too.
cd /d "%~dp0"
title Snagd tunnel - app.snagd.uk
set LOG=tunnel_setup_log.txt
set CF=cloudflared
where cloudflared >nul 2>&1 || (
  if exist "C:\Program Files (x86)\cloudflared\cloudflared.exe" (set CF="C:\Program Files (x86)\cloudflared\cloudflared.exe") else if exist "C:\Program Files\cloudflared\cloudflared.exe" (set CF="C:\Program Files\cloudflared\cloudflared.exe") else (
    echo [%date% %time%] installing cloudflared >> %LOG%
    winget install --id Cloudflare.cloudflared -e --accept-source-agreements --accept-package-agreements >> %LOG% 2>&1
    if exist "C:\Program Files (x86)\cloudflared\cloudflared.exe" (set CF="C:\Program Files (x86)\cloudflared\cloudflared.exe") else (set CF="C:\Program Files\cloudflared\cloudflared.exe")
  )
)
%CF% --version >> %LOG% 2>&1 || (echo cloudflared not found - see %LOG% & pause & exit /b 1)

if not exist "%USERPROFILE%\.cloudflared\cert.pem" (
  echo.
  echo A browser window will open. Sign in to Cloudflare and click snagd.uk to authorise.
  echo [%date% %time%] login >> %LOG%
  %CF% tunnel login >> %LOG% 2>&1
)

%CF% tunnel info snagd >nul 2>&1 || (
  echo [%date% %time%] creating tunnel >> %LOG%
  %CF% tunnel create snagd >> %LOG% 2>&1
  %CF% tunnel route dns snagd app.snagd.uk >> %LOG% 2>&1
)
echo [%date% %time%] tunnel ready >> %LOG%

echo.
echo Snagd is live at https://app.snagd.uk  (close this window to take it offline)
%CF% tunnel --logfile tunnel_log.txt run --url http://localhost:8000 snagd
pause
