# Patron Chat - het uiterlijk: chatlijst zoals WhatsApp, chatballonnen en een bewegende achtergrond.
#
# Belangrijk voor NVDA: wat NVDA leest blijven gewone Windows-lijsten (ListBox). Die zijn heel klein
# gemaakt; wat je ZIET wordt hier getekend en volgt die lijsten precies (selectie, scrollen).
# Zo blijft alles even goed toegankelijk, en ziet het er voor zienden mooi uit.

import math
import time
import zlib

import wx

try:
	from wx.lib.wordwrap import wordwrap
except ImportError:  # pragma: no cover
	wordwrap = None

GOUD = wx.Colour(212, 160, 40)
GOUD_LICHT = wx.Colour(240, 200, 90)
KAART = wx.Colour(20, 20, 28)
VAK = wx.Colour(34, 34, 46)
TEKST = wx.Colour(240, 240, 245)
GRIJS = wx.Colour(160, 160, 175)
GROEN = wx.Colour(46, 190, 90)
EIGEN = wx.Colour(196, 148, 40)       # mijn ballonnen: goud
ANDER = wx.Colour(44, 44, 58)         # ballonnen van de ander: donker

ROOD = (215, 35, 60)
BLAUW = (35, 85, 215)
GEEL = (245, 195, 35)
_BEGIN = time.time()


def _meng(a, b, f):
	return wx.Colour(*(int(a[i] + (b[i] - a[i]) * f) for i in range(3)))


def teken_golf(gc, w, h, donker=0, t=None):
	"""Rood, blauw en geel die golven, met een glans. donker (0-255) legt er een donkere laag over."""
	t = (time.time() - _BEGIN) if t is None else t
	f1 = (math.sin(t * 0.6) + 1) / 2
	f2 = (math.sin(t * 0.6 + 2.1) + 1) / 2
	f3 = (math.sin(t * 0.6 + 4.2) + 1) / 2
	stops = wx.GraphicsGradientStops(_meng(ROOD, BLAUW, f1), _meng(GEEL, ROOD, f3))
	stops.Add(_meng(BLAUW, GEEL, f2), 0.5 + 0.25 * math.sin(t * 0.8))
	hoek = t * 0.15
	dx, dy = math.cos(hoek) * w * 0.6, math.sin(hoek) * h * 0.6
	gc.SetPen(wx.TRANSPARENT_PEN)
	gc.SetBrush(gc.CreateLinearGradientBrush(w / 2 - dx, h / 2 - dy, w / 2 + dx, h / 2 + dy, stops))
	gc.DrawRectangle(0, 0, w, h)
	for laag, (snel, hoogte, kleur) in enumerate(((1.1, 0.55, (255, 255, 255, 50)), (0.7, 0.72, (0, 0, 0, 45)))):
		p = gc.CreatePath()
		p.MoveToPoint(0, h)
		stappen = 24
		for i in range(stappen + 1):
			x = w * i / stappen
			p.AddLineToPoint(x, h * hoogte + math.sin(x / max(w, 1) * 9.4 + t * snel + laag) * h * 0.08)
		p.AddLineToPoint(w, h)
		p.CloseSubpath()
		gc.SetBrush(wx.Brush(wx.Colour(*kleur)))
		gc.FillPath(p)
	pos = ((t * 0.25) % 1.6 - 0.3) * w
	glans = wx.GraphicsGradientStops(wx.Colour(255, 255, 255, 0), wx.Colour(255, 255, 255, 0))
	glans.Add(wx.Colour(255, 255, 255, 75), 0.5)
	gc.SetBrush(gc.CreateLinearGradientBrush(pos - w * 0.15, 0, pos + w * 0.15, 0, glans))
	gc.DrawRectangle(0, 0, w, h)
	if donker:
		gc.SetBrush(wx.Brush(wx.Colour(10, 10, 16, donker)))
		gc.DrawRectangle(0, 0, w, h)


