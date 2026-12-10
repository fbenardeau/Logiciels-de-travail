@echo off
chcp 65001 >nul
cd /d "%~dp0"
call "%~dp000-trouver_python.bat" || (pause & exit /b 1)
echo.
echo Installation du module Python nidaqmx (le pilote NI-DAQmx s'installe a part, depuis ni.com)...
"%PY%" -m pip install --upgrade nidaqmx
echo.
echo Termine. Lancer ensuite 02-Lancer_CapsuleuseLab.bat
pause
