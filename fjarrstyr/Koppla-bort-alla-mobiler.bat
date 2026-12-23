@echo off
cd /d "%~dp0"
"%LOCALAPPDATA%\Fjarrstyr\venv\Scripts\python.exe" server.py --glom-alla
pause
