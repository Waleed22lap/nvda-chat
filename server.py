"""NVDA Chat - server.

Een kleine server die berichten doorstuurt tussen NVDA-gebruikers.
Gebruikt alleen de standaardbibliotheek van Python (geen extra pakketten).

Werkt met "long polling": de add-on vraagt steeds "zijn er nieuwe berichten?"
en de server wacht maximaal 25 seconden met antwoorden tot er iets is.

Starten:  python server.py
De poort komt uit de omgevingsvariabele PORT (Render zet die zelf), anders 8000.
"""

import json
import os
import re
import secrets
import shutil
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlparse

VERSIE = "3"
# Niet in /tmp: dat staat soms in het werkgeheugen, en dat is te klein voor grote bestanden.
BESTANDEN_MAP = os.path.join(os.path.dirname(os.path.abspath(__file__)), "bestanden_opslag")
MAX_BESTAND = 1024 * 1024 * 1024     # 1 GB per bestand
MAX_TOTAAL = 3 * 1024 * 1024 * 1024  # samen maximaal 3 GB op de server
VRIJ_HOUDEN = 200 * 1024 * 1024      # altijd 200 MB schijfruimte vrij laten
BESTAND_LEVENSDUUR = 24 * 3600      # bestanden worden na 24 uur verwijderd
GEVAARLIJK = {
    ".exe", ".bat", ".cmd", ".com", ".scr", ".msi", ".msp", ".vbs", ".vbe", ".js",
    ".jse", ".ps1", ".psm1", ".lnk", ".reg", ".hta", ".jar", ".pif", ".cpl", ".wsf",
    ".wsh", ".dll", ".sys", ".inf", ".application", ".appx", ".msix", ".url",
}
bestanden = {}  # id -> {"pad", "naam", "grootte", "van", "aan", "tijd"}
POLL_WACHTTIJD = 25          # seconden dat een poll-verzoek maximaal wacht
ONLINE_TIMEOUT = 60          # na zoveel seconden zonder poll ben je offline
MAX_BERICHTEN = 1000         # zoveel berichten bewaart de server in het geheugen
MAX_TEKST = 2000             # maximale lengte van een bericht
MAX_NAAM = 30
MIN_TIJD_TUSSEN_BERICHTEN = 0.5  # simpele bescherming tegen spam

lock = threading.Lock()
nieuw_bericht = threading.Condition(lock)
berichten = deque(maxlen=MAX_BERICHTEN)  # dicts: id, van, aan, tekst, tijd
volgend_id = 1
gebruikers = {}  # token -> {"naam": str, "laatst": float, "laatst_verstuurd": float}


def online_namen():
    nu = time.time()
    return sorted(
        g["naam"] for g in gebruikers.values() if nu - g["laatst"] < ONLINE_TIMEOUT
    )


def ruim_op():
    """Verwijder gebruikers die lang niets van zich hebben laten horen."""
    nu = time.time()
    for token in [t for t, g in gebruikers.items() if nu - g["laatst"] > 3600]:
        del gebruikers[token]


def veilige_bestandsnaam(naam):
    naam = os.path.basename((naam or "").replace("\\", "/")).strip()
    naam = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", naam).strip(". ")
    return naam[:120]


def is_gevaarlijk(naam):
    return os.path.splitext(naam.lower())[1] in GEVAARLIJK


def ruim_bestanden_op(ruimte_nodig=0):
    """Verwijder verlopen bestanden, en de oudste als er te weinig ruimte is (lock vasthouden)."""
    nu = time.time()
    for bid in [b for b, f in bestanden.items() if nu - f["tijd"] > BESTAND_LEVENSDUUR]:
        verwijder_bestand(bid)
    while bestanden and sum(f["grootte"] for f in bestanden.values()) + ruimte_nodig > MAX_TOTAAL:
        oudste = min(bestanden, key=lambda b: bestanden[b]["tijd"])
        verwijder_bestand(oudste)
    # Ook kijken of er echt genoeg ruimte op de schijf is.
    if ruimte_nodig:
        os.makedirs(BESTANDEN_MAP, exist_ok=True)
        while bestanden and shutil.disk_usage(BESTANDEN_MAP).free < ruimte_nodig + VRIJ_HOUDEN:
            oudste = min(bestanden, key=lambda b: bestanden[b]["tijd"])
            verwijder_bestand(oudste)
        return shutil.disk_usage(BESTANDEN_MAP).free >= ruimte_nodig + VRIJ_HOUDEN
    return True


def verwijder_bestand(bid):
    f = bestanden.pop(bid, None)
    if f:
        try:
            os.remove(f["pad"])
        except OSError:
            pass


def voeg_bericht_toe(van, aan, tekst, soort="bericht", **extra):
    global volgend_id
    bericht = {
        "id": volgend_id,
        "soort": soort,
        "van": van,
        "aan": aan,
        "tekst": tekst,
        "tijd": int(time.time()),
    }
    bericht.update(extra)
    volgend_id += 1
    berichten.append(bericht)
    nieuw_bericht.notify_all()
    return bericht