_FONTS = {}
GEKOZEN = "gekozen"  # wordt bij het starten vertaald


def lettertype(grootte=10, vet=False, schuin=False):
	sleutel = (grootte, vet, schuin)
	if sleutel not in _FONTS:
		try:
			info = wx.FontInfo(float(grootte)).FaceName("Segoe UI").Bold(vet).Italic(schuin)
			f = wx.Font(info)
		except Exception:
			f = wx.Font(int(round(grootte)), wx.FONTFAMILY_SWISS, wx.FONTSTYLE_ITALIC if schuin else wx.FONTSTYLE_NORMAL,
			            wx.FONTWEIGHT_BOLD if vet else wx.FONTWEIGHT_NORMAL, faceName="Segoe UI")
		_FONTS[sleutel] = f
	return _FONTS[sleutel]


def naamkleur(naam):
	"""Elke naam een eigen, vaste kleur (voor het rondje en de naam in groepen)."""
	kleuren = [(229, 57, 53), (30, 136, 229), (67, 160, 71), (251, 140, 0), (142, 36, 170),
	           (0, 172, 193), (216, 27, 96), (124, 179, 66), (94, 53, 177), (255, 179, 0)]
	return wx.Colour(*kleuren[zlib.crc32(naam.lower().encode("utf-8")) % len(kleuren)])


def initialen(naam):
	delen = [d for d in naam.replace("-", " ").replace("_", " ").split() if d]
	if not delen:
		return "?"
	if len(delen) == 1:
		return delen[0][:2].upper()
	return (delen[0][0] + delen[-1][0]).upper()


def _afkappen(gc, tekst, breedte):
	"""Kort een tekst in met '...' zodat hij past."""
	tekst = " ".join(tekst.split())
	if gc.GetTextExtent(tekst)[0] <= breedte:
		return tekst
	while tekst and gc.GetTextExtent(tekst + "…")[0] > breedte:
		tekst = tekst[:-1]
	return tekst + "…"


