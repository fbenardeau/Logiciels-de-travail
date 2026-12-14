# -*- coding: utf-8 -*-
# BerceBBLab - Copyright (C) 2026 Florian Benardeau (lycée Henri Loritz, Nancy)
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
Relais d'acquisition « Berceau bébé » (Moby-CREA instrumenté, lycée Henri Loritz, SI CPGE).

Rôle : faire le lien entre le berceau et l'interface BerceBBLab (page HTML ouverte dans le navigateur),
par l'une de ces deux sources :
  - l'Arduino Leonardo de la carte du berceau (port COM, lecture seule : le relais N'ENVOIE RIEN
    à l'Arduino, qui garde son programme d'origine et continue de piloter le berceau depuis le pupitre) ;
  - une carte NI USB-6008 / USB-6009 (pilote NI-DAQmx) câblée sur le bornier DB15.

Le relais ne fait AUCUN calcul physique : il lit des tensions brutes et deux entrées
logiques. Tout le traitement (positions, vitesses, courants, filtrage, courbes, export)
est fait dans la page HTML. Il ne commande rien : le berceau est piloté depuis son pupitre.

Câblage par défaut (bornier DB15 « Boîtier de mesure et de commande » -> carte NI),
modifiable dans l'onglet Réglages de la page :
  - 8 entrées analogiques en mode référencé (RSE), cadencées par la carte
      ai0 : position horizontale X (potentiomètre, DB15 broche 14)
      ai1 : position verticale Y (potentiomètre amplifié, DB15 broche 11)
      ai2 : courant moteur horizontal (broche 2)     ai3 : courant moteur vertical (broche 4)
      ai4 : tension moteur horizontal / 3,3 (broche 8)  ai5 : tension moteur vertical / 3,3 (broche 6)
      ai6 : impulsions du codeur horizontal (broche 5)  ai7 : impulsions du codeur vertical (broche 3)
  - 2 entrées logiques lues à chaque bloc de 50 ms
      port0/line0 : butée horizontale (broche 7)      port0/line1 : butée verticale (broche 9)
  - masse : DB15 broche 13 -> GND de la carte

