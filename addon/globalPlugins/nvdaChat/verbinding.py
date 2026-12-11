"""Patron Chat - verbinding met de server (versie 2).

Gebruikt geen NVDA-onderdelen, zodat het ook los getest kan worden.
Alle netwerkverkeer loopt in achtergrondthreads.
"""

import json
import os
import threading
import urllib.error
import urllib.request
from urllib.parse import quote


try:
	from .vertaling import _
except ImportError:  # buiten NVDA (testen)
	def _(tekst):
		return tekst

MAX_BESTAND = 1024 * 1024 * 1024  # 1 GB
GEVAARLIJK = {
	".exe", ".bat", ".cmd", ".com", ".scr", ".msi", ".msp", ".vbs", ".vbe", ".js",
	".jse", ".ps1", ".psm1", ".lnk", ".reg", ".hta", ".jar", ".pif", ".cpl", ".wsf",
	".wsh", ".dll", ".sys", ".inf", ".application", ".appx", ".msix", ".url",
}


def is_gevaarlijk(naam):
	"""Programma's en scripts: die mogen verstuurd worden, maar we waarschuwen bij het opslaan."""
	return os.path.splitext(naam.lower())[1] in GEVAARLIJK


def grootte_tekst(n):
	if n < 1024:
		return "%d bytes" % n
	if n < 1024 * 1024:
		return "%d kB" % round(n / 1024)
	if n < 1024 * 1024 * 1024:
		return ("%.1f MB" % (n / 1024 / 1024)).replace(".", ",")
	return ("%.2f GB" % (n / 1024 / 1024 / 1024)).replace(".", ",")


def server_adres(server):
	server = (server or "").strip().rstrip("/")
	if server and "://" not in server:
		server = "https://" + server
	return server


class ServerFout(Exception):
	def __init__(self, status, melding):
		super().__init__(melding)
		self.status = status
		self.melding = melding