class _Weergave(wx.Window):
	"""Basis: getekende lijst die een (kleine, onzichtbare) Windows-lijst volgt."""

	def __init__(self, parent, bron, bij_kies=None, bij_activeer=None, bij_menu=None):
		super().__init__(parent, style=wx.BORDER_NONE | wx.FULL_REPAINT_ON_RESIZE)
		self.SetBackgroundStyle(wx.BG_STYLE_PAINT)
		self.bron = bron
		self.bij_kies = bij_kies
		self.bij_activeer = bij_activeer
		self.bij_menu = bij_menu
		self.boven = 0          # hoe ver er gescrold is (pixels)
		self._laatste_sel = None
		self._laatste_aantal = -1
		self._posities = []     # (y, hoogte) per item
		self.Bind(wx.EVT_PAINT, self._teken)
		self.Bind(wx.EVT_MOUSEWHEEL, self._wiel)
		self.Bind(wx.EVT_LEFT_DOWN, self._klik)
		self.Bind(wx.EVT_LEFT_DCLICK, self._dubbel)
		self.Bind(wx.EVT_RIGHT_UP, self._rechts)
		self.Bind(wx.EVT_SIZE, lambda e: (self.Refresh(False), e.Skip()))

	# Niet met Tab bereikbaar: NVDA-gebruikers gebruiken de echte lijst.
	def AcceptsFocus(self):
		return False

	def AcceptsFocusFromKeyboard(self):
		return False

	def aantal(self):
		return self.bron.GetCount()

	def _item_op(self, y):
		y += self.boven
		for i, (top, h) in enumerate(self._posities):
			if top <= y < top + h:
				return i
		return None

	def _kies(self, i):
		if i is None or i >= self.aantal():
			return False
		self.bron.SetSelection(i)
		self.bron.SetFocus()
		if self.bij_kies:
			self.bij_kies()
		self.Refresh(False)
		return True

	def _klik(self, event):
		self._kies(self._item_op(event.GetY()))

	def _dubbel(self, event):
		if self._kies(self._item_op(event.GetY())) and self.bij_activeer:
			self.bij_activeer()

	def _rechts(self, event):
		if self._kies(self._item_op(event.GetY())) and self.bij_menu:
			self.bij_menu(None)

	def _wiel(self, event):
		self.boven -= int(event.GetWheelRotation() / max(event.GetWheelDelta(), 1) * 60)
		self._begrens()
		self.Refresh(False)

	def _begrens(self):
		totaal = (self._posities[-1][0] + self._posities[-1][1] + 10) if self._posities else 0
		self.boven = max(0, min(self.boven, max(0, totaal - self.GetClientSize()[1])))

	def _zorg_zichtbaar(self, sel, h_venster):
		if sel is None or sel < 0 or sel >= len(self._posities):
			return
		top, h = self._posities[sel]
		if top < self.boven:
			self.boven = top - 6
		elif top + h > self.boven + h_venster:
			self.boven = top + h - h_venster + 6
		self._begrens()

	def _teken(self, event):
		dc = wx.AutoBufferedPaintDC(self)
		try:
			self._teken_alles(dc)
		except Exception:
			if not getattr(self, "_fout_gemeld", False):
				self._fout_gemeld = True
				try:
					from logHandler import log
					log.error("Patron Chat: tekenen mislukt", exc_info=True)
				except Exception:
					pass

	def _teken_alles(self, dc):
		w, h = self.GetClientSize()
		gc = wx.GraphicsContext.Create(dc)
		if not gc or w <= 0 or h <= 0:
			return
		try:
			if not getattr(self, "_zonder_golf", False):
				teken_golf(gc, w, h, donker=self.DONKER)
			else:
				raise RuntimeError
		except Exception:
			self._zonder_golf = True
			gc.SetPen(wx.TRANSPARENT_PEN)
			gc.SetBrush(wx.Brush(KAART))
			gc.DrawRectangle(0, 0, w, h)
		self._posities = self.bereken(gc, w)
		sel = self.bron.GetSelection()
		sel = None if sel == wx.NOT_FOUND else sel
		if sel != self._laatste_sel or self.aantal() != self._laatste_aantal:
			self._zorg_zichtbaar(sel, h)
			self._laatste_sel, self._laatste_aantal = sel, self.aantal()
		self._begrens()
		gc.PushState()
		gc.Translate(0, -self.boven)
		heeft_focus = wx.Window.FindFocus() is self.bron
		for i, (top, hoogte) in enumerate(self._posities):
			if top + hoogte < self.boven or top > self.boven + h:
				continue
			self.teken_item(gc, i, top, w, hoogte, i == sel, heeft_focus)
		gc.PopState()
		if not self._posities:
			gc.SetFont(lettertype(11), GRIJS)
			tekst = self.LEEG
			tw = gc.GetTextExtent(tekst)[0]
			gc.DrawText(tekst, (w - tw) / 2, h / 2 - 10)


