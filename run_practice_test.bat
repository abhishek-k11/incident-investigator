@echo off
cd /d "%~dp0"
rem Runs the 13 practice incidents. Saved progress is kept, so it continues where it stopped.
.venv\Scripts\python -m investigator.bench --split dev
pause
