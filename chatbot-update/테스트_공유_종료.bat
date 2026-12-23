@echo off
cd /d %~dp0
if not exist python\python.exe (
  echo [ERROR] python\python.exe not found. Please check the chatbot folder.
  pause
  exit /b
)
python\python.exe update.py share-stop
echo.
pause
