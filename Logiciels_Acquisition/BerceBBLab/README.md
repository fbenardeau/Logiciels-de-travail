# BerceBBLab

**Rôle** : acquisition des positions X et Y, des vitesses, courants et tensions des deux moteurs et des butées du berceau bébé (Moby-CREA instrumenté), avec trajectoire XY. Remplace l'appli LabVIEW « MobyCREA avec XY ».

- **Version** : v1.0
- **Auteur** : Florian Benardeau (Sciences de l'ingénieur, lycée Loritz, Nancy, 2026), réalisé avec Claude (IA)
- **Licence** : non précisée
- **Système** : berceau bébé (transat berceur Moby-CREA)
- **Carte d'acquisition** : NI USB-6008 / 6009 câblée sur le bornier DB15 du berceau (pilote NI-DAQmx)

## Contenu

- `BerceBBLab.html` : l'interface et les calculs (page web locale)
- `BerceBBLab_relais.py` : relais Python qui dialogue avec la carte NI et sert la page sur `http://127.0.0.1:8768/`
- `00` à `05-*.bat` : outils de lancement sous Windows
- `BerceBBLab.spec`, `BerceBBLab.ico` : construction de l'exécutable (PyInstaller)
- `LISEZMOI.md` : notice détaillée (câblage, réglages)

## Mode d'emploi

1. Installer le pilote NI-DAQmx et Python 3.9 ou plus récent (WinPython conseillé).
2. Double-clic sur `01-installer.bat` (une fois par PC, installe `nidaqmx`).
3. Double-clic sur `02-Lancer_BerceBBLab.bat` : le navigateur ouvre l'interface. `03-Lancer_avec_fenetre.bat` garde le journal visible (dépannage), `04-Simulation_sans_carte.bat` fonctionne sans le matériel.
4. Facultatif : `05-construire_exe.bat` fabrique `BerceBBLab.exe`.

Voir `LISEZMOI.md` pour le câblage et le détail des onglets.
