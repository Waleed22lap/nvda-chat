"""Patron Chat (vroeger NVDA Chat) - server (versie 11).

Berichten, bestanden, spraakberichten en spraakgesprekken tussen NVDA-gebruikers.
- Accounts met wachtwoord (veilig opgeslagen met PBKDF2)
- Berichten worden bewaard in een database, ook voor mensen die offline zijn
- Contacten, favorieten, blokkeren, groepen
- "Is aan het typen", "ontvangen" en "gelezen"
- Wachtwoord vergeten: herstelcode per e-mail (via Brevo, zie BREVO_API_KEY)
- Updates van de add-on via /addon/versie en /addon/download

Database: als DATABASE_URL is ingesteld (PostgreSQL, bijvoorbeeld Neon) wordt die gebruikt,
anders een SQLite-bestand (alleen voor testen: op de gratis server wordt dat bij een herstart gewist).
"""

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import sqlite3
import struct
import threading
import time
import urllib.request
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, unquote, urlparse

VERSIE = "16"
MAP = os.path.dirname(os.path.abspath(__file__))
BESTANDEN_MAP = os.path.join(MAP, "bestanden_opslag")
ADDON_BESTAND = os.path.join(MAP, "nvdaChat.nvda-addon")
ADDON_VERSIE_BESTAND = os.path.join(MAP, "addon_versie.txt")

MAX_BESTAND = 1024 * 1024 * 1024
MAX_TOTAAL = 3 * 1024 * 1024 * 1024
VRIJ_HOUDEN = 200 * 1024 * 1024
BESTAND_LEVENSDUUR = 7 * 24 * 3600   # bestanden en spraakberichten: 7 dagen (of tot een herstart)
POLL_WACHTTIJD = 25
ONLINE_TIMEOUT = 60
MAX_TEKST = 4000
MAX_NAAM = 30
MIN_WACHTWOORD = 6
MIN_TIJD_TUSSEN_BERICHTEN = 0.3
PBKDF2_RONDES = 120000
WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
GERESERVEERD = {"server", "iedereen", "systeem", "admin", "nvda"}
HERSTEL_GELDIG = 15 * 60       # de code uit de mail werkt 15 minuten
HERSTEL_POGINGEN = 5
# E-mail versturen (wachtwoord vergeten). Render (gratis) blokkeert SMTP, dus via een HTTPS-dienst:
# Brevo: zet BREVO_API_KEY en MAIL_AFZENDER (een e-mailadres dat in Brevo is bevestigd).
BREVO_API_KEY = os.environ.get("BREVO_API_KEY", "").strip()
MAIL_AFZENDER = os.environ.get("MAIL_AFZENDER", "").strip()
MAIL_NAAM = os.environ.get("MAIL_NAAM", "Patron Chat").strip()
EMAIL_PATROON = re.compile(r"^[^@\s]{1,64}@[^@\s]+\.[^@\s]{2,}$")

lock = threading.RLock()
wakker = threading.Condition(lock)


# =====================================================================
# Database
# =====================================================================

class Database:
    def __init__(self):
        self.url = os.environ.get("DATABASE_URL", "").strip()
        self.pg = self.url.startswith("postgres")
        self.conn = None
        self.verbind()
        self.maak_tabellen()

    def verbind(self):
        if self.pg:
            import ssl
            import pg8000.dbapi

            u = urlparse(self.url)
            self.conn = pg8000.dbapi.connect(
                user=unquote(u.username or ""), password=unquote(u.password or ""),
                host=u.hostname, port=u.port or 5432, database=(u.path or "/postgres")[1:],
                ssl_context=ssl.create_default_context(), timeout=20,
            )
            self.conn.autocommit = True
        else:
            pad = os.environ.get("SQLITE_PAD", os.path.join(MAP, "nvdachat.db"))
            self.conn = sqlite3.connect(pad, check_same_thread=False, isolation_level=None)

    def _sql(self, sql):
        return sql.replace("?", "%s") if self.pg else sql

    def uitvoeren(self, sql, params=(), haal=None):
        """Voert SQL uit. haal: None, 'een' of 'alle'. Probeert bij een verbroken verbinding opnieuw."""
        for poging in range(2):
            try:
                cur = self.conn.cursor()
                cur.execute(self._sql(sql), tuple(params))
                if haal == "een":
                    return cur.fetchone()
                if haal == "alle":
                    return cur.fetchall()
                return None
            except Exception:
                if poging == 0 and self.pg:
                    try:
                        self.conn.close()
                    except Exception:
                        pass
                    self.verbind()
                    continue
                raise

    def maak_tabellen(self):
        serial = "BIGSERIAL PRIMARY KEY" if self.pg else "INTEGER PRIMARY KEY AUTOINCREMENT"
        for sql in (
            """CREATE TABLE IF NOT EXISTS gebruikers (
                naam_klein TEXT PRIMARY KEY, naam TEXT NOT NULL, hash TEXT NOT NULL,
                zout TEXT NOT NULL, aangemaakt BIGINT NOT NULL, cursor BIGINT NOT NULL DEFAULT 0)""",
            """CREATE TABLE IF NOT EXISTS sessies (
                token_hash TEXT PRIMARY KEY, naam_klein TEXT NOT NULL, aangemaakt BIGINT NOT NULL)""",
            """CREATE TABLE IF NOT EXISTS berichten (
                id %s, van TEXT NOT NULL, van_klein TEXT NOT NULL, aan TEXT NOT NULL,
                soort TEXT NOT NULL, tekst TEXT NOT NULL, extra TEXT NOT NULL, tijd BIGINT NOT NULL)""" % serial,
            "CREATE INDEX IF NOT EXISTS berichten_aan ON berichten (aan, id)",
            """CREATE TABLE IF NOT EXISTS contacten (
                eigenaar TEXT NOT NULL, contact TEXT NOT NULL, favoriet INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (eigenaar, contact))""",
            """CREATE TABLE IF NOT EXISTS blokkades (
                eigenaar TEXT NOT NULL, geblokkeerd TEXT NOT NULL, PRIMARY KEY (eigenaar, geblokkeerd))""",
            """CREATE TABLE IF NOT EXISTS groepen (
                id TEXT PRIMARY KEY, naam TEXT NOT NULL, eigenaar TEXT NOT NULL, aangemaakt BIGINT NOT NULL)""",
            """CREATE TABLE IF NOT EXISTS groepsleden (
                groep TEXT NOT NULL, naam_klein TEXT NOT NULL, PRIMARY KEY (groep, naam_klein))""",
            """CREATE TABLE IF NOT EXISTS profielen (
                naam_klein TEXT PRIMARY KEY, weergave TEXT NOT NULL DEFAULT '', info TEXT NOT NULL DEFAULT '',
                foto TEXT NOT NULL DEFAULT '', foto_zicht TEXT NOT NULL DEFAULT 'iedereen',
                info_zicht TEXT NOT NULL DEFAULT 'iedereen', versie BIGINT NOT NULL DEFAULT 0)""",
            """CREATE TABLE IF NOT EXISTS herstel (
                naam_klein TEXT PRIMARY KEY, code_hash TEXT NOT NULL, verloopt BIGINT NOT NULL,
                pogingen INTEGER NOT NULL DEFAULT 0)""",
        ):
            self.uitvoeren(sql)
        # Nieuwe kolom voor bestaande databases: e-mailadres (voor wachtwoord vergeten)
        try:
            if self.pg:
                self.uitvoeren("ALTER TABLE gebruikers ADD COLUMN IF NOT EXISTS email TEXT NOT NULL DEFAULT ''")
            else:
                kolommen = [r[1] for r in self.uitvoeren("PRAGMA table_info(gebruikers)", haal="alle")]
                if "email" not in kolommen:
                    self.uitvoeren("ALTER TABLE gebruikers ADD COLUMN email TEXT NOT NULL DEFAULT ''")
        except Exception as e:
            print("kolom email toevoegen mislukt:", e)


db = None  # wordt in main() gemaakt

# Snelle kopieën in het geheugen (worden uit de database geladen)
namen = {}          # naam_klein -> naam zoals de gebruiker hem schreef
cursors = {}        # naam_klein -> tot welk bericht alles is afgeleverd
sessies = {}        # token_hash -> naam_klein
contacten = {}      # eigenaar -> {contact: favoriet}
volgers = {}        # contact -> set(eigenaars) (wie wil weten of deze persoon online is)
blokkades = {}      # eigenaar -> set(geblokkeerd)
groepen = {}        # groep_id -> {"naam", "eigenaar", "leden": set()}
mijn_groepen = {}   # naam_klein -> set(groep_id)
profielen = {}      # naam_klein -> {"weergave", "info", "foto", "foto_zicht", "info_zicht", "versie"}

online = {}         # naam_klein -> laatst gezien (tijd): de add-on draait en is verbonden
niet_storen = set()  # mensen die "niet storen" aan hebben (naam_klein)
zichtbaar = {}      # naam_klein -> True als het chatvenster open is (alleen dan sta je "online")
gebeurtenissen = {}  # naam_klein -> deque[(ev_id, dict)]
ev_teller = 0
laatst_verstuurd = {}
inlogpogingen = {}
gesprekken = {}
bestanden = {}


def laad_alles():
    for nk, nm, cur in db.uitvoeren("SELECT naam_klein, naam, cursor FROM gebruikers", haal="alle"):
        namen[nk] = nm
        cursors[nk] = cur or 0
    for th, nk in db.uitvoeren("SELECT token_hash, naam_klein FROM sessies", haal="alle"):
        sessies[th] = nk
    for e, c, f in db.uitvoeren("SELECT eigenaar, contact, favoriet FROM contacten", haal="alle"):
        contacten.setdefault(e, {})[c] = bool(f)
        volgers.setdefault(c, set()).add(e)
    for e, g in db.uitvoeren("SELECT eigenaar, geblokkeerd FROM blokkades", haal="alle"):
        blokkades.setdefault(e, set()).add(g)
    for gid, nm, eig in db.uitvoeren("SELECT id, naam, eigenaar FROM groepen", haal="alle"):
        groepen[gid] = {"naam": nm, "eigenaar": eig, "leden": set()}
    try:
        for nk, wg, info, foto, fz, iz, v in db.uitvoeren(
                "SELECT naam_klein, weergave, info, foto, foto_zicht, info_zicht, versie FROM profielen", haal="alle"):
            profielen[nk] = {"weergave": wg or "", "info": info or "", "foto": foto or "",
                             "foto_zicht": fz or "iedereen", "info_zicht": iz or "iedereen", "versie": v or 0}
    except Exception as e:
        print("profielen laden mislukt:", e)
    for gid, nk in db.uitvoeren("SELECT groep, naam_klein FROM groepsleden", haal="alle"):
        if gid in groepen:
            groepen[gid]["leden"].add(nk)
            mijn_groepen.setdefault(nk, set()).add(gid)


