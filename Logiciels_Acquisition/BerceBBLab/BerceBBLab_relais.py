# -*- coding: utf-8 -*-
"""
Relais d'acquisition « Berceau bébé » (Moby-CREA instrumenté, lycée Henri Loritz, SI CPGE).

Rôle : faire le lien entre l'Arduino Leonardo de la carte du berceau (câble USB, port COM) et
l'interface BerceBBLab (page HTML ouverte dans le navigateur).

Le relais interroge l'Arduino avec le protocole Moby-CREA (requêtes de lecture I, A, C, T, V, F, ?). Il ne
commande les moteurs que depuis l'onglet Pilotage, après un clic sur Marche : H10 (pilotage par le PC),
P05 / P06 (PWM des moteurs H et V), puis P05000 P06000 L10 (arrêt et retour au pupitre) en fin de durée,
sur Arrêt, Arrêt d'urgence, fermeture de la page, page muette 1,5 s ou fermeture du relais. Toute autre
commande (R, H08, L…) est refusée. Il ne reprogramme pas l'Arduino.

Chaque réponse est découpée en nombres ; la page choisit quelle colonne correspond à quelle grandeur
(onglet Réglages). Les réponses brutes sont visibles dans le moniteur série de l'onglet Accueil. Tout le
traitement (conversions, vitesses, filtrage, courbes, export) est fait dans la page.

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
DELAI_PAGE_MUETTE = 5.0   # s sans nouvelles de la page pendant une acquisition -> arrêt
DELAI_SANS_PAGE = 30.0    # s sans aucune requête de la page (navigateur fermé brutalement) -> arrêt
DELAI_PILOTE_MUET = 1.5   # s sans nouvelles de la page pendant un pilotage -> moteurs arrêtés
DUREE_PILOTE_MAX = 120.0  # s, durée maximale d'un pilotage
DELAI_GRACE = 5.0         # s après la fermeture de l'onglet : un rechargement de page annule l'arrêt
JOURNAL_FICHIER = os.path.join(tempfile.gettempdir(), "BerceBBLab_relais.log")
SANS_CONSOLE = sys.stdout is None   # lancé par pythonw ou exe sans console

if SANS_CONSOLE:   # pythonw / exe fenêtré : la sortie va dans un fichier journal
    try:
        sys.stdout = sys.stderr = open(JOURNAL_FICHIER, "w", encoding="utf-8", buffering=1)
    except OSError:
        sys.stdout = sys.stderr = open(os.devnull, "w")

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
# Berceau simulé (balancement horizontal + vertical), pour tester sans matériel ;
# valeurs voisines du dossier technique, mais format de ligne inventé
# ---------------------------------------------------------------------------
class BerceauSimule:
    N_H = 3000.0      # tr/min, moteur horizontal (fictif)
    N_V = 2400.0      # tr/min, moteur vertical (fictif)
    RED_H = 120.0     # réduction moteur -> excentrique horizontal (fictive)
    RED_V = 60.0      # réduction moteur -> manivelle verticale (fictive)

    def __init__(self):
        self.t = 0.0
        self.th_h = 0.0     # angle moteur horizontal (tours)
        self.th_v = 0.0
        self.pilote = None  # None = pupitre ; sinon [rapport H, rapport V] entre 0 et 1 (pilotage par le PC)
        self.mh = self.mv = 0.0

    def pas(self, dt):
        """Avance de dt secondes ; renvoie X, Y (mm), Ih, Iv (A), Uh, Uv (V), Nh, Nv (tr/min), Bh, Bv."""
        # le berceau démarre au bout de 0,5 s, avec une ondulation de vitesse (charge de l'excentrique)
        if self.pilote is None:
            mh = 0.0 if self.t < 0.5 else min(1.0, (self.t - 0.5) / 0.6)
            mv = 0.0 if self.t < 0.8 else min(1.0, (self.t - 0.8) / 0.6)
        else:                     # pilotage par le PC : vitesse proportionnelle au rapport cyclique (1er ordre, 0,3 s)
            mh = self.mh + (self.pilote[0] - self.mh) * dt / 0.3
            mv = self.mv + (self.pilote[1] - self.mv) * dt / 0.3
        self.mh, self.mv = mh, mv
        ex_h = 2 * math.pi * self.th_h / self.RED_H
        ex_v = 2 * math.pi * self.th_v / self.RED_V
        wh = mh * self.N_H * (1 + 0.08 * math.sin(2 * ex_h))
        wv = mv * self.N_V * (1 + 0.15 * math.sin(ex_v))
        self.th_h += wh / 60.0 * dt
        self.th_v += wv / 60.0 * dt
        self.t += dt
        g = random.gauss
        re, lb = 37.0, 97.0          # excentrique + bielle : position du chariot, centrée
        x = re * math.cos(ex_h) + math.sqrt(lb * lb - (re * math.sin(ex_h)) ** 2) - lb + g(0, 0.05)
        y = 1.2 * 20.0 * math.sin(ex_v) + g(0, 0.05)     # manivelle Re = 20 mm, pantographe fictif ×1,2
        ih = mh * (0.18 + 0.05 * math.sin(2 * ex_h)) + g(0, 0.004)
        iv = mv * (0.35 + 0.20 * math.sin(ex_v + 0.6)) + g(0, 0.006)
        uh = mh * (6.0 + 0.3 * math.sin(2 * ex_h)) + g(0, 0.01)
        uv = mv * (7.5 + 0.6 * math.sin(ex_v)) + g(0, 0.01)
        bh = 1 if mh > 0 and (ex_h / (2 * math.pi)) % 1.0 < 0.06 else 0
        bv = 1 if mv > 0 and (ex_v / (2 * math.pi)) % 1.0 < 0.06 else 0
        return x, y, ih, iv, uh, uv, wh, wv, bh, bv


# ---------------------------------------------------------------------------
# Arduino Leonardo du berceau (port série USB, 115 200 bauds)
# Protocole Moby-CREA (notice « Communication Arduino ») : chaque commande finit par « # »,
# les réponses sont séparées par « ; » et « F# » termine la ligne. Exemple :
#   I13#I12#C0#C1#A04#A05#A03#A02#T2#T3#A06#F#  ->  1;0;656;0;598;563;513;463;2004;50000;181;
# SÉCURITÉ : la requête d'interrogation ne peut contenir que des lectures (liste blanche ci-dessous).
# Le pilotage (H10, L10, P05xxx, P06xxx) passe par une seconde liste blanche, seulement pendant un
# pilotage lancé depuis la page ; R (remise à zéro des compteurs), H08/H09 et les autres sorties sont refusées.
# ---------------------------------------------------------------------------
import re
NOMBRE = re.compile(r"[-+]?(?:\d+[.,]?\d*|[.,]\d+)(?:[eE][-+]?\d+)?")
VID_ARDUINO = ("2341", "2A03", "1B4F", "239A")
COMMANDE_LECTURE = re.compile(r"^(\?|V|F|I\d\d|A\d\d|C[01]|T[23])$")
REQUETE_DEFAUT = "I13#I12#C1#C0#A01#A00#A05#A04#A02#A03#A06#F#"
# Pilotage (onglet Pilotage seulement, après un clic sur Marche) : relais de pilotage par le PC (H10 / L10),
# PWM du moteur horizontal (P05) et vertical (P06). Rien d'autre ne peut être envoyé.
COMMANDE_PILOTE = re.compile(r"^(H10|L10|P0[56](\d{3}))$")
ARRET_MOTEURS = b"P05000#P06000#L10#"


def verifier_requete(req):
    """Requête d'interrogation nettoyée (se termine par F#) ; refuse toute commande autre que de lecture."""
    req = re.sub(r"\s+", "", str(req or "")).upper() or REQUETE_DEFAUT
    cmds = [c for c in req.split("#") if c]
    for c in cmds:
        if not COMMANDE_LECTURE.match(c):
            raise RuntimeError(f"Commande « {c}# » refusée : seules les lectures (I, A, C, T, V, F, ?) "
                               "sont permises, le berceau reste piloté par son pupitre")
    if not cmds or cmds[-1] != "F":
        cmds.append("F")
    if len(cmds) > 40:
        raise RuntimeError("Requête trop longue (40 commandes au plus)")
    return "#".join(cmds) + "#"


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