Sécurité : la carte est libérée à la fermeture (fermer l'onglet ou le navigateur = Quitter).

Arduino : chaque ligne reçue est découpée en nombres (séparateurs quelconques) ; la page choisit
quelle colonne correspond à quelle grandeur (onglet Réglages). Les lignes brutes sont visibles dans le
moniteur série de l'onglet Accueil.

Lancement :   python BerceBBLab_relais.py            (ouvre le navigateur)
Options   :   --port 8768   --simulation   --pas-de-navigateur
              --capture [COMx]  enregistre 20 s de trames brutes de l'Arduino dans un fichier .txt (lecture seule)
"""

import argparse
import atexit
import tempfile
import json
import math
import os
import random
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

VERSION = "1.0"
PAGE = "BerceBBLab.html"
PORT_DEFAUT = 8768
NB_AI = 8
NB_DI = 2
DELAI_PAGE_MUETTE = 5.0   # s sans nouvelles de la page pendant une acquisition -> arrêt
DELAI_SANS_PAGE = 30.0    # s sans aucune requête de la page (navigateur fermé brutalement) -> arrêt
DELAI_GRACE = 5.0         # s après la fermeture de l'onglet : un rechargement de page annule l'arrêt
JOURNAL_FICHIER = os.path.join(tempfile.gettempdir(), "BerceBBLab_relais.log")
SANS_CONSOLE = sys.stdout is None   # lancé par pythonw ou exe sans console

if SANS_CONSOLE:   # pythonw / exe fenêtré : la sortie va dans un fichier journal
    try:
        sys.stdout = sys.stderr = open(JOURNAL_FICHIER, "w", encoding="utf-8", buffering=1)
    except OSError:
        sys.stdout = sys.stderr = open(os.devnull, "w")

try:
    import nidaqmx
    from nidaqmx.constants import AcquisitionType, LineGrouping, TerminalConfiguration
    NI_DISPONIBLE = True
    NI_ERREUR = ""
except Exception as exc:  # module absent ou pilote absent
    NI_DISPONIBLE = False
    NI_ERREUR = str(exc)

try:
    import serial
    import serial.tools.list_ports
    SERIE_DISPONIBLE = True
    SERIE_ERREUR = ""
except Exception as exc:
    SERIE_DISPONIBLE = False
    SERIE_ERREUR = str(exc)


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
            ctypes.windll.user32.MessageBoxW(None, msg, "Relais BerceBBLab", 0x30 | 0x40000)
        except Exception:
            pass
    if bloquant:
        _boite()
    else:
        threading.Thread(target=_boite, daemon=True).start()


DERNIERE_REQUETE = time.monotonic()
PAGES_VUES = {}   # identifiant de page -> instant du dernier battement de cœur


# ---------------------------------------------------------------------------
# Carte réelle NI (nidaqmx)
# ---------------------------------------------------------------------------
def fmax_produit(produit, nb_voies=NB_AI):
    """Fréquence maxi par voie : 10 kéch/s (6008) ou 48 kéch/s (6009) au total, partagés entre les voies."""
    p = str(produit)
    if "6008" in p:
        return 10000.0 / nb_voies
    if "6009" in p:
        return 48000.0 / nb_voies
    if "6001" in p:
        return 20000.0 / nb_voies
    if "6002" in p or "6003" in p:
        return 50000.0 / nb_voies if "6002" in p else 100000.0 / nb_voies
    return 250000.0 / nb_voies


def voie_ai(v):
    v = str(v).strip().lower()
    if not (v.startswith("ai") and v[2:].isdigit() and 0 <= int(v[2:]) <= 7):
        raise RuntimeError(f"Voie analogique « {v} » invalide (ai0 à ai7)")
    return v


def ligne_di(v):
    v = str(v).strip().lower().replace("\\", "/")
    if v in ("", "aucune", "-"):
        return None
    if not (v.startswith("port") and "/line" in v):
        raise RuntimeError(f"Entrée logique « {v} » invalide (exemple : port0/line0)")
    return v


class CarteNI:
    simulation = False

    def __init__(self, carte, frequence, voies, lignes, gamme=10.0, rse=True):
        if not NI_DISPONIBLE:
            raise RuntimeError(
                "Module Python nidaqmx indisponible (" + NI_ERREUR + "). "
                "Lancer « 01-installer.bat » ou : py -m pip install nidaqmx")
        self.carte = carte
        self.frequence = float(frequence)
        self.voies = [voie_ai(v) for v in voies][:NB_AI]
        if len(set(self.voies)) != len(self.voies):
            raise RuntimeError("Deux grandeurs sont câblées sur la même voie analogique (onglet Réglages)")
        self.lignes = [ligne_di(l) for l in lignes][:NB_DI]
        self.gamme = abs(float(gamme))
        self.rse = bool(rse)
        self.t_in = None
        self.t_di = None
        try:
            noms = [(d.name, d.product_type) for d in nidaqmx.system.System.local().devices]
        except Exception as exc:
            raise RuntimeError("Pilote NI-DAQmx injoignable (installé ?) : " + str(exc).replace("\n", " "))
        if not noms:
            raise RuntimeError(f"Aucune carte NI détectée (carte « {carte} » branchée ? voir NI MAX)")
        if carte not in [n for n, _ in noms]:
            vues = ", ".join(f"{n} ({p})" for n, p in noms)
            raise RuntimeError(f"Carte « {carte} » introuvable. Cartes vues : {vues}")
        self.produit = dict(noms)[carte]
        fmax = fmax_produit(self.produit, len(self.voies))
        if self.frequence > fmax:
            raise RuntimeError(f"{self.produit} : {fmax:.0f} Hz au plus par voie pour {len(self.voies)} voies "
                               f"(réglage actuel {self.frequence:g} Hz, voir l'onglet Réglages)")
        lignes = [l for l in self.lignes if l]
        if lignes:
            self.t_di = nidaqmx.Task()
            for l in lignes:
                self.t_di.di_channels.add_di_chan(f"{carte}/{l}", line_grouping=LineGrouping.CHAN_PER_LINE)

    def lire_di(self):
        """Niveaux des entrées logiques (1 = niveau haut), None pour une entrée non câblée."""
        if self.t_di is None:
            return [None] * NB_DI
        v = self.t_di.read()
        if not isinstance(v, list):
            v = [v]
        it = iter(v)
        return [(1 if next(it) else 0) if l else None for l in self.lignes]

    def demarrer(self, nb):
        self._fermer_entrees()
        t = nidaqmx.Task()
        cfg = TerminalConfiguration.RSE if self.rse else TerminalConfiguration.DIFF
        for v in self.voies:
            t.ai_channels.add_ai_voltage_chan(f"{self.carte}/{v}", terminal_config=cfg,
                                              min_val=-self.gamme, max_val=self.gamme)
        t.timing.cfg_samp_clk_timing(self.frequence, sample_mode=AcquisitionType.FINITE,
                                     samps_per_chan=int(nb))
        self.t_in = t
        t.start()

    def lire_bloc(self, nb):
        """nb points des voies analogiques (cadencés par la carte) + les entrées logiques lues après le bloc."""
        d = self.t_in.read(number_of_samples_per_channel=int(nb), timeout=nb / self.frequence + 3.0)
        if d and not isinstance(d[0], list):
            d = [[v] for v in d]
        return d, self.lire_di()

    def lire_bloquant(self, nb):
        """Lecture courte (vérification à l'initialisation)."""
        self.demarrer(nb)
        d, di = self.lire_bloc(nb)
        self._fermer_entrees()
        return d, di

    def arreter(self):
        self._fermer_entrees()

    def _fermer_entrees(self):
        t = self.t_in
        if t is not None:
            for f in (t.stop, t.close):
                try:
                    f()
                except Exception:
                    pass
            self.t_in = None

    def fermer(self):
        self._fermer_entrees()
        if self.t_di is not None:
            try:
                self.t_di.close()
            except Exception:
                pass
            self.t_di = None


def cartes_presentes():
    if not NI_DISPONIBLE:
        return []
    try:
        return [(d.name, d.product_type) for d in nidaqmx.system.System.local().devices]
    except Exception:
        return []


# ---------------------------------------------------------------------------
# Carte simulée : berceau fictif (balancement horizontal + vertical), pour tester sans matériel
#   valeurs voisines du dossier technique ; l'ordre des voies renvoyées est celui des grandeurs
#   [X, Y, I horizontal, I vertical, U horizontal /3,3, U vertical /3,3, codeur H, codeur V]
# ---------------------------------------------------------------------------
class CarteSimulee:
    simulation = True
    produit = "simulation (USB-6009)"
    N_H = 3000.0      # tr/min, moteur horizontal (fictif)
    N_V = 2400.0      # tr/min, moteur vertical (fictif)
    RED_H = 120.0     # réduction moteur -> excentrique horizontal (fictive)
    RED_V = 60.0      # réduction moteur -> manivelle verticale (fictive)
    FACES_H = 6
    FACES_V = 8

    def __init__(self, carte, frequence, voies, lignes, gamme=10.0, rse=True):
        self.carte = carte
        self.frequence = float(frequence)
        self.t = 0.0
        self.th_h = 0.0     # angle moteur horizontal (tours)
        self.th_v = 0.0
        self.t0 = None
        self.k = 0
        self.di = [0, 0]

    def _vitesses(self):
        # le berceau démarre au bout de 0,5 s, avec une petite ondulation de vitesse (charge de l'excentrique)
        mh = 0.0 if self.t < 0.5 else min(1.0, (self.t - 0.5) / 0.6)
        mv = 0.0 if self.t < 0.8 else min(1.0, (self.t - 0.8) / 0.6)
        ex_h = 2 * math.pi * self.th_h / self.RED_H
        ex_v = 2 * math.pi * self.th_v / self.RED_V
        wh = mh * self.N_H * (1 + 0.08 * math.sin(2 * ex_h))
        wv = mv * self.N_V * (1 + 0.15 * math.sin(ex_v))
        return wh, wv, ex_h, ex_v, mh, mv

    def _echantillon(self):
        dt = 1.0 / self.frequence
        wh, wv, ex_h, ex_v, mh, mv = self._vitesses()
        self.th_h += wh / 60.0 * dt
        self.th_v += wv / 60.0 * dt
        self.t += dt
        g = random.gauss
        # excentrique + bielle (Re = 37 mm, L = 97 mm) : position du chariot, centrée
        re, lb = 37.0, 97.0
        x = re * math.cos(ex_h) + math.sqrt(lb * lb - (re * math.sin(ex_h)) ** 2) - lb
        # manivelle verticale (Re = 20 mm) amplifiée par le pantographe (fictif : ×1,2)
        y = 1.2 * 20.0 * math.sin(ex_v)
        u_x = 2.5 + x / 20.0 + g(0, 0.002)           # 20 mm/V autour de 2,5 V
        u_y = 2.5 + y / 12.5 + g(0, 0.003)           # 12,5 mm/V autour de 2,5 V
        i_h = mh * (0.18 + 0.05 * math.sin(2 * ex_h)) + g(0, 0.004)
        i_v = mv * (0.35 + 0.20 * math.sin(ex_v + 0.6)) + g(0, 0.006)
        u_ih = 2.5 + 1.85 * i_h
        u_iv = 2.5 + 0.185 * i_v
        um_h = mh * (6.0 + 0.3 * math.sin(2 * ex_h)) / 3.3 + g(0, 0.003)
        um_v = mv * (7.5 + 0.6 * math.sin(ex_v)) / 3.3 + g(0, 0.003)
        cod_h = 5.0 if (self.th_h * self.FACES_H) % 1.0 < 0.5 else 0.0
        cod_v = 5.0 if (self.th_v * self.FACES_V) % 1.0 < 0.5 else 0.0
        # butées : une impulsion par tour de l'excentrique / de la manivelle
        self.di = [1 if (ex_h / (2 * math.pi)) % 1.0 < 0.06 and mh > 0 else 0,
                   1 if (ex_v / (2 * math.pi)) % 1.0 < 0.06 and mv > 0 else 0]
        return (u_x, u_y, u_ih, u_iv, um_h, um_v, cod_h + g(0, 0.01), cod_v + g(0, 0.01))

    def lire_di(self):
        return list(self.di)

    def demarrer(self, nb):
        self.t0, self.k = None, 0
        self.t, self.th_h, self.th_v = 0.0, 0.0, 0.0

    def lire_bloc(self, nb):
        if self.t0 is None:
            self.t0 = time.monotonic()
        attente = self.t0 + (self.k + nb) / self.frequence - time.monotonic()
        if attente > 0:
            time.sleep(attente)
        cols = [[] for _ in range(NB_AI)]
        di_vus = [0, 0]
        for _ in range(int(nb)):
            for c, v in zip(cols, self._echantillon()):
                c.append(v)
            di_vus = [max(a, b) for a, b in zip(di_vus, self.di)]
        self.k += nb
        return cols, di_vus

    def lire_bloquant(self, nb):
        # à l'initialisation, le berceau est à l'arrêt
        self.t0, self.k = None, 0
        self.t = -1e9
        cols, di = self.lire_bloc(nb)
        self.t0, self.t = None, 0.0
        return cols, [0, 0]

    def arreter(self):
        self.t0 = None

    def fermer(self):
        pass



# ---------------------------------------------------------------------------
# Arduino Leonardo du berceau (port série USB) : LECTURE SEULE
# ---------------------------------------------------------------------------
import re
NOMBRE = re.compile(r"[-+]?(?:\d+[.,]?\d*|[.,]\d+)(?:[eE][-+]?\d+)?")
VID_ARDUINO = ("2341", "2A03", "1B4F", "239A")


def ports_serie():
    """Ports COM présents : [{port, description, vid_pid, arduino}] (Arduino d'abord)."""
    if not SERIE_DISPONIBLE:
        return []
    l = []
    for p in serial.tools.list_ports.comports():
        vid = f"{p.vid:04X}" if p.vid is not None else ""
        pid = f"{p.pid:04X}" if p.pid is not None else ""
        desc = p.description or ""
        ard = vid in VID_ARDUINO or "arduino" in desc.lower() or "leonardo" in desc.lower()
        l.append({"port": p.device, "description": desc, "vid_pid": (vid + ":" + pid) if vid else "", "arduino": ard})
    l.sort(key=lambda d: (not d["arduino"], d["port"]))
    return l


def nombres(ligne):
    return [float(x.replace(",", ".")) for x in NOMBRE.findall(ligne)]


class SourceSerie:
    """Lit en continu les lignes envoyées par l'Arduino (fil de lecture), sans jamais rien lui écrire."""
    simulation = False
    serie = True
    MAX_MONITEUR = 400

    def __init__(self, port, baud=115200):
        if not SERIE_DISPONIBLE:
            raise RuntimeError("Module Python pyserial indisponible (" + SERIE_ERREUR + "). "
                               "Lancer « 01-installer.bat » ou : py -m pip install pyserial")
        if not port:
            vus = [p for p in ports_serie() if p["arduino"]]
            if not vus:
                raise RuntimeError("Aucun Arduino détecté : câble USB du berceau branché ? (ports vus : "
                                   + (", ".join(p["port"] for p in ports_serie()) or "aucun") + ")")
            port = vus[0]["port"]
        self.port = port
        self.produit = f"Arduino sur {port} ({int(baud)} bauds)"
        try:
            self.s = serial.Serial()
            self.s.port, self.s.baudrate, self.s.timeout = port, int(baud), 0.2
            self.s.dtr = True      # le Leonardo (USB CDC) n'émet souvent qu'avec DTR actif
            self.s.open()
        except Exception as exc:
            raise RuntimeError(f"Impossible d'ouvrir {port} : {exc} (port déjà ouvert par un autre logiciel ?)")
        self._init_commun()
        self.fil = threading.Thread(target=self._lire, daemon=True)
        self.fil.start()

    def _init_commun(self):
        self.verrou = threading.Lock()
        self.moniteur = []          # [(n°, t, texte)]
        self.n_lignes = 0
        self.t0 = time.monotonic()
        self.lignes = []            # pendant une acquisition : [t, [nombres]]
        self.enregistre = False
        self.t_dep = 0.0
        self.octets = 0
        self.actif = True
        self.erreur = ""

    def _ajouter(self, texte):
        t = time.monotonic()
        with self.verrou:
            self.n_lignes += 1
            self.moniteur.append((self.n_lignes, round(t - self.t0, 4), texte[:300]))
            if len(self.moniteur) > self.MAX_MONITEUR:
                del self.moniteur[:len(self.moniteur) - self.MAX_MONITEUR]
            if self.enregistre:
                v = nombres(texte)
                if v:
                    self.lignes.append([round(t - self.t_dep, 5), v])

    def _lire(self):
        reste = b""
        while self.actif:
            try:
                b = self.s.read(self.s.in_waiting or 1)
            except Exception as exc:
                self.erreur = "Liaison série perdue : " + str(exc)
                journal(self.erreur)
                break
            if not b:
                continue
            self.octets += len(b)
            reste += b
            while True:
                i = min([k for k in (reste.find(b"\n"), reste.find(b"\r")) if k >= 0], default=-1)
                if i < 0:
                    break
                ligne, reste = reste[:i], reste[i + 1:]
                if ligne.strip():
                    self._ajouter(ligne.decode("latin-1", "replace").strip())
            if len(reste) > 4096:      # flux binaire sans fin de ligne : on le montre en hexadécimal
                self._ajouter("hex: " + reste[:64].hex(" "))
                reste = b""

    def lignes_moniteur(self, depuis):
        with self.verrou:
            return [m for m in self.moniteur if m[0] > depuis], self.n_lignes, self.octets

    def demarrer(self):
        with self.verrou:
            self.lignes = []
            self.t_dep = time.monotonic()
            self.enregistre = True

    def extraire(self, depuis):
        with self.verrou:
            return self.lignes[depuis:], len(self.lignes)

    def arreter(self):
        with self.verrou:
            self.enregistre = False

    def fermer(self):
        self.actif = False
        self.enregistre = False
        try:
            self.s.close()
        except Exception:
            pass


class SourceSerieSimulee(SourceSerie):
    """Arduino fictif : 50 lignes par seconde « X;Y;Ih;Iv;Uh;Uv;Nh;Nv;Bh;Bv » (format inventé pour les essais)."""
    simulation = True

    def __init__(self, port="", baud=115200):
        self.port = port or "COM (simulé)"
        self.produit = "Arduino simulé (format d'essai)"
        self._init_commun()
        self.sim = CarteSimulee("sim", 2000.0, [], [])
        self.sim.demarrer(0)
        self.fil = threading.Thread(target=self._produire, daemon=True)
        self.fil.start()

    def _produire(self):
        k = 0
        while self.actif:
            time.sleep(0.02)
            for _ in range(40):                       # 40 pas de 0,5 ms = 20 ms
                e = self.sim._echantillon()
            wh, wv, *_ = self.sim._vitesses()
            k += 1
            x = (e[0] - 2.5) * 20.0
            y = (e[1] - 2.5) * 12.5
            ih, iv = (e[2] - 2.5) / 1.85, (e[3] - 2.5) / 0.185
            ligne = (f"{x:.1f};{y:.1f};{ih:.3f};{iv:.3f};{e[4] * 3.3:.2f};{e[5] * 3.3:.2f};"
                     f"{wh:.0f};{wv:.0f};{self.sim.di[0]};{self.sim.di[1]}")
            self.octets += len(ligne) + 2
            self._ajouter(ligne)

# ---------------------------------------------------------------------------
# Gestion de l'acquisition (un seul client : la page)
#   données renvoyées à la page : 8 listes de tensions (une valeur par point) puis 2 listes
#   d'entrées logiques (une valeur en fin de bloc, null ailleurs : la page garde la dernière valeur)
# ---------------------------------------------------------------------------
class Relais:
    def __init__(self, simulation_forcee=False):
        self.verrou = threading.RLock()
        self.carte = None
        self.simulation_forcee = simulation_forcee
        self.etat = "attente"        # attente | en_cours | termine | arrete | erreur
        self.message = ""
        self.donnees = [[] for _ in range(NB_AI + NB_DI)]
        self.nb_vise = 0
        self.stop_demande = threading.Event()
        self.fil = None
        self.dernier_signe = time.monotonic()

    def initialiser(self, carte="Dev1", simulation=False, frequence=2000.0, voies=None, lignes=None,
                    gamme=10.0, rse=True, source="ni", port_com="", baud=115200):
        self.arreter("Réinitialisation")
        with self.verrou:
            self.fermer()
            self.etat, self.message = "attente", ""
            if source == "arduino":
                cls = SourceSerieSimulee if (simulation or self.simulation_forcee) else SourceSerie
                self.carte = cls(port_com, baud)
                journal(f"Source initialisée : {self.carte.produit}")
                return {"simulation": self.carte.simulation, "source": "arduino", "port": self.carte.port,
                        "produit": self.carte.produit}
            voies = voies or [f"ai{k}" for k in range(NB_AI)]
            lignes = lignes if lignes is not None else ["port0/line0", "port0/line1"]
            cls = CarteSimulee if (simulation or self.simulation_forcee) else CarteNI
            self.carte = cls(carte, frequence, voies, lignes, gamme, rse)
            journal(f"Carte initialisée : {carte} ({self.carte.produit}), {frequence:g} Hz par voie, "
                    f"voies {', '.join(voies)}")
            return {"simulation": self.carte.simulation, "source": "ni", "carte": carte,
                    "produit": self.carte.produit, "fmax": fmax_produit(self.carte.produit, NB_AI)}

    def moniteur(self, depuis):
        c = self.carte
        if c is None or not getattr(c, "serie", False):
            return {"lignes": [], "total": 0, "octets": 0, "erreur": ""}
        l, n, o = c.lignes_moniteur(int(depuis))
        return {"lignes": l, "total": n, "octets": o, "erreur": c.erreur}

    def exiger_carte(self):
        if self.carte is None:
            raise RuntimeError("Veuillez d'abord initialiser la carte")

    def lire(self, nb):
        with self.verrou:
            self.exiger_carte()
            if self.etat == "en_cours":
                raise RuntimeError("Acquisition déjà en cours")
            if getattr(self.carte, "serie", False):
                raise RuntimeError("Lecture directe réservée à la carte NI")
            d, di = self.carte.lire_bloquant(int(nb))
            return {"tensions": d, "logiques": di}

    def depart(self, nb, duree=0.0):
        with self.verrou:
            self.exiger_carte()
            if self.etat == "en_cours":
                raise RuntimeError("Acquisition déjà en cours")
            if getattr(self.carte, "serie", False):
                self.duree = float(duree)
                if self.duree < 0.2:
                    raise RuntimeError("Durée trop courte")
                self.donnees, self.nb_vise, self.message = [], 0, ""
                self.stop_demande.clear()
                self.dernier_signe = time.monotonic()
                self.carte.demarrer()
                self.etat = "en_cours"
                self.fil = threading.Thread(target=self._boucle_serie, daemon=True)
                self.fil.start()
                journal(f"Départ mesure Arduino : {self.duree:g} s")
                return
            nb = int(nb)
            if nb < 10:
                raise RuntimeError("Durée trop courte")
            self.donnees = [[] for _ in range(NB_AI + NB_DI)]
            self.nb_vise = nb
            self.bloc = max(10, int(round(self.carte.frequence / 20)))   # blocs de 50 ms
            self.message = ""
            self.stop_demande.clear()
            self.dernier_signe = time.monotonic()
            self.carte.demarrer(nb)
            self.etat = "en_cours"
            self.fil = threading.Thread(target=self._boucle, daemon=True)
            self.fil.start()
            journal(f"Départ mesure : {nb} points")

    def _boucle(self):
        try:
            while len(self.donnees[0]) < self.nb_vise:
                if self.stop_demande.is_set():
                    break
                if time.monotonic() - self.dernier_signe > DELAI_PAGE_MUETTE:
                    self.message = "Page fermée ou figée : acquisition arrêtée par sécurité"
                    self.stop_demande.set()
                    break
                reste = self.nb_vise - len(self.donnees[0])
                n = min(self.bloc, reste)
                bloc, di = self.carte.lire_bloc(n)
                with self.verrou:
                    for c, v in zip(self.donnees[:NB_AI], bloc):
                        c.extend(v)
                    for c, v in zip(self.donnees[NB_AI:], di):
                        c.extend([None] * (n - 1) + [v])
            fin = "arrete" if self.stop_demande.is_set() else "termine"
        except Exception as exc:
            self.message = "Erreur acquisition : " + str(exc).replace("\n", " ")
            fin = "erreur"
            journal(self.message)
        finally:
            try:
                self.carte.arreter()
            except Exception:
                pass
        with self.verrou:
            self.etat = fin
        journal(f"Fin d'acquisition ({fin}) : {len(self.donnees[0])} points")

    def _boucle_serie(self):
        t0 = time.monotonic()
        fin = "termine"
        while time.monotonic() - t0 < self.duree:
            if self.stop_demande.is_set():
                fin = "arrete"
                break
            if time.monotonic() - self.dernier_signe > DELAI_PAGE_MUETTE:
                self.message = "Page fermée ou figée : acquisition arrêtée par sécurité"
                fin = "arrete"
                break
            if self.carte.erreur:
                self.message, fin = self.carte.erreur, "erreur"
                break
            time.sleep(0.05)
        self.carte.arreter()
        with self.verrou:
            self.etat = fin
        journal(f"Fin d'acquisition Arduino ({fin}) : {self.carte.extraire(0)[1]} lignes")

    def nouvelles(self, depuis):
        if self.carte is not None and getattr(self.carte, "serie", False):
            self.dernier_signe = time.monotonic()
            l, n = self.carte.extraire(max(0, int(depuis)))
            return {"etat": self.etat, "message": self.message, "total": n, "vise": 0,
                    "serie": True, "lignes": l}
        with self.verrou:
            self.dernier_signe = time.monotonic()
            depuis = max(0, int(depuis))
            return {
                "etat": self.etat,
                "message": self.message,
                "total": len(self.donnees[0]),
                "vise": self.nb_vise,
                "donnees": [c[depuis:] for c in self.donnees],
            }

    def arreter(self, motif="Arrêt demandé"):
        self.stop_demande.set()
        fil = self.fil
        if fil is not None and fil.is_alive() and fil is not threading.current_thread():
            fil.join(timeout=3.0)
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


RELAIS = None
SERVEUR = None


# ---------------------------------------------------------------------------
# Serveur HTTP local (127.0.0.1 uniquement)
# ---------------------------------------------------------------------------
class Gestionnaire(BaseHTTPRequestHandler):
    server_version = "BerceBBRelais/" + VERSION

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
                "etat": RELAIS.etat, "serie": SERIE_DISPONIBLE, "serie_erreur": SERIE_ERREUR,
                "ports": ports_serie()})
        if url.path == "/api/moniteur":
            q = parse_qs(url.query)
            return self._repondre(200, dict(ok=True, **RELAIS.moniteur(q.get("depuis", ["0"])[0])))
        if url.path == "/api/ping":    # battement de cœur de la page (toutes les 2 s)
            ident = parse_qs(url.query).get("id", [""])[0][:40]
            if ident:
                PAGES_VUES[ident] = time.monotonic()
            return self._repondre(200, {"ok": True})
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
                                       bool(p.get("simulation", False)),
                                       float(p.get("frequence", 2000.0)),
                                       [str(v) for v in p.get("voies", [])][:NB_AI] or None,
                                       [str(v) for v in p.get("lignes", ["port0/line0", "port0/line1"])][:NB_DI],
                                       float(p.get("gamme", 10.0)), bool(p.get("rse", True)),
                                       str(p.get("source", "ni")), str(p.get("port_com", "")).strip(),
                                       int(p.get("baud", 115200)))
                return self._repondre(200, dict(ok=True, **r))
            if chemin == "/api/lire":
                return self._repondre(200, dict(ok=True, **RELAIS.lire(p.get("n", 500))))
            if chemin == "/api/depart":
                RELAIS.depart(p.get("n", 0), float(p.get("duree", 0.0)))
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
        journal("Carte libérée.")
    except Exception:
        pass


