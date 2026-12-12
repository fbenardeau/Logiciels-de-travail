@echo off
chcp 65001 >nul
rem Enregistre 20 s de trames brutes de l'Arduino du berceau (lecture seule, rien n'est envoye)
rem dans un fichier capture_arduino_AAMMJJ_HHMMSS.txt a cote de ce fichier.
rem Fermer BerceBBLab avant (un seul logiciel a la fois sur le port COM).
rem Pour imposer un port : 06-Capturer_trames_Arduino.bat COM5
title Capture des trames Arduino
cd /d "%~dp0"
call "%~dp000-trouver_python.bat" || (pause & exit /b 1)
"%PY%" -c "import serial" >nul 2>nul || "%PY%" -m pip install pyserial
echo.
echo Lancer un mouvement au pupitre du berceau pendant la capture.
"%PY%" BerceBBLab_relais.py --capture %1
pause
