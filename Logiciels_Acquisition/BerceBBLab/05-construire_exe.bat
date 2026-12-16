@echo off
chcp 65001 >nul
rem Fabrique BerceBBLab.exe (un seul fichier, page HTML et icone incluses, sans fenetre noire) avec PyInstaller.
rem Les PC de TP n'auront plus besoin de Python, mais toujours du pilote NI-DAQmx.
cd /d "%~dp0"
call "%~dp000-trouver_python.bat" || (pause & exit /b 1)
"%PY%" -m pip install --upgrade pyinstaller pyserial nidaqmx || (pause & exit /b 1)
rem --collect-all / --recursive-copy-metadata : embarque nidaqmx, nitypes et les
rem metadonnees de leurs dependances (sinon : "No package metadata was found for nitypes").
"%PY%" -m PyInstaller --noconfirm --clean --onefile --windowed --name BerceBBLab ^
  --icon "BerceBBLab.ico" ^
  --add-data "BerceBBLab.html;." ^
  --collect-all nidaqmx --collect-all nitypes --hidden-import serial.tools.list_ports ^
  --recursive-copy-metadata nidaqmx ^
  BerceBBLab_relais.py || (pause & exit /b 1)
copy /y "dist\BerceBBLab.exe" "BerceBBLab.exe" >nul
echo.
echo BerceBBLab.exe est pret dans ce dossier.
echo (Si Windows affiche encore l'ancienne icone, c'est son cache : renommer ou deplacer le fichier.)
pause