def quitter():
    time.sleep(0.3)
    fermeture_propre()
    if SERVEUR is not None:
        SERVEUR.shutdown()


def capter_fermeture_console():
    """Windows : libère la carte si l'on ferme la fenêtre noire avec la croix."""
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
    (carte libérée) quand la page ne l'appelle plus depuis 30 s."""
    while True:
        time.sleep(5)
        if RELAIS.etat != "en_cours" and time.monotonic() - DERNIERE_REQUETE > DELAI_SANS_PAGE:
            journal("Plus de nouvelles de la page depuis 30 s : arrêt du relais.")
            quitter()
            return


def capture(port, duree=20.0):
    """Enregistre les trames brutes de l'Arduino (lecture seule) dans capture_arduino_AAMMJJ_HHMMSS.txt."""
    if not SERIE_DISPONIBLE:
        print("pyserial absent : lancer 01-installer.bat")
        return
    ports = ports_serie()
    print("Ports vus : " + (", ".join(f"{p['port']} ({p['description']}, {p['vid_pid']})" for p in ports) or "aucun"))
    if not port:
        ard = [p for p in ports if p["arduino"]]
        if not ard:
            print("Aucun Arduino détecté : brancher le câble USB du berceau puis relancer.")
            return
        port = ard[0]["port"]
    dossier = os.path.dirname(os.path.abspath(sys.argv[0]))
    nom = os.path.join(dossier, time.strftime("capture_arduino_%y%m%d_%H%M%S.txt"))
    with open(nom, "w", encoding="utf-8") as f:
        f.write(f"% BerceBBLab - capture brute de l'Arduino sur {port} - {time.strftime('%d/%m/%Y %H:%M:%S')}\n")
        for baud in (115200, 9600):
            try:
                s = serial.Serial()
                s.port, s.baudrate, s.timeout = port, baud, 0.2
                s.dtr = True
                s.open()
            except Exception as exc:
                print(f"Impossible d'ouvrir {port} : {exc}")
                f.write(f"% ouverture impossible : {exc}\n")
                return
            print(f"Lecture de {port} à {baud} bauds pendant {duree / 2:g} s (lancer un mouvement au pupitre)...")
            f.write(f"% --- {baud} bauds ---\n")
            t0, brut = time.monotonic(), b""
            while time.monotonic() - t0 < duree / 2:
                brut += s.read(s.in_waiting or 1)
            s.close()
            f.write(f"% {len(brut)} octets en {duree / 2:g} s\n")
            f.write(brut.decode("latin-1", "replace").replace("\r\n", "\n").replace("\r", "\n"))
            f.write("\n% hexadécimal des 512 premiers octets :\n" + brut[:512].hex(" ") + "\n")
            print(f"  {len(brut)} octets reçus")
    print("Fichier écrit : " + nom)


