# -*- coding: utf-8 -*-
# CapsuleuseLab - Copyright (C) 2026 Florian Benardeau (lycée Henri Loritz, Nancy)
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
Relais d'acquisition « Capsuleuse » (lycée Henri Loritz, SI CPGE).

Rôle : faire le lien entre la carte NI USB-6008/6009 (pilote NI-DAQmx) et
l'interface CapsuleuseLab (page HTML ouverte dans le navigateur).

Le relais ne fait AUCUN calcul physique : il lit des tensions brutes et écrit
la consigne du variateur. Tout le traitement (tarage, sensibilités, réducteurs,
filtrage, courbes, export) est fait dans la page HTML.

  - 4 entrées différentielles ai0..ai3, cadencées par la carte (100 Hz par défaut)
      ai0 : couple maneton     ai1 : couple plateau
      ai2 : géné tachy maneton ai3 : géné tachy plateau
  - 1 sortie ao0 : consigne variateur 0-5 V (écriture à la demande)

Sécurité : la consigne est remise à 0 V en fin d'acquisition, sur erreur,
sur arrêt, si la page ne donne plus signe de vie pendant une acquisition,
et à la fermeture du relais.

Lancement :   python CapsuleuseLab_relais.py            (ouvre le navigateur)
Options   :   --port 8765   --simulation   --pas-de-navigateur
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

VERSION = "1.1"
PAGE = "CapsuleuseLab.html"
PORT_DEFAUT = 8765
DELAI_PAGE_MUETTE = 5.0   # s sans nouvelles de la page pendant une acquisition -> arrêt
DELAI_SANS_PAGE = 30.0    # s sans aucune requête de la page (navigateur fermé brutalement) -> arrêt
DELAI_GRACE = 5.0         # s après la fermeture de l'onglet : un rechargement de page annule l'arrêt
JOURNAL_FICHIER = os.path.join(tempfile.gettempdir(), "CapsuleuseLab_relais.log")
SANS_CONSOLE = sys.stdout is None   # lancé par pythonw ou exe sans console

if SANS_CONSOLE:   # pythonw / exe fenêtré : la sortie va dans un fichier journal
    try:
        sys.stdout = sys.stderr = open(JOURNAL_FICHIER, "w", encoding="utf-8", buffering=1)
    except OSError:
        sys.stdout = sys.stderr = open(os.devnull, "w")