class ChatLijstWeergave(_Weergave):
	"""De chats zoals in WhatsApp: rondje met letters, naam vetgedrukt, laatste bericht, tijd en teller."""

	DONKER = 205
	HOOGTE = 66
	LEEG = ""

	def __init__(self, parent, bron, items, **kw):
		super().__init__(parent, bron, **kw)
		self.items = items  # functie die de lijst met chat-gegevens geeft

	def bereken(self, gc, w):
		return [(i * self.HOOGTE, self.HOOGTE) for i in range(self.aantal())]

	def teken_item(self, gc, i, top, w, h, gekozen, focus):
		items = self.items()
		if i >= len(items):
			return
		it = items[i]
		naam = it.get("naam", "")
		if gekozen:
			gc.SetPen(wx.Pen(GOUD, 2) if focus else wx.TRANSPARENT_PEN)
			gc.SetBrush(wx.Brush(wx.Colour(255, 255, 255, 30)))
			gc.DrawRoundedRectangle(6, top + 3, w - 12, h - 6, 12)
		# Rondje met letters
		r = 23
		cx, cy = 16 + r, top + h / 2
		gc.SetPen(wx.TRANSPARENT_PEN)
		gc.SetBrush(wx.Brush(naamkleur(naam)))
		gc.DrawEllipse(cx - r, cy - r, 2 * r, 2 * r)
		gc.SetFont(lettertype(11, vet=True), wx.WHITE)
		letters = it.get("letters") or initialen(naam)
		tw, th = gc.GetTextExtent(letters)
		gc.DrawText(letters, cx - tw / 2, cy - th / 2)
		if it.get("online"):
			gc.SetPen(wx.Pen(KAART, 2))
			gc.SetBrush(wx.Brush(GROEN))
			gc.DrawEllipse(cx + r * 0.45, cy + r * 0.45, 13, 13)
		x = cx + r + 14
		# Tijd rechtsboven
		gc.SetFont(lettertype(9, vet=bool(it.get("ongelezen"))), GOUD_LICHT if it.get("ongelezen") else GRIJS)
		tijd = it.get("tijd", "")
		tijd_b = gc.GetTextExtent(tijd)[0]
		gc.DrawText(tijd, w - 18 - tijd_b, top + 14)
		# Naam (vet)
		gc.SetFont(lettertype(11, vet=True), TEKST)
		gc.DrawText(_afkappen(gc, naam, w - x - tijd_b - 30), x, top + 11)
		# Laatste bericht (grijs) en teller
		rechts = 18
		if it.get("ongelezen"):
			teller = str(it["ongelezen"])
			gc.SetFont(lettertype(9, vet=True), KAART)
			bt, bh = gc.GetTextExtent(teller)
			bw = max(22, bt + 12)
			gc.SetPen(wx.TRANSPARENT_PEN)
			gc.SetBrush(wx.Brush(GOUD))
			gc.DrawRoundedRectangle(w - 18 - bw, top + 36, bw, 20, 10)
			gc.DrawText(teller, w - 18 - bw + (bw - bt) / 2, top + 36 + (20 - bh) / 2)
			rechts += bw + 8
		if it.get("vast"):
			gc.SetBrush(wx.Brush(GOUD_LICHT))
			gc.DrawEllipse(w - rechts - 10, top + 42, 8, 8)
			rechts += 16
		gc.SetFont(lettertype(10), GRIJS)
		gc.DrawText(_afkappen(gc, it.get("voorbeeld", ""), w - x - rechts), x, top + 37)
		# Dunne lijn tussen de chats
		gc.SetPen(wx.Pen(wx.Colour(255, 255, 255, 18), 1))
		gc.StrokeLine(x, top + h - 1, w - 12, top + h - 1)


