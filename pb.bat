@echo off
REM Run a project command inside .venv, e.g.
REM   pb train        retrain the character model
REM   pb emnist       download EMNIST training data
REM   pb gnhk         prepare the GNHK handwriting dataset (download it first, see README)
REM   pb finetune     train the handwriting reader (add --gnhk the first time)
REM   pb check f.jpg b.jpg   read slip photos and print what was read
REM   pb evaltext     compare reading settings on labelled slip lines
REM   pb cloudtest   compare the local reader with the Gemini reader (needs .env, see README)
REM   pb lmtest "a" "b"  see which sentence the sentence check finds more natural
REM   pb test         run the tests
REM   pb cli ...      admin commands, e.g. pb cli set-role you@ri.edu.sg exco
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (echo Run setup.bat first. & exit /b 1)
set PY=.venv\Scripts\python.exe
if "%1"=="train" (%PY% -m backend.ocr.train %2 %3 & exit /b)
if "%1"=="emnist" (%PY% -m backend.ocr.emnist & exit /b)
if "%1"=="gnhk" (%PY% -m backend.ocr.gnhk & exit /b)
if "%1"=="finetune" (%PY% -m backend.ocr.finetune %2 %3 %4 %5 %6 %7 & exit /b)
if "%1"=="check" (%PY% -m backend.ocr.check %2 %3 & exit /b)
if "%1"=="evaltext" (%PY% -m backend.ocr.evaltext & exit /b)
if "%1"=="cloudtest" (%PY% -m backend.ocr.cloudread & exit /b)
if "%1"=="lmtest" (%PY% -m backend.ocr.lm %2 %3 %4 %5 %6 & exit /b)
if "%1"=="calibrate" (%PY% -m backend.ocr.calibrate %2 %3 & exit /b)
if "%1"=="test" (%PY% -m pytest tests & exit /b)
if "%1"=="cli" (%PY% -m backend.cli %2 %3 %4 %5 %6 %7 %8 %9 & exit /b)
echo Usage: pb train ^| check ^| emnist ^| gnhk ^| finetune ^| calibrate ^| evaltext ^| cloudtest ^| lmtest ^| test ^| cli ...
