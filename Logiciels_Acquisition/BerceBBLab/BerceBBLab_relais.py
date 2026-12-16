# -*- coding: utf-8 -*-
"""
Relais d'acquisition « Berceau bébé » (Moby-CREA instrumenté, lycée Henri Loritz, SI CPGE).

Rôle : faire le lien entre l'Arduino Leonardo de la carte du berceau (câble USB, port COM) et
l'interface BerceBBLab (page HTML ouverte dans le navigateur).

LECTURE SEULE : le relais n'envoie RIEN à l'Arduino et ne le reprogramme pas ; l'Arduino garde son
programme d'origine et continue de piloter le berceau depuis le pupitre.

Chaque ligne reçue est découpée en nombres (séparateurs quelconques) ; la page choisit quelle colonne
correspond à quelle grandeur (onglet Réglages). Les lignes brutes sont visibles dans le moniteur série
de l'onglet Accueil. Tout le traitement (conversions, filtrage, courbes, export) est fait dans la page.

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

    def pas(self, dt):
        """Avance de dt secondes ; renvoie X, Y (mm), Ih, Iv (A), Uh, Uv (V), Nh, Nv (tr/min), Bh, Bv."""
        # le berceau démarre au bout de 0,5 s, avec une ondulation de vitesse (charge de l'excentrique)
        mh = 0.0 if self.t < 0.5 else min(1.0, (self.t - 0.5) / 0.6)
        mv = 0.0 if self.t < 0.8 else min(1.0, (self.t - 0.8) / 0.6)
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
        self.sim = BerceauSimule()
        self.fil = threading.Thread(target=self._produire, daemon=True)
        self.fil.start()

    def _produire(self):
        while self.actif:
            time.sleep(0.02)
            v = None
            for _ in range(20):                       # 20 pas de 1 ms = 20 ms entre deux lignes
                v = self.sim.pas(0.001)
            x, y, ih, iv, uh, uv, wh, wv, bh, bv = v
            ligne = f"{x:.1f};{y:.1f};{ih:.3f};{iv:.3f};{uh:.2f};{uv:.2f};{wh:.0f};{wv:.0f};{bh};{bv}"
            self.octets += len(ligne) + 2
            self._ajouter(ligne)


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

    def initialiser(self, simulation=False, port_com="", baud=115200):
        self.arreter("Réinitialisation")
        with self.verrou:
            self.fermer()
            self.etat, self.message = "attente", ""
            cls = SourceSerieSimulee if (simulation or self.simulation_forcee) else SourceSerie
            self.source = cls(port_com, baud)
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

    def depart(self, duree):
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
            self.source.demarrer()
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
            if time.monotonic() - self.dernier_signe > DELAI_PAGE_MUETTE:
                self.message = "Page fermée ou figée : acquisition arrêtée par sécurité"
                fin = "arrete"
                break
            if self.source.erreur:
                self.message, fin = self.source.erreur, "erreur"
                break
            time.sleep(0.05)
        self.source.arreter()
        with self.verrou:
            self.etat = fin
        journal(f"Fin d'acquisition ({fin}) : {self.source.extraire(0)[1]} lignes")

    def nouvelles(self, depuis):
        self.dernier_signe = time.monotonic()
        if self.source is None:
            return {"etat": self.etat, "message": self.message, "total": 0, "lignes": []}
        l, n = self.source.extraire(max(0, int(depuis)))
        return {"etat": self.etat, "message": self.message, "total": n, "lignes": l}

    def arreter(self, motif="Arrêt demandé"):
        self.stop_demande.set()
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
                                       int(p.get("baud", 115200)))
                return self._repondre(200, dict(ok=True, **r))
            if chemin == "/api/depart":
                RELAIS.depart(float(p.get("duree", 0.0)))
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
    ap = argparse.ArgumentParser(description="Relais d'acquisition Berceau bébé (Arduino Leonardo, lecture seule)")
    ap.add_argument("--capture", nargs="?", const="", default=None, metavar="COMx",
                    help="enregistrer 20 s de trames brutes de l'Arduino dans un fichier, puis quitter")
    ap.add_argument("--port", type=int, default=PORT_DEFAUT)
    ap.add_argument("--simulation", action="store_true", help="forcer l'Arduino simulé")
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
