# -*- coding: utf-8 -*-
# SympactLab - Copyright (C) 2026 Florian Benardeau (lycée Henri Loritz, Nancy)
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
Relais d'acquisition « Barrière Sympact » (lycée Henri Loritz, SI CPGE).

Rôle : faire le lien entre la carte NI USB-6211 (ou 6008/6009, pilote NI-DAQmx) et
l'interface SympactLab (page HTML ouverte dans le navigateur).

Le relais ne fait AUCUN calcul physique : il lit des tensions brutes et le compteur,
et écrit les deux sorties. Tout le traitement (conversions, vitesses, filtrage,
courbes, export) est fait dans la page HTML.

  - ctr0 : codeur incrémental du moteur
      USB-6211 (carte de la barrière) : décodage X1 (voies A et B), compteur signé
      cadencé par l'horloge des entrées analogiques (une valeur par point)
      USB-6008/6009 : simple comptage des fronts de la voie A (PFI0), lu par blocs
  - 3 entrées différentielles cadencées par la carte (10 000 Hz par défaut, comme Matlab)
      ai1 : potentiomètre (position de la lisse)
      ai2 : jauge de contrainte (couple frein)
      ai3 : image du couple moteur (sortie du variateur)
  - ao0 : sens de rotation (niveau haut = montée, 0 V = descente)
  - ao1 : consigne de vitesse du variateur (0-10 V sur USB-6211, 0-5 V sur USB-6008/6009)

Sécurité : la consigne est remise à 0 V en fin d'acquisition, sur erreur,
sur arrêt, si la page ne donne plus signe de vie pendant une acquisition,
et à la fermeture du relais.

Lancement :   python SympactLab_relais.py            (ouvre le navigateur)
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

VERSION = "1.0"
PAGE = "SympactLab.html"
PORT_DEFAUT = 8766
DELAI_PAGE_MUETTE = 5.0   # s sans nouvelles de la page pendant une acquisition -> arrêt
DELAI_SANS_PAGE = 30.0    # s sans aucune requête de la page (navigateur fermé brutalement) -> arrêt
DELAI_GRACE = 5.0         # s après la fermeture de l'onglet : un rechargement de page annule l'arrêt
JOURNAL_FICHIER = os.path.join(tempfile.gettempdir(), "SympactLab_relais.log")
SANS_CONSOLE = sys.stdout is None   # lancé par pythonw ou exe sans console

if SANS_CONSOLE:   # pythonw / exe fenêtré : la sortie va dans un fichier journal
    try:
        sys.stdout = sys.stderr = open(JOURNAL_FICHIER, "w", encoding="utf-8", buffering=1)
    except OSError:
        sys.stdout = sys.stderr = open(os.devnull, "w")

try:
    import nidaqmx
    from nidaqmx.constants import AcquisitionType, AngleUnits, CountDirection, EncoderType, Edge, TerminalConfiguration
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
            ctypes.windll.user32.MessageBoxW(None, msg, "Relais SympactLab", 0x30 | 0x40000)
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
def umax_produit(produit):
    """Tension maxi des sorties analogiques : 5 V sur USB-6008/6009, 10 V sinon."""
    return 5.0 if "600" in str(produit) else 10.0


def codeur_materiel(produit):
    """Vrai si la carte décode un codeur en quadrature cadencé par l'horloge des mesures."""
    return "600" not in str(produit)


def fmax_produit(produit, nb_voies=3):
    """Fréquence maxi par voie : 10 kéch/s (6008), 48 kéch/s (6009), 250 kéch/s (6211) au total."""
    p = str(produit)
    if "6211" in p or "6210" in p or "6212" in p or "6215" in p or "6218" in p:
        return 250000.0 / nb_voies
    if "6008" in p:
        return 10000.0 / nb_voies
    if "6009" in p:
        return 48000.0 / nb_voies
    return 1.0e9


