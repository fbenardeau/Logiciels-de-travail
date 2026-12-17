@echo off
chcp 65001 >nul
cd /d "%~dp0"
call "%~dp000-trouver_python.bat" || (pause & exit /b 1)
echo.
echo Installation du module Python pyserial (liaison avec l'Arduino Leonardo du berceau)...
"%PY%" -m pip install --upgrade pyserial
echo.
echo Termine. Lancer ensuite 02-Lancer_BerceBBLab.bat
pause