try:
    import nidaqmx
    from nidaqmx.constants import AcquisitionType, TerminalConfiguration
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
            ctypes.windll.user32.MessageBoxW(None, msg, "Relais Capsuleuse", 0x30 | 0x40000)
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
class CarteNI:
    simulation = False

    def __init__(self, carte, frequence, gamme_c, gamme_g):
        if not NI_DISPONIBLE:
            raise RuntimeError(
                "Module Python nidaqmx indisponible (" + NI_ERREUR + "). "
                "Lancer « 01-installer.bat » ou : py -m pip install nidaqmx")
        self.carte = carte
        self.frequence = float(frequence)
        self.gamme_c, self.gamme_g = abs(float(gamme_c)), abs(float(gamme_g))
        self.t_in = None
        self.t_out = None
        try:
            noms = [(d.name, d.product_type) for d in nidaqmx.system.System.local().devices]
        except Exception as exc:
            raise RuntimeError("Pilote NI-DAQmx injoignable (installé ?) : " + str(exc).replace("\n", " "))
        if noms and carte not in [n for n, _ in noms]:
            vues = ", ".join(f"{n} ({p})" for n, p in noms)
            raise RuntimeError(f"Carte « {carte} » introuvable. Cartes vues : {vues}")
        if not noms:
            raise RuntimeError(f"Aucune carte NI détectée (carte « {carte} » branchée ? "
                               "voir NI MAX)")
        # Sortie ao0 : consigne variateur (USB-6008/6009 : 0-5 V, écriture logicielle)
        self.t_out = nidaqmx.Task()
        self.t_out.ao_channels.add_ao_voltage_chan(f"{carte}/ao0", min_val=0.0, max_val=5.0)
        self.ecrire_ao(0.0)

    def _tache_entrees(self, nb, continu=False):
        self._fermer_entrees()
        t = nidaqmx.Task()
        # ai0-ai1 : couples ; ai2-ai3 : génératrices (gammes réglables séparément)
        for voies, g in (("ai0:1", self.gamme_c), ("ai2:3", self.gamme_g)):
            t.ai_channels.add_ai_voltage_chan(
                f"{self.carte}/{voies}", terminal_config=TerminalConfiguration.DIFF,
                min_val=-g, max_val=g)
        t.timing.cfg_samp_clk_timing(
            self.frequence,
            sample_mode=AcquisitionType.CONTINUOUS if continu else AcquisitionType.FINITE,
            samps_per_chan=int(nb))
        self.t_in = t
        return t

    # -- asservissement : acquisition continue cadencée par la carte, lecture point par point --
    def demarrer_continu(self):
        t = self._tache_entrees(int(10 * self.frequence), continu=True)   # tampon de 10 s
        t.start()

    def lire_disponibles(self):
        """Attend au moins un point puis rend tous les points déjà arrivés (liste de 4 listes).
        Si la boucle a pris du retard, plusieurs points arrivent d'un coup."""
        def norm(d):
            return [[v] for v in d] if d and not isinstance(d[0], list) else d
        d = norm(self.t_in.read(number_of_samples_per_channel=1, timeout=2.0))
        reste = self.t_in.in_stream.avail_samp_per_chan
        if reste:
            plus = norm(self.t_in.read(number_of_samples_per_channel=reste, timeout=2.0))
            d = [a + b for a, b in zip(d, plus)]
        return d

    def ecrire_ao(self, volts):
        self.t_out.write(float(volts))

    def lire_bloquant(self, nb):
        """Lecture finie de nb points cadencée par la carte (équivalent read(dq, nb))."""
        t = self._tache_entrees(nb)
        t.start()
        d = t.read(number_of_samples_per_channel=int(nb),
                   timeout=nb / self.frequence + 5.0)
        self._fermer_entrees()
        return d

    def demarrer(self, nb):
        t = self._tache_entrees(nb)
        t.start()

    def lire_bloc(self, nb):
        return self.t_in.read(number_of_samples_per_channel=int(nb),
                              timeout=nb / self.frequence + 3.0)

    def arreter(self):
        self._fermer_entrees()

    def _fermer_entrees(self):
        if self.t_in is not None:
            try:
                self.t_in.stop()
            except Exception:
                pass
            try:
                self.t_in.close()
            except Exception:
                pass
            self.t_in = None

    def fermer(self):
        self._fermer_entrees()
        if self.t_out is not None:
            try:
                self.t_out.write(0.0)
            except Exception:
                pass
            try:
                self.t_out.close()
            except Exception:
                pass
            self.t_out = None


def cartes_presentes():
    if not NI_DISPONIBLE:
        return []
    try:
        return [(d.name, d.product_type) for d in nidaqmx.system.System.local().devices]
    except Exception:
        return []


