# CapsuleuseLab v1.1 : acquisition et asservissement de la capsuleuse (remplace l'appli Matlab)

La v1.0 (acquisition seule) est gardée dans le sous-dossier `v1.0`.

Les fichiers .bat sont numérotés dans l'ordre d'utilisation : **01-installer** (une fois par PC), **02-Lancer_CapsuleuseLab** (usage normal), **03-Lancer_avec_fenetre** (dépannage, journal visible), **04-Simulation_sans_carte** (sans la capsuleuse), **05-construire_exe** (facultatif). **00-trouver_python.bat** est un outil : on ne le lance pas soi-même, les autres .bat l'appellent pour choisir le Python (WinPython).

Les onglets sont groupés par couleur : **Mesure** (Acquisition, Courbes, Export, en bleu) et **Asservissement** (Asservissement et son Export, en orange) : l'onglet actif prend la couleur de son groupe, avec un trait de cette couleur au-dessus.

Deux pièces :

- **CapsuleuseLab_relais.py** : petit relais Python qui parle à la carte NI USB-6008 / 6009 (pilote NI-DAQmx) et sert la page. Il ne fait aucun calcul : il lit les 4 tensions et écrit la consigne du variateur.
- **CapsuleuseLab.html** : toute l'interface et tous les calculs (tarage, sensibilités, réducteurs, filtrage, courbes, courbe perso, export .txt).

## Installation (une fois par PC)

1. Pilote **NI-DAQmx** installé (c'est déjà le cas). Dans NI MAX, vérifier le nom de la carte (en général `Dev1`).
2. **Python 3.9 ou plus récent** depuis python.org, en cochant « Add python.exe to PATH ».
   Les .bat choisissent Python ainsi : d'abord le chemin écrit dans **python_chemin.txt** (s'il existe), sinon un **WinPython** trouvé dans les dossiers habituels (`WPy*`, `WinPython*` sur C:, D:, E:, le Bureau, Documents, Téléchargements…), sinon le `python` du PATH **en écartant celui d'Inkscape**, sinon le lanceur `py`. Le Python retenu s'affiche au lancement. Pour en imposer un, créer `python_chemin.txt` avec une seule ligne, par exemple `C:\WPy64-31241\python-3.12.4.amd64\python.exe`.
3. Double-clic sur **01-installer.bat** (installe le module `nidaqmx`).

## Utilisation en TP

1. Double-clic sur **02-Lancer_CapsuleuseLab.bat** (ou **CapsuleuseLab.exe**). Le navigateur affiche l'interface sur `http://127.0.0.1:8765/`. Si tout va bien, **aucune fenêtre noire ne reste** : le relais tourne en arrière-plan. En cas de problème (Python introuvable, nidaqmx absent…), la fenêtre noire reste ouverte avec le message, ou une boîte d'alerte s'affiche. **03-Lancer_avec_fenetre.bat** garde la fenêtre noire pour suivre le journal en direct. Le journal est aussi écrit dans `%TEMP%\CapsuleuseLab_relais.log`.
2. Onglet **Accueil** : il présente les onglets et contient la seule **Initialisation** du logiciel : connexion à la carte puis, pendant 1 s, **machine à l'arrêt** : tarage des couples (même contrôle de bruit que Matlab) et **étalonnage du zéro des génératrices tachymétriques** (maneton et plateau). Seul ce zéro mesuré est utilisé (les décalages fixes −2,5 et −3,6 tr/min sont supprimés) : vitesse = (U − U0) × gain. Il est affiché en V et en tr/min, et enregistré dans le fichier des tensions brutes. Ce zéro est **remesuré automatiquement juste avant chaque essai** (Départ cycle en mesure, Départ essai en asservissement) : commande à 0 V puis 0,5 s de lecture. Si les génératrices ne sont pas nulles (machine pas encore arrêtée), le zéro précédent est conservé et un message le signale. La génératrice plateau est réglée par défaut à 1000 tr/min pour **4,6 V** (au lieu de 5,2 V), valeur recalée le 09/12/2026 pour qu'un transfert de la croix de Malte fasse 90°. Elle sert à tous les onglets.

   Onglet **Acquisition** :
   - La carte doit avoir été initialisée dans l'onglet **Accueil**.
   - Régler la **fréquence variateur** (0-50 Hz, consigne 0-5 V) et la **durée** (0-60 s).
   - **Départ cycle** : les courbes se tracent en direct (valeurs non filtrées), puis sont filtrées à la fin, comme dans Matlab.
   - **Arrêt** : coupe le cycle en cours et remet la consigne à 0 V (bouton ajouté, absent de Matlab).
