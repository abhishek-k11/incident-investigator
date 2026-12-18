@echo off
cd /d "%~dp0"
rem Runs the 26 held-out incidents. Run only after the practice test, and do not tune the agent on these.
.venv\Scripts\python -m investigator.bench --split test
pause
