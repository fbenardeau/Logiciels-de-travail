# BerceBBLab

## NON FONCTIONNEL POUR LE MOMENT

**Rôle** : acquisition des positions X et Y, des vitesses, courants et tensions des deux moteurs et des butées du berceau bébé (Moby-CREA instrumenté), avec trajectoire XY. Remplace l'appli LabVIEW « MobyCREA avec XY ».

- **Version** : v1.0
- **Auteur** : Florian Benardeau (Sciences de l'ingénieur, lycée Loritz, Nancy, 2026), réalisé avec Claude (IA)
- **Licence** : GNU GPL v3 (voir `LICENSE`)
- **Système** : berceau bébé (transat berceur Moby-CREA)
- **Acquisition** : Arduino Leonardo du berceau seulement (câble USB, port COM, lecture seule, pyserial)

## Contenu

- `BerceBBLab.html` : l'interface et les calculs (page web locale)
- `BerceBBLab_relais.py` : relais Python qui lit l'Arduino et sert la page sur `http://127.0.0.1:8768/`
- `00` à `05-*.bat` : outils de lancement sous Windows ; `06-Capturer_trames_Arduino.bat` : capture brute des trames de l'Arduino
- `BerceBBLab.spec`, `BerceBBLab.ico` : construction de l'exécutable (PyInstaller)
- `LISEZMOI.md` : notice détaillée (colonnes de l'Arduino, réglages)

## Mode d'emploi

1. Installer Python 3.9 ou plus récent (WinPython conseillé).
2. Double-clic sur `01-installer.bat` (une fois par PC, installe `pyserial`).
3. Double-clic sur `02-Lancer_BerceBBLab.bat` : le navigateur ouvre l'interface. `03-Lancer_avec_fenetre.bat` garde le journal visible (dépannage), `04-Simulation_sans_carte.bat` fonctionne sans le berceau (Arduino simulé).
4. Facultatif : `05-construire_exe.bat` fabrique `BerceBBLab.exe`.

Voir `LISEZMOI.md` pour les réglages et le détail des onglets.
