# -*- coding: utf-8 -*-
# HemomixerLab - Copyright (C) 2026 Florian Benardeau (lycée Henri Loritz, Nancy)
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program (fichier LICENSE).  If not, see <https://www.gnu.org/licenses/>.
#
# SPDX-License-Identifier: GPL-3.0-or-later
"""
Relais d'acquisition « Hemomixer » (lycée Henri Loritz, SI CPGE).

Rôle : faire le lien entre la carte NI USB-6008 / 6009 (pilote NI-DAQmx) et
l'interface HemomixerLab (page HTML ouverte dans le navigateur).

Le relais ne fait AUCUN calcul physique : il lit des valeurs brutes et commande le moteur.
Tout le traitement (conversions, vitesses, filtrage, courbes, export) est fait dans la page HTML.

Voies (programme Matlab Hemomixer_Acquisition et schéma HmxV2 du constructeur) :
  - ctr0           : impulsions du codeur du moteur d'agitation (comptage de fronts, PFI0)
  - port0/line0    : capteur infrarouge du plateau (0 = plateau proche de l'horizontale)
  - port0/line1    : tension OK (0 = automate sous tension, « !DI0.1 » du graphe d'état)
  - port0/line2:3  : capteurs IR du clamp (01 = haut, 10 = milieu, 11 = bas)
  - ai0            : tension de sortie du pont de jauge (brute, S1)
  - ai1            : tension de sortie du pont de jauge (filtrée RC, S2)
  - ai2            : image du courant du moteur du clamp
  - ai3, ai7       : tensions V clamp+ et V clamp-
  - ai4            : tension image du courant du moteur d'agitation
  - ai5            : tension du moteur d'agitation
  - ai6            : potentiomètre (inclinaison du plateau)
  - port1/line0:1  : moteur du clamp (11 = frein, 10 = descendre « MoteurClamp - », 01 = monter « + »)
  - port1/line2    : marche du moteur d'agitation (1 = marche)
  - port1/line3    : frein du moteur d'agitation (1 = freiné)
Entrées en mode référencé à la masse (RSE) par défaut : avec une USB-6008/6009, ai4 à ai7 ne
peuvent pas être lues en différentiel en même temps que ai0 à ai3.

v1.1 : automate de prélèvement (graphes d'état HEMOMIXER V2, INITIALISATION, PRELEVEMENT,
CLAMP et AGITATION) exécuté dans le relais toutes les 10 ms, avec un mode démonstration.

Mesure comme Matlab : une lecture de toutes les voies à la demande, toutes les 10 ms
(cadence logicielle), avec l'instant réel de chaque lecture.

Sécurité : le moteur est arrêté et freiné en fin d'acquisition, sur erreur, sur arrêt,
si la page ne donne plus signe de vie pendant une acquisition, et à la fermeture du relais.

Lancement :   python HemomixerLab_relais.py            (ouvre le navigateur)
Options   :   --port 8767   --simulation   --pas-de-navigateur
"""

import argparse
import atexit
import bisect
import tempfile
import json
import math
import os
import random
import sys
import threading
import time
import webbrowser
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

VERSION = "1.1"
PAGE = "HemomixerLab.html"
PORT_DEFAUT = 8767
DELAI_PAGE_MUETTE = 5.0   # s sans nouvelles de la page pendant une acquisition -> arrêt
DELAI_SANS_PAGE = 30.0    # s sans aucune requête de la page (navigateur fermé brutalement) -> arrêt
DELAI_GRACE = 5.0         # s après la fermeture de l'onglet : un rechargement de page annule l'arrêt
JOURNAL_FICHIER = os.path.join(tempfile.gettempdir(), "HemomixerLab_relais.log")
SANS_CONSOLE = sys.stdout is None   # lancé par pythonw ou exe sans console

# Ordre des voies analogiques lues : les 5 premières sont celles de la mesure (v1.0)
VOIES_AI = (0, 1, 4, 5, 6, 2, 3, 7)
NB_AI_MESURE = 5
# Sorties port1/line0:3 : (DO1.0, DO1.1, marche agitation, frein agitation)
SORTIES_SURES = (True, True, False, True)     # clamp freiné, agitation arrêtée et freinée
CLAMP_SORTIES = {"E81": (True, True), "E82": (False, True), "E83": (True, False)}   # frein, monter (+), descendre (-)

if SANS_CONSOLE:   # pythonw / exe fenêtré : la sortie va dans un fichier journal
    try:
        sys.stdout = sys.stderr = open(JOURNAL_FICHIER, "w", encoding="utf-8", buffering=1)
    except OSError:
        sys.stdout = sys.stderr = open(os.devnull, "w")

try:
    import nidaqmx
    from nidaqmx.constants import CountDirection, Edge, LineGrouping, TerminalConfiguration
    NI_DISPONIBLE = True
    NI_ERREUR = ""
except Exception as exc:  # module absent ou pilote absent
    NI_DISPONIBLE = False
    NI_ERREUR = str(exc)


def chemin_ressource(nom):
    """Chemin d'un fichier livré à côté du script (ou dans l'exe PyInstaller)."""
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, nom)


def journal(msg):
    print(time.strftime("[%H:%M:%S] ") + msg, flush=True)


def alerte(msg, bloquant=True):
    """Message à l'écran quand il n'y a pas de fenêtre noire (Windows)."""
    journal(msg)
    if not SANS_CONSOLE or os.name != "nt":
        return
    def _boite():
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, msg, "Relais HemomixerLab", 0x30 | 0x40000)
        except Exception:
            pass
    if bloquant:
        _boite()
    else:
        threading.Thread(target=_boite, daemon=True).start()


DERNIERE_REQUETE = time.monotonic()
PAGES_VUES = {}   # identifiant de page -> instant du dernier battement de cœur


def cartes_presentes():
    if not NI_DISPONIBLE:
        return []
    try:
        return [(d.name, d.product_type) for d in nidaqmx.system.System.local().devices]
    except Exception:
        return []


