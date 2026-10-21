@echo off
REM Start RIPB Hub. Open http://localhost:8000 on this computer.
REM To let phones on the same Wi-Fi use it, run:  run.bat lan
cd /d "%~dp0"
call .venv\Scripts\activate.bat
if "%1"=="lan" (python -m backend.serve --host 0.0.0.0 --port 8000) else (python -m backend.serve --port 8000)
