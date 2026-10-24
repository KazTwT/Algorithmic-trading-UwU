@echo off
title Autonomous Strategy V7 Trader Daemon
echo ========================================================
echo   Strategy V7 Titan Autonomous Trading Daemon
echo   Runs 24/7 in background even when browser is closed
echo ========================================================
cd /d "%~dp0"
.venv\Scripts\python.exe manage.py run_autotrader --rapid-fire
pause
