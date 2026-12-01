@echo off
title Autonomous Strategy V10.1 Trader Daemon
echo ========================================================
echo   Strategy V10.1 Autonomous Trading Daemon
echo   Runs 24/7 in background even when browser is closed
echo ========================================================
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Python virtual environment not found at .venv.
  echo Create it first: py -3.15 -m venv .venv ^&^& .venv\Scripts\python.exe -m pip install -r requirements.lock
  pause
  exit /b 1
)
echo Applying pending database migrations...
.venv\Scripts\python.exe manage.py migrate --noinput
if errorlevel 1 (
  echo Migration failed. Fix the database before starting the daemon.
  pause
  exit /b 1
)
.venv\Scripts\python.exe manage.py run_autotrader --rapid-fire
pause