# ---------------------------------------------------------------------------
# Carte réelle NI (nidaqmx)
# ---------------------------------------------------------------------------
class CarteNI:
    simulation = False

    def __init__(self, carte, differentiel=False):
        if not NI_DISPONIBLE:
            raise RuntimeError(
                "Module Python nidaqmx indisponible (" + NI_ERREUR + "). "
                "Lancer « 01-installer.bat » ou : py -m pip install nidaqmx")
        try:
            noms = [(d.name, d.product_type) for d in nidaqmx.system.System.local().devices]
        except Exception as exc:
            raise RuntimeError("Pilote NI-DAQmx injoignable (installé ?) : " + str(exc).replace("\n", " "))
        if not noms:
            raise RuntimeError(f"Aucune carte NI détectée (carte « {carte} » branchée ? voir NI MAX)")
        if carte not in [n for n, _ in noms]:
            if len(noms) == 1:      # comme Matlab (première carte trouvée)
                journal(f"Carte « {carte} » absente : utilisation de {noms[0][0]} ({noms[0][1]})")
                carte = noms[0][0]
            else:
                vues = ", ".join(f"{n} ({p})" for n, p in noms)
                raise RuntimeError(f"Carte « {carte} » introuvable. Cartes vues : {vues}")
        self.carte = carte
        self.produit = dict(noms)[carte]
        self.t_ai = self.t_ct = self.t_di = self.t_do = None
        try:
            cfg = TerminalConfiguration.DIFF if differentiel else TerminalConfiguration.RSE
        except AttributeError:     # anciennes versions de nidaqmx
            cfg = TerminalConfiguration.DIFFERENTIAL if differentiel else TerminalConfiguration.RSE
        etape = "sorties port1/line0:3 (clamp, marche, frein)"
        try:
            # sorties : moteur du clamp (port1/line0:1), marche et frein du moteur d'agitation (line2, line3)
            self.t_do = nidaqmx.Task()
            self.t_do.do_channels.add_do_chan(f"{carte}/port1/line0:3",
                                              line_grouping=LineGrouping.CHAN_PER_LINE)
            if "600" in str(self.produit):   # USB-6008/6009 : sorties en collecteur ouvert par défaut
                try:
                    from nidaqmx.constants import DigitalDriveType
                    for ch in self.t_do.do_channels:
                        ch.do_output_drive_type = DigitalDriveType.ACTIVE_DRIVE
                except Exception as exc:
                    journal("Sorties en mode « active drive » impossibles : " + str(exc).replace("\n", " "))
            self.ecrire(SORTIES_SURES)
            etape = "entrées analogiques ai0 à ai7 (RSE ±10 V)"
            # entrées analogiques, lues à la demande
            self.t_ai = nidaqmx.Task()
            for k in VOIES_AI:
                self.t_ai.ai_channels.add_ai_voltage_chan(f"{carte}/ai{k}", terminal_config=cfg,
                                                          min_val=-10.0, max_val=10.0)
            etape = "entrées logiques port0/line0:3 (plateau, tension OK, clamp)"
            # capteur IR du plateau, tension OK, capteurs IR du clamp
            self.t_di = nidaqmx.Task()
            self.t_di.di_channels.add_di_chan(f"{carte}/port0/line0:3",
                                              line_grouping=LineGrouping.CHAN_PER_LINE)
            # codeur du moteur : comptage des fronts montants (PFI0)
            etape = "compteur ctr0 (codeur)"
            self.t_ct = nidaqmx.Task()
            front = Edge.FALLING if "600" in str(self.produit) else Edge.RISING
            self.t_ct.ci_channels.add_ci_count_edges_chan(f"{carte}/ctr0", edge=front, initial_count=0,
                                                          count_direction=CountDirection.COUNT_UP)
            etape = "démarrage des voies"
            self.t_ct.start()
            self.t_ai.start()
            self.t_di.start()
        except Exception as exc:
            self.fermer()
            raise RuntimeError(f"{self.produit}, {etape} : " + str(exc).replace("\n", " "))

    def ecrire(self, sorties):
        """sorties = (DO1.0, DO1.1, marche agitation, frein agitation)"""
        self.t_do.write([bool(v) for v in sorties])

    def ecrire_moteur(self, marche, frein):
        self.ecrire((True, True, marche, frein))     # clamp freiné

    def lire_tout(self):
        """Une lecture de toutes les voies : (compteur, [DI0.0..DI0.3], [U ai0, ai1, ai4, ai5, ai6, ai2, ai3, ai7])."""
        u = self.t_ai.read()
        di = self.t_di.read()
        c = self.t_ct.read()
        if not isinstance(di, list):
            di = [di]
        di = [1 if b else 0 for b in di] + [0] * (4 - len(di))
        return int(c), di[:4], [float(v) for v in u]

    def lire(self):
        """Lecture de la mesure v1.0 : (compteur, IR, [U ai0, ai1, ai4, ai5, ai6])."""
        c, di, u = self.lire_tout()
        return c, di[0], u[:NB_AI_MESURE]

    def fermer(self):
        if self.t_do is not None:
            try:
                self.ecrire(SORTIES_SURES)
            except Exception:
                pass
        for nom in ("t_ai", "t_di", "t_ct", "t_do"):
            t = getattr(self, nom, None)
            if t is not None:
                for f in (t.stop, t.close):
                    try:
                        f()
                    except Exception:
                        pass
                setattr(self, nom, None)


# ---------------------------------------------------------------------------
# Carte simulée : Hemomixer fictif, pour tester sans matériel
# ---------------------------------------------------------------------------
class CarteSimulee:
    simulation = True
    produit = "simulation (USB-6008)"
    TOPS = 16              # tops par tour moteur
    N_MAX = 50.0           # tr/min du moteur en marche (valeur fictive : 1 balancement par tour)
    AMPL = 17.9            # amplitude du plateau (°)
    POCHE = 300.0          # g : poche posée sur le plateau pendant les mesures (pas pendant le tarage)

    CLAMP_TOUR = 6.3       # s pour un tour du disque à came du clamp (mesuré le 09/12)
    # zones du disque, dans le sens « monter » (fraction de tour) -> (DI0.2, DI0.3), capteurs actifs à 0
    CLAMP_ZONES = ((0.00, 0.04, (0, 1)), (0.16, 0.22, (1, 0)), (0.65, 0.656, (1, 0)),
                   (0.656, 0.694, (0, 0)), (0.694, 0.705, (1, 0)))
    DEBIT = 75.0           # ml/min quand le robinet est ouvert et le clamp ne pince pas
    POCHE_VIDE = 40.0      # g

    def __init__(self, carte, differentiel=False):
        self.carte = carte
        self.marche = False
        self.frein = True
        self.w = 0.0          # tr/min
        self.th = 0.3         # angle moteur (tours)
        self.tops = 0.0
        self.t = time.monotonic()
        self.poche = False
        self.mode_auto = False   # automate : poche vide + liquide prélevé
        self.clamp = (True, True)
        self.phi = 0.40          # angle du disque du clamp (tours) ; haut vers 0,19, bas vers 0,675
        self.xc = 0.5            # hauteur du clamp : 0 = haut, 1 = bas
        self.robinet = False
        self.etait_bas = False
        self.vol = 0.0           # ml dans la poche

    def ecrire_moteur(self, marche, frein):
        self.ecrire((True, True, marche, frein))

    def ecrire(self, sorties):
        self._avancer()
        self.clamp = (bool(sorties[0]), bool(sorties[1]))
        self.marche, self.frein = bool(sorties[2]), bool(sorties[3])

    def _zone_clamp(self):
        f = self.phi % 1.0
        for a, b, code in self.CLAMP_ZONES:
            if a <= f < b:
                return code
        return 1, 1              # entre deux positions

    def _avancer(self):
        now = time.monotonic()
        dt = min(0.2, now - self.t)
        self.t = now
        # clamp : DO1.0 = 0 et DO1.1 = 1 -> monte ; 1 et 0 -> descend ; 1 et 1 -> freiné
        v = {(False, True): 1.0, (True, False): -1.0}.get(self.clamp, 0.0) / self.CLAMP_TOUR
        self.phi += v * dt
        self.xc = (1 - math.cos(2 * math.pi * (self.phi - 0.19))) / 2
        bas = self._zone_clamp() == (0, 0)
        if bas and not self.etait_bas:      # arrivée en bas : début (robinet ouvert) ou fin (fermé) d'un prélèvement
            self.robinet = not self.robinet
            if self.robinet:
                self.vol = 0.0               # nouvelle poche vide
        self.etait_bas = bas
        if self.mode_auto and self.robinet and self.xc < 0.88:
            self.vol += self.DEBIT / 60.0 * dt * (1 + 0.05 * math.sin(now / 3.0))
        cible = self.N_MAX if (self.marche and not self.frein) else 0.0
        tau = 0.15 if cible else (0.03 if self.frein else 0.4)
        n = max(1, int(dt / 0.001))
        for _ in range(n):
            self.w += (cible - self.w) * (dt / n) / tau
            d = self.w / 60.0 * dt / n
            self.th += d
            self.tops += d * self.TOPS

    def lire_tout(self):
        time.sleep(0.002)       # durée d'une lecture à la demande sur USB
        self._avancer()
        g = random.gauss
        phi = 2 * math.pi * self.th
        angle = self.AMPL * math.sin(phi) - 0.4
        ir = 0 if abs(angle) < 1.5 else 1
        # potentiomètre : 340° pour 5 V, pignon 16 dents / plateau 48 dents, signe −
        u_pot = 2.5 - angle * 3.0 / 68.0 + g(0, 0.002)
        acc = (self.w / 60 * 2 * math.pi) ** 2 * self.AMPL / 57.3   # effet dynamique du balancement
        charge = (self.POCHE_VIDE + self.vol) if self.mode_auto else (self.POCHE if self.poche else 0.0)
        m = charge * (1 + 0.01 * acc * math.cos(2 * phi)) \
            + (4 if self.mode_auto else 15) * math.sin(phi) * (self.w / self.N_MAX)
        u_jb = 1.9569 + m / 327.90 + g(0, 0.012)
        u_jf = 1.73415 + m / 439.65 + g(0, 0.002)
        i_ma = (60 + 25 * math.sin(phi + 0.8) + (8 if self.poche else 0)) * (abs(self.w) / self.N_MAX)
        u_i = i_ma / 19.6 + g(0, 0.01)
        u_mot = (6.0 if self.marche and not self.frein else 0.0) + g(0, 0.01)
        sens = {(False, True): 1, (True, False): -1}.get(self.clamp, 0)
        i_cl = 48 + 7 * abs(sens) + g(0, 1.5)
        u_ic = i_cl / 19.6
        u_cp = (5.4 if sens == 1 else 0.2) + g(0, 0.01)
        u_cm = (5.4 if sens == -1 else 0.2) + g(0, 0.01)
        b2, b3 = self._zone_clamp()
        di = [ir, 1, b2, b3]      # DI0.1 = 1 : tension OK (mesuré sur la machine)
        return int(math.floor(self.tops)), di, [u_jb, u_jf, u_i, u_mot, u_pot, u_ic, u_cp, u_cm]

    def lire(self):
        c, di, u = self.lire_tout()
        return c, di[0], u[:NB_AI_MESURE]

    def fermer(self):
        self.marche, self.frein = False, True
        self.clamp = (True, True)


