@echo off
REM One-off: makes Snagd start by itself every time you sign in to Windows.
set STARTUP=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup
(
  echo @echo off
  echo start "" /min cmd /c "%~dp0start_all.cmd"
) > "%STARTUP%\Snagd.cmd"
if exist "%STARTUP%\Snagd.cmd" (echo Done: Snagd will start automatically when you sign in.) else (echo Could not write to the Startup folder.)
echo To undo: delete "%STARTUP%\Snagd.cmd"
pause
