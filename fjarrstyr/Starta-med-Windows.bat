@echo off
setlocal
set "BAT=%~dp0Starta.bat"
set "DIR=%~dp0."
powershell -NoProfile -Command "$w = New-Object -ComObject WScript.Shell; $s = $w.CreateShortcut((Join-Path $w.SpecialFolders.Item('Startup') 'Fjarrstyr.lnk')); $s.TargetPath = $env:BAT; $s.WorkingDirectory = $env:DIR; $s.WindowStyle = 7; $s.Save()"
if errorlevel 1 (
  echo.
  echo   Det gick inte att lagga till autostart.
) else (
  echo.
  echo   Klart. Fjarrstyr startar nu av sig sjalvt nar du loggar in i Windows.
  echo   Flytta inte mappen efter det har. Kor filen igen om du anda gor det.
  echo   Angra: tryck Win+R, skriv shell:startup och ta bort Fjarrstyr.
)
pause