# ---------------------------------------------------------------------------
# Automate de prélèvement (graphes d'état du dossier HmxV2_GrapheEtat)
#   graphe HEMOMIXER V2 : E1 hors tension, E2 initialisation (E21, E22), E3 défaut, E4 attente,
#                         E5 début prélèvement, E6 prélèvement (E61 à E66), E7 fin prélèvement
#   graphe CLAMP        : E81 arrêt (frein), E82 monter, E83 descendre
#   graphe AGITATION    : E91 arrêt, E92 agiter, E93 attendre la fin de l'agitation (plateau horizontal)
# Les trois graphes évoluent à chaque pas de 10 ms, dans cet ordre, à partir des mêmes entrées.
# ---------------------------------------------------------------------------
NOMS_ETATS = {
    "E1": "HORS TENSION", "E2": "INITIALISATION", "E3": "EN DÉFAUT", "E4": "ATTENTE PRÉLÈVEMENT",
    "E5": "DÉBUT PRÉLÈVEMENT", "E6": "PRÉLÈVEMENT", "E7": "FIN PRÉLÈVEMENT",
    "E21": "LANCER INIT.", "E22": "ATTENDRE FIN INIT.",
    "E61": "PHASE 1", "E62": "PHASE 2", "E63": "PHASE 3", "E64": "PHASE 4", "E65": "PHASE 5", "E66": "PHASE 6",
    "E81": "CLAMP À L'ARRÊT", "E82": "MONTER", "E83": "DESCENDRE",
    "E91": "AGITATION À L'ARRÊT", "E92": "AGITER", "E93": "ATTENDRE FIN AGITATION",
}
POS_CLAMP = {(0, 1): "haut", (1, 0): "milieu", (1, 1): "bas"}
AUTO_COLS = ("t", "c", "di", "do", "e", "es", "ec", "ea",
             "u0", "u1", "u4", "u5", "u6", "u2", "u3", "u7", "s2", "s3", "q")
AUTO_MAX_POINTS = 360000      # 1 h à 10 ms ; au-delà l'enregistrement s'arrête (l'automate continue)


def _num(etat):
    return int(etat[1:]) if etat else 0


