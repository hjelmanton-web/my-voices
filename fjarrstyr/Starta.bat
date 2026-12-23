@echo off
setlocal
title Fjarrstyr
cd /d "%~dp0"
if not exist "server.py" goto :notunpacked

set "DATA=%LOCALAPPDATA%\Fjarrstyr"
set "VPY=%DATA%\venv\Scripts\python.exe"
if not exist "%DATA%" mkdir "%DATA%"

rem Installed already, with the same library versions? Then just start.
if not exist "%VPY%" goto :install
fc /b requirements.txt "%DATA%\requirements.txt" >nul 2>&1
if errorlevel 1 goto :install
goto :run

:install
call :findpython
if defined PY goto :venv
echo.
echo   Python saknas. Det behovs for att kora Fjarrstyr och ar gratis.
choice /c JN /m "  Installera Python nu"
if errorlevel 2 goto :nopython
winget install -e --id Python.Python.3.12 --scope user --accept-source-agreements --accept-package-agreements
call :findpython
if not defined PY goto :nopython

:venv
echo.
echo   Forbereder Fjarrstyr. Det gors bara en gang och tar nagon minut...
%PY% -m venv "%DATA%\venv"
if errorlevel 1 goto :failed
"%VPY%" -m pip install --disable-pip-version-check -q -r requirements.txt
if errorlevel 1 goto :failed
copy /y requirements.txt "%DATA%\requirements.txt" >nul

:run
"%VPY%" server.py %*
echo.
echo   Fjarrstyr har stangts.
pause
exit /b

:findpython
set "PY="
py -3 -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>&1
if not errorlevel 1 set "PY=py -3" & exit /b
python -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>&1
if not errorlevel 1 set "PY=python" & exit /b
if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" set PY="%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
exit /b

:notunpacked
echo.
echo   Packa upp zip-filen forst: hogerklicka pa den och valj Extrahera alla.
pause
exit /b 1

:nopython
echo.
echo   Installera Python fran python.org/downloads och starta sedan den har filen igen.
pause
exit /b 1

:failed
echo.
echo   Installationen misslyckades. Kolla internetanslutningen och forsok igen.
pause
exit /b 1
