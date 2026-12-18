@echo off
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
  echo First start: installing. This takes a few minutes.
  py -3.12 -m venv .venv || py -3.13 -m venv .venv || py -3 -m venv .venv || python -m venv .venv || goto nopython
  .venv\Scripts\python -m pip install -q -e ".[dev]" || goto failed
)
if not exist .env copy .env.example .env >nul
start "" cmd /c "timeout /t 6 >nul & start http://localhost:8000"
.venv\Scripts\python -m investigator.web
pause
exit /b
:nopython
echo Python 3.11 or newer is needed. Install it from https://www.python.org/downloads/
pause
exit /b 1
:failed
echo Installing failed. The message above says why.
rmdir /s /q .venv
pause
exit /b 1
