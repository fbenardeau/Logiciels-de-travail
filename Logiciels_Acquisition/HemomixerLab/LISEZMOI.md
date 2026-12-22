# HemomixerLab v1.1 : acquisition sur l'agitateur Hemomixer

Lycée Henri Loritz (Nancy), Sciences de l'ingénieur. Remplace l'appli Matlab « Hemomixer_Acquisition ».
Même architecture que CapsuleuseLab et SympactLab : un petit relais Python parle à la carte NI, toute l'interface
est une page HTML ouverte dans le navigateur.

## Fichiers

| Fichier | Rôle |
|---|---|
| `HemomixerLab.html` | L'interface (onglets Accueil, Pilotage, Graphes d'état, Acquisition, Courbes, Export, Réglages). Photo et logo intégrés. |
| `HemomixerLab_relais.py` | Le relais Python (nidaqmx + petit serveur local sur http://127.0.0.1:8767). |
| `00-trouver_python.bat` | Outil appelé par les autres : choisit le Python (WinPython de préférence, `python_chemin.txt` prioritaire). |
| `01-installer.bat` | Installe le module Python `nidaqmx` (le pilote NI-DAQmx s'installe à part, depuis ni.com). |
| `02-Lancer_HemomixerLab.bat` | Lance le relais sans fenêtre noire et ouvre la page. |
| `03-Lancer_avec_fenetre.bat` | Idem en gardant la fenêtre noire (journal en direct). |
| `04-Simulation_sans_carte.bat` | Agitateur simulé, pour préparer un TP sans matériel. |
| `05-construire_exe.bat` | Fabrique `HemomixerLab.exe` (PyInstaller) : les PC de TP n'ont plus besoin de Python. À relancer après chaque mise à jour du relais ou de la page. |
| `HemomixerLab.ico`, `HemomixerLab.spec` | Icône et recette PyInstaller. |

Ports : CapsuleuseLab 8765, SympactLab 8766, HemomixerLab 8767 : les trois peuvent tourner en même temps.

## Carte : NI USB-6008 / 6009 (voies du programme Matlab et du schéma HmxV2)

| Grandeur | Voie | Conversion par défaut (réglable) |
|---|---|---|
| Codeur du moteur d'agitation | ctr0 (fronts descendants sur la 6008/6009, PFI0) | 16 tops par tour |
| Capteur infrarouge du plateau | port0/line0 (entrée) | 0 = plateau proche de l'horizontale |
| Pont de jauge, sortie brute | ai0 | (U − 1,9569 V) × 327,90 g/V, zéro mesuré au tarage |
| Pont de jauge, sortie filtrée | ai1 | (U − 1,73415 V) × 439,65 g/V, zéro mesuré au tarage |
| Image du courant moteur | ai4 | × 19,6 mA/V |
| Tension moteur | ai5 | en V |
| Potentiomètre du plateau | ai6 | 340° / 5 V × (U − U_horizontal) × (−16/48) |
| Marche moteur | port1/line2 (sortie) | 1 = marche |
| Frein moteur | port1/line3 (sortie) | 1 = freiné |
| Tension OK (v1.1) | port0/line1 (entrée) | mesuré : 1 = automate sous tension (doc : « !DI0.1 »), réglable |
| Capteurs du clamp (v1.1) | port0/line2:3 (entrées) | mesuré : 10 = haut, 01 = milieu, 00 = bas, 11 = entre deux (doc : 01, 10, 11) ; réglable |
| Moteur du clamp (v1.1) | port1/line0:1 (sorties) | 11 = frein, 10 = descendre (−), 01 = monter (+) |
| Courant du clamp (v1.1) | ai2 | × 19,6 mA/V (réglable) |
| Tensions du clamp (v1.1) | ai3 (V clamp+), ai7 (V clamp−) | enregistrées en V |

- Entrées en mode référencé à la masse (RSE), ±10 V : seul mode possible sur une 6008/6009 avec ai4-ai7.
- Sorties logiques en « active drive » (comme Matlab, sinon collecteur ouvert sur la 6008/6009).
- Comme Matlab : toutes les voies sont lues à la demande toutes les 10 ms, après 0,6 s de mise en route du moteur ;
  l'instant réel de chaque lecture est gardé. Moyenne glissante sur 3 points, puis les 2 derniers points retirés.

## Initialisation et remise à zéro (onglet Accueil)

- **Initialisation** : connexion, moteur arrêté, lecture des capteurs pendant 0,5 s, puis étalonnage comme Matlab :
  le plateau (vide) fait un balancement complet, la balance est tarée pendant le balancement et la tension du
  potentiomètre est relevée quand le capteur IR voit l'horizontale. Case à décocher pour ne pas faire tourner le moteur.
- **Tarer balance** et **Remise à l'horizontale** : comme les boutons Matlab. Sécurité : moteur arrêté si le capteur
  IR ne change pas d'état en 20 s.

## Automate de prélèvement (v1.1, onglets Pilotage et Graphes d'état)

Reprend les graphes d'état du constructeur (`ressources/HmxV2_GrapheEtat.pdf`) et le manuel de l'IHM HemoMixer V2.
L'automate tourne dans le relais toutes les 10 ms (lecture des entrées, évolution des graphes, écriture des sorties) :

- **HEMOMIXER V2** : E1 hors tension, E2 initialisation, E3 défaut, E4 attente, E5 début de prélèvement (clamp en bas,
  tare à la sortie), E6 prélèvement, E7 fin (clamp en haut à la sortie). Boutons Lancer (Bp_Lancer) et Arrêt (Bp_Arrêt).
- **INITIALISATION** : E21 clamp en haut et agitation 4 s, E22 arrêt de l'agitation, sortie quand le clamp est en haut et
  le plateau horizontal.
- **PRÉLÈVEMENT** : E61 clamp au milieu, E62 agitation dès 5 ml, E63 à E65 S3 = régression linéaire de S2 (fenêtres
  réglables : 5 s sans linéarisation, 30 s, 9 s en fin sans agitation), E66 clamp en bas au volume demandé.
- **CLAMP** (E81 frein, E82 monter, E83 descendre, défaut au bout de 5 s) et **AGITATION** (E91 arrêt, E92 agiter,
  E93 attente du plateau horizontal, défaut au bout de 6 s).

Pilotage : état de l'automate et aide pour l'opérateur, volume demandé, S3, S2, débit, durée, pesée (mV, poids net, tare),
position et moteur du clamp, voyants, courbes du volume (S2 et S3) et des courants (agitation et clamp). Commandes
manuelles du clamp et de l'agitation en E3 et E4. Graphes d'état : état actif en orange, condition vraie en vert,
entrées et sorties logiques, variables, journal des changements d'état.

**Démonstration** : « Pesée fictive » remplace la pesée par un volume qui monte au débit choisi tant que le clamp ne
pince pas la tubulure (clamp et agitation fonctionnent vraiment) ; « Enchaînement automatique » appuie sur Lancer et
Arrêt après un délai, une fois ou en boucle. Les deux ensemble montrent un cycle complet sans poche ni eau.
En mode simulation (sans carte), le clamp (disque à came, un tour en 6,3 s), le robinet et l'écoulement (75 ml/min) sont simulés.

Enregistrement : `automate_hemomixer_AAMMJJHH-MM-SS.txt` (temps, états des quatre graphes, DI, DO, volumes S2 et S3,
débit, courants, les 8 tensions, compteur).

Choix et ajouts au graphe (détaillés dans l'onglet Réglages) : retour en E1 si la tension disparaît, attente de l'arrêt
réel de l'agitation en E22, E93 → E92 si l'agitation est redemandée, pas de nouvel essai automatique du clamp après un
défaut, anti-rebond de 100 ms (réglable) sur les capteurs du clamp, phase 5 directe si le volume est atteint en phases 2 à 4.
Pause et alarmes de débit du logiciel constructeur non reprises.

## Export

- « Sauver mesure » : même fichier que Matlab (9 colonnes, `%6.3f`), nommé `sortie_mesures_AAMMJJHH-MM-SS.txt`.
- « Grandeurs brutes » : instants, compteur, capteur IR, tensions et zéros ; rejoué, le fichier est recalculé avec
  les réglages du moment.
- « Rejouer un fichier » relit les deux formats, y compris les anciens fichiers Matlab.

## Différence voulue avec Matlab

Vitesse du plateau : Matlab multipliait par π/360 au lieu de π/180 (valeur deux fois trop petite). HemomixerLab
utilise π/180 ; une case des Réglages rétablit le calcul Matlab.

## Sécurité

Le clamp est freiné (line0 = line1 = 1) et le moteur d'agitation est arrêté et freiné (line2 = 0, line3 = 1, comme Matlab) à la fin de chaque mesure ou procédure, sur Stop,
en cas d'erreur, si la page ne répond plus pendant 5 s et à la fermeture (fermer l'onglet ou le navigateur arrête le
relais, comme Quitter).

## État

v1.0 validée sur l'agitateur (acquisition, correction du compteur sur fronts descendants pour la 6009).
v1.1 (automate, graphes d'état, démonstration) testée en simulation seulement (navigateur Chrome) : à essayer sur
l'agitateur, en vérifiant d'abord dans l'onglet Graphes d'état que les entrées logiques (tension OK, capteurs du clamp,
plateau) sont lues dans le bon sens.

**Clamp (essais du 09/12)** : le clamp est entraîné par un disque à came qui tourne toujours dans le même sens tant que le
moteur est alimenté (un tour ≈ 6,3 s). Dans le sens « monter » on voit : milieu (01) → haut (10) → bas (00) → milieu.
Les capteurs sont actifs à 0, d'où le codage par défaut haut 10, milieu 01, bas 00. Le time-out du clamp est à 8 s pour
laisser faire un tour complet. « Descente prolongée après le milieu » abaisse la position milieu.

**Animation (onglet Automate › Animation)** : vue de côté de l'agitateur qui suit l'automate en direct : plateau incliné
d'après le potentiomètre (ai6), poche remplie d'après le volume pesé, disque du clamp qui tourne quand son moteur est
alimenté et se recale sur les capteurs, gouttes dans la tubulure pendant le prélèvement, voyants et état. Les boutons de
pilotage (Démarrer/Arrêter, Lancer/Arrêt, clamp, agitation) sont repris dans les onglets Graphes d'état et Animation.

**Réglages et autre ordinateur** : les réglages (case Tension OK, codage du clamp, étalonnages…) sont gardés par le
navigateur de chaque ordinateur, pas dans le dossier. Sur un nouveau PC on part des valeurs par défaut, qui sont celles
mesurées sur la machine depuis le 09/12. Après chaque modification du HTML, reconstruire HemomixerLab.exe
(05-construire_exe.bat), car l'exe embarque sa propre copie de la page.

**Mesure (10/12)** : « Mise en route avant mesure » vaut 0 s par défaut. Dans Acquisition, « Départ moteur après » (0 s par
défaut) : la mesure commence moteur arrêté et freiné, le moteur démarre à t = délai (délai compris dans la durée). L'angle
moteur part toujours de 0. Après le balancement d'étalonnage, le plateau s'arrête légèrement incliné : son angle réel
au repos (−2,6° mesuré sur la machine, réglable dans Réglages › Potentiomètre) sert de référence, l'étalonnage attend
que le plateau soit immobile puis en déduit la tension du plateau horizontal ; la case
« Angle plateau à 0 au début de la mesure » permet de partir de 0.

**Graphes (10/12)** : clic gauche + glisser = déplacer la courbe ; clic droit + glisser vers la droite = zoom +, vers la
gauche = zoom − (autour du point cliqué) ; double-clic = vue complète.

**Initialisation de l'automate (22/12)** : E22 se termine dès que l'agitation s'est arrêtée en passant par l'horizontale
et que le clamp est en haut, même si le plateau s'immobilise un peu plus loin (avant, l'automate pouvait rester bloqué).

## Licence

HemomixerLab est un logiciel libre, distribué sous licence **GNU GPL v3** (ou toute version ultérieure). Vous pouvez l'utiliser, l'étudier, le modifier et le redistribuer, à condition de garder la même licence et de fournir le code source avec toute version modifiée. Il est fourni sans aucune garantie. Texte complet : fichier `LICENSE`.

Copyright (C) 2026 Florian Benardeau (lycée Henri Loritz, Nancy).