class BerichtenWeergave(_Weergave):
	"""Berichten als chatballonnen: die van jou rechts in goud, die van de ander links."""

	DONKER = 150
	LEEG = ""

	def __init__(self, parent, bron, tekst_van, tijd_van, status_van, antwoord_van, groep, **kw):
		super().__init__(parent, bron, **kw)
		self.tekst_van = tekst_van
		self.tijd_van = tijd_van
		self.status_van = status_van
		self.antwoord_van = antwoord_van
		self.groep = groep          # functie: is de open chat een groep?
		self._cache = {}

	def _opmaak(self, gc, b, w):
		"""Regels en maten van één ballon (bewaard, zodat het tekenen snel blijft)."""
		soort = b.get("soort")
		tekst = self.tekst_van(b)
		sleutel = (id(b), w, tekst, b.get("status"), b.get("bewerkt"))
		if sleutel in self._cache:
			return self._cache[sleutel]
		midden = soort in ("info", "oproep")
		maxb = int(w * (0.8 if midden else 0.68))
		dc = wx.MemoryDC(wx.Bitmap(1, 1))
		dc.SetFont(lettertype(9 if midden else 10.5))
		regels = []
		for alinea in tekst.split("\n"):
			if wordwrap and alinea:
				regels.extend(wordwrap(alinea, maxb - 28, dc).split("\n"))
			else:
				regels.append(alinea)
		regelh = dc.GetTextExtent("Hg")[1] + 2
		breed = max([dc.GetTextExtent(r)[0] for r in regels] + [10])
		extra = 0
		naam = ""
		if not midden and not b.get("eigen") and self.groep():
			naam = b.get("van", "")
			extra += 18
		antw = self.antwoord_van(b) if not midden else ""
		if antw:
			extra += 38
			breed = max(breed, min(maxb - 28, dc.GetTextExtent(antw)[0]))
		onder = 0 if midden else 16
		hoogte = 12 + extra + len(regels) * regelh + onder + 8
		breedte = min(maxb, breed + 28) if not midden else min(maxb, breed + 30)
		breedte = max(breedte, 0 if midden else 120)
		uit = (regels, regelh, breedte, hoogte, naam, antw, midden)
		if len(self._cache) > 3000:
			self._cache.clear()
		self._cache[sleutel] = uit
		return uit

	def bereken(self, gc, w):
		posities = []
		y = 10
		for i in range(self.aantal()):
			b = self.bron.GetClientData(i)
			if not b:
				posities.append((y, 0))
				continue
			h = self._opmaak(gc, b, w)[3]
			posities.append((y, h + 6))
			y += h + 6
		return posities

	def teken_item(self, gc, i, top, w, h, gekozen, focus):
		b = self.bron.GetClientData(i)
		if not b:
			return
		regels, regelh, bb, bh, naam, antw, midden = self._opmaak(gc, b, w)
		eigen = b.get("eigen")
		if midden:
			x = (w - bb) / 2
			kleur = wx.Colour(0, 0, 0, 110)
		elif eigen:
			x = w - bb - 16
			kleur = EIGEN
		else:
			x = 16
			kleur = ANDER
		gc.SetPen(wx.Pen(wx.WHITE, 2) if gekozen and focus else (wx.Pen(GOUD_LICHT, 1) if gekozen else wx.TRANSPARENT_PEN))
		gc.SetBrush(wx.Brush(kleur))
		gc.DrawRoundedRectangle(x, top, bb, bh, 14 if not midden else bh / 2)
		if not midden:
			# Klein staartje, zoals bij een echte chatballon
			p = gc.CreatePath()
			if eigen:
				p.MoveToPoint(x + bb - 12, top + bh - 14)
				p.AddLineToPoint(x + bb + 8, top + bh)
				p.AddLineToPoint(x + bb - 22, top + bh - 2)
			else:
				p.MoveToPoint(x + 12, top + bh - 14)
				p.AddLineToPoint(x - 8, top + bh)
				p.AddLineToPoint(x + 22, top + bh - 2)
			p.CloseSubpath()
			gc.SetPen(wx.TRANSPARENT_PEN)
			gc.FillPath(p)
		tx, ty = x + 14, top + 8
		tekstkleur = KAART if eigen and not midden else TEKST
		if naam:
			gc.SetFont(lettertype(9, vet=True), naamkleur(naam))
			gc.DrawText(naam, tx, ty)
			ty += 18
		if antw:
			gc.SetPen(wx.TRANSPARENT_PEN)
			gc.SetBrush(wx.Brush(wx.Colour(0, 0, 0, 45)))
			gc.DrawRoundedRectangle(tx - 4, ty, bb - 20, 32, 6)
			gc.SetBrush(wx.Brush(GOUD_LICHT if not eigen else KAART))
			gc.DrawRectangle(tx - 4, ty, 3, 32)
			gc.SetFont(lettertype(8.5, schuin=True), tekstkleur)
			gc.DrawText(_afkappen(gc, antw, bb - 34), tx + 4, ty + 8)
			ty += 38
		schuin = b.get("soort") == "verwijderd"
		gc.SetFont(lettertype(9 if midden else 10.5, schuin=schuin), GRIJS if midden or schuin else tekstkleur)
		for r in regels:
			gc.DrawText(r, tx if not midden else x + 15, ty)
			ty += regelh
		if not midden:
			onder = self.tijd_van(b)
			status = self.status_van(b) if eigen else ""
			if status:
				onder += "  " + status
			gc.SetFont(lettertype(8), wx.Colour(60, 45, 10) if eigen else GRIJS)
			ow = gc.GetTextExtent(onder)[0]
			gc.DrawText(onder, x + bb - 12 - ow, top + bh - 20)


