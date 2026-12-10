@echo off
chcp 65001 >nul
rem Lance le relais en gardant la fenetre noire visible (pour voir le journal en direct).
title Relais SympactLab
cd /d "%~dp0"
call "%~dp000-trouver_python.bat" || (pause & exit /b 1)
"%PY%" SympactLab_relais.py %*
pause
