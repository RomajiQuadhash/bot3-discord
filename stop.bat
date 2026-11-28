@echo off
rem Asks the running bot to stop cleanly, so it shows as offline in Discord at once.
rem The same as Ctrl+C in the bot's window, or /shutdown in Discord.
cd /d "%~dp0"
set PYTHONUTF8=1
".venv\Scripts\python.exe" src\stop.py
