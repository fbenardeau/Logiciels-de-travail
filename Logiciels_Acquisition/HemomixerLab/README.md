# HemomixerLab

**Rôle** : acquisition (masse, courant, tension, vitesses, position du plateau) et automate de fonctionnement de l'Hemomixer (balancement, clamp, prélèvement). Remplace l'application Matlab Hemomixer_Acquisition.

- **Version** : v1.1
- **Auteur** : Florian Benardeau (Sciences de l'ingénieur, lycée Loritz, Nancy, 2026), réalisé avec Claude (IA)
- **Licence** : GNU GPL v3 (voir `LICENSE`)
- **Système** : agitateur de poches de sang Hemomixer
- **Carte d'acquisition** : NI USB-6008 / 6009 (pilote NI-DAQmx)

## Contenu

- `HemomixerLab.html` : l'interface et les calculs (page web locale)
- `HemomixerLab_relais.py` : relais Python qui dialogue avec la carte NI et sert la page sur `http://127.0.0.1:8767/`
- `00` à `05-*.bat` : outils de lancement sous Windows
- `HemomixerLab.spec`, `HemomixerLab.ico` : construction de l'exécutable (PyInstaller)
- `LISEZMOI.md` : notice détaillée d'origine

## Mode d'emploi

1. Installer le pilote NI-DAQmx et Python 3.9 ou plus récent (WinPython conseillé).
2. Double-clic sur `01-installer.bat` (une fois par PC, installe `nidaqmx`).
3. Double-clic sur `02-Lancer_HemomixerLab.bat` : le navigateur ouvre l'interface. `03-Lancer_avec_fenetre.bat` garde le journal visible (dépannage), `04-Simulation_sans_carte.bat` fonctionne sans le matériel.
4. Facultatif : `05-construire_exe.bat` fabrique `HemomixerLab.exe`.

Voir `LISEZMOI.md` pour le détail des onglets et des réglages.