class Automate:
    PARAM_DEFAUT = dict(
        vol_demande=100.0, vol_max=500.0, agitation=True, seuil_depart=5.0,
        duree_sans_lin=5.0, duree_lin=30.0, duree_fin_lin=9.0, duree_agit=6.0,
        coef_plasma=1.0, timeout_clamp=8.0, duree_init=4.0,
        u0_jb=1.9569, k_jb=327.90, u0_jf=1.73415, k_jf=439.65,
        tension_niveau=1, ignorer_tension=False, plateau_niveau=0,
        code_haut=2, code_milieu=1, code_bas=0,       # code des capteurs = 2 × DI0.2 + DI0.3 (mesuré : 10, 01, 00 ; 11 = entre)
        inv_clamp=False, prolong_milieu=0.0, anti_rebond=100.0,          # sens du moteur du clamp inversé ; descente prolongée après le milieu (ms)
        demo_pesee=False, demo_debit=75.0, demo_auto=False, demo_delai=3.0, demo_repeter=False)

    def __init__(self, params=None):
        self.p = dict(self.PARAM_DEFAUT)
        self.evenements = deque()
        self.t = self.t_prec = 0.0
        self.etat, self.sous, self.clamp, self.agit = "", "", "E81", "E91"
        self.t_etat = self.t_sous = self.t_clamp = self.t_agit = 0.0
        self.clamper, self.agiter = 0, 0
        self.clamp_echec = None
        self.t_milieu = None
        self.defaut, self.cause = 0, ""
        self.tare, self.nb_prel = 0.0, 0
        self.vol = self.s3 = self.debit = 0.0          # ml, ml, ml/s
        self.m_net = 0.0
        self.u_s2 = 0.0
        self.t_prel0 = None
        self.duree_prel = 0.0
        self.v_demo = 0.0
        self.hist_m2 = deque(maxlen=50)
        self.demo_cycles = 0
        self.t62 = self.v62 = 0.0
        self.reg_t, self.cum = [], [(0.0, 0.0, 0.0, 0.0)]   # sommes cumulées t, v, t², t·v
        self.di, self.sorties = [0, 0, 0, 0], SORTIES_SURES
        self.tension_ok = self.plateau_h = False
        self.arret_h = False                 # agitation arrêtée après être passée par l'horizontale
        self.pos = "?"
        self.pos_brut, self.t_brut = "", 0.0
        self.u = [0.0] * 8
        self.milieu_par_dessous = False
        self.col = {k: [] for k in AUTO_COLS}
        self.plein = False
        self.journal = deque(maxlen=200)          # changements d'état (t, graphe, état)
        self.n_journal = 0
        self.regler(params or {})
        self.aller("E1")

    # ---- paramètres et événements venant de la page ----
    def regler(self, params):
        avant = bool(self.p.get("demo_auto"))
        for k, v in (params or {}).items():
            if k in self.PARAM_DEFAUT:
                d = self.PARAM_DEFAUT[k]
                self.p[k] = bool(v) if isinstance(d, bool) else (int(v) if isinstance(d, int) else float(v))
        if self.p["demo_auto"] and not avant:
            self.demo_cycles = 0

    def evenement(self, ev):
        self.evenements.append(str(ev))

    def _noter(self, graphe, etat):
        self.journal.append((round(self.t, 3), graphe, etat))
        self.n_journal += 1

    # ---- commandes internes ----
    def commander_clamp(self, cible):
        if cible != self.clamper:
            self.clamp_echec = None
        self.clamper = cible

    def signaler_defaut(self, cause):
        self.defaut = 1
        self.cause = cause
        journal("Défaut : " + cause)

    # ---- graphe principal ----
    def aller(self, nouveau):
        e = self.etat
        # actions de sortie
        if e == "E3":
            self.defaut, self.cause = 0, ""
        elif e == "E5":
            if self.hist_m2:
                self.tare = sum(self.hist_m2) / len(self.hist_m2)
            self.v_demo = 0.0
        elif e == "E6":
            if self.sous == "E66":
                self.nb_prel += 1
            self.sous = ""
        elif e == "E7":
            self.commander_clamp("haut")
        elif e == "E2":
            self.sous = ""
        self.etat, self.t_etat = nouveau, self.t
        self._noter("p", nouveau)
        # actions d'entrée
        if nouveau in ("E1", "E3"):
            self.agiter = 0
            self.commander_clamp(0)
        elif nouveau == "E2":
            self.aller_sous("E21")
        elif nouveau == "E4":
            self.agiter = 0
        elif nouveau == "E5":
            self.commander_clamp("bas")
            self.raz_prelevement()
        elif nouveau == "E6":
            self.t_prel0 = self.t
            self.aller_sous("E61")

    def aller_sous(self, nouveau):
        self.sous, self.t_sous = nouveau, self.t
        self._noter("s", nouveau)
        if nouveau == "E21":
            self.arret_h = False
            self.commander_clamp("haut")
            self.agiter = 1
        elif nouveau == "E22":
            self.agiter = 0
        elif nouveau == "E61":
            self.commander_clamp("milieu")
        elif nouveau == "E62":
            if self.p["agitation"]:
                self.agiter = 1
            self.t62, self.v62 = self.t, self.vol
            self.reg_t, self.cum = [], [(0.0, 0.0, 0.0, 0.0)]
        elif nouveau == "E65":
            self.agiter = 0
        elif nouveau == "E66":
            self.commander_clamp("bas")

    def raz_prelevement(self):
        self.s3 = self.debit = 0.0
        self.duree_prel = 0.0
        self.t_prel0 = None
        self.v_demo = 0.0
        self.reg_t, self.cum = [], [(0.0, 0.0, 0.0, 0.0)]

    # ---- régression linéaire (moindres carrés) de S2 sur une fenêtre de temps ----
    def _reg_ajouter(self, v):
        x = self.t - self.t62
        st, sv, stt, stv = self.cum[-1]
        self.reg_t.append(x)
        self.cum.append((st + x, sv + v, stt + x * x, stv + x * v))

    def _regression(self, fenetre):
        n_tot = len(self.reg_t)
        if n_tot < 3:
            return self.vol, self.debit
        x_now = self.t - self.t62
        i = 0 if fenetre is None else bisect.bisect_left(self.reg_t, x_now - fenetre)
        n = n_tot - i
        if n < 3:
            return self.vol, self.debit
        a0, b0 = self.cum[i], self.cum[n_tot]
        st, sv, stt, stv = (b0[k] - a0[k] for k in range(4))
        den = n * stt - st * st
        if den <= 1e-12:
            return self.vol, self.debit
        a = (n * stv - st * sv) / den
        b = (sv - a * st) / n
        return a * x_now + b, a

    def _prelevement(self):
        p, s = self.p, self.sous
        d = self.t - self.t_sous
        self.duree_prel = self.t - self.t_prel0
        if s in ("E62", "E63", "E64", "E65"):
            self._reg_ajouter(self.vol)
        if s in ("E61", "E62"):
            self.s3 = self.vol
            dt = self.t - self.t62
            self.debit = (self.vol - self.v62) / dt if (s == "E62" and dt > 1.0) else self.debit
        elif s == "E63":
            self.s3, self.debit = self._regression(None)
        elif s == "E64":
            self.s3, self.debit = self._regression(p["duree_lin"])
        elif s == "E65":
            self.s3, self.debit = self._regression(p["duree_fin_lin"])
        # transitions
        if s in ("E62", "E63", "E64") and self.s3 >= p["vol_demande"]:
            self.aller_sous("E65")         # sécurité ajoutée : volume déjà atteint (petit volume ou gros débit)
            return
        if s == "E61":
            if self.s3 > p["seuil_depart"] and self.pos == "milieu":
                self.aller_sous("E62")
        elif s == "E62":
            if d >= p["duree_sans_lin"]:
                self.aller_sous("E63")
        elif s == "E63":
            if d >= p["duree_lin"] - p["duree_sans_lin"]:
                self.aller_sous("E64")
        elif s == "E64":
            reste = p["vol_demande"] - self.s3
            if self.debit > 1e-6 and reste / self.debit < p["duree_agit"] + p["duree_fin_lin"]:
                self.aller_sous("E65")
        elif s == "E65":
            if self.s3 >= p["vol_demande"]:
                self.aller_sous("E66")
        elif s == "E66":
            if self.pos == "bas":
                self.aller("E7")          # sortie S1

    def _principal(self, ev):
        e = self.etat
        if not self.tension_ok:
            if e != "E1":
                self.aller("E1")
            return
        if e == "E1":
            self.aller("E2")
        elif e == "E2":
            if self.sous == "E21":
                if self.t - self.t_sous >= self.p["duree_init"]:
                    self.aller_sous("E22")
            elif self.sous == "E22":
                if self.defaut:
                    self.aller("E3")      # sortie S2
                # l'horizontale a été vue au moment du freinage (E93 -> E91) : le plateau peut s'arrêter
                # un peu plus loin, hors de la zone du capteur IR, sans bloquer l'initialisation
                elif self.pos == "haut" and self.agit == "E91" and (self.plateau_h or self.arret_h):
                    self.aller("E4")      # sortie S1
        elif e == "E3":
            if "lancer" in ev:
                self.aller("E2")
        elif e == "E4":
            if self.defaut:
                self.aller("E3")
            elif "lancer" in ev:
                self.aller("E5")
        elif e == "E5":
            if self.defaut:
                self.aller("E3")
            elif "arret" in ev:
                self.aller("E4")
            elif "lancer" in ev and self.pos == "bas":
                self.aller("E6")
        elif e == "E6":
            if "arret" in ev:
                self.aller("E7")          # sortie S2
            elif self.defaut:
                self.aller("E3")          # sortie S3
            else:
                self._prelevement()
        elif e == "E7":
            if "arret" in ev:
                self.aller("E4")

    # ---- graphe CLAMP ----
    def _clamp(self):
        cmd, pos, s = self.clamper, self.pos, self.clamp
        nouveau = s
        if s == "E81":
            if cmd and (cmd == self.clamp_echec or (cmd == "milieu" and self.clamp_echec == "milieu_ok")):
                pass                       # pas de nouvel essai automatique après un défaut
            elif cmd == "haut" and pos != "haut":
                nouveau = "E82"
            elif cmd == "milieu" and pos != "milieu":
                nouveau = "E82" if pos == "bas" else "E83"
            elif cmd == "bas" and pos != "bas":
                nouveau = "E83"
        else:
            autorises = ("haut", "milieu") if s == "E82" else ("milieu", "bas")
            prolonger = s == "E83" and cmd == "milieu" and self.p["prolong_milieu"] > 0
            if prolonger and (cmd == pos or self.t_milieu is not None):
                if self.t_milieu is None:
                    self.t_milieu = self.t
                if (self.t - self.t_milieu) * 1000.0 >= self.p["prolong_milieu"]:
                    nouveau = "E81"        # milieu vu, descente prolongée du temps réglé
                    self.clamp_echec = "milieu_ok"   # considéré atteint : pas de nouvelle correction
            elif s == "E82" and cmd == "milieu" and pos == "milieu" and self.p["prolong_milieu"] > 0:
                nouveau = "E83"            # milieu atteint par le bas : on redescend du temps réglé
                self.milieu_par_dessous = True
            elif cmd == pos or cmd not in autorises:
                nouveau = "E81"            # position atteinte, ou commande retirée
            elif self.t - self.t_clamp > self.p["timeout_clamp"]:
                self.signaler_defaut(f"clamp : position « {cmd} » non atteinte en {self.p['timeout_clamp']:g} s")
                self.clamp_echec = cmd
                nouveau = "E81"
        if nouveau != s:
            self.clamp, self.t_clamp = nouveau, self.t
            self.t_milieu = self.t if self.milieu_par_dessous else None
            self.milieu_par_dessous = False
            self._noter("c", nouveau)

    # ---- graphe AGITATION ----
    def _agitation(self):
        s, nouveau = self.agit, self.agit
        if s == "E91":
            if self.agiter:
                nouveau = "E92"
        elif s == "E92":
            if not self.agiter:
                nouveau = "E93"
        elif s == "E93":
            if self.plateau_h:
                nouveau = "E91"
                self.arret_h = True
            elif self.agiter:
                nouveau = "E92"
            elif self.t - self.t_agit > self.p["duree_agit"]:
                self.signaler_defaut(f"agitation : plateau non revenu à l'horizontale en {self.p['duree_agit']:g} s")
                nouveau = "E91"
        if nouveau != s:
            self.agit, self.t_agit = nouveau, self.t
            self._noter("a", nouveau)

    # ---- un pas de l'automate ----
    def pas(self, t, c, di, u):
        p = self.p
        dt = max(0.0, t - self.t_prec)
        self.t_prec = self.t = t
        self.di = di
        self.u = list(u)
        self.tension_ok = bool(p["ignorer_tension"]) or di[1] == int(p["tension_niveau"])
        self.plateau_h = di[0] == int(p["plateau_niveau"])
        # position du clamp : un code n'est retenu que s'il est stable pendant l'anti-rebond (100 ms par défaut),
        # car en passant d'un capteur à l'autre les deux capteurs ne basculent pas au même instant
        code = 2 * di[2] + di[3]
        brut = {int(p["code_haut"]): "haut", int(p["code_milieu"]): "milieu", int(p["code_bas"]): "bas"}.get(code, "entre")
        if brut != self.pos_brut:
            self.pos_brut, self.t_brut = brut, t
        if (t - self.t_brut) * 1000.0 + 5.0 >= p["anti_rebond"] or self.pos == "?":
            self.pos = brut
        # pesée : S2 = sortie filtrée de la jauge (ai1)
        self.u_s2 = u[1]
        m2 = (u[1] - p["u0_jf"]) * p["k_jf"]
        self.hist_m2.append(m2)
        coef = p["coef_plasma"] if p["coef_plasma"] > 0 else 1.0
        if p["demo_pesee"]:
            if self.etat == "E6" and self.pos != "bas":
                self.v_demo += p["demo_debit"] / 60.0 * dt
            perturb = 3.0 * math.sin(2 * math.pi * t / 1.2) if self.agit in ("E92", "E93") else 0.0
            self.vol = self.v_demo + perturb + random.gauss(0, 0.25)
            self.m_net = self.vol * coef
        else:
            self.m_net = m2 - self.tare
            self.vol = self.m_net / coef
        # événements de la page (et de la démonstration automatique)
        ev = set()
        while self.evenements:
            ev.add(self.evenements.popleft())
        if p["demo_auto"]:
            d = t - self.t_etat
            if self.etat == "E4" and d >= p["demo_delai"] and (p["demo_repeter"] or self.demo_cycles == 0):
                ev.add("lancer")
            elif self.etat == "E5" and d >= p["demo_delai"] and self.pos == "bas":
                ev.add("lancer")
            elif self.etat == "E7" and d >= p["demo_delai"]:
                ev.add("arret")
                self.demo_cycles += 1
        if self.etat in ("E3", "E4"):     # commandes manuelles des actionneurs
            for cmd in ("haut", "milieu", "bas"):
                if "clamp_" + cmd in ev:
                    self.commander_clamp(cmd)
            if "clamp_stop" in ev:
                self.commander_clamp(0)
            if "agit_on" in ev:
                self.agiter = 1
            if "agit_off" in ev:
                self.agiter = 0
        self._principal(ev)
        self._clamp()
        self._agitation()
        ag = self.agit in ("E92", "E93")
        sc = self.clamp
        if p["inv_clamp"] and sc != "E81":
            sc = "E83" if sc == "E82" else "E82"      # pont en H câblé à l'envers
        self.sorties = CLAMP_SORTIES[sc] + (ag, not ag)
        self._enregistrer(c, di, u)
        return self.sorties

    def _enregistrer(self, c, di, u):
        if self.plein:
            return
        if len(self.col["t"]) >= AUTO_MAX_POINTS:
            self.plein = True
            journal("Enregistrement de l'automate plein : arrêt de l'enregistrement (l'automate continue)")
            return
        do = sum(int(b) << k for k, b in enumerate(self.sorties))
        dw = sum(int(b) << k for k, b in enumerate(di))
        vals = (round(self.t, 4), c, dw, do, _num(self.etat), _num(self.sous), _num(self.clamp), _num(self.agit),
                *[round(v, 5) for v in u], round(self.vol, 3), round(self.s3, 3), round(self.debit * 60.0, 3))
        for k, v in zip(AUTO_COLS, vals):
            self.col[k].append(v)

    def instantane(self):
        return {
            "etat": self.etat, "sous": self.sous, "clamp": self.clamp, "agit": self.agit,
            "noms": {k: NOMS_ETATS.get(v, "") for k, v in
                     (("etat", self.etat), ("sous", self.sous), ("clamp", self.clamp), ("agit", self.agit))},
            "clamper": self.clamper or "", "agiter": self.agiter, "defaut": self.defaut, "cause": self.cause,
            "tension_ok": self.tension_ok, "plateau_h": self.plateau_h, "pos": self.pos,
            "di": self.di, "do": [int(b) for b in self.sorties], "u": [round(x, 4) for x in self.u],
            "vol": self.vol, "s3": self.s3, "debit": self.debit * 60.0, "duree": self.duree_prel,
            "tare": self.tare, "m_net": self.m_net, "u_s2": self.u_s2, "nb_prel": self.nb_prel,
            "vol_demande": self.p["vol_demande"], "t": self.t, "d_etat": self.t - self.t_etat,
            "d_sous": self.t - self.t_sous if self.sous else 0.0, "d_clamp": self.t - self.t_clamp,
            "d_agit": self.t - self.t_agit, "plein": self.plein, "demo_cycles": self.demo_cycles,
            "params": self.p, "n_journal": self.n_journal, "journal": list(self.journal)[-30:],
        }


