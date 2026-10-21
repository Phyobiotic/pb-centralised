@echo off
REM One-time setup on Windows. Needs Python 3.10+ from python.org (tick "Add to PATH").
cd /d "%~dp0"
if not exist .venv (py -3 -m venv .venv || python -m venv .venv)
call .venv\Scripts\activate.bat
python -m pip install --upgrade pip
pip install -r requirements.txt || goto :fail
echo.
echo Training the starter character model (about a minute)...
python -m backend.ocr.train || goto :fail
echo.
set /p EMAIL=Teacher IC email for the first account: 
set /p NAME=Teacher IC name (e.g. Ms Tan): 
python -m backend.cli create-user %EMAIL% "%NAME%" teacher
echo.
echo Done. Write down the temporary password above, then run run.bat
pause
exit /b 0
:fail
echo Setup failed. Scroll up for the error.
pause
exit /b 1
