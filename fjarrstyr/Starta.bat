@echo off
setlocal
title Fjarrstyr
cd /d "%~dp0"
if not exist "server.py" goto :notunpacked

set "DATA=%LOCALAPPDATA%\Fjarrstyr"
set "VPY=%DATA%\venv\Scripts\python.exe"
if not exist "%DATA%" mkdir "%DATA%"
set "FJARRSTYR_START=1"

rem An update has prepared new libraries: put them in place of the old ones.
if not exist "%DATA%\venv-ny\klar.txt" goto :libraries
if exist "%DATA%\venv-forra" rmdir /s /q "%DATA%\venv-forra"
set TRIES=0
:swap
move "%DATA%\venv" "%DATA%\venv-forra" >nul 2>&1
if not exist "%DATA%\venv" goto :swapped
set /a TRIES+=1
if %TRIES% geq 15 goto :libraries
ping -n 2 127.0.0.1 >nul
goto :swap
:swapped
move "%DATA%\venv-ny" "%DATA%\venv" >nul
del "%DATA%\venv\klar.txt"
:libraries

rem Installed already, with the same library versions? Then just start.
if not exist "%VPY%" goto :install
"%VPY%" -c "import sys; a, b = (open(f, 'rb').read() for f in sys.argv[1:]); sys.exit(a != b)" requirements.txt "%DATA%\requirements.txt" >nul 2>&1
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
rem Windows reads this block in one go, so the file may be replaced while the program runs.
(
  "%VPY%" server.py %*
  if errorlevel 42 if not errorlevel 43 "%~f0" %*
  if errorlevel 1 if exist "%DATA%\uppdaterad.txt" (
    echo.
    echo   Den nya versionen startade inte. Gar tillbaka till den forra...
    move /y "%DATA%\uppdaterad.txt" "%DATA%\misslyckad.txt" >nul
    if exist "%DATA%\venv-forra" rmdir /s /q "%DATA%\venv"
    if exist "%DATA%\venv-forra" move "%DATA%\venv-forra" "%DATA%\venv" >nul
    xcopy "%DATA%\forra" . /e /y /q >nul
    copy /y "%DATA%\forra\requirements.txt" "%DATA%\requirements.txt" >nul
    "%~f0" %*
  )
  echo.
  echo   Fjarrstyr har stangts.
  pause
  exit /b
)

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
