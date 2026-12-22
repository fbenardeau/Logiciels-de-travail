# SympactLab v1.0 : acquisition sur la barrière Sympact

Lycée Henri Loritz (Nancy), Sciences de l'ingénieur. Remplace l'appli Matlab « Barriere_Interface_2023 ».
Même architecture que CapsuleuseLab : un petit relais Python parle à la carte NI, toute l'interface est
une page HTML ouverte dans le navigateur. Pas d'asservissement.

## Fichiers

| Fichier | Rôle |
|---|---|
| `SympactLab.html` | L'interface (onglets Accueil, Acquisition, Courbes, Export, Réglages). Photo et logo intégrés. |
| `SympactLab_relais.py` | Le relais Python (nidaqmx + petit serveur local sur http://127.0.0.1:8766). |
| `00-trouver_python.bat` | Outil appelé par les autres : choisit le Python (WinPython de préférence, `python_chemin.txt` prioritaire). |
| `01-installer.bat` | Installe le module Python `nidaqmx` (le pilote NI-DAQmx s'installe à part, depuis ni.com). |
| `02-Lancer_SympactLab.bat` | Lance le relais sans fenêtre noire et ouvre la page. |
| `03-Lancer_avec_fenetre.bat` | Idem en gardant la fenêtre noire (journal en direct). |
| `04-Simulation_sans_carte.bat` | Barrière simulée, pour préparer un TP sans matériel. |
| `05-construire_exe.bat` | Fabrique `SympactLab.exe` (PyInstaller) : les PC de TP n'ont plus besoin de Python. |
| `SympactLab.ico`, `SympactLab.spec` | Icône et recette PyInstaller. |

Le port 8766 permet d'ouvrir SympactLab et CapsuleuseLab (8765) en même temps.

## Carte : NI USB-6211 (comme le programme Matlab)

| Grandeur | Voie | Remarque |
|---|---|---|
| Codeur incrémental du moteur | ctr0, décodage X1 (voies A et B) | bornes par défaut de ctr0 : voir NI MAX (brochage du périphérique) |
| Potentiomètre de la lisse | ai1 différentielle | |
| Jauge de contrainte (couple frein) | ai2 différentielle | |
| Image du couple moteur (variateur) | ai3 différentielle | |
| Sens de rotation du variateur | ao0 | 10 V = monter, 0 V = descendre |
| Consigne de vitesse du variateur | ao1 | 0-10 V pour 0-100 % |

- 10 000 points par seconde, cadencés par la carte ; le compteur du codeur est échantillonné sur la même
  horloge que les tensions (une position par point, signée, comme Matlab).
- Les sorties sont écrites au départ (sens puis consigne) et la consigne est remise à 0 V à la fin : même effet que
  la file de 10 000 valeurs par seconde de Matlab.
- Toutes les valeurs de conversion du Matlab sont reprises et réglables (onglet Réglages) : codeur 600 tops/tour,
  potentiomètre 8,45 V à 0° et 2,13 V à 90°, jauge 50 kg/10 V × 9,81 × 100 mm, offset −0,4 N·m, couple moteur
  10 V = 3 × 0,53 N·m.
- Les vitesses sont filtrées en aller-retour (sans retard) ; décocher « Aller-retour » pour le filtre causal de Matlab.
- Le logiciel accepte aussi une USB-6008 / 6009, avec des limites (sorties 0-5 V, compteur sans le sens lu toutes
  les 50 ms, 3 333 Hz ou 16 000 Hz au plus) : voir l'onglet Réglages.

## Export

- « Sauvegarde données » : même fichier que Matlab (8 colonnes, mêmes formats), nommé `MesureSympact_AAMMJJ_HH-MM-SS.txt`.
  Comme Matlab, la tension variateur est écrite en négatif en montée (réglage).
- « Grandeurs brutes » : compteur et tensions ; rejoué, le fichier est recalculé avec les réglages du moment.
- « Rejouer un fichier » relit les deux formats, y compris les anciens fichiers Matlab.

## Sécurité

La consigne de vitesse (ao1) revient à 0 V à la fin du cycle, sur Arrêt, en cas d'erreur, si la page ne répond plus
pendant 5 s et à la fermeture (fermer l'onglet ou le navigateur arrête le relais, comme Quitter). Le sens (ao0) est
gardé jusqu'à Quitter, comme dans Matlab.

## État

Testé en simulation seulement (navigateur Chrome). Pas encore testé avec la vraie carte ni sur la barrière.

**Graphes (22/12)** : clic gauche + glisser = déplacer la courbe ; clic droit + glisser vers la droite = zoom +, vers la
gauche = zoom − (autour du point cliqué) ; double-clic = vue complète.

## Licence

SympactLab est un logiciel libre, distribué sous licence **GNU GPL v3** (ou toute version ultérieure). Vous pouvez l'utiliser, l'étudier, le modifier et le redistribuer, à condition de garder la même licence et de fournir le code source avec toute version modifiée. Il est fourni sans aucune garantie. Texte complet : fichier `LICENSE`.

Copyright (C) 2026 Florian Benardeau (lycée Henri Loritz, Nancy).