def bitmap_bol(grootte, kleur, teken_symbool=None, symbool_kleur=wx.WHITE):
	"""Rond 'balletje' (bijvoorbeeld de gouden verstuurknop) met een symbool erin."""
	bmp = wx.Bitmap(grootte, grootte, 32)
	bmp.UseAlpha()
	dc = wx.MemoryDC(bmp)
	dc.SetBackground(wx.Brush(wx.Colour(0, 0, 0, 0)))
	dc.Clear()
	gc = wx.GraphicsContext.Create(dc)
	if gc:
		s = float(grootte)
		stops = wx.GraphicsGradientStops(kleur.ChangeLightness(130), kleur.ChangeLightness(80))
		gc.SetBrush(gc.CreateRadialGradientBrush(s * 0.35, s * 0.3, s * 0.5, s * 0.5, s * 0.7, stops))
		gc.SetPen(wx.TRANSPARENT_PEN)
		gc.DrawEllipse(1, 1, s - 2, s - 2)
		if teken_symbool:
			teken_symbool(gc, s, symbool_kleur)
	dc.SelectObject(wx.NullBitmap)
	return bmp


def sym_versturen(gc, s, kleur):
	gc.SetBrush(wx.Brush(kleur))
	gc.SetPen(wx.TRANSPARENT_PEN)
	p = gc.CreatePath()
	p.MoveToPoint(s * 0.28, s * 0.26)
	p.AddLineToPoint(s * 0.76, s * 0.50)
	p.AddLineToPoint(s * 0.28, s * 0.74)
	p.AddLineToPoint(s * 0.36, s * 0.50)
	p.CloseSubpath()
	gc.FillPath(p)


def sym_microfoon(gc, s, kleur):
	gc.SetBrush(wx.Brush(kleur))
	gc.SetPen(wx.TRANSPARENT_PEN)
	gc.DrawRoundedRectangle(s * 0.41, s * 0.22, s * 0.18, s * 0.32, s * 0.09)
	gc.SetPen(wx.Pen(kleur, max(2, int(s * 0.06))))
	gc.SetBrush(wx.TRANSPARENT_BRUSH)
	p = gc.CreatePath()
	p.AddArc(s * 0.5, s * 0.45, s * 0.16, 0, math.pi, True)
	gc.StrokePath(p)
	gc.StrokeLine(s * 0.5, s * 0.61, s * 0.5, s * 0.74)


def sym_stip(gc, s, kleur):
	gc.SetBrush(wx.Brush(wx.Colour(230, 40, 40)))
	gc.SetPen(wx.Pen(kleur, 2))
	gc.DrawEllipse(s * 0.32, s * 0.32, s * 0.36, s * 0.36)


def sym_bellen(gc, s, kleur):
	gc.SetPen(wx.Pen(kleur, max(3, int(s * 0.1))))
	gc.SetBrush(wx.TRANSPARENT_BRUSH)
	p = gc.CreatePath()
	p.MoveToPoint(s * 0.34, s * 0.28)
	p.AddCurveToPoint(s * 0.24, s * 0.48, s * 0.52, s * 0.78, s * 0.72, s * 0.68)
	gc.StrokePath(p)


def sym_paperclip(gc, s, kleur):
	gc.SetPen(wx.Pen(kleur, max(2, int(s * 0.06))))
	gc.SetBrush(wx.TRANSPARENT_BRUSH)
	gc.DrawRoundedRectangle(s * 0.38, s * 0.24, s * 0.24, s * 0.52, s * 0.12)
	gc.DrawRoundedRectangle(s * 0.45, s * 0.34, s * 0.10, s * 0.30, s * 0.05)


