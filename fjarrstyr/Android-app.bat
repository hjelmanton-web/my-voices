@echo off
setlocal
title Fjarrstyr - Android-app
cd /d "%~dp0"
set "VPY=%LOCALAPPDATA%\Fjarrstyr\venv\Scripts\python.exe"
if not exist "%VPY%" (
  echo.
  echo   Kor Starta.bat forst, och sedan den har filen.
) else (
  "%VPY%" server.py --android
)
echo.
pause
