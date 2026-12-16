# SympactLab

**Rôle** : acquisition de la position, des vitesses et des couples de la barrière Sympact, avec pilotage du moteur. Remplace l'application Matlab Barriere_Interface_2023.

- **Version** : v1.0
- **Auteur** : Florian Benardeau (Sciences de l'ingénieur, lycée Loritz, Nancy, 2026), réalisé avec Claude (IA)
- **Licence** : GNU GPL v3 (voir `LICENSE`)
- **Système** : barrière Sympact
- **Carte d'acquisition** : NI USB-6211 (secours 6008 / 6009) (pilote NI-DAQmx)

## Contenu

- `SympactLab.html` : l'interface et les calculs (page web locale)
- `SympactLab_relais.py` : relais Python qui dialogue avec la carte NI et sert la page sur `http://127.0.0.1:8766/`
- `00` à `05-*.bat` : outils de lancement sous Windows
- `SympactLab.spec`, `SympactLab.ico` : construction de l'exécutable (PyInstaller)
- `LISEZMOI.md` : notice détaillée d'origine

## Mode d'emploi

1. Installer le pilote NI-DAQmx et Python 3.9 ou plus récent (WinPython conseillé).
2. Double-clic sur `01-installer.bat` (une fois par PC, installe `nidaqmx`).
3. Double-clic sur `02-Lancer_SympactLab.bat` : le navigateur ouvre l'interface. `03-Lancer_avec_fenetre.bat` garde le journal visible (dépannage), `04-Simulation_sans_carte.bat` fonctionne sans le matériel.
4. Facultatif : `05-construire_exe.bat` fabrique `SympactLab.exe`.

Voir `LISEZMOI.md` pour le détail des onglets et des réglages.