def sym_zoeken(gc, s, kleur):
	gc.SetPen(wx.Pen(kleur, max(2, int(s * 0.07))))
	gc.SetBrush(wx.TRANSPARENT_BRUSH)
	gc.DrawEllipse(s * 0.28, s * 0.28, s * 0.30, s * 0.30)
	gc.StrokeLine(s * 0.54, s * 0.54, s * 0.72, s * 0.72)


def sym_terug(gc, s, kleur):
	gc.SetPen(wx.Pen(kleur, max(2, int(s * 0.08))))
	gc.StrokeLine(s * 0.30, s * 0.5, s * 0.70, s * 0.5)
	gc.StrokeLine(s * 0.30, s * 0.5, s * 0.46, s * 0.34)
	gc.StrokeLine(s * 0.30, s * 0.5, s * 0.46, s * 0.66)


def sym_plus(gc, s, kleur):
	gc.SetPen(wx.Pen(kleur, max(3, int(s * 0.09))))
	gc.StrokeLine(s * 0.5, s * 0.28, s * 0.5, s * 0.72)
	gc.StrokeLine(s * 0.28, s * 0.5, s * 0.72, s * 0.5)


def sym_groep(gc, s, kleur):
	gc.SetBrush(wx.Brush(kleur))
	gc.SetPen(wx.TRANSPARENT_PEN)
	for x in (0.34, 0.58):
		gc.DrawEllipse(s * (x - 0.07), s * 0.28, s * 0.14, s * 0.14)
		gc.DrawRoundedRectangle(s * (x - 0.11), s * 0.45, s * 0.22, s * 0.24, s * 0.08)


def sym_maan(gc, s, kleur):
	gc.SetBrush(wx.Brush(kleur))
	gc.SetPen(wx.TRANSPARENT_PEN)
	gc.DrawEllipse(s * 0.28, s * 0.28, s * 0.44, s * 0.44)
	gc.SetBrush(wx.Brush(wx.Colour(80, 70, 160)))
	gc.DrawEllipse(s * 0.40, s * 0.22, s * 0.40, s * 0.40)


def sym_kruis(gc, s, kleur):
	gc.SetPen(wx.Pen(kleur, max(2, int(s * 0.08))))
	gc.StrokeLine(s * 0.34, s * 0.34, s * 0.66, s * 0.66)
	gc.StrokeLine(s * 0.66, s * 0.34, s * 0.34, s * 0.66)


def sym_gesprek(gc, s, kleur):
	gc.SetBrush(wx.Brush(kleur))
	gc.SetPen(wx.TRANSPARENT_PEN)
	gc.DrawEllipse(s * 0.38, s * 0.38, s * 0.24, s * 0.24)


class StilleKnop(wx.Button):
	"""Knop die alleen een plaatje laat zien, maar voor NVDA wel een naam heeft.

	Met BU_NOTEXT tekent wx de tekst niet, maar het laat dan ook de Windows-tekst leeg, en dan
	zegt NVDA niets. Daarom zetten we de Windows-tekst er zelf in (die wordt niet getekend)."""

	def __init__(self, parent, label, **kw):
		super().__init__(parent, label=label, **kw)
		self.SetLabel(label)

	def SetLabel(self, label):
		self._naam = label
		try:
			super().SetLabel(label)
		except Exception:
			pass
		try:
			import ctypes
			ctypes.windll.user32.SetWindowTextW(self.GetHandle(), label)
		except Exception:
			pass

	def GetLabel(self):
		return getattr(self, "_naam", "") or super().GetLabel()


