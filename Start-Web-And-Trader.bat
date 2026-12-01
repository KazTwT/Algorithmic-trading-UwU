@echo off
title Strategy V10.1 Web Platform ^& Autonomous Trader
echo ========================================================
echo   Launching Strategy V10.1 Platform
echo   1. Starting Django Web Server (http://127.0.0.1:8000/)
echo   2. Starting 24/7 Autonomous Background Trader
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
  echo Migration failed. Fix the database before starting the app.
  pause
  exit /b 1
)
start "QuantTrader Web Server" .venv\Scripts\python.exe manage.py runserver 127.0.0.1:8000
timeout /t 3 /nobreak >nul
echo Web server running at http://127.0.0.1:8000/
echo Starting autonomous background trading daemon...
.venv\Scripts\python.exe manage.py run_autotrader --rapid-fire
pause
