# Patron Chat 2 - berichten, bestanden, spraakberichten en bellen met andere NVDA-gebruikers.

import json
import os
import tempfile
import threading
import time

import addonHandler
import config
import globalPluginHandler
import globalVars
import gui
import tones
import ui
import wx
from gui import guiHelper
from gui.settingsDialogs import NVDASettingsDialog, SettingsPanel
from logHandler import log
from scriptHandler import script

from .gesprek import GesprekVenster
from .groepsgesprek import GroepsgesprekVenster
from .geluid import GeluidFout, Recorder, Speler, duur_van_wav, effect
from .opslag import Opslag, chat_van_bericht
from .verbinding import (
	MAX_BESTAND, ServerFout, Verbinding, account, grootte_tekst, herstel_aanvragen, herstel_bevestigen,
	is_gevaarlijk, json_verzoek, vertaal_server,
)

from .vertaling import _  # noqa: E402  (Engels als reservetaal)

CATEGORIE = "Patron Chat"
STANDAARD_SERVER = "https://nvda-chat.onrender.com"

config.conf.spec["nvdaChat"] = {
	"server": "string(default='%s')" % STANDAARD_SERVER,
	"naam": "string(default='')",
	"token": "string(default='')",
	"geluid": "boolean(default=True)",
	"voorlezen": "boolean(default=True)",
	"meldOnline": "boolean(default=True)",
	"meldTypen": "boolean(default=True)",
	"spraakAutomatisch": "boolean(default=False)",
	"nietStoren": "boolean(default=False)",
	"vastgemaakt": "string_list(default=list())",
	"gedempteGroepen": "string_list(default=list())",
	"gedempteChats": "string_list(default=list())",
	"snelheid": "string(default='1.0')",
	"microfoon": "string(default='')",
	"luidspreker": "string(default='')",
	"echoOnderdrukking": "boolean(default=True)",
	"belkwaliteit": "option('hoog', 'zuinig', default='hoog')",
	"beltoon": "string(default='marimba')",
	"gesprekstonen": "string(default='klassiek')",
	"taal": "option('auto', 'nl', 'en', 'ar', default='auto')",
	"spraakVerbeteren": "boolean(default=True)",
	"updates": "boolean(default=True)",
	"communityBuiten": "boolean(default=False)",
	"communityBinnen": "boolean(default=True)",
}

SNELHEDEN = ["1.0", "1.25", "1.5", "1.75", "2.0"]

MAX_OPNAME = 5 * 60
SPRAAK_MAP = os.path.join(tempfile.gettempdir(), "nvdachat_spraak")


def conf():
	return config.conf["nvdaChat"]


def _seconden(s):
	return _("%d seconde") % s if s == 1 else _("%d seconden") % s


def seconden_tekst(s):
	if s < 60:
		return _seconden(s)
	m, s = divmod(s, 60)
	minuten = _("%d minuut") % m if m == 1 else _("%d minuten") % m
	if not s:
		return minuten
	return _("%(minuten)s en %(seconden)s") % {"minuten": minuten, "seconden": _seconden(s)}


def tijd_tekst(t):
	lt = time.localtime(t or time.time())
	vandaag = time.localtime()
	if (lt.tm_year, lt.tm_yday) == (vandaag.tm_year, vandaag.tm_yday):
		return time.strftime("%H:%M", lt)
	gisteren = time.localtime(time.time() - 86400)
	if (lt.tm_year, lt.tm_yday) == (gisteren.tm_year, gisteren.tm_yday):
		return _("gisteren %s") % time.strftime("%H:%M", lt)
	return time.strftime("%d-%m %H:%M", lt)


def snelheid_tekst(s):
	return (_("normaal") if s == "1.0" else s.replace(".", ",") + "x")


def antwoord_info(b):
	"""'antwoord op Ali: Wie gaat er mee?' of een lege tekst."""
	if not b.get("antwoord_op"):
		return ""
	tekst = b.get("antwoord_tekst") or (_("bericht") if b.get("antwoord_soort") in (None, "bericht") else _("bestand of spraakbericht"))
	return _("antwoord op %(van)s: %(tekst)s") % {"van": b.get("antwoord_van", ""), "tekst": tekst}


def noemt_mij(b, mijn_naam):
	"""Staat er @mijnnaam in het bericht?"""
	if not mijn_naam or b.get("soort") != "bericht":
		return False
	tekst = (b.get("tekst") or "").lower()
	naam = "@" + mijn_naam.lower()
	i = tekst.find(naam)
	while i >= 0:
		na = tekst[i + len(naam): i + len(naam) + 1]
		if not na or not (na.isalnum() or na in "_-"):
			return True
		i = tekst.find(naam, i + 1)
	return "@iedereen" in tekst or "@allen" in tekst or "@everyone" in tekst


def inhoud_tekst(b):
	"""Wat er in een bericht staat, zonder afzender (in de lijst zonder regeleinden)."""
	soort = b.get("soort")
	if soort == "verwijderd":
		return _("Dit bericht is verwijderd")
	if soort == "bericht" and b.get("bewerkt"):
		return b.get("tekst", "") + " (" + _("bewerkt") + ")"
	if soort == "bestand":
		return _("bestand %(naam)s, %(grootte)s") % {"naam": b.get("tekst", ""), "grootte": grootte_tekst(b.get("grootte", 0))}
	if soort == "spraak":
		return _("spraakbericht van %s") % seconden_tekst(b.get("duur", 0))
	if soort == "oproep":
		return oproep_kort(b)
	if soort == "info" and b.get("sjabloon"):
		return vertaal_server(b["sjabloon"], b.get("args"), b.get("tekst", ""))
	return b.get("tekst", "")


MAX_TEKST = 4000


def splits_tekst(tekst, maximum=MAX_TEKST):
	"""Knipt een lange tekst in stukken van hoogstens `maximum` tekens, bij voorkeur bij een alinea of spatie."""
	delen = []
	while len(tekst) > maximum:
		knip = tekst.rfind("\n", 0, maximum)
		if knip < maximum // 2:
			knip = tekst.rfind(" ", 0, maximum)
		if knip < maximum // 2:
			knip = maximum
		delen.append(tekst[:knip].strip())
		tekst = tekst[knip:].strip()
	if tekst:
		delen.append(tekst)
	return [d for d in delen if d]


def regel_in_chat(b):
	"""Eén regel in de berichtenlijst van een chat."""
	return " ".join(_regel_in_chat(b).split())