class CarteNI:
    simulation = False

    def __init__(self, carte, frequence, gammes, umax):
        if not NI_DISPONIBLE:
            raise RuntimeError(
                "Module Python nidaqmx indisponible (" + NI_ERREUR + "). "
                "Lancer « 01-installer.bat » ou : py -m pip install nidaqmx")
        self.carte = carte
        self.frequence = float(frequence)
        self.gammes = [abs(float(g)) for g in gammes]
        self.t_in = None
        self.t_ct = None
        self.t_out = None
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
        fmax = fmax_produit(self.produit)
        if self.frequence > fmax:
            raise RuntimeError(f"{self.produit} : {fmax:.0f} Hz au plus pour 3 voies "
                               f"(réglage actuel {self.frequence:g} Hz, voir l'onglet Réglages)")
        self.umax = min(float(umax), umax_produit(self.produit))
        self.codeur = codeur_materiel(self.produit)
        # ao0 : sens de rotation, ao1 : consigne de vitesse du variateur (écriture logicielle)
        self.t_out = nidaqmx.Task()
        self.t_out.ao_channels.add_ao_voltage_chan(f"{carte}/ao0:1", min_val=0.0, max_val=self.umax)
        self.ecrire_ao(0.0, 0.0)

    def ecrire_ao(self, sens, volts):
        self.t_out.write([float(sens), float(volts)])

    def _taches(self, nb):
        self._fermer_entrees()
        c = nidaqmx.Task()
        if self.codeur:
            # USB-6211 : codeur en quadrature, décodage X1 (comme Matlab), en tops signés,
            # échantillonné sur l'horloge des entrées analogiques : une valeur par point de mesure
            c.ci_channels.add_ci_ang_encoder_chan(f"{self.carte}/ctr0", decoding_type=EncoderType.X_1,
                                                  units=AngleUnits.TICKS, pulses_per_rev=600, initial_angle=0.0)
            c.timing.cfg_samp_clk_timing(self.frequence, source=f"/{self.carte}/ai/SampleClock",
                                         sample_mode=AcquisitionType.FINITE, samps_per_chan=int(nb))
        else:
            # USB-6008/6009 : fronts descendants sur PFI0 (voie A), comptage vers le haut seulement,
            # non cadencé : lu après chaque bloc de tensions
            c.ci_channels.add_ci_count_edges_chan(f"{self.carte}/ctr0", edge=Edge.FALLING,
                                                  initial_count=0, count_direction=CountDirection.COUNT_UP)
        t = nidaqmx.Task()
        for k, g in zip((1, 2, 3), self.gammes):
            t.ai_channels.add_ai_voltage_chan(f"{self.carte}/ai{k}", terminal_config=TerminalConfiguration.DIFF,
                                              min_val=-g, max_val=g)
        t.timing.cfg_samp_clk_timing(self.frequence, sample_mode=AcquisitionType.FINITE,
                                     samps_per_chan=int(nb))
        self.t_ct, self.t_in = c, t

    def demarrer(self, nb):
        self._taches(nb)
        self.t_ct.start()                  # 6211 : compteur armé, il attend l'horloge des entrées
        self.c0 = 0 if self.codeur else self.t_ct.read()
        self.t_in.start()

    def lire_bloc(self, nb):
        """nb points des 3 voies (cadencés par la carte) + le compteur :
        6211 : une valeur par point (liste) ; 6008/6009 : une seule valeur lue après le bloc."""
        d = self.t_in.read(number_of_samples_per_channel=int(nb), timeout=nb / self.frequence + 3.0)
        if d and not isinstance(d[0], list):
            d = [[v] for v in d]
        if self.codeur:
            n = self.t_ct.read(number_of_samples_per_channel=int(nb), timeout=nb / self.frequence + 3.0)
            if not isinstance(n, list):
                n = [n]
            return d, [int(round(v)) for v in n]
        return d, int(self.t_ct.read()) - int(self.c0)

    def lire_bloquant(self, nb):
        """Lecture courte (vérification à l'initialisation) : tensions + tops comptés."""
        self.demarrer(nb)
        d, n = self.lire_bloc(nb)
        self._fermer_entrees()
        if isinstance(n, list):
            n = (n[-1] - n[0]) if n else 0
        return d, n

    def arreter(self):
        self._fermer_entrees()

    def _fermer_entrees(self):
        for nom in ("t_in", "t_ct"):
            t = getattr(self, nom)
            if t is not None:
                for f in (t.stop, t.close):
                    try:
                        f()
                    except Exception:
                        pass
                setattr(self, nom, None)

    def fermer(self):
        self._fermer_entrees()
        if self.t_out is not None:
            try:
                self.t_out.write([0.0, 0.0])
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
# Carte simulée : barrière Sympact fictive, pour tester sans matériel
# ---------------------------------------------------------------------------
class CarteSimulee:
    simulation = True
    produit = "simulation (USB-6211)"
    codeur = True
    TOPS = 600            # codeur : tops par tour (voie A seule)
    RAPPORT = 90.0        # moteur -> lisse (90 tours moteur pour 1 tour de lisse, valeur fictive)
    N_MAX = 1350.0        # tr/min à 100 % (valeur fictive)

    def __init__(self, carte, frequence, gammes, umax):
        self.carte = carte
        self.frequence = float(frequence)
        self.umax = float(umax)
        self.sens = 0.0
        self.volts = 0.0
        self.w = 0.0          # vitesse moteur (tr/min, signée)
        self.th_m = 0.0       # angle moteur (tours, signé)
        self.lisse = 0.0      # angle lisse (deg), 0 = fermée, 90 = ouverte
        self.tops = 0.0       # codeur X1 signé (comme la USB-6211)
        self.t0 = None
        self.k = 0

    def ecrire_ao(self, sens, volts):
        self.sens = float(sens)
        self.volts = max(0.0, min(self.umax, float(volts)))

    def _echantillon(self):
        dt = 1.0 / self.frequence
        signe = 1.0 if self.sens > self.umax / 2 else -1.0       # niveau haut = montée
        cible = signe * self.N_MAX * self.volts / self.umax
        # fins de course : la lisse s'arrête à 0° et à 90°
        if (signe > 0 and self.lisse >= 90.0) or (signe < 0 and self.lisse <= 0.0):
            cible = 0.0
        self.w += (cible - self.w) * dt / 0.08
        d_tours = self.w / 60.0 * dt
        self.th_m += d_tours
        self.tops += d_tours * self.TOPS
        self.lisse = min(90.0, max(0.0, self.lisse + d_tours * 360.0 / self.RAPPORT))
        if self.lisse in (0.0, 90.0):
            self.w *= 0.5
        g = random.gauss
        th = math.radians(self.lisse)
        c_frein = 3.0 * math.cos(th) * (1 if self.w >= 0 else 0.6) + 0.02 * self.w / 60  # poids de la lisse
        c_mot = (abs(c_frein) / 15 + 0.05) if abs(self.w) > 5 else 0.0   # réducteur + rendement fictifs
        u_pot = 8.45 + (2.13 - 8.45) * self.lisse / 90.0 + g(0, 0.003)
        u_jauge = (c_frein - 0.4) / (50 / 10 * 9.81 * 0.1) + g(0, 0.004)
        u_cmot = c_mot / (3 * 0.53 / 10) + g(0, 0.01)
        return u_pot, u_jauge, u_cmot, int(math.floor(self.tops - self.c0))

    def demarrer(self, nb):
        self.t0, self.k = None, 0
        self.c0 = math.floor(self.tops)

    def lire_bloc(self, nb):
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
        return cols[:3], cols[3]

    def lire_bloquant(self, nb):
        self.demarrer(nb)
        d, n = self.lire_bloc(nb)
        self.t0 = None
        return d, (n[-1] - n[0]) if n else 0

    def arreter(self):
        self.t0 = None

    def fermer(self):
        self.volts = 0.0


