@echo off
setlocal
cd /d "%~dp0"
where python >nul 2>&1
if errorlevel 1 (
  echo Python 3.9 or newer is required.
  pause
  exit /b 1
)
where ffmpeg >nul 2>&1
if errorlevel 1 (
  echo ffmpeg is required on PATH for video verification.
  pause
  exit /b 1
)
where ffprobe >nul 2>&1
if errorlevel 1 (
  echo ffprobe is required on PATH for video verification.
  pause
  exit /b 1
)
python "%~dp0update.py" %*
set "RESULT=%ERRORLEVEL%"
if not "%RESULT%"=="0" echo Education update failed. Existing catalog was retained.
pause
exit /b %RESULT%