class _VoortgangLezer:
	def __init__(self, f, totaal, bij_voortgang):
		self.f = f
		self.totaal = totaal
		self.gelezen = 0
		self.bij_voortgang = bij_voortgang
		self.volgende = 10

	def read(self, n=-1):
		stuk = self.f.read(256 * 1024 if n is None or n < 0 else max(n, 64 * 1024))
		self.gelezen += len(stuk)
		if self.bij_voortgang and self.totaal:
			procent = self.gelezen * 100 // self.totaal
			if self.volgende <= procent < 100:
				self.volgende = (procent // 10 + 1) * 10
				self.bij_voortgang(procent)
		return stuk


def vertaal_server(sjabloon, args, standaard=""):
	"""Vertaalt een melding van de server (die altijd in het Nederlands is)."""
	if not sjabloon:
		return standaard
	try:
		return _(sjabloon) % tuple(args or ())
	except (TypeError, ValueError):
		return standaard or sjabloon


def _open(req, wachttijd):
	req.add_header("User-Agent", "NVDAChat/2")
	try:
		return urllib.request.urlopen(req, timeout=wachttijd)
	except urllib.error.HTTPError as e:
		if e.code >= 500:
			# Server is even weg (bijvoorbeeld tijdens een update): geen "serverfout" melden.
			raise ServerFout(e.code, _("De server is even niet bereikbaar. Probeer het zo opnieuw."))
		try:
			d = json.loads(e.read().decode("utf-8"))
			melding = vertaal_server(d.get("sjabloon"), d.get("args"), d.get("fout", str(e)))
		except Exception:
			melding = _("Serverfout %d") % e.code
		raise ServerFout(e.code, melding)


def json_verzoek(server, pad, data=None, wachttijd=20):
	url = server_adres(server) + pad
	if data is None:
		req = urllib.request.Request(url, method="GET")
	else:
		req = urllib.request.Request(
			url, data=json.dumps(data).encode("utf-8"), method="POST",
			headers={"Content-Type": "application/json"},
		)
	with _open(req, wachttijd) as antwoord:
		return json.loads(antwoord.read().decode("utf-8"))


def account(server, actie, naam, wachtwoord, email=""):
	"""actie: 'inloggen' of 'registreren'. Geeft het antwoord van de server (met token)."""
	# Eerste keer kan een gratis server een minuut nodig hebben om wakker te worden.
	data = {"naam": naam, "wachtwoord": wachtwoord}
	if email:
		data["email"] = email
	return json_verzoek(server, "/" + actie, data, wachttijd=90)


def herstel_aanvragen(server, wie):
	"""Wachtwoord vergeten: laat de server een code mailen. wie = naam of e-mailadres."""
	return json_verzoek(server, "/herstel/aanvragen", {"wie": wie}, wachttijd=90)


def herstel_bevestigen(server, wie, code, nieuw):
	"""Zet een nieuw wachtwoord met de code uit de mail. Geeft een token terug (je bent dan ingelogd)."""
	return json_verzoek(server, "/herstel/bevestigen", {"wie": wie, "code": code, "nieuw": nieuw}, wachttijd=60)


class Verbinding:
	"""Houdt de verbinding bij en haalt steeds nieuwe berichten en meldingen op.

	Terugroepfuncties (vanuit een achtergrondthread):
	  bij_berichten(lijst, achterstand)  nieuwe berichten; achterstand=True bij de eerste lading
	  bij_gebeurtenis(dict)              typen, gelezen, online, oproep, gesprek, ...
	  bij_status(tekst)                  verbonden / verbinding kwijt
	  bij_uitgelogd()                    token is niet meer geldig
	  bij_cursor(laatste_id)             om de positie te bewaren
	"""

	def __init__(self, server, token, naam, sinds, bij_berichten, bij_gebeurtenis,
	             bij_status, bij_uitgelogd, bij_cursor, bij_overzicht=None):
		self.server = server_adres(server)
		self.token = token
		self.naam = naam
		self.sinds = sinds or 0
		self.ev = 0
		self.bij_berichten = bij_berichten
		self.bij_gebeurtenis = bij_gebeurtenis
		self.bij_status = bij_status
		self.bij_uitgelogd = bij_uitgelogd
		self.bij_cursor = bij_cursor
		self.bij_overzicht = bij_overzicht
		self.verbonden = False
		self.zichtbaar = False  # True als het chatvenster open is: alleen dan sta je online
		self.niet_storen = False  # True als "niet storen" aan staat
		self._stop = threading.Event()
		self._thread = None

	# ---- HTTP ----
	def _verzoek(self, pad, data=None, wachttijd=20):
		if data is not None:
			data = dict(data, token=self.token)
		return json_verzoek(self.server, pad, data, wachttijd)

	def _get(self, pad, wachttijd=20):
		sep = "&" if "?" in pad else "?"
		return json_verzoek(self.server, pad + sep + "token=" + quote(self.token), None, wachttijd)

	# ---- acties ----
	def versturen(self, tekst, aan, antwoord_op=None):
		data = {"tekst": tekst, "aan": aan}
		if antwoord_op:
			data["antwoord_op"] = antwoord_op
		return self._verzoek("/versturen", data)

	def bewerken(self, bid, tekst):
		return self._verzoek("/bewerken", {"id": bid, "tekst": tekst})

	def verwijderen(self, bid):
		return self._verzoek("/verwijderen", {"id": bid})

	def groepsgesprek_starten(self, groep):
		return self._verzoek("/groepsgesprek", {"groep": groep}, wachttijd=30)

	def groeps_audio_url(self, groep):
		return "%s/groepsaudio?token=%s&groep=%s" % (self.server, quote(self.token or ""), quote(groep))

	def overzicht(self):
		return self._verzoek("/mij", {})

	def profiel(self, wie="", foto=True):
		return self._get("/profiel?wie=%s%s" % (quote(wie), "" if foto else "&foto=0"))

	def profielen(self, wie):
		return self._get("/profielen?wie=" + quote(",".join(wie))).get("profielen", {})

	def zet_profiel(self, **data):
		return self._verzoek("/profiel", data)

	def zoek(self, q):
		return self._get("/zoek?q=" + quote(q)).get("gebruikers", [])

	def contact(self, naam, actie):
		return self._verzoek("/contact", {"naam": naam, "actie": actie})

	def blokkeer(self, naam, blokkeren=True):
		return self._verzoek("/blokkeer", {"naam": naam, "blokkeren": blokkeren})

	def groep(self, actie, **data):
		return self._verzoek("/groep/" + actie, data)

	def aanwezig(self, zichtbaar):
		self.zichtbaar = bool(zichtbaar)
		return self._verzoek("/aanwezig", {"zichtbaar": self.zichtbaar, "niet_storen": self.niet_storen}, wachttijd=10)

	def typen(self, aan):
		return self._verzoek("/typen", {"aan": aan}, wachttijd=5)

	def gelezen(self, partner, tot_id):
		return self._verzoek("/gelezen", {"partner": partner, "tot_id": tot_id}, wachttijd=5)

	def wachtwoord(self, oud, nieuw):
		return self._verzoek("/wachtwoord", {"oud": oud, "nieuw": nieuw})

	def zet_email(self, wachtwoord, email):
		return self._verzoek("/email", {"wachtwoord": wachtwoord, "email": email})

	def uitloggen(self):
		try:
			self._verzoek("/uitloggen", {}, wachttijd=5)
		except Exception:
			pass

	# ---- gesprekken ----
	def bellen(self, aan):
		return self._verzoek("/bellen", {"aan": aan})["gesprek_id"]

	def overgaan(self, gesprek_id):
		"""Meldt dat het overgaat. Geeft de stand van het gesprek terug ('gaat over', 'actief' of 'klaar')."""
		res = self._verzoek("/overgaan", {"gesprek_id": gesprek_id}, wachttijd=10)
		return res.get("status", "gaat over") if isinstance(res, dict) else "gaat over"

	def opnemen(self, gesprek_id):
		self._verzoek("/opnemen", {"gesprek_id": gesprek_id})

	def ophangen(self, gesprek_id, reden=None):
		data = {"gesprek_id": gesprek_id}
		if reden:
			data["reden"] = reden
		self._verzoek("/ophangen", data, wachttijd=5)

	def audio_url(self, gesprek_id):
		return "%s/audio?token=%s&gesprek=%s" % (self.server, quote(self.token or ""), quote(gesprek_id))

	def gesprek_toevoegen(self, naam, gesprek_id=None, groep=None):
		data = {"naam": naam}
		if groep:
			data["groep"] = groep
		else:
			data["gesprek_id"] = gesprek_id
		return self._verzoek("/gesprek_toevoegen", data)

	# ---- scherm delen ----
	def scherm_sturen(self, gesprek_id, jpg):
		"""Stuur een beeld van je scherm (jpg). Leeg = stoppen met delen."""
		url = "%s/scherm?token=%s&gesprek=%s" % (self.server, quote(self.token or ""), quote(gesprek_id))
		req = urllib.request.Request(url, data=jpg or b"", method="POST",
		                             headers={"Content-Type": "application/octet-stream", "Content-Length": str(len(jpg or b""))})
		with _open(req, 15) as antwoord:
			return json.loads(antwoord.read().decode("utf-8"))

	def scherm_halen(self, gesprek_id, na=0):
		"""Nieuwste beeld van de ander. Geeft (deelt_de_ander, nummer, jpg of None)."""
		url = "%s/scherm?token=%s&gesprek=%s&na=%d" % (self.server, quote(self.token or ""), quote(gesprek_id), na)
		with _open(urllib.request.Request(url, method="GET"), 15) as antwoord:
			deelt = antwoord.headers.get("X-Delen") == "1"
			if antwoord.status == 204:
				return deelt, na, None
			return deelt, int(antwoord.headers.get("X-Nr") or 0), antwoord.read()

	# ---- bestanden ----
	def bestand_versturen(self, pad, aan="*", bij_voortgang=None, extra=None):
		naam = os.path.basename(pad)
		grootte = os.path.getsize(pad)
		if grootte == 0:
			raise ServerFout(400, _("Het bestand is leeg"))
		if grootte > MAX_BESTAND:
			raise ServerFout(413, _("Bestand is te groot, maximaal 1 GB"))
		url = "%s/bestand?token=%s&aan=%s&naam=%s" % (self.server, quote(self.token), quote(aan), quote(naam))
		for sleutel, waarde in (extra or {}).items():
			url += "&%s=%s" % (quote(sleutel), quote(str(waarde)))
		with open(pad, "rb") as f:
			req = urllib.request.Request(
				url, data=_VoortgangLezer(f, grootte, bij_voortgang), method="POST",
				headers={"Content-Type": "application/octet-stream", "Content-Length": str(grootte)},
			)
			with _open(req, 120) as antwoord:
				return json.loads(antwoord.read().decode("utf-8"))

	def bestand_downloaden(self, bestand_id, doelpad, bij_voortgang=None):
		url = "%s/bestand/%s?token=%s" % (self.server, quote(bestand_id), quote(self.token))
		tijdelijk = doelpad + ".deel"
		try:
			with _open(urllib.request.Request(url, method="GET"), 120) as antwoord:
				totaal = int(antwoord.headers.get("Content-Length") or 0)
				ontvangen = 0
				volgende = 10
				with open(tijdelijk, "wb") as doel:
					while True:
						stuk = antwoord.read(256 * 1024)
						if not stuk:
							break
						doel.write(stuk)
						ontvangen += len(stuk)
						if bij_voortgang and totaal:
							procent = ontvangen * 100 // totaal
							if volgende <= procent < 100:
								volgende = (procent // 10 + 1) * 10
								bij_voortgang(procent)
				if totaal and ontvangen != totaal:
					raise OSError("download onvolledig")
			os.replace(tijdelijk, doelpad)
		finally:
			if os.path.exists(tijdelijk):
				try:
					os.remove(tijdelijk)
				except OSError:
					pass

	# ---- achtergrondthread ----
	def start(self):
		self._thread = threading.Thread(target=self._lus, name="NVDAChat", daemon=True)
		self._thread.start()

	def stop(self):
		self._stop.set()

	def _start_sessie(self):
		ov = self._verzoek("/mij", {}, wachttijd=90)
		self.naam = ov.get("naam", self.naam)
		self.ev = ov.get("laatste_ev", 0)
		server_laatste = ov.get("laatste_id", 0)
		if not self.sinds:
			# Nieuw op deze computer: begin waar de server weet dat je gebleven was,
			# zodat je berichten die je kreeg terwijl je offline was toch ontvangt.
			mijn = ov.get("mijn_cursor")
			self.sinds = min(server_laatste if mijn is None else mijn, server_laatste)
			self.bij_cursor(self.sinds)
		elif server_laatste < self.sinds:
			# De server is leeggemaakt: opnieuw beginnen.
			self.sinds = 0
			self.bij_cursor(0)
		if self.bij_overzicht:
			self.bij_overzicht(ov)
		return ov

	def _lus(self):
		wacht = 2
		achterstand = True
		eerste_keer = True
		while not self._stop.is_set():
			try:
				if not self.verbonden:
					self._start_sessie()
					self.verbonden = True
					if eerste_keer:
						pass  # niet meer hardop melden bij het starten
						eerste_keer = False
					wacht = 2
				antwoord = self._get(
					"/poll?sinds=%d&ev=%d&zichtbaar=%d&ns=%d" % (
						self.sinds, self.ev, 1 if self.zichtbaar else 0, 1 if self.niet_storen else 0), wachttijd=40
				)
				if self._stop.is_set():
					break
				berichten = antwoord.get("berichten", [])
				laatste = antwoord.get("laatste_id", self.sinds)
				if berichten:
					self.bij_berichten(berichten, achterstand)
				achterstand = False
				if laatste != self.sinds:
					self.sinds = laatste
					self.bij_cursor(laatste)
				for e in antwoord.get("gebeurtenissen", []):
					self.ev = max(self.ev, e.get("ev", 0))
					self.bij_gebeurtenis(e)
				if antwoord.get("laatste_ev", self.ev) < self.ev:
					self.ev = antwoord.get("laatste_ev", 0)  # server opnieuw opgestart
			except ServerFout as e:
				if e.status == 401:
					self.verbonden = False
					self.bij_uitgelogd()
					return
				# Stil opnieuw proberen: geen meldingen als de server even weg is.
				self.verbonden = False
				self._stop.wait(wacht)
				wacht = min(wacht * 2, 60)
			except Exception:
				if self._stop.is_set():
					break
				# Stil opnieuw proberen: geen meldingen als de server of het internet even weg is.
				self.verbonden = False
				self._stop.wait(wacht)
				wacht = min(wacht * 2, 60)