- **Positions** : dans l'onglet Acquisition, le bloc « Affichage » choisit les deux courbes de gauche : vitesses en **tr/min** ou en **rad/s** (× 2π/60), ou **positions angulaires** du maneton et du plateau en **degrés** ou en **radians**. Elles sont obtenues en intégrant les vitesses (méthode des trapèzes, vitesses filtrées), avec 0 au début de l'enregistrement. Cela marche aussi pour un fichier rejoué, même déjà traité. Les **transferts du plateau** sont détectés automatiquement, avec l'angle parcouru par le plateau et par le maneton pour chacun. Un transfert complet devrait faire 90° (croix de Malte à 4 postes) : si ce n'est pas le cas, le bouton « Recaler la génératrice plateau sur 90° » corrige la tension de référence de la génératrice plateau dans Réglages. Les transferts incomplets, repris en cours ou perturbés (hors 45-135°) sont ignorés pour le recalage.
3. Onglet **Courbes** : courbe personnalisée, abscisse et ordonnée au choix (Temps, vitesses, couples, **positions**). Bloc « Unités » : vitesses en tr/min ou rad/s, positions en degrés ou radians. Exemple : position plateau en fonction de la position maneton (loi entrée-sortie de la croix de Malte). Glisser pour zoomer, double-clic pour revenir.
4. Onglet **Export** : **Sauvegarde données** écrit le .txt au même format que Matlab (en-tête, colonnes séparées par des tabulations, `%6.3f`, fins de ligne Windows). La case « Ajouter les positions » ajoute deux colonnes à droite (positions maneton et plateau en degrés) ; le fichier reste relisible. Sous Edge ou Chrome, une boîte « Enregistrer sous » s'ouvre.
   - On peut aussi exporter les **tensions brutes** : ce fichier, une fois rejoué, est recalculé avec les réglages du moment.
   - **Rejouer un fichier** : ouvre un .txt de données (ou de tensions brutes) et retrace tout. Cela marche même sans carte, et même en ouvrant directement `CapsuleuseLab.html` sans le relais.
5. Chaque graphe a un bouton **Agrandir** (équivalent des boutons « Editer ») et **PNG**.
6. Pour finir : bouton **Quitter** en haut à droite (consigne à 0 V, carte libérée). **Fermer l'onglet ou le navigateur fait la même chose** (le relais attend 5 s, pour qu'un simple rechargement de la page ne coupe pas tout). Si le navigateur est tué brutalement, le relais s'arrête seul au bout de 30 s. Relancer le .bat ou l'exe alors que le relais tourne encore rouvre simplement la page.

## Asservissement de la vitesse du maneton : boucle ouverte et boucle fermée (nouveau en v1.1)

Onglet **Asservissement**, avec la **vraie carte** uniquement (il n'y a pas de mode simulation pour l'asservissement).

- **Initialisation** : elle se fait dans l'onglet **Accueil**, case « Mode simulation » décochée (l'asservissement demande la vraie carte).

- **Type d'essai** :
  - **Boucle ouverte** : c'est de la mesure, sans correcteur. On impose la **tension du variateur** (ao0, 0-5 V soit 0-50 Hz) en échelon ou en rampe, et on relève la vitesse du maneton. Le résumé donne la vitesse finale, le **gain statique** (tr/min par V), la **constante de temps à 63 %**, le dépassement et le temps de réponse à 5 %. Fichier : `..._BO.txt`, colonne consigne en V.
  - **Boucle fermée** : on impose une **consigne de vitesse** (tr/min) et le correcteur calcule la tension du variateur.