def choisir_port(port):
    if port:
        return port
    vus = [p for p in ports_serie() if p["arduino"]]
    if not vus:
        raise RuntimeError("Aucun Arduino détecté : câble USB du berceau branché ? (ports vus : "
                           + (", ".join(p["port"] for p in ports_serie()) or "aucun") + ")")
    return vus[0]["port"]


class SourceSerie:
    """Interroge l'Arduino en boucle avec la requête de lecture et range chaque réponse (une ligne)."""
    simulation = False
    MAX_MONITEUR = 400

    def __init__(self, port, baud=115200, requete=REQUETE_DEFAUT, periode=0.01):
        if not SERIE_DISPONIBLE:
            raise RuntimeError("Module Python pyserial indisponible (" + SERIE_ERREUR + "). "
                               "Lancer « 01-installer.bat » ou : py -m pip install pyserial")
        self.requete = verifier_requete(requete).encode("ascii")
        self.periode = max(0.0, float(periode))
        port = choisir_port(port)
        self.port = port
        try:
            self.s = serial.Serial()
            self.s.port, self.s.baudrate, self.s.timeout, self.s.write_timeout = port, int(baud), 0.5, 1.0
            self.s.dtr = True
            self.s.open()
        except Exception as exc:
            raise RuntimeError(f"Impossible d'ouvrir {port} : {exc} (port déjà ouvert par un autre logiciel ?)")
        self._init_commun()
        try:
            time.sleep(0.3)
            self.s.reset_input_buffer()
            accueil = self.echange(b"?#")
            if "ok" not in accueil.lower():
                time.sleep(1.5)            # la liaison peut mettre un peu de temps à s'établir
                self.s.reset_input_buffer()
                accueil = self.echange(b"?#")
            if "ok" not in accueil.lower():
                raise RuntimeError(f"l'Arduino ne répond pas « ok » à « ?# » (reçu : {accueil[:60]!r}) : "
                                   "mauvais port, mauvais débit ou autre programme dans l'Arduino ?")
            self._ajouter("?# -> " + accueil, garder=False)
            self.version = self.echange(b"V#F#").strip(" ;")
            self._ajouter("V#F# -> " + self.version, garder=False)
        except Exception:
            self.fermer()
            raise
        # V# : version du programme chargé dans l'Arduino (certains programmes ne la donnent pas)
        self.produit = f"Moby-CREA sur {port}" + (f" (programme Arduino {self.version})" if self.version not in ("", "?") else "")
        self.fil = threading.Thread(target=self._interroger, daemon=True)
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
        self.version = ""
        self.verrou_s = threading.Lock()   # un seul accès au port à la fois
        self.file_pilote = []              # commandes de pilotage en attente (envoyées par le fil d'interrogation)
        self.pilote_actif = False

    def echange(self, cmd):
        """Envoie une requête de lecture (déjà vérifiée) et renvoie la ligne de réponse."""
        with self.verrou_s:
            self.s.write(cmd)
            r = self.s.readline()
        self.octets += len(r)
        return r.decode("latin-1", "replace").strip()

    def ecrire_pilote(self, cmds):
        """Écrit des commandes de pilotage (sans réponse attendue), puis vide l'entrée."""
        with self.verrou_s:
            self.s.write(cmds)
            self.s.flush()
            time.sleep(0.005)
            self.s.reset_input_buffer()

    def piloter(self, *cmds):
        """Met en file des commandes de pilotage vérifiées (H10, L10, P05xxx, P06xxx)."""
        for c in cmds:
            m = COMMANDE_PILOTE.match(c)
            if not m or (m.group(2) and int(m.group(2)) > 255):
                raise RuntimeError(f"Commande de pilotage « {c}# » refusée")
        with self.verrou:
            self.file_pilote.extend(cmds)
            if "H10" in cmds:
                self.pilote_actif = True

    def arret_moteurs(self):
        """Arrêt immédiat : PWM à 0 sur les deux moteurs et retour au pupitre (écrit tout de suite)."""
        with self.verrou:
            self.file_pilote = []
        if not self.pilote_actif:
            return
        try:
            self.ecrire_pilote(ARRET_MOTEURS)
            self._ajouter("(pilotage) " + ARRET_MOTEURS.decode(), garder=False)
            journal("Moteurs arrêtés, retour au pupitre (P05000 P06000 L10)")
        except Exception as exc:
            journal("Arrêt des moteurs impossible : " + str(exc))
        self.pilote_actif = False

    def _ajouter(self, texte, t=None, garder=True):
        t = time.monotonic() if t is None else t
        with self.verrou:
            self.n_lignes += 1
            self.moniteur.append((self.n_lignes, round(t - self.t0, 4), texte[:300]))
            if len(self.moniteur) > self.MAX_MONITEUR:
                del self.moniteur[:len(self.moniteur) - self.MAX_MONITEUR]
            if garder and self.enregistre:
                v = nombres(texte)
                if v:
                    self.lignes.append([round(t - self.t_dep, 5), v])

    def _interroger(self):
        echecs = 0
        while self.actif:
            t1 = time.monotonic()
            with self.verrou:
                a_envoyer, self.file_pilote = self.file_pilote, []
            if a_envoyer:
                try:
                    txt = "#".join(a_envoyer) + "#"
                    self.ecrire_pilote(txt.encode("ascii"))
                    self._ajouter("(pilotage) " + txt, garder=False)
                except Exception as exc:
                    self.erreur = "Liaison série perdue : " + str(exc)
                    journal(self.erreur)
                    break
            try:
                rep = self.echange(self.requete)
            except Exception as exc:
                if self.actif:
                    self.erreur = "Liaison série perdue : " + str(exc)
                    journal(self.erreur)
                break
            if rep:
                echecs = 0
                self._ajouter(rep, (t1 + time.monotonic()) / 2)   # instant milieu de l'échange
            else:
                echecs += 1
                if echecs == 4:
                    self._ajouter("(pas de réponse de l'Arduino)", garder=False)
                try:
                    self.s.reset_input_buffer()
                except Exception:
                    pass
            reste = self.periode - (time.monotonic() - t1)
            if reste > 0:
                time.sleep(reste)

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
        self.arret_moteurs()
        self.actif = False
        self.enregistre = False
        fil = getattr(self, "fil", None)
        if fil is not None and fil.is_alive() and fil is not threading.current_thread():
            fil.join(timeout=1.5)
        try:
            self.s.close()
        except Exception:
            pass