def oproep_kort(b):
	"""Tekst voor een oproep in de chat, bijvoorbeeld 'Gemist gesprek' of 'Uitgaand gesprek, 2:05'."""
	soorten = {
		("in", "gesprek"): _("Inkomend gesprek"), ("uit", "gesprek"): _("Uitgaand gesprek"),
		("in", "gemist"): _("Gemist gesprek"), ("in", "geweigerd"): _("Gesprek geweigerd"),
		("uit", "niet_opgenomen"): _("Gebeld, niet opgenomen"), ("uit", "gemist"): _("Gebeld, niet opgenomen"),
		("uit", "geweigerd"): _("Gebeld, geweigerd door de ander"),
	}
	tekst = soorten.get((b.get("richting"), b.get("oproep")), _("Oproep"))
	if b.get("duur"):
		tekst += ", %d:%02d" % (b["duur"] // 60, b["duur"] % 60)
	return tekst


def _regel_in_chat(b):
	if b.get("soort") == "oproep":
		return "%s, %s. %s" % (inhoud_tekst(b), tijd_tekst(b.get("tijd")), _("Enter om te bellen"))
	if b.get("soort") == "info":
		return "%s. %s" % (inhoud_tekst(b), tijd_tekst(b.get("tijd")))
	if b.get("eigen"):
		if b.get("gelezen"):
			status = _("gelezen")
		elif b.get("ontvangen"):
			status = _("ontvangen")
		else:
			status = _("verzonden") if b.get("id") else ""
		tekst = _("Ik: %s") % inhoud_tekst(b)
		return "%s. %s%s%s" % (tekst, tijd_tekst(b.get("tijd")), (", " + status) if status else "", _antwoord_staart(b))
	return "%s: %s. %s%s" % (b.get("van", ""), inhoud_tekst(b), tijd_tekst(b.get("tijd")), _antwoord_staart(b))


def status_kort(b):
	"""Vinkjes onder je eigen bericht, zoals bij WhatsApp."""
	if b.get("gelezen"):
		return "✓✓ " + _("gelezen")
	if b.get("ontvangen"):
		return "✓✓"
	return "✓" if b.get("id") else "…"


def _antwoord_staart(b):
	info = antwoord_info(b)
	return (". " + info) if info else ""


def chat_soort(sleutel):
	if sleutel == "*":
		return "iedereen"
	if sleutel == "apparaten":
		return "apparaten"
	if sleutel.startswith("groep:"):
		return "groep"
	return "persoon"


# =====================================================================
# Chatvenster
# =====================================================================

class ChatVenster(wx.Dialog):
	def __init__(self, plugin):
		super().__init__(
			gui.mainFrame, title=_("Patron Chat"),
			style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER | wx.MINIMIZE_BOX | wx.MAXIMIZE_BOX | wx.CLIP_CHILDREN,
		)
		self.plugin = plugin
		self.huidige = None
		self.sleutels = []
		self._laatst_getypt = 0.0
		self.opname_chat = None
		self.antwoord_op = None  # bericht waarop je antwoordt
		from . import iconen, weergave as wg
		wg.GEKOZEN = _("gekozen")
		self.iconen = iconen
		self.wg = wg
		self._chat_items = []
		self.SetBackgroundColour(wg.KAART)
		# Een donkere 'kaart' midden in het venster; om de kaart heen beweegt de gekleurde achtergrond.
		self.kaart = kaart = wx.Panel(self, style=wx.TAB_TRAVERSAL | wx.CLIP_CHILDREN)
		kaart.SetBackgroundColour(wg.KAART)
		kaart.SetForegroundColour(wg.TEKST)
		kaart.SetFont(wg.lettertype(10))

		def label(tekst):
			# Onzichtbaar label (0 bij 0 pixels) vlak vóór het veld: NVDA leest het als naam van het veld,
			# en Alt+letter werkt nog steeds. Zienden zien het niet, dat houdt het scherm rustig.
			lb = wx.StaticText(kaart, label=tekst)
			lb.SetMinSize((0, 0))
			lb.SetMaxSize((0, 0))
			return lb

		def klein(ctrl):
			# De echte Windows-lijsten en het leesveld voor NVDA: 1 bij 1 pixel. Wat je ziet wordt getekend.
			ctrl.SetMinSize((1, 1))
			ctrl.SetMaxSize((1, 1))
			return ctrl

		def bol(tekst, functie, kleur, symbool, grootte=40, **kw):
			k = wg.ronde_knop(kaart, tekst, functie, kleur, symbool, grootte)
			return k

		self.weergaven = [
			("chats", _("Chats")), ("favorieten", _("Favorieten")), ("contacten", _("Contacten")),
			("groepen", _("Groepen")), ("oproepen", _("Oproepen")), ("geblokkeerd", _("Geblokkeerd")),
			("telefoon", _("Mijn telefoon (bestanden delen)")),
		]
		self.weergave = "chats"
		self.pagina = "home"

		# ================= HOOFDSCHERM (in de volgorde van de Tab-toets) =================
		lb_zoek = label(_("&Zoek chat of persoon"))
		self.zoek = wx.TextCtrl(kaart, style=wx.TE_PROCESS_ENTER | wx.BORDER_SIMPLE)
		self.zoek.SetHint("  " + _("Zoeken..."))
		wg.donker_veld(self.zoek)
		self.zoek.Bind(wx.EVT_TEXT, lambda e: self.vul_chats(meld=True))
		self.zoek.Bind(wx.EVT_TEXT_ENTER, lambda e: self.chatlijst.SetFocus())
		lb_chats = label(_("&Chats"))
		self.chatlijst = klein(wx.ListBox(kaart, choices=[]))
		self.chatlijst.Bind(wx.EVT_LISTBOX, self.bij_chat_gekozen)
		self.chatlijst.Bind(wx.EVT_CONTEXT_MENU, self.bij_chatmenu)
		self.chatlijst.Bind(wx.EVT_LISTBOX_DCLICK, lambda e: self.open_chat())
		self.tab_chats = wg.tab_knop(kaart, _("Chats"), lambda e: self.kies_weergave("chats"))
		self.tab_oproepen = wg.tab_knop(kaart, _("Oproepen"), lambda e: self.kies_weergave("oproepen"))
		lb_menu = label(_("&Menu"))
		self.menu = wx.Choice(kaart, choices=[t for _k, t in self.weergaven])
		self.menu.SetSelection(0)
		self.menu.Bind(wx.EVT_CHOICE, self.bij_menu)
		k_nieuw = bol(_("Nieuwe c&hat..."), self.bij_nieuwe_chat, wg.GOUD, wg.sym_plus)
		k_groep = bol(_("Nieuwe &groep..."), self.bij_nieuwe_groep, wg.GOUD, wg.sym_groep)
		self.knop_niet_storen = bol(_("Niet stor&en aanzetten"), lambda e: self.plugin.zet_niet_storen(not conf()["nietStoren"]),
		                            wx.Colour(80, 70, 160), wg.sym_maan)
		k_sluiten = wg.ronde_knop(kaart, _("&Sluiten"), lambda e: self.Close(), wx.Colour(70, 70, 85), wg.sym_kruis, 32)
		k_sluiten.SetId(wx.ID_CLOSE)
		self.titel_home = wx.StaticText(kaart, label="Patron Chat")
		self.titel_home.SetFont(wg.lettertype(17, vet=True))
		self.titel_home.SetForegroundColour(wg.GOUD)
		try:
			self.chatweergave = wg.ChatLijstWeergave(
				kaart, self.chatlijst, items=lambda: self._chat_items,
				bij_kies=lambda: self.bij_chat_gekozen(None), bij_activeer=self.open_chat, bij_menu=self.bij_chatmenu)
		except Exception:
			log.error("Patron Chat: getekende chatlijst lukt niet", exc_info=True)
			self.chatweergave = None

		# ================= CHATSCHERM =================
		lb_berichten = label(_("&Berichten"))
		self.lijst = klein(wx.ListBox(kaart, choices=[]))
		self.lijst.Bind(wx.EVT_CONTEXT_MENU, self.bij_chatmenu)
		self.lijst.Bind(wx.EVT_LISTBOX, lambda e: self.toon_berichttekst())
		# Het gekozen bericht als tekst, zodat je met de pijltjes per letter en met Ctrl+pijl per woord kunt lezen.
		lb_inzien = label(_("Bericht &inzien (lees met de pijltjes)"))
		self.berichttekst = klein(wx.TextCtrl(kaart, style=wx.TE_MULTILINE | wx.TE_READONLY | wx.TE_RICH2))
		# Meerdere regels, zodat geplakte tekst (bijvoorbeeld uit Word) helemaal meekomt.
		lb_invoer = label(_("&Jouw bericht (Enter om te versturen, Shift+Enter voor een nieuwe regel)"))
		self.invoer = wx.TextCtrl(kaart, style=wx.TE_MULTILINE | wx.TE_PROCESS_ENTER | wx.BORDER_SIMPLE, size=(-1, 42))
		self.invoer.SetHint("  " + _("Typ een bericht"))
		wg.donker_veld(self.invoer)
		self.invoer.SetFont(wg.lettertype(11))
		self.invoer.Bind(wx.EVT_TEXT, self.bij_typen)
		# Zoals bij WhatsApp: zolang je niets typt een gouden balletje met microfoon, zodra je typt het verstuur-balletje.
		self.knop_versturen = bol(_("&Versturen"), self.bij_versturen, wg.GOUD, wg.sym_versturen, 44)
		self.knop_opnemen = bol(_("Spraakbericht op&nemen"), self.bij_opnemen, wg.GOUD, wg.sym_microfoon, 44)
		k_bestand = bol(_("Bestand &kiezen..."), self.bij_bestand_versturen, wx.Colour(60, 60, 78), wg.sym_paperclip, 40)
		# Naam bovenaan: druk erop voor de chat-opties (blokkeren, vastmaken, zoeken...)
		self.naam_knop = wx.Button(kaart, label=_("Kies een chat"), style=wx.BORDER_NONE | wx.BU_LEFT)
		self.naam_knop.SetBackgroundColour(wg.KAART)
		self.naam_knop.SetForegroundColour(wx.WHITE)
		self.naam_knop.SetFont(wg.lettertype(14, vet=True))
		self.naam_knop.SetToolTip(_("Chat-opties"))
		self.naam_knop.Bind(wx.EVT_BUTTON, self.bij_naam)
		self.status_tekst = wx.StaticText(kaart, label="")
		self.status_tekst.SetFont(wg.lettertype(9.5))
		self.status_tekst.SetForegroundColour(wg.GRIJS)
		k_bellen = bol(_("Be&llen"), self.bij_bellen, wg.GROEN, wg.sym_bellen, 40)
		self.knop_chat_stil = bol(_("Niet storen voor deze chat aanzetten"), lambda e: self.wissel_chat_stil(),
		                          wx.Colour(80, 70, 160), wg.sym_maan, 36)
		self.knop_gesprek = bol(_("Naar het gesprek (&W)"), lambda e: self.plugin.script_gesprekTonen(None),
		                        wg.GROEN, wg.sym_gesprek, 36)
		self.knop_terug = bol(_("Te&rug naar chats"), lambda e: self.toon_hoofdscherm(), wx.Colour(60, 60, 78), wg.sym_terug, 36)
		try:
			self.berichtweergave = wg.BerichtenWeergave(
				kaart, self.lijst,
				tekst_van=inhoud_tekst, tijd_van=lambda b: tijd_tekst(b.get("tijd")), status_van=status_kort,
				antwoord_van=antwoord_info,
				groep=lambda: bool(self.huidige) and (self.huidige == "*" or chat_soort(self.huidige) == "groep"),
				bij_kies=self.toon_berichttekst, bij_activeer=self.bij_enter_bericht, bij_menu=self.bij_chatmenu)
		except Exception:
			log.error("Patron Chat: chatballonnen lukken niet", exc_info=True)
			self.berichtweergave = None
		# Lukt het tekenen niet, dan gewoon de normale lijsten laten zien.
		for weerg, echt in ((self.chatweergave, self.chatlijst), (self.berichtweergave, self.lijst)):
			if weerg is None:
				echt.SetMaxSize((-1, -1))
				echt.SetMinSize((200, 200))

		# ================= Opmaak =================
		R = 10
		links = wx.BoxSizer(wx.VERTICAL)
		boven = wx.BoxSizer(wx.HORIZONTAL)
		boven.Add(self.knop_niet_storen, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, R)
		boven.Add(self.titel_home, 0, wx.ALIGN_CENTER_VERTICAL)
		boven.AddStretchSpacer()
		for k in (k_nieuw, k_groep):
			boven.Add(k, 0, wx.ALIGN_CENTER_VERTICAL | wx.LEFT, 6)
		boven.Add(k_sluiten, 0, wx.ALIGN_CENTER_VERTICAL | wx.LEFT, 12)
		links.Add(boven, 0, wx.EXPAND | wx.ALL, R)
		tabs = wx.BoxSizer(wx.HORIZONTAL)
		tabs.Add(self.tab_chats, 0, wx.RIGHT, 6)
		tabs.Add(self.tab_oproepen, 0)
		tabs.AddStretchSpacer()
		tabs.Add(lb_menu, 0)
		tabs.Add(self.menu, 0, wx.ALIGN_CENTER_VERTICAL)
		links.Add(tabs, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, R)
		links.Add(lb_zoek, 0)
		links.Add(self.zoek, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, R)
		verborgen = wx.BoxSizer(wx.HORIZONTAL)
		verborgen.Add(lb_chats)
		if self.chatweergave:
			links.Add(self.chatweergave, 1, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 4)
			verborgen.Add(self.chatlijst)
		else:
			links.Add(self.chatlijst, 1, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 4)
		links.Add(verborgen)

		rechts = wx.BoxSizer(wx.VERTICAL)
		koprij = wx.BoxSizer(wx.HORIZONTAL)
		koprij.Add(self.knop_terug, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 8)
		naamblok = wx.BoxSizer(wx.VERTICAL)
		naamblok.Add(self.naam_knop, 0, wx.EXPAND)
		naamblok.Add(self.status_tekst, 0, wx.LEFT, 6)
		koprij.Add(naamblok, 1, wx.ALIGN_CENTER_VERTICAL)
		for k in (self.knop_gesprek, self.knop_chat_stil, k_bellen):
			koprij.Add(k, 0, wx.ALIGN_CENTER_VERTICAL | wx.LEFT, 6)
		rechts.Add(koprij, 0, wx.EXPAND | wx.ALL, R)
		rechts.Add(self.berichtweergave or self.lijst, 1, wx.EXPAND)
		invoerrij = wx.BoxSizer(wx.HORIZONTAL)
		invoerrij.Add(k_bestand, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 6)
		invoerrij.Add(self.invoer, 1, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 6)
		invoerrij.Add(self.knop_versturen, 0, wx.ALIGN_CENTER_VERTICAL)
		invoerrij.Add(self.knop_opnemen, 0, wx.ALIGN_CENTER_VERTICAL)
		rechts.Add(invoerrij, 0, wx.EXPAND | wx.ALL, R)
		verborgen2 = wx.BoxSizer(wx.HORIZONTAL)
		for w in (lb_berichten, self.lijst, lb_inzien, self.berichttekst, lb_invoer):
			if w is self.lijst and not self.berichtweergave:
				continue
			verborgen2.Add(w)
		rechts.Add(verborgen2)

		midden = wx.BoxSizer(wx.HORIZONTAL)
		midden.Add(links, 1, wx.EXPAND)
		midden.Add(rechts, 1, wx.EXPAND)
		kaart.SetSizer(midden)
		self.links_sizer, self.rechts_sizer = links, rechts

		hoofd = wx.BoxSizer(wx.VERTICAL)
		hoofd.Add(kaart, 1, wx.EXPAND | wx.ALL, 14)
		self.SetSizer(hoofd)
		self.SetMinSize((560, 520))
		self.SetSize(self.FromDIP(wx.Size(620, 760)))
		# De gekleurde, bewegende achtergrond: rond de kaart, en zacht achter de chats en de ballonnen.
		self._achtergrond = iconen.GolvendeAchtergrond(self, mee=[w for w in (self.chatweergave, self.berichtweergave) if w])
		self.SetEscapeId(wx.ID_CLOSE)
		# Enter in een lijst komt in een dialoogvenster niet bij de lijst aan; daarom hier opvangen.
		self.Bind(wx.EVT_CHAR_HOOK, self.bij_toets)
		self.Bind(wx.EVT_CLOSE, self.bij_sluiten)
		self.Bind(wx.EVT_ACTIVATE, self.bij_activeren)
		self.opname_timer = wx.Timer(self)
		self.Bind(wx.EVT_TIMER, self.bij_opname_timer, self.opname_timer)
		self.ververs_timer = wx.Timer(self)
		self.Bind(wx.EVT_TIMER, lambda e: self.plugin.ververs_overzicht(), self.ververs_timer)
		self.ververs_timer.Start(60000)

		self.werk_gesprekknop_bij()
		self.werk_niet_storen_bij()
		self.werk_invoerknop_bij()
		self.toon_hoofdscherm(focus=False)
		self.vul_chats()
		if self.sleutels:
			start = 0
			for i, s in enumerate(self.sleutels):
				if self.plugin.opslag and self.plugin.opslag.chats.get(s, {}).get("ongelezen"):
					start = i
					break
			self.chatlijst.SetSelection(start)
			self.kies_chat(self.sleutels[start])
		self.CentreOnScreen()
		self.chatlijst.SetFocus()
		self._vervagen = self.iconen.Vervagen(self)  # zacht verschijnen
		self.plugin.ververs_overzicht()

	# ---- chatlijst ----
	def vul_chats(self, meld=False):
		zoekwoord = self.zoek.GetValue().strip().lower()
		p = self.plugin
		if self.weergave == "oproepen":
			items = [{
				"sleutel": o.get("naam", "").lower(), "naam": o.get("naam", ""),
				"tekst": "%s. %s" % (oproep_tekst(o), _("Enter om te bellen")),
				"voorbeeld": oproep_tekst(o).split(":", 1)[0], "tijd": tijd_tekst(o.get("tijd")),
			} for o in reversed(p.oproepen) if o.get("naam")]
		else:
			items = p.chat_overzicht()
			if self.weergave == "favorieten":
				items = [i for i in items if p.contacten.get(i["sleutel"])]
			elif self.weergave == "contacten":
				items = [i for i in items if i["sleutel"] in p.contacten]
			elif self.weergave == "groepen":
				items = [i for i in items if chat_soort(i["sleutel"]) == "groep"]
			elif self.weergave == "geblokkeerd":
				items = [i for i in items if i["sleutel"] in p.geblokkeerd]
			elif self.weergave == "telefoon":
				items = [i for i in items if i["sleutel"] == "apparaten"]
		if zoekwoord:
			items = [i for i in items if zoekwoord in i["naam"].lower()]
			items.sort(key=lambda i: not i["naam"].lower().startswith(zoekwoord))
		oud = self.huidige
		self.sleutels = [i["sleutel"] for i in items]
		self.namen_in_lijst = [i["naam"] for i in items]
		self._chat_items = items
		self.chatlijst.SetItems([i["tekst"] for i in items])
		if self.pagina == "chat" and self.huidige:
			self.werk_kop_bij()  # status (online/offline) bovenaan bijwerken
		if self.weergave == "oproepen":
			pass  # bij oproepen niet naar de vorige chat springen (een naam kan vaak voorkomen)
		elif oud in self.sleutels:
			self.chatlijst.SetSelection(self.sleutels.index(oud))
		elif self.sleutels and zoekwoord:
			self.chatlijst.SetSelection(0)
			self.kies_chat(self.sleutels[0])
		if meld and zoekwoord:
			if len(items) > 1:
				ui.message(_("%(aantal)d gevonden, eerste is %(naam)s") % {"aantal": len(items), "naam": items[0]["naam"]})
			elif items:
				ui.message(_("Gevonden: %s") % items[0]["naam"])
			else:
				ui.message(_("Niets gevonden. Kies Nieuwe chat of contact om iemand te zoeken."))

	def bij_menu(self, event):
		sel = self.menu.GetSelection()
		if not 0 <= sel < len(self.weergaven):
			return
		self.weergave = self.weergaven[sel][0]
		self.werk_tabs_bij()
		self.vul_chats()
		if self.sleutels:
			self.chatlijst.SetSelection(0)
			self.kies_chat(self.sleutels[0])
		if self.weergave == "telefoon":
			self.plugin.telefoonlink_kopieren(uitleg=True)
			return
		n = len(self.sleutels)
		leeg = {
			"chats": _("Nog geen chats"), "favorieten": _("Je hebt nog geen favorieten. Markeer iemand als favoriet via Chat-opties."),
			"contacten": _("Je hebt nog geen contacten"), "groepen": _("Je zit nog niet in een groep"),
			"oproepen": _("Nog geen oproepen"), "geblokkeerd": _("Je hebt niemand geblokkeerd"),
		}
		wx.CallLater(400, ui.message, (_("%d in de lijst") % n) if n else leeg[self.weergave])

	def werk_niet_storen_bij(self):
		aan = conf()["nietStoren"]
		self.wg.zet_naam(self.knop_niet_storen, _("Niet stor&en uitzetten") if aan else _("Niet stor&en aanzetten"))
		self.knop_niet_storen.SetToolTip(self.wg.naam_van(self.knop_niet_storen).replace("&", ""))
		self.wg.zet_bol(self.knop_niet_storen, kleur=wx.Colour(130, 110, 240) if aan else wx.Colour(60, 60, 78))
		self.SetTitle(_("Patron Chat (niet storen)") if aan else _("Patron Chat"))

	def bij_chat_gekozen(self, event):
		sel = self.chatlijst.GetSelection()
		if 0 <= sel < len(self.sleutels):
			self.kies_chat(self.sleutels[sel])

	def werk_gesprekknop_bij(self):
		"""De knop 'Naar het gesprek' is er alleen als er echt een gesprek bezig is."""
		g = self.plugin.gesprek
		bezig = bool(g and not g.klaar)
		if self.knop_gesprek.IsShown() != bezig:
			self.knop_gesprek.Show(bezig)
			self.herschik()

	def bij_toets(self, event):
		toets = event.GetKeyCode()
		focus = self.FindFocus()
		ctrl = event.ControlDown() and not event.AltDown() and not event.ShiftDown()
		if toets == wx.WXK_ESCAPE and self.antwoord_op:
			self.antwoord_op = None
			ui.message(_("Antwoorden geannuleerd"))
			return
		if toets == wx.WXK_ESCAPE and self.pagina == "chat":
			self.toon_hoofdscherm()
			return
		if ctrl and toets == ord("F"):
			self.bij_zoeken()
			return
		if focus is self.lijst and not event.HasAnyModifiers():
			if toets == wx.WXK_F2:
				self.bij_bewerken()
				return
			if toets in (wx.WXK_DELETE, wx.WXK_NUMPAD_DELETE):
				self.bij_verwijderen()
				return
		if ctrl and toets == ord("R") and focus in (self.lijst, self.berichttekst):
			self.bij_antwoorden()
			return
		if ctrl and toets == ord("S"):
			self.plugin.wissel_snelheid()
			return
		if toets in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER) and focus is self.invoer:
			if event.ShiftDown():
				self.invoer.WriteText("\n")
			elif not event.HasAnyModifiers():
				self.bij_versturen(None)
			else:
				event.Skip()
			return
		if toets == ord("V") and event.ControlDown() and not event.AltDown() and focus is self.invoer:
			if self.plak():
				return
		if toets in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER) and not event.HasAnyModifiers():
			if focus is self.lijst:
				self.bij_enter_bericht()
				return
			if focus is self.chatlijst:
				sel = self.chatlijst.GetSelection()
				if self.weergave == "oproepen" and 0 <= sel < len(self.namen_in_lijst):
					self.plugin.bel(self.namen_in_lijst[sel])
				else:
					self.open_chat()
				return
		event.Skip()

	def herschik(self):
		"""Alles opnieuw netjes neerzetten (na tonen of verbergen van knoppen)."""
		self.kaart.Layout()
		self.Layout()

	def kies_weergave(self, sleutel):
		"""Tabje bovenaan (Chats of Oproepen)."""
		for i, (k, _t) in enumerate(self.weergaven):
			if k == sleutel:
				self.menu.SetSelection(i)
				self.bij_menu(None)
				break
		self.chatlijst.SetFocus()

	def werk_tabs_bij(self):
		self.wg.zet_tab(self.tab_chats, self.weergave == "chats")
		self.wg.zet_tab(self.tab_oproepen, self.weergave == "oproepen")
		self.herschik()

	def chat_status(self, sleutel):
		"""Korte status onder de naam: online, offline, niet storen, groep..."""
		p = self.plugin
		soort = chat_soort(sleutel)
		if soort == "groep":
			leden = len(p.groepen.get(sleutel[6:], {}).get("leden", ()))
			tekst = _("Groep, %d leden") % leden if leden else _("Groep")
			if p.groepsgesprekken.get(sleutel[6:]):
				tekst += ", " + _("groepsgesprek bezig")
			return tekst
		if soort == "iedereen":
			return _("NVDA Community (openbaar)")
		if soort == "apparaten":
			return _("Bestanden delen tussen telefoon en pc")
		if sleutel in p.geblokkeerd:
			return _("geblokkeerd")
		if sleutel in p.niet_storen:
			return _("Online") + ", " + _("niet storen") if sleutel in p.online else _("niet storen")
		return _("Online") if sleutel in p.online else _("Offline")

	def werk_kop_bij(self):
		"""Naam en status bovenaan de chat. NVDA hoort ook dat je erop kunt drukken voor de chat-opties."""
		sleutel = self.huidige
		if not sleutel:
			self.naam_knop.SetLabel(_("Kies een chat"))
			self.status_tekst.SetLabel("")
			return
		naam = self.plugin.weergavenaam(sleutel)
		status = self.chat_status(sleutel)
		if self.naam_knop.GetLabel() != naam.replace("&", "&&"):
			self.naam_knop.SetLabel(naam.replace("&", "&&"))
		if self.status_tekst.GetLabel() != status:
			self.status_tekst.SetLabel(status)
			self.herschik()
		# Wat NVDA voorleest (wordt niet getekend): naam, status en uitleg
		try:
			import ctypes
			ctypes.windll.user32.SetWindowTextW(
				self.naam_knop.GetHandle(),
				_("%(naam)s. %(status)s. Druk op Enter voor de chat-opties") % {"naam": naam, "status": status})
		except Exception:
			pass

	def werk_chat_stil_bij(self):
		"""De maan-knop in de chat: niet storen alleen voor deze chat."""
		stil = bool(self.huidige) and self.plugin.chat_stil(self.huidige)
		self.wg.zet_naam(self.knop_chat_stil, _("Niet storen voor deze chat uitzetten") if stil else _("Niet storen voor deze chat aanzetten"))
		self.knop_chat_stil.SetToolTip(self.wg.naam_van(self.knop_chat_stil))
		self.wg.zet_bol(self.knop_chat_stil, kleur=wx.Colour(130, 110, 240) if stil else wx.Colour(60, 60, 78))

	def wissel_chat_stil(self):
		if not self.huidige:
			return
		self.plugin.zet_chat_stil(self.huidige, not self.plugin.chat_stil(self.huidige))
		self.werk_chat_stil_bij()

	# ---- twee schermen: hoofdscherm (chats kiezen) en chatscherm (berichten, bellen) ----
	def toon_hoofdscherm(self, focus=True):
		self.pagina = "home"
		self.Freeze()
		try:
			self.rechts_sizer.ShowItems(False)
			self.links_sizer.ShowItems(True)
			self.herschik()
		finally:
			self.Thaw()
		self.Refresh(False)
		self._overgang = self.iconen.Vervagen(self, stappen=5, vanaf=150)  # zachte overgang
		if focus:
			self.chatlijst.SetFocus()

	def toon_chatscherm(self):
		self.pagina = "chat"
		self.Freeze()
		try:
			self.links_sizer.ShowItems(False)
			self.rechts_sizer.ShowItems(True)
			# Knoppen die alleen soms horen te bestaan, weer goed zetten
			self.knop_gesprek.Show(False)
			self.knop_versturen.Show(False)
			self.knop_opnemen.Show(True)
			self.werk_gesprekknop_bij()
			self.werk_invoerknop_bij()
			self.herschik()
		finally:
			self.Thaw()
		self.Refresh(False)
		self._overgang = self.iconen.Vervagen(self, stappen=5, vanaf=150)  # zachte overgang

	def open_chat(self, naar_invoer=False):
		"""Enter op een chat in het hoofdscherm: het chatscherm openen."""
		sel = self.chatlijst.GetSelection()
		if 0 <= sel < len(self.sleutels) and self.sleutels[sel] != self.huidige:
			self.kies_chat(self.sleutels[sel])
		if not self.huidige:
			ui.message(_("Kies eerst een chat"))
			return
		self.toon_chatscherm()
		(self.invoer if naar_invoer or not self.lijst.GetCount() else self.lijst).SetFocus()

	def kies_chat(self, sleutel):
		if sleutel != self.huidige:
			self.antwoord_op = None
		self.huidige = sleutel
		try:
			self.werk_kop_bij()
			self.werk_chat_stil_bij()
		except Exception:
			pass
		self.vul_berichten()
		self.plugin.chat_bekeken(sleutel)

	def vul_berichten(self):
		self.lijst.Clear()
		if not self.huidige or not self.plugin.opslag:
			return
		c = self.plugin.opslag.chats.get(self.huidige)
		for b in (c or {}).get("berichten", []):
			self.lijst.Append(regel_in_chat(b), b)
		if self.lijst.GetCount():
			self.lijst.SetSelection(self.lijst.GetCount() - 1)
		self.toon_berichttekst()

	def toon_berichttekst(self):
		"""Zet het gekozen bericht in het tekstvak Bericht inzien."""
		sel = self.lijst.GetSelection()
		b = self.lijst.GetClientData(sel) if sel != wx.NOT_FOUND else None
		if not b:
			self.berichttekst.SetValue("")
			return
		if b.get("soort") == "info":
			kop = ""
		elif b.get("eigen"):
			kop = _("Ik") + ", " + tijd_tekst(b.get("tijd")) + ":\n"
		else:
			kop = b.get("van", "") + ", " + tijd_tekst(b.get("tijd")) + ":\n"
		info = antwoord_info(b)
		self.berichttekst.SetValue(kop + inhoud_tekst(b) + (("\n(" + info + ")") if info else ""))
		self.berichttekst.SetInsertionPoint(len(kop))

	def ververs_berichten(self):
		"""Werkt de status (ontvangen, gelezen) bij zonder de selectie te verplaatsen."""
		for i in range(self.lijst.GetCount()):
			b = self.lijst.GetClientData(i)
			if b:
				tekst = regel_in_chat(b)
				if self.lijst.GetString(i) != tekst:
					self.lijst.SetString(i, tekst)

	def bij_enter_bericht(self):
		"""Enter op een bericht: spraakbericht afspelen of pauzeren, bestand openen."""
		sel = self.lijst.GetSelection()
		b = self.lijst.GetClientData(sel) if sel != wx.NOT_FOUND else None
		if not b:
			return
		if b.get("soort") == "spraak":
			self.plugin.spraak_wissel(b)
		elif b.get("soort") == "bestand":
			self.plugin.bestand_openen(b)
		elif b.get("soort") == "oproep" and b.get("naam"):
			self.plugin.bel(b["naam"])
		else:
			self.invoer.SetFocus()

	def nieuw_bericht(self, sleutel, b):
		if sleutel != self.huidige:
			return
		self.lijst.Append(regel_in_chat(b), b)
		if self.FindFocus() not in (self.lijst, self.berichttekst):
			self.lijst.SetSelection(self.lijst.GetCount() - 1)
			self.toon_berichttekst()

	def bij_activeren(self, event):
		if event.GetActive() and self.huidige:
			wx.CallAfter(self.plugin.chat_bekeken, self.huidige)
		event.Skip()

	def is_open(self, sleutel):
		return self.huidige == sleutel and self.IsActive()

	# ---- acties op één bericht ----
	def gekozen_bericht(self):
		sel = self.lijst.GetSelection()
		return self.lijst.GetClientData(sel) if sel != wx.NOT_FOUND else None

	def bij_antwoorden(self, b=None):
		b = b or self.gekozen_bericht()
		if not b or b.get("soort") in ("info", "oproep", "verwijderd") or not b.get("id") or self.huidige == "apparaten":
			ui.message(_("Op dit bericht kun je niet antwoorden"))
			return
		self.antwoord_op = b
		van = _("jezelf") if b.get("eigen") else b.get("van", "")
		self.invoer.SetFocus()
		ui.message(_("Antwoord op %(van)s: %(tekst)s. Typ je antwoord en druk op Enter. Escape om te annuleren.") % {
			"van": van, "tekst": inhoud_tekst(b)[:100]})

	def bij_bewerken(self, b=None):
		b = b or self.gekozen_bericht()
		if not b or not b.get("eigen") or b.get("soort") != "bericht" or not b.get("id"):
			ui.message(_("Alleen je eigen tekstberichten kun je aanpassen"))
			return
		dlg = wx.TextEntryDialog(self, _("Nieuwe tekst van je bericht:"), _("Bericht aanpassen"),
		                         b.get("tekst", ""), style=wx.OK | wx.CANCEL | wx.TE_MULTILINE)
		if dlg.ShowModal() == wx.ID_OK:
			tekst = dlg.GetValue().strip()
			if tekst and tekst != b.get("tekst"):
				self.plugin.bericht_bewerken(b, tekst)
		dlg.Destroy()
		self.lijst.SetFocus()

	def bij_verwijderen(self, b=None):
		b = b or self.gekozen_bericht()
		if not b:
			return
		if b.get("eigen") and b.get("id") and b.get("soort") not in ("verwijderd", "oproep", "info"):
			vraag = _("Dit bericht voor iedereen verwijderen?\n\n%s") % inhoud_tekst(b)[:200]
			if gui.messageBox(vraag, _("Bericht verwijderen"), wx.YES_NO | wx.ICON_QUESTION, self) == wx.YES:
				self.plugin.bericht_verwijderen(b)
		else:
			vraag = _("Dit bericht alleen bij jou verwijderen? De ander houdt het wel.\n\n%s") % inhoud_tekst(b)[:200]
			if gui.messageBox(vraag, _("Bericht verwijderen"), wx.YES_NO | wx.ICON_QUESTION, self) == wx.YES:
				self.plugin.opslag.verwijder_lokaal(self.huidige, b)
				sel = self.lijst.GetSelection()
				self.vul_berichten()
				if self.lijst.GetCount():
					self.lijst.SetSelection(min(sel, self.lijst.GetCount() - 1))
					self.toon_berichttekst()
				ui.message(_("Verwijderd"))
		self.lijst.SetFocus()

	def bij_zoeken(self):
		if not self.plugin.opslag:
			return
		dlg = ZoekBerichtenVenster(self, self.plugin)
		if dlg.ShowModal() == wx.ID_OK and dlg.gekozen:
			sleutel, b = dlg.gekozen
			dlg.Destroy()
			self.ga_naar_bericht(sleutel, b)
		else:
			dlg.Destroy()

	def ga_naar_bericht(self, sleutel, b):
		if self.weergave != "chats":
			self.menu.SetSelection(0)
			self.bij_menu(None)
		self.zoek.ChangeValue("")
		self.vul_chats()
		if sleutel in self.sleutels:
			self.chatlijst.SetSelection(self.sleutels.index(sleutel))
		self.kies_chat(sleutel)
		for i in range(self.lijst.GetCount()):
			if self.lijst.GetClientData(i) is b:
				self.lijst.SetSelection(i)
				break
		self.toon_berichttekst()
		self.toon_chatscherm()
		self.lijst.SetFocus()

	def ververs_bericht(self, b):
		"""Een aangepast of verwijderd bericht opnieuw tonen."""
		for i in range(self.lijst.GetCount()):
			if self.lijst.GetClientData(i) is b:
				self.lijst.SetString(i, regel_in_chat(b))
				if i == self.lijst.GetSelection():
					self.toon_berichttekst()
				break

	def chat_acties(self, sleutel):
		"""Alles wat je met een chat kunt doen (voor het menu en het venster Chat-info)."""
		uit = []
		p = self.plugin
		soort = chat_soort(sleutel)
		uit.append((_("Zoeken in berichten...\tCtrl+F"), self.bij_zoeken))
		if soort == "persoon":
			naam = p.weergavenaam(sleutel)
			uit.append((_("Bellen"), lambda: p.bel(naam)))
			if sleutel in p.contacten:
				if p.contacten[sleutel]:
					uit.append((_("Niet meer als favoriet"), lambda: p.contact_actie(naam, "geen_favoriet")))
				else:
					uit.append((_("Als favoriet markeren"), lambda: p.contact_actie(naam, "favoriet")))
				uit.append((_("Uit contacten verwijderen"), lambda: p.contact_actie(naam, "verwijderen")))
			else:
				uit.append((_("Aan contacten toevoegen"), lambda: p.contact_actie(naam, "toevoegen")))
				uit.append((_("Als favoriet markeren"), lambda: p.contact_actie(naam, "favoriet")))
			if p.chat_stil(sleutel):
				uit.append((_("Niet storen voor deze chat uitzetten"), lambda: (p.zet_chat_stil(sleutel, False), self.werk_chat_stil_bij())))
			else:
				uit.append((_("Niet storen voor deze chat aanzetten"), lambda: (p.zet_chat_stil(sleutel, True), self.werk_chat_stil_bij())))
			if sleutel in p.geblokkeerd:
				uit.append((_("Deblokkeren"), lambda: p.blokkeer(naam, False)))
			else:
				uit.append((_("Blokkeren..."), lambda: p.blokkeer(naam, True)))
		elif soort == "groep":
			gid = sleutel[6:]
			uit.append((_("Groepsgesprek starten of meedoen"), lambda: p.groepsgesprek(gid)))
			if gid in conf()["gedempteGroepen"]:
				uit.append((_("Meldingen weer aanzetten"), lambda: p.demp_groep(gid, False)))
			else:
				uit.append((_("Meldingen dempen (alleen nog bij @vermelding)"), lambda: p.demp_groep(gid, True)))
			uit.append((_("Leden bekijken"), lambda: p.toon_leden(gid)))
			uit.append((_("Leden toevoegen..."), lambda: p.leden_toevoegen(gid, self)))
			uit.append((_("Lid verwijderen..."), lambda: p.lid_verwijderen(gid, self)))
			uit.append((_("Groep hernoemen..."), lambda: p.groep_hernoemen(gid, self)))
			uit.append((_("Groep verlaten..."), lambda: p.groep_verlaten(gid, self)))
		if soort == "apparaten":
			uit.append((_("Link voor je telefoon kopiëren"), lambda: p.telefoonlink_kopieren(uitleg=True)))
		if sleutel in p.vastgemaakt():
			uit.append((_("Losmaken"), lambda: p.maak_vast(sleutel, False)))
		else:
			uit.append((_("Vastmaken bovenaan (maximaal 5)"), lambda: p.maak_vast(sleutel, True)))
		if sleutel not in ("*", "apparaten"):
			uit.append((_("Chat verwijderen..."), lambda: p.wis_chat(sleutel, self)))
		elif sleutel == "apparaten":
			uit.append((_("Geschiedenis wissen..."), lambda: p.wis_chat(sleutel, self)))
		return uit

	def bij_naam(self, event):
		"""Druk op de naam bovenaan: venster met alles over deze chat."""
		if not self.huidige:
			return
		dlg = ChatInfoVenster(self, self.plugin.weergavenaam(self.huidige), self.chat_acties(self.huidige))
		dlg.ShowModal()
		gekozen = dlg.gekozen
		dlg.Destroy()
		if gekozen:
			wx.CallAfter(gekozen)

	# ---- chatmenu (toepassingstoets of Shift+F10 op de chatlijst) ----
	def bij_chatmenu(self, event):
		sleutel = self.huidige
		sel = self.chatlijst.GetSelection()
		if self.FindFocus() is self.chatlijst and 0 <= sel < len(self.sleutels):
			sleutel = self.sleutels[sel]
		if not sleutel:
			ui.message(_("Kies eerst een chat"))
			return
		menu = wx.Menu()
		p = self.plugin
		soort = chat_soort(sleutel)

		def item(label, functie, m=None):
			m = m or menu
			mi = m.Append(wx.ID_ANY, label)
			self.Bind(wx.EVT_MENU, lambda e: functie(), mi)

		b = self.gekozen_bericht() if self.FindFocus() is self.lijst else None
		if b and sleutel == self.huidige:
			if b.get("id") and b.get("soort") not in ("info", "oproep", "verwijderd") and sleutel != "apparaten":
				item(_("Antwoorden op dit bericht\tCtrl+R"), lambda: self.bij_antwoorden(b))
			if b.get("eigen") and b.get("soort") == "bericht" and b.get("id"):
				item(_("Bericht aanpassen...\tF2"), lambda: self.bij_bewerken(b))
			if b.get("soort") not in ("info",):
				item(_("Bericht verwijderen...\tDelete"), lambda: self.bij_verwijderen(b))
			if b.get("soort") == "bestand" and not b.get("eigen"):
				item(_("Bestand opslaan als..."), lambda: self.plugin.bestand_opslaan(b))
			if b.get("soort") in ("bericht", "bestand"):
				item(_("Tekst kopiëren"), lambda: self.kopieer(inhoud_tekst(b)))
			if b.get("soort") == "spraak":
				sub = wx.Menu()
				nu = conf()["snelheid"]
				for sn in SNELHEDEN:
					mi = sub.AppendRadioItem(wx.ID_ANY, snelheid_tekst(sn))
					mi.Check(sn == nu)
					self.Bind(wx.EVT_MENU, lambda e, sn=sn: self.plugin.zet_snelheid(sn), mi)
				menu.AppendSubMenu(sub, _("Afspeelsnelheid (wisselen met Ctrl+S)"))
			menu.AppendSeparator()
		for label, functie in self.chat_acties(sleutel):
			item(label, functie)
		self.PopupMenu(menu)
		menu.Destroy()

	def kopieer(self, tekst):
		if wx.TheClipboard.Open():
			wx.TheClipboard.SetData(wx.TextDataObject(tekst))
			wx.TheClipboard.Close()
			ui.message(_("Gekopieerd"))

	# ---- versturen ----
	def werk_invoerknop_bij(self):
		"""Versturen of spraakbericht: ze vervangen elkaar (versturen alleen als er iets getypt is)."""
		getypt = bool(self.invoer.GetValue().strip()) and not self.plugin.recorder.bezig
		if self.knop_versturen.IsShown() != getypt:
			self.knop_versturen.Show(getypt)
			self.knop_opnemen.Show(not getypt)
			self.herschik()

	def bij_typen(self, event):
		event.Skip()
		self.werk_invoerknop_bij()
		if not self.huidige or self.huidige in ("*", "apparaten") or not self.invoer.GetValue():
			return
		nu = time.time()
		if nu - self._laatst_getypt > 4:
			self._laatst_getypt = nu
			self.plugin.meld_typen(self.huidige)

	def plak(self):
		"""Plakt tekst van het klembord (ook uit Word) als gewone tekst."""
		tekst = None
		if wx.TheClipboard.Open():
			try:
				data = wx.TextDataObject()
				if wx.TheClipboard.GetData(data):
					tekst = data.GetText()
			finally:
				wx.TheClipboard.Close()
		if not tekst:
			return False
		tekst = tekst.replace("\r\n", "\n").replace("\r", "\n").replace("\x0b", "\n").replace("\x07", "")
		self.invoer.WriteText(tekst.rstrip("\n") if tekst.endswith("\n") and "\n" not in tekst[:-1] else tekst)
		regels = tekst.count("\n") + 1
		ui.message(_("%d tekens geplakt") % len(tekst) if regels == 1 else _("%(tekens)d tekens en %(regels)d regels geplakt") % {"tekens": len(tekst), "regels": regels})
		return True

	def bij_versturen(self, event):
		tekst = self.invoer.GetValue().strip()
		if not self.huidige:
			ui.message(_("Kies eerst een chat"))
			return
		if not tekst:
			ui.message(_("Typ eerst een bericht"))
			return
		self.invoer.Clear()
		self._laatst_getypt = 0
		antwoord, self.antwoord_op = self.antwoord_op, None
		delen = splits_tekst(tekst)
		if len(delen) > 1:
			ui.message(_("Lange tekst: wordt in %d berichten verstuurd") % len(delen))
		for i, deel in enumerate(delen):
			self.plugin.versturen(deel, self.huidige, antwoord if i == 0 else None)

	def bij_bestand_versturen(self, event):
		if not self.huidige:
			ui.message(_("Kies eerst een chat"))
			return
		with wx.FileDialog(self, _("Kies een bestand om te versturen naar %s") % self.plugin.weergavenaam(self.huidige),
		                   style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST) as dlg:
			if dlg.ShowModal() != wx.ID_OK:
				return
			pad = dlg.GetPath()
		naam = os.path.basename(pad)
		grootte = os.path.getsize(pad)
		if grootte > MAX_BESTAND:
			ui.message(_("Dit bestand is te groot. Het mag maximaal 1 GB zijn."))
			return
		if self.huidige == "*":
			if gui.messageBox(
				_("Wil je %(naam)s (%(grootte)s) naar de NVDA Community sturen?") % {"naam": naam, "grootte": grootte_tekst(grootte)},
				_("Bestand versturen"), wx.YES_NO | wx.ICON_QUESTION, self,
			) != wx.YES:
				return
		self.plugin.bestand_versturen(pad, self.huidige)

	def gekozen_of_laatste(self, soort):
		sel = self.lijst.GetSelection()
		if sel != wx.NOT_FOUND:
			b = self.lijst.GetClientData(sel)
			if b and b.get("soort") == soort:
				return b
		for i in range(self.lijst.GetCount() - 1, -1, -1):
			b = self.lijst.GetClientData(i)
			if b and b.get("soort") == soort:
				return b
		return None

	def bij_bestand_opslaan(self, event):
		b = self.gekozen_of_laatste("bestand")
		if not b:
			ui.message(_("Er is in deze chat geen bestand"))
			return
		if b.get("eigen"):
			ui.message(_("Dit bestand heb je zelf verstuurd"))
			return
		self.plugin.bestand_opslaan(b)

	# ---- spraakberichten ----
	def bij_opnemen(self, event):
		rec = self.plugin.recorder
		if rec.bezig:
			self.stop_opname()
			return
		if not self.huidige:
			ui.message(_("Kies eerst een chat"))
			return
		if self.plugin.gesprek:
			ui.message(_("Je bent in gesprek. Je kunt nu geen spraakbericht opnemen."))
			return
		self.plugin.speler.stop()
		self.plugin.spraak_naar_piepjes()
		effect("opname_start")
		wx.CallLater(160, self._begin_opname)

	def _begin_opname(self):
		rec = self.plugin.recorder
		if rec.bezig:
			return
		try:
			rec.start()
		except GeluidFout as e:
			self.plugin.spraak_terug()
			ui.message(str(e))
			return
		self.opname_chat = self.huidige
		self.wg.zet_naam(self.knop_opnemen, _("Opname stoppen e&n versturen"))
		self.opname_timer.Start(500)

	def bij_opname_timer(self, event):
		# Knipperende rode stip op de knop zolang je opneemt
		self._puls = not getattr(self, "_puls", False)
		self.wg.zet_bol(self.knop_opnemen, symbool=self.wg.sym_stip if self._puls else self.wg.sym_microfoon)
		if self.plugin.recorder.seconden() >= MAX_OPNAME:
			self.stop_opname()
			ui.message(_("De opname was 5 minuten. Dat is het maximum."))

	def stop_opname(self):
		self.opname_timer.Stop()
		self.wg.zet_bol(self.knop_opnemen, symbool=self.wg.sym_microfoon)
		self.plugin.spraak_terug()
		self.wg.zet_naam(self.knop_opnemen, _("Spraakbericht op&nemen"))
		os.makedirs(SPRAAK_MAP, exist_ok=True)
		pad = os.path.join(SPRAAK_MAP, "opname_%d.wav" % int(time.time()))
		try:
			self.plugin.recorder.stop_en_bewaar(pad)
		except GeluidFout as e:
			ui.message(_("Opname mislukt: %s") % e)
			return
		effect("opname_stop")
		duur = duur_van_wav(pad)
		if duur < 1:
			ui.message(_("De opname is leeg. Probeer het opnieuw."))
			return
		chat = self.opname_chat or self.huidige
		if conf()["spraakVerbeteren"]:
			def werk():
				try:
					from .klank import verbeter_wav
					verbeter_wav(pad)
				except Exception:
					log.debugWarning("Patron Chat: spraakbericht verbeteren mislukt", exc_info=True)
				wx.CallAfter(self._vraag_versturen, pad, chat, duur)

			threading.Thread(target=werk, daemon=True).start()
			return
		self._vraag_versturen(pad, chat, duur)

	def _vraag_versturen(self, pad, chat, duur):
		if not self:
			return
		antwoord = gui.messageBox(
			_("Spraakbericht van %(duur)s versturen naar %(naam)s?") % {
				"duur": seconden_tekst(duur), "naam": self.plugin.weergavenaam(chat)},
			_("Spraakbericht versturen"), wx.YES_NO | wx.ICON_QUESTION, self,
		)
		if antwoord != wx.YES:
			ui.message(_("Spraakbericht niet verstuurd"))
			try:
				os.remove(pad)
			except OSError:
				pass
			return
		self.plugin.spraak_versturen(pad, chat, duur)

	def bij_afspelen(self, event):
		if self.plugin.speler.speelt():
			self.plugin.speler.stop()
			ui.message(_("Gestopt"))
			return
		b = self.gekozen_of_laatste("spraak")
		if not b:
			ui.message(_("Er is in deze chat geen spraakbericht"))
			return
		self.plugin.spraak_afspelen(b)

	# ---- overige ----
	def bij_bellen(self, event):
		if self.huidige and chat_soort(self.huidige) == "groep":
			self.plugin.groepsgesprek(self.huidige[6:])
			return
		if not self.huidige or chat_soort(self.huidige) != "persoon":
			ui.message(_("Kies eerst bij Chats de persoon of groep die je wilt bellen. Je kunt zoeken met Alt+Z."))
			return
		self.plugin.bel(self.plugin.weergavenaam(self.huidige))

	def bij_nieuwe_chat(self, event):
		dlg = ZoekPersoonVenster(self, self.plugin, _("Nieuwe chat of contact"))
		if dlg.ShowModal() == wx.ID_OK and dlg.gekozen:
			naam = dlg.gekozen
			sleutel = naam.lower()
			self.plugin.namen[sleutel] = naam
			self.plugin.opslag.chat(sleutel, naam)
			if dlg.ook_contact:
				self.plugin.contact_actie(naam, "toevoegen")
			self.zoek.SetValue("")
			self.vul_chats()
			if sleutel in self.sleutels:
				self.chatlijst.SetSelection(self.sleutels.index(sleutel))
			self.kies_chat(sleutel)
			self.open_chat(naar_invoer=True)
		dlg.Destroy()

	def bij_nieuwe_groep(self, event):
		self.plugin.groep_maken(self)

	def bij_sluiten(self, event):
		# Eerst alle animaties en timers stoppen, pas daarna het venster weghalen
		for naam in ("_achtergrond", "_vervagen", "_overgang"):
			ding = getattr(self, naam, None)
			if ding is not None:
				try:
					ding.stop()
				except Exception:
					pass
		self.opname_timer.Stop()
		self.ververs_timer.Stop()
		if self.plugin.recorder.bezig:
			self.plugin.recorder.annuleer()
			self.plugin.spraak_terug()
			ui.message(_("Opname geannuleerd"))
		self.plugin.venster = None
		self.plugin.zet_aanwezig(False)
		self.Destroy()
		gesprek = self.plugin.gesprek
		if gesprek and not gesprek.klaar:
			# Het gesprek loopt door: zet het gespreksvenster weer vooraan, zodat je kunt ophangen.
			wx.CallLater(300, gesprek.toon, True)


