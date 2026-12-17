# BerceBBLab v1.0 : acquisition sur le berceau bébé

Lycée Henri Loritz (Nancy), Sciences de l'ingénieur. Berceau bébé = transat berceur Moby-CREA didactisé (A4 / CREA),
instrumenté au lycée par deux potentiomètres de position (axes X et Y).
Même architecture que CapsuleuseLab, SympactLab et HemomixerLab : un petit relais Python parle au matériel,
toute l'interface est une page HTML ouverte dans le navigateur. Les mouvements se lancent depuis le pupitre du
berceau (comme avec l'ancienne appli LabVIEW « MobyCREA avec XY ») ou depuis l'onglet Pilotage.

## Fichiers

| Fichier | Rôle |
|---|---|
| `BerceBBLab.html` | L'interface (onglets Accueil, Acquisition, Courbes, Export, Réglages). Photo et logo intégrés. |
| `BerceBBLab_relais.py` | Le relais Python (pyserial + petit serveur local sur http://127.0.0.1:8768). |
| `00-trouver_python.bat` | Outil appelé par les autres : choisit le Python (WinPython de préférence, `python_chemin.txt` prioritaire). |
| `01-installer.bat` | Installe le module Python `pyserial` (liaison série avec l'Arduino). |
| `02-Lancer_BerceBBLab.bat` | Lance le relais sans fenêtre noire et ouvre la page. |
| `03-Lancer_avec_fenetre.bat` | Idem en gardant la fenêtre noire (journal en direct). |
| `04-Simulation_sans_carte.bat` | Arduino simulé, pour préparer un TP sans le berceau. |
| `05-construire_exe.bat` | Fabrique `BerceBBLab.exe` (PyInstaller) : les PC de TP n'ont plus besoin de Python. |
| `BerceBBLab.ico`, `BerceBBLab.spec` | Icône et recette PyInstaller. |

Le port 8768 permet d'ouvrir BerceBBLab en même temps que CapsuleuseLab (8765), SympactLab (8766) et HemomixerLab (8767).

## Acquisition : l'Arduino Leonardo du berceau (protocole Moby-CREA)

Le berceau n'a que l'Arduino Leonardo de sa carte (câble USB, port COM, 115 200 bauds), qui pilote aussi les moteurs
depuis le pupitre. Il répond à des requêtes texte terminées par `#` (notice « Communication Arduino » de Moby-CREA) :

- Initialisation : `?#` doit répondre `ok`, puis `V#F#` donne la version du programme de l'Arduino.
- Acquisition : le relais envoie en boucle (toutes les 10 ms par défaut) la requête
  `I13#I12#C1#C0#A01#A00#A05#A04#A02#A03#A06#F#` ; la réponse donne 11 nombres séparés par `;` :
  butée H, butée V, compteur codeur H, compteur codeur V, X (A1), Y (A0), courant H (A5), courant V (A4),
  tension H (A2), tension V (A3), alimentation (A6). Requête et période modifiables dans Réglages.
- La requête d'interrogation ne peut contenir que des lectures (`?`, `V`, `F`, `I`, `A`, `C`, `T`).
- Conversions par défaut (Réglages, grandeur = gain × (points − décalage)) : courants 0,185 V/A sur les deux axes
  autour de 2,5 V (capteur H monté à l'envers : gain négatif) ; U alim = 3,3 × U(A6) ; tension H = 3,3 × U(A2) ;
  tension V = U alim − 3,3 × U(A3) (mesure côté masse du moteur, comme l'exemple Python « 13 − 3,3 U »).
  Vérifié sur les enregistrements réels : moteur arrêté, A2 = 0 et A3 = U alim.
- Codeurs : disques sur les poulies, 6 faces en H (poulie/moteur = 6/11), 8 faces en V (poulie/moteur = 11/42).
  Vitesse moteur = dérivée des compteurs sur 0,1 s × 60 / 6 × 11 / 6 (18,333) en H, × 60 / 8 × 42 / 11 (28,636) en V.
- Positions moteur (graphe « Position moteur », tableau des valeurs, Courbes et export) : impulsions cumulées × gain / 60,
  en tours du moteur depuis le début de la mesure. Le codeur n'a qu'une voie : pas de sens de rotation ;
  résolution 11/36 tr en H et 21/44 tr en V.

## Zéro des courants (à l'initialisation)

Case cochée par défaut : le PC prend la main (H10) avec les deux moteurs à 0 pendant 1,5 s ; le décalage de chaque
courant = moyenne des points bruts reçus après 0,6 s. Il est enregistré dans Réglages.

## Zéro des positions X et Y (à l'initialisation)

Case « Zéro : X au milieu du mouvement, Y en bas » (cochée par défaut) : juste après l'initialisation, les deux
moteurs tournent (40 % par défaut, 10 s au plus, mêmes sécurités que le Pilotage) jusqu'à ce que chaque
potentiomètre ait fait un aller complet (un maximum et un minimum). Zéro de X = milieu du mouvement
((mini + maxi) / 2), zéro de Y = bas du mouvement. Chaque moteur s'arrête dès que son zéro est trouvé ; les
décalages sont enregistrés dans Réglages. Les butées ne servent plus : la butée horizontale n'est pas lue
quand la carte est en pilotage par le PC (H10). Décocher la case pour garder les décalages actuels.

## Pilotage des moteurs (onglet Pilotage)

- Cocher les moteurs à commander, régler le rapport cyclique (0 à 100 % = PWM 0 à 255, modifiable pendant le
  mouvement) et la durée (120 s au plus), puis **Marche**. Les mesures sont enregistrées comme une acquisition.
- Le relais envoie `H10#` (relais de la carte en pilotage par le PC), puis `P05xxx#` (moteur horizontal) et `P06xxx#`
  (moteur vertical). Il refuse toute autre commande (R, H08, H09, L…).
- Les moteurs s'arrêtent et la main revient au pupitre (`P05000#P06000#L10#`) : en fin de durée, sur **Arrêt**,
  **ARRÊT D'URGENCE** ou touche Échap, si la page se ferme ou ne répond plus pendant 1,5 s (rester sur cet onglet du
  navigateur), si la liaison se coupe côté page, et à la fermeture du relais.
- Personne ne doit être à proximité du berceau pendant le pilotage. En cas de doute, couper l'alimentation du berceau.

## Valeurs à vérifier sur le berceau (aucun essai réel pour l'instant)

- Réponse réelle de l'Arduino à la requête (vitesse d'interrogation obtenue, compteurs remis à zéro ou non à la lecture).
- Capteurs de courant : 0,185 V/A (V) et 1,85 V/A (H) d'après la notice ; tension V : la notice donne 3,3 × U, l'exemple Python 13 − 3,3 × U (case dans Réglages).
- Potentiomètres X et Y : gains étalonnés le 17/12 (amplitudes 72 mm en X, 38 mm en Y, soit 0,088615 et 0,082988 mm par point) ; zéro : X au milieu du mouvement, Y en bas.

## Onglets

- **Accueil** : seule initialisation (port de l'Arduino, débit, simulation), moniteur série, présentation.
- **Pilotage** : commande des moteurs par le PC (voir ci-dessus), mêmes courbes que l'Acquisition (axe horizontal, vertical ou les deux).
- **Acquisition** : durée, Départ / Arrêt, 5 courbes en direct (position, vitesse moteur, position moteur, courant, tension) pour
  l'axe horizontal, vertical ou les deux, valeurs du dernier point et voyants de butée.
- **Courbes** : trajectoire XY (repère orthonormé) ou une ou plusieurs grandeurs en fonction d'une autre (cliquer pour ajouter ou retirer une ordonnée).
  Grandeurs rangées par élément (position puis vitesse). Vitesses X et Y (mm/s) = positions filtrées (Butterworth,
  Réglages « X, Y avant dérivation », ordre 2, 5 Hz par défaut) puis dérivées.
- **Export** : fichier .txt de 13 colonnes (dont les positions moteur H et V en tours) `MesureBerceBB_AAMMJJ_HH-MM-SS.txt` (virgule décimale possible pour le
  tableur), grandeurs brutes, relecture des deux formats (les anciens fichiers de 11 colonnes se relisent, positions moteur à 0).
- **Réglages** : colonnes de l'Arduino (gain, décalage, colonne de temps), sens des butées, filtres Butterworth (aller-retour ou causal).

Graphes : clic gauche et glisser pour déplacer la courbe, clic droit et glisser vers la droite pour zoomer (vers la
gauche pour dézoomer), double-clic pour la vue complète. Boutons Agrandir et PNG.

## Enregistrement des fichiers

Les fichiers (.txt, .png) s'enregistrent aussi bien dans la page servie par le relais ou ouverte en HTML autonome
(boîte « Enregistrer sous » d'Edge / Chrome, sinon téléchargement) que si la page est affichée comme artefact dans
claude.ai (capacité de téléchargement de la page). En dernier recours, le contenu texte est copié dans le presse-papiers.

## État

Testé en simulation seulement (Arduino simulé, navigateur Chrome). Format réel des trames de
l'Arduino à relever au lycée.

## Licence

BerceBBLab est un logiciel libre, distribué sous licence **GNU GPL v3** (ou toute version ultérieure). Vous pouvez l'utiliser, l'étudier, le modifier et le redistribuer, à condition de garder la même licence et de fournir le code source avec toute version modifiée. Il est fourni sans aucune garantie. Texte complet : fichier `LICENSE`.

Copyright (C) 2026 Florian Benardeau (lycée Henri Loritz, Nancy).