class SourceSerieSimulee(SourceSerie):
    """Moby-CREA fictif qui répond au même protocole (valeurs brutes 0-1023, compteurs, butées)."""
    simulation = True

    def __init__(self, port="", baud=115200, requete=REQUETE_DEFAUT, periode=0.01):
        self.requete = verifier_requete(requete).encode("ascii")
        self.periode = max(0.004, float(periode))
        self.s = None
        self.port = port or "COM (simulé)"
        self._init_commun()
        self.sim = BerceauSimule()
        self.t_sim = time.monotonic()
        self.cpt = [0.0, 0.0]       # C0 (broche 2, vertical), C1 (broche 3, horizontal)
        self.etat_sim = (0, 0, 0, 0, 0, 0, 0, 0, 0, 0)
        self.version = self.echange(b"V#F#").strip(" ;")
        self._ajouter("?# -> " + self.echange(b"?#"), garder=False)
        self.produit = f"Moby-CREA simulé (programme {self.version})"
        self.fil = threading.Thread(target=self._interroger, daemon=True)
        self.fil.start()

    def _avancer(self):
        t = time.monotonic()
        n = max(0, int((t - self.t_sim) / 0.001))
        for _ in range(n):
            self.etat_sim = self.sim.pas(0.001)
            wh, wv = self.etat_sim[6], self.etat_sim[7]
            # disques codeurs sur les poulies : 6 faces en H (poulie = 6/11 moteur), 8 faces en V (poulie = 11/42 moteur)
            self.cpt[1] += wh / 60.0 * 6 * (6 / 11) * 0.001
            self.cpt[0] += wv / 60.0 * 8 * (11 / 42) * 0.001
        self.t_sim += n * 0.001

    def ecrire_pilote(self, cmds):
        for c in cmds.decode("ascii").split("#"):
            if c == "H10":
                self.sim.pilote = [0.0, 0.0]
            elif c == "L10":
                self.sim.pilote = None
            elif c[:3] in ("P05", "P06") and self.sim.pilote is not None:
                self.sim.pilote[0 if c[:3] == "P05" else 1] = int(c[3:]) / 255.0

    def echange(self, cmd):
        time.sleep(0.003)                                   # durée d'un échange USB
        self._avancer()
        x, y, ih, iv, uh, uv, wh, wv, bh, bv = self.etat_sim
        ua = 12.8 + random.gauss(0, 0.05)
        pt = lambda u: str(max(0, min(1023, int(round(u * 1023 / 5)))))
        val = {"A00": pt(2.5 + y / 12.5), "A01": pt(2.5 + x / 20.0), "A02": pt(uh / 3.3),
               "A03": pt((ua - uv) / 3.3), "A04": pt(2.5 + iv * 0.185), "A05": pt(2.5 - ih * 0.185),
               "A06": pt(ua / 3.3), "I13": str(bh), "I12": str(bv),
               "C0": str(int(self.cpt[0])), "C1": str(int(self.cpt[1])), "T2": "50000", "T3": "50000"}
        rep = ""
        for c in cmd.decode("ascii").split("#"):
            if c == "?":
                return "ok"
            if c == "V":
                rep += "simu-1.0;"
            elif c == "F":
                return rep
            elif c:
                rep += val.get(c, "0") + ";"
        return rep