# ---------------------------------------------------------------------------
# Carte simulée : capsuleuse à croix de Malte fictive, pour tester sans matériel
# ---------------------------------------------------------------------------
class CarteSimulee:
    simulation = True
    K_GENE = 1000 / 5.2 * 30 / 120     # tr/min de sortie par volt (mêmes valeurs que Matlab)

    def __init__(self, carte, frequence, gamme_c, gamme_g):
        self.carte = carte
        self.frequence = float(frequence)
        self.consigne = 0.0
        self.w_man = 0.0        # vitesse maneton simulée (tr/min)
        self.angle = 0.0        # position maneton (tours)
        self.w_pla_prec = 0.0
        self.t0 = None
        self.k = 0
        self.nb = 0

    def ecrire_ao(self, volts):
        self.consigne = max(0.0, min(5.0, float(volts)))

    def _echantillon(self):
        dt = 1.0 / self.frequence
        f = self.consigne / 5.0 * 50.0                 # fréquence variateur (Hz)
        cible = 60.0 * f / 50.0                         # ~60 tr/min au maneton à 50 Hz
        self.w_man += (cible - self.w_man) * dt / 0.35  # démarrage du 1er ordre
        self.angle += self.w_man / 60.0 * dt
        phase = self.angle % 1.0
        # plateau : avance pendant un quart de tour du maneton (croix de Malte à 4 postes)
        w_pla = 2.0 * self.w_man * math.sin(math.pi * phase / 0.25) ** 2 if phase < 0.25 else 0.0
        acc = (w_pla - self.w_pla_prec) / dt
        self.w_pla_prec = w_pla
        c_pla = 0.004 * acc + (0.8 if 0.6 < phase < 0.8 and self.w_man > 1 else 0.0)  # vissage
        c_man = 0.25 * (1 if self.w_man > 0.5 else 0) + 0.5 * abs(c_pla) + 0.002 * self.w_man
        g = random.gauss
        u0 = c_man / (10 * 9.81 * 0.10 / 0.03) + 0.012 + g(0, 0.0003)
        u1 = c_pla / (10 * 9.81 * 0.13 / 1.0) - 0.020 + g(0, 0.002)
        u2 = (self.w_man + 2.5) / self.K_GENE + g(0, 0.01)
        u3 = (w_pla + 3.6) / self.K_GENE + g(0, 0.01)
        return u0, u1, u2, u3

    def _produire(self, nb):
        # cadence « temps réel » pour se comporter comme la carte
        if self.t0 is None:
            self.t0 = time.monotonic()
        attente = self.t0 + (self.k + nb) / self.frequence - time.monotonic()
        if attente > 0:
            time.sleep(attente)
        cols = [[], [], [], []]
        for _ in range(int(nb)):
            for c, v in zip(cols, self._echantillon()):
                c.append(v)
        self.k += nb
        return cols

    def lire_bloquant(self, nb):
        self.t0, self.k = None, 0
        d = self._produire(nb)
        self.t0 = None
        return d

    def demarrer(self, nb):
        self.t0, self.k, self.nb = None, 0, nb

    def lire_bloc(self, nb):
        return self._produire(nb)

    def arreter(self):
        self.t0 = None

    def fermer(self):
        self.consigne = 0.0


# ---------------------------------------------------------------------------
# Correcteurs discrétisés (transformation bilinéaire de Tustin, période Te)
#   P              : C(p) = K
#   PI             : C(p) = K (1 + 1/(Ti p))
#   avance de phase: C(p) = K (1 + a T p) / (1 + T p),  a > 1
# Entrée : écart en tr/min ; sortie : commande du variateur en V, bornée à [0 ; Umax].
# ---------------------------------------------------------------------------
class Correcteur:
    def __init__(self, type_c, K, Ti, a, T, Te, umax, dumax=0.0):
        self.type = type_c
        self.K, self.Ti, self.a, self.T, self.Te = float(K), float(Ti), float(a), float(T), float(Te)
        self.umax = max(0.0, min(5.0, float(umax)))
        # pente maxi de la commande (V/s, 0 = libre) : à régler sur la rampe du variateur
        # (5 V / temps d'accélération) pour que le correcteur ne demande pas plus que ce que
        # le variateur peut suivre ; sinon l'intégrale s'emballe et la commande part en créneaux
        self.dumax = max(0.0, float(dumax or 0.0))
        if self.type not in ("P", "PI", "AP"):
            raise ValueError("Correcteur inconnu : " + str(type_c))
        if self.type == "PI" and self.Ti <= 0:
            raise ValueError("Ti doit être > 0")
        if self.type == "AP" and (self.a <= 1 or self.T <= 0):
            raise ValueError("Avance de phase : a > 1 et T > 0")
        self.e_prec = 0.0
        self.integrale = 0.0      # PI : terme intégral (V)
        self.u_prec = 0.0         # avance de phase : sortie linéaire précédente (V)
        self.u_sortie = 0.0       # dernière commande envoyée au variateur (V)

    def raz(self):
        """Remise à zéro des mémoires (consigne nulle : commande nulle)."""
        self.e_prec = self.integrale = self.u_prec = self.u_sortie = 0.0

    def limiter(self, u):
        """Saturation 0..Umax puis limitation de pente (commande réellement envoyée)."""
        us = min(max(u, 0.0), self.umax)
        if self.dumax > 0:
            d = self.dumax * self.Te
            us = min(max(us, self.u_sortie - d), self.u_sortie + d)
        return us

    def pas(self, e):
        """Un pas de calcul : écart e (tr/min) -> commande limitée (V)."""
        if self.type == "P":
            u = self.K * e
        elif self.type == "PI":
            i_new = self.integrale + self.K * self.Te / (2 * self.Ti) * (e + self.e_prec)
            u = self.K * e + i_new
            us = self.limiter(u)
            # anti-emballement : on n'intègre pas quand la commande est limitée (saturation
            # ou pente) et que l'écart pousse encore dans le sens de la limitation
            if not (abs(u - us) > 1e-12 and e * (u - us) > 0):
                self.integrale = i_new
            # l'intégrale reste toujours dans 0..Umax (pas de réserve cachée)
            self.integrale = min(max(self.integrale, 0.0), self.umax)
            u = self.K * e + self.integrale
        else:
            al = 2 * self.T / self.Te
            u = (self.K * (1 + self.a * al) * e + self.K * (1 - self.a * al) * self.e_prec
                 - (1 - al) * self.u_prec) / (1 + al)
            self.u_prec = u
        self.e_prec = e
        self.u_sortie = self.limiter(u)
        return self.u_sortie


