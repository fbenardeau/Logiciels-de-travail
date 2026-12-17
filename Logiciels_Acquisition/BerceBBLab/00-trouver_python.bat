@echo off
rem ---------------------------------------------------------------------------
rem Choisit le Python a utiliser et le met dans la variable PY.
rem 1) Chemin ecrit dans python_chemin.txt (a cote de ce fichier), s'il existe.
rem    Exemple de contenu :  C:\WPy64-31241\python-3.12.4.amd64\python.exe
rem 2) Sinon, recherche d'un WinPython (dossiers WPy* ou WinPython*).
rem 3) Sinon, python du PATH en ecartant Inkscape et le raccourci du Microsoft Store.
rem 4) Sinon, le lanceur py.
rem ---------------------------------------------------------------------------
set "PY="
if exist "%~dp0python_chemin.txt" set /p PY=<"%~dp0python_chemin.txt"
if defined PY if exist "%PY%" goto :trouve
set "PY="
for %%R in ("%USERPROFILE%" "%USERPROFILE%\Desktop" "%USERPROFILE%\Documents" "%USERPROFILE%\Downloads" "C:" "D:" "E:" "C:\Program Files" "%LOCALAPPDATA%\Programs") do (
  for /d %%W in ("%%~R\WPy*" "%%~R\WinPython*") do (
    for /d %%P in ("%%~W\python*") do if exist "%%~P\python.exe" set "PY=%%~P\python.exe"
  )
)
if defined PY goto :trouve
for /f "delims=" %%E in ('where python 2^>nul ^| findstr /v /i "inkscape windowsapps"') do if not defined PY set "PY=%%E"
if defined PY goto :trouve
where py >nul 2>nul && set "PY=py"
if defined PY goto :trouve
echo Python introuvable. Ecrire le chemin complet de python.exe (WinPython) dans le fichier
echo python_chemin.txt, a cote de ce fichier, puis relancer.
exit /b 1
:trouve
echo Python utilise : %PY%
echo (pour en imposer un autre : ecrire le chemin de python.exe dans python_chemin.txt)
exit /b 0
