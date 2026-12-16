@echo off
chcp 65001 >nul
cd /d "%~dp0"
call "%~dp000-trouver_python.bat" || (pause & exit /b 1)
echo.
echo Installation des modules Python pyserial (Arduino) et nidaqmx (carte NI ; le pilote NI-DAQmx s'installe a part)...
"%PY%" -m pip install --upgrade pyserial nidaqmx
echo.
echo Termine. Lancer ensuite 02-Lancer_BerceBBLab.bat
pause