# ---------------------------------------------------------------------------
# Gestion de l'acquisition (un seul client : la page)
# ---------------------------------------------------------------------------
class Relais:
    def __init__(self, simulation_forcee=False):
        self.verrou = threading.RLock()
        self.carte = None
        self.simulation_forcee = simulation_forcee
        self.etat = "attente"        # attente | en_cours | termine | arrete | erreur
        self.message = ""
        self.donnees = [[], [], [], []]
        self.nb_vise = 0
        self.stop_demande = threading.Event()
        self.fil = None
        self.dernier_signe = time.monotonic()

    # -- carte --
    def initialiser(self, carte="Dev1", simulation=False, frequence=100.0, gamme_c=10.0, gamme_g=10.0):
        self.arreter("Réinitialisation")   # hors verrou : le fil d'acquisition en a besoin
        with self.verrou:
            self.fermer()
            self.etat, self.message = "attente", ""
            cls = CarteSimulee if (simulation or self.simulation_forcee) else CarteNI
            self.carte = cls(carte, frequence, gamme_c, gamme_g)
            journal(f"Carte initialisée : {carte} ({'simulation' if self.carte.simulation else 'NI'}),"
                    f" {frequence:g} Hz")
            return {"simulation": self.carte.simulation, "carte": carte}

    def exiger_carte(self):
        if self.carte is None:
            raise RuntimeError("Veuillez d'abord initialiser la carte")

    def ecrire_ao(self, volts):
        with self.verrou:
            self.exiger_carte()
            v = max(0.0, min(5.0, float(volts)))
            self.carte.ecrire_ao(v)
            return v

    def lire(self, nb):
        with self.verrou:
            self.exiger_carte()
            if self.etat == "en_cours":
                raise RuntimeError("Acquisition déjà en cours")
            return self.carte.lire_bloquant(int(nb))

    # -- acquisition finie en tâche de fond --
    def depart(self, nb, volts):
        with self.verrou:
            self.exiger_carte()
            if self.etat == "en_cours":
                raise RuntimeError("Acquisition déjà en cours")
            nb = int(nb)
            if nb < 10:
                raise RuntimeError("Durée trop courte")
            self.donnees = [[], [], [], []]
            self.nb_vise = nb
            self.message = ""
            self.stop_demande.clear()
            self.dernier_signe = time.monotonic()
            v = max(0.0, min(5.0, float(volts)))
            self.carte.ecrire_ao(v)                # consigne écrite une seule fois
            self.carte.demarrer(nb)
            self.etat = "en_cours"
            self.fil = threading.Thread(target=self._boucle, daemon=True)
            self.fil.start()
            journal(f"Départ cycle : {nb} points, consigne {v:.3f} V")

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
                bloc = self.carte.lire_bloc(min(10, reste))   # blocs de 10 points
                with self.verrou:
                    for c, v in zip(self.donnees, bloc):
                        c.extend(v)
            fin = "arrete" if self.stop_demande.is_set() else "termine"
        except Exception as exc:
            self.message = "Erreur acquisition : " + str(exc).replace("\n", " ")
            fin = "erreur"
            journal(self.message)
        finally:
            self._consigne_zero()
            try:
                self.carte.arreter()
            except Exception:
                pass
        with self.verrou:
            self.etat = fin
        journal(f"Fin d'acquisition ({fin}) : {len(self.donnees[0])} points")

    # -- asservissement de la vitesse du maneton (boucle dans le relais, cadencée par la carte) --
    def depart_asserv(self, p):
        with self.verrou:
            self.exiger_carte()
            if self.carte.simulation:
                raise RuntimeError("Asservissement impossible en mode simulation : "
                                   "initialiser la vraie carte (case simulation décochée)")
            if self.etat == "en_cours":
                raise RuntimeError("Acquisition déjà en cours")
            fe = self.carte.frequence
            duree = float(p.get("duree", 10))
            if not 0.5 <= duree <= 60:
                raise RuntimeError("Durée entre 0,5 et 60 s")
            boucle = "BO" if str(p.get("boucle", "BF")).upper() == "BO" else "BF"
            umax = max(0.0, min(5.0, float(p.get("umax", 5.0))))
            # BO : la consigne est directement la tension du variateur (V), sans correcteur
            # BF : la consigne est une vitesse maneton (tr/min), le correcteur calcule la tension
            cor = None if boucle == "BO" else Correcteur(
                p.get("type", "P"), p.get("K", 0.1), p.get("Ti", 1.0), p.get("a", 4.0),
                p.get("T", 0.2), 1.0 / fe, umax, p.get("dumax", 0.0))
            self.asserv = {
                "cor": cor, "boucle": boucle, "te": 1.0 / fe, "umax": umax,
                "k_gene": float(p["k_gene"]),
                "offset_gene": float(p.get("offset_gene", 0.0)),   # zéro de la génératrice (V), mesuré à l'init
                "fc": float(p.get("fc", 0.0)),
                "consigne": str(p.get("consigne", "echelon")), "valeur": float(p.get("valeur", 30.0)),
                "t0": float(p.get("t0", 0.5)), "pente": float(p.get("pente", 10.0)),
            }
            self.donnees = [[] for _ in range(7)]   # U0..U3, consigne (tr/min en BF, V en BO), mesure filtrée, commande
            self.nb_vise = int(round(duree * fe))
            self.message = ""
            self.stop_demande.clear()
            self.dernier_signe = time.monotonic()
            self.carte.ecrire_ao(0.0)
            self.carte.demarrer_continu()
            self.etat = "en_cours"
            self.fil = threading.Thread(target=self._boucle_asserv, daemon=True)
            self.fil.start()
            if cor is None:
                journal(f"Départ essai en boucle ouverte : {self.nb_vise} points")
            else:
                journal(f"Départ asservissement (boucle fermée) : correcteur {cor.type}, K={cor.K:g}, "
                        f"{self.nb_vise} points")

    def _consigne_t(self, t):
        a = self.asserv
        if t < a["t0"]:
            return 0.0
        if a["consigne"] == "rampe":
            return min(a["valeur"], a["pente"] * (t - a["t0"]))
        return a["valeur"]

    def _boucle_asserv(self):
        a = self.asserv
        cor = a["cor"]
        te = a["te"]
        beta = 1.0 - math.exp(-2 * math.pi * a["fc"] * te) if a["fc"] > 0 else 1.0
        yf = None
        k = 0
        retards = 0
        paquet_max = 1
        try:
            while k < self.nb_vise:
                if self.stop_demande.is_set():
                    break
                if time.monotonic() - self.dernier_signe > DELAI_PAGE_MUETTE:
                    self.message = "Page fermée ou figée : asservissement arrêté par sécurité"
                    self.stop_demande.set()
                    break
                bloc = self.carte.lire_disponibles()
                n = len(bloc[0])
                if n > 1:
                    retards += n - 1
                    paquet_max = max(paquet_max, n)
                lignes = []
                u = 0.0
                for i in range(n):
                    if k >= self.nb_vise:
                        break
                    y = (bloc[2][i] - a["offset_gene"]) * a["k_gene"]   # vitesse maneton (tr/min), zéro mesuré à l'étalonnage
                    yf = y if yf is None else yf + beta * (y - yf)      # filtre du 1er ordre causal
                    r = self._consigne_t(k * te)
                    if cor is None:                                     # boucle ouverte : r en V
                        u = min(max(r, 0.0), a["umax"])
                    elif r <= 0:                                        # consigne nulle (avant t0) :
                        cor.raz()                                       # moteur à l'arrêt, correcteur remis à zéro
                        u = 0.0                                         # (le bruit de mesure ne doit pas le lancer)
                    else:                                               # boucle fermée : r en tr/min
                        u = cor.pas(r - yf)
                    lignes.append((bloc[0][i], bloc[1][i], bloc[2][i], bloc[3][i], r, yf, u))
                    k += 1
                self.carte.ecrire_ao(u)
                with self.verrou:
                    for ligne in lignes:
                        for c, v in zip(self.donnees, ligne):
                            c.append(v)
            fin = "arrete" if self.stop_demande.is_set() else "termine"
        except Exception as exc:
            self.message = "Erreur asservissement : " + str(exc).replace("\n", " ")
            fin = "erreur"
            journal(self.message)
        finally:
            self._consigne_zero()
            try:
                self.carte.arreter()
            except Exception:
                pass
        if retards and fin != "erreur":
            self.message = (self.message + " " if self.message else "") + \
                f"({retards} points traités en retard, jusqu'à {paquet_max} à la fois : la commande a été " \
                f"appliquée avec jusqu'à {1000 * (paquet_max - 1) * te:.0f} ms de retard)"
        with self.verrou:
            self.etat = fin
        journal(f"Fin d'asservissement ({fin}) : {len(self.donnees[0])} points, {retards} en retard")

    def _consigne_zero(self):
        try:
            if self.carte is not None:
                self.carte.ecrire_ao(0.0)
        except Exception as exc:
            journal("Impossible de remettre la consigne à 0 : " + str(exc))

    def nouvelles(self, depuis):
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
        self._consigne_zero()
        if self.etat == "en_cours":
            self.etat = "arrete"
        self.message = self.message or motif

    def fermer(self):
        if self.carte is not None:
            self._consigne_zero()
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
    server_version = "CapsuleuseRelais/" + VERSION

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
                "etat": RELAIS.etat})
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
                                       float(p.get("frequence", 100.0)),
                                       float(p.get("gamme_c", 10.0)), float(p.get("gamme_g", 10.0)))
                return self._repondre(200, dict(ok=True, **r))
            if chemin == "/api/ao":
                return self._repondre(200, {"ok": True, "volts": RELAIS.ecrire_ao(p.get("volts", 0.0))})
            if chemin == "/api/lire":
                return self._repondre(200, {"ok": True, "donnees": RELAIS.lire(p.get("n", 110))})
            if chemin == "/api/asserv":
                RELAIS.depart_asserv(p)
                return self._repondre(200, {"ok": True})
            if chemin == "/api/depart":
                RELAIS.depart(p.get("n", 0), p.get("volts", 0.0))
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
        journal("Consigne variateur remise à 0 V, carte libérée.")
    except Exception:
        pass


def quitter():
    time.sleep(0.3)
    fermeture_propre()
    if SERVEUR is not None:
        SERVEUR.shutdown()


def capter_fermeture_console():
    """Windows : remet la consigne à 0 si l'on ferme la fenêtre noire avec la croix."""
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
    (consigne à 0, carte libérée) quand la page ne l'appelle plus depuis 30 s."""
    while True:
        time.sleep(5)
        if RELAIS.etat != "en_cours" and time.monotonic() - DERNIERE_REQUETE > DELAI_SANS_PAGE:
            journal("Plus de nouvelles de la page depuis 30 s : arrêt du relais.")
            quitter()
            return


def main():
    global RELAIS, SERVEUR
    ap = argparse.ArgumentParser(description="Relais d'acquisition Capsuleuse (NI USB-6008/6009)")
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
    print(f" Relais Capsuleuse v{VERSION}  -  interface : {url}")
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
