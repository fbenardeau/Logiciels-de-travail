@echo off
chcp 65001 >nul
title Relais BerceBBLab
cd /d "%~dp0"
rem Verifications dans la fenetre noire ; si tout va bien, le relais part sans fenetre
rem (pythonw) et cette fenetre se ferme. En cas de probleme, elle reste ouverte.
call "%~dp000-trouver_python.bat" || (pause & exit /b 1)
set "GARDER="
"%PY%" -c "import serial" >nul 2>nul || (echo [!] Module pyserial absent pour ce Python : lancer d'abord 01-installer.bat. Le mode simulation reste utilisable. & set "GARDER=1")
set "PYW="
if /i "%PY%"=="py" (set "PYW=pyw") else (for %%F in ("%PY%") do if exist "%%~dpFpythonw.exe" set "PYW=%%~dpFpythonw.exe")
if defined GARDER goto :console
if not defined PYW goto :console
if not exist "%~dp0BerceBBLab.html" goto :console
start "" "%PYW%" "%~dp0BerceBBLab_relais.py" %*
exit /b 0
:console
echo.
echo Lancement avec la fenetre noire (a laisser ouverte pendant le TP).
"%PY%" BerceBBLab_relais.py %*
pause