# ---------------------------------------------------------------------------
# Gestion de l'acquisition (un seul client : la page)
#   données renvoyées à la page : [t (s), compteur (tops), IR, U ai0, U ai1, U ai4, U ai5, U ai6]
# ---------------------------------------------------------------------------
NB_COLS = 3 + NB_AI_MESURE


class Relais:
    def __init__(self, simulation_forcee=False):
        self.verrou = threading.RLock()
        self.carte = None
        self.simulation_forcee = simulation_forcee
        self.etat = "attente"        # attente | en_cours | termine | arrete | erreur
        self.tache = ""              # mesure | etalonnage | tarage | horizontale
        self.message = ""
        self.resultat = {}
        self.donnees = [[] for _ in range(NB_COLS)]
        self.duree = 0.0
        self.stop_demande = threading.Event()
        self.fil = None
        self.dernier_signe = time.monotonic()
        self.auto = None             # automate de prélèvement (v1.1)

    def initialiser(self, carte="Dev1", simulation=False, differentiel=False):
        self.arreter("Réinitialisation")
        with self.verrou:
            self.fermer()
            self.etat, self.message, self.tache = "attente", "", ""
            cls = CarteSimulee if (simulation or self.simulation_forcee) else CarteNI
            self.carte = cls(carte, differentiel)
            journal(f"Carte initialisée : {self.carte.carte} ({self.carte.produit})")
            return {"simulation": self.carte.simulation, "carte": self.carte.carte, "produit": self.carte.produit}

    def exiger_carte(self):
        if self.carte is None:
            raise RuntimeError("Veuillez d'abord initialiser la carte")

    def exiger_libre(self):
        self.exiger_carte()
        if self.etat == "en_cours":
            raise RuntimeError("Une opération est déjà en cours")

    def moteur(self, marche):
        with self.verrou:
            self.exiger_libre()
            self.carte.ecrire_moteur(bool(marche), not marche)

    def lire(self, duree, periode):
        """Lecture courte, moteur arrêté (vérification à l'initialisation)."""
        with self.verrou:
            self.exiger_libre()
            cols = [[] for _ in range(NB_COLS)]
            t0 = time.perf_counter()
            k = 0
            while True:
                cible = t0 + k * periode
                while time.perf_counter() < cible:
                    time.sleep(0.0005)
                t = time.perf_counter() - t0
                if t > duree:
                    break
                c, ir, u = self.carte.lire()
                for col, v in zip(cols, [t, c, ir] + u):
                    col.append(v)
                k += 1
            return {"donnees": cols}

    # ---- lancement d'une tâche en arrière-plan (mesure ou procédure moteur) ----
    def _lancer(self, tache, cible, *args):
        with self.verrou:
            self.exiger_libre()
            self.donnees = [[] for _ in range(NB_COLS)]
            self.tache, self.message, self.resultat = tache, "", {}
            self.stop_demande.clear()
            self.dernier_signe = time.monotonic()
            self.etat = "en_cours"
            self.fil = threading.Thread(target=self._executer, args=(cible,) + args, daemon=True)
            self.fil.start()

    def _executer(self, cible, *args):
        try:
            cible(*args)
            fin = "arrete" if self.stop_demande.is_set() else "termine"
        except Exception as exc:
            self.message = str(exc).replace("\n", " ")
            fin = "erreur"
            journal("Erreur : " + self.message)
        finally:
            self._moteur_arret()
        with self.verrou:
            self.etat = fin
        journal(f"Fin {self.tache} ({fin}) : {len(self.donnees[0])} points")

    def _surveiller(self):
        if self.stop_demande.is_set():
            return False
        if time.monotonic() - self.dernier_signe > DELAI_PAGE_MUETTE:
            self.message = "Page fermée ou figée : opération arrêtée par sécurité"
            self.stop_demande.set()
            return False
        return True

    def _moteur_arret(self):
        """Moteur arrêté et freiné, comme outputSingleScan(s, [0 1]) dans Matlab ; clamp freiné."""
        try:
            if self.carte is not None:
                self.carte.ecrire(SORTIES_SURES)
        except Exception as exc:
            journal("Impossible d'arrêter le moteur : " + str(exc))

    # ---- mesure ----
    def mesure(self, duree, periode, mise_en_route, delai=0.0):
        duree, periode, mise_en_route = float(duree), float(periode), max(0.0, float(mise_en_route))
        delai = max(0.0, float(delai))
        if delai >= duree:
            raise RuntimeError("Le délai avant le départ du moteur doit être plus court que la durée de la mesure")
        if not (0.001 <= periode <= 1.0):
            raise RuntimeError("Période d'échantillonnage entre 1 et 1000 ms")
        if duree < 10 * periode:
            raise RuntimeError("Durée trop courte")
        self.duree = duree
        self._lancer("mesure", self._boucle_mesure, duree, periode, mise_en_route, delai)
        journal(f"Départ mesure : {duree:g} s, période {periode * 1000:g} ms, moteur à t = {delai:g} s")

    def _boucle_mesure(self, duree, periode, mise_en_route, delai=0.0):
        if getattr(self.carte, "simulation", False):
            self.carte.poche = True
        moteur = delai <= 0
        if moteur:
            self.carte.ecrire_moteur(True, False)      # marche, frein relâché
            # lectures « dans le vide » pendant la mise en route (Matlab : 0,6 s, pic au démarrage)
            t0 = time.perf_counter()
            while time.perf_counter() - t0 < mise_en_route:
                if not self._surveiller():
                    return
                self.carte.lire()
        else:
            self.carte.ecrire_moteur(False, True)      # mesure au repos, moteur freiné jusqu'au délai
        t0 = time.perf_counter()
        k = 1
        while True:
            if not self._surveiller():
                return
            cible = t0 + k * periode
            while True:
                reste = cible - time.perf_counter()
                if reste <= 0:
                    break
                if reste > 0.003:
                    time.sleep(reste - 0.002)
            t = time.perf_counter() - t0
            if not moteur and t >= delai:
                self.carte.ecrire_moteur(True, False)  # départ du moteur après le délai
                moteur = True
            c, ir, u = self.carte.lire()
            with self.verrou:
                for col, v in zip(self.donnees, [t, c, ir] + u):
                    col.append(v)
            if t >= duree:
                break
            k += 1
            # si une lecture a pris du retard, on repart du point suivant (comme la boucle Matlab)
            if time.perf_counter() - t0 > k * periode + periode:
                k = int((time.perf_counter() - t0) / periode) + 1

    # ---- procédures moteur (initialisation, tarage, remise à l'horizontale) ----
    def procedure(self, type_proc, delai_max):
        if type_proc not in ("etalonnage", "tarage", "horizontale"):
            raise RuntimeError("Procédure inconnue")
        self._lancer(type_proc, self._procedure, type_proc, float(delai_max))
        journal("Départ procédure : " + type_proc)

    def _lire_proc(self, t_depart, delai_max, garder):
        if not self._surveiller():
            raise _Interrompu()
        if time.perf_counter() - t_depart > delai_max:
            raise RuntimeError(f"Le capteur infrarouge du plateau n'a pas changé d'état en {delai_max:g} s "
                               "(moteur, capteur IR sur port0/line0 ?) : moteur arrêté")
        c, ir, u = self.carte.lire()
        if garder:
            with self.verrou:
                for col, v in zip(self.donnees, [time.perf_counter() - t_depart, c, ir] + u):
                    col.append(v)
        time.sleep(0.001)
        return ir, u

    def _procedure(self, type_proc, delai_max):
        if getattr(self.carte, "simulation", False):
            self.carte.poche = False                 # tarage : plateau seul
        t0 = time.perf_counter()
        jb, jf = [], []
        try:
            self.carte.ecrire_moteur(True, False)
            if type_proc == "etalonnage":
                # comme InitaliserCarte : un balancement complet, tarage pendant le balancement,
                # tension du potentiomètre relevée quand le plateau revient à l'horizontale
                for _ in range(2):
                    ir, u = self._lire_proc(t0, delai_max, False)
                    while ir == 0:
                        ir, u = self._lire_proc(t0, delai_max, False)
                    while ir == 1:
                        ir, u = self._lire_proc(t0, delai_max, True)
                        if ir == 1:
                            jb.append(u[0]); jf.append(u[1])
                u_pot0 = u[4]
            else:
                # comme TarerBalance / Remise à l'horizontale : sortir de la zone horizontale,
                # puis tourner jusqu'au retour à l'horizontale
                ir, u = self._lire_proc(t0, delai_max, False)
                if ir == 0:
                    t1 = time.perf_counter()
                    while time.perf_counter() - t1 < 1.0:
                        self._lire_proc(t0, delai_max, False)
                ir, u = self._lire_proc(t0, delai_max, False)
                while ir == 1:
                    ir, u = self._lire_proc(t0, delai_max, type_proc == "tarage")
                    if ir == 1:
                        jb.append(u[0]); jf.append(u[1])
                u_pot0 = u[4]
        except _Interrompu:
            return
        finally:
            self._moteur_arret()
        # position réelle du plateau une fois immobile (il dépasse l'horizontale après le freinage et peut
        # encore bouger un moment) : potentiomètre sans dérive sur 0,5 s (≈ 0,07°), 5 s au plus
        u_repos, t_repos, hist = u_pot0, 0.0, []
        try:
            t1 = time.perf_counter()
            while time.perf_counter() - t1 < 5.0:
                hist.append(self.carte.lire()[2][4])
                hist = hist[-25:]
                if len(hist) == 25 and abs(sum(hist[:12]) - sum(hist[13:])) / 12 < 0.003:
                    break                  # plus de dérive (moyennes des deux demi-fenêtres à 3 mV près)
                time.sleep(0.02)
            u_repos, t_repos = sum(hist[-25:]) / len(hist[-25:]), time.perf_counter() - t1
        except Exception:
            pass
        res = {"u_pot_horizontal": u_pot0, "u_pot_repos": u_repos, "t_repos": t_repos, "duree": time.perf_counter() - t0}
        if type_proc != "horizontale":
            if not jb:
                raise RuntimeError("Aucune mesure pendant le balancement : tarage impossible")
            res.update({"zero_brute": sum(jb) / len(jb), "zero_filtre": sum(jf) / len(jf), "n": len(jb)})
        self.resultat = res

    # ---- automate de prélèvement ----
    def automate(self, params, periode):
        periode = float(periode)
        if not (0.002 <= periode <= 0.1):
            raise RuntimeError("Période de l'automate entre 2 et 100 ms")
        with self.verrou:
            self.exiger_libre()
            self.auto = Automate(params)
        self._lancer("automate", self._boucle_automate, periode)
        journal(f"Départ automate (période {periode * 1000:g} ms)")

    def _boucle_automate(self, periode):
        a = self.auto
        simu = getattr(self.carte, "simulation", False)
        if simu:
            self.carte.mode_auto = True
        sorties = None
        try:
            t0 = time.perf_counter()
            k = 1
            while self._surveiller():
                cible = t0 + k * periode
                while True:
                    reste = cible - time.perf_counter()
                    if reste <= 0:
                        break
                    if reste > 0.003:
                        time.sleep(reste - 0.002)
                t = time.perf_counter() - t0
                c, di, u = self.carte.lire_tout()
                with self.verrou:
                    out = a.pas(t, c, di, u)
                if out != sorties:
                    self.carte.ecrire(out)
                    sorties = out
                k += 1
                if time.perf_counter() - t0 > k * periode + periode:
                    k = int((time.perf_counter() - t0) / periode) + 1
        finally:
            if simu:
                self.carte.mode_auto = False

    def automate_evenement(self, ev):
        if self.auto is None or self.tache != "automate" or self.etat != "en_cours":
            raise RuntimeError("L'automate n'est pas démarré")
        self.auto.evenement(ev)

    def automate_params(self, params):
        with self.verrou:
            if self.auto is not None:
                self.auto.regler(params)

    def automate_nouvelles(self, depuis):
        with self.verrou:
            self.dernier_signe = time.monotonic()
            r = {"etat": self.etat, "tache": self.tache, "message": self.message}
            a = self.auto
            if a is None:
                return dict(r, inst=None, total=0, donnees={})
            depuis = max(0, int(depuis))
            return dict(r, inst=a.instantane(), total=len(a.col["t"]),
                        donnees={k: v[depuis:] for k, v in a.col.items()})

    def nouvelles(self, depuis):
        with self.verrou:
            self.dernier_signe = time.monotonic()
            depuis = max(0, int(depuis))
            return {
                "etat": self.etat,
                "tache": self.tache,
                "message": self.message,
                "resultat": self.resultat,
                "total": len(self.donnees[0]),
                "duree": self.duree,
                "donnees": [c[depuis:] for c in self.donnees] if self.tache == "mesure" else [],
            }

    def arreter(self, motif="Arrêt demandé"):
        self.stop_demande.set()
        fil = self.fil
        if fil is not None and fil.is_alive() and fil is not threading.current_thread():
            fil.join(timeout=3.0)
        self._moteur_arret()
        if self.etat == "en_cours":
            self.etat = "arrete"
        self.message = self.message or motif

    def fermer(self):
        if self.carte is not None:
            try:
                self.carte.fermer()
            except Exception:
                pass
            self.carte = None


