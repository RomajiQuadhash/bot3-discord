@echo off
rem Starts the bot from this folder. Stop it with Ctrl+C in this window, stop.bat, or /shutdown in Discord.
cd /d "%~dp0"
set PYTHONUTF8=1
set PYTHONUNBUFFERED=1
".venv\Scripts\python.exe" src\bot.py
echo.
echo The bot has stopped.
pause