def berichten_voor(naam, sinds):
    return [
        b
        for b in berichten
        if b["id"] > sinds
        and b["van"] != naam
        and (b["aan"] == "*" or b["aan"].lower() == naam.lower())
    ]


def geldige_naam(naam):
    if not isinstance(naam, str):
        return False
    naam = naam.strip()
    return 0 < len(naam) <= MAX_NAAM and naam != "*" and all(
        c.isalnum() or c in " _-." for c in naam
    )


class Handler(BaseHTTPRequestHandler):
    server_version = "NVDAChat/" + VERSIE

    # ---- hulpfuncties ----
    def stuur_json(self, status, data):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def lees_json(self):
        lengte = int(self.headers.get("Content-Length") or 0)
        if lengte <= 0 or lengte > 20000:
            return None
        try:
            return json.loads(self.rfile.read(lengte).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return None

    def gebruiker(self, token):
        """Geeft de gebruiker bij een token terug (lock moet vastgehouden worden)."""
        g = gebruikers.get(token or "")
        if g:
            g["laatst"] = time.time()
        return g

    def log_message(self, fmt, *args):
        # Geen tokens in de logs zetten.
        pad = self.path.split("?")[0]
        print("%s %s %s" % (self.command, pad, args[1] if len(args) > 1 else ""))

    # ---- GET ----
    def do_GET(self):
        url = urlparse(self.path)
        params = parse_qs(url.query)
        token = (params.get("token") or [""])[0]

        if url.path in ("/", "/gezond"):
            self.stuur_json(200, {"ok": True, "dienst": "NVDA Chat", "versie": VERSIE})
            return

        if url.path == "/gebruikers":
            with lock:
                g = self.gebruiker(token)
                if not g:
                    self.stuur_json(401, {"fout": "Niet ingelogd"})
                    return
                self.stuur_json(200, {"gebruikers": online_namen()})
            return

        if url.path.startswith("/bestand/"):
            bid = url.path[len("/bestand/"):]
            with lock:
                g = self.gebruiker(token)
                if not g:
                    self.stuur_json(401, {"fout": "Niet ingelogd"})
                    return
                ruim_bestanden_op()
                f = bestanden.get(bid)
                naam = g["naam"].lower()
                if not f or not (f["aan"] == "*" or f["aan"].lower() == naam or f["van"].lower() == naam):
                    self.stuur_json(404, {"fout": "Dit bestand bestaat niet meer (bestanden blijven 24 uur bewaard)"})
                    return
                f = dict(f)
            try:
                bron = open(f["pad"], "rb")
            except OSError:
                self.stuur_json(404, {"fout": "Dit bestand bestaat niet meer"})
                return
            with bron:
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(f["grootte"]))
                self.send_header(
                    "Content-Disposition", "attachment; filename*=UTF-8''" + quote(f["naam"])
                )
                self.end_headers()
                while True:
                    stuk = bron.read(256 * 1024)
                    if not stuk:
                        break
                    self.wfile.write(stuk)
            return

        if url.path == "/poll":
            try:
                sinds = int((params.get("sinds") or ["0"])[0])
            except ValueError:
                sinds = 0
            eind = time.time() + POLL_WACHTTIJD
            with nieuw_bericht:
                g = self.gebruiker(token)
                if not g:
                    self.stuur_json(401, {"fout": "Niet ingelogd"})
                    return
                while True:
                    # Is de token intussen overgenomen (zelfde naam opnieuw ingelogd)?
                    if token not in gebruikers:
                        self.stuur_json(401, {"fout": "Niet ingelogd"})
                        return
                    nieuw = berichten_voor(g["naam"], sinds)
                    rest = eind - time.time()
                    if nieuw or rest <= 0:
                        break
                    nieuw_bericht.wait(rest)
                g["laatst"] = time.time()
                laatste = berichten[-1]["id"] if berichten else 0
                self.stuur_json(200, {"berichten": nieuw, "laatste_id": laatste})
            return

        self.stuur_json(404, {"fout": "Onbekend adres"})

    # ---- POST ----
    def ontvang_bestand(self, url):
        params = parse_qs(url.query)
        token = (params.get("token") or [""])[0]
        aan = ((params.get("aan") or ["*"])[0] or "*").strip()
        naam = veilige_bestandsnaam((params.get("naam") or [""])[0])
        try:
            lengte = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            lengte = 0
        fout = None
        if not naam:
            fout = (400, "Ongeldige bestandsnaam")
        elif is_gevaarlijk(naam):
            fout = (400, "Dit soort bestand (bijvoorbeeld .exe) mag niet verstuurd worden, voor de veiligheid")
        elif lengte <= 0:
            fout = (400, "Leeg bestand")
        elif lengte > MAX_BESTAND:
            fout = (413, "Bestand is te groot, maximaal 1 GB")
        elif aan != "*" and not geldige_naam(aan):
            fout = (400, "Ongeldige ontvanger")
        if not fout:
            with lock:
                g = self.gebruiker(token)
                if not g:
                    fout = (401, "Niet ingelogd")
                elif aan != "*" and aan.lower() not in [n.lower() for n in online_namen()]:
                    fout = (404, aan + " is niet online")
                else:
                    van = g["naam"]
                    if not ruim_bestanden_op(lengte):
                        fout = (507, "De server heeft nu niet genoeg ruimte voor dit bestand. Probeer een kleiner bestand.")
        if fout:
            self.close_connection = True  # rest van de upload niet lezen
            self.stuur_json(fout[0], {"fout": fout[1]})
            return

        os.makedirs(BESTANDEN_MAP, exist_ok=True)
        bid = secrets.token_urlsafe(12)
        pad = os.path.join(BESTANDEN_MAP, bid)
        try:
            over = lengte
            with open(pad, "wb") as doel:
                while over > 0:
                    stuk = self.rfile.read(min(256 * 1024, over))
                    if not stuk:
                        raise IOError("upload afgebroken")
                    doel.write(stuk)
                    over -= len(stuk)
        except (IOError, OSError) as e:
            try:
                os.remove(pad)
            except OSError:
                pass
            self.close_connection = True
            melding = "Upload is afgebroken"
            if getattr(e, "errno", None) == 28:
                melding = "De server heeft niet genoeg ruimte voor dit bestand"
            try:
                self.stuur_json(400, {"fout": melding})
            except OSError:
                pass
            return

        with lock:
            bestanden[bid] = {
                "pad": pad, "naam": naam, "grootte": lengte,
                "van": van, "aan": aan, "tijd": time.time(),
            }
            b = voeg_bericht_toe(van, aan, naam, soort="bestand", bestand_id=bid, grootte=lengte)
        self.stuur_json(200, {"ok": True, "id": b["id"], "bestand_id": bid})

    def do_POST(self):
        url = urlparse(self.path)
        if url.path == "/bestand":
            self.ontvang_bestand(url)
            return
        data = self.lees_json()
        if not isinstance(data, dict):
            self.stuur_json(400, {"fout": "Ongeldig verzoek"})
            return

        if url.path == "/inloggen":
            naam = data.get("naam")
            if not geldige_naam(naam):
                self.stuur_json(
                    400,
                    {"fout": "Ongeldige naam. Gebruik maximaal 30 letters, cijfers, spaties of - _ ."},
                )
                return
            naam = naam.strip()
            with lock:
                ruim_op()
                was_online = naam.lower() in [n.lower() for n in online_namen()]
                # Dezelfde naam opnieuw: oude sessie vervalt (bijv. na herstart van NVDA).
                for t in [t for t, g in gebruikers.items() if g["naam"].lower() == naam.lower()]:
                    del gebruikers[t]
                token = secrets.token_urlsafe(24)
                gebruikers[token] = {"naam": naam, "laatst": time.time(), "laatst_verstuurd": 0}
                if not was_online:
                    voeg_bericht_toe("server", "*", naam + " is online gekomen", soort="info")
                nieuw_bericht.notify_all()
                laatste = berichten[-1]["id"] if berichten else 0
                self.stuur_json(200, {"token": token, "naam": naam, "laatste_id": laatste})
            return

        if url.path == "/uitloggen":
            with lock:
                g = gebruikers.pop(data.get("token") or "", None)
                if g:
                    voeg_bericht_toe("server", "*", g["naam"] + " is offline gegaan", soort="info")
            self.stuur_json(200, {"ok": True})
            return

        if url.path == "/versturen":
            tekst = data.get("tekst")
            aan = data.get("aan") or "*"
            if not isinstance(tekst, str) or not tekst.strip():
                self.stuur_json(400, {"fout": "Leeg bericht"})
                return
            if len(tekst) > MAX_TEKST:
                self.stuur_json(400, {"fout": "Bericht is te lang (maximaal %d tekens)" % MAX_TEKST})
                return
            if not isinstance(aan, str) or (aan != "*" and not geldige_naam(aan)):
                self.stuur_json(400, {"fout": "Ongeldige ontvanger"})
                return
            with lock:
                g = self.gebruiker(data.get("token"))
                if not g:
                    self.stuur_json(401, {"fout": "Niet ingelogd"})
                    return
                nu = time.time()
                if nu - g["laatst_verstuurd"] < MIN_TIJD_TUSSEN_BERICHTEN:
                    self.stuur_json(429, {"fout": "Je verstuurt te snel berichten"})
                    return
                if aan != "*" and aan.lower() not in [n.lower() for n in online_namen()]:
                    self.stuur_json(404, {"fout": aan + " is niet online"})
                    return
                g["laatst_verstuurd"] = nu
                b = voeg_bericht_toe(g["naam"], aan.strip(), tekst.strip())
                self.stuur_json(200, {"ok": True, "id": b["id"]})
            return

        self.stuur_json(404, {"fout": "Onbekend adres"})


def main():
    poort = int(os.environ.get("PORT", "8000"))
    server = ThreadingHTTPServer(("0.0.0.0", poort), Handler)
    server.daemon_threads = True
    print("NVDA Chat server draait op poort %d" % poort)
    server.serve_forever()


if __name__ == "__main__":
    main()