class KlassiekVenster(wx.Dialog):
	"""Het eenvoudige chatvenster (versie 2.5.8). Wordt gebruikt als het nieuwe ontwerp niet lukt."""
	pagina = "chat"
	def __init__(self, plugin):
		super().__init__(gui.mainFrame, title=_("Patron Chat"))
		self.plugin = plugin
		self.huidige = None
		self.sleutels = []
		self._laatst_getypt = 0.0
		self.opname_chat = None
		self.antwoord_op = None  # bericht waarop je antwoordt
		hoofd = wx.BoxSizer(wx.VERTICAL)
		helper = guiHelper.BoxSizerHelper(self, orientation=wx.VERTICAL)

		# Menu bovenin: wat staat er in de lijst? Standaard Chats.
		self.weergaven = [
			("chats", _("Chats")), ("favorieten", _("Favorieten")), ("contacten", _("Contacten")),
			("groepen", _("Groepen")), ("oproepen", _("Oproepen")), ("geblokkeerd", _("Geblokkeerd")),
			("telefoon", _("Mijn telefoon (bestanden delen)")),
		]
		self.weergave = "chats"
		self.menu = helper.addLabeledControl(_("&Menu"), wx.Choice, choices=[t for _k, t in self.weergaven])
		self.menu.SetSelection(0)
		self.menu.Bind(wx.EVT_CHOICE, self.bij_menu)
		self.zoek = helper.addLabeledControl(_("&Zoek chat of persoon"), wx.TextCtrl, style=wx.TE_PROCESS_ENTER)
		self.zoek.Bind(wx.EVT_TEXT, lambda e: self.vul_chats(meld=True))
		self.zoek.Bind(wx.EVT_TEXT_ENTER, lambda e: self.chatlijst.SetFocus())
		self.chatlijst = helper.addLabeledControl(_("&Chats"), wx.ListBox, choices=[])
		self.chatlijst.SetMinSize((500, 160))
		self.chatlijst.Bind(wx.EVT_LISTBOX, self.bij_chat_gekozen)
		self.chatlijst.Bind(wx.EVT_CONTEXT_MENU, self.bij_chatmenu)
		self.lijst = helper.addLabeledControl(_("&Berichten"), wx.ListBox, choices=[])
		self.lijst.SetMinSize((500, 220))
		self.lijst.Bind(wx.EVT_CONTEXT_MENU, self.bij_chatmenu)
		self.lijst.Bind(wx.EVT_LISTBOX, lambda e: self.toon_berichttekst())
		# Het gekozen bericht als tekst, zodat je met de pijltjes per letter en met Ctrl+pijl per woord kunt lezen.
		self.berichttekst = helper.addLabeledControl(
			_("Bericht &inzien (lees met de pijltjes)"), wx.TextCtrl,
			style=wx.TE_MULTILINE | wx.TE_READONLY | wx.TE_RICH2, size=(500, 70),
		)
		# Meerdere regels, zodat geplakte tekst (bijvoorbeeld uit Word) helemaal meekomt.
		self.invoer = helper.addLabeledControl(
			_("&Jouw bericht (Enter om te versturen, Shift+Enter voor een nieuwe regel)"), wx.TextCtrl,
			style=wx.TE_MULTILINE | wx.TE_PROCESS_ENTER, size=(500, 60),
		)
		self.invoer.Bind(wx.EVT_TEXT, self.bij_typen)

		knoppen = guiHelper.ButtonHelper(wx.HORIZONTAL)

		def knop(label, functie, **kw):
			k = knoppen.addButton(self, label=label, **kw)
			k.Bind(wx.EVT_BUTTON, functie)
			return k

		knop(_("&Versturen"), self.bij_versturen)
		knop(_("Bestand &kiezen en versturen..."), self.bij_bestand_versturen)
		knop(_("Bestand &opslaan"), self.bij_bestand_opslaan)
		self.knop_opnemen = knop(_("Spraakbericht op&nemen"), self.bij_opnemen)
		knop(_("Be&llen"), self.bij_bellen)
		knop(_("Nieuwe c&hat of contact..."), self.bij_nieuwe_chat)
		knop(_("Nieuwe &groep..."), self.bij_nieuwe_groep)
		knop(_("Chat-op&ties (blokkeren, favoriet)..."), self.bij_chatmenu)
		knop(_("Berichten &doorzoeken..."), lambda e: self.bij_zoeken())
		self.knop_gesprek = knop(_("Naar het gesprek (&W)"), lambda e: self.plugin.script_gesprekTonen(None))
		self.knop_niet_storen = knop(_("Niet stor&en aanzetten"), lambda e: self.plugin.zet_niet_storen(not conf()["nietStoren"]))
		knop(_("&Sluiten"), lambda e: self.Close(), id=wx.ID_CLOSE)
		helper.addItem(knoppen)

		hoofd.Add(helper.sizer, border=guiHelper.BORDER_FOR_DIALOGS, flag=wx.ALL)
		self.SetSizer(hoofd)
		hoofd.Fit(self)
		self.SetEscapeId(wx.ID_CLOSE)
		# Enter in een lijst komt in een dialoogvenster niet bij de lijst aan; daarom hier opvangen.
		self.Bind(wx.EVT_CHAR_HOOK, self.bij_toets)
		self.Bind(wx.EVT_CLOSE, self.bij_sluiten)
		self.Bind(wx.EVT_ACTIVATE, self.bij_activeren)
		self.opname_timer = wx.Timer(self)
		self.Bind(wx.EVT_TIMER, self.bij_opname_timer, self.opname_timer)
		self.ververs_timer = wx.Timer(self)
		self.Bind(wx.EVT_TIMER, lambda e: self.plugin.ververs_overzicht(), self.ververs_timer)
		self.ververs_timer.Start(60000)

		self.werk_gesprekknop_bij()
		self.werk_niet_storen_bij()
		self.vul_chats()
		if self.sleutels:
			start = 0
			for i, s in enumerate(self.sleutels):
				if self.plugin.opslag and self.plugin.opslag.chats.get(s, {}).get("ongelezen"):
					start = i
					break
			self.chatlijst.SetSelection(start)
			self.kies_chat(self.sleutels[start])
		self.CentreOnScreen()
		self.chatlijst.SetFocus()
		self.plugin.ververs_overzicht()

	# ---- chatlijst ----
	def vul_chats(self, meld=False):
		zoekwoord = self.zoek.GetValue().strip().lower()
		p = self.plugin
		if self.weergave == "oproepen":
			items = [{
				"sleutel": o.get("naam", "").lower(), "naam": o.get("naam", ""),
				"tekst": "%s. %s" % (oproep_tekst(o), _("Enter om te bellen")),
			} for o in reversed(p.oproepen) if o.get("naam")]
		else:
			items = p.chat_overzicht()
			if self.weergave == "favorieten":
				items = [i for i in items if p.contacten.get(i["sleutel"])]
			elif self.weergave == "contacten":
				items = [i for i in items if i["sleutel"] in p.contacten]
			elif self.weergave == "groepen":
				items = [i for i in items if chat_soort(i["sleutel"]) == "groep"]
			elif self.weergave == "geblokkeerd":
				items = [i for i in items if i["sleutel"] in p.geblokkeerd]
			elif self.weergave == "telefoon":
				items = [i for i in items if i["sleutel"] == "apparaten"]
		if zoekwoord:
			items = [i for i in items if zoekwoord in i["naam"].lower()]
			items.sort(key=lambda i: not i["naam"].lower().startswith(zoekwoord))
		oud = self.huidige
		self.sleutels = [i["sleutel"] for i in items]
		self.namen_in_lijst = [i["naam"] for i in items]
		self.chatlijst.SetItems([i["tekst"] for i in items])
		if self.weergave == "oproepen":
			pass  # bij oproepen niet naar de vorige chat springen (een naam kan vaak voorkomen)
		elif oud in self.sleutels:
			self.chatlijst.SetSelection(self.sleutels.index(oud))
		elif self.sleutels and zoekwoord:
			self.chatlijst.SetSelection(0)
			self.kies_chat(self.sleutels[0])
		if meld and zoekwoord:
			if len(items) > 1:
				ui.message(_("%(aantal)d gevonden, eerste is %(naam)s") % {"aantal": len(items), "naam": items[0]["naam"]})
			elif items:
				ui.message(_("Gevonden: %s") % items[0]["naam"])
			else:
				ui.message(_("Niets gevonden. Kies Nieuwe chat of contact om iemand te zoeken."))

	def bij_menu(self, event):
		sel = self.menu.GetSelection()
		if not 0 <= sel < len(self.weergaven):
			return
		self.weergave = self.weergaven[sel][0]
		self.vul_chats()
		if self.sleutels:
			self.chatlijst.SetSelection(0)
			self.kies_chat(self.sleutels[0])
		if self.weergave == "telefoon":
			self.plugin.telefoonlink_kopieren(uitleg=True)
			return
		n = len(self.sleutels)
		leeg = {
			"chats": _("Nog geen chats"), "favorieten": _("Je hebt nog geen favorieten. Markeer iemand als favoriet via Chat-opties."),
			"contacten": _("Je hebt nog geen contacten"), "groepen": _("Je zit nog niet in een groep"),
			"oproepen": _("Nog geen oproepen"), "geblokkeerd": _("Je hebt niemand geblokkeerd"),
		}
		wx.CallLater(400, ui.message, (_("%d in de lijst") % n) if n else leeg[self.weergave])

	def werk_niet_storen_bij(self):
		aan = conf()["nietStoren"]
		self.knop_niet_storen.SetLabel(_("Niet stor&en uitzetten") if aan else _("Niet stor&en aanzetten"))
		self.SetTitle(_("Patron Chat (niet storen)") if aan else _("Patron Chat"))

	def bij_chat_gekozen(self, event):
		sel = self.chatlijst.GetSelection()
		if 0 <= sel < len(self.sleutels):
			self.kies_chat(self.sleutels[sel])

	def werk_gesprekknop_bij(self):
		"""De knop 'Naar het gesprek' is er alleen als er echt een gesprek bezig is."""
		g = self.plugin.gesprek
		bezig = bool(g and not g.klaar)
		if self.knop_gesprek.IsShown() != bezig:
			self.knop_gesprek.Show(bezig)
			self.Layout()

	def bij_toets(self, event):
		toets = event.GetKeyCode()
		focus = self.FindFocus()
		ctrl = event.ControlDown() and not event.AltDown() and not event.ShiftDown()
		if toets == wx.WXK_ESCAPE and self.antwoord_op:
			self.antwoord_op = None
			ui.message(_("Antwoorden geannuleerd"))
			return
		if ctrl and toets == ord("F"):
			self.bij_zoeken()
			return
		if focus is self.lijst and not event.HasAnyModifiers():
			if toets == wx.WXK_F2:
				self.bij_bewerken()
				return
			if toets in (wx.WXK_DELETE, wx.WXK_NUMPAD_DELETE):
				self.bij_verwijderen()
				return
		if ctrl and toets == ord("R") and focus in (self.lijst, self.berichttekst):
			self.bij_antwoorden()
			return
		if ctrl and toets == ord("S"):
			self.plugin.wissel_snelheid()
			return
		if toets in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER) and focus is self.invoer:
			if event.ShiftDown():
				self.invoer.WriteText("\n")
			elif not event.HasAnyModifiers():
				self.bij_versturen(None)
			else:
				event.Skip()
			return
		if toets == ord("V") and event.ControlDown() and not event.AltDown() and focus is self.invoer:
			if self.plak():
				return
		if toets in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER) and not event.HasAnyModifiers():
			if focus is self.lijst:
				self.bij_enter_bericht()
				return
			if focus is self.chatlijst:
				sel = self.chatlijst.GetSelection()
				if self.weergave == "oproepen" and 0 <= sel < len(self.namen_in_lijst):
					self.plugin.bel(self.namen_in_lijst[sel])
				else:
					self.invoer.SetFocus()
				return
		event.Skip()

	def kies_chat(self, sleutel):
		if sleutel != self.huidige:
			self.antwoord_op = None
		self.huidige = sleutel
		self.vul_berichten()
		self.plugin.chat_bekeken(sleutel)

	def vul_berichten(self):
		self.lijst.Clear()
		if not self.huidige or not self.plugin.opslag:
			return
		c = self.plugin.opslag.chats.get(self.huidige)
		for b in (c or {}).get("berichten", []):
			self.lijst.Append(regel_in_chat(b), b)
		if self.lijst.GetCount():
			self.lijst.SetSelection(self.lijst.GetCount() - 1)
		self.toon_berichttekst()

	def toon_berichttekst(self):
		"""Zet het gekozen bericht in het tekstvak Bericht inzien."""
		sel = self.lijst.GetSelection()
		b = self.lijst.GetClientData(sel) if sel != wx.NOT_FOUND else None
		if not b:
			self.berichttekst.SetValue("")
			return
		if b.get("soort") == "info":
			kop = ""
		elif b.get("eigen"):
			kop = _("Ik") + ", " + tijd_tekst(b.get("tijd")) + ":\n"
		else:
			kop = b.get("van", "") + ", " + tijd_tekst(b.get("tijd")) + ":\n"
		info = antwoord_info(b)
		self.berichttekst.SetValue(kop + inhoud_tekst(b) + (("\n(" + info + ")") if info else ""))
		self.berichttekst.SetInsertionPoint(len(kop))

	def ververs_berichten(self):
		"""Werkt de status (ontvangen, gelezen) bij zonder de selectie te verplaatsen."""
		for i in range(self.lijst.GetCount()):
			b = self.lijst.GetClientData(i)
			if b:
				tekst = regel_in_chat(b)
				if self.lijst.GetString(i) != tekst:
					self.lijst.SetString(i, tekst)

	def bij_enter_bericht(self):
		"""Enter op een bericht: spraakbericht afspelen of pauzeren, bestand openen."""
		sel = self.lijst.GetSelection()
		b = self.lijst.GetClientData(sel) if sel != wx.NOT_FOUND else None
		if not b:
			return
		if b.get("soort") == "spraak":
			self.plugin.spraak_wissel(b)
		elif b.get("soort") == "bestand":
			self.plugin.bestand_openen(b)
		elif b.get("soort") == "oproep" and b.get("naam"):
			self.plugin.bel(b["naam"])
		else:
			self.invoer.SetFocus()

	def nieuw_bericht(self, sleutel, b):
		if sleutel != self.huidige:
			return
		self.lijst.Append(regel_in_chat(b), b)
		if self.FindFocus() not in (self.lijst, self.berichttekst):
			self.lijst.SetSelection(self.lijst.GetCount() - 1)
			self.toon_berichttekst()

	def bij_activeren(self, event):
		if event.GetActive() and self.huidige:
			wx.CallAfter(self.plugin.chat_bekeken, self.huidige)
		event.Skip()

	def is_open(self, sleutel):
		return self.huidige == sleutel and self.IsActive()

	# ---- acties op één bericht ----
	def gekozen_bericht(self):
		sel = self.lijst.GetSelection()
		return self.lijst.GetClientData(sel) if sel != wx.NOT_FOUND else None

	def bij_antwoorden(self, b=None):
		b = b or self.gekozen_bericht()
		if not b or b.get("soort") in ("info", "oproep", "verwijderd") or not b.get("id") or self.huidige == "apparaten":
			ui.message(_("Op dit bericht kun je niet antwoorden"))
			return
		self.antwoord_op = b
		van = _("jezelf") if b.get("eigen") else b.get("van", "")
		self.invoer.SetFocus()
		ui.message(_("Antwoord op %(van)s: %(tekst)s. Typ je antwoord en druk op Enter. Escape om te annuleren.") % {
			"van": van, "tekst": inhoud_tekst(b)[:100]})

	def bij_bewerken(self, b=None):
		b = b or self.gekozen_bericht()
		if not b or not b.get("eigen") or b.get("soort") != "bericht" or not b.get("id"):
			ui.message(_("Alleen je eigen tekstberichten kun je aanpassen"))
			return
		dlg = wx.TextEntryDialog(self, _("Nieuwe tekst van je bericht:"), _("Bericht aanpassen"),
		                         b.get("tekst", ""), style=wx.OK | wx.CANCEL | wx.TE_MULTILINE)
		if dlg.ShowModal() == wx.ID_OK:
			tekst = dlg.GetValue().strip()
			if tekst and tekst != b.get("tekst"):
				self.plugin.bericht_bewerken(b, tekst)
		dlg.Destroy()
		self.lijst.SetFocus()

	def bij_verwijderen(self, b=None):
		b = b or self.gekozen_bericht()
		if not b:
			return
		if b.get("eigen") and b.get("id") and b.get("soort") not in ("verwijderd", "oproep", "info"):
			vraag = _("Dit bericht voor iedereen verwijderen?\n\n%s") % inhoud_tekst(b)[:200]
			if gui.messageBox(vraag, _("Bericht verwijderen"), wx.YES_NO | wx.ICON_QUESTION, self) == wx.YES:
				self.plugin.bericht_verwijderen(b)
		else:
			vraag = _("Dit bericht alleen bij jou verwijderen? De ander houdt het wel.\n\n%s") % inhoud_tekst(b)[:200]
			if gui.messageBox(vraag, _("Bericht verwijderen"), wx.YES_NO | wx.ICON_QUESTION, self) == wx.YES:
				self.plugin.opslag.verwijder_lokaal(self.huidige, b)
				sel = self.lijst.GetSelection()
				self.vul_berichten()
				if self.lijst.GetCount():
					self.lijst.SetSelection(min(sel, self.lijst.GetCount() - 1))
					self.toon_berichttekst()
				ui.message(_("Verwijderd"))
		self.lijst.SetFocus()

	def bij_zoeken(self):
		if not self.plugin.opslag:
			return
		dlg = ZoekBerichtenVenster(self, self.plugin)
		if dlg.ShowModal() == wx.ID_OK and dlg.gekozen:
			sleutel, b = dlg.gekozen
			dlg.Destroy()
			self.ga_naar_bericht(sleutel, b)
		else:
			dlg.Destroy()

	def ga_naar_bericht(self, sleutel, b):
		if self.weergave != "chats":
			self.menu.SetSelection(0)
			self.bij_menu(None)
		self.zoek.ChangeValue("")
		self.vul_chats()
		if sleutel in self.sleutels:
			self.chatlijst.SetSelection(self.sleutels.index(sleutel))
		self.kies_chat(sleutel)
		for i in range(self.lijst.GetCount()):
			if self.lijst.GetClientData(i) is b:
				self.lijst.SetSelection(i)
				break
		self.toon_berichttekst()
		self.lijst.SetFocus()

	def ververs_bericht(self, b):
		"""Een aangepast of verwijderd bericht opnieuw tonen."""
		for i in range(self.lijst.GetCount()):
			if self.lijst.GetClientData(i) is b:
				self.lijst.SetString(i, regel_in_chat(b))
				if i == self.lijst.GetSelection():
					self.toon_berichttekst()
				break

	# ---- chatmenu (toepassingstoets of Shift+F10 op de chatlijst) ----
	def bij_chatmenu(self, event):
		sleutel = self.huidige
		sel = self.chatlijst.GetSelection()
		if self.FindFocus() is self.chatlijst and 0 <= sel < len(self.sleutels):
			sleutel = self.sleutels[sel]
		if not sleutel:
			ui.message(_("Kies eerst een chat"))
			return
		menu = wx.Menu()
		p = self.plugin
		soort = chat_soort(sleutel)

		def item(label, functie, m=None):
			m = m or menu
			mi = m.Append(wx.ID_ANY, label)
			self.Bind(wx.EVT_MENU, lambda e: functie(), mi)

		b = self.gekozen_bericht() if self.FindFocus() is self.lijst else None
		if b and sleutel == self.huidige:
			if b.get("id") and b.get("soort") not in ("info", "oproep", "verwijderd") and sleutel != "apparaten":
				item(_("Antwoorden op dit bericht\tCtrl+R"), lambda: self.bij_antwoorden(b))
			if b.get("eigen") and b.get("soort") == "bericht" and b.get("id"):
				item(_("Bericht aanpassen...\tF2"), lambda: self.bij_bewerken(b))
			if b.get("soort") not in ("info",):
				item(_("Bericht verwijderen...\tDelete"), lambda: self.bij_verwijderen(b))
			if b.get("soort") in ("bericht", "bestand"):
				item(_("Tekst kopiëren"), lambda: self.kopieer(inhoud_tekst(b)))
			if b.get("soort") == "spraak":
				sub = wx.Menu()
				nu = conf()["snelheid"]
				for sn in SNELHEDEN:
					mi = sub.AppendRadioItem(wx.ID_ANY, snelheid_tekst(sn))
					mi.Check(sn == nu)
					self.Bind(wx.EVT_MENU, lambda e, sn=sn: self.plugin.zet_snelheid(sn), mi)
				menu.AppendSubMenu(sub, _("Afspeelsnelheid (wisselen met Ctrl+S)"))
			menu.AppendSeparator()
		item(_("Zoeken in berichten...\tCtrl+F"), self.bij_zoeken)
		if soort == "persoon":
			naam = p.weergavenaam(sleutel)
			item(_("Bellen"), lambda: p.bel(naam))
			if sleutel in p.contacten:
				if p.contacten[sleutel]:
					item(_("Niet meer als favoriet"), lambda: p.contact_actie(naam, "geen_favoriet"))
				else:
					item(_("Als favoriet markeren"), lambda: p.contact_actie(naam, "favoriet"))
				item(_("Uit contacten verwijderen"), lambda: p.contact_actie(naam, "verwijderen"))
			else:
				item(_("Aan contacten toevoegen"), lambda: p.contact_actie(naam, "toevoegen"))
				item(_("Als favoriet markeren"), lambda: p.contact_actie(naam, "favoriet"))
			if sleutel in p.geblokkeerd:
				item(_("Deblokkeren"), lambda: p.blokkeer(naam, False))
			else:
				item(_("Blokkeren..."), lambda: p.blokkeer(naam, True))
		elif soort == "groep":
			gid = sleutel[6:]
			item(_("Groepsgesprek starten of meedoen"), lambda: p.groepsgesprek(gid))
			if gid in conf()["gedempteGroepen"]:
				item(_("Meldingen weer aanzetten"), lambda: p.demp_groep(gid, False))
			else:
				item(_("Meldingen dempen (alleen nog bij @vermelding)"), lambda: p.demp_groep(gid, True))
			item(_("Leden bekijken"), lambda: p.toon_leden(gid))
			item(_("Leden toevoegen..."), lambda: p.leden_toevoegen(gid, self))
			item(_("Lid verwijderen..."), lambda: p.lid_verwijderen(gid, self))
			item(_("Groep hernoemen..."), lambda: p.groep_hernoemen(gid, self))
			item(_("Groep verlaten..."), lambda: p.groep_verlaten(gid, self))
		if soort == "apparaten":
			item(_("Link voor je telefoon kopiëren"), lambda: p.telefoonlink_kopieren(uitleg=True))
		if sleutel in p.vastgemaakt():
			item(_("Losmaken"), lambda: p.maak_vast(sleutel, False))
		else:
			item(_("Vastmaken bovenaan (maximaal 5)"), lambda: p.maak_vast(sleutel, True))
		if sleutel not in ("*", "apparaten"):
			item(_("Chat verwijderen..."), lambda: p.wis_chat(sleutel, self))
		elif sleutel == "apparaten":
			item(_("Geschiedenis wissen..."), lambda: p.wis_chat(sleutel, self))
		self.PopupMenu(menu)
		menu.Destroy()

	def kopieer(self, tekst):
		if wx.TheClipboard.Open():
			wx.TheClipboard.SetData(wx.TextDataObject(tekst))
			wx.TheClipboard.Close()
			ui.message(_("Gekopieerd"))

	# ---- versturen ----
	def bij_typen(self, event):
		event.Skip()
		if not self.huidige or self.huidige in ("*", "apparaten") or not self.invoer.GetValue():
			return
		nu = time.time()
		if nu - self._laatst_getypt > 4:
			self._laatst_getypt = nu
			self.plugin.meld_typen(self.huidige)

	def plak(self):
		"""Plakt tekst van het klembord (ook uit Word) als gewone tekst."""
		tekst = None
		if wx.TheClipboard.Open():
			try:
				data = wx.TextDataObject()
				if wx.TheClipboard.GetData(data):
					tekst = data.GetText()
			finally:
				wx.TheClipboard.Close()
		if not tekst:
			return False
		tekst = tekst.replace("\r\n", "\n").replace("\r", "\n").replace("\x0b", "\n").replace("\x07", "")
		self.invoer.WriteText(tekst.rstrip("\n") if tekst.endswith("\n") and "\n" not in tekst[:-1] else tekst)
		regels = tekst.count("\n") + 1
		ui.message(_("%d tekens geplakt") % len(tekst) if regels == 1 else _("%(tekens)d tekens en %(regels)d regels geplakt") % {"tekens": len(tekst), "regels": regels})
		return True

	def bij_versturen(self, event):
		tekst = self.invoer.GetValue().strip()
		if not self.huidige:
			ui.message(_("Kies eerst een chat"))
			return
		if not tekst:
			ui.message(_("Typ eerst een bericht"))
			return
		self.invoer.Clear()
		self._laatst_getypt = 0
		antwoord, self.antwoord_op = self.antwoord_op, None
		delen = splits_tekst(tekst)
		if len(delen) > 1:
			ui.message(_("Lange tekst: wordt in %d berichten verstuurd") % len(delen))
		for i, deel in enumerate(delen):
			self.plugin.versturen(deel, self.huidige, antwoord if i == 0 else None)

	def bij_bestand_versturen(self, event):
		if not self.huidige:
			ui.message(_("Kies eerst een chat"))
			return
		with wx.FileDialog(self, _("Kies een bestand om te versturen naar %s") % self.plugin.weergavenaam(self.huidige),
		                   style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST) as dlg:
			if dlg.ShowModal() != wx.ID_OK:
				return
			pad = dlg.GetPath()
		naam = os.path.basename(pad)
		grootte = os.path.getsize(pad)
		if grootte > MAX_BESTAND:
			ui.message(_("Dit bestand is te groot. Het mag maximaal 1 GB zijn."))
			return
		if self.huidige == "*":
			if gui.messageBox(
				_("Wil je %(naam)s (%(grootte)s) naar de NVDA Community sturen?") % {"naam": naam, "grootte": grootte_tekst(grootte)},
				_("Bestand versturen"), wx.YES_NO | wx.ICON_QUESTION, self,
			) != wx.YES:
				return
		self.plugin.bestand_versturen(pad, self.huidige)

	def gekozen_of_laatste(self, soort):
		sel = self.lijst.GetSelection()
		if sel != wx.NOT_FOUND:
			b = self.lijst.GetClientData(sel)
			if b and b.get("soort") == soort:
				return b
		for i in range(self.lijst.GetCount() - 1, -1, -1):
			b = self.lijst.GetClientData(i)
			if b and b.get("soort") == soort:
				return b
		return None

	def bij_bestand_opslaan(self, event):
		b = self.gekozen_of_laatste("bestand")
		if not b:
			ui.message(_("Er is in deze chat geen bestand"))
			return
		if b.get("eigen"):
			ui.message(_("Dit bestand heb je zelf verstuurd"))
			return
		self.plugin.bestand_opslaan(b)

	# ---- spraakberichten ----
	def bij_opnemen(self, event):
		rec = self.plugin.recorder
		if rec.bezig:
			self.stop_opname()
			return
		if not self.huidige:
			ui.message(_("Kies eerst een chat"))
			return
		if self.plugin.gesprek:
			ui.message(_("Je bent in gesprek. Je kunt nu geen spraakbericht opnemen."))
			return
		self.plugin.speler.stop()
		self.plugin.spraak_naar_piepjes()
		effect("opname_start")
		wx.CallLater(160, self._begin_opname)

	def _begin_opname(self):
		rec = self.plugin.recorder
		if rec.bezig:
			return
		try:
			rec.start()
		except GeluidFout as e:
			self.plugin.spraak_terug()
			ui.message(str(e))
			return
		self.opname_chat = self.huidige
		self.knop_opnemen.SetLabel(_("Opname stoppen e&n versturen"))
		self.opname_timer.Start(1000)

	def bij_opname_timer(self, event):
		if self.plugin.recorder.seconden() >= MAX_OPNAME:
			self.stop_opname()
			ui.message(_("De opname was 5 minuten. Dat is het maximum."))

	def stop_opname(self):
		self.opname_timer.Stop()
		self.plugin.spraak_terug()
		self.knop_opnemen.SetLabel(_("Spraakbericht op&nemen"))
		os.makedirs(SPRAAK_MAP, exist_ok=True)
		pad = os.path.join(SPRAAK_MAP, "opname_%d.wav" % int(time.time()))
		try:
			self.plugin.recorder.stop_en_bewaar(pad)
		except GeluidFout as e:
			ui.message(_("Opname mislukt: %s") % e)
			return
		effect("opname_stop")
		duur = duur_van_wav(pad)
		if duur < 1:
			ui.message(_("De opname is leeg. Probeer het opnieuw."))
			return
		chat = self.opname_chat or self.huidige
		if conf()["spraakVerbeteren"]:
			def werk():
				try:
					from .klank import verbeter_wav
					verbeter_wav(pad)
				except Exception:
					log.debugWarning("Patron Chat: spraakbericht verbeteren mislukt", exc_info=True)
				wx.CallAfter(self._vraag_versturen, pad, chat, duur)

			threading.Thread(target=werk, daemon=True).start()
			return
		self._vraag_versturen(pad, chat, duur)

	def _vraag_versturen(self, pad, chat, duur):
		if not self:
			return
		antwoord = gui.messageBox(
			_("Spraakbericht van %(duur)s versturen naar %(naam)s?") % {
				"duur": seconden_tekst(duur), "naam": self.plugin.weergavenaam(chat)},
			_("Spraakbericht versturen"), wx.YES_NO | wx.ICON_QUESTION, self,
		)
		if antwoord != wx.YES:
			ui.message(_("Spraakbericht niet verstuurd"))
			try:
				os.remove(pad)
			except OSError:
				pass
			return
		self.plugin.spraak_versturen(pad, chat, duur)

	def bij_afspelen(self, event):
		if self.plugin.speler.speelt():
			self.plugin.speler.stop()
			ui.message(_("Gestopt"))
			return
		b = self.gekozen_of_laatste("spraak")
		if not b:
			ui.message(_("Er is in deze chat geen spraakbericht"))
			return
		self.plugin.spraak_afspelen(b)

	# ---- overige ----
	def bij_bellen(self, event):
		if self.huidige and chat_soort(self.huidige) == "groep":
			self.plugin.groepsgesprek(self.huidige[6:])
			return
		if not self.huidige or chat_soort(self.huidige) != "persoon":
			ui.message(_("Kies eerst bij Chats de persoon of groep die je wilt bellen. Je kunt zoeken met Alt+Z."))
			return
		self.plugin.bel(self.plugin.weergavenaam(self.huidige))

	def bij_nieuwe_chat(self, event):
		dlg = ZoekPersoonVenster(self, self.plugin, _("Nieuwe chat of contact"))
		if dlg.ShowModal() == wx.ID_OK and dlg.gekozen:
			naam = dlg.gekozen
			sleutel = naam.lower()
			self.plugin.namen[sleutel] = naam
			self.plugin.opslag.chat(sleutel, naam)
			if dlg.ook_contact:
				self.plugin.contact_actie(naam, "toevoegen")
			self.zoek.SetValue("")
			self.vul_chats()
			if sleutel in self.sleutels:
				self.chatlijst.SetSelection(self.sleutels.index(sleutel))
			self.kies_chat(sleutel)
			self.invoer.SetFocus()
		dlg.Destroy()

	def bij_nieuwe_groep(self, event):
		self.plugin.groep_maken(self)

	def bij_sluiten(self, event):
		self.opname_timer.Stop()
		self.ververs_timer.Stop()
		if self.plugin.recorder.bezig:
			self.plugin.recorder.annuleer()
			self.plugin.spraak_terug()
			ui.message(_("Opname geannuleerd"))
		self.plugin.venster = None
		self.plugin.zet_aanwezig(False)
		self.Destroy()
		gesprek = self.plugin.gesprek
		if gesprek and not gesprek.klaar:
			# Het gesprek loopt door: zet het gespreksvenster weer vooraan, zodat je kunt ophangen.
			wx.CallLater(300, gesprek.toon, True)


