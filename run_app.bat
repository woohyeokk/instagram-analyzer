@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" goto no_venv

echo Starting the app. Your browser will open automatically.
echo To stop the app, close this window or press Ctrl+C.
".venv\Scripts\python.exe" -m streamlit run app.py
if not "%ERRORLEVEL%"=="0" goto failed
exit /b 0

:no_venv
echo [ERROR] Python virtual environment not found: .venv
echo Create it in this folder with these commands:
echo   py -3.12 -m venv .venv
echo   .venv\Scripts\python.exe -m pip install -r requirements.txt
pause
exit /b 1

:failed
echo.
echo [ERROR] The app stopped with an error. See the messages above.
echo If a module is missing, run this command in this folder:
echo   .venv\Scripts\python.exe -m pip install -r requirements.txt
pause
exit /b 1
