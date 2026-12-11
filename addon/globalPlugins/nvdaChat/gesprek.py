# Patron Chat - spraakgesprekken: het gespreksvenster en de logica van één gesprek.

import threading
import time

import config
import gui
import tones
import ui
import wx
from gui import guiHelper
from logHandler import log

from .geluid import effect
from .verbinding import ServerFout


try:
	from .vertaling import _
except ImportError:  # buiten NVDA (testen)
	def _(tekst):
		return tekst

BEL_TIMEOUT = 30  # seconden: na zoveel tijd zonder opnemen stopt het bellen (bij beller én ontvanger)


class GesprekVenster(wx.Dialog):
	"""Eén gesprek. richting: 'uit' (jij belt) of 'in' (je wordt gebeld)."""

	def __init__(self, plugin, ander, richting, gesprek_id=None):
		# Een los venster (met eigen knop in de taakbalk en in Alt+Tab), dat open blijft zolang het gesprek duurt,
		# ook als je naar het chatvenster of een ander programma gaat.
		super().__init__(
			None, title=_("Gesprek met %s") % ander,
			style=wx.DEFAULT_DIALOG_STYLE | wx.DIALOG_NO_PARENT | wx.MINIMIZE_BOX,
		)
		self.plugin = plugin
		self.verbinding = plugin.verbinding
		self.ander = ander
		self.richting = richting
		self.gesprek_id = gesprek_id
		self.status = "bellen" if richting == "uit" else "gaat over"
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
		self.hoog = config.conf["nvdaChat"]["belkwaliteit"] == "hoog"

		self.scherm_deler = None
		self.scherm_kijker = None
		from . import weergave as wg
		self.wg = wg
		self.SetBackgroundColour(wx.Colour(24, 24, 28))
		self.SetForegroundColour(wx.WHITE)
		hoofd = wx.BoxSizer(wx.VERTICAL)
		lb = wx.StaticText(self, label=_("Status"))
		lb.SetMinSize((0, 0))
		lb.SetMaxSize((0, 0))
		self.statusveld = wx.TextCtrl(self, style=wx.TE_READONLY | wx.TE_MULTILINE | wx.BORDER_NONE, size=(420, 64))
		self.statusveld.SetBackgroundColour(wx.Colour(24, 24, 28))
		self.statusveld.SetForegroundColour(wx.WHITE)
		self.statusveld.SetFont(wg.lettertype(11))
		GROEN, ROOD, BLAUW, GRIJS = wx.Colour(37, 190, 90), wx.Colour(220, 40, 50), wx.Colour(40, 100, 240), wx.Colour(70, 70, 78)

		def knop(label, functie, kleur, symbool, grootte=56):
			# Rond pictogram; NVDA leest de naam voor
			return wg.ronde_knop(self, label, functie, kleur, symbool, grootte)

		self.knop_opnemen = knop(_("&Opnemen"), self.bij_opnemen, GROEN, wg.sym_bellen, 64)
		self.knop_weigeren = knop(_("&Weigeren"), lambda e: self.ophangen(), ROOD, wg.sym_ophangen, 64)
		self.knop_dempen = knop(_("Microfoon &dempen"), self.bij_dempen, GRIJS, wg.sym_microfoon)
		self.knop_delen = knop(_("&Geluid van je computer delen"), self.bij_delen, GRIJS, wg.sym_luidspreker)
		self.knop_scherm = knop(_("&Scherm delen"), self.bij_scherm, BLAUW, wg.sym_scherm)
		self.knop_toevoegen = knop(_("&Persoon toevoegen aan het gesprek..."), lambda e: self.bij_toevoegen(), BLAUW, wg.sym_persoon_plus)
		self.knop_mic = knop(_("Microfoon &kiezen..."), self.bij_mic_kiezen, GRIJS, wg.sym_tandwiel, 44)
		self._mics = []
		self._apparaat_sleutel = None
		self._wisselen = False
		self.knop_ophangen = knop(_("Op&hangen"), lambda e: self.ophangen(), ROOD, wg.sym_ophangen, 64)
		rij = wx.BoxSizer(wx.HORIZONTAL)
		for k in (self.knop_opnemen, self.knop_weigeren, self.knop_dempen, self.knop_delen, self.knop_scherm,
		          self.knop_toevoegen, self.knop_mic, self.knop_ophangen):
			rij.Add(k, 0, wx.ALL | wx.ALIGN_CENTER_VERTICAL, 8)
		hoofd.Add(lb)
		hoofd.Add(self.statusveld, 0, wx.EXPAND | wx.ALL, 14)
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
		if self.status == "bellen":
			tekst = _("Bellen naar %s...") % self.ander
		elif self.status == "belt":
			tekst = _("%s: gaat over...") % self.ander
		elif self.status == "gaat over":
			tekst = _("%s belt je. Kies Opnemen of Weigeren.") % self.ander
		elif self.status == "verbinden":
			tekst = _("Verbinden met %s...") % self.ander
		elif self.status == "actief":
			duur = int(time.time() - self.begin_gesprek)
			tekst = _("In gesprek met %(naam)s, %(min)d:%(sec)02d.") % {"naam": self.ander, "min": duur // 60, "sec": duur % 60}
			if self.gedempt:
				tekst += " " + _("Je microfoon is gedempt.")
			if getattr(self, "_mic_naam", ""):
				tekst += " " + _("Microfoon: %s") % self._mic_naam
			if self.ander_gedempt:
				tekst += " " + _("%s heeft de microfoon gedempt.") % self.ander
			if self.deler:
				tekst += " " + _("Je deelt het geluid van je computer.")
			if self.ander_deelt:
				tekst += " " + _("%s deelt het geluid van de computer.") % self.ander
			if self.scherm_deler:
				tekst += " " + _("Je deelt je scherm.")
			if self.scherm_kijker:
				tekst += " " + _("%s deelt het scherm.") % self.ander
			if self.echo_soort:
				tekst += " " + self.echo_soort
		else:
			tekst = _("Gesprek beëindigd.")
		self.statusveld.SetValue(tekst)
		inkomend = self.status == "gaat over"
		self.knop_opnemen.Show(inkomend)
		self.knop_weigeren.Show(inkomend)
		self.knop_dempen.Show(self.status == "actief")
		self.knop_delen.Show(self.status == "actief")
		self.knop_mic.Show(self.status == "actief" and len(self._mics) > 1)
		self.knop_scherm.Show(self.status == "actief")
		self.knop_toevoegen.Show(self.status == "actief")
		wg = self.wg
		self._zet_knop(self.knop_delen, _("Stoppen met &geluid delen") if self.deler else _("&Geluid van je computer delen"),
		               wx.Colour(130, 80, 220) if self.deler else wx.Colour(70, 70, 78))
		self._zet_knop(self.knop_dempen, _("Microfoon &aanzetten") if self.gedempt else _("Microfoon &dempen"),
		               wx.Colour(220, 40, 50) if self.gedempt else wx.Colour(70, 70, 78),
		               wg.sym_mic_uit if self.gedempt else wg.sym_microfoon)
		self._zet_knop(self.knop_scherm, _("Stoppen met &scherm delen") if self.scherm_deler else _("&Scherm delen"),
		               wx.Colour(20, 60, 160) if self.scherm_deler else wx.Colour(40, 100, 240))
		self.knop_ophangen.Show(self.status in ("bellen", "belt", "verbinden", "actief"))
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
			ui.message(_("Je bent nog in gesprek met %s. Druk op Escape of kies Ophangen om op te hangen.") % self.ander)

	def bij_toets(self, event):
		# Escape = weigeren of ophangen
		if event.GetKeyCode() == wx.WXK_ESCAPE:
			self.ophangen()
			return
		event.Skip()

	def bij_timer(self, event):
		self.tik += 1
		if self.status == "gaat over":
			# Beltoon (met galm), elke 4 seconden
			if self.tik % 4 == 1:
				effect("beltoon")
			if time.time() - self.begin_bellen > BEL_TIMEOUT:
				# Niet opgenomen: ook de beller laten weten dat het gesprek voorbij is
				gid = self.gesprek_id
				if gid:
					threading.Thread(target=self._stil_ophangen, args=(gid, "gemist"), daemon=True).start()
				self.eindig(_("Gemiste oproep van %s") % self.ander, soort="gemist")
			elif self.tik % 3 == 2:
				self._controleer_beller()
		elif self.status == "bellen":
			# Nog niet bij de ander aangekomen: zacht tikje
			if self.tik % 2 == 1:
				effect("bellen")
			if time.time() - self.begin_bellen > BEL_TIMEOUT:
				self.ophangen(melding=_("%s is niet bereikbaar") % self.ander)
		elif self.status == "belt":
			# Kiestoon terwijl het overgaat (zoals bij WhatsApp: twee tonen)
			if self.tik % 3 == 1:
				effect("gaat_over")
			if time.time() - self.begin_bellen > BEL_TIMEOUT:
				self.ophangen(melding=_("%s neemt niet op") % self.ander)
		elif self.status == "actief":
			if self.tik % 3 == 0:
				self._let_op_apparaten()
			if self.tik % 10 == 0:
				self.toon_status()

	# ---- acties ----
	def start_uitgaand(self):
		"""Jij belt: vraag de server om de ander te bellen."""
		def werk():
			try:
				gid = self.verbinding.bellen(self.ander)
				wx.CallAfter(self._gebeld, gid)
			except ServerFout as e:
				wx.CallAfter(self.eindig, _("Bellen lukt niet: %s") % e.melding)
			except Exception:
				log.debugWarning("Patron Chat: bellen mislukt", exc_info=True)
				wx.CallAfter(self.eindig, _("Bellen lukt niet: geen verbinding met de server"))

		threading.Thread(target=werk, daemon=True).start()
		ui.message(_("Je belt %s") % self.ander)

	def _gebeld(self, gid):
		if self.klaar:
			# Al opgehangen voordat de server antwoordde.
			threading.Thread(target=self._stil_ophangen, args=(gid,), daemon=True).start()
			return
		self.gesprek_id = gid

	def meld_overgaan(self):
		"""Inkomend gesprek: laat de beller weten dat het bij jou overgaat."""
		gid = self.gesprek_id

		def werk():
			try:
				self.verbinding.overgaan(gid)
			except Exception:
				pass

		threading.Thread(target=werk, daemon=True).start()

	def bij_opnemen(self, event):
		if self.status != "gaat over":
			return
		self.status = "verbinden"
		self.toon_status()
		self.knop_ophangen.SetFocus()

		def werk():
			try:
				self.verbinding.opnemen(self.gesprek_id)
				self._start_geluid()
			except ServerFout as e:
				wx.CallAfter(self.eindig, _("Opnemen lukt niet: %s") % e.melding)
			except Exception:
				log.debugWarning("Patron Chat: opnemen mislukt", exc_info=True)
				wx.CallAfter(self.ophangen, melding=_("Het gesprek kon niet starten: geen verbinding"))

		threading.Thread(target=werk, daemon=True).start()

	def gebeurtenis(self, wat):
		"""Bericht van de server over dit gesprek."""
		if self.klaar:
			return
		if wat == "gaat_over" and self.status == "bellen":
			self.status = "belt"
			self.tik = 0
			self.toon_status()
			ui.message(_("Gaat over"))
			return
		if wat == "aangenomen" and self.status in ("bellen", "belt"):
			self.status = "verbinden"
			self.toon_status()
			threading.Thread(target=self._start_geluid_veilig, daemon=True).start()
		elif wat == "geweigerd":
			self.eindig(_("%s heeft het gesprek geweigerd") % self.ander)
		elif wat == "gemist":
			if self.richting == "in":
				self.eindig(_("Gemiste oproep van %s") % self.ander, soort="gemist")
			else:
				self.eindig(_("%s neemt niet op") % self.ander)
		elif wat == "beeindigd":
			self.eindig(_("%s heeft opgehangen") % self.ander if self.status == "actief" else _("Gesprek beëindigd."))

	def _start_geluid_veilig(self):
		try:
			self._start_geluid()
		except Exception:
			log.debugWarning("Patron Chat: geluid starten mislukt", exc_info=True)
			wx.CallAfter(self.ophangen, melding=_("Het gesprek kon niet starten"))

	def _start_geluid(self):
		"""Verbindt de WebSocket en start microfoon en luidspreker (in een achtergrondthread)."""
		from . import audio
		from .ws import WebSocket

		self.ws = WebSocket(
			self._ws_url(),
			bij_data=self._ontvang,
			bij_gesloten=lambda: wx.CallAfter(self._ws_gesloten),
			bij_tekst=lambda t: wx.CallAfter(self._signaal, t),
		)
		self.ws.verbind()
		self._start_apparaten()
		wx.CallAfter(self._geluid_gestart)

	def _start_apparaten(self):
		"""Start luidspreker en microfoon (de headset als die er is, of wat je gekozen hebt)."""
		from . import audio
		try:
			from . import apparaten
			self._apparaat_sleutel = (apparaten.gekozen(True), apparaten.gekozen(False))
			self._mic_naam = apparaten.naam_van(self._apparaat_sleutel[0], True)
		except Exception:
			self._apparaat_sleutel = None
		self.speaker = self._nieuwe_luidspreker()
		self.speaker.start()
		self.mic = None
		from .klank import LiveVersterker
		self.versterker = LiveVersterker()
		headset = False
		try:
			from . import apparaten
			headset = apparaten.is_headset(True)
		except Exception:
			pass
		self._mic_pad = ""
		# Met een headset is er geen echo (het geluid zit in je oor). Dan nemen we gewoon op
		# met de headset zelf; de echo-annulering van Windows pakt bij bluetooth soms de verkeerde microfoon.
		if config.conf["nvdaChat"]["echoOnderdrukking"] and not headset:
			# 1e keus: echte echo-annulering van Windows (tegelijk praten, zoals WhatsApp).
			from .aec import AecMicrofoon
			for rate in (audio.RATE, 16000):
				try:
					mic = AecMicrofoon(self._mic_stuk, rate=rate)
					self.mic_rate = rate
					mic.start()
					self.mic = mic
					self.echo_soort = ""
					self._mic_pad = "aec"
					break
				except Exception:
					log.warning("Patron Chat: Windows echo-annulering op %d Hz lukt niet" % rate, exc_info=True)
			if self.mic is None:
				# 2e keus: eenvoudige echo-onderdrukking (om de beurt praten).
				self.onderdrukker = audio.EchoOnderdrukker(self.speaker)
				self.echo_soort = _("Eenvoudige echo-onderdrukking: praat om de beurt.")
				wx.CallAfter(self._koppel_spraak, True)
		if self.mic is None:
			self.mic_rate = audio.RATE
			mic = audio.Microfoon(self._mic_stuk)
			try:
				mic.start()
				self.mic = mic
				self._mic_pad = "headset" if headset else "gewoon"
			except audio.AudioFout as e:
				wx.CallAfter(ui.message, str(e))
		log.info("Patron Chat: gesprek gebruikt microfoon %r, manier %s" % (getattr(self, "_mic_naam", ""), self._mic_pad))

	# ---- headset aansluiten / microfoon kiezen tijdens het gesprek ----
	def _let_op_apparaten(self):
		"""Kijkt of er een headset is aangesloten of losgehaald, en schakelt dan over."""
		if self.status != "actief" or self._wisselen or self.klaar:
			return
		try:
			from . import apparaten
			self._mics = apparaten.lijst(True)
			sleutel = (apparaten.gekozen(True), apparaten.gekozen(False))
		except Exception:
			return
		toon = len(self._mics) > 1
		if self.knop_mic.IsShown() != toon:
			self.toon_status()
		if self._apparaat_sleutel is not None and sleutel != self._apparaat_sleutel:
			self._wissel_apparaten()

	def _wissel_apparaten(self):
		self._wisselen = True
		self._koppel_spraak(False)
		self.onderdrukker = None

		def werk():
			mic, sp = self.mic, self.speaker
			self.mic = None
			for ding in (mic, sp):
				if ding:
					try:
						ding.stop()
					except Exception:
						pass
			try:
				self._start_apparaten()
				from . import apparaten
				naam = apparaten.naam_van(self._apparaat_sleutel[0], True) if self._apparaat_sleutel else ""
				if naam:
					wx.CallAfter(ui.message, _("Microfoon: %s") % naam)
			except Exception:
				log.warning("Patron Chat: wisselen van microfoon mislukt", exc_info=True)
				wx.CallAfter(ui.message, _("Overschakelen naar de andere microfoon lukt niet"))
			finally:
				self._wisselen = False

		threading.Thread(target=werk, daemon=True).start()

	def bij_mic_kiezen(self, event):
		import config
		from . import apparaten
		self._mics = apparaten.lijst(True)
		if len(self._mics) < 2:
			ui.message(_("Er is maar één microfoon"))
			return
		nu = config.conf["nvdaChat"]["microfoon"]
		menu = wx.Menu()
		keuzes = [("", _("Automatisch (headset als die er is)"))] + [(a[0], a[1]) for a in self._mics]
		if nu not in [k[0] for k in keuzes]:
			nu = ""
		for dev_id, naam in keuzes:
			mi = menu.AppendRadioItem(wx.ID_ANY, naam)
			mi.Check(dev_id == nu)
			self.Bind(wx.EVT_MENU, lambda e, d=dev_id: self._kies_mic(d), mi)
		self.PopupMenu(menu)
		menu.Destroy()

	def _kies_mic(self, dev_id):
		import config
		config.conf["nvdaChat"]["microfoon"] = dev_id
		self._let_op_apparaten()

	def _ws_url(self):
		return self.verbinding.audio_url(self.gesprek_id)

	def _nieuwe_luidspreker(self):
		from . import audio
		return audio.Luidspreker()

	def _geluid_gestart(self):
		if self.klaar:
			self._stop_geluid()
			return
		self.status = "actief"
		self.begin_gesprek = time.time()
		effect("verbonden")
		ui.message(_("Verbonden met %s. Je kunt nu praten.") % self.ander)
		self._let_op_apparaten()
		self.toon_status()
		self.knop_ophangen.SetFocus()

	def _mic_stuk(self, pcm):
		ws = self.ws
		if not ws or not ws.open:
			return
		from . import audio
		from .klank import herbemonster
		if self.mic_rate and self.mic_rate != audio.RATE:
			pcm = herbemonster(pcm, self.mic_rate, audio.RATE)
		onderdrukker = self.onderdrukker
		deler = self.deler
		if deler:
			# Geluid delen: stem (als die aan staat) en computergeluid samen versturen
			from .deelgeluid import VOLUME, meng
			stem_aan = not self.gedempt and not (onderdrukker and not onderdrukker.mag_versturen(pcm))
			eigen_stem = False
			if stem_aan and self.versterker:
				pcm = self.versterker.verwerk(pcm)
				eigen_stem = self.versterker.open
			elif not stem_aan:
				pcm = bytes(len(pcm))
			pcm = meng(pcm, deler.lees(len(pcm) // 2), VOLUME * self._duck_volume(eigen_stem))
			self.laatste_ping = time.time()
			self._verstuur(ws, pcm)
			return
		if self.gedempt or (onderdrukker and not onderdrukker.mag_versturen(pcm)):
			nu = time.time()
			if nu - self.laatste_ping > 5:
				self.laatste_ping = nu
				ws.ping()
			return
		self.laatste_ping = time.time()
		# Studio-bewerking: ruis weg, gelijkmatig en luid.
		if self.versterker:
			pcm = self.versterker.verwerk(pcm)
		self._verstuur(ws, pcm)

	def _verstuur(self, ws, pcm):
		from . import audio
		from .klank import herbemonster
		if self.hoog or self.deler:
			ws.stuur_data(b"\x02" + pcm)  # bij geluid delen altijd de beste kwaliteit
		else:
			ws.stuur_data(b"\x01" + audio.inpakken(herbemonster(pcm, audio.RATE, audio.ZUINIG_RATE)))

	# ---- NVDA-spraak volgen, zodat NVDA niet via je microfoon bij de ander komt ----
	def _bij_nvda_spraak(self, *args, **kwargs):
		if self.onderdrukker:
			self.onderdrukker.nvda_begint()

	def _bij_nvda_klaar(self, *args, **kwargs):
		if self.onderdrukker:
			self.onderdrukker.nvda_klaar()

	def _koppel_spraak(self, aan):
		try:
			import speech
			import synthDriverHandler
			if aan and not self._spraak_hooks:
				speech.extensions.pre_speech.register(self._bij_nvda_spraak)
				synthDriverHandler.synthDoneSpeaking.register(self._bij_nvda_klaar)
				self._spraak_hooks = True
			elif not aan and self._spraak_hooks:
				speech.extensions.pre_speech.unregister(self._bij_nvda_spraak)
				synthDriverHandler.synthDoneSpeaking.unregister(self._bij_nvda_klaar)
				self._spraak_hooks = False
		except Exception:
			log.debugWarning("Patron Chat: kan NVDA-spraak niet volgen", exc_info=True)

	def _ontvang(self, data):
		sp = self.speaker
		if not sp or not data:
			return
		from . import audio
		from .klank import herbemonster
		if data[0] == 2 and len(data) % 2 == 1:
			pcm = data[1:]  # hoge kwaliteit
		elif data[0] == 1 and len(data) % 2 == 1:
			pcm = herbemonster(audio.uitpakken(data[1:]), audio.ZUINIG_RATE, audio.RATE)
		else:
			# Oude versie van de add-on (mu-law zonder kopje)
			pcm = herbemonster(audio.uitpakken(data), audio.ZUINIG_RATE, audio.RATE)
		if self.deler and not self.ander_deelt:
			self._let_op_stem_ander(pcm)
		sp.speel(pcm)

	# ---- muziek zachter zodra iemand praat (zoals bij de radio) ----
	DUCK_LAAG = 0.25      # zo zacht wordt de muziek als er gepraat wordt
	STEM_DREMPEL = 700.0  # boven dit niveau telt binnenkomend geluid als praten

	def _let_op_stem_ander(self, pcm):
		from array import array
		from .klank import _rms
		a = array("h")
		a.frombytes(pcm[: len(pcm) // 2 * 2])
		if _rms(a) > self.STEM_DREMPEL:
			self._ander_praat_tot = time.time() + 0.7

	def _duck_volume(self, eigen_stem):
		"""Volume van de gedeelde muziek: zacht als jij of de ander praat, daarna rustig weer omhoog."""
		praten = eigen_stem or time.time() < getattr(self, "_ander_praat_tot", 0)
		doel = self.DUCK_LAAG if praten else 1.0
		nu_ = getattr(self, "_duck", 1.0)
		if doel < nu_:
			nu_ = max(doel, nu_ - 0.35)   # snel zachter
		else:
			nu_ = min(doel, nu_ + 0.06)   # langzaam (ongeveer een halve seconde) weer harder
		self._duck = nu_
		return nu_

	def _signaal(self, tekst):
		"""Klein tekstsignaal van de ander tijdens het gesprek."""
		if tekst == "delen_aan" and not self.ander_deelt:
			self.ander_deelt = True
			ui.message(_("%s deelt nu het geluid van de computer. Je hoort mee.") % self.ander)
		elif tekst == "delen_uit" and self.ander_deelt:
			self.ander_deelt = False
			ui.message(_("%s deelt het geluid niet meer") % self.ander)
		elif tekst == "scherm_aan":
			ui.message(_("%s deelt nu het scherm. Er gaat een venster open waarin je meekijkt.") % self.ander)
			self._open_kijker()
		elif tekst == "scherm_uit":
			if self.scherm_kijker:
				ui.message(_("%s deelt het scherm niet meer") % self.ander)
			self._sluit_kijker()
		elif tekst == "gedempt" and not self.ander_gedempt:
			self.ander_gedempt = True
			ui.message(_("%s heeft de microfoon gedempt.") % self.ander)
		elif tekst == "microfoon_aan" and self.ander_gedempt:
			self.ander_gedempt = False
			ui.message(_("%s heeft de microfoon weer aangezet") % self.ander)
		self.toon_status()

	def _ws_gesloten(self):
		if not self.klaar and self.status in ("verbinden", "actief"):
			self.eindig(_("De verbinding met %s is verbroken") % self.ander)

	def _zet_knop(self, knop, label, kleur, symbool=None):
		"""Naam (voor NVDA) en kleur van een rond pictogram bijwerken, alleen als er iets verandert."""
		staat = (label, kleur.Get(), symbool)
		if getattr(knop, "_staat", None) == staat:
			return
		knop._staat = staat
		self.wg.zet_naam(knop, label)
		knop.SetToolTip(label.replace("&", ""))
		self.wg.zet_bol(knop, kleur=kleur, symbool=symbool)

	# ---- iemand toevoegen aan het gesprek ----
	def bij_toevoegen(self):
		if self.status != "actief" or self.klaar:
			return
		p = self.plugin
		mij = (self.verbinding.naam or "").lower() if self.verbinding else ""
		al = {self.ander.lower()} | {d.lower() for d in getattr(self, "deelnemers", [])} | {mij}
		kandidaten = []
		for i in p.chat_overzicht():
			s = i["sleutel"]
			if s.startswith("groep:") or s in ("*", "apparaten") or s in al or s in p.geblokkeerd:
				continue
			kandidaten.append((s not in p.online, i["naam"].lower(), s, i["naam"]))
		kandidaten.sort()
		if not kandidaten:
			ui.message(_("Er is niemand om toe te voegen. Voeg eerst iemand toe aan je contacten."))
			return
		keuzes = ["%s, %s" % (naam, _("online") if not offline else _("offline")) for offline, _k, _s, naam in kandidaten]
		dlg = wx.SingleChoiceDialog(self, _("Wie wil je toevoegen aan het gesprek?"), _("Persoon toevoegen"), keuzes)
		try:
			if dlg.ShowModal() != wx.ID_OK:
				return
			_o, _k, sleutel, naam = kandidaten[dlg.GetSelection()]
		finally:
			dlg.Destroy()
		echte = p.weergavenaam(sleutel)
		v = self.verbinding
		groep = getattr(self, "groep_id", None)
		gid = self.gesprek_id

		def werk():
			try:
				if groep:
					v.gesprek_toevoegen(echte, groep=groep)
				else:
					v.gesprek_toevoegen(echte, gesprek_id=gid)
				wx.CallAfter(ui.message, _("%s wordt gebeld en kan meedoen aan het gesprek") % naam)
			except ServerFout as e:
				wx.CallAfter(ui.message, e.melding)
			except Exception:
				wx.CallAfter(ui.message, _("Geen verbinding met de server"))

		threading.Thread(target=werk, daemon=True).start()

	# ---- scherm delen ----
	def bij_scherm(self, event):
		ws = self.ws
		if self.scherm_deler:
			deler, self.scherm_deler = self.scherm_deler, None
			threading.Thread(target=deler.stop, daemon=True).start()
			if ws and ws.open:
				ws.stuur_tekst("scherm_uit")
			ui.message(_("Je deelt je scherm niet meer"))
			self.toon_status()
			return
		if not self.gesprek_id or self.status != "actief":
			return
		ui.message(_("Scherm delen wordt gestart..."))
		self.knop_scherm.Disable()
		gid = self.gesprek_id

		def werk():
			try:
				from .scherm import SchermDeler
				deler = SchermDeler(self.verbinding, gid, bij_fout=self._scherm_fout)
				deler.start()
				wx.CallAfter(self._scherm_gestart, deler)
			except Exception:
				log.debugWarning("Patron Chat: scherm delen lukt niet", exc_info=True)
				wx.CallAfter(self._scherm_mislukt)

		threading.Thread(target=werk, daemon=True).start()

	def _scherm_gestart(self, deler):
		try:
			self.knop_scherm.Enable()
		except Exception:
			pass
		if self.klaar or self.status != "actief":
			threading.Thread(target=deler.stop, daemon=True).start()
			return
		self.scherm_deler = deler
		ws = self.ws
		if ws and ws.open:
			ws.stuur_tekst("scherm_aan")
		ui.message(_("Je deelt nu je scherm met %s. Die ziet mee wat er op je scherm staat.") % self.ander)
		self.toon_status()
		self.knop_scherm.SetFocus()

	def _scherm_mislukt(self):
		try:
			self.knop_scherm.Enable()
		except Exception:
			pass
		ui.message(_("Scherm delen lukt nu niet"))

	def _scherm_fout(self):
		if self.scherm_deler:
			self.scherm_deler = None
			ui.message(_("Scherm delen is gestopt: de verbinding lukt niet"))
			if not self.klaar:
				self.toon_status()

	def _open_kijker(self):
		if self.scherm_kijker or self.klaar or not self.gesprek_id:
			return
		try:
			from .scherm import SchermKijker
			self.scherm_kijker = SchermKijker(self.verbinding, self.gesprek_id, self.ander)
			self.scherm_kijker.Bind(wx.EVT_WINDOW_DESTROY, self._kijker_weg)
			self.scherm_kijker.Show()
		except Exception:
			log.debugWarning("Patron Chat: meekijken lukt niet", exc_info=True)
			self.scherm_kijker = None

	def _kijker_weg(self, event):
		if event.GetEventObject() is self.scherm_kijker:
			self.scherm_kijker = None
		event.Skip()

	def _sluit_kijker(self):
		k, self.scherm_kijker = self.scherm_kijker, None
		if k:
			try:
				k.stop()
				k.Destroy()
			except Exception:
				pass

	def bij_dempen(self, event):
		self.gedempt = not self.gedempt
		ws = self.ws
		if ws and ws.open:
			ws.stuur_tekst("gedempt" if self.gedempt else "microfoon_aan")
		effect("gedempt" if self.gedempt else "microfoon_aan")
		ui.message(_("Microfoon gedempt") if self.gedempt else _("Microfoon staat aan"))
		self.toon_status()

	def bij_delen(self, event):
		ws = self.ws
		if self.deler:
			deler, self.deler = self.deler, None
			threading.Thread(target=deler.stop, daemon=True).start()
			if ws and ws.open:
				ws.stuur_tekst("delen_uit")
			ui.message(_("Je deelt het geluid niet meer"))
			self.toon_status()
			return
		ui.message(_("Geluid delen wordt gestart..."))
		self.knop_delen.Disable()

		def werk():
			try:
				from .deelgeluid import Systeemgeluid
				deler = Systeemgeluid()
				deler.start()
				wx.CallAfter(self._delen_gestart, deler)
			except Exception:
				log.debugWarning("Patron Chat: geluid delen lukt niet", exc_info=True)
				wx.CallAfter(self._delen_mislukt)

		threading.Thread(target=werk, daemon=True).start()

	def _delen_gestart(self, deler):
		self.knop_delen.Enable()
		if self.klaar or self.status != "actief":
			deler.stop()
			return
		self.deler = deler
		ws = self.ws
		if ws and ws.open:
			ws.stuur_tekst("delen_aan")
		ui.message(_("Je deelt nu het geluid van je computer met %(naam)s. Muziek of video die je afspeelt, hoort %(naam)s ook. "
		             "De spraak van NVDA en de stem van %(naam)s worden niet gedeeld.") % {"naam": self.ander})
		self.toon_status()
		self.knop_delen.SetFocus()

	def _delen_mislukt(self):
		self.knop_delen.Enable()
		ui.message(_("Geluid delen lukt niet op deze computer. Hiervoor is Windows 11 nodig."))

	def ophangen(self, melding=None):
		if self.klaar:
			return
		gid = self.gesprek_id
		if gid:
			threading.Thread(target=self._stil_ophangen, args=(gid,), daemon=True).start()
		if melding is None:
			melding = _("Gesprek geweigerd") if self.status == "gaat over" else _("Opgehangen")
		self.eindig(melding, soort="geweigerd" if self.status == "gaat over" else None)

	def _stil_ophangen(self, gid, reden=None):
		try:
			self.verbinding.ophangen(gid, reden)
		except Exception:
			pass

	def _controleer_beller(self):
		"""Tijdens het overgaan: is de beller er nog? Zo niet, dan stopt het rinkelen meteen."""
		gid = self.gesprek_id
		if not gid or getattr(self, "_controle_bezig", False):
			return
		self._controle_bezig = True

		def werk():
			try:
				stand = self.verbinding.overgaan(gid)
			except ServerFout as e:
				stand = "klaar" if e.status == 404 else None  # 404: gesprek bestaat niet meer
			except Exception:
				stand = None  # geen internet: gewoon verder laten gaan
			finally:
				self._controle_bezig = False
			if stand == "klaar":
				wx.CallAfter(self._beller_weg)

		threading.Thread(target=werk, daemon=True).start()

	def _beller_weg(self):
		if not self.klaar and self.status == "gaat over":
			self.eindig(_("Gemiste oproep van %s") % self.ander, soort="gemist")

	def _stop_geluid(self):
		mic, sp, ws, deler = self.mic, self.speaker, self.ws, self.deler
		scherm, self.scherm_deler = self.scherm_deler, None
		self.mic = self.speaker = self.ws = self.deler = None
		for ding in (mic, sp, deler, scherm):
			if ding:
				try:
					ding.stop()
				except Exception:
					log.debugWarning("Patron Chat: geluid stoppen mislukt", exc_info=True)
		if ws:
			ws.sluit()

	def eindig(self, melding, soort=None):
		if self.klaar:
			return
		was_actief = self.status == "actief"
		if soort is None:
			soort = "gesprek" if was_actief else ("niet_opgenomen" if self.richting == "uit" else "geweigerd")
		duur = int(time.time() - self.begin_gesprek) if was_actief else 0
		self.klaar = True
		self.status = "klaar"
		self.timer.Stop()
		self._koppel_spraak(False)
		self._sluit_kijker()
		self.onderdrukker = None
		threading.Thread(target=self._stop_geluid, daemon=True).start()
		effect("opgehangen")
		if was_actief:
			melding += ". " + _("Het gesprek duurde %(min)d:%(sec)02d.") % {"min": duur // 60, "sec": duur % 60}
		ui.message(melding)
		self.plugin.gesprek_klaar(self, melding, soort, duur)
		self.Destroy()