def ronde_knop(parent, label, functie, kleur, symbool, grootte=40, symbool_kleur=wx.WHITE):
	"""Ronde knop zonder zichtbare tekst. De tekst (label) is er wel: NVDA leest hem voor."""
	k = StilleKnop(parent, label, style=wx.BU_NOTEXT | wx.BORDER_NONE | wx.BU_EXACTFIT)
	k.SetBackgroundColour(parent.GetBackgroundColour())
	k.SetToolTip(label.replace("&", ""))
	k._bol = (kleur, symbool, grootte, symbool_kleur)
	zet_bol(k)
	k.Bind(wx.EVT_BUTTON, functie)
	return k


def zet_bol(k, kleur=None, symbool=None):
	oud = getattr(k, "_bol", (GOUD, None, 40, wx.WHITE))
	kleur = kleur or oud[0]
	symbool = symbool or oud[1]
	k._bol = (kleur, symbool, oud[2], oud[3])
	try:
		g = k.FromDIP(oud[2])
	except Exception:
		g = oud[2]
	try:
		bmp = bitmap_bol(g, kleur, symbool, oud[3])
		k.SetBitmap(bmp)
	except Exception:
		return
	try:
		k.SetBitmapCurrent(bitmap_bol(g, kleur.ChangeLightness(115), symbool, oud[3]))
		k.SetBitmapPressed(bitmap_bol(g, kleur.ChangeLightness(85), symbool, oud[3]))
		k.SetBitmapFocus(bitmap_bol(g, kleur.ChangeLightness(120), symbool, oud[3]))
	except Exception:
		pass
	k.SetMinSize((g + 4, g + 4))
	if isinstance(k, StilleKnop):
		k.SetLabel(k.GetLabel())


def bitmap_tab(tekst, actief, hoogte=30):
	"""Tabje (zoals 'Chats' en 'Oproepen' bovenaan) als plaatje."""
	dc0 = wx.MemoryDC(wx.Bitmap(1, 1))
	dc0.SetFont(lettertype(10, vet=True))
	tw, th = dc0.GetTextExtent(tekst)
	w = tw + 32
	bmp = wx.Bitmap(w, hoogte, 32)
	bmp.UseAlpha()
	dc = wx.MemoryDC(bmp)
	dc.SetBackground(wx.Brush(wx.Colour(0, 0, 0, 0)))
	dc.Clear()
	gc = wx.GraphicsContext.Create(dc)
	if gc:
		gc.SetPen(wx.Pen(GOUD, 2))
		gc.SetBrush(wx.Brush(GOUD) if actief else wx.Brush(wx.Colour(255, 255, 255, 12)))
		gc.DrawRoundedRectangle(1, 1, w - 2, hoogte - 2, (hoogte - 2) / 2)
		gc.SetFont(lettertype(10, vet=True), KAART if actief else TEKST)
		gc.DrawText(tekst, (w - tw) / 2, (hoogte - th) / 2)
	dc.SelectObject(wx.NullBitmap)
	return bmp


def tab_knop(parent, tekst, functie):
	k = StilleKnop(parent, tekst, style=wx.BU_NOTEXT | wx.BORDER_NONE | wx.BU_EXACTFIT)
	k.SetBackgroundColour(parent.GetBackgroundColour())
	k._tab = tekst
	zet_tab(k, False)
	k.Bind(wx.EVT_BUTTON, functie)
	return k


def zet_tab(k, actief):
	tekst = k._tab.replace("&", "")
	try:
		k.SetBitmap(bitmap_tab(tekst, actief))
	except Exception:
		return
	try:
		k.SetBitmapCurrent(bitmap_tab(tekst, True))
	except Exception:
		pass
	if isinstance(k, StilleKnop):
		# Voor NVDA: zeg ook welk tabje gekozen is
		k.SetLabel(k._tab + (" (" + GEKOZEN + ")" if actief else ""))


def donker_veld(ctrl):
	"""Invoervelden en keuzelijsten in de donkere stijl."""
	try:
		ctrl.SetBackgroundColour(VAK)
		ctrl.SetForegroundColour(TEKST)
	except Exception:
		pass
