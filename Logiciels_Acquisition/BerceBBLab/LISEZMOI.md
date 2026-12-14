# BerceBBLab v1.0 : acquisition sur le berceau bébé

Lycée Henri Loritz (Nancy), Sciences de l'ingénieur. Berceau bébé = transat berceur Moby-CREA didactisé (A4 / CREA),
instrumenté au lycée par deux potentiomètres de position (axes X et Y).
Même architecture que CapsuleuseLab, SympactLab et HemomixerLab : un petit relais Python parle au matériel,
toute l'interface est une page HTML ouverte dans le navigateur. Le logiciel **mesure seulement** : les mouvements
se lancent depuis le pupitre du berceau, comme avec l'ancienne appli LabVIEW « MobyCREA avec XY ».

## Fichiers

| Fichier | Rôle |
|---|---|
| `BerceBBLab.html` | L'interface (onglets Accueil, Acquisition, Courbes, Export, Réglages). Photo et logo intégrés. |
| `BerceBBLab_relais.py` | Le relais Python (nidaqmx + petit serveur local sur http://127.0.0.1:8768). |
| `00-trouver_python.bat` | Outil appelé par les autres : choisit le Python (WinPython de préférence, `python_chemin.txt` prioritaire). |
| `01-installer.bat` | Installe le module Python `nidaqmx` (le pilote NI-DAQmx s'installe à part, depuis ni.com). |
| `02-Lancer_BerceBBLab.bat` | Lance le relais sans fenêtre noire et ouvre la page. |
| `03-Lancer_avec_fenetre.bat` | Idem en gardant la fenêtre noire (journal en direct). |
| `04-Simulation_sans_carte.bat` | Berceau simulé, pour préparer un TP sans matériel. |
| `05-construire_exe.bat` | Fabrique `BerceBBLab.exe` (PyInstaller) : les PC de TP n'ont plus besoin de Python. |
| `06-Capturer_trames_Arduino.bat` | Enregistre 20 s de trames brutes de l'Arduino (115 200 puis 9 600 bauds, lecture seule) dans `capture_arduino_AAMMJJ_HHMMSS.txt`. |
| `BerceBBLab.ico`, `BerceBBLab.spec` | Icône et recette PyInstaller. |

Le port 8768 permet d'ouvrir BerceBBLab en même temps que CapsuleuseLab (8765), SympactLab (8766) et HemomixerLab (8767).

## Source 1 (par défaut) : l'Arduino Leonardo du berceau

Le berceau n'a que l'Arduino Leonardo de sa carte (câble USB, port COM), qui pilote aussi les moteurs depuis le pupitre.
BerceBBLab ouvre son port **en lecture seule** : il ne lui envoie jamais rien et ne le reprogramme pas.

- Accueil : source « Arduino Leonardo », port (Automatique = premier Arduino vu, repéré par son identifiant USB),
  débit (115 200 bauds par défaut), puis Initialisation. Le **moniteur série** affiche les lignes reçues.
- Chaque ligne est découpée en nombres (séparateurs quelconques). Réglages > Arduino : pour chaque grandeur, la colonne,
  un gain et un décalage (grandeur = gain × (valeur − décalage)), et éventuellement une colonne de temps envoyée par
  l'Arduino (sinon l'heure de réception par le PC).
- **Le format envoyé par l'Arduino n'est pas documenté** (exécutables LabVIEW d'origine illisibles) : les colonnes par
  défaut (1 à 10 : X, Y, Ih, Iv, Uh, Uv, Nh, Nv, Bh, Bv, gain 1) sont celles du simulateur. Au lycée, faire une capture
  (`06-Capturer_trames_Arduino.bat`, ou « Enregistrer les lignes » du moniteur) pendant un mouvement, pour régler les colonnes.
- Si rien n'arrive : essayer 9 600 bauds ; l'Arduino peut aussi n'émettre qu'à la demande de l'ancien logiciel, auquel
  cas il faudra connaître sa commande (ne rien envoyer au hasard : une commande inconnue peut faire bouger les moteurs).

## Source 2 : carte NI USB-6008 / 6009, câblée sur le bornier DB15 du berceau

Câblage par défaut (modifiable dans Réglages) :

| Grandeur | DB15 | Carte NI | Conversion par défaut |
|---|---|---|---|
| Position horizontale X (potentiomètre, entrée A1 de l'Arduino) | 14 | ai0 | X = (U − 2,5) × 20 mm/V |
| Position verticale Y (potentiomètre amplifié, entrée A0) | 11 | ai1 | Y = (U − 2,5) × 12,5 mm/V |
| Courant moteur horizontal | 2 | ai2 | I = (U − U0) / 1,85 V/A |
| Courant moteur vertical | 4 | ai3 | I = (U − U0) / 0,185 V/A |
| Tension moteur horizontal (÷ 3,3) | 8 | ai4 | × 3,3 |
| Tension moteur vertical (÷ 3,3) | 6 | ai5 | × 3,3 |
| Codeur horizontal (impulsions) | 5 | ai6 | 6 impulsions par tour |
| Codeur vertical (impulsions) | 3 | ai7 | 8 impulsions par tour |
| Butée horizontale (1 impulsion par tour) | 7 | P0.0 | entrée logique |
| Butée verticale (1 impulsion par tour) | 9 | P0.1 | entrée logique |
| Masse | 13 | GND | |

- Les 8 entrées analogiques sont en mode référencé (RSE), cadencées par la carte, **2 000 Hz par voie** par défaut
  (16 000 points/s : USB-6009 ; une USB-6008 est limitée à 1 250 Hz par voie).
- Les vitesses sont calculées dans la page à partir des fronts des codeurs repérés dans le signal échantillonné
  (seuil 2,5 V ± 0,5 V), moyennées sur un tour puis interpolées. Il faut au moins 4 points par impulsion.
- Le zéro des capteurs de courant est mesuré à l'initialisation, berceau à l'arrêt (réglable).
- Les butées sont lues toutes les 50 ms et apparaissent en traits verticaux pointillés sur les courbes.

## Valeurs à vérifier sur le berceau (aucun essai réel pour l'instant)

- Sensibilités des capteurs de courant : le dossier donne 1,85 V/A (H) et 0,185 V/A (V) sur le DB15, mais 185 mV/A
  pour les deux côté Arduino.
- Étalonnage des potentiomètres X et Y (non publié ; gain de l'amplificateur vertical réglable). Le bouton
  « Prendre cette position comme zéro » de l'Accueil fixe le zéro.
- Position des disques codeurs (arbre moteur ou poulie) : réglage « Vitesse moteur / vitesse du disque ».

## Onglets

- **Accueil** : seule initialisation (source Arduino ou carte NI, simulation), moniteur série, lecture des capteurs au repos (NI), câblage, présentation.
- **Acquisition** : durée, Départ / Arrêt, 4 courbes en direct (position, vitesse moteur, courant, tension) pour
  l'axe horizontal, vertical ou les deux, valeurs du dernier point et voyants de butée.
- **Courbes** : trajectoire XY (repère orthonormé) ou toute grandeur en fonction d'une autre, puissances U × I comprises.
- **Export** : fichier .txt de 11 colonnes `MesureBerceBB_AAMMJJ_HH-MM-SS.txt` (virgule décimale possible pour le
  tableur), grandeurs brutes, relecture des deux formats.
- **Réglages** : colonnes de l'Arduino ; pour la carte NI : câblage, fréquence, étalonnages, codeurs ; filtres Butterworth (aller-retour ou causal).

Graphes : clic gauche et glisser pour déplacer la courbe, clic droit et glisser vers la droite pour zoomer (vers la
gauche pour dézoomer), double-clic pour la vue complète. Boutons Agrandir et PNG.

## Enregistrement des fichiers

Les fichiers (.txt, .png) s'enregistrent aussi bien dans la page servie par le relais ou ouverte en HTML autonome
(boîte « Enregistrer sous » d'Edge / Chrome, sinon téléchargement) que si la page est affichée comme artefact dans
claude.ai (capacité de téléchargement de la page). En dernier recours, le contenu texte est copié dans le presse-papiers.

## État

Testé en simulation seulement (Arduino simulé et carte NI simulée, navigateur Chrome). Format réel des trames de
l'Arduino à relever au lycée.

## Licence

BerceBBLab est un logiciel libre, distribué sous licence **GNU GPL v3** (ou toute version ultérieure). Vous pouvez l'utiliser, l'étudier, le modifier et le redistribuer, à condition de garder la même licence et de fournir le code source avec toute version modifiée. Il est fourni sans aucune garantie. Texte complet : fichier `LICENSE`.

Copyright (C) 2026 Florian Benardeau (lycée Henri Loritz, Nancy).
