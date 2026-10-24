@echo off
title Strategy V7 Titan Web Platform ^& Autonomous Trader
echo ========================================================
echo   Launching Strategy V7 Titan Platform
echo   1. Starting Django Web Server (http://127.0.0.1:8000/)
echo   2. Starting 24/7 Autonomous Background Trader
echo ========================================================
cd /d "%~dp0"
start "Strategy V7 Web Server" .venv\Scripts\python.exe manage.py runserver 127.0.0.1:8000
timeout /t 3 /nobreak >nul
echo Web server running at http://127.0.0.1:8000/
echo Starting autonomous background trading daemon...
.venv\Scripts\python.exe manage.py run_autotrader --rapid-fire
pause