# ---------------------------------------------------------------------------
# Gestion de l'acquisition (un seul client : la page)
#   données renvoyées à la page : lignes [t (s depuis le départ), [nombres de la ligne]]
# ---------------------------------------------------------------------------
class Relais:
    def __init__(self, simulation_forcee=False):
        self.verrou = threading.RLock()
        self.source = None
        self.simulation_forcee = simulation_forcee
        self.etat = "attente"        # attente | en_cours | termine | arrete | erreur
        self.message = ""
        self.duree = 0.0
        self.stop_demande = threading.Event()
        self.fil = None
        self.dernier_signe = time.monotonic()
        self.pilote = False

    def initialiser(self, simulation=False, port_com="", baud=115200, requete=REQUETE_DEFAUT, periode=0.01):
        self.arreter("Réinitialisation")
        with self.verrou:
            self.fermer()
            self.etat, self.message = "attente", ""
            cls = SourceSerieSimulee if (simulation or self.simulation_forcee) else SourceSerie
            self.source = cls(port_com, baud, requete, periode)
            journal(f"Source initialisée : {self.source.produit}")
            return {"simulation": self.source.simulation, "port": self.source.port, "produit": self.source.produit}

    def moniteur(self, depuis):
        c = self.source
        if c is None:
            return {"lignes": [], "total": 0, "octets": 0, "erreur": ""}
        l, n, o = c.lignes_moniteur(int(depuis))
        return {"lignes": l, "total": n, "octets": o, "erreur": c.erreur}

    def exiger_source(self):
        if self.source is None:
            raise RuntimeError("Veuillez d'abord initialiser la liaison avec l'Arduino")

    @staticmethod
    def _pwm(pct):
        pct = float(pct)
        if not 0.0 <= pct <= 100.0:
            raise RuntimeError("Rapport cyclique hors de 0-100 %")
        return int(round(pct * 255 / 100))

    def depart(self, duree, pilote=None):
        with self.verrou:
            self.exiger_source()
            if self.etat == "en_cours":
                raise RuntimeError("Acquisition déjà en cours")
            self.duree = float(duree)
            if self.duree < 0.2:
                raise RuntimeError("Durée trop courte")
            self.message = ""
            self.stop_demande.clear()
            self.dernier_signe = time.monotonic()
            self.pilote = pilote is not None
            if self.pilote:
                h, v = self._pwm(pilote.get("h", 0)), self._pwm(pilote.get("v", 0))
                if self.duree > DUREE_PILOTE_MAX:
                    raise RuntimeError(f"Durée de pilotage limitée à {DUREE_PILOTE_MAX:g} s")
            self.source.demarrer()
            if self.pilote:
                self.source.piloter("H10", f"P05{h:03d}", f"P06{v:03d}")
                journal(f"Pilotage par le PC : PWM H {h}/255, V {v}/255")
            self.etat = "en_cours"
            self.fil = threading.Thread(target=self._boucle, daemon=True)
            self.fil.start()
            journal(f"Départ mesure : {self.duree:g} s")

    def _boucle(self):
        t0 = time.monotonic()
        fin = "termine"
        while time.monotonic() - t0 < self.duree:
            if self.stop_demande.is_set():
                fin = "arrete"
                break
            if time.monotonic() - self.dernier_signe > (DELAI_PILOTE_MUET if self.pilote else DELAI_PAGE_MUETTE):
                self.message = "Page fermée ou figée : acquisition arrêtée par sécurité"
                fin = "arrete"
                break
            if self.source.erreur:
                self.message, fin = self.source.erreur, "erreur"
                break
            time.sleep(0.02)
        if self.pilote:
            self.source.arret_moteurs()
            self.pilote = False
        self.source.arreter()
        with self.verrou:
            self.etat = fin
        journal(f"Fin d'acquisition ({fin}) : {self.source.extraire(0)[1]} lignes")

    def pilote_maj(self, pilote):
        """Change les rapports cycliques pendant un pilotage en cours."""
        if self.etat != "en_cours" or not self.pilote or self.source is None:
            raise RuntimeError("Aucun pilotage en cours")
        self.dernier_signe = time.monotonic()
        self.source.piloter(f"P05{self._pwm(pilote.get('h', 0)):03d}", f"P06{self._pwm(pilote.get('v', 0)):03d}")

    def urgence(self):
        if self.source is not None:
            self.source.arret_moteurs()
        self.arreter("Arrêt d'urgence")

    def nouvelles(self, depuis):
        self.dernier_signe = time.monotonic()
        if self.source is None:
            return {"etat": self.etat, "message": self.message, "total": 0, "lignes": []}
        l, n = self.source.extraire(max(0, int(depuis)))
        return {"etat": self.etat, "message": self.message, "total": n, "lignes": l}

    def arreter(self, motif="Arrêt demandé"):
        self.stop_demande.set()
        if self.pilote and self.source is not None:
            self.source.arret_moteurs()
        fil = self.fil
        if fil is not None and fil.is_alive() and fil is not threading.current_thread():
            fil.join(timeout=3.0)
        if self.etat == "en_cours":
            self.etat = "arrete"
        self.message = self.message or motif

    def fermer(self):
        if self.source is not None:
            try:
                self.source.fermer()
            except Exception:
                pass
            self.source = None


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
                "ok": True, "version": VERSION, "simulation_forcee": RELAIS.simulation_forcee,
                "initialisee": RELAIS.source is not None,
                "simulation": bool(RELAIS.source and RELAIS.source.simulation),
                "etat": RELAIS.etat, "serie": SERIE_DISPONIBLE, "serie_erreur": SERIE_ERREUR,
                "ports": ports_serie(), "requete_defaut": REQUETE_DEFAUT})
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
        # JSON obligatoire + hôte local : une page web tierce ne peut pas commander le relais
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
                r = RELAIS.initialiser(bool(p.get("simulation", False)), str(p.get("port_com", "")).strip(),
                                       int(p.get("baud", 115200)), str(p.get("requete", REQUETE_DEFAUT)),
                                       float(p.get("periode_ms", 10)) / 1000.0)
                return self._repondre(200, dict(ok=True, **r))
            if chemin == "/api/depart":
                pil = p.get("pilote")
                RELAIS.depart(float(p.get("duree", 0.0)), pil if isinstance(pil, dict) else None)
                return self._repondre(200, {"ok": True})
            if chemin == "/api/pilote":
                RELAIS.pilote_maj(p)
                return self._repondre(200, {"ok": True})
            if chemin == "/api/urgence":
                RELAIS.urgence()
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
        journal("Port série libéré.")
    except Exception:
        pass


def quitter():
    time.sleep(0.3)
    fermeture_propre()
    if SERVEUR is not None:
        SERVEUR.shutdown()


def capter_fermeture_console():
    """Windows : libère le port série si l'on ferme la fenêtre noire avec la croix."""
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
    (port série libéré) quand la page ne l'appelle plus depuis 30 s."""
    while True:
        time.sleep(5)
        if RELAIS.etat != "en_cours" and time.monotonic() - DERNIERE_REQUETE > DELAI_SANS_PAGE:
            journal("Plus de nouvelles de la page depuis 30 s : arrêt du relais.")
            quitter()
            return


def main():
    global RELAIS, SERVEUR
    ap = argparse.ArgumentParser(description="Relais d'acquisition Berceau bébé (Arduino Leonardo, lecture seule)")
    ap.add_argument("--port", type=int, default=PORT_DEFAUT)
    ap.add_argument("--simulation", action="store_true", help="forcer l'Arduino simulé")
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
    if SERIE_DISPONIBLE:
        print(" Ports série : " + (", ".join(p["port"] + (" (Arduino)" if p["arduino"] else "") for p in ports_serie()) or "aucun"))
    else:
        print(" pyserial indisponible : lancer 01-installer.bat pour lire l'Arduino.")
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