class _Interrompu(Exception):
    pass


RELAIS = None
SERVEUR = None


# ---------------------------------------------------------------------------
# Serveur HTTP local (127.0.0.1 uniquement)
# ---------------------------------------------------------------------------
class Gestionnaire(BaseHTTPRequestHandler):
    server_version = "HemomixerRelais/" + VERSION

    def log_message(self, fmt, *args):  # journal silencieux (les requêtes sont fréquentes)
        pass

    def _hote_local(self):
        hote = (self.headers.get("Host") or "").split(":")[0].lower()
        return hote in ("127.0.0.1", "localhost")

    def _repondre(self, code, corps, type_mime="application/json; charset=utf-8"):
        if isinstance(corps, (dict, list)):
            corps = json.dumps(corps).encode("utf-8")
        elif isinstance(corps, str):
            corps = corps.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", type_mime)
        self.send_header("Content-Length", str(len(corps)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(corps)

    def do_GET(self):
        global DERNIERE_REQUETE
        DERNIERE_REQUETE = time.monotonic()
        if not self._hote_local():
            return self._repondre(403, {"ok": False, "erreur": "Hôte refusé"})
        url = urlparse(self.path)
        if url.path in ("/", "/index.html", "/" + PAGE):
            try:
                with open(chemin_ressource(PAGE), "rb") as f:
                    return self._repondre(200, f.read(), "text/html; charset=utf-8")
            except OSError:
                return self._repondre(404, "Page " + PAGE + " introuvable", "text/plain; charset=utf-8")
        if url.path == "/api/etat":
            return self._repondre(200, {
                "ok": True, "version": VERSION, "ni": NI_DISPONIBLE, "ni_erreur": NI_ERREUR,
                "cartes": cartes_presentes(), "simulation_forcee": RELAIS.simulation_forcee,
                "initialisee": RELAIS.carte is not None,
                "simulation": bool(RELAIS.carte and RELAIS.carte.simulation),
                "etat": RELAIS.etat, "tache": RELAIS.tache})
        if url.path == "/api/ping":    # battement de cœur de la page (toutes les 2 s)
            ident = parse_qs(url.query).get("id", [""])[0][:40]
            if ident:
                PAGES_VUES[ident] = time.monotonic()
            return self._repondre(200, {"ok": True})
        if url.path == "/api/automate":
            q = parse_qs(url.query)
            return self._repondre(200, dict(ok=True, **RELAIS.automate_nouvelles(q.get("depuis", ["0"])[0])))
        if url.path == "/api/donnees":
            q = parse_qs(url.query)
            return self._repondre(200, dict(ok=True, **RELAIS.nouvelles(q.get("depuis", ["0"])[0])))
        return self._repondre(404, {"ok": False, "erreur": "Inconnu"})

    def do_POST(self):
        global DERNIERE_REQUETE
        DERNIERE_REQUETE = time.monotonic()
        # JSON obligatoire + hôte local : une page web tierce ne peut pas piloter la carte
        if not self._hote_local() or "application/json" not in (self.headers.get("Content-Type") or ""):
            return self._repondre(403, {"ok": False, "erreur": "Requête refusée"})
        try:
            n = int(self.headers.get("Content-Length") or 0)
            p = json.loads(self.rfile.read(n) or b"{}")
        except Exception:
            return self._repondre(400, {"ok": False, "erreur": "JSON invalide"})
        chemin = urlparse(self.path).path
        try:
            if chemin == "/api/init":
                r = RELAIS.initialiser(str(p.get("carte", "Dev1")).strip() or "Dev1",
                                       bool(p.get("simulation", False)), bool(p.get("differentiel", False)))
                return self._repondre(200, dict(ok=True, **r))
            if chemin == "/api/moteur":
                RELAIS.moteur(bool(p.get("marche", False)))
                return self._repondre(200, {"ok": True})
            if chemin == "/api/lire":
                return self._repondre(200, dict(ok=True, **RELAIS.lire(float(p.get("duree", 0.5)),
                                                                       float(p.get("periode", 0.01)))))
            if chemin == "/api/mesure":
                RELAIS.mesure(p.get("duree", 4.0), p.get("periode", 0.01), p.get("mise_en_route", 0.0), p.get("delai", 0.0))
                return self._repondre(200, {"ok": True})
            if chemin == "/api/procedure":
                RELAIS.procedure(str(p.get("type", "")), p.get("delai_max", 20.0))
                return self._repondre(200, {"ok": True})
            if chemin == "/api/automate":
                RELAIS.automate(p.get("params") or {}, p.get("periode", 0.01))
                return self._repondre(200, {"ok": True})
            if chemin == "/api/automate/evenement":
                RELAIS.automate_evenement(str(p.get("ev", "")))
                return self._repondre(200, {"ok": True})
            if chemin == "/api/automate/params":
                RELAIS.automate_params(p.get("params") or {})
                return self._repondre(200, {"ok": True})
            if chemin == "/api/arret":
                RELAIS.arreter(str(p.get("motif", "Arrêt demandé")))
                return self._repondre(200, {"ok": True})
            if chemin == "/api/au_revoir":   # onglet ou navigateur fermé
                RELAIS.arreter("Page fermée")
                ident = str(p.get("id", ""))[:40]
                PAGES_VUES.pop(ident, None)
                threading.Thread(target=quitter_si_page_absente, args=(time.monotonic(), ident),
                                 daemon=True).start()
                return self._repondre(200, {"ok": True})
            if chemin == "/api/quitter":
                self._repondre(200, {"ok": True})
                threading.Thread(target=quitter, daemon=True).start()
                return None
            return self._repondre(404, {"ok": False, "erreur": "Inconnu"})
        except Exception as exc:
            msg = str(exc).replace("\n", " ")
            journal("Erreur : " + msg)
            return self._repondre(200, {"ok": False, "erreur": msg})


_deja_ferme = False


def fermeture_propre():
    global _deja_ferme
    if _deja_ferme or RELAIS is None:
        return
    _deja_ferme = True
    try:
        RELAIS.arreter("Fermeture du relais")
        RELAIS.fermer()
        journal("Moteur arrêté et freiné, carte libérée.")
    except Exception:
        pass


def quitter():
    time.sleep(0.3)
    fermeture_propre()
    if SERVEUR is not None:
        SERVEUR.shutdown()


def capter_fermeture_console():
    """Windows : arrête le moteur si l'on ferme la fenêtre noire avec la croix."""
    if os.name != "nt":
        return
    try:
        import ctypes
        GESTIONNAIRE = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_uint)

        def _sur_evenement(_type):
            fermeture_propre()
            return False

        capter_fermeture_console._ref = GESTIONNAIRE(_sur_evenement)  # garder une référence
        ctypes.windll.kernel32.SetConsoleCtrlHandler(capter_fermeture_console._ref, True)
    except Exception:
        pass


def quitter_si_page_absente(t_fermeture, ident):
    """Comme Quitter, sauf si une autre page donne signe de vie (rechargement, autre onglet)."""
    time.sleep(DELAI_GRACE)
    autres = [t for i, t in list(PAGES_VUES.items()) if i != ident and t > t_fermeture]
    if not autres:
        journal("Page fermée : arrêt du relais.")
        quitter()
    else:
        journal("Page fermée puis rouverte : le relais continue.")


def surveiller_page():
    """Sans fenêtre noire, on ne peut plus fermer le relais à la main : il s'arrête seul
    (moteur arrêté, carte libérée) quand la page ne l'appelle plus depuis 30 s."""
    while True:
        time.sleep(5)
        if RELAIS.etat != "en_cours" and time.monotonic() - DERNIERE_REQUETE > DELAI_SANS_PAGE:
            journal("Plus de nouvelles de la page depuis 30 s : arrêt du relais.")
            quitter()
            return


def main():
    global RELAIS, SERVEUR
    ap = argparse.ArgumentParser(description="Relais d'acquisition Hemomixer (NI USB-6008/6009)")
    ap.add_argument("--port", type=int, default=PORT_DEFAUT)
    ap.add_argument("--simulation", action="store_true", help="forcer la carte simulée")
    ap.add_argument("--pas-de-navigateur", action="store_true")
    args = ap.parse_args()

    RELAIS = Relais(simulation_forcee=args.simulation)
    atexit.register(fermeture_propre)
    capter_fermeture_console()

    try:
        SERVEUR = ThreadingHTTPServer(("127.0.0.1", args.port), Gestionnaire)
    except OSError as exc:
        if getattr(exc, "winerror", None) not in (None, 10048) and getattr(exc, "errno", None) != 98:
            alerte(f"Impossible d'ouvrir le port {args.port} : {exc}")
            return
        url = f"http://127.0.0.1:{args.port}/"
        journal(f"Le port {args.port} est déjà utilisé : le relais tourne sans doute déjà.")
        print("Ouverture de " + url)
        if not args.pas_de_navigateur:
            webbrowser.open(url)
        time.sleep(3)
        return
    url = f"http://127.0.0.1:{args.port}/"
    print("=" * 64)
    print(f" Relais HemomixerLab v{VERSION}  -  interface : {url}")
    if NI_DISPONIBLE:
        cartes = cartes_presentes()
        print(" Cartes NI vues : " + (", ".join(f"{n} ({p})" for n, p in cartes) or "aucune"))
    else:
        print(" nidaqmx indisponible : seul le mode simulation fonctionnera.")
        print(" (" + NI_ERREUR + ")")
        alerte("nidaqmx indisponible : seul le mode simulation fonctionnera.\n(" + NI_ERREUR + ")\n\n"
               "Pour Python : lancer 01-installer.bat. Journal : " + JOURNAL_FICHIER, bloquant=False)
    print(" Laisser cette fenêtre ouverte pendant le TP. Ctrl+C ou fermer = arrêt.")
    print(" Fermer l'onglet ou le navigateur arrête aussi le relais (comme Quitter).")
    print("=" * 64, flush=True)
    if not args.pas_de_navigateur:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    threading.Thread(target=surveiller_page, daemon=True).start()
    try:
        SERVEUR.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        fermeture_propre()
        SERVEUR.server_close()


if __name__ == "__main__":
    main()