def main():
    global RELAIS, SERVEUR
    ap = argparse.ArgumentParser(description="Relais d'acquisition Berceau bébé (Arduino Leonardo ou NI USB-6008/6009)")
    ap.add_argument("--capture", nargs="?", const="", default=None, metavar="COMx",
                    help="enregistrer 20 s de trames brutes de l'Arduino dans un fichier, puis quitter")
    ap.add_argument("--port", type=int, default=PORT_DEFAUT)
    ap.add_argument("--simulation", action="store_true", help="forcer la carte simulée")
    ap.add_argument("--pas-de-navigateur", action="store_true")
    args = ap.parse_args()
    if args.capture is not None:
        capture(args.capture)
        return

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
    print(f" Relais BerceBBLab v{VERSION}  -  interface : {url}")
    if SERIE_DISPONIBLE:
        print(" Ports série : " + (", ".join(p["port"] + (" (Arduino)" if p["arduino"] else "") for p in ports_serie()) or "aucun"))
    else:
        print(" pyserial indisponible : lancer 01-installer.bat pour lire l'Arduino.")
    if NI_DISPONIBLE:
        cartes = cartes_presentes()
        print(" Cartes NI vues : " + (", ".join(f"{n} ({p})" for n, p in cartes) or "aucune"))
    else:
        print(" nidaqmx indisponible : carte NI inutilisable (l'Arduino reste utilisable).")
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