- **Correcteur** (boucle fermée seulement) au choix, avec les notations habituelles : P, *C(p) = K* ; PI, *C(p) = K·(1 + 1/(Ti·p))* ; avance de phase, *C(p) = K·(1 + a·T·p)/(1 + T·p)* avec a > 1 (φmax et ωmax = 1/(T√a) sont affichés). K est en V par tr/min : écart en tr/min, commande du variateur en V.
- **Consigne** : échelon ou rampe (avec palier), départ à t0, durée de 0,5 à 60 s ; en V en boucle ouverte, en tr/min en boucle fermée.
- **Mesure** : génératrice du maneton (ai2), convertie avec les réglages de l'onglet Réglages et le zéro mesuré à l'initialisation, puis filtrée par un 1er ordre causal (fc réglable, 0 = sans filtre).
- **Commande** : ao0, bornée entre 0 et Umax (5 V au plus), et en boucle fermée limitée en **pente** (« Pente maxi de la commande », V/s, 0 = libre). Pour le PI, l'intégration est bloquée quand la commande est saturée ou limitée en pente (anti-emballement), et le terme intégral reste entre 0 et Umax.
- **Réglage du correcteur** : K est en V par tr/min, donc 1 tr/min d'écart donne K volts. K est limité à 5 ; un avertissement apparaît dès que K × consigne dépasse Umax (la commande resterait en butée : tout ou rien). Après un essai en **boucle ouverte** (échelon), le logiciel mémorise Ks et τ et propose un PI par compensation du pôle (Ti = τ, K = 1/Ks), applicable d'un clic. Tant que la consigne est nulle (avant t0), la commande est forcée à 0 V et le correcteur remis à zéro.
- **Commande en créneaux (pompage)** : si le correcteur demande plus vite que ce que le variateur suit (rampes d'accélération et de décélération, retards), l'intégrale s'emballe et la commande bascule entre 0 et Umax pendant que la vitesse oscille autour de la consigne. Le résumé de l'essai le signale (« Pompage »). Remèdes : régler la pente maxi sur la rampe du variateur (5 V / temps d'accélération, par exemple 3 s donnent 1,7 V/s), diminuer K, augmenter Ti, garder le filtre de mesure. Si le relais signale des points traités en retard, la commande a été appliquée en retard, ce qui déstabilise aussi la boucle.
- La boucle tourne **dans le relais Python**, à la fréquence d'échantillonnage (100 Hz), cadencée par la carte ; les correcteurs sont discrétisés par Tustin. La page sert à régler, tracer (vitesse mesurée avec la consigne en pointillés ; en boucle fermée, la **consigne de vitesse** a aussi sa propre courbe, à côté de la commande du variateur) et résumer l'essai (valeur finale, écart, dépassement, t5 %, temps passé en saturation). **Sauvegarder l'essai**, dans l'onglet **Export** placé juste après Asservissement (avec aperçu du fichier et résumé de l'essai), écrit un .txt (première ligne `%` avec les réglages, puis temps, consigne, vitesse maneton, commande, vitesse plateau, couples).
- Le moteur triphasé est piloté par son variateur : **les rampes d'accélération et de décélération du variateur limitent la dynamique** de la boucle, et la commande ne peut pas freiner (0 V minimum). Pour des essais parlants, réduire ces rampes dans le variateur si c'est possible.
- Mêmes sécurités qu'en acquisition : consigne à 0 V à la fin, sur Arrêt, sur erreur, si la page se tait 5 s, à la fermeture.
- **Non testé sur la machine** : la boucle a été vérifiée avec une carte factice (moteur du 1er ordre) et les correcteurs discrets contre SciPy, mais pas avec l'USB-6009. Premier essai : petit K, Umax réduit, main près de l'arrêt d'urgence.

## Sécurité de la consigne variateur

Le relais remet `ao0` à 0 V : en fin de cycle, sur erreur, sur Arrêt, si la page ne donne plus de nouvelles pendant 5 s au cours d'un cycle (onglet fermé, PC figé), sur Quitter, à la fermeture de l'onglet ou du navigateur, et à la fermeture de la fenêtre noire quand elle est affichée.

## Mode simulation (sans carte)

**04-Simulation_sans_carte.bat**, ou cocher « Mode simulation » avant Initialisation. Une capsuleuse fictive (croix de Malte à 4 postes) produit des tensions réalistes, au même rythme que la carte. Pratique pour préparer un TP chez soi.

## Réglages

Onglet **Réglages** : fréquence d'échantillonnage, gamme d'entrée des voies de couple et des génératrices, sensibilités des capteurs de couple (masse, g, bras, tension), seuils de bruit du tarage (couples, génératrices), génératrices (vitesse/tension, réducteur ; plus de décalage de vitesse, remplacé par le zéro mesuré à l'initialisation), filtres (ordre, fréquence de coupure, activé ou non). Le bouton « Revenir aux valeurs du programme Matlab » remet tout comme dans le code d'origine. Les réglages sont mémorisés dans le navigateur.

## Points relevés dans le code Matlab (rien n'a été changé en douce)

1. **Sensibilité du couple maneton** : le calcul `10*9.81*0.10/0.03` donne **327 N·m/V**. Le commentaire parle de 9,1 m/s² et de « 0,5 V pour 10 kg ». Avec 0,5 V on aurait 19,6 N·m/V (16,7 fois moins). La valeur du calcul est gardée par défaut, mais c'est à confirmer avec une masse connue.
2. **Décalages de vitesse** −2,5 et −3,6 tr/min en dur : supprimés, remplacés par le zéro des génératrices mesuré à l'initialisation (un ancien fichier sans zéro est relu sans correction).
3. **Test `n < 30` écrit deux fois** : le second ne servait à rien. Il n'est fait qu'une fois.
4. **Résolution du couple maneton** : avec 327 N·m/V et la gamme ±10 V (pas d'environ 1,2 mV), un pas de conversion vaut environ 0,4 N·m. Passer les voies de couple en ±1 V si le signal reste petit.

## Fabriquer un .exe (facultatif)

Sur un PC Windows équipé de Python : double-clic sur **05-construire_exe.bat**. Il produit **CapsuleuseLab.exe** (page et icône `CapsuleuseLab.ico` incluses, avec nidaqmx et ses métadonnées). Les PC de TP n'ont alors plus besoin de Python, mais toujours du pilote NI-DAQmx.

## Ce qui a été testé, et ce qui ne l'a pas été

- Testé en mode simulation : relais, interface, tarage, cycle, arrêt, sécurité « page fermée », export, relecture.
- Le filtre (Butterworth + aller-retour) donne les mêmes valeurs que `butter` / `filtfilt` (écart inférieur à 1e-14, vérifié contre SciPy qui suit le même algorithme que Matlab).
- **Pas testé avec la vraie carte USB-6009, ni sous Windows, ni le .exe.** Le code `nidaqmx` suit la documentation (4 voies différentielles cadencées par la carte, lecture par blocs de 10 points, `ao0` écrite à la demande), mais le premier essai sur la capsuleuse doit se faire en surveillant la machine.

## Dépannage

- « Carte Dev1 introuvable » : le message liste les cartes vues. Corriger le nom dans l'onglet Acquisition.
- « Pilote NI-DAQmx injoignable » : réinstaller NI-DAQmx depuis ni.com.
- « Le port 8765 est déjà utilisé » : le relais tourne déjà. La page s'ouvre quand même.
- Pastille « Relais absent » en haut : le relais s'est arrêté (Quitter, ou page fermée). Relancer 02-Lancer_CapsuleuseLab.bat ou l'exe.

**Graphes (22/12)** : clic gauche + glisser = déplacer la courbe ; clic droit + glisser vers la droite = zoom +, vers la
gauche = zoom − (autour du point cliqué) ; double-clic = vue complète.

## Licence

CapsuleuseLab est un logiciel libre, distribué sous licence **GNU GPL v3** (ou toute version ultérieure). Vous pouvez l'utiliser, l'étudier, le modifier et le redistribuer, à condition de garder la même licence et de fournir le code source avec toute version modifiée. Il est fourni sans aucune garantie. Texte complet : fichier `LICENSE`.

Copyright (C) 2026 Florian Benardeau (lycée Henri Loritz, Nancy).
