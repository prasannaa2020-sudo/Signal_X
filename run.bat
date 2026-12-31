@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo First run: setting up...
  py -3 -m venv .venv || python -m venv .venv || goto :fail
)
".venv\Scripts\python.exe" -c "import numpy, scipy" 2>nul || ".venv\Scripts\python.exe" -m pip install -r requirements.txt || goto :fail
".venv\Scripts\python.exe" main.py %*
exit /b %errorlevel%
:fail
echo Setup failed. The message above says why.
pause
exit /b 1