# ---------------------------------------------------------------------------
# Gestion de l'acquisition (un seul client : la page)
#   données renvoyées à la page : [compteur (tops), U ai1, U ai2, U ai3]
#   USB-6211 : une valeur de compteur par point ; USB-6008/6009 : une par bloc (la page interpole)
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
        self.sens = 0.0
        self.stop_demande = threading.Event()
        self.fil = None
        self.dernier_signe = time.monotonic()

    def initialiser(self, carte="Dev1", simulation=False, frequence=10000.0, gammes=(10, 10, 10), umax=10.0):
        self.arreter("Réinitialisation")
        with self.verrou:
            self.fermer()
            self.etat, self.message = "attente", ""
            cls = CarteSimulee if (simulation or self.simulation_forcee) else CarteNI
            self.carte = cls(carte, frequence, gammes, umax)
            journal(f"Carte initialisée : {carte} ({self.carte.produit}), {frequence:g} Hz, "
                    f"sorties 0-{self.carte.umax:g} V")
            return {"simulation": self.carte.simulation, "carte": carte,
                    "produit": self.carte.produit, "umax": self.carte.umax,
                    "codeur": bool(getattr(self.carte, "codeur", False))}

    def exiger_carte(self):
        if self.carte is None:
            raise RuntimeError("Veuillez d'abord initialiser la carte")

    def borne(self, v):
        return max(0.0, min(self.carte.umax, float(v)))

    def ecrire_ao(self, sens, volts):
        with self.verrou:
            self.exiger_carte()
            s, v = self.borne(sens), self.borne(volts)
            self.carte.ecrire_ao(s, v)
            self.sens = s
            return s, v

    def lire(self, nb):
        with self.verrou:
            self.exiger_carte()
            if self.etat == "en_cours":
                raise RuntimeError("Acquisition déjà en cours")
            d, n = self.carte.lire_bloquant(int(nb))
            return {"tensions": d, "tops": n}

    def depart(self, nb, sens, volts):
        with self.verrou:
            self.exiger_carte()
            if self.etat == "en_cours":
                raise RuntimeError("Acquisition déjà en cours")
            nb = int(nb)
            if nb < 10:
                raise RuntimeError("Durée trop courte")
            self.donnees = [[], [], [], []]
            self.nb_vise = nb
            self.bloc = max(10, int(round(self.carte.frequence / 20)))   # blocs de 50 ms
            self.message = ""
            self.stop_demande.clear()
            self.dernier_signe = time.monotonic()
            s, v = self.borne(sens), self.borne(volts)
            self.sens = s
            self.carte.ecrire_ao(s, 0.0)          # sens d'abord, moteur encore à l'arrêt
            time.sleep(0.05)
            self.carte.demarrer(nb)
            self.carte.ecrire_ao(s, v)            # puis consigne de vitesse, écrite une seule fois
            self.etat = "en_cours"
            self.fil = threading.Thread(target=self._boucle, daemon=True)
            self.fil.start()
            journal(f"Départ cycle : {nb} points, sens {s:.2f} V, consigne {v:.3f} V")

    def _boucle(self):
        try:
            while len(self.donnees[1]) < self.nb_vise:
                if self.stop_demande.is_set():
                    break
                if time.monotonic() - self.dernier_signe > DELAI_PAGE_MUETTE:
                    self.message = "Page fermée ou figée : acquisition arrêtée par sécurité"
                    self.stop_demande.set()
                    break
                reste = self.nb_vise - len(self.donnees[1])
                n = min(self.bloc, reste)
                bloc, tops = self.carte.lire_bloc(n)
                with self.verrou:
                    if isinstance(tops, list):     # 6211 : une valeur par point
                        self.donnees[0].extend(tops)
                    else:                          # 6008/6009 : valeur lue en fin de bloc, null ailleurs
                        self.donnees[0].extend([None] * (n - 1) + [tops])
                    for c, v in zip(self.donnees[1:], bloc):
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
        journal(f"Fin d'acquisition ({fin}) : {len(self.donnees[1])} points")

    def _consigne_zero(self):
        """Consigne de vitesse à 0 V (le sens est gardé, comme dans le programme Matlab)."""
        try:
            if self.carte is not None:
                self.carte.ecrire_ao(self.sens, 0.0)
        except Exception as exc:
            journal("Impossible de remettre la consigne à 0 : " + str(exc))

    def nouvelles(self, depuis):
        with self.verrou:
            self.dernier_signe = time.monotonic()
            depuis = max(0, int(depuis))
            return {
                "etat": self.etat,
                "message": self.message,
                "total": len(self.donnees[1]),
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
            try:
                self.carte.ecrire_ao(0.0, 0.0)
            except Exception:
                pass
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
    server_version = "SympactRelais/" + VERSION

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
                                       float(p.get("frequence", 10000.0)),
                                       [float(g) for g in p.get("gammes", [10, 10, 10])][:3],
                                       float(p.get("umax", 10.0)))
                return self._repondre(200, dict(ok=True, **r))
            if chemin == "/api/ao":
                s, v = RELAIS.ecrire_ao(p.get("sens", 0.0), p.get("volts", 0.0))
                return self._repondre(200, {"ok": True, "sens": s, "volts": v})
            if chemin == "/api/lire":
                return self._repondre(200, dict(ok=True, **RELAIS.lire(p.get("n", 500))))
            if chemin == "/api/depart":
                RELAIS.depart(p.get("n", 0), p.get("sens", 0.0), p.get("volts", 0.0))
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
        journal("Sorties remises à 0 V, carte libérée.")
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
    ap = argparse.ArgumentParser(description="Relais d'acquisition Barrière Sympact (NI USB-6211, 6008/6009)")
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
    print(f" Relais SympactLab v{VERSION}  -  interface : {url}")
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