class ChatInfoVenster(wx.Dialog):
	"""Venster als je op de naam drukt: alle opties voor deze chat als knoppen onder elkaar (met Tab doorheen)."""

	def __init__(self, parent, naam, acties):
		super().__init__(parent, title=naam)
		self.gekozen = None
		try:
			from . import weergave as wg
			self.SetBackgroundColour(wg.KAART)
		except Exception:
			wg = None
		hoofd = wx.BoxSizer(wx.VERTICAL)
		kop = wx.StaticText(self, label=naam.replace("&", "&&"))
		f = kop.GetFont()
		f.SetPointSize(f.GetPointSize() + 6)
		kop.SetFont(f.Bold())
		if wg:
			kop.SetForegroundColour(wg.GOUD)
		hoofd.Add(kop, 0, wx.ALL | wx.ALIGN_CENTER_HORIZONTAL, 14)
		eerste = None
		for label, functie in acties:
			tekst = label.split("\t")[0]
			k = wx.Button(self, label=tekst, style=wx.BU_LEFT)
			k.SetMinSize((320, 34))
			if wg:
				k.SetBackgroundColour(wg.VAK)
				k.SetForegroundColour(wg.TEKST)
			k.Bind(wx.EVT_BUTTON, lambda e, f=functie: self._kies(f))
			hoofd.Add(k, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 6)
			eerste = eerste or k
		sluit = wx.Button(self, wx.ID_CANCEL, label=_("Sluiten"))
		hoofd.Add(sluit, 0, wx.ALL | wx.ALIGN_RIGHT, 12)
		self.SetSizer(hoofd)
		hoofd.Fit(self)
		self.SetEscapeId(wx.ID_CANCEL)
		self.CentreOnParent()
		(eerste or sluit).SetFocus()

	def _kies(self, functie):
		self.gekozen = functie
		self.EndModal(wx.ID_OK)


