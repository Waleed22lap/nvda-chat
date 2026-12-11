# Patron Chat - bellen met een groep (tot 8 mensen tegelijk).

import json
import threading
import time

import gui
import ui
import wx
from gui import guiHelper
from logHandler import log

from .gesprek import BEL_TIMEOUT, GesprekVenster
from .geluid import effect
from .verbinding import ServerFout

try:
	from .vertaling import _
except ImportError:  # buiten NVDA (testen)
	def _(tekst):
		return tekst


class GroepsgesprekVenster(GesprekVenster):
	"""Een groepsgesprek. richting 'uit': jij begint of doet mee. richting 'in': de groep belt jou."""

	def __init__(self, plugin, groep_id, groep_naam, richting, van=""):
		wx.Dialog.__init__(
			self, None, title=_("Groepsgesprek %s") % groep_naam,
			style=wx.DEFAULT_DIALOG_STYLE | wx.DIALOG_NO_PARENT | wx.MINIMIZE_BOX,
		)
		self.plugin = plugin
		self.verbinding = plugin.verbinding
		self.groep_id = groep_id
		self.ander = groep_naam  # voor de gedeelde meldingen
		self.van = van
		self.richting = richting
		self.gesprek_id = None
		self.status = "gaat over" if richting == "in" else "verbinden"
		self.ander_gedempt = False
		self.echo_soort = ""
		self.gedempt = False
		self.begin_gesprek = 0.0
		self.begin_bellen = time.time()
		self.ws = None
		self.mic = None
		self.speaker = None
		self.laatste_ping = 0.0
		self.klaar = False
		self.onderdrukker = None
		self._spraak_hooks = False
		self.mic_rate = 0
		self.versterker = None
		self.deler = None
		self.ander_deelt = False
		import config
		self.hoog = config.conf["nvdaChat"]["belkwaliteit"] == "hoog"
		self.deelnemers = []  # namen
		self.nummers = {}  # nummer -> naam
		self.gedempt_door = set()
		self.delen_door = set()

		self.scherm_deler = None
		self.scherm_kijker = None
		from . import weergave as wg
		self.wg = wg
		self.SetBackgroundColour(wx.Colour(24, 24, 28))
		self.SetForegroundColour(wx.WHITE)
		hoofd = wx.BoxSizer(wx.VERTICAL)

		def label(tekst):
			lb = wx.StaticText(self, label=tekst)
			lb.SetMinSize((0, 0))
			lb.SetMaxSize((0, 0))
			return lb

		lb1 = label(_("Status"))
		self.statusveld = wx.TextCtrl(self, style=wx.TE_READONLY | wx.TE_MULTILINE | wx.BORDER_NONE, size=(440, 64))
		lb2 = label(_("De&elnemers"))
		self.lijst = wx.ListBox(self, choices=[])
		self.lijst.SetMinSize((440, 120))
		for w in (self.statusveld, self.lijst):
			w.SetBackgroundColour(wx.Colour(24, 24, 28))
			w.SetForegroundColour(wx.WHITE)
			w.SetFont(wg.lettertype(11))
		GROEN, ROOD, BLAUW, GRIJS = wx.Colour(37, 190, 90), wx.Colour(220, 40, 50), wx.Colour(40, 100, 240), wx.Colour(70, 70, 78)

		def knop(tekst, functie, kleur, symbool, grootte=56):
			return wg.ronde_knop(self, tekst, functie, kleur, symbool, grootte)

		self.knop_opnemen = knop(_("&Meedoen"), self.bij_opnemen, GROEN, wg.sym_bellen, 64)
		self.knop_weigeren = knop(_("&Weigeren"), lambda e: self.ophangen(), ROOD, wg.sym_ophangen, 64)
		self.knop_dempen = knop(_("Microfoon &dempen"), self.bij_dempen, GRIJS, wg.sym_microfoon)
		self.knop_delen = knop(_("&Geluid van je computer delen"), self.bij_delen, GRIJS, wg.sym_luidspreker)
		self.knop_toevoegen = knop(_("&Persoon toevoegen aan het gesprek..."), lambda e: self.bij_toevoegen(), BLAUW, wg.sym_persoon_plus)
		self.knop_mic = knop(_("Microfoon &kiezen..."), self.bij_mic_kiezen, GRIJS, wg.sym_tandwiel, 44)
		self._mics = []
		self._apparaat_sleutel = None
		self._wisselen = False
		self.knop_ophangen = knop(_("&Verlaten"), lambda e: self.ophangen(), ROOD, wg.sym_ophangen, 64)
		rij = wx.BoxSizer(wx.HORIZONTAL)
		for k in (self.knop_opnemen, self.knop_weigeren, self.knop_dempen, self.knop_delen, self.knop_toevoegen,
		          self.knop_mic, self.knop_ophangen):
			rij.Add(k, 0, wx.ALL | wx.ALIGN_CENTER_VERTICAL, 8)
		hoofd.Add(lb1)
		hoofd.Add(self.statusveld, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 14)
		hoofd.Add(lb2)
		hoofd.Add(self.lijst, 0, wx.EXPAND | wx.ALL, 14)
		hoofd.Add(rij, 0, wx.ALIGN_CENTER_HORIZONTAL | wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
		self.SetSizer(hoofd)
		self.Bind(wx.EVT_CLOSE, lambda e: self.ophangen())
		self.SetEscapeId(wx.ID_NONE)
		self.Bind(wx.EVT_CHAR_HOOK, self.bij_toets)
		self.timer = wx.Timer(self)
		self.Bind(wx.EVT_TIMER, self.bij_timer, self.timer)
		self.tik = 0
		self.toon_status()
		self.timer.Start(1000)

	# ---- weergave ----
	def toon_status(self):
		if self.status == "gaat over":
			tekst = _("%(van)s belt met de groep %(groep)s. Kies Meedoen of Weigeren.") % {"van": self.van, "groep": self.ander}
		elif self.status == "verbinden":
			tekst = _("Verbinden met het groepsgesprek %s...") % self.ander
		elif self.status == "actief":
			duur = int(time.time() - self.begin_gesprek)
			tekst = _("Groepsgesprek %(groep)s, %(aantal)d mensen, %(min)d:%(sec)02d.") % {
				"groep": self.ander, "aantal": len(self.deelnemers), "min": duur // 60, "sec": duur % 60}
			if self.gedempt:
				tekst += " " + _("Je microfoon is gedempt.")
			if getattr(self, "_mic_naam", ""):
				tekst += " " + _("Microfoon: %s") % self._mic_naam
			if self.deler:
				tekst += " " + _("Je deelt het geluid van je computer.")
			if self.echo_soort:
				tekst += " " + self.echo_soort
		else:
			tekst = _("Gesprek beëindigd.")
		self.statusveld.SetValue(tekst)
		eigen = self.verbinding.naam if self.verbinding else ""
		regels = []
		for naam in self.deelnemers:
			r = _("%s (jij)") % naam if naam.lower() == eigen.lower() else naam
			if naam in self.gedempt_door:
				r += ", " + _("gedempt")
			if naam in self.delen_door:
				r += ", " + _("deelt geluid")
			regels.append(r)
		if self.lijst.GetItems() != regels:
			sel = self.lijst.GetSelection()
			self.lijst.Set(regels)
			if regels:
				self.lijst.SetSelection(min(max(sel, 0), len(regels) - 1))
		inkomend = self.status == "gaat over"
		self.knop_opnemen.Show(inkomend)
		self.knop_weigeren.Show(inkomend)
		self.knop_dempen.Show(self.status == "actief")
		self.knop_delen.Show(self.status == "actief")
		self.knop_mic.Show(self.status == "actief" and len(self._mics) > 1)
		self.knop_toevoegen.Show(self.status == "actief")
		wg = self.wg
		self._zet_knop(self.knop_delen, _("Stoppen met &geluid delen") if self.deler else _("&Geluid van je computer delen"),
		               wx.Colour(130, 80, 220) if self.deler else wx.Colour(70, 70, 78))
		self._zet_knop(self.knop_dempen, _("Microfoon &aanzetten") if self.gedempt else _("Microfoon &dempen"),
		               wx.Colour(220, 40, 50) if self.gedempt else wx.Colour(70, 70, 78),
		               wg.sym_mic_uit if self.gedempt else wg.sym_microfoon)
		self.knop_ophangen.Show(self.status in ("verbinden", "actief"))
		self.Layout()
		self.GetSizer().Fit(self)

	def toon(self, melden=False):
		if self.klaar:
			return
		if self.IsIconized():
			self.Iconize(False)
		if not self.IsShown():
			self.CentreOnScreen()
		gui.mainFrame.prePopup()
		self.Show()
		self.Raise()
		gui.mainFrame.postPopup()
		(self.knop_opnemen if self.status == "gaat over" else self.knop_ophangen).SetFocus()
		if melden:
			ui.message(_("Je bent in het groepsgesprek %s. Druk op Escape of kies Verlaten om weg te gaan.") % self.ander)

	def bij_timer(self, event):
		self.tik += 1
		if self.status == "gaat over":
			if self.tik % 4 == 1:
				effect("beltoon")
			if time.time() - self.begin_bellen > BEL_TIMEOUT:
				self.eindig(_("Gemist groepsgesprek in %s") % self.ander, stil=True)
		elif self.status == "actief":
			if self.tik % 3 == 0:
				self._let_op_apparaten()
			if self.tik % 10 == 0:
				self.toon_status()

	# ---- acties ----
	def start(self):
		"""Begin het groepsgesprek, of doe mee als het al bezig is."""
		self.status = "verbinden"
		self.toon_status()

		def werk():
			try:
				self.verbinding.groepsgesprek_starten(self.groep_id)
				self._start_geluid()
			except ServerFout as e:
				wx.CallAfter(self.eindig, _("Het groepsgesprek lukt niet: %s") % e.melding)
			except Exception:
				log.debugWarning("Patron Chat: groepsgesprek mislukt", exc_info=True)
				wx.CallAfter(self.eindig, _("Het groepsgesprek lukt niet: geen verbinding met de server"))

		threading.Thread(target=werk, daemon=True).start()

	def bij_opnemen(self, event):
		if self.status != "gaat over":
			return
		self.start()
		self.knop_ophangen.SetFocus()

	def _ws_url(self):
		return self.verbinding.groeps_audio_url(self.groep_id)

	def _nieuwe_luidspreker(self):
		from . import audio
		return audio.GroepsLuidspreker()

	def _geluid_gestart(self):
		if self.klaar:
			self._stop_geluid()
			return
		self.status = "actief"
		self.begin_gesprek = time.time()
		effect("verbonden")
		self._let_op_apparaten()
		andere = [n for n in self.deelnemers if self.verbinding and n.lower() != self.verbinding.naam.lower()]
		if andere:
			ui.message(_("Je doet mee aan het groepsgesprek met %s. Je kunt nu praten.") % ", ".join(andere))
		else:
			ui.message(_("Groepsgesprek gestart. De groep krijgt een oproep. Wacht tot er iemand meedoet."))
		self.toon_status()
		self.knop_ophangen.SetFocus()

	def _ontvang(self, data):
		sp = self.speaker
		if not sp or not data or len(data) < 3 or data[0] != 3:
			return
		from . import audio
		from .klank import herbemonster
		nummer, soort, rest = data[1], data[2], data[3:]
		if soort == 2 and len(rest) % 2 == 0:
			pcm = rest
		elif soort == 1:
			pcm = herbemonster(audio.uitpakken(rest), audio.ZUINIG_RATE, audio.RATE)
		else:
			return
		if self.deler and self.nummers.get(nummer) not in self.delen_door:
			self._let_op_stem_ander(pcm)
		sp.speel(pcm, nummer)

	def _signaal(self, tekst):
		try:
			d = json.loads(tekst)
		except ValueError:
			return
		if "deelnemers" in d:
			self._nieuwe_deelnemers(d["deelnemers"])
			return
		van, signaal = d.get("van", ""), d.get("signaal", "")
		if signaal == "gedempt":
			self.gedempt_door.add(van)
		elif signaal == "microfoon_aan":
			self.gedempt_door.discard(van)
		elif signaal == "delen_aan" and van not in self.delen_door:
			self.delen_door.add(van)
			ui.message(_("%s deelt nu het geluid van de computer. Je hoort mee.") % van)
		elif signaal == "delen_uit":
			self.delen_door.discard(van)
		self.toon_status()

	def _nieuwe_deelnemers(self, lijst):
		eigen = (self.verbinding.naam if self.verbinding else "").lower()
		oud = set(self.deelnemers)
		nieuw = [d["naam"] for d in lijst]
		weg = [n for n in oud if n not in nieuw]
		erbij = [n for n in nieuw if n not in oud and n.lower() != eigen]
		nummers = {d["nummer"]: d["naam"] for d in lijst}
		if self.speaker:
			for nr in set(self.nummers) - set(nummers):
				self.speaker.vergeet(nr)
		self.nummers = nummers
		self.deelnemers = nieuw
		self.gedempt_door &= set(nieuw)
		self.delen_door &= set(nieuw)
		if oud and self.status == "actief":
			for n in erbij:
				effect("verbonden")
				ui.message(_("%s doet mee") % n)
			for n in weg:
				ui.message(_("%s heeft het gesprek verlaten") % n)
		self.toon_status()

	def groep_gewijzigd(self, deelnemers):
		"""Melding van de server: wie er in het gesprek zit (lege lijst = afgelopen)."""
		if self.status == "gaat over" and not deelnemers:
			self.eindig(_("Gemist groepsgesprek in %s") % self.ander, stil=True)

	def _ws_gesloten(self):
		if not self.klaar and self.status in ("verbinden", "actief"):
			self.eindig(_("De verbinding met het groepsgesprek is verbroken"))

	def gebeurtenis(self, wat):
		pass

	def ophangen(self, melding=None):
		if self.klaar:
			return
		if melding is None:
			melding = _("Groepsgesprek geweigerd") if self.status == "gaat over" else _("Je hebt het groepsgesprek verlaten")
		self.eindig(melding)

	def eindig(self, melding, soort=None, stil=False):
		if self.klaar:
			return
		was_actief = self.status == "actief"
		duur = int(time.time() - self.begin_gesprek) if was_actief else 0
		self.klaar = True
		self.status = "klaar"
		self.timer.Stop()
		self._koppel_spraak(False)
		self.onderdrukker = None
		threading.Thread(target=self._stop_geluid, daemon=True).start()
		if not stil:
			effect("opgehangen")
		if was_actief:
			melding += ". " + _("Het gesprek duurde %(min)d:%(sec)02d.") % {"min": duur // 60, "sec": duur % 60}
		ui.message(melding)
		self.plugin.groepsgesprek_klaar(self)
		self.Destroy()