# =====================================================================
# Hulpfuncties
# =====================================================================

def nu():
    return time.time()


def geldige_naam(naam):
    if not isinstance(naam, str):
        return False
    naam = naam.strip()
    return (
        0 < len(naam) <= MAX_NAAM and naam.lower() not in GERESERVEERD and naam != "*"
        and not naam.lower().startswith("groep:")
        and all(c.isalnum() or c in " _-." for c in naam)
    )


def hash_wachtwoord(wachtwoord, zout):
    return hashlib.pbkdf2_hmac("sha256", wachtwoord.encode("utf-8"), bytes.fromhex(zout), PBKDF2_RONDES).hex()


def token_hash(token):
    return hashlib.sha256((token or "").encode()).hexdigest()


def is_bereikbaar(nk):
    """De add-on draait: berichten en oproepen komen meteen aan."""
    return nu() - online.get(nk, 0) < ONLINE_TIMEOUT


def is_online(nk):
    """Wat anderen zien: online alleen als het chatvenster open is."""
    return is_bereikbaar(nk) and zichtbaar.get(nk, False)


def zet_zichtbaar(nk, waarde):
    was = is_online(nk)
    zichtbaar[nk] = bool(waarde)
    if is_online(nk) != was:
        meld_online_status(nk, not was)


def zet_niet_storen(nk, aan):
    """Niet storen aan of uit. Iedereen die online is, krijgt het meteen te horen (voor de status in de lijst)."""
    aan = bool(aan)
    if (nk in niet_storen) == aan:
        return
    (niet_storen.add if aan else niet_storen.discard)(nk)
    for ander in list(online):
        if ander != nk and is_bereikbaar(ander) and not geblokkeerd(nk, ander):
            stuur_gebeurtenis(ander, {"soort": "niet_storen", "naam": namen.get(nk, nk), "aan": aan})


def geblokkeerd(door, wie):
    """True als 'door' de persoon 'wie' heeft geblokkeerd."""
    return wie in blokkades.get(door, ())


def stuur_gebeurtenis(nk, ev):
    global ev_teller
    ev_teller += 1
    gebeurtenissen.setdefault(nk, deque(maxlen=200)).append((ev_teller, ev))
    wakker.notify_all()


def meld_online_status(nk, aan):
    for eigenaar in volgers.get(nk, ()):
        if not geblokkeerd(nk, eigenaar):
            stuur_gebeurtenis(eigenaar, {"soort": "online" if aan else "offline", "naam": namen.get(nk, nk)})


def zie_gebruiker(nk):
    was = is_online(nk)
    online[nk] = nu()
    if not was and is_online(nk):
        meld_online_status(nk, True)


def controleer_offline():
    """Achtergrond: meld wie offline is gegaan, ruim op."""
    while True:
        time.sleep(15)
        with lock:
            grens = nu() - ONLINE_TIMEOUT
            for nk, t in list(online.items()):
                if t < grens:
                    was = zichtbaar.get(nk, False)
                    del online[nk]
                    zichtbaar.pop(nk, None)
                    if was:
                        meld_online_status(nk, False)
            ruim_gesprekken_op()
            ruim_bestanden_op()
        # Oude berichten opruimen (één keer per uur is genoeg)
        if int(nu()) % 3600 < 15:
            try:
                with lock:
                    db.uitvoeren("DELETE FROM berichten WHERE aan = '*' AND tijd < ?", (int(nu()) - 14 * 86400,))
                    db.uitvoeren("DELETE FROM berichten WHERE tijd < ?", (int(nu()) - 180 * 86400,))
            except Exception as e:
                print("opruimen mislukt:", e)


def apparaat(waarde):
    """Van welk apparaat komt iets in 'Mijn apparaten': de telefoon (webpagina) of de laptop (add-on)."""
    return "telefoon" if waarde == "telefoon" else "laptop"


def lid_van(nk, aan):
    """Mag nk berichten zien die naar 'aan' gaan?"""
    if aan == "*":
        return True
    if aan.startswith("groep:"):
        g = groepen.get(aan[6:])
        return bool(g and nk in g["leden"])
    if aan.startswith("apparaten:"):
        return aan == "apparaten:" + nk
    return aan == nk


def ontvangers(aan, van_nk):
    if aan == "*":
        return [n for n in online if n != van_nk and is_bereikbaar(n)]
    if aan.startswith("groep:"):
        g = groepen.get(aan[6:])
        return [n for n in (g["leden"] if g else ()) if n != van_nk]
    return [aan]


def bewaar_bericht(van_nk, aan, soort, tekst, extra=None):
    rij = db.uitvoeren(
        "INSERT INTO berichten (van, van_klein, aan, soort, tekst, extra, tijd) VALUES (?, ?, ?, ?, ?, ?, ?) RETURNING id",
        (namen.get(van_nk, van_nk), van_nk, aan, soort, tekst, json.dumps(extra or {}), int(nu())),
        haal="een",
    )
    wakker.notify_all()
    return rij[0]


def info_bericht(van_nk, aan, sjabloon, *args):
    """Een melding in een chat (bijv. 'X heeft de groep gemaakt'), met sjabloon voor vertaling."""
    args = [str(a) for a in args]
    return bewaar_bericht(van_nk, aan, "info", sjabloon % tuple(args), {"sjabloon": sjabloon, "args": args})


def berichten_voor(nk, sinds, limiet=300):
    plekken = ["*", nk, "apparaten:" + nk] + ["groep:" + g for g in mijn_groepen.get(nk, ())]
    sql = "SELECT id, van, van_klein, aan, soort, tekst, extra, tijd FROM berichten WHERE id > ? AND aan IN (%s) ORDER BY id LIMIT %d" % (
        ", ".join("?" * len(plekken)), limiet)
    uit = []
    for id_, van, van_nk, aan, soort, tekst, extra, tijd in db.uitvoeren(sql, [sinds] + plekken, haal="alle"):
        if (van_nk == nk and not aan.startswith("apparaten:")) or geblokkeerd(nk, van_nk):
            continue
        b = {"id": id_, "van": van, "aan": aan, "soort": soort, "tekst": tekst, "tijd": tijd}
        b.update(json.loads(extra or "{}"))
        if aan.startswith("groep:"):
            g = groepen.get(aan[6:])
            b["groep_naam"] = g["naam"] if g else "Groep"
        uit.append(b)
    return uit


def hoogste_id():
    rij = db.uitvoeren("SELECT MAX(id) FROM berichten", haal="een")
    return (rij[0] or 0) if rij else 0


def mail_mogelijk():
    return bool(BREVO_API_KEY and MAIL_AFZENDER)