class ZoekBerichtenVenster(wx.Dialog):
	"""Zoeken in alle berichten op deze computer (tekst, bestandsnamen, afzender)."""

	def __init__(self, parent, plugin):
		super().__init__(parent, title=_("Zoeken in berichten"))
		self.plugin = plugin
		self.gekozen = None
		self.resultaten = []
		helper = guiHelper.BoxSizerHelper(self, orientation=wx.VERTICAL)
		self.veld = helper.addLabeledControl(_("&Zoek naar (bijvoorbeeld een woord, link of bestandsnaam)"), wx.TextCtrl)
		self.veld.Bind(wx.EVT_TEXT, lambda e: self._timer.StartOnce(400))
		self.soort = helper.addLabeledControl(_("&Soort"), wx.Choice, choices=[
			_("Alles"), _("Alleen links"), _("Alleen bestanden"), _("Alleen spraakberichten")])
		self.soort.SetSelection(0)
		self.soort.Bind(wx.EVT_CHOICE, lambda e: self.zoek())
		self.lijst = helper.addLabeledControl(_("&Gevonden (Enter om naar het bericht te gaan)"), wx.ListBox, choices=[])
		self.lijst.SetMinSize((520, 220))
		knoppen = guiHelper.ButtonHelper(wx.HORIZONTAL)
		knoppen.addButton(self, label=_("&Naar het bericht"), id=wx.ID_OK).Bind(wx.EVT_BUTTON, self.bij_ok)
		knoppen.addButton(self, label=_("Sluiten"), id=wx.ID_CANCEL)
		helper.addItem(knoppen)
		hoofd = wx.BoxSizer(wx.VERTICAL)
		hoofd.Add(helper.sizer, border=guiHelper.BORDER_FOR_DIALOGS, flag=wx.ALL)
		self.SetSizer(hoofd)
		hoofd.Fit(self)
		self._timer = wx.Timer(self)
		self.Bind(wx.EVT_TIMER, lambda e: self.zoek(meld=True), self._timer)
		self.Bind(wx.EVT_CHAR_HOOK, self.bij_toets)
		self.CentreOnScreen()
		self.veld.SetFocus()
		self.zoek()

	def zoek(self, meld=False):
		woord = self.veld.GetValue().strip().lower()
		filter_ = self.soort.GetSelection()
		uit = []
		opslag = self.plugin.opslag
		with opslag.lock:
			chats = [(k, c) for k, c in opslag.chats.items()]
			for sleutel, c in chats:
				for b in c["berichten"]:
					soort = b.get("soort")
					if soort in ("info", "oproep", "verwijderd"):
						continue
					tekst = inhoud_tekst(b)
					if filter_ == 1 and not ("http://" in tekst or "https://" in tekst or "www." in tekst):
						continue
					if filter_ == 2 and soort != "bestand":
						continue
					if filter_ == 3 and soort != "spraak":
						continue
					if woord and woord not in tekst.lower() and woord not in (b.get("van") or "").lower():
						continue
					if not woord and filter_ == 0:
						continue
					uit.append((b.get("tijd") or 0, sleutel, b))
		uit.sort(key=lambda x: x[0], reverse=True)
		self.resultaten = [(k, b) for _t, k, b in uit[:300]]
		regels = []
		for k, b in self.resultaten:
			van = _("Ik") if b.get("eigen") else b.get("van", "")
			regels.append("%s, %s: %s. %s" % (self.plugin.weergavenaam(k), van, " ".join(inhoud_tekst(b).split())[:150], tijd_tekst(b.get("tijd"))))
		self.lijst.Set(regels)
		if regels:
			self.lijst.SetSelection(0)
		if meld:
			ui.message(_("%d gevonden") % len(regels) if regels else _("Niets gevonden"))

	def bij_toets(self, event):
		if event.GetKeyCode() in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER) and self.FindFocus() is self.lijst:
			self.bij_ok(None)
			return
		if event.GetKeyCode() == wx.WXK_DOWN and self.FindFocus() is self.veld and self.lijst.GetCount():
			self.lijst.SetFocus()
			return
		event.Skip()

	def bij_ok(self, event):
		sel = self.lijst.GetSelection()
		if sel == wx.NOT_FOUND or sel >= len(self.resultaten):
			ui.message(_("Kies eerst een bericht in de lijst"))
			return
		self.gekozen = self.resultaten[sel]
		self.EndModal(wx.ID_OK)


class ZoekPersoonVenster(wx.Dialog):
	"""Zoek een persoon op de server (iedereen met een account, ook als hij offline is)."""

	def __init__(self, parent, plugin, titel, meerdere=False):
		super().__init__(parent, title=titel)
		self.plugin = plugin
		self.meerdere = meerdere
		self.gekozen = None
		self.gekozen_lijst = []
		self.ook_contact = False
		self.resultaten = []
		hoofd = wx.BoxSizer(wx.VERTICAL)
		helper = guiHelper.BoxSizerHelper(self, orientation=wx.VERTICAL)
		self.veld = helper.addLabeledControl(_("&Naam (typ een deel van de naam)"), wx.TextCtrl)
		self.veld.Bind(wx.EVT_TEXT, self.bij_tekst)
		if meerdere:
			self.lijst = helper.addLabeledControl(_("&Gevonden (spatie om aan te vinken)"), wx.CheckListBox, choices=[])
		else:
			self.lijst = helper.addLabeledControl(_("&Gevonden"), wx.ListBox, choices=[])
		self.lijst.SetMinSize((350, 180))
		self.lijst.Bind(wx.EVT_KEY_DOWN, self.bij_toets)
		if not meerdere:
			self.contact = helper.addItem(wx.CheckBox(self, label=_("Ook aan mijn &contacten toevoegen")))
			self.contact.SetValue(True)
		helper.addDialogDismissButtons(self.CreateButtonSizer(wx.OK | wx.CANCEL))
		self.Bind(wx.EVT_BUTTON, self.bij_ok, id=wx.ID_OK)
		hoofd.Add(helper.sizer, border=guiHelper.BORDER_FOR_DIALOGS, flag=wx.ALL)
		self.SetSizer(hoofd)
		hoofd.Fit(self)
		self.CentreOnScreen()
		self.veld.SetFocus()
		self._zoek_timer = wx.CallLater(400, self.zoek)
		self._zoek_timer.Stop()

	def bij_tekst(self, event):
		self._zoek_timer.Start(400)

	def zoek(self):
		q = self.veld.GetValue().strip()
		if not q:
			return
		v = self.plugin.verbinding
		if not v:
			ui.message(_("Je bent niet verbonden met de server"))
			return

		def werk():
			try:
				res = v.zoek(q)
			except Exception:
				res = None
			wx.CallAfter(self._toon, res)

		threading.Thread(target=werk, daemon=True).start()

	def _toon(self, res):
		if not self or res is None:
			return
		self.resultaten = [r["naam"] for r in res]
		self.lijst.SetItems(["%s, %s" % (r["naam"], _("online") if r["online"] else _("offline")) for r in res])
		if res:
			self.lijst.SetSelection(0)
			ui.message(_("%d gevonden") % len(res))
		else:
			ui.message(_("Niemand gevonden"))

	def bij_toets(self, event):
		if event.GetKeyCode() in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER) and not self.meerdere:
			self.bij_ok(None)
			return
		event.Skip()

	def bij_ok(self, event):
		if self.meerdere:
			self.gekozen_lijst = [self.resultaten[i] for i in self.lijst.GetCheckedItems()]
			if not self.gekozen_lijst:
				ui.message(_("Vink eerst iemand aan met de spatiebalk"))
				return
		else:
			sel = self.lijst.GetSelection()
			if sel == wx.NOT_FOUND or sel >= len(self.resultaten):
				ui.message(_("Zoek en kies eerst een persoon"))
				return
			self.gekozen = self.resultaten[sel]
			self.ook_contact = self.contact.GetValue()
		self.EndModal(wx.ID_OK)


# =====================================================================
# Inloggen
# =====================================================================

class InlogVenster(wx.Dialog):
	"""Inloggen (naam en wachtwoord). Met knoppen om een nieuw account te maken of je wachtwoord te herstellen."""

	def __init__(self, parent):
		super().__init__(parent, title=_("Patron Chat: inloggen"))
		self.resultaat = None
		self.stand = "inloggen"   # inloggen, nieuw, vergeten, code
		self.herstel_wie = ""
		hoofd = wx.BoxSizer(wx.VERTICAL)
		helper = guiHelper.BoxSizerHelper(self, orientation=wx.VERTICAL)
		self.uitleg = helper.addItem(wx.StaticText(self, label=""))
		self.uitleg.Wrap(450)
		self.naam_label = wx.StaticText(self, label=_("&Naam"))
		self.naam = wx.TextCtrl(self)
		self.naam.SetValue(conf()["naam"])
		self.ww_label = wx.StaticText(self, label=_("&Wachtwoord"))
		self.ww = wx.TextCtrl(self, style=wx.TE_PASSWORD)
		self.ww2_label = wx.StaticText(self, label=_("&Herhaal wachtwoord"))
		self.ww2 = wx.TextCtrl(self, style=wx.TE_PASSWORD)
		self.email_label = wx.StaticText(self, label=_("&E-mailadres (niet verplicht, nodig als je je wachtwoord vergeet)"))
		self.email = wx.TextCtrl(self)
		self.code_label = wx.StaticText(self, label=_("&Code uit de e-mail"))
		self.code = wx.TextCtrl(self)
		self.velden = []
		for label, veld in (
			(self.naam_label, self.naam), (self.code_label, self.code), (self.ww_label, self.ww),
			(self.ww2_label, self.ww2), (self.email_label, self.email),
		):
			rij = wx.BoxSizer(wx.VERTICAL)
			rij.Add(label)
			rij.Add(veld, flag=wx.EXPAND)
			veld.SetMinSize((300, -1))
			helper.addItem(rij)
			self.velden.append((rij, label, veld))
		knoppen = guiHelper.ButtonHelper(wx.HORIZONTAL)
		self.k_hoofd = knoppen.addButton(self, label=_("&Inloggen"))
		self.k_hoofd.Bind(wx.EVT_BUTTON, self.bij_hoofdknop)
		self.k_nieuw = knoppen.addButton(self, label=_("Nieuw &account maken..."))
		self.k_nieuw.Bind(wx.EVT_BUTTON, lambda e: self.zet_stand("nieuw"))
		self.k_vergeten = knoppen.addButton(self, label=_("Wachtwoord &vergeten..."))
		self.k_vergeten.Bind(wx.EVT_BUTTON, lambda e: self.zet_stand("vergeten"))
		self.k_terug = knoppen.addButton(self, label=_("&Terug naar inloggen"))
		self.k_terug.Bind(wx.EVT_BUTTON, lambda e: self.zet_stand("inloggen"))
		knoppen.addButton(self, id=wx.ID_CANCEL, label=_("Annuleren"))
		helper.addItem(knoppen)
		hoofd.Add(helper.sizer, border=guiHelper.BORDER_FOR_DIALOGS, flag=wx.ALL)
		self.SetSizer(hoofd)
		self.zet_stand("inloggen", stil=True)
		self.CentreOnScreen()
		(self.ww if self.naam.GetValue() else self.naam).SetFocus()

	def zet_stand(self, stand, stil=False):
		self.stand = stand
		zichtbaar = {
			"inloggen": (self.naam, self.ww),
			"nieuw": (self.naam, self.ww, self.ww2, self.email),
			"vergeten": (self.naam,),
			"code": (self.code, self.ww, self.ww2),
		}[stand]
		for rij, label, veld in self.velden:
			rij.ShowItems(veld in zichtbaar)
		titels = {
			"inloggen": _("Patron Chat: inloggen"),
			"nieuw": _("Patron Chat: nieuw account maken"),
			"vergeten": _("Patron Chat: wachtwoord vergeten"),
			"code": _("Patron Chat: nieuw wachtwoord kiezen"),
		}
		uitleg = {
			"inloggen": _("Vul je naam en wachtwoord in en kies Inloggen. Nog geen account? Kies Nieuw account maken."),
			"nieuw": _("Kies een naam en een wachtwoord van minstens 6 tekens, en typ het wachtwoord nog een keer. "
			           "Vul ook je e-mailadres in, dan kun je je wachtwoord herstellen als je het vergeet."),
			"vergeten": _("Vul je naam of je e-mailadres in en kies Code sturen. Je krijgt dan een e-mail met een code van 6 cijfers."),
			"code": _("Kijk in je e-mail. Vul de code van 6 cijfers in en kies een nieuw wachtwoord."),
		}
		self.SetTitle(titels[stand])
		self.uitleg.SetLabel(uitleg[stand])
		self.uitleg.Wrap(450)
		self.naam_label.SetLabel(_("&Naam of e-mailadres") if stand == "vergeten" else _("&Naam"))
		self.ww_label.SetLabel(_("Nieuw &wachtwoord") if stand == "code" else _("&Wachtwoord"))
		self.k_hoofd.SetLabel({
			"inloggen": _("&Inloggen"), "nieuw": _("Account &maken"),
			"vergeten": _("Code &sturen"), "code": _("Wachtwoord &opslaan"),
		}[stand])
		self.k_nieuw.Show(stand == "inloggen")
		self.k_vergeten.Show(stand == "inloggen")
		self.k_terug.Show(stand != "inloggen")
		self.k_hoofd.SetDefault()
		self.ww.SetValue("")
		self.ww2.SetValue("")
		self.Layout()
		self.GetSizer().Fit(self)
		if stil:
			return
		eerste = self.code if stand == "code" else (self.naam if stand != "inloggen" or not self.naam.GetValue() else self.ww)
		eerste.SetFocus()
		ui.message(self.uitleg.GetLabel())

	def bij_hoofdknop(self, event):
		naam = self.naam.GetValue().strip()
		ww = self.ww.GetValue()
		server = conf()["server"]
		if self.stand == "vergeten":
			if not naam:
				ui.message(_("Vul je naam of e-mailadres in"))
				self.naam.SetFocus()
				return
			self.herstel_wie = naam
			self._op_server(lambda: herstel_aanvragen(server, naam), self._code_verstuurd)
			return
		if self.stand == "code":
			code = "".join(c for c in self.code.GetValue() if c.isdigit())
			if len(code) != 6:
				ui.message(_("De code heeft 6 cijfers"))
				self.code.SetFocus()
				return
			if not self._wachtwoorden_goed(ww):
				return
			self._op_server(lambda: herstel_bevestigen(server, self.herstel_wie, code, ww), self._ingelogd)
			return
		if not naam or not ww:
			ui.message(_("Vul je naam en wachtwoord in"))
			(self.naam if not naam else self.ww).SetFocus()
			return
		if self.stand == "nieuw":
			if not self._wachtwoorden_goed(ww):
				return
			email = self.email.GetValue().strip()
			if email and ("@" not in email or "." not in email.split("@")[-1]):
				ui.message(_("Dit e-mailadres klopt niet"))
				self.email.SetFocus()
				return
			self._op_server(lambda: account(server, "registreren", naam, ww, email), self._ingelogd)
		else:
			self._op_server(lambda: account(server, "inloggen", naam, ww), self._ingelogd)

	def _wachtwoorden_goed(self, ww):
		if len(ww) < 6:
			ui.message(_("Het wachtwoord moet minstens 6 tekens hebben"))
			self.ww.SetFocus()
			return False
		if ww != self.ww2.GetValue():
			ui.message(_("De twee wachtwoorden zijn niet hetzelfde"))
			self.ww2.SetFocus()
			return False
		return True

	def _op_server(self, functie, bij_gelukt):
		ui.message(_("Even geduld..."))
		self.k_hoofd.Disable()

		def werk():
			try:
				res = functie()
				wx.CallAfter(self._klaar, res, None, bij_gelukt)
			except ServerFout as e:
				wx.CallAfter(self._klaar, None, e.melding, bij_gelukt)
			except Exception:
				wx.CallAfter(self._klaar, None, _("Kan de server niet bereiken. Controleer je internet."), bij_gelukt)

		threading.Thread(target=werk, daemon=True).start()

	def _klaar(self, res, fout, bij_gelukt):
		if not self:
			return
		self.k_hoofd.Enable()
		if fout:
			ui.message(fout)
			if self.stand in ("inloggen", "nieuw"):
				self.ww.SetFocus()
			elif self.stand == "code":
				self.code.SetFocus()
			else:
				self.naam.SetFocus()
			return
		bij_gelukt(res)

	def _code_verstuurd(self, res):
		self.zet_stand("code", stil=True)
		waar = res.get("email") if isinstance(res, dict) else ""
		melding = _("De code is gestuurd naar %s.") % waar if waar else _("De code is gestuurd.")
		ui.message(melding + " " + self.uitleg.GetLabel())
		self.code.SetValue("")
		self.code.SetFocus()

	def _ingelogd(self, res):
		self.resultaat = res
		self.EndModal(wx.ID_OK)


# =====================================================================
# Recente oproepen
# =====================================================================

