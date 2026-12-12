# -*- coding: utf-8 -*-
"""
Relais d'acquisition « Berceau bébé » (Moby-CREA instrumenté, lycée Henri Loritz, SI CPGE).

Rôle : faire le lien entre la carte NI USB-6008 / USB-6009 (pilote NI-DAQmx) et
l'interface BerceBBLab (page HTML ouverte dans le navigateur).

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

Lancement :   python BerceBBLab_relais.py            (ouvre le navigateur)
Options   :   --port 8768   --simulation   --pas-de-navigateur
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
                    gamme=10.0, rse=True):
        self.arreter("Réinitialisation")
        with self.verrou:
            self.fermer()
            self.etat, self.message = "attente", ""
            voies = voies or [f"ai{k}" for k in range(NB_AI)]
            lignes = lignes if lignes is not None else ["port0/line0", "port0/line1"]
            cls = CarteSimulee if (simulation or self.simulation_forcee) else CarteNI
            self.carte = cls(carte, frequence, voies, lignes, gamme, rse)
            journal(f"Carte initialisée : {carte} ({self.carte.produit}), {frequence:g} Hz par voie, "
                    f"voies {', '.join(voies)}")
            return {"simulation": self.carte.simulation, "carte": carte, "produit": self.carte.produit,
                    "fmax": fmax_produit(self.carte.produit, NB_AI)}

    def exiger_carte(self):
        if self.carte is None:
            raise RuntimeError("Veuillez d'abord initialiser la carte")

    def lire(self, nb):
        with self.verrou:
            self.exiger_carte()
            if self.etat == "en_cours":
                raise RuntimeError("Acquisition déjà en cours")
            d, di = self.carte.lire_bloquant(int(nb))
            return {"tensions": d, "logiques": di}

    def depart(self, nb):
        with self.verrou:
            self.exiger_carte()
            if self.etat == "en_cours":
                raise RuntimeError("Acquisition déjà en cours")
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
                                       float(p.get("frequence", 2000.0)),
                                       [str(v) for v in p.get("voies", [])][:NB_AI] or None,
                                       [str(v) for v in p.get("lignes", ["port0/line0", "port0/line1"])][:NB_DI],
                                       float(p.get("gamme", 10.0)), bool(p.get("rse", True)))
                return self._repondre(200, dict(ok=True, **r))
            if chemin == "/api/lire":
                return self._repondre(200, dict(ok=True, **RELAIS.lire(p.get("n", 500))))
            if chemin == "/api/depart":
                RELAIS.depart(p.get("n", 0))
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


def main():
    global RELAIS, SERVEUR
    ap = argparse.ArgumentParser(description="Relais d'acquisition Berceau bébé (NI USB-6008/6009)")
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
    print(f" Relais BerceBBLab v{VERSION}  -  interface : {url}")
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