def verstuur_mail(aan, onderwerp, tekst):
    """Verstuurt een gewone tekstmail via de Brevo-API (HTTPS). Gooit een uitzondering als het mislukt."""
    data = json.dumps({
        "sender": {"name": MAIL_NAAM, "email": MAIL_AFZENDER},
        "to": [{"email": aan}],
        "subject": onderwerp,
        "textContent": tekst,
    }).encode("utf-8")
    req = urllib.request.Request(
        "https://api.brevo.com/v3/smtp/email", data=data, method="POST",
        headers={"api-key": BREVO_API_KEY, "content-type": "application/json", "accept": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=20) as r:
        r.read()


def geldig_email(email):
    return isinstance(email, str) and len(email) <= 200 and bool(EMAIL_PATROON.match(email.strip()))


def groep_info(gid):
    g = groepen[gid]
    return {
        "id": gid, "naam": g["naam"], "eigenaar": namen.get(g["eigenaar"], g["eigenaar"]),
        "leden": sorted(namen.get(n, n) for n in g["leden"]),
    }


# =====================================================================
# Gesprekken (WebSocket)
# =====================================================================

class WsVerbinding:
    def __init__(self, wfile):
        self.wfile = wfile
        self.lock = threading.Lock()
        self.open = True

    def stuur(self, opcode, data=b""):
        n = len(data)
        if n < 126:
            kop = bytes([0x80 | opcode, n])
        elif n < 65536:
            kop = bytes([0x80 | opcode, 126]) + struct.pack(">H", n)
        else:
            kop = bytes([0x80 | opcode, 127]) + struct.pack(">Q", n)
        with self.lock:
            if not self.open:
                return
            try:
                self.wfile.write(kop + data)
            except OSError:
                self.open = False

    def sluit(self):
        if self.open:
            self.stuur(8)
        self.open = False


def ws_xor(data, masker):
    if not data:
        return data
    m = (masker * (len(data) // 4 + 1))[: len(data)]
    return (int.from_bytes(data, "big") ^ int.from_bytes(m, "big")).to_bytes(len(data), "big")


def lees_ws_frame(rfile):
    kop = rfile.read(2)
    if len(kop) < 2:
        return None
    opcode = kop[0] & 0x0F
    n = kop[1] & 0x7F
    if n == 126:
        n = struct.unpack(">H", rfile.read(2))[0]
    elif n == 127:
        n = struct.unpack(">Q", rfile.read(8))[0]
    if n > 1024 * 1024:
        return None
    masker = rfile.read(4) if kop[1] & 0x80 else None
    data = rfile.read(n)
    if len(data) < n:
        return None
    if masker:
        data = ws_xor(data, masker)
    return opcode, data


def in_gesprek(nk):
    return any(
        g["status"] in ("gaat over", "actief") and nk in (g["beller"], g["gebelde"])
        for g in gesprekken.values()
    ) or any(nk in k["deelnemers"] for k in groepsgesprekken.values())


# ---------------------------------------------------------------- groepsgesprekken
groepsgesprekken = {}  # groep_id -> {"deelnemers": {nk: WsVerbinding}, "nummers": {nk: int}, "tijd", "door"}
MAX_GROEPSGESPREK = 8


def groepsgesprek_deelnemers(gid):
    k = groepsgesprekken.get(gid)
    return [namen.get(n, n) for n in (k["deelnemers"] if k else {})]


def meld_deelnemers(gid):
    """Stuurt iedereen in het groepsgesprek de lijst met deelnemers (met hun nummer voor het geluid)."""
    k = groepsgesprekken.get(gid)
    if not k:
        return
    lijst = [{"naam": namen.get(n, n), "nummer": k["nummers"][n]} for n in k["deelnemers"]]
    tekst = json.dumps({"deelnemers": lijst}).encode("utf-8")
    for conn in list(k["deelnemers"].values()):
        conn.stuur(1, tekst)
    for lid in groepen.get(gid, {}).get("leden", ()):
        stuur_gebeurtenis(lid, {"soort": "groepsgesprek", "groep": gid, "deelnemers": [d["naam"] for d in lijst]})


def gesprek_gebeurtenis(nk, gid, wat):
    stuur_gebeurtenis(nk, {"soort": "gesprek", "gesprek_id": gid, "gebeurtenis": wat})


def beeindig_gesprek(gid, door=None, gebeurtenis="beeindigd"):
    g = gesprekken.get(gid)
    if not g or g["status"] == "klaar":
        return
    g["status"] = "klaar"
    g["tijd"] = nu()
    for nk in (g["beller"], g["gebelde"]):
        if nk != door:
            gesprek_gebeurtenis(nk, gid, gebeurtenis)
    for v in list(g["verbindingen"].values()):
        v.sluit()


BEL_DUUR = 30  # seconden: zo lang gaat een oproep over (bij beller en ontvanger)


def ruim_gesprekken_op():
    for gid, g in list(gesprekken.items()):
        if g["status"] == "gaat over" and nu() - g["tijd"] > BEL_DUUR + 5:
            beeindig_gesprek(gid, gebeurtenis="gemist")
        if g["status"] == "klaar" and nu() - g["tijd"] > 60:
            del gesprekken[gid]
    for gid, k in list(groepsgesprekken.items()):
        if not k["deelnemers"] and nu() - k["tijd"] > 60:
            groepsgesprekken.pop(gid, None)  # gestart, maar niemand is binnengekomen


# =====================================================================
# Bestanden
# =====================================================================

def veilige_bestandsnaam(naam):
    naam = os.path.basename((naam or "").replace("\\", "/")).strip()
    naam = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", naam).strip(". ")
    return naam[:120]


def verwijder_bestand(bid):
    f = bestanden.pop(bid, None)
    if f:
        try:
            os.remove(f["pad"])
        except OSError:
            pass


def ruim_bestanden_op(ruimte_nodig=0):
    for bid in [b for b, f in bestanden.items() if nu() - f["tijd"] > BESTAND_LEVENSDUUR]:
        verwijder_bestand(bid)
    while bestanden and sum(f["grootte"] for f in bestanden.values()) + ruimte_nodig > MAX_TOTAAL:
        verwijder_bestand(min(bestanden, key=lambda b: bestanden[b]["tijd"]))
    if ruimte_nodig:
        os.makedirs(BESTANDEN_MAP, exist_ok=True)
        while bestanden and shutil.disk_usage(BESTANDEN_MAP).free < ruimte_nodig + VRIJ_HOUDEN:
            verwijder_bestand(min(bestanden, key=lambda b: bestanden[b]["tijd"]))
        return shutil.disk_usage(BESTANDEN_MAP).free >= ruimte_nodig + VRIJ_HOUDEN
    return True


# =====================================================================
# HTTP
# =====================================================================

class Fout(Exception):
    """Foutmelding. Het sjabloon en de waarden gaan apart mee, zodat de add-on de melding kan vertalen."""

    def __init__(self, status, sjabloon, *args):
        self.status = status
        self.sjabloon = sjabloon
        self.args_ = [a if isinstance(a, int) else str(a) for a in args]
        self.melding = sjabloon % tuple(args) if args else sjabloon
        super().__init__(self.melding)

    def json(self):
        return {"fout": self.melding, "sjabloon": self.sjabloon, "args": self.args_}


class Handler(BaseHTTPRequestHandler):
    server_version = "NVDAChat/" + VERSIE
    protocol_version = "HTTP/1.0"

    def stuur_json(self, status, data):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def lees_json(self):
        lengte = int(self.headers.get("Content-Length") or 0)
        if lengte <= 0 or lengte > 400000:
            return {}
        try:
            d = json.loads(self.rfile.read(lengte).decode("utf-8"))
            return d if isinstance(d, dict) else {}
        except (ValueError, UnicodeDecodeError):
            return {}

    def log_message(self, fmt, *args):
        print("%s %s %s" % (self.command, self.path.split("?")[0], args[1] if len(args) > 1 else ""))

    def ik(self, token):
        """Geeft naam_klein van de ingelogde gebruiker (lock vasthouden) of gooit Fout 401."""
        nk = sessies.get(token_hash(token))
        if not nk or nk not in namen:
            raise Fout(401, "Niet ingelogd")
        zie_gebruiker(nk)
        return nk

    def ontvanger(self, nk, aan):
        """Controleert en normaliseert de ontvanger: '*', 'groep:<id>' of een naam_klein."""
        if not isinstance(aan, str) or not aan.strip():
            aan = "*"
        aan = aan.strip()
        if aan == "*":
            return "*"
        if aan.lower() in ("apparaten", "apparaten:" + nk):
            return "apparaten:" + nk  # naar je eigen telefoon of laptop
        if aan.startswith("groep:"):
            if not lid_van(nk, aan):
                raise Fout(403, "Je bent geen lid van deze groep")
            return aan
        doel = aan.lower()
        if doel not in namen:
            raise Fout(404, "%s bestaat niet", aan)
        if doel == nk:
            raise Fout(400, "Je kunt geen bericht naar jezelf sturen")
        if geblokkeerd(doel, nk):
            raise Fout(403, "%s kan je berichten niet ontvangen", namen[doel])
        if geblokkeerd(nk, doel):
            raise Fout(403, "Je hebt %s geblokkeerd", namen[doel])
        return doel

    # ----------------------------------------------------------------- GET
    def do_GET(self):
        url = urlparse(self.path)
        params = {k: v[0] for k, v in parse_qs(url.query).items()}
        try:
            if url.path == "/audio":
                return self.audio_websocket(params)
            if url.path == "/groepsaudio":
                return self.groeps_websocket(params)
            if url.path == "/gezond":
                return self.stuur_json(200, {"ok": True, "dienst": "Patron Chat", "versie": VERSIE, "database": "postgres" if db.pg else "sqlite"})
            if url.path in ("/", "/telefoon", "/t"):
                return self.stuur_pagina()
            if url.path == "/addon/versie":
                # Altijd de versie van het bestand dat we echt geven. Zo kan een oud bestand
                # nooit als "nieuwe versie" worden aangeboden (dat gaf eindeloze updates).
                versie = addon_versie_van_bestand(ADDON_BESTAND)
                return self.stuur_json(200, {"versie": versie, "download": "/addon/download" if versie else ""})
            if url.path == "/addon/download":
                return self.stuur_bestand(ADDON_BESTAND, "nvdaChat.nvda-addon")
            if url.path == "/poll":
                return self.poll(params)
            if url.path.startswith("/bestand/"):
                return self.geef_bestand(url.path[len("/bestand/"):], params.get("token"))
            if url.path == "/scherm":
                return self.geef_scherm(params)
            with lock:
                nk = self.ik(params.get("token"))
                if url.path == "/gebruikers":
                    return self.stuur_json(200, {"gebruikers": sorted(namen[n] for n in online if is_online(n) and n in namen)})
                if url.path == "/zoek":
                    q = (params.get("q") or "").strip().lower()
                    gevonden = sorted(
                        (namen[n] for n in namen if q in n and n != nk and not geblokkeerd(n, nk)),
                        key=lambda x: (not x.lower().startswith(q), x.lower()),
                    )[:50]
                    return self.stuur_json(200, {"gebruikers": [{"naam": g, "online": is_online(g.lower())} for g in gevonden]})
                if url.path == "/mij":
                    return self.stuur_json(200, self.overzicht(nk))
                if url.path == "/apparaten":
                    return self.stuur_json(200, {"naam": namen.get(nk, nk), "items": self.apparaten(nk)})
                if url.path == "/profiel":
                    wie = (params.get("wie") or "").lower() or nk
                    return self.stuur_json(200, self.profiel_voor(nk, wie, met_foto=params.get("foto") != "0"))
                if url.path == "/profielen":
                    # Alleen de versies (om te zien welke foto's nieuw zijn)
                    wie = [w.lower() for w in (params.get("wie") or "").split(",") if w][:200]
                    return self.stuur_json(200, {"profielen": {
                        namen[w]: {"versie": profielen.get(w, {}).get("versie", 0),
                                   "foto": bool(profielen.get(w, {}).get("foto")) and self.mag_zien(nk, w, "foto_zicht")}
                        for w in wie if w in namen}})
            raise Fout(404, "Onbekend adres")
        except Fout as f:
            self.stuur_json(f.status, f.json())

    def stuur_pagina(self):
        """De webpagina voor je telefoon: inloggen en bestanden delen met je laptop."""
        try:
            with open(os.path.join(MAP, "telefoon.html"), "rb") as f:
                data = f.read()
        except OSError:
            raise Fout(404, "Onbekend adres")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        self.wfile.write(data)

    def apparaten(self, nk):
        """De laatste dingen die tussen je eigen apparaten zijn gedeeld (nieuwste eerst)."""
        rijen = db.uitvoeren(
            "SELECT id, soort, tekst, extra, tijd FROM berichten WHERE aan = ? ORDER BY id DESC LIMIT 60",
            ("apparaten:" + nk,), haal="alle")
        uit = []
        for id_, soort, tekst, extra, tijd in rijen:
            e = json.loads(extra or "{}")
            item = {"id": id_, "soort": soort, "tekst": tekst, "tijd": tijd, "apparaat": e.get("apparaat", "laptop")}
            if e.get("bestand_id"):
                item["bestand_id"] = e["bestand_id"]
                item["grootte"] = e.get("grootte", 0)
                item["beschikbaar"] = e["bestand_id"] in bestanden
            uit.append(item)
        return uit

    def overzicht(self, nk):
        return {
            "naam": namen[nk],
            "contacten": sorted(
                ({"naam": namen.get(c, c), "favoriet": fav, "online": is_online(c)} for c, fav in contacten.get(nk, {}).items() if c in namen),
                key=lambda x: (not x["favoriet"], x["naam"].lower()),
            ),
            "geblokkeerd": sorted(namen.get(g, g) for g in blokkades.get(nk, ())),
            "groepen": [groep_info(g) for g in sorted(mijn_groepen.get(nk, ())) if g in groepen],
            "online": sorted(namen[n] for n in online if is_online(n) and n in namen and n != nk),
            "niet_storen": sorted(namen[n] for n in niet_storen if n in namen and n != nk and is_bereikbaar(n)),
            "laatste_id": hoogste_id(),
            "laatste_ev": ev_teller,
            "mijn_cursor": cursors.get(nk, 0),
            "email": self.mijn_email(nk),
            "mail_mogelijk": mail_mogelijk(),
        }

    def mag_zien(self, kijker, eigenaar, veld):
        """Mag 'kijker' de foto of info van 'eigenaar' zien? (iedereen, mijn contacten of niemand)"""
        if kijker == eigenaar:
            return True
        if geblokkeerd(eigenaar, kijker):
            return False
        zicht = profielen.get(eigenaar, {}).get(veld, "iedereen")
        if zicht == "niemand":
            return False
        if zicht == "contacten":
            return kijker in contacten.get(eigenaar, {})
        return True

    def profiel_voor(self, kijker, wie, met_foto=True):
        if wie not in namen:
            raise Fout(404, "Deze persoon bestaat niet")
        p = profielen.get(wie, {})
        uit = {
            "naam": namen[wie], "weergave": p.get("weergave", ""), "versie": p.get("versie", 0),
            "online": is_online(wie) and not geblokkeerd(wie, kijker), "niet_storen": wie in niet_storen,
            "info": p.get("info", "") if self.mag_zien(kijker, wie, "info_zicht") else "",
            "foto": (p.get("foto", "") if met_foto else bool(p.get("foto"))) if self.mag_zien(kijker, wie, "foto_zicht") else "",
        }
        if kijker == wie:
            uit["foto_zicht"] = p.get("foto_zicht", "iedereen")
            uit["info_zicht"] = p.get("info_zicht", "iedereen")
        return uit

    def zet_profiel(self, nk, data):
        p = dict(profielen.get(nk) or {"weergave": "", "info": "", "foto": "", "foto_zicht": "iedereen",
                                       "info_zicht": "iedereen", "versie": 0})
        if "weergave" in data:
            w = " ".join(str(data.get("weergave") or "").split())[:40]
            if w and is_beschermde_naam(w) and not is_beschermde_naam(namen[nk]):
                raise Fout(400, "Deze naam is niet toegestaan")
            p["weergave"] = w
        if "info" in data:
            p["info"] = str(data.get("info") or "").strip()[:300]
        if "foto" in data:
            foto = str(data.get("foto") or "")
            if foto:
                try:
                    ruw = base64.b64decode(foto, validate=True)
                except Exception:
                    raise Fout(400, "Deze foto lukt niet")
                if len(ruw) > 250000 or not (ruw[:3] == b"\xff\xd8\xff" or ruw[:8] == b"\x89PNG\r\n\x1a\n"):
                    raise Fout(400, "Deze foto lukt niet")
            p["foto"] = foto
        for veld in ("foto_zicht", "info_zicht"):
            if veld in data and data[veld] in ("iedereen", "contacten", "niemand"):
                p[veld] = data[veld]
        p["versie"] = int(p.get("versie") or 0) + 1
        profielen[nk] = p
        if db.pg:
            db.uitvoeren(
                "INSERT INTO profielen (naam_klein, weergave, info, foto, foto_zicht, info_zicht, versie) VALUES (?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT (naam_klein) DO UPDATE SET weergave = EXCLUDED.weergave, info = EXCLUDED.info, foto = EXCLUDED.foto, "
                "foto_zicht = EXCLUDED.foto_zicht, info_zicht = EXCLUDED.info_zicht, versie = EXCLUDED.versie",
                (nk, p["weergave"], p["info"], p["foto"], p["foto_zicht"], p["info_zicht"], p["versie"]))
        else:
            db.uitvoeren(
                "INSERT OR REPLACE INTO profielen (naam_klein, weergave, info, foto, foto_zicht, info_zicht, versie) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (nk, p["weergave"], p["info"], p["foto"], p["foto_zicht"], p["info_zicht"], p["versie"]))
        # Wie deze persoon volgt of met hem in een groep zit, hoort dat het profiel nieuw is
        doelen = set(volgers.get(nk, ())) | set(contacten.get(nk, {}))
        for g in mijn_groepen.get(nk, ()):
            doelen |= set(groepen.get(g, {}).get("leden", ()))
        doelen.discard(nk)
        for d in doelen:
            stuur_gebeurtenis(d, {"soort": "profiel", "naam": namen[nk], "versie": p["versie"]})
        return self.stuur_json(200, self.profiel_voor(nk, nk))

    def mijn_email(self, nk):
        try:
            rij = db.uitvoeren("SELECT email FROM gebruikers WHERE naam_klein = ?", (nk,), haal="een")
            return (rij[0] or "") if rij else ""
        except Exception:
            return ""

    def poll(self, params):
        try:
            sinds = int(params.get("sinds") or 0)
            ev = int(params.get("ev") or 0)
        except ValueError:
            sinds = ev = 0
        eind = nu() + POLL_WACHTTIJD
        with wakker:
            nk = self.ik(params.get("token"))
            if "zichtbaar" in params:
                zet_zichtbaar(nk, params.get("zichtbaar") == "1")
            if "ns" in params:
                zet_niet_storen(nk, params.get("ns") == "1")
            while True:
                if sessies.get(token_hash(params.get("token"))) != nk:
                    raise Fout(401, "Niet ingelogd")
                nieuw = berichten_voor(nk, sinds)
                evs = [{"ev": i, **e} for i, e in gebeurtenissen.get(nk, ()) if i > ev]
                rest = eind - nu()
                if nieuw or evs or rest <= 0:
                    break
                wakker.wait(min(rest, 5))
            online[nk] = nu()
            # Afleverbevestiging: de afzender ziet "ontvangen" bij zijn persoonlijke berichten
            per_afzender = {}
            for b in nieuw:
                if b["aan"] == nk and b["soort"] != "info":
                    vk = b["van"].lower()
                    per_afzender[vk] = max(per_afzender.get(vk, 0), b["id"])
            for vk, tot in per_afzender.items():
                if vk in namen:
                    stuur_gebeurtenis(vk, {"soort": "ontvangen", "door": namen[nk], "tot_id": tot})
            laatste = max([b["id"] for b in nieuw] + [sinds]) if nieuw else hoogste_id()
            if laatste > cursors.get(nk, 0):
                # Onthouden tot waar alles is afgeleverd (voor een nieuwe computer of na herinstallatie)
                cursors[nk] = laatste
                try:
                    db.uitvoeren("UPDATE gebruikers SET cursor = ? WHERE naam_klein = ?", (laatste, nk))
                except Exception as e:
                    print("cursor bewaren mislukt:", e)
            self.stuur_json(200, {
                "berichten": nieuw, "gebeurtenissen": evs,
                "laatste_id": laatste, "laatste_ev": ev_teller,
            })

    def stuur_bestand(self, pad, naam):
        try:
            bron = open(pad, "rb")
        except OSError:
            raise Fout(404, "Dit bestand bestaat niet (meer)")
        with bron:
            grootte = os.path.getsize(pad)
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(grootte))
            self.send_header("Content-Disposition", "attachment; filename*=UTF-8''" + quote(naam))
            self.end_headers()
            while True:
                stuk = bron.read(256 * 1024)
                if not stuk:
                    break
                self.wfile.write(stuk)

    def geef_bestand(self, bid, token):
        with lock:
            nk = self.ik(token)
            f = bestanden.get(bid)
            if not f or not (f["van"] == nk or lid_van(nk, f["aan"])):
                raise Fout(404, "Dit bestand is niet meer beschikbaar. Bestanden blijven 7 dagen bewaard, of korter als de server opnieuw is opgestart.")
            f = dict(f)
        self.stuur_bestand(f["pad"], f["naam"])

    # ----------------------------------------------------------------- WebSocket
    def audio_websocket(self, params):
        sleutel = self.headers.get("Sec-WebSocket-Key")
        if not sleutel or "websocket" not in (self.headers.get("Upgrade") or "").lower():
            raise Fout(400, "Alleen WebSocket")
        gid = params.get("gesprek") or ""
        with lock:
            nk = self.ik(params.get("token"))
            gs = gesprekken.get(gid)
            if not gs or gs["status"] != "actief" or nk not in (gs["beller"], gs["gebelde"]):
                raise Fout(403, "Geen actief gesprek")
            ander = gs["gebelde"] if nk == gs["beller"] else gs["beller"]
        accept = base64.b64encode(hashlib.sha1((sleutel + WS_GUID).encode()).digest()).decode()
        self.send_response(101)
        self.send_header("Upgrade", "websocket")
        self.send_header("Connection", "Upgrade")
        self.send_header("Sec-WebSocket-Accept", accept)
        self.end_headers()
        self.close_connection = True
        conn = WsVerbinding(self.wfile)
        with lock:
            oud = gs["verbindingen"].get(nk)
            if oud:
                oud.sluit()
            gs["verbindingen"][nk] = conn
        self.connection.settimeout(30)
        try:
            while conn.open:
                frame = lees_ws_frame(self.rfile)
                if frame is None:
                    break
                opcode, data = frame
                if opcode == 8:
                    break
                if opcode == 9:
                    conn.stuur(10, data)
                    continue
                if opcode in (0, 1, 2):
                    peer = gs["verbindingen"].get(ander)
                    if peer:
                        peer.stuur(1 if opcode == 1 else 2, data)
        except (OSError, struct.error):
            pass
        finally:
            with lock:
                if gs["verbindingen"].get(nk) is conn:
                    del gs["verbindingen"][nk]
                    beeindig_gesprek(gid)
            conn.open = False

    def groeps_websocket(self, params):
        """Geluid in een groepsgesprek: wat je stuurt, gaat naar alle anderen (met jouw nummer ervoor)."""
        sleutel = self.headers.get("Sec-WebSocket-Key")
        if not sleutel or "websocket" not in (self.headers.get("Upgrade") or "").lower():
            raise Fout(400, "Alleen WebSocket")
        gid = params.get("groep") or ""
        with lock:
            nk = self.ik(params.get("token"))
            k = groepsgesprekken.get(gid)
            if not k or not lid_van(nk, "groep:" + gid):
                raise Fout(403, "Dit groepsgesprek bestaat niet (meer)")
            if nk not in k["deelnemers"] and len(k["deelnemers"]) >= MAX_GROEPSGESPREK:
                raise Fout(409, "Het groepsgesprek is vol (maximaal %d mensen)", MAX_GROEPSGESPREK)
            if any(nk in (g["beller"], g["gebelde"]) and g["status"] in ("gaat over", "actief") for g in gesprekken.values()):
                raise Fout(409, "Je bent al in gesprek")
        accept = base64.b64encode(hashlib.sha1((sleutel + WS_GUID).encode()).digest()).decode()
        self.send_response(101)
        self.send_header("Upgrade", "websocket")
        self.send_header("Connection", "Upgrade")
        self.send_header("Sec-WebSocket-Accept", accept)
        self.end_headers()
        self.close_connection = True
        conn = WsVerbinding(self.wfile)
        with lock:
            oud = k["deelnemers"].get(nk)
            if oud:
                oud.sluit()
            if nk not in k["nummers"]:
                k["nummers"][nk] = k["volgend"] % 250
                k["volgend"] += 1
            nummer = k["nummers"][nk]
            k["deelnemers"][nk] = conn
            meld_deelnemers(gid)
        self.connection.settimeout(30)
        try:
            while conn.open:
                frame = lees_ws_frame(self.rfile)
                if frame is None:
                    break
                opcode, data = frame
                if opcode == 8:
                    break
                if opcode == 9:
                    conn.stuur(10, data)
                    continue
                if opcode == 2 and data:
                    pakket = b"\x03" + bytes([nummer]) + data
                    for ander, peer in list(k["deelnemers"].items()):
                        if ander != nk:
                            peer.stuur(2, pakket)
                elif opcode == 1:
                    # Tekstsignaal (bijv. gedempt) doorgeven met naam erbij
                    try:
                        tekst = json.dumps({"van": namen.get(nk, nk), "signaal": data.decode("utf-8")[:40]}).encode("utf-8")
                    except UnicodeDecodeError:
                        continue
                    for ander, peer in list(k["deelnemers"].items()):
                        if ander != nk:
                            peer.stuur(1, tekst)
        except (OSError, struct.error):
            pass
        finally:
            with lock:
                if k["deelnemers"].get(nk) is conn:
                    del k["deelnemers"][nk]
                    if not k["deelnemers"]:
                        groepsgesprekken.pop(gid, None)
                        for lid in groepen.get(gid, {}).get("leden", ()):
                            stuur_gebeurtenis(lid, {"soort": "groepsgesprek", "groep": gid, "deelnemers": []})
                        info_bericht(nk, "groep:" + gid, "Het groepsgesprek is afgelopen")
                    else:
                        meld_deelnemers(gid)
            conn.open = False

    # ----------------------------------------------------------------- POST
    def do_POST(self):
        url = urlparse(self.path)
        try:
            if url.path == "/bestand":
                return self.ontvang_bestand(url)
            if url.path == "/scherm":
                return self.ontvang_scherm(url)
            data = self.lees_json()
            pad = url.path
            if pad in ("/registreren", "/inloggen"):
                return self.account(pad, data)
            if pad == "/herstel/aanvragen":
                return self.herstel_aanvragen(data)
            if pad == "/herstel/bevestigen":
                return self.herstel_bevestigen(data)
            with lock:
                if pad == "/uitloggen":
                    th = token_hash(data.get("token"))
                    nk = sessies.pop(th, None)
                    db.uitvoeren("DELETE FROM sessies WHERE token_hash = ?", (th,))
                    if nk and not any(v == nk for v in sessies.values()):
                        was = is_online(nk)
                        online.pop(nk, None)
                        zichtbaar.pop(nk, None)
                        if was:
                            meld_online_status(nk, False)
                    return self.stuur_json(200, {"ok": True})
                nk = self.ik(data.get("token"))
                if pad == "/mij":
                    return self.stuur_json(200, self.overzicht(nk))
                if pad == "/aanwezig":
                    zet_zichtbaar(nk, bool(data.get("zichtbaar")))
                    if "niet_storen" in data:
                        zet_niet_storen(nk, data.get("niet_storen"))
                    return self.stuur_json(200, {"ok": True})
                if pad == "/versturen":
                    return self.versturen(nk, data)
                if pad == "/wachtwoord":
                    return self.wachtwoord(nk, data)
                if pad == "/profiel":
                    return self.zet_profiel(nk, data)
                if pad == "/email":
                    return self.zet_email(nk, data)
                if pad == "/bewerken":
                    return self.bewerken(nk, data)
                if pad == "/verwijderen":
                    return self.verwijderen(nk, data)
                if pad == "/groepsgesprek":
                    return self.groepsgesprek_starten(nk, data)
                if pad == "/gesprek_toevoegen":
                    return self.gesprek_toevoegen(nk, data)
                if pad == "/contact":
                    return self.contact(nk, data)
                if pad == "/blokkeer":
                    return self.blokkeer(nk, data)
                if pad.startswith("/groep/"):
                    return self.groep(nk, pad[7:], data)
                if pad == "/typen":
                    aan = self.ontvanger(nk, data.get("aan"))
                    if aan != "*":
                        for o in ontvangers(aan, nk):
                            stuur_gebeurtenis(o, {"soort": "typen", "van": namen[nk], "chat": aan if aan.startswith("groep:") else ""})
                    return self.stuur_json(200, {"ok": True})
                if pad == "/gelezen":
                    partner = (data.get("partner") or "").lower()
                    if partner in namen and not geblokkeerd(partner, nk):
                        stuur_gebeurtenis(partner, {"soort": "gelezen", "door": namen[nk], "tot_id": int(data.get("tot_id") or 0)})
                    return self.stuur_json(200, {"ok": True})
                if pad in ("/bellen", "/opnemen", "/ophangen", "/overgaan"):
                    return self.gesprek(nk, pad, data)
            raise Fout(404, "Onbekend adres")
        except Fout as f:
            self.close_connection = True
            self.stuur_json(f.status, f.json())

    def account(self, pad, data):
        naam = (data.get("naam") or "").strip()
        wachtwoord = data.get("wachtwoord") or ""
        if not isinstance(wachtwoord, str):
            raise Fout(400, "Ongeldig wachtwoord")
        nk = naam.lower()
        if pad == "/registreren":
            email = (data.get("email") or "").strip()
            if email and not geldig_email(email):
                raise Fout(400, "Dit e-mailadres klopt niet")
            if not geldige_naam(naam):
                raise Fout(400, "Ongeldige naam. Gebruik maximaal 30 letters, cijfers, spaties of - _ .")
            if len(wachtwoord) < MIN_WACHTWOORD:
                raise Fout(400, "Het wachtwoord moet minstens %d tekens hebben", MIN_WACHTWOORD)
            zout = secrets.token_hex(16)
            h = hash_wachtwoord(wachtwoord, zout)
            with lock:
                if nk in namen or is_beschermde_naam(naam):
                    raise Fout(409, "Deze naam is al in gebruik. Kies een andere naam.")
                begin = hoogste_id()
                db.uitvoeren("INSERT INTO gebruikers (naam_klein, naam, hash, zout, aangemaakt, cursor, email) VALUES (?, ?, ?, ?, ?, ?, ?)",
                             (nk, naam, h, zout, int(nu()), begin, email))
                namen[nk] = naam
                cursors[nk] = begin
        else:
            with lock:
                pogingen = [t for t in inlogpogingen.get(nk, []) if nu() - t < 600]
                if len(pogingen) >= 10:
                    raise Fout(429, "Te vaak een verkeerd wachtwoord. Probeer het over 10 minuten opnieuw.")
                rij = db.uitvoeren("SELECT naam, hash, zout FROM gebruikers WHERE naam_klein = ?", (nk,), haal="een")
            if not rij or not hmac.compare_digest(hash_wachtwoord(wachtwoord, rij[2]), rij[1]):
                with lock:
                    inlogpogingen[nk] = pogingen + [nu()]
                raise Fout(401, "Naam of wachtwoord klopt niet")
            naam = rij[0]
        token = secrets.token_urlsafe(32)
        with lock:
            db.uitvoeren("INSERT INTO sessies (token_hash, naam_klein, aangemaakt) VALUES (?, ?, ?)",
                         (token_hash(token), nk, int(nu())))
            sessies[token_hash(token)] = nk
            zie_gebruiker(nk)
            self.stuur_json(200, {"token": token, "naam": naam, "laatste_id": hoogste_id(), "laatste_ev": ev_teller})

    def wachtwoord(self, nk, data):
        oud, nieuw = data.get("oud") or "", data.get("nieuw") or ""
        rij = db.uitvoeren("SELECT hash, zout FROM gebruikers WHERE naam_klein = ?", (nk,), haal="een")
        if not rij or not hmac.compare_digest(hash_wachtwoord(oud, rij[1]), rij[0]):
            raise Fout(401, "Het huidige wachtwoord klopt niet")
        if len(nieuw) < MIN_WACHTWOORD:
            raise Fout(400, "Het nieuwe wachtwoord moet minstens %d tekens hebben", MIN_WACHTWOORD)
        zout = secrets.token_hex(16)
        db.uitvoeren("UPDATE gebruikers SET hash = ?, zout = ? WHERE naam_klein = ?", (hash_wachtwoord(nieuw, zout), zout, nk))
        # Alle andere sessies uitloggen
        huidig = token_hash(data.get("token"))
        for th in [t for t, n in sessies.items() if n == nk and t != huidig]:
            del sessies[th]
            db.uitvoeren("DELETE FROM sessies WHERE token_hash = ?", (th,))
        self.stuur_json(200, {"ok": True})

    def zet_email(self, nk, data):
        email = (data.get("email") or "").strip()
        if email and not geldig_email(email):
            raise Fout(400, "Dit e-mailadres klopt niet")
        rij = db.uitvoeren("SELECT hash, zout FROM gebruikers WHERE naam_klein = ?", (nk,), haal="een")
        if not rij or not hmac.compare_digest(hash_wachtwoord(data.get("wachtwoord") or "", rij[1]), rij[0]):
            raise Fout(401, "Het wachtwoord klopt niet")
        db.uitvoeren("UPDATE gebruikers SET email = ? WHERE naam_klein = ?", (email, nk))
        self.stuur_json(200, {"ok": True, "email": email})

    def _zoek_account(self, wie):
        """Zoekt een account op naam of e-mailadres. Geeft (naam_klein, naam, email) of None."""
        wie = (wie or "").strip() if isinstance(wie, str) else ""
        if not wie:
            return None
        if "@" in wie:
            rijen = db.uitvoeren("SELECT naam_klein, naam, email FROM gebruikers WHERE LOWER(email) = ?", (wie.lower(),), haal="alle")
            return tuple(rijen[0]) if len(rijen) == 1 else None
        rij = db.uitvoeren("SELECT naam_klein, naam, email FROM gebruikers WHERE naam_klein = ?", (wie.lower(),), haal="een")
        return tuple(rij) if rij else None

    def herstel_aanvragen(self, data):
        if not mail_mogelijk():
            raise Fout(503, "Wachtwoord herstellen via e-mail is nog niet ingesteld op de server")
        account = self._zoek_account(data.get("wie"))
        antwoord = {"ok": True}
        if account and account[2]:
            nk, naam, email = account
            with lock:
                pogingen = [t for t in inlogpogingen.get("herstel:" + nk, []) if nu() - t < 3600]
                if pogingen and nu() - pogingen[-1] < 60:
                    raise Fout(429, "Er is net al een code gestuurd. Wacht een minuut en probeer het opnieuw.")
                if len(pogingen) >= 5:
                    raise Fout(429, "Te vaak een code aangevraagd. Probeer het over een uur opnieuw.")
                inlogpogingen["herstel:" + nk] = pogingen + [nu()]
            code = "%06d" % secrets.randbelow(1000000)
            zout = nk
            db.uitvoeren("DELETE FROM herstel WHERE naam_klein = ?", (nk,))
            db.uitvoeren("INSERT INTO herstel (naam_klein, code_hash, verloopt, pogingen) VALUES (?, ?, ?, 0)",
                         (nk, hashlib.sha256((zout + code).encode()).hexdigest(), int(nu()) + HERSTEL_GELDIG))
            tekst = (
                "Hallo %s,\n\nJe herstelcode voor Patron Chat is: %s\n\n"
                "Vul deze code in de add-on in bij Wachtwoord vergeten. De code werkt 15 minuten.\n"
                "Heb je dit niet zelf aangevraagd? Dan kun je deze mail negeren.\n\n"
                "Hello %s,\n\nYour Patron Chat recovery code is: %s\nIt is valid for 15 minutes.\n"
            ) % (naam, " ".join(code), naam, " ".join(code))
            try:
                verstuur_mail(email, "Patron Chat: herstelcode %s" % code, tekst)
            except Exception as e:
                print("mail versturen mislukt:", e)
                raise Fout(502, "De e-mail kon niet worden verstuurd. Probeer het later opnieuw.")
            # Gedeeltelijk e-mailadres teruggeven, zodat je weet waar je moet kijken
            lokaal, _, domein = email.partition("@")
            antwoord["email"] = (lokaal[:2] + "***@" + domein) if lokaal else ""
        elif account:
            raise Fout(400, "Bij dit account hoort geen e-mailadres. Daardoor kan het wachtwoord niet via e-mail worden hersteld.")
        else:
            raise Fout(404, "Er is geen account met deze naam of dit e-mailadres")
        self.stuur_json(200, antwoord)

    def herstel_bevestigen(self, data):
        account = self._zoek_account(data.get("wie"))
        code = "".join(c for c in str(data.get("code") or "") if c.isdigit())
        nieuw = data.get("nieuw") or ""
        if not isinstance(nieuw, str) or len(nieuw) < MIN_WACHTWOORD:
            raise Fout(400, "Het nieuwe wachtwoord moet minstens %d tekens hebben", MIN_WACHTWOORD)
        if not account:
            raise Fout(400, "De code klopt niet of is verlopen")
        nk, naam = account[0], account[1]
        with lock:
            rij = db.uitvoeren("SELECT code_hash, verloopt, pogingen FROM herstel WHERE naam_klein = ?", (nk,), haal="een")
            if not rij or rij[1] < nu() or rij[2] >= HERSTEL_POGINGEN:
                raise Fout(400, "De code klopt niet of is verlopen")
            if not hmac.compare_digest(hashlib.sha256((nk + code).encode()).hexdigest(), rij[0]):
                db.uitvoeren("UPDATE herstel SET pogingen = pogingen + 1 WHERE naam_klein = ?", (nk,))
                raise Fout(400, "De code klopt niet of is verlopen")
            db.uitvoeren("DELETE FROM herstel WHERE naam_klein = ?", (nk,))
            zout = secrets.token_hex(16)
            db.uitvoeren("UPDATE gebruikers SET hash = ?, zout = ? WHERE naam_klein = ?", (hash_wachtwoord(nieuw, zout), zout, nk))
            # Overal uitloggen (iemand anders kende misschien het oude wachtwoord)
            for th in [t for t, n in sessies.items() if n == nk]:
                del sessies[th]
            db.uitvoeren("DELETE FROM sessies WHERE naam_klein = ?", (nk,))
            inlogpogingen.pop(nk, None)
            token = secrets.token_urlsafe(32)
            db.uitvoeren("INSERT INTO sessies (token_hash, naam_klein, aangemaakt) VALUES (?, ?, ?)",
                         (token_hash(token), nk, int(nu())))
            sessies[token_hash(token)] = nk
            zie_gebruiker(nk)
            self.stuur_json(200, {"token": token, "naam": naam, "laatste_id": hoogste_id(), "laatste_ev": ev_teller})

    def versturen(self, nk, data):
        tekst = data.get("tekst")
        if not isinstance(tekst, str) or not tekst.strip():
            raise Fout(400, "Leeg bericht")
        if len(tekst) > MAX_TEKST:
            raise Fout(400, "Bericht is te lang (maximaal %d tekens)", MAX_TEKST)
        aan = self.ontvanger(nk, data.get("aan"))
        if nu() - laatst_verstuurd.get(nk, 0) < MIN_TIJD_TUSSEN_BERICHTEN:
            raise Fout(429, "Je verstuurt te snel berichten")
        laatst_verstuurd[nk] = nu()
        extra = {"apparaat": apparaat(data.get("apparaat"))} if aan.startswith("apparaten:") else {}
        antwoord = self.antwoord_info(nk, aan, data.get("antwoord_op"))
        if antwoord:
            extra.update(antwoord)
        id_ = bewaar_bericht(nk, aan, "bericht", tekst.strip(), extra or None)
        groep = aan == "*" or aan.startswith("groep:") or aan.startswith("apparaten:")
        self.stuur_json(200, {"ok": True, "id": id_, "online": groep or is_online(aan), "bereikbaar": groep or is_bereikbaar(aan),
                              "niet_storen": (not groep) and aan in niet_storen})

    def antwoord_info(self, nk, aan, bid):
        """Gegevens van het bericht waarop je antwoordt (alleen binnen dezelfde chat)."""
        try:
            bid = int(bid or 0)
        except (TypeError, ValueError):
            return None
        if not bid:
            return None
        rij = db.uitvoeren("SELECT van, van_klein, aan, soort, tekst FROM berichten WHERE id = ?", (bid,), haal="een")
        if not rij:
            return None
        van, van_nk, oud_aan, soort, tekst = rij
        zelfde = oud_aan == aan or (not aan.startswith(("groep:", "apparaten:")) and aan != "*"
                                     and {van_nk, oud_aan} == {nk, aan})
        if not zelfde:
            return None
        if soort == "verwijderd":
            tekst = ""
        return {"antwoord_op": bid, "antwoord_van": van, "antwoord_tekst": (tekst or "")[:120], "antwoord_soort": soort}

    def eigen_bericht(self, nk, bid):
        try:
            bid = int(bid or 0)
        except (TypeError, ValueError):
            bid = 0
        rij = db.uitvoeren("SELECT van_klein, aan, soort, extra FROM berichten WHERE id = ?", (bid,), haal="een")
        if not rij or rij[0] != nk:
            raise Fout(404, "Je kunt alleen je eigen berichten aanpassen")
        return bid, rij[1], rij[2], json.loads(rij[3] or "{}")

    def meld_wijziging(self, nk, aan, ev):
        """Laat iedereen die het bericht kan zien weten dat het is aangepast of verwijderd."""
        if aan == "*":
            ontvangers = [n for n in online if is_bereikbaar(n)]
        elif aan.startswith("groep:"):
            ontvangers = list(groepen.get(aan[6:], {}).get("leden", ()))
        elif aan.startswith("apparaten:"):
            ontvangers = [nk]
        else:
            ontvangers = [aan, nk]
        for n in ontvangers:
            stuur_gebeurtenis(n, ev)

    def bewerken(self, nk, data):
        tekst = data.get("tekst")
        if not isinstance(tekst, str) or not tekst.strip():
            raise Fout(400, "Leeg bericht")
        if len(tekst) > MAX_TEKST:
            raise Fout(400, "Bericht is te lang (maximaal %d tekens)", MAX_TEKST)
        bid, aan, soort, extra = self.eigen_bericht(nk, data.get("id"))
        if soort != "bericht":
            raise Fout(400, "Alleen tekstberichten kun je aanpassen")
        extra["bewerkt"] = True
        db.uitvoeren("UPDATE berichten SET tekst = ?, extra = ? WHERE id = ?", (tekst.strip(), json.dumps(extra), bid))
        self.meld_wijziging(nk, aan, {"soort": "bericht_gewijzigd", "id": bid, "tekst": tekst.strip(), "bewerkt": True})
        self.stuur_json(200, {"ok": True})

    def verwijderen(self, nk, data):
        bid, aan, soort, extra = self.eigen_bericht(nk, data.get("id"))
        db.uitvoeren("UPDATE berichten SET soort = 'verwijderd', tekst = '', extra = '{}' WHERE id = ?", (bid,))
        if extra.get("bestand_id") and extra["bestand_id"] in bestanden:
            f = bestanden.pop(extra["bestand_id"])
            try:
                os.remove(f["pad"])
            except OSError:
                pass
        self.meld_wijziging(nk, aan, {"soort": "bericht_gewijzigd", "id": bid, "verwijderd": True})
        self.stuur_json(200, {"ok": True})

    def groepsgesprek_starten(self, nk, data):
        gid = (data.get("groep") or "").strip()
        if not lid_van(nk, "groep:" + gid) or gid not in groepen:
            raise Fout(403, "Je bent geen lid van deze groep")
        k = groepsgesprekken.get(gid)
        if k is None:
            if in_gesprek(nk):
                raise Fout(409, "Je bent al in gesprek")
            groepsgesprekken[gid] = {"deelnemers": {}, "nummers": {}, "tijd": nu(), "door": nk, "volgend": 0}
            # Alle groepsleden laten weten dat er een groepsgesprek is (niet bij niet storen)
            for lid in groepen[gid]["leden"]:
                if lid != nk and lid not in niet_storen:
                    stuur_gebeurtenis(lid, {"soort": "groepsoproep", "groep": gid, "groep_naam": groepen[gid]["naam"],
                                            "van": namen.get(nk, nk)})
            info_bericht(nk, "groep:" + gid, "%s is een groepsgesprek begonnen", namen.get(nk, nk))
        self.stuur_json(200, {"ok": True, "deelnemers": groepsgesprek_deelnemers(gid)})

    def gesprek_toevoegen(self, nk, data):
        """Iemand toevoegen aan een lopend gesprek. Een gesprek met twee wordt dan een groepsgesprek."""
        doel = (data.get("naam") or "").strip().lower()
        if doel not in namen or doel == nk:
            raise Fout(404, "Deze persoon bestaat niet")
        if geblokkeerd(doel, nk) or geblokkeerd(nk, doel):
            raise Fout(403, "%s is niet bereikbaar", namen[doel])
        if not is_bereikbaar(doel):
            raise Fout(404, "%s is niet online", namen[doel])
        if doel in niet_storen:
            raise Fout(409, "%s wil niet gestoord worden", namen[doel])
        gid = (data.get("groep") or "").strip()
        if gid:
            # Al een groepsgesprek: lid maken (als dat nog niet zo is) en laten overgaan
            g = groepen.get(gid)
            if not g or nk not in g["leden"] or gid not in groepsgesprekken:
                raise Fout(404, "Dit gesprek bestaat niet meer")
            if doel in groepsgesprekken[gid]["deelnemers"]:
                raise Fout(409, "%s doet al mee", namen[doel])
            if doel not in g["leden"]:
                self._voeg_lid_toe(gid, doel)
                info_bericht(nk, "groep:" + gid, "%s heeft %s toegevoegd", namen[nk], namen[doel])
            stuur_gebeurtenis(doel, {"soort": "groepsoproep", "groep": gid, "groep_naam": g["naam"], "van": namen[nk]})
            return self.stuur_json(200, {"ok": True, "groep": gid})
        oud = gesprekken.get(data.get("gesprek_id") or "")
        if not oud or nk not in (oud["beller"], oud["gebelde"]) or oud["status"] != "actief":
            raise Fout(404, "Dit gesprek bestaat niet meer")
        ander = oud["gebelde"] if nk == oud["beller"] else oud["beller"]
        if doel == ander:
            raise Fout(409, "%s doet al mee", namen[doel])
        naam = ("Gesprek: " + ", ".join(namen[x] for x in (nk, ander, doel)))[:50]
        gid = secrets.token_urlsafe(8)
        db.uitvoeren("INSERT INTO groepen (id, naam, eigenaar, aangemaakt) VALUES (?, ?, ?, ?)", (gid, naam, nk, int(nu())))
        groepen[gid] = {"naam": naam, "eigenaar": nk, "leden": set()}
        for lid in (nk, ander, doel):
            self._voeg_lid_toe(gid, lid)
        groepsgesprekken[gid] = {"deelnemers": {}, "nummers": {}, "tijd": nu(), "door": nk, "volgend": 0}
        info_bericht(nk, "groep:" + gid, "%s heeft %s aan het gesprek toegevoegd", namen[nk], namen[doel])
        # De twee die al bellen gaan samen over naar het groepsgesprek; de nieuwe persoon wordt gebeld
        for x in (nk, ander):
            stuur_gebeurtenis(x, {"soort": "naar_groep", "groep": gid, "groep_naam": naam, "gesprek_id": data.get("gesprek_id")})
        stuur_gebeurtenis(doel, {"soort": "groepsoproep", "groep": gid, "groep_naam": naam, "van": namen[nk]})
        oud["status"] = "klaar"
        oud["tijd"] = nu()
        for v in list(oud["verbindingen"].values()):
            v.sluit()
        return self.stuur_json(200, {"ok": True, "groep": gid, "groep_naam": naam})

    def contact(self, nk, data):
        doel = (data.get("naam") or "").strip().lower()
        actie = data.get("actie")
        if doel not in namen or doel == nk:
            raise Fout(404, "Deze persoon bestaat niet")
        lijst = contacten.setdefault(nk, {})
        if actie == "toevoegen":
            if doel not in lijst:
                db.uitvoeren("INSERT INTO contacten (eigenaar, contact, favoriet) VALUES (?, ?, 0)", (nk, doel))
                lijst[doel] = False
                volgers.setdefault(doel, set()).add(nk)
        elif actie == "verwijderen":
            db.uitvoeren("DELETE FROM contacten WHERE eigenaar = ? AND contact = ?", (nk, doel))
            lijst.pop(doel, None)
            volgers.get(doel, set()).discard(nk)
        elif actie in ("favoriet", "geen_favoriet"):
            fav = actie == "favoriet"
            if doel not in lijst:
                db.uitvoeren("INSERT INTO contacten (eigenaar, contact, favoriet) VALUES (?, ?, ?)", (nk, doel, int(fav)))
                volgers.setdefault(doel, set()).add(nk)
            else:
                db.uitvoeren("UPDATE contacten SET favoriet = ? WHERE eigenaar = ? AND contact = ?", (int(fav), nk, doel))
            lijst[doel] = fav
        else:
            raise Fout(400, "Onbekende actie")
        self.stuur_json(200, self.overzicht(nk))

    def blokkeer(self, nk, data):
        doel = (data.get("naam") or "").strip().lower()
        if doel not in namen or doel == nk:
            raise Fout(404, "Deze persoon bestaat niet")
        lijst = blokkades.setdefault(nk, set())
        if data.get("blokkeren", True):
            if doel not in lijst:
                db.uitvoeren("INSERT INTO blokkades (eigenaar, geblokkeerd) VALUES (?, ?)", (nk, doel))
                lijst.add(doel)
            # Een lopend gesprek met deze persoon beëindigen
            for gid, g in list(gesprekken.items()):
                if g["status"] != "klaar" and {g["beller"], g["gebelde"]} == {nk, doel}:
                    beeindig_gesprek(gid)
        else:
            db.uitvoeren("DELETE FROM blokkades WHERE eigenaar = ? AND geblokkeerd = ?", (nk, doel))
            lijst.discard(doel)
        self.stuur_json(200, self.overzicht(nk))

    def groep(self, nk, actie, data):
        if actie == "maken":
            naam = (data.get("naam") or "").strip()
            if not naam or len(naam) > 50:
                raise Fout(400, "Geef de groep een naam van maximaal 50 tekens")
            gid = secrets.token_urlsafe(8)
            db.uitvoeren("INSERT INTO groepen (id, naam, eigenaar, aangemaakt) VALUES (?, ?, ?, ?)", (gid, naam, nk, int(nu())))
            groepen[gid] = {"naam": naam, "eigenaar": nk, "leden": set()}
            leden = {nk} | {n.strip().lower() for n in data.get("leden") or [] if isinstance(n, str)}
            for lid in leden:
                if lid in namen and (lid == nk or not geblokkeerd(lid, nk)):
                    self._voeg_lid_toe(gid, lid)
            info_bericht(nk, "groep:" + gid, "%s heeft de groep %s gemaakt", namen[nk], naam)
            return self.stuur_json(200, {"ok": True, "groep": groep_info(gid)})
        gid = data.get("groep") or ""
        g = groepen.get(gid)
        if not g or nk not in g["leden"]:
            raise Fout(404, "Deze groep bestaat niet")
        if actie == "toevoegen":
            nieuw = []
            for n in data.get("leden") or []:
                lid = (n or "").strip().lower()
                if lid in namen and lid not in g["leden"] and not geblokkeerd(lid, nk):
                    self._voeg_lid_toe(gid, lid)
                    nieuw.append(namen[lid])
            if nieuw:
                info_bericht(nk, "groep:" + gid, "%s heeft %s toegevoegd", namen[nk], ", ".join(nieuw))
        elif actie == "verwijderen":
            if g["eigenaar"] != nk:
                raise Fout(403, "Alleen de maker van de groep kan leden verwijderen")
            for n in data.get("leden") or []:
                lid = (n or "").strip().lower()
                if lid in g["leden"] and lid != nk:
                    self._verwijder_lid(gid, lid)
                    info_bericht(nk, "groep:" + gid, "%s heeft %s verwijderd", namen[nk], namen.get(lid, lid))
        elif actie == "verlaten":
            self._verwijder_lid(gid, nk)
            if g["leden"]:
                if g["eigenaar"] == nk:
                    g["eigenaar"] = sorted(g["leden"])[0]
                    db.uitvoeren("UPDATE groepen SET eigenaar = ? WHERE id = ?", (g["eigenaar"], gid))
                info_bericht(nk, "groep:" + gid, "%s heeft de groep verlaten", namen[nk])
            else:
                db.uitvoeren("DELETE FROM groepen WHERE id = ?", (gid,))
                del groepen[gid]
            return self.stuur_json(200, {"ok": True})
        elif actie == "hernoemen":
            naam = (data.get("naam") or "").strip()
            if not naam or len(naam) > 50:
                raise Fout(400, "Geef de groep een naam van maximaal 50 tekens")
            g["naam"] = naam
            db.uitvoeren("UPDATE groepen SET naam = ? WHERE id = ?", (naam, gid))
            info_bericht(nk, "groep:" + gid, "%s heeft de groep hernoemd naar %s", namen[nk], naam)
        else:
            raise Fout(400, "Onbekende actie")
        self.stuur_json(200, {"ok": True, "groep": groep_info(gid)})

    def _voeg_lid_toe(self, gid, lid):
        db.uitvoeren("INSERT INTO groepsleden (groep, naam_klein) VALUES (?, ?)", (gid, lid))
        groepen[gid]["leden"].add(lid)
        mijn_groepen.setdefault(lid, set()).add(gid)
        stuur_gebeurtenis(lid, {"soort": "groepen_gewijzigd"})

    def _verwijder_lid(self, gid, lid):
        db.uitvoeren("DELETE FROM groepsleden WHERE groep = ? AND naam_klein = ?", (gid, lid))
        groepen[gid]["leden"].discard(lid)
        mijn_groepen.get(lid, set()).discard(gid)
        stuur_gebeurtenis(lid, {"soort": "groepen_gewijzigd"})

    def gesprek(self, nk, pad, data):
        ruim_gesprekken_op()
        if pad == "/bellen":
            doel = (data.get("aan") or "").strip().lower()
            if doel not in namen or doel == nk:
                raise Fout(400, "Kies eerst een persoon om te bellen")
            if geblokkeerd(doel, nk) or geblokkeerd(nk, doel):
                raise Fout(403, "%s is niet bereikbaar", namen[doel])
            if not is_bereikbaar(doel):
                raise Fout(404, "%s is niet online", namen[doel])
            if doel in niet_storen:
                # Niet storen: niet laten overgaan, wel als gemiste oproep melden
                stuur_gebeurtenis(doel, {"soort": "gemiste_oproep", "van": namen[nk]})
                raise Fout(409, "%s heeft niet storen aan. Je oproep wordt als gemiste oproep gemeld.", namen[doel])
            if in_gesprek(nk):
                raise Fout(409, "Je bent al in gesprek")
            if in_gesprek(doel):
                raise Fout(409, "%s is al in gesprek", namen[doel])
            gid = secrets.token_urlsafe(12)
            gesprekken[gid] = {"beller": nk, "gebelde": doel, "status": "gaat over", "tijd": nu(), "verbindingen": {}}
            stuur_gebeurtenis(doel, {"soort": "oproep", "gesprek_id": gid, "van": namen[nk]})
            return self.stuur_json(200, {"ok": True, "gesprek_id": gid})
        gid = data.get("gesprek_id") or ""
        gs = gesprekken.get(gid)
        if not gs or nk not in (gs["beller"], gs["gebelde"]):
            raise Fout(404, "Dit gesprek bestaat niet meer")
        if pad == "/overgaan":
            if gs["status"] == "gaat over" and nk == gs["gebelde"] and not gs.get("gemeld"):
                gs["gemeld"] = True
                gesprek_gebeurtenis(gs["beller"], gid, "gaat_over")
            # De ontvanger vraagt dit regelmatig, zodat het nooit blijft rinkelen als de beller al weg is
            return self.stuur_json(200, {"ok": True, "status": gs["status"]})
        if pad == "/opnemen":
            if gs["status"] != "gaat over" or nk != gs["gebelde"]:
                raise Fout(409, "Dit gesprek kan niet meer worden opgenomen")
            gs["status"] = "actief"
            gs["tijd"] = nu()
            gesprek_gebeurtenis(gs["beller"], gid, "aangenomen")
            return self.stuur_json(200, {"ok": True})
        if gs["status"] == "gaat over":
            if data.get("reden") == "gemist":
                wat = "gemist"  # niet opgenomen binnen de tijd
            else:
                wat = "geweigerd" if nk == gs["gebelde"] else "gemist"
        else:
            wat = "beeindigd"
        beeindig_gesprek(gid, door=nk, gebeurtenis=wat)
        self.stuur_json(200, {"ok": True})

    # ---- scherm delen tijdens een gesprek: het laatste beeld (jpg) wordt doorgegeven aan de ander ----
    def _scherm_gesprek(self, nk, gid):
        g = gesprekken.get(gid or "")
        if not g or nk not in (g["beller"], g["gebelde"]) or g["status"] == "klaar":
            raise Fout(404, "Dit gesprek bestaat niet meer")
        return g

    def ontvang_scherm(self, url):
        params = {k: v[0] for k, v in parse_qs(url.query).items()}
        try:
            lengte = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            lengte = 0
        if lengte > 2000000:
            raise Fout(413, "Beeld is te groot")
        data = self.rfile.read(lengte) if lengte > 0 else b""
        if data and data[:3] != b"\xff\xd8\xff":
            raise Fout(400, "Ongeldig beeld")
        with lock:
            nk = self.ik(params.get("token"))
            g = self._scherm_gesprek(nk, params.get("gesprek"))
            scherm = g.setdefault("scherm", {})
            if data:
                nr = scherm.get(nk, {}).get("nr", 0) + 1
                scherm[nk] = {"data": data, "nr": nr, "tijd": nu()}
            else:
                scherm.pop(nk, None)
                nr = 0
        return self.stuur_json(200, {"ok": True, "nr": nr})

    def geef_scherm(self, params):
        try:
            na = int(params.get("na") or 0)
        except ValueError:
            na = 0
        with lock:
            nk = self.ik(params.get("token"))
            g = self._scherm_gesprek(nk, params.get("gesprek"))
            ander = g["gebelde"] if nk == g["beller"] else g["beller"]
            beeld = (g.get("scherm") or {}).get(ander)
        if not beeld or beeld["nr"] <= na:
            self.send_response(204)
            self.send_header("X-Delen", "1" if beeld else "0")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Type", "image/jpeg")
        self.send_header("Content-Length", str(len(beeld["data"])))
        self.send_header("X-Nr", str(beeld["nr"]))
        self.send_header("X-Delen", "1")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(beeld["data"])

    def ontvang_bestand(self, url):
        params = {k: v[0] for k, v in parse_qs(url.query).items()}
        naam = veilige_bestandsnaam(params.get("naam"))
        soort = "spraak" if params.get("soort") == "spraak" else "bestand"
        try:
            duur = max(0, min(3600, int(params.get("duur") or 0)))
            lengte = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            duur = lengte = 0
        if not naam:
            raise Fout(400, "Ongeldige bestandsnaam")
        if lengte <= 0:
            raise Fout(400, "Leeg bestand")
        if lengte > MAX_BESTAND:
            raise Fout(413, "Bestand is te groot, maximaal 1 GB")
        with lock:
            nk = self.ik(params.get("token"))
            aan = self.ontvanger(nk, params.get("aan") or "*")
            if not ruim_bestanden_op(lengte):
                raise Fout(507, "De server heeft nu niet genoeg ruimte voor dit bestand. Probeer een kleiner bestand.")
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
            raise Fout(400, "De server heeft niet genoeg ruimte voor dit bestand" if getattr(e, "errno", None) == 28 else "Upload is afgebroken")
        with lock:
            bestanden[bid] = {"pad": pad, "naam": naam, "grootte": lengte, "van": nk, "aan": aan, "tijd": nu()}
            extra = {"bestand_id": bid, "grootte": lengte}
            if aan.startswith("apparaten:"):
                extra["apparaat"] = apparaat(params.get("apparaat"))
            if soort == "spraak":
                extra["duur"] = duur
            id_ = bewaar_bericht(nk, aan, soort, naam, extra)
            self.stuur_json(200, {"ok": True, "id": id_, "bestand_id": bid})


BESCHERMDE_NAMEN = ("patron", "saad")


def is_beschermde_naam(naam):
    """'Patron' en 'Saad' zijn van ons: nieuwe accounts mogen die niet als los woord in hun naam hebben.
    Niet toegestaan: 'Patron', 'Amir Patron', 'ali-patron', 'mo_saad', 'P a t r o n', 'patr0n'.
    Wel toegestaan: als het in een ander woord zit, zoals 'Saadia' of 'Patronaat'."""
    t = naam.lower().translate(str.maketrans("0134@$5", "oieaass"))
    delen = [d for d in re.split(r"[^a-z0-9]+", t) if d]
    # Losse letters ('p a t r o n') weer aan elkaar plakken
    woorden, letters = [], ""
    for d in delen:
        if len(d) == 1:
            letters += d
        else:
            if letters:
                woorden.append(letters)
                letters = ""
            woorden.append(d)
    if letters:
        woorden.append(letters)
    return any(w in BESCHERMDE_NAMEN for w in woorden)


def addon_versie_van_bestand(pad):
    """Leest 'version = ...' uit manifest.ini in het .nvda-addon-bestand."""
    import zipfile
    try:
        with zipfile.ZipFile(pad) as z:
            tekst = z.read("manifest.ini").decode("utf-8", "replace")
        m = re.search(r"^version\s*=\s*(\S+)", tekst, re.M)
        return m.group(1).strip("\"'") if m else ""
    except Exception:
        return ""


def als_getallen(v):
    try:
        return tuple(int(x) for x in str(v).split("."))
    except ValueError:
        return (0,)


def gewenste_versie():
    if os.path.exists(ADDON_VERSIE_BESTAND):
        with open(ADDON_VERSIE_BESTAND, encoding="utf-8") as f:
            return f.read().strip()
    return ""


def pak_addon_uit():
    """De nieuwste add-on staat als base64-tekst in de repository (addon_bundel.b64)."""
    bundel = os.path.join(MAP, "addon_bundel.b64")
    if os.path.exists(bundel) and not os.path.exists(ADDON_BESTAND):
        try:
            with open(bundel, encoding="ascii") as f:
                data = base64.b64decode("".join(f.read().split()))
            with open(ADDON_BESTAND, "wb") as f:
                f.write(data)
            print("add-on klaargezet voor updates (%d bytes)" % len(data))
        except Exception as e:
            print("add-on uitpakken mislukt:", e)


ADDON_URL = os.environ.get(
    "ADDON_URL", "https://github.com/Waleed22lap/nvda-chat/releases/latest/download/nvdaChat.nvda-addon").strip()


def haal_addon_op():
    """Haalt de add-on op van GitHub (releases), zodat /addon/download hem kan geven.

    We willen precies de versie uit addon_versie.txt. Is die release er nog niet (GitHub is nog
    aan het bouwen), dan blijven we het om de paar minuten proberen. Een ouder bestand
    vervangt nooit een nieuwer bestand.
    """
    if not ADDON_URL:
        return
    basis = ADDON_URL.rsplit("/releases/", 1)[0]
    wacht = 30
    while True:
        doel = gewenste_versie()
        nu_ = addon_versie_van_bestand(ADDON_BESTAND)
        if doel and nu_ and als_getallen(nu_) >= als_getallen(doel):
            print("add-on %s staat klaar" % nu_)
            return
        urls = []
        if doel:
            urls.append("%s/releases/download/v%s/nvdaChat-%s.nvda-addon" % (basis, doel, doel))
        urls.append(ADDON_URL)
        for url in urls:
            try:
                with urllib.request.urlopen(url, timeout=60) as r:
                    data = r.read()
            except Exception as e:
                print("add-on ophalen mislukt (%s): %s" % (url, e))
                continue
            if data[:2] != b"PK":
                continue
            tijdelijk = ADDON_BESTAND + ".nieuw"
            with open(tijdelijk, "wb") as f:
                f.write(data)
            nieuw = addon_versie_van_bestand(tijdelijk)
            if nieuw and als_getallen(nieuw) >= als_getallen(nu_ or "0"):
                os.replace(tijdelijk, ADDON_BESTAND)
                print("add-on %s opgehaald van GitHub" % nieuw)
            else:
                os.remove(tijdelijk)
            if not doel or als_getallen(nieuw) >= als_getallen(doel):
                return
        time.sleep(wacht)
        wacht = min(wacht * 2, 600)


def main():
    global db
    pak_addon_uit()
    threading.Thread(target=haal_addon_op, daemon=True).start()
    db = Database()
    laad_alles()
    threading.Thread(target=controleer_offline, daemon=True).start()
    poort = int(os.environ.get("PORT", "8000"))
    server = ThreadingHTTPServer(("0.0.0.0", poort), Handler)
    server.daemon_threads = True
    print("Patron Chat server versie %s draait op poort %d (database: %s)" % (VERSIE, poort, "postgres" if db.pg else "sqlite"))
    server.serve_forever()


if __name__ == "__main__":
    main()