def oproep_tekst(o):
	soorten = {
		("in", "gesprek"): _("Inkomend"), ("uit", "gesprek"): _("Uitgaand"), ("in", "gemist"): _("Gemist"),
		("in", "geweigerd"): _("Geweigerd"), ("uit", "niet_opgenomen"): _("Niet opgenomen"),
		("uit", "geweigerd"): _("Geweigerd door de ander"), ("uit", "gemist"): _("Niet opgenomen"),
	}
	tekst = "%s: %s, %s" % (soorten.get((o.get("richting"), o.get("soort")), _("Oproep")), o.get("naam", ""), tijd_tekst(o.get("tijd")))
	if o.get("duur"):
		tekst += ", %d:%02d" % (o["duur"] // 60, o["duur"] % 60)
	return tekst


class OproepenVenster(wx.Dialog):
	def __init__(self, parent, plugin):
		super().__init__(parent, title=_("Recente oproepen"))
		self.plugin = plugin
		hoofd = wx.BoxSizer(wx.VERTICAL)
		helper = guiHelper.BoxSizerHelper(self, orientation=wx.VERTICAL)
		self.oproepen = list(reversed(plugin.oproepen))
		self.lijst = helper.addLabeledControl(
			_("&Oproepen"), wx.ListBox, choices=[oproep_tekst(o) for o in self.oproepen] or [_("Nog geen oproepen")])
		self.lijst.SetMinSize((450, 250))
		self.lijst.SetSelection(0)
		self.lijst.Bind(wx.EVT_KEY_DOWN, self.bij_toets)
		knoppen = guiHelper.ButtonHelper(wx.HORIZONTAL)
		knoppen.addButton(self, label=_("&Terugbellen")).Bind(wx.EVT_BUTTON, self.bij_terugbellen)
		knoppen.addButton(self, label=_("Lijst &wissen")).Bind(wx.EVT_BUTTON, self.bij_wissen)
		knoppen.addButton(self, id=wx.ID_CLOSE, label=_("&Sluiten")).Bind(wx.EVT_BUTTON, lambda e: self.EndModal(wx.ID_CLOSE))
		helper.addItem(knoppen)
		hoofd.Add(helper.sizer, border=guiHelper.BORDER_FOR_DIALOGS, flag=wx.ALL)
		self.SetSizer(hoofd)
		hoofd.Fit(self)
		self.SetEscapeId(wx.ID_CLOSE)
		self.CentreOnScreen()
		self.lijst.SetFocus()

	def bij_toets(self, event):
		if event.GetKeyCode() in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
			self.bij_terugbellen(None)
			return
		event.Skip()

	def bij_terugbellen(self, event):
		sel = self.lijst.GetSelection()
		if not self.oproepen or sel == wx.NOT_FOUND:
			ui.message(_("Er is niemand om terug te bellen"))
			return
		naam = self.oproepen[sel]["naam"]
		self.EndModal(wx.ID_OK)
		wx.CallAfter(self.plugin.bel, naam)

	def bij_wissen(self, event):
		self.plugin.oproepen = []
		self.plugin.bewaar_oproepen()
		self.oproepen = []
		self.lijst.SetItems([_("Nog geen oproepen")])
		self.lijst.SetSelection(0)
		ui.message(_("Lijst gewist"))


# =====================================================================
# Instellingen
# =====================================================================

class ChatInstellingen(SettingsPanel):
	title = "Patron Chat"

	def makeSettings(self, settingsSizer):
		helper = guiHelper.BoxSizerHelper(self, sizer=settingsSizer)
		c = conf()
		self.status = helper.addItem(wx.StaticText(self, label=self._status_tekst()))
		rij = guiHelper.ButtonHelper(wx.HORIZONTAL)
		rij.addButton(self, label=_("&Inloggen of account maken...")).Bind(wx.EVT_BUTTON, self.bij_inloggen)
		rij.addButton(self, label=_("&Uitloggen")).Bind(wx.EVT_BUTTON, self.bij_uitloggen)
		rij.addButton(self, label=_("&Wachtwoord wijzigen...")).Bind(wx.EVT_BUTTON, self.bij_wachtwoord)
		rij.addButton(self, label=_("E-mai&ladres instellen...")).Bind(wx.EVT_BUTTON, self.bij_email)
		helper.addItem(rij)
		self.server = helper.addLabeledControl(_("&Serveradres"), wx.TextCtrl)
		self.server.SetValue(c["server"])

		def vinkje(label, sleutel):
			v = helper.addItem(wx.CheckBox(self, label=label))
			v.SetValue(c[sleutel])
			return v

		self.vinkjes = {
			"geluid": vinkje(_("&Geluid bij nieuw bericht"), "geluid"),
			"voorlezen": vinkje(_("Nieuwe berichten &meteen voorlezen"), "voorlezen"),
			"meldOnline": vinkje(_("Melden als een &contact online komt"), "meldOnline"),
			"meldTypen": vinkje(_("Melden als iemand aan het t&ypen is"), "meldTypen"),
			"spraakAutomatisch": vinkje(_("Spraakberichten &automatisch afspelen als ze binnenkomen"), "spraakAutomatisch"),
			"echoOnderdrukking": vinkje(_("&Echo-onderdrukking bij bellen (nodig met luidsprekers)"), "echoOnderdrukking"),
			"spraakVerbeteren": vinkje(_("Spraakberichten &verbeteren: ruis weg, duidelijker en luider"), "spraakVerbeteren"),
			"updates": vinkje(_("Automatisch zoeken naar u&pdates"), "updates"),
			"communityBuiten": vinkje(_("Berichten uit NVDA Community melden als het chatvenster &dicht is"), "communityBuiten"),
			"communityBinnen": vinkje(_("Berichten uit NVDA Community melden als het chatvenster &open is"), "communityBinnen"),
		}
		self.kwaliteit = helper.addLabeledControl(
			_("Geluids&kwaliteit bij bellen"), wx.Choice,
			choices=[_("Hoog, studio (gebruikt meer internet)"), _("Zuinig (voor langzaam internet)")],
		)
		self.kwaliteit.SetSelection(0 if c["belkwaliteit"] == "hoog" else 1)
		from .vertaling import TALEN
		self.talen = list(TALEN)
		self.taal = helper.addLabeledControl(
			_("&Taal van Patron Chat"), wx.Choice,
			choices=[_("Automatisch (zoals NVDA)"), "Nederlands", "English", "العربية"],
		)
		self.taal.SetSelection(self.talen.index(c["taal"]) if c["taal"] in self.talen else 0)
		from . import apparaten
		def met_auto(opnemen):
			alles = apparaten.lijst(opnemen)
			auto = apparaten.automatisch(opnemen, alles)
			auto_naam = next((x[1] for x in alles if x[0] == auto), "")
			label = _("Automatisch, nu: %s") % auto_naam if auto_naam else _("Automatisch (headset als die er is)")
			return [("", label)] + [(x[0], x[1]) for x in alles]
		self.mics = met_auto(True)
		self.spks = met_auto(False)
		# Alleen een keuze laten zien als er echt meer dan één is
		self.microfoon = self.luidspreker = None
		if len(self.mics) > 2:
			self.microfoon = helper.addLabeledControl(
				_("Microfoon voor gesprekken en spraakberichten (&J)"), wx.Choice, choices=[n for _i, n in self.mics])
			ids = [i for i, _n in self.mics]
			self.microfoon.SetSelection(ids.index(c["microfoon"]) if c["microfoon"] in ids else 0)
		if len(self.spks) > 2:
			self.luidspreker = helper.addLabeledControl(
				_("Luidspreker of koptelefoon voor gesprekken (&Z)"), wx.Choice, choices=[n for _i, n in self.spks])
			ids = [i for i, _n in self.spks]
			self.luidspreker.SetSelection(ids.index(c["luidspreker"]) if c["luidspreker"] in ids else 0)
		self.snelheid = helper.addLabeledControl(
			_("Afspeelsnel&heid van spraakberichten"), wx.Choice, choices=[snelheid_tekst(x) for x in SNELHEDEN])
		self.snelheid.SetSelection(SNELHEDEN.index(c["snelheid"]) if c["snelheid"] in SNELHEDEN else 0)
		from .geluid import effect
		self._effect = effect
		BELTONEN = [
			("marimba", _("El Patron (standaard)")), ("kristal", _("Kristal")), ("harp", _("Gouden harp")),
			("piano", _("Lounge piano")), ("kalimba", _("Kalimba")),
		]
		GESPREKSTONEN = [
			("klassiek", _("Bazig (standaard)")), ("kristal", _("Kristal")), ("marimba", _("Marimba")),
			("zacht", _("Zacht")),
		]
		self.beltonen = [k for k, _l in BELTONEN]
		# Met de pijltjes door de lijst gaan speelt elke beltoon meteen af (voorbeeld).
		self.beltoon = helper.addLabeledControl(
			_("&Beltoon (met de pijltjes hoor je meteen een voorbeeld)"), wx.Choice, choices=[l for _k, l in BELTONEN])
		self.beltoon.SetSelection(self.beltonen.index(c["beltoon"]) if c["beltoon"] in self.beltonen else 0)
		self.beltoon.Bind(wx.EVT_CHOICE, lambda e: self._luister("beltoon_" + self.beltonen[self.beltoon.GetSelection()]))
		self.tonensets = [k for k, _l in GESPREKSTONEN]
		self.gesprekstonen = helper.addLabeledControl(
			_("Gesp&rekstonen (gaat over, verbonden, opgehangen; met de pijltjes hoor je een voorbeeld)"), wx.Choice,
			choices=[l for _k, l in GESPREKSTONEN])
		self.gesprekstonen.SetSelection(self.tonensets.index(c["gesprekstonen"]) if c["gesprekstonen"] in self.tonensets else 0)
		self.gesprekstonen.Bind(wx.EVT_CHOICE, lambda e: self._luister_set(self.tonensets[self.gesprekstonen.GetSelection()]))
		voorbeeld = guiHelper.ButtonHelper(wx.HORIZONTAL)
		voorbeeld.addButton(self, label=_("Beltoon a&fspelen")).Bind(
			wx.EVT_BUTTON, lambda e: self._luister("beltoon_" + self.beltonen[max(0, self.beltoon.GetSelection())]))
		voorbeeld.addButton(self, label=_("Gesprekstonen afspele&n")).Bind(
			wx.EVT_BUTTON, lambda e: self._luister_set(self.tonensets[max(0, self.gesprekstonen.GetSelection())]))
		helper.addItem(voorbeeld)

	def _luister(self, naam):
		self._effect(naam, letterlijk=True)

	def _luister_set(self, setnaam):
		self._effect("gaat_over_" + setnaam, letterlijk=True)
		wx.CallLater(1300, self._effect, "verbonden_" + setnaam, letterlijk=True)
		wx.CallLater(2300, self._effect, "opgehangen_" + setnaam, letterlijk=True)

	def _status_tekst(self):
		c = conf()
		return _("Ingelogd als %s") % c["naam"] if c["token"] else _("Niet ingelogd")

	def bij_inloggen(self, event):
		if GlobalPlugin.huidige:
			GlobalPlugin.huidige.toon_inloggen(self)
			self.status.SetLabel(self._status_tekst())

	def bij_uitloggen(self, event):
		if GlobalPlugin.huidige:
			GlobalPlugin.huidige.uitloggen()
			self.status.SetLabel(self._status_tekst())

	def bij_wachtwoord(self, event):
		if GlobalPlugin.huidige:
			GlobalPlugin.huidige.wachtwoord_wijzigen(self)

	def bij_email(self, event):
		GlobalPlugin.huidige.email_instellen(self)

	def onSave(self):
		c = conf()
		oude_server = c["server"]
		c["server"] = self.server.GetValue().strip() or STANDAARD_SERVER
		for sleutel, v in self.vinkjes.items():
			c[sleutel] = v.GetValue()
		c["belkwaliteit"] = "hoog" if self.kwaliteit.GetSelection() == 0 else "zuinig"
		nieuwe_taal = self.talen[max(0, self.taal.GetSelection())]
		if nieuwe_taal != c["taal"]:
			c["taal"] = nieuwe_taal
			from .vertaling import herlaad
			herlaad()
			wx.CallLater(500, ui.message, _("Taal van Patron Chat gewijzigd. Vensters die je nu opent, zijn in de nieuwe taal. "
			                                "Herstart NVDA om het overal te zien."))
		c["snelheid"] = SNELHEDEN[max(0, self.snelheid.GetSelection())]
		if self.microfoon:
			c["microfoon"] = self.mics[max(0, self.microfoon.GetSelection())][0]
		if self.luidspreker:
			c["luidspreker"] = self.spks[max(0, self.luidspreker.GetSelection())][0]
		if GlobalPlugin.huidige:
			GlobalPlugin.huidige.speler.zet_snelheid(float(c["snelheid"]))
		c["beltoon"] = self.beltonen[max(0, self.beltoon.GetSelection())]
		c["gesprekstonen"] = self.tonensets[max(0, self.gesprekstonen.GetSelection())]
		if oude_server != c["server"] and GlobalPlugin.huidige:
			GlobalPlugin.huidige.uitloggen(stil=True)


# =====================================================================
# Plugin
# =====================================================================

class GlobalPlugin(globalPluginHandler.GlobalPlugin):
	huidige = None

	def __init__(self):
		super().__init__()
		GlobalPlugin.huidige = self
		self.verbinding = None
		self.venster = None
		self.opslag = None
		self.recorder = Recorder()
		self.speler = Speler()
		try:
			self.speler.snelheid = float(conf()["snelheid"])
		except ValueError:
			pass
		self.groepsgesprekken = {}  # groep_id -> namen van wie erin zit
		self.gesprek = None
		self._bewaarde_spraakstand = None
		self.contacten = {}
		self.geblokkeerd = set()
		self.groepen = {}
		self.online = set()
		self.niet_storen = set()
		self._offline_sinds = {}
		self._online_gemeld = {}
		self.namen = {}
		self._typen_gemeld = {}
		self._update_gevraagd = False
		self._update_timer = None
		self.oproepen = []
		NVDASettingsDialog.categoryClasses.append(ChatInstellingen)
		self._bewaar_timer = wx.PyTimer(self._bewaar)
		self._bewaar_timer.Start(5000)
		# Pas na een paar seconden starten: zo heeft NVDA eerst de tijd om zelf rustig op te starten
		# (geen haperingen of 'opnieuw opstarten' meer nodig).
		wx.CallLater(2500, self._start_later)
		if conf()["updates"]:
			wx.CallLater(30000, self.zoek_update)
			self._update_timer = wx.PyTimer(self.zoek_update)
			self._update_timer.Start(6 * 3600 * 1000)

	def _start_later(self):
		if GlobalPlugin.huidige is not self:
			return  # NVDA is intussen al afgesloten of opnieuw gestart
		try:
			self.oproepen = self._laad_oproepen()
		except Exception:
			log.warning("Patron Chat: oproepen laden mislukt", exc_info=True)
		try:
			self.verbind()
		except Exception:
			log.error("Patron Chat: verbinden bij het starten mislukt", exc_info=True)
		threading.Thread(target=self._ruim_oude_spraak_op, daemon=True).start()

	def _bewaar(self):
		if self.opslag:
			self.opslag.bewaar()

	def terminate(self):
		try:
			NVDASettingsDialog.categoryClasses.remove(ChatInstellingen)
		except ValueError:
			pass
		if self.gesprek:
			try:
				self.gesprek.ophangen()
			except Exception:
				pass
		self.spraak_terug()
		try:
			self.recorder.annuleer()
			self.speler.stop()
		except Exception:
			pass
		if self.verbinding:
			self.verbinding.stop()
		self._bewaar()
		self._bewaar_timer.Stop()
		if self._update_timer:
			self._update_timer.Stop()
		GlobalPlugin.huidige = None

	# ---------------------------------------------------------------- account
	def verbind(self):
		if self.verbinding:
			self.verbinding.stop()
			self.verbinding = None
		c = conf()
		if not c["token"]:
			return
		self._bewaar()
		self.opslag = Opslag(globalVars.appArgs.configPath, c["naam"])
		opslag = self.opslag
		self.verbinding = Verbinding(
			c["server"], c["token"], c["naam"], opslag.laatste_id,
			bij_berichten=lambda l, a: wx.CallAfter(self.bij_berichten, l, a),
			bij_gebeurtenis=lambda e: wx.CallAfter(self.bij_gebeurtenis, e),
			bij_status=lambda t: wx.CallAfter(ui.message, t),
			bij_uitgelogd=lambda: wx.CallAfter(self.bij_uitgelogd),
			bij_cursor=opslag.zet_cursor,
			bij_overzicht=lambda o: wx.CallAfter(self.zet_overzicht, o),
		)
		self.verbinding.zichtbaar = bool(self.venster)
		self.verbinding.niet_storen = bool(c["nietStoren"])
		self.verbinding.start()

	def zet_aanwezig(self, zichtbaar):
		"""Online als het chatvenster open is, offline als het dicht is."""
		v = self.verbinding
		if v:
			v.zichtbaar = zichtbaar
			threading.Thread(target=self._stil, args=(v.aanwezig, zichtbaar), daemon=True).start()

	def toon_inloggen(self, parent=None):
		dlg = InlogVenster(parent or gui.mainFrame)
		if dlg.ShowModal() == wx.ID_OK and dlg.resultaat:
			c = conf()
			c["token"] = dlg.resultaat["token"]
			c["naam"] = dlg.resultaat["naam"]
			ui.message(_("Ingelogd als %s. Druk op NVDA+Shift+M om het chatvenster te openen.") % c["naam"])
			self.verbind()
		dlg.Destroy()

	def uitloggen(self, stil=False):
		v = self.verbinding
		if v:
			v.stop()
			threading.Thread(target=v.uitloggen, daemon=True).start()
		self.verbinding = None
		conf()["token"] = ""
		self._bewaar()
		if self.venster:
			self.venster.Close()
		if not stil:
			ui.message(_("Uitgelogd"))

	def bij_uitgelogd(self):
		conf()["token"] = ""
		self.verbinding = None
		ui.message(_("Patron Chat: je bent uitgelogd. Druk op NVDA+Shift+M om opnieuw in te loggen."))

	def wachtwoord_wijzigen(self, parent):
		if not self.verbinding:
			ui.message(_("Log eerst in"))
			return
		oud = wx.GetPasswordFromUser(_("Huidig wachtwoord"), _("Wachtwoord wijzigen"), parent=parent)
		if not oud:
			return
		nieuw = wx.GetPasswordFromUser(_("Nieuw wachtwoord (minstens 6 tekens)"), _("Wachtwoord wijzigen"), parent=parent)
		if not nieuw:
			return
		if nieuw != wx.GetPasswordFromUser(_("Herhaal het nieuwe wachtwoord"), _("Wachtwoord wijzigen"), parent=parent):
			ui.message(_("De twee wachtwoorden zijn niet hetzelfde"))
			return
		self._op_achtergrond(lambda v: v.wachtwoord(oud, nieuw), _("Wachtwoord gewijzigd. Je andere apparaten zijn uitgelogd."))

	def email_instellen(self, parent):
		if not self.verbinding:
			ui.message(_("Log eerst in"))
			return
		v = self.verbinding

		def haal():
			try:
				return v.overzicht().get("email", "")
			except Exception:
				return ""

		huidig = haal()
		email = wx.GetTextFromUser(
			_("Je e-mailadres. Daar krijg je een code als je je wachtwoord vergeet. Laat leeg om het te verwijderen."),
			_("E-mailadres instellen"), default_value=huidig, parent=parent)
		email = email.strip()
		if email == huidig:
			return
		ww = wx.GetPasswordFromUser(_("Typ ter controle je wachtwoord"), _("E-mailadres instellen"), parent=parent)
		if not ww:
			return
		self._op_achtergrond(lambda v: v.zet_email(ww, email),
		                     _("E-mailadres opgeslagen") if email else _("E-mailadres verwijderd"))

	# ---------------------------------------------------------------- overzicht
	def zet_overzicht(self, o):
		self.contacten = {c["naam"].lower(): c["favoriet"] for c in o.get("contacten", [])}
		for c in o.get("contacten", []):
			self.namen[c["naam"].lower()] = c["naam"]
		self.geblokkeerd = {n.lower() for n in o.get("geblokkeerd", [])}
		for n in o.get("geblokkeerd", []):
			self.namen[n.lower()] = n
		self.groepen = {g["id"]: g for g in o.get("groepen", [])}
		self.online = {n.lower() for n in o.get("online", [])} | {c["naam"].lower() for c in o.get("contacten", []) if c["online"]}
		self.niet_storen = {n.lower() for n in o.get("niet_storen", [])}
		for n in o.get("online", []):
			self.namen[n.lower()] = n
		if self.opslag:
			for gid, g in self.groepen.items():
				self.opslag.chat("groep:" + gid, g["naam"])
		if self.venster:
			self.venster.vul_chats()

	def ververs_overzicht(self):
		if self.verbinding:
			self._op_achtergrond(lambda v: v.overzicht(), None, na=self.zet_overzicht, stil=True)

	def _op_achtergrond(self, functie, melding, na=None, stil=False):
		"""Voert een serververzoek uit in de achtergrond en meldt het resultaat."""
		v = self.verbinding
		if not v:
			if not stil:
				ui.message(_("Je bent niet verbonden met de server"))
			return

		def werk():
			try:
				res = functie(v)
				if na:
					wx.CallAfter(na, res)
				if melding:
					wx.CallAfter(ui.message, melding)
			except ServerFout as e:
				if not stil:
					wx.CallAfter(ui.message, e.melding)
			except Exception:
				log.debugWarning("Patron Chat: verzoek mislukt", exc_info=True)
				if not stil:
					wx.CallAfter(ui.message, _("Geen verbinding met de server"))

		threading.Thread(target=werk, daemon=True).start()

	def weergavenaam(self, sleutel):
		if sleutel == "*":
			return _("NVDA Community")
		if sleutel == "apparaten":
			return _("Mijn telefoon")
		if sleutel.startswith("groep:"):
			g = self.groepen.get(sleutel[6:])
			if g:
				return g["naam"]
		if sleutel in self.namen:
			return self.namen[sleutel]
		c = self.opslag.chats.get(sleutel) if self.opslag else None
		return c["naam"] if c else sleutel

	def telefoonlink(self):
		return conf()["server"].rstrip("/") + "/telefoon"

	def telefoonlink_kopieren(self, uitleg=False):
		"""Zet de link voor de telefoonpagina op het klembord."""
		link = self.telefoonlink()
		gelukt = False
		try:
			import api
			gelukt = bool(api.copyToClip(link))
		except Exception:
			if wx.TheClipboard.Open():
				try:
					gelukt = wx.TheClipboard.SetData(wx.TextDataObject(link))
				finally:
					wx.TheClipboard.Close()
		tekst = (_("Link gekopieerd: %s.") if gelukt else _("Link: %s.")) % link
		if uitleg:
			tekst += " " + _("Open deze link op je telefoon, log in met je naam en wachtwoord en zet de pagina als bladwijzer. "
			                 "Bestanden die je daar kiest, komen hier binnen in de chat Mijn telefoon. "
			                 "Stuur je in die chat een bestand vanaf de pc, dan kun je het op je telefoon downloaden.")
		ui.message(tekst)

	MAX_VAST = 5

	def vastgemaakt(self):
		return [str(x) for x in conf()["vastgemaakt"]]

	def maak_vast(self, sleutel, vast):
		lijst = self.vastgemaakt()
		naam = self.weergavenaam(sleutel)
		if vast:
			if sleutel in lijst:
				return
			if len(lijst) >= self.MAX_VAST:
				ui.message(_("Je kunt maximaal %d chats vastmaken. Maak eerst een andere chat los.") % self.MAX_VAST)
				return
			lijst.append(sleutel)
			ui.message(_("%s is vastgemaakt bovenaan") % naam)
		else:
			if sleutel not in lijst:
				return
			lijst.remove(sleutel)
			ui.message(_("%s is losgemaakt") % naam)
		conf()["vastgemaakt"] = lijst
		if self.venster:
			self.venster.vul_chats()

	def chat_overzicht(self):
		if not self.opslag:
			return []
		sleutels = set(self.opslag.chats) | {"*", "apparaten"} | set(self.contacten) | {"groep:" + g for g in self.groepen} | self.geblokkeerd
		items = []
		for s in sleutels:
			if s.startswith("groep:") and s[6:] not in self.groepen:
				continue
			c = self.opslag.chats.get(s, {})
			naam = self.weergavenaam(s)
			soort = chat_soort(s)
			if soort == "groep":
				delen = [_("groep %s") % naam]
				if s[6:] in conf()["gedempteGroepen"]:
					delen.append(_("gedempt"))
				if self.groepsgesprekken.get(s[6:]):
					delen.append(_("groepsgesprek bezig met %d") % len(self.groepsgesprekken[s[6:]]))
			elif soort == "iedereen":
				delen = [_("NVDA Community (openbaar)")]
			elif soort == "apparaten":
				delen = [_("Mijn telefoon (bestanden delen tussen telefoon en pc)")]
			else:
				delen = [(_("favoriet") + " " if self.contacten.get(s) else "") + naam]
				if s in self.geblokkeerd:
					delen.append(_("geblokkeerd"))
				else:
					delen.append(_("online") if s in self.online else _("offline"))
					if s in self.niet_storen:
						delen.append(_("niet storen"))
			vast = self.vastgemaakt()
			if s in vast:
				delen.insert(0, _("vastgemaakt"))
			if c.get("ongelezen"):
				delen.append(_("%d ongelezen") % c["ongelezen"])
			berichten = c.get("berichten") or []
			voorbeeld, tijd = "", ""
			if berichten:
				laatste = berichten[-1]
				voorbeeld = (_("ik") + ": " if laatste.get("eigen") else "") + inhoud_tekst(laatste)[:60]
				delen.append(voorbeeld)
				tijd = tijd_tekst(laatste.get("tijd"))
			elif soort == "groep":
				voorbeeld = _("Groep")
			elif soort == "apparaten":
				voorbeeld = _("Bestanden delen tussen telefoon en pc")
			if s in self.niet_storen and soort == "persoon":
				voorbeeld = _("niet storen") + " · " + voorbeeld
			if self.chat_stil(s):
				voorbeeld = "🔕 " + voorbeeld
			items.append({
				"voorbeeld": voorbeeld, "tijd": tijd, "ongelezen": c.get("ongelezen") or 0,
				"online": soort == "persoon" and s in self.online, "vast": s in vast,
				"letters": {"*": "NC", "apparaten": "PC"}.get(s, ""),
				"sleutel": s, "naam": naam, "tekst": ", ".join(delen),
				# Vastgemaakte chats bovenaan (in volgorde van vastmaken), daarna de meest recente chat eerst
				"volgorde": (vast.index(s) if s in vast else len(vast), -(c.get("laatst") or 0), naam.lower()),
			})
		items.sort(key=lambda i: i["volgorde"])
		return items

	def chat_bekeken(self, sleutel):
		if not self.opslag or not self.venster or not self.venster.IsActive():
			return
		c = self.opslag.chats.get(sleutel)
		if not c:
			return
		if c.get("ongelezen"):
			self.opslag.markeer_gelezen(sleutel)
			self.venster.vul_chats()
		if chat_soort(sleutel) == "persoon" and self.verbinding:
			hoogste = max((b.get("id") or 0 for b in c["berichten"] if not b.get("eigen")), default=0)
			if hoogste > c.get("gelezen_verstuurd", 0):
				c["gelezen_verstuurd"] = hoogste
				v = self.verbinding
				threading.Thread(target=self._stil, args=(v.gelezen, sleutel, hoogste), daemon=True).start()

	@staticmethod
	def _stil(functie, *args):
		try:
			functie(*args)
		except Exception:
			pass

	# ---------------------------------------------------------------- berichten ontvangen
	def bij_berichten(self, lijst, achterstand):
		if not self.opslag or not self.verbinding:
			return
		eigen = self.verbinding.naam.lower()
		per_chat = {}
		laatste_melding = None
		c = conf()
		venster_open = bool(self.venster and self.venster.IsActive())
		community_melden = c["communityBinnen"] if venster_open else c["communityBuiten"]
		gedempt = set(c["gedempteGroepen"])
		stille_chats = set(c["gedempteChats"])
		mijn_naam = self.verbinding.naam
		for b in lijst:
			sleutel = chat_van_bericht(b, eigen)
			if sleutel == "apparaten":
				if b.get("apparaat") == "telefoon":
					b["van"] = _("Telefoon")
				else:
					b["eigen"] = True  # vanaf (een) laptop gestuurd
			if sleutel == "apparaten":
				naam = _("Mijn telefoon")
			elif sleutel == "*":
				naam = _("NVDA Community")
			elif sleutel.startswith("groep:"):
				naam = b.get("groep_naam") or self.weergavenaam(sleutel)
			else:
				naam = b.get("van", sleutel)
				if sleutel != "apparaten":
					self.namen[sleutel] = naam
			open_ = bool(self.venster and self.venster.is_open(sleutel))
			if not self.opslag.voeg_toe(sleutel, b, naam, ongelezen=not open_ and b.get("soort") != "info"):
				continue
			if self.venster:
				self.venster.nieuw_bericht(sleutel, b)
			if b.get("soort") == "info" or b.get("eigen"):
				continue
			if sleutel == "*" and not community_melden and not open_:
				continue  # stil bewaren: niet laten horen
			genoemd = sleutel.startswith("groep:") and noemt_mij(b, mijn_naam)
			if genoemd:
				b["genoemd"] = True
			if sleutel.startswith("groep:") and sleutel[6:] in gedempt and not genoemd and not open_:
				continue  # gedempte groep: alleen bij @vermelding melden
			if sleutel in stille_chats and not open_:
				continue  # niet storen voor deze chat
			per_chat[sleutel] = per_chat.get(sleutel, 0) + 1
			laatste_melding = (sleutel, b, open_)
		if self.venster:
			self.venster.vul_chats()
			if self.venster.huidige:
				self.chat_bekeken(self.venster.huidige)
		if not per_chat:
			return
		if c["nietStoren"]:
			# Niet storen: geen geluid en niet voorlezen. Alleen de chat die je nu open hebt, wordt voorgelezen.
			sleutel, b, open_ = laatste_melding
			if open_ and c["voorlezen"]:
				ui.message("%s: %s" % (b.get("van", ""), inhoud_tekst(b)))
			return
		if achterstand and sum(per_chat.values()) > 1:
			if c["geluid"]:
				effect("bericht")
			delen = [_("%(aantal)d van %(naam)s") % {"aantal": n, "naam": self.weergavenaam(s)} for s, n in per_chat.items()]
			ui.message(_("Patron Chat: je hebt %(aantal)d nieuwe berichten: %(details)s") % {
				"aantal": sum(per_chat.values()), "details": ", ".join(delen)})
			return
		sleutel, b, open_ = laatste_melding
		if c["geluid"]:
			if b.get("genoemd") and not open_:
				effect("vermelding")
			elif b.get("soort") == "bestand":
				effect("bestand")
			elif b.get("soort") == "spraak":
				effect("spraak")
			elif open_:
				effect("bericht_hier")
			elif sleutel == "*":
				effect("community")
			else:
				effect("bericht")
		if b.get("soort") == "spraak" and c["spraakAutomatisch"]:
			if c["voorlezen"]:
				ui.message(_("Spraakbericht van %s") % b.get("van", ""))
			self.spraak_afspelen(b, stil=True)
			return
		if b.get("genoemd") and not open_:
			ui.message(_("%(van)s noemt je in %(groep)s: %(tekst)s") % {"van": b.get("van", ""), "groep": self.weergavenaam(sleutel), "tekst": inhoud_tekst(b)})
			return
		if not c["voorlezen"]:
			return
		if open_:
			ui.message("%s: %s" % (b.get("van", ""), inhoud_tekst(b)))
		elif chat_soort(sleutel) == "groep":
			ui.message(_("%(van)s in %(groep)s: %(tekst)s") % {"van": b.get("van", ""), "groep": self.weergavenaam(sleutel), "tekst": inhoud_tekst(b)})
		elif sleutel == "*":
			ui.message(_("%(van)s in NVDA Community: %(tekst)s") % {"van": b.get("van", ""), "tekst": inhoud_tekst(b)})
		else:
			ui.message(_("Bericht van %(van)s: %(tekst)s") % {"van": b.get("van", ""), "tekst": inhoud_tekst(b)})

	def bij_gebeurtenis(self, e):
		soort = e.get("soort")
		c = conf()
		if soort == "oproep":
			if c["nietStoren"]:
				# Niet storen staat aan (de server wist het nog niet): stil weigeren en als gemist bewaren
				gid = e.get("gesprek_id")
				v = self.verbinding
				if v and gid:
					threading.Thread(target=self._stil, args=(lambda: v.ophangen(gid, "gemist"),), daemon=True).start()
				self.gemiste_oproep(e.get("van", ""))
			else:
				self.inkomend_gesprek(e.get("van", ""), e.get("gesprek_id"))
		elif soort == "gemiste_oproep":
			self.gemiste_oproep(e.get("van", ""))
		elif soort == "gesprek":
			if self.gesprek and self.gesprek.gesprek_id == e.get("gesprek_id"):
				self.gesprek.gebeurtenis(e.get("gebeurtenis"))
		elif soort == "typen":
			van = e.get("van", "")
			sleutel = e.get("chat") or van.lower()
			nu = time.time()
			if c["meldTypen"] and not c["nietStoren"] and self.venster and self.venster.is_open(sleutel) and nu - self._typen_gemeld.get(van, 0) > 10:
				self._typen_gemeld[van] = nu
				ui.message(_("%s typt...") % van)
		elif soort == "ontvangen":
			sleutel = (e.get("door") or "").lower()
			if self.opslag and self.opslag.eigen_ontvangen_tot(sleutel, e.get("tot_id", 0)):
				if self.venster and self.venster.huidige == sleutel:
					self.venster.ververs_berichten()
		elif soort == "gelezen":
			door = e.get("door", "")
			sleutel = door.lower()
			if self.opslag and self.opslag.eigen_gelezen_tot(sleutel, e.get("tot_id", 0)):
				if self.venster and self.venster.huidige == sleutel:
					self.venster.ververs_berichten()
					if self.venster.is_open(sleutel):
						ui.message(_("%s heeft je bericht gelezen") % door)
		elif soort in ("online", "offline"):
			naam = e.get("naam", "")
			nk = naam.lower()
			self.namen[nk] = naam
			if soort == "online":
				nieuw = nk not in self.online
				self.online.add(nk)
				# Niet te vaak: alleen als iemand minstens 10 minuten weg was, en hoogstens één keer per uur per persoon.
				# (Iemand die even het chatvenster dicht en weer open doet, wordt niet opnieuw gemeld.)
				nu = time.time()
				lang_weg = nu - self._offline_sinds.get(nk, 0) >= 600
				niet_net_gemeld = nu - self._online_gemeld.get(nk, 0) >= 3600
				if nieuw and lang_weg and niet_net_gemeld and c["meldOnline"] and not c["nietStoren"] and nk in self.contacten:
					self._online_gemeld[nk] = nu
					if c["geluid"]:
						effect("online")
					ui.message(_("%s is online") % naam)
			else:
				if nk in self.online:
					self._offline_sinds[nk] = time.time()
				self.online.discard(nk)
				self.niet_storen.discard(nk)
			if self.venster:
				self.venster.vul_chats()
		elif soort == "niet_storen":
			# Iemand zet niet storen aan of uit: de status in de lijst meteen bijwerken
			nk = (e.get("naam") or "").lower()
			if e.get("aan"):
				self.niet_storen.add(nk)
			else:
				self.niet_storen.discard(nk)
			if self.venster:
				self.venster.vul_chats()
		elif soort == "groepen_gewijzigd":
			self.ververs_overzicht()
		elif soort == "bericht_gewijzigd":
			self._bericht_gewijzigd(e)
		elif soort == "groepsoproep":
			self.inkomend_groepsgesprek(e.get("groep", ""), e.get("groep_naam") or self.weergavenaam("groep:" + e.get("groep", "")), e.get("van", ""))
		elif soort == "groepsgesprek":
			gid = e.get("groep", "")
			if e.get("deelnemers"):
				self.groepsgesprekken[gid] = e["deelnemers"]
			else:
				self.groepsgesprekken.pop(gid, None)
			g = self.gesprek
			if isinstance(g, GroepsgesprekVenster) and g.groep_id == gid:
				g.groep_gewijzigd(e.get("deelnemers") or [])
			if self.venster:
				self.venster.vul_chats()

	# ---------------------------------------------------------------- versturen
	def _eigen(self, chat, b, melding):
		b.update({"eigen": True, "van": self.verbinding.naam if self.verbinding else "", "aan": chat})
		b.setdefault("tijd", int(time.time()))
		if self.opslag:
			self.opslag.voeg_toe(chat, b, self.weergavenaam(chat))
		if self.venster:
			self.venster.nieuw_bericht(chat, b)
			self.venster.vul_chats()
		if conf()["geluid"]:
			effect("verstuurd")
		if melding:
			ui.message(melding)

	def versturen(self, tekst, chat, antwoord=None):
		v = self.verbinding
		if not v:
			ui.message(_("Je bent niet verbonden met de server"))
			return

		def werk():
			try:
				res = v.versturen(tekst, chat, antwoord.get("id") if antwoord else None)
				melding = _("Verstuurd")
				if chat_soort(chat) == "persoon" and not res.get("bereikbaar", res.get("online")):
					melding = _("Verstuurd. %s is offline en krijgt het bericht later.") % self.weergavenaam(chat)
				elif res.get("niet_storen"):
					melding = _("Verstuurd. %s heeft niet storen aan en krijgt het bericht zonder melding.") % self.weergavenaam(chat)
				b = {"id": res.get("id"), "soort": "bericht", "tekst": tekst}
				if antwoord:
					b.update({"antwoord_op": antwoord.get("id"), "antwoord_van": antwoord.get("van", ""),
					          "antwoord_tekst": inhoud_tekst(antwoord)[:120], "antwoord_soort": antwoord.get("soort")})
				wx.CallAfter(self._eigen, chat, b, melding)
			except ServerFout as e:
				wx.CallAfter(ui.message, _("Niet verstuurd: %s") % e.melding)
			except Exception:
				wx.CallAfter(ui.message, _("Niet verstuurd: geen verbinding met de server"))

		threading.Thread(target=werk, daemon=True).start()

	def bericht_bewerken(self, b, tekst):
		v = self.verbinding
		if not v:
			ui.message(_("Je bent niet verbonden met de server"))
			return

		def werk():
			try:
				v.bewerken(b["id"], tekst)
				wx.CallAfter(self._bericht_gewijzigd, {"id": b["id"], "tekst": tekst, "bewerkt": True}, _("Aangepast"))
			except ServerFout as e:
				wx.CallAfter(ui.message, _("Niet gelukt: %s") % e.melding)
			except Exception:
				wx.CallAfter(ui.message, _("Niet gelukt: geen verbinding met de server"))

		threading.Thread(target=werk, daemon=True).start()

	def bericht_verwijderen(self, b):
		v = self.verbinding
		if not v:
			ui.message(_("Je bent niet verbonden met de server"))
			return

		def werk():
			try:
				v.verwijderen(b["id"])
				wx.CallAfter(self._bericht_gewijzigd, {"id": b["id"], "verwijderd": True}, _("Verwijderd voor iedereen"))
			except ServerFout as e:
				wx.CallAfter(ui.message, _("Niet gelukt: %s") % e.melding)
			except Exception:
				wx.CallAfter(ui.message, _("Niet gelukt: geen verbinding met de server"))

		threading.Thread(target=werk, daemon=True).start()

	def _bericht_gewijzigd(self, e, melding=None):
		"""Een bericht is aangepast of verwijderd (door jou of door de ander)."""
		if not self.opslag:
			return
		bid = e.get("id")
		sleutel, b = self.opslag.zoek_bericht(bid)
		if not b:
			return
		self.opslag.wijzig_bericht(bid, tekst=e.get("tekst"), verwijderd=bool(e.get("verwijderd")), bewerkt=bool(e.get("bewerkt")))
		if self.venster and self.venster.huidige == sleutel:
			self.venster.ververs_bericht(b)
		if melding:
			ui.message(melding)
		elif self.venster and self.venster.is_open(sleutel) and not conf()["nietStoren"]:
			if e.get("verwijderd"):
				ui.message(_("%s heeft een bericht verwijderd") % (b.get("van") or ""))
			else:
				ui.message(_("%(van)s heeft een bericht aangepast: %(tekst)s") % {"van": b.get("van", ""), "tekst": e.get("tekst", "")})

	def zet_snelheid(self, sn):
		conf()["snelheid"] = sn
		self.speler.zet_snelheid(float(sn))
		ui.message(_("Afspeelsnelheid %s") % snelheid_tekst(sn))

	def wissel_snelheid(self):
		"""Ctrl+S: normaal, 1,5x, 2x en weer normaal (zoals bij WhatsApp)."""
		rondje = ["1.0", "1.5", "2.0"]
		nu = conf()["snelheid"]
		volgende = rondje[(rondje.index(nu) + 1) % len(rondje)] if nu in rondje else "1.0"
		self.zet_snelheid(volgende)

	def chat_stil(self, sleutel):
		"""Staat niet storen aan voor deze ene chat (of is de groep gedempt)?"""
		if sleutel.startswith("groep:"):
			return sleutel[6:] in conf()["gedempteGroepen"]
		return sleutel in conf()["gedempteChats"]

	def zet_chat_stil(self, sleutel, aan):
		if sleutel.startswith("groep:"):
			self.demp_groep(sleutel[6:], aan)
			return
		lijst = [s for s in conf()["gedempteChats"] if s != sleutel]
		if aan:
			lijst.append(sleutel)
		conf()["gedempteChats"] = lijst
		naam = self.weergavenaam(sleutel)
		ui.message(_("Niet storen staat aan voor %s") % naam if aan else _("Niet storen staat uit voor %s") % naam)
		if self.venster:
			self.venster.vul_chats()

	def demp_groep(self, gid, dempen):
		lijst = [g for g in conf()["gedempteGroepen"] if g != gid]
		if dempen:
			lijst.append(gid)
		conf()["gedempteGroepen"] = lijst
		naam = self.weergavenaam("groep:" + gid)
		if dempen:
			ui.message(_("%s is gedempt. Je hoort alleen nog iets als iemand je noemt met @%s.") % (naam, self.verbinding.naam if self.verbinding else ""))
		else:
			ui.message(_("Meldingen van %s staan weer aan") % naam)
		if self.venster:
			self.venster.vul_chats()

	# ---- groepsgesprekken ----
	def groepsgesprek(self, gid):
		if not self.verbinding:
			ui.message(_("Je bent niet verbonden met de server"))
			return
		if self.gesprek:
			if isinstance(self.gesprek, GroepsgesprekVenster) and self.gesprek.groep_id == gid and self.gesprek.status == "gaat over":
				self.gesprek.bij_opnemen(None)
				return
			ui.message(_("Je bent al in gesprek"))
			self.gesprek.toon()
			return
		self._klaar_voor_gesprek()
		self.gesprek = GroepsgesprekVenster(self, gid, self.weergavenaam("groep:" + gid), "uit")
		self.gesprek.toon()
		self.gesprek.start()
		if self.venster:
			self.venster.werk_gesprekknop_bij()

	def inkomend_groepsgesprek(self, gid, groep_naam, van):
		if self.gesprek or conf()["nietStoren"] or gid in conf()["gedempteGroepen"]:
			if self.gesprek and not conf()["nietStoren"] and gid not in conf()["gedempteGroepen"]:
				ui.message(_("%(van)s belt met de groep %(groep)s. Kies Bellen in de groep om mee te doen.") % {"van": van, "groep": groep_naam})
			return
		self._klaar_voor_gesprek()
		self.gesprek = GroepsgesprekVenster(self, gid, groep_naam, "in", van=van)
		self.gesprek.toon()
		if self.venster:
			self.venster.werk_gesprekknop_bij()
		ui.message(_("%(van)s belt met de groep %(groep)s. Druk op Enter om mee te doen, of Escape om te weigeren.") % {
			"van": van, "groep": groep_naam})

	def groepsgesprek_klaar(self, venster):
		if self.gesprek is venster:
			self.gesprek = None
		if self.venster:
			self.venster.werk_gesprekknop_bij()

	def meld_typen(self, chat):
		v = self.verbinding
		if v and chat != "*":
			threading.Thread(target=self._stil, args=(v.typen, chat), daemon=True).start()

	def bestand_versturen(self, pad, chat):
		v = self.verbinding
		if not v:
			ui.message(_("Je bent niet verbonden met de server"))
			return
		naam = os.path.basename(pad)
		ui.message(_("Bezig met versturen van %s") % naam)

		def werk():
			try:
				res = v.bestand_versturen(pad, chat, bij_voortgang=lambda p: wx.CallAfter(ui.message, _("%d procent verstuurd") % p))
				wx.CallAfter(self._eigen, chat, {
					"id": res.get("id"), "soort": "bestand", "tekst": naam, "grootte": os.path.getsize(pad),
					"bestand_id": res.get("bestand_id"), "lokaal_pad": pad,
				}, _("Bestand verstuurd: %s") % naam)
			except ServerFout as e:
				wx.CallAfter(ui.message, _("Bestand niet verstuurd: %s") % e.melding)
			except OSError:
				wx.CallAfter(ui.message, _("Bestand niet verstuurd: geen verbinding of bestand niet leesbaar"))

		threading.Thread(target=werk, daemon=True).start()

	def bestand_opslaan(self, b):
		v = self.verbinding
		if not v:
			ui.message(_("Je bent niet verbonden met de server"))
			return
		naam = os.path.basename(b.get("tekst") or "bestand")
		vraag = _("Wil je het bestand %(naam)s (%(grootte)s) van %(van)s opslaan in je map Downloads, Patron Chat?") % {
			"naam": naam, "grootte": grootte_tekst(b.get("grootte", 0)), "van": b.get("van", "")}
		icoon = wx.ICON_QUESTION
		if is_gevaarlijk(naam):
			vraag = _("Let op: %(naam)s is een programma of script. Zo'n bestand kan een virus bevatten. "
			          "Sla het alleen op en open het alleen als je %(van)s echt vertrouwt. ") % {"naam": naam, "van": b.get("van", "")} + vraag
			icoon = wx.ICON_WARNING
		if gui.messageBox(vraag, _("Bestand opslaan"), wx.YES_NO | wx.NO_DEFAULT | icoon, self.venster or gui.mainFrame) != wx.YES:
			return
		map_ = os.path.join(os.path.expanduser("~"), "Downloads", "Patron Chat")
		os.makedirs(map_, exist_ok=True)
		basis, ext = os.path.splitext(naam)
		doel = os.path.join(map_, naam)
		teller = 2
		while os.path.exists(doel):
			doel = os.path.join(map_, "%s (%d)%s" % (basis, teller, ext))
			teller += 1
		ui.message(_("Bezig met opslaan"))

		def werk():
			try:
				v.bestand_downloaden(b["bestand_id"], doel, bij_voortgang=lambda p: wx.CallAfter(ui.message, _("%d procent opgeslagen") % p))
				wx.CallAfter(self._na_opslaan, doel)
			except ServerFout as e:
				wx.CallAfter(ui.message, _("Niet opgeslagen: %s") % e.melding)
			except OSError:
				wx.CallAfter(ui.message, _("Niet opgeslagen: geen verbinding met de server"))

		threading.Thread(target=werk, daemon=True).start()

	def bestand_openen(self, b):
		"""Enter op een bestand: openen. Nog niet gedownload? Dan eerst downloaden naar Downloads, Patron Chat."""
		naam = os.path.basename(b.get("tekst") or "bestand")
		pad = b.get("lokaal_pad")
		if pad and os.path.exists(pad):
			self._open_bestand(pad, b)
			return
		v = self.verbinding
		if not v or not b.get("bestand_id"):
			ui.message(_("Je bent niet verbonden met de server"))
			return
		if is_gevaarlijk(naam) and gui.messageBox(
			_("Let op: %(naam)s is een programma of script. Zo'n bestand kan een virus bevatten. "
			  "Wil je het toch downloaden en openen? Doe dit alleen als je %(van)s echt vertrouwt.") % {"naam": naam, "van": b.get("van", "")},
			_("Bestand openen"), wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING, self.venster or gui.mainFrame,
		) != wx.YES:
			return
		map_ = os.path.join(os.path.expanduser("~"), "Downloads", "Patron Chat")
		os.makedirs(map_, exist_ok=True)
		basis, ext = os.path.splitext(naam)
		doel = os.path.join(map_, naam)
		teller = 2
		while os.path.exists(doel):
			doel = os.path.join(map_, "%s (%d)%s" % (basis, teller, ext))
			teller += 1
		ui.message(_("Bezig met downloaden van %s") % naam)

		def werk():
			try:
				v.bestand_downloaden(b["bestand_id"], doel, bij_voortgang=lambda p: wx.CallAfter(ui.message, _("%d procent gedownload") % p))
				wx.CallAfter(self._gedownload, b, doel)
			except ServerFout as e:
				wx.CallAfter(ui.message, _("Niet gedownload: %s") % e.melding)
			except OSError:
				wx.CallAfter(ui.message, _("Niet gedownload: geen verbinding met de server"))

		threading.Thread(target=werk, daemon=True).start()

	def _gedownload(self, b, doel):
		b["lokaal_pad"] = doel
		if self.opslag:
			self.opslag._gewijzigd = True
		self._open_bestand(doel, b, gevraagd=True)

	def _open_bestand(self, pad, b, gevraagd=False):
		naam = os.path.basename(pad)
		if not gevraagd and not b.get("eigen") and is_gevaarlijk(naam) and gui.messageBox(
			_("Let op: %s is een programma of script. Wil je het openen?") % naam,
			_("Bestand openen"), wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING, self.venster or gui.mainFrame,
		) != wx.YES:
			return
		try:
			os.startfile(pad)
			ui.message(_("%s wordt geopend") % naam)
		except OSError:
			ui.message(_("Dit bestand kan niet worden geopend. Het staat in Downloads, map Patron Chat."))

	def _na_opslaan(self, doel):
		if gui.messageBox(
			_("Opgeslagen als %s in Downloads, map Patron Chat. Wil je de map nu openen?") % os.path.basename(doel),
			_("Bestand opgeslagen"), wx.YES_NO | wx.ICON_INFORMATION, self.venster or gui.mainFrame,
		) == wx.YES:
			os.startfile(os.path.dirname(doel))

	def spraak_versturen(self, pad, chat, duur):
		v = self.verbinding
		if not v:
			ui.message(_("Je bent niet verbonden met de server"))
			return
		ui.message(_("Bezig met versturen"))

		def werk():
			try:
				res = v.bestand_versturen(pad, chat, extra={"soort": "spraak", "duur": duur})
				wx.CallAfter(self._eigen, chat, {
					"id": res.get("id"), "soort": "spraak", "duur": duur, "lokaal_pad": pad,
					"bestand_id": res.get("bestand_id"),
				}, _("Spraakbericht verstuurd. Druk op Enter op het bericht om het terug te luisteren."))
			except ServerFout as e:
				wx.CallAfter(ui.message, _("Spraakbericht niet verstuurd: %s") % e.melding)
			except OSError:
				wx.CallAfter(ui.message, _("Spraakbericht niet verstuurd: geen verbinding met de server"))

		threading.Thread(target=werk, daemon=True).start()

	def spraak_afspelen(self, b, stil=False):
		if self.recorder.bezig:
			ui.message(_("Je bent aan het opnemen. Stop eerst de opname."))
			return
		if b.get("lokaal_pad") and os.path.exists(b["lokaal_pad"]):
			self._speel(b["lokaal_pad"])
			return
		if not b.get("bestand_id"):
			ui.message(_("Deze opname staat niet meer op je computer"))
			return
		os.makedirs(SPRAAK_MAP, exist_ok=True)
		pad = os.path.join(SPRAAK_MAP, "%s.wav" % b["bestand_id"])
		if os.path.exists(pad):
			self._speel(pad)
			return
		v = self.verbinding
		if not v:
			ui.message(_("Je bent niet verbonden met de server"))
			return
		if not stil:
			ui.message(_("Spraakbericht wordt geladen"))

		def werk():
			try:
				v.bestand_downloaden(b["bestand_id"], pad)
				wx.CallAfter(self._speel, pad)
			except ServerFout as e:
				wx.CallAfter(ui.message, _("Kan niet afspelen: %s") % e.melding)
			except OSError:
				wx.CallAfter(ui.message, _("Kan niet afspelen: geen verbinding met de server"))

		threading.Thread(target=werk, daemon=True).start()

	def _spraak_pad(self, b):
		if b.get("lokaal_pad") and os.path.exists(b["lokaal_pad"]):
			return b["lokaal_pad"]
		if b.get("bestand_id"):
			return os.path.join(SPRAAK_MAP, "%s.wav" % b["bestand_id"])
		return None

	def spraak_wissel(self, b):
		"""Enter op een spraakbericht: afspelen, pauzeren of verder spelen."""
		pad = self._spraak_pad(b)
		sp = self.speler
		if pad and sp.pad and os.path.normcase(sp.pad) == os.path.normcase(pad):
			stand = sp.stand()
			try:
				if stand == "playing":
					sp.pauze()
					ui.message(_("Gepauzeerd"))
					return
				if stand == "paused":
					sp.verder()
					ui.message(_("Verder"))
					return
				if stand == "stopped":
					sp.opnieuw()
					return
			except GeluidFout:
				pass
		self.spraak_afspelen(b)

	def _speel(self, pad):
		if self.recorder.bezig:
			return
		try:
			self.speler.speel(pad)
		except GeluidFout as e:
			ui.message(_("Kan niet afspelen: %s") % e)

	# ---------------------------------------------------------------- contacten, blokkeren, groepen
	def contact_actie(self, naam, actie):
		meldingen = {
			"toevoegen": _("%s is toegevoegd aan je contacten"), "verwijderen": _("%s is uit je contacten verwijderd"),
			"favoriet": _("%s is nu een favoriet"), "geen_favoriet": _("%s is geen favoriet meer"),
		}
		self._op_achtergrond(lambda v: v.contact(naam, actie), meldingen[actie] % naam, na=self.zet_overzicht)

	def blokkeer(self, naam, blokkeren):
		if blokkeren and gui.messageBox(
			_("Wil je %s blokkeren? Je krijgt dan geen berichten, bestanden en oproepen meer van deze persoon.") % naam,
			_("Blokkeren"), wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING, self.venster or gui.mainFrame,
		) != wx.YES:
			return
		self._op_achtergrond(
			lambda v: v.blokkeer(naam, blokkeren),
			(_("%s is geblokkeerd") if blokkeren else _("%s is gedeblokkeerd")) % naam, na=self.zet_overzicht)

	def groep_maken(self, parent):
		naam = wx.GetTextFromUser(_("Naam van de nieuwe groep"), _("Nieuwe groep"), parent=parent).strip()
		if not naam:
			return
		dlg = ZoekPersoonVenster(parent, self, _("Leden kiezen voor %s") % naam, meerdere=True)
		leden = dlg.gekozen_lijst if dlg.ShowModal() == wx.ID_OK else []
		dlg.Destroy()

		def na(res):
			g = res["groep"]
			self.groepen[g["id"]] = g
			if self.opslag:
				self.opslag.chat("groep:" + g["id"], g["naam"])
			self.ververs_overzicht()

		self._op_achtergrond(lambda v: v.groep("maken", naam=naam, leden=leden), _("Groep %s gemaakt") % naam, na=na)

	def toon_leden(self, gid):
		g = self.groepen.get(gid)
		if g:
			ui.message(_("%(aantal)d leden: %(namen)s. Gemaakt door %(maker)s.") % {
				"aantal": len(g["leden"]), "namen": ", ".join(g["leden"]), "maker": g["eigenaar"]})

	def leden_toevoegen(self, gid, parent):
		dlg = ZoekPersoonVenster(parent, self, _("Leden toevoegen"), meerdere=True)
		leden = dlg.gekozen_lijst if dlg.ShowModal() == wx.ID_OK else []
		dlg.Destroy()
		if leden:
			self._op_achtergrond(lambda v: v.groep("toevoegen", groep=gid, leden=leden), _("Leden toegevoegd"),
			                     na=lambda r: self.ververs_overzicht())

	def lid_verwijderen(self, gid, parent):
		g = self.groepen.get(gid)
		if not g:
			return
		eigen = self.verbinding.naam if self.verbinding else ""
		keuzes = [n for n in g["leden"] if n.lower() != eigen.lower()]
		if not keuzes:
			ui.message(_("Er zijn geen andere leden"))
			return
		dlg = wx.SingleChoiceDialog(parent, _("Wie wil je uit de groep verwijderen?"), _("Lid verwijderen"), keuzes)
		if dlg.ShowModal() == wx.ID_OK:
			wie = dlg.GetStringSelection()
			self._op_achtergrond(lambda v: v.groep("verwijderen", groep=gid, leden=[wie]),
			                     _("%s is uit de groep verwijderd") % wie, na=lambda r: self.ververs_overzicht())
		dlg.Destroy()

	def groep_hernoemen(self, gid, parent):
		g = self.groepen.get(gid)
		naam = wx.GetTextFromUser(_("Nieuwe naam"), _("Groep hernoemen"), default_value=g["naam"] if g else "", parent=parent).strip()
		if naam:
			self._op_achtergrond(lambda v: v.groep("hernoemen", groep=gid, naam=naam), _("Groep hernoemd"),
			                     na=lambda r: self.ververs_overzicht())

	def groep_verlaten(self, gid, parent):
		g = self.groepen.get(gid)
		if gui.messageBox(_("Wil je de groep %s verlaten?") % (g["naam"] if g else ""), _("Groep verlaten"),
		                  wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION, parent) != wx.YES:
			return

		def na(res):
			self.groepen.pop(gid, None)
			if self.venster:
				self.venster.huidige = None
				self.venster.vul_chats()
				self.venster.lijst.Clear()

		self._op_achtergrond(lambda v: v.groep("verlaten", groep=gid), _("Je hebt de groep verlaten"), na=na)

	def wis_chat(self, sleutel, parent):
		naam = self.weergavenaam(sleutel)
		if gui.messageBox(_("Wil je de chat met %s verwijderen? De berichten worden van je computer gewist. Dit kan niet ongedaan worden.") % naam,
		                  _("Chat verwijderen"), wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING, parent) != wx.YES:
			return
		self.opslag.wis_chat(sleutel)
		vast = self.vastgemaakt()
		if sleutel in vast:
			vast.remove(sleutel)
			conf()["vastgemaakt"] = vast
		melding = _("Chat met %s verwijderd") % naam
		if chat_soort(sleutel) == "persoon" and sleutel in self.contacten:
			if self.contacten[sleutel]:
				melding += ". " + _("%s blijft in je lijst omdat het een favoriet is.") % naam
			else:
				# Ook uit de contacten, anders blijft de naam in de lijst staan
				self.contacten.pop(sleutel, None)
				self._op_achtergrond(lambda v: v.contact(naam, "verwijderen"), None, na=self.zet_overzicht)
		elif sleutel in self.geblokkeerd:
			melding += ". " + _("%s blijft in je lijst omdat je deze persoon hebt geblokkeerd.") % naam
		if self.venster:
			if self.venster.huidige == sleutel:
				self.venster.huidige = None
			self.venster.vul_chats()
			self.venster.vul_berichten()
		ui.message(melding)

	# ---------------------------------------------------------------- gesprekken
	def _klaar_voor_gesprek(self):
		if self.recorder.bezig:
			self.recorder.annuleer()
			self.spraak_terug()
			if self.venster:
				self.venster.opname_timer.Stop()
				if hasattr(self.venster, "wg"):
					self.venster.wg.zet_naam(self.venster.knop_opnemen, _("Spraakbericht op&nemen"))
				else:
					self.venster.knop_opnemen.SetLabel(_("Spraakbericht op&nemen"))
				if hasattr(self.venster, "wg"):
					self.venster.wg.zet_bol(self.venster.knop_opnemen, symbool=self.venster.wg.sym_microfoon)
		self.speler.stop()

	def bel(self, naam):
		if not self.verbinding:
			ui.message(_("Je bent niet verbonden met de server"))
			return
		if self.gesprek:
			ui.message(_("Je bent al in gesprek"))
			self.gesprek.toon()
			return
		self._klaar_voor_gesprek()
		self.gesprek = GesprekVenster(self, naam, "uit")
		self.gesprek.toon()
		self.gesprek.start_uitgaand()
		if self.venster:
			self.venster.werk_gesprekknop_bij()

	def inkomend_gesprek(self, van, gesprek_id):
		if self.gesprek or not gesprek_id:
			return
		self._klaar_voor_gesprek()
		self.gesprek = GesprekVenster(self, van, "in", gesprek_id)
		self.gesprek.meld_overgaan()
		self.gesprek.toon()
		if self.venster:
			self.venster.werk_gesprekknop_bij()
		ui.message(_("%s belt je. Druk op Enter om op te nemen, of Escape om te weigeren.") % van)

	def _oproepen_pad(self):
		return os.path.join(globalVars.appArgs.configPath, "nvdaChat_oproepen.json")

	def _laad_oproepen(self):
		try:
			with open(self._oproepen_pad(), "r", encoding="utf-8") as f:
				data = json.load(f)
			return data if isinstance(data, list) else []
		except (OSError, ValueError):
			return []

	def bewaar_oproepen(self):
		try:
			with open(self._oproepen_pad(), "w", encoding="utf-8") as f:
				json.dump(self.oproepen[-100:], f, ensure_ascii=False)
		except OSError:
			pass

	def toon_oproepen(self, parent=None):
		if parent is None:
			gui.mainFrame.prePopup()
		dlg = OproepenVenster(parent or gui.mainFrame, self)
		dlg.ShowModal()
		dlg.Destroy()
		if parent is None:
			gui.mainFrame.postPopup()

	def gemiste_oproep(self, van):
		"""Een oproep die stil is binnengekomen (niet storen): bewaren als gemist gesprek."""
		if not van:
			return
		self.oproepen.append({"naam": van, "richting": "in", "soort": "gemist", "tijd": int(time.time()), "duur": 0})
		del self.oproepen[:-100]
		self.bewaar_oproepen()
		if self.opslag:
			sleutel = van.lower()
			self.opslag.voeg_toe(sleutel, {
				"soort": "oproep", "richting": "in", "oproep": "gemist", "duur": 0, "naam": van, "tijd": int(time.time()),
			}, van, ongelezen=True)
			if self.venster:
				self.venster.vul_chats()
				if self.venster.huidige == sleutel:
					self.venster.vul_berichten()

	def zet_niet_storen(self, aan):
		c = conf()
		c["nietStoren"] = bool(aan)
		v = self.verbinding
		if v:
			v.niet_storen = bool(aan)
			threading.Thread(target=self._stil, args=(lambda: v.aanwezig(v.zichtbaar),), daemon=True).start()
		if self.venster:
			self.venster.werk_niet_storen_bij()
		ui.message(_("Niet storen staat aan. Je hoort geen meldingen en oproepen gaan niet over. Anderen horen dat je niet gestoord wilt worden.")
		           if aan else _("Niet storen staat uit"))

	def gesprek_klaar(self, venster, melding, soort="gesprek", duur=0):
		self.oproepen.append({"naam": venster.ander, "richting": venster.richting, "soort": soort, "tijd": int(time.time()), "duur": duur})
		del self.oproepen[:-100]
		self.bewaar_oproepen()
		if self.gesprek is venster:
			self.gesprek = None
		if self.opslag:
			sleutel = venster.ander.lower()
			gemist = venster.richting == "in" and soort in ("gemist", "niet_opgenomen")
			self.opslag.voeg_toe(sleutel, {
				"soort": "oproep", "richting": venster.richting, "oproep": soort, "duur": duur,
				"naam": venster.ander, "tijd": int(time.time()),
			}, venster.ander, ongelezen=gemist and not (self.venster and self.venster.is_open(sleutel)))
		if self.venster:
			self.venster.werk_gesprekknop_bij()
			self.venster.vul_chats()
			if self.opslag and self.venster.huidige == venster.ander.lower():
				self.venster.vul_berichten()

	# ---------------------------------------------------------------- spraakstand tijdens opname
	def spraak_naar_piepjes(self):
		import speech
		if self._bewaarde_spraakstand is not None:
			return
		try:
			self._bewaarde_spraakstand = speech.getState().speechMode
			speech.setSpeechMode(speech.SpeechMode.beeps)
		except AttributeError:
			try:
				self._bewaarde_spraakstand = speech.speechMode
				speech.speechMode = speech.speechMode_beeps
			except AttributeError:
				self._bewaarde_spraakstand = None

	def spraak_terug(self):
		if self._bewaarde_spraakstand is None:
			return
		import speech
		stand = self._bewaarde_spraakstand
		self._bewaarde_spraakstand = None
		try:
			speech.setSpeechMode(stand)
		except AttributeError:
			try:
				speech.speechMode = stand
			except AttributeError:
				pass

	def _ruim_oude_spraak_op(self):
		try:
			grens = time.time() - 30 * 24 * 3600
			for naam in os.listdir(SPRAAK_MAP):
				pad = os.path.join(SPRAAK_MAP, naam)
				if naam.lower().endswith(".wav") and os.path.getmtime(pad) < grens:
					os.remove(pad)
		except OSError:
			pass

	# ---------------------------------------------------------------- updates
	def zoek_update(self, handmatig=False):
		if self._update_gevraagd and not handmatig:
			return
		server = conf()["server"]

		def werk():
			try:
				info = json_verzoek(server, "/addon/versie", None, 30)
			except Exception:
				if handmatig:
					wx.CallAfter(ui.message, _("Kan niet zoeken naar updates"))
				return
			wx.CallAfter(self._update_gevonden, info, handmatig)

		threading.Thread(target=werk, daemon=True).start()

	def _update_gevonden(self, info, handmatig):
		def als_getallen(v):
			try:
				return tuple(int(x) for x in str(v).split("."))
			except ValueError:
				return (0,)

		nieuw = info.get("versie") or ""
		try:
			huidig = addonHandler.getCodeAddon().version
		except Exception:
			huidig = "0"
		if not nieuw or not info.get("download") or als_getallen(nieuw) <= als_getallen(huidig):
			if handmatig:
				ui.message(_("Je hebt de nieuwste versie (%s)") % huidig)
			return
		self._update_gevraagd = True
		if gui.messageBox(
			_("Er is een nieuwe versie van Patron Chat: %(nieuw)s (jij hebt %(huidig)s). Wil je hem nu downloaden en installeren?")
			% {"nieuw": nieuw, "huidig": huidig},
			_("Update voor Patron Chat"), wx.YES_NO | wx.ICON_INFORMATION, gui.mainFrame,
		) != wx.YES:
			return
		ui.message(_("Update wordt gedownload"))
		server = conf()["server"]
		doel = os.path.join(tempfile.gettempdir(), "nvdaChat-%s.nvda-addon" % nieuw)

		def werk():
			import urllib.request
			from .verbinding import server_adres
			try:
				with urllib.request.urlopen(server_adres(server) + info["download"], timeout=120) as r, open(doel, "wb") as f:
					f.write(r.read())
				# Controleer of het gedownloade bestand echt de nieuwe versie is (anders niets installeren)
				import re
				import zipfile
				with zipfile.ZipFile(doel) as z:
					m = re.search(r"^version\s*=\s*(\S+)", z.read("manifest.ini").decode("utf-8", "replace"), re.M)
				echt = m.group(1).strip("\"'") if m else ""
				if als_getallen(echt) <= als_getallen(huidig):
					wx.CallAfter(ui.message, _("De update is nog niet klaar op de server. Probeer het over een paar minuten opnieuw."))
					return
				wx.CallAfter(os.startfile, doel)
			except Exception:
				log.debugWarning("Patron Chat: update downloaden mislukt", exc_info=True)
				wx.CallAfter(ui.message, _("Update downloaden is mislukt"))

		threading.Thread(target=werk, daemon=True).start()

	# ---------------------------------------------------------------- sneltoetsen
	@script(description=_("Opent het chatvenster van Patron Chat"), category=CATEGORIE, gesture="kb:NVDA+shift+m")
	def script_openChat(self, gesture):
		if not conf()["token"]:
			wx.CallAfter(self._inloggen_popup)
			return
		gesprek = self.gesprek if self.gesprek and not self.gesprek.klaar else None
		# Tijdens een gesprek wisselt NVDA+Shift+M tussen het chatvenster en het gespreksvenster.
		if gesprek and self.venster and self.venster.IsActive():
			wx.CallAfter(gesprek.toon)
			return
		if self.venster:
			gui.mainFrame.prePopup()
			self.venster.Raise()
			gui.mainFrame.postPopup()
			if self.venster.pagina == "chat":
				self.venster.lijst.SetFocus()
			else:
				self.venster.chatlijst.SetFocus()
			if gesprek:
				ui.message(_("Chatvenster. Je bent nog in gesprek: druk nog eens op NVDA+Shift+M om terug te gaan naar het gesprek."))
			return

		def open_venster():
			gui.mainFrame.prePopup()
			try:
				self.venster = ChatVenster(self)
			except Exception:
				# Nieuw ontwerp lukt niet op deze computer: dan het eenvoudige, vertrouwde venster.
				log.error("Patron Chat: nieuw chatvenster lukt niet, eenvoudig venster gebruikt", exc_info=True)
				try:
					if self.venster:
						self.venster.Destroy()
				except Exception:
					pass
				self.venster = KlassiekVenster(self)
			self.venster.Show()
			gui.mainFrame.postPopup()
			self.zet_aanwezig(True)
			if gesprek:
				ui.message(_("Je bent nog in gesprek: druk nog eens op NVDA+Shift+M om terug te gaan naar het gesprek."))

		wx.CallAfter(open_venster)

	def _inloggen_popup(self):
		gui.mainFrame.prePopup()
		self.toon_inloggen()
		gui.mainFrame.postPopup()

	@script(description=_("Leest het laatst ontvangen chatbericht voor"), category=CATEGORIE, gesture="kb:NVDA+shift+l")
	def script_laatsteBericht(self, gesture):
		if not self.opslag:
			ui.message(_("Nog geen berichten"))
			return
		beste = None
		for sleutel, c in self.opslag.chats.items():
			for b in reversed(c.get("berichten", [])):
				if not b.get("eigen") and b.get("soort") != "info":
					if not beste or (b.get("tijd") or 0) > (beste[1].get("tijd") or 0):
						beste = (sleutel, b)
					break
		if not beste:
			ui.message(_("Nog geen berichten"))
			return
		sleutel, b = beste
		plek = "" if chat_soort(sleutel) == "persoon" else " (%s)" % self.weergavenaam(sleutel)
		ui.message("%s%s: %s. %s" % (b.get("van", ""), plek, inhoud_tekst(b), tijd_tekst(b.get("tijd"))))

	@script(description=_("Zegt hoeveel ongelezen berichten je hebt"), category=CATEGORIE)
	def script_ongelezen(self, gesture):
		n = self.opslag.totaal_ongelezen() if self.opslag else 0
		ui.message(_("Geen ongelezen berichten") if not n else _("%d ongelezen berichten") % n)

	@script(description=_("Speelt het laatst ontvangen spraakbericht af, of stopt het afspelen"), category=CATEGORIE)
	def script_laatsteSpraak(self, gesture):
		if self.speler.speelt():
			self.speler.stop()
			ui.message(_("Gestopt"))
			return
		beste = None
		for c in (self.opslag.chats.values() if self.opslag else []):
			for b in reversed(c.get("berichten", [])):
				if b.get("soort") == "spraak" and not b.get("eigen"):
					if not beste or (b.get("tijd") or 0) > (beste.get("tijd") or 0):
						beste = b
					break
		if beste:
			self.spraak_afspelen(beste)
		else:
			ui.message(_("Er is nog geen spraakbericht ontvangen"))

	@script(description=_("Gesprek: opnemen"), category=CATEGORIE)
	def script_gesprekOpnemen(self, gesture):
		if self.gesprek and self.gesprek.status == "gaat over":
			self.gesprek.bij_opnemen(None)
		else:
			ui.message(_("Er belt niemand"))

	@script(description=_("Gesprek: ophangen of weigeren"), category=CATEGORIE)
	def script_gesprekOphangen(self, gesture):
		if self.gesprek:
			self.gesprek.ophangen()
		else:
			ui.message(_("Je bent niet in gesprek"))

	@script(description=_("Gesprek: microfoon dempen of aanzetten"), category=CATEGORIE)
	def script_gesprekDempen(self, gesture):
		if self.gesprek and self.gesprek.status == "actief":
			self.gesprek.bij_dempen(None)
		else:
			ui.message(_("Je bent niet in gesprek"))

	@script(description=_("Gesprek: gespreksvenster tonen"), category=CATEGORIE)
	def script_gesprekTonen(self, gesture):
		if self.gesprek:
			self.gesprek.toon()
		else:
			ui.message(_("Je bent niet in gesprek"))

	@script(description=_("Zet niet storen aan of uit"), category=CATEGORIE)
	def script_nietStoren(self, gesture):
		self.zet_niet_storen(not conf()["nietStoren"])

	@script(description=_("Toont de lijst met recente oproepen"), category=CATEGORIE)
	def script_recenteOproepen(self, gesture):
		wx.CallAfter(self.toon_oproepen)

	@script(description=_("Zoekt nu naar een nieuwe versie van Patron Chat"), category=CATEGORIE)
	def script_zoekUpdate(self, gesture):
		self.zoek_update(handmatig=True)
