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
BLAUW_KNOP = wx.Colour(40, 100, 240)   # verstuurknop, zoals Instagram
KAART = wx.Colour(11, 11, 13)         # zwart, zoals WhatsApp
VAK = wx.Colour(36, 36, 40)            # zoekbalk en invoerveld: donkergrijs
TEKST = wx.Colour(240, 240, 245)
GRIJS = wx.Colour(160, 160, 175)
GROEN = wx.Colour(37, 211, 102)       # accent zoals WhatsApp
GROEN_DONKER = wx.Colour(16, 70, 40)
ACCENT = wx.Colour(255, 255, 255)      # wit: gekozen filterknopjes
TELLER = wx.Colour(40, 100, 240)       # blauw zoals de verstuurknop: bolletjes met ongelezen, online
GELEZEN = wx.Colour(110, 215, 255)     # lichtblauwe vinkjes: gelezen
LED = (40, 140, 255)                   # blauw licht rond het scherm
LED_ROOD = (235, 30, 50)
LED_GEEL = (255, 200, 0)
EIGEN = wx.Colour(40, 100, 240)       # mijn ballonnen: blauw (zoals Instagram)
ANDER = wx.Colour(58, 58, 64)         # ballonnen van de ander: donkergrijs

ROOD = (215, 35, 60)
BLAUW = (35, 85, 215)
GEEL = (245, 195, 35)
_BEGIN = time.time()


def _meng(a, b, f):
	return wx.Colour(*(int(a[i] + (b[i] - a[i]) * f) for i in range(3)))


THEMAS = {
	# basis1, basis2, midden, golf-licht, golf-licht2, golf-donker, baan, donkerlaag
	"rood": ((120, 0, 18), (150, 8, 28), (225, 30, 50), (255, 90, 100), (255, 140, 140), (60, 0, 10), (255, 150, 150), (20, 0, 4)),
	"blauw": ((6, 30, 110), (10, 44, 140), (40, 110, 230), (110, 170, 255), (150, 200, 255), (2, 12, 50), (160, 200, 255), (2, 6, 24)),
}


def teken_golf(gc, w, h, donker=0, t=None, thema="rood"):
	"""Achtergrond die golft: van links naar rechts en van boven naar beneden (rood of blauw).
	donker (0-255) legt er een donkere laag over (zodat tekst goed leesbaar blijft)."""
	t = (time.time() - _BEGIN) if t is None else t
	gc.SetPen(wx.TRANSPARENT_PEN)
	if thema == "zwart":
		gc.SetBrush(wx.Brush(KAART))
		gc.DrawRectangle(0, 0, w, h)
		return
	k = THEMAS.get(thema, THEMAS["rood"])
	stops = wx.GraphicsGradientStops(wx.Colour(*k[0]), wx.Colour(*k[1]))
	stops.Add(wx.Colour(*k[2]), 0.5 + 0.2 * math.sin(t * 0.7))
	gc.SetBrush(gc.CreateLinearGradientBrush(0, 0, w, h, stops))
	gc.DrawRectangle(0, 0, w, h)
	# Golven die van links naar rechts lopen
	for laag, (snel, hoogte, kleur) in enumerate(((1.4, 0.35, k[3] + (45,)), (1.0, 0.62, k[4] + (35,)),
	                                              (0.7, 0.85, k[5] + (70,)))):
		p = gc.CreatePath()
		p.MoveToPoint(0, h)
		stappen = 28
		for i in range(stappen + 1):
			x = w * i / stappen
			p.AddLineToPoint(x, h * hoogte + math.sin(x / max(w, 1) * 8.0 - t * snel + laag * 1.7) * h * 0.07)
		p.AddLineToPoint(w, h)
		p.CloseSubpath()
		gc.SetBrush(wx.Brush(wx.Colour(*kleur)))
		gc.FillPath(p)
	# Lichte banen die van boven naar beneden lopen
	for n in range(2):
		pos = (((t * 0.12) + n * 0.55) % 1.3 - 0.15) * h
		baan = wx.GraphicsGradientStops(wx.Colour(*(k[6] + (0,))), wx.Colour(*(k[6] + (0,))))
		baan.Add(wx.Colour(*(k[6] + (55,))), 0.5)
		gc.SetBrush(gc.CreateLinearGradientBrush(0, pos - h * 0.12, 0, pos + h * 0.12, baan))
		gc.DrawRectangle(0, pos - h * 0.12, w, h * 0.24)
	if donker:
		gc.SetBrush(wx.Brush(wx.Colour(*(k[7] + (donker,)))))
		gc.DrawRectangle(0, 0, w, h)


def _punt_op_rand(d, x0, y0, x1, y1):
	"""Punt op afstand d langs de rand van een rechthoek (met de klok mee)."""
	bw, bh = x1 - x0, y1 - y0
	d %= 2 * (bw + bh)
	if d < bw:
		return x0 + d, y0
	d -= bw
	if d < bh:
		return x1, y0 + d
	d -= bh
	if d < bw:
		return x1 - d, y1
	return x0, y1 - (d - bw)


def teken_led_roodblauw(gc, w, h, rand=8, t=None):
	"""Ledlicht rondom het hele scherm: rood en blauw die als golfjes heen en terug bewegen."""
	t = (time.time() - _BEGIN) if t is None else t
	x0, y0, x1, y1 = rand, rand, w - rand, h - rand
	if x1 - x0 < 20 or y1 - y0 < 20:
		return
	omtrek = 2 * ((x1 - x0) + (y1 - y0))
	stukken = 120
	schuif = math.sin(t * 0.7) * omtrek * 0.35   # heen en terug
	golven = 4.0
	R, B = (235, 25, 45), (30, 110, 255)
	punten = [_punt_op_rand(omtrek * i / stukken, x0, y0, x1, y1) for i in range(stukken + 1)]
	for dik, alfa in ((12, 70), (5, 255)):
		for i in range(stukken):
			d = omtrek * (i + 0.5) / stukken
			f = (math.sin((d + schuif) / omtrek * 2 * math.pi * golven) + 1) / 2
			kleur = wx.Colour(int(R[0] + (B[0] - R[0]) * f), int(R[1] + (B[1] - R[1]) * f), int(R[2] + (B[2] - R[2]) * f), alfa)
			gc.SetPen(wx.Pen(kleur, dik))
			(ax, ay), (bx, by) = punten[i], punten[i + 1]
			gc.StrokeLine(ax, ay, bx, by)


def teken_led(gc, w, h, rand=8, t=None, kleur=None):
	"""Ledlicht (standaard blauw) dat rond het scherm draait."""
	t = (time.time() - _BEGIN) if t is None else t
	LED = kleur or globals()["LED"]
	x0, y0, x1, y1 = rand, rand, w - rand, h - rand
	if x1 - x0 < 20 or y1 - y0 < 20:
		return
	omtrek = 2 * ((x1 - x0) + (y1 - y0))
	gc.SetBrush(wx.TRANSPARENT_BRUSH)
	gc.SetPen(wx.Pen(wx.Colour(LED[0], LED[1], LED[2], 70), 2))
	gc.DrawRoundedRectangle(x0, y0, x1 - x0, y1 - y0, 10)
	kop = (t / 4.0) % 1.0 * omtrek     # één rondje in 4 seconden
	lengte = omtrek * 0.28
	stukken = 48
	for dik, sterkte in ((12, 0.25), (5, 0.9)):
		vorig = _punt_op_rand(kop - lengte, x0, y0, x1, y1)
		for i in range(1, stukken + 1):
			f = i / stukken
			p = _punt_op_rand(kop - lengte + lengte * f, x0, y0, x1, y1)
			a = int(255 * sterkte * f)
			kleur = wx.Colour(min(255, LED[0] + int(150 * f * f)), min(255, LED[1] + int(100 * f * f)),
			                  min(255, LED[2] + int(120 * f * f)), a)
			gc.SetPen(wx.Pen(kleur, dik))
			gc.StrokeLine(vorig[0], vorig[1], p[0], p[1])
			vorig = p


_FONTS = {}
GEKOZEN = "geselecteerd"  # wordt bij het starten vertaald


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
		try:
			self.DisableFocusFromKeyboard()
		except Exception:
			try:
				self.SetCanFocus(False)
			except Exception:
				pass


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
				teken_golf(gc, w, h, donker=self.DONKER, thema=getattr(self, "THEMA", "rood"))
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


_RONDE_FOTOS = {}


def rond_bitmap(data, grootte):
	"""Profielfoto (jpg/png als bytes) als rond plaatje."""
	sleutel = (zlib.crc32(data), grootte)
	if sleutel in _RONDE_FOTOS:
		return _RONDE_FOTOS[sleutel]
	bmp = None
	try:
		import io
		log_null = wx.LogNull()  # geen foutvensters bij een kapotte foto
		img = wx.Image(io.BytesIO(data))
		del log_null
		if img.IsOk():
			w, h = img.GetWidth(), img.GetHeight()
			z = min(w, h)
			img = img.GetSubImage(wx.Rect((w - z) // 2, (h - z) // 2, z, z)).Scale(grootte, grootte, wx.IMAGE_QUALITY_HIGH)
			if not img.HasAlpha():
				img.InitAlpha()
			r = grootte / 2.0
			for y in range(grootte):
				for x in range(grootte):
					d = math.hypot(x + 0.5 - r, y + 0.5 - r)
					if d > r:
						img.SetAlpha(x, y, 0)
					elif d > r - 1:
						img.SetAlpha(x, y, int(255 * (r - d)))
			bmp = wx.Bitmap(img)
	except Exception:
		bmp = None
	if len(_RONDE_FOTOS) > 300:
		_RONDE_FOTOS.clear()
	_RONDE_FOTOS[sleutel] = bmp
	return bmp


def teken_avatar(gc, cx, cy, r, naam, soort="persoon", letters="", foto=None):
	"""Rondje zoals bij WhatsApp: de profielfoto, of zonder foto een donkere kleur met een poppetje erin."""
	if foto:
		bmp = rond_bitmap(foto, int(2 * r))
		if bmp:
			gc.DrawBitmap(bmp, cx - r, cy - r, 2 * r, 2 * r)
			return
	kleur = naamkleur(naam)
	gc.SetPen(wx.TRANSPARENT_PEN)
	gc.SetBrush(wx.Brush(kleur.ChangeLightness(35)))
	gc.DrawEllipse(cx - r, cy - r, 2 * r, 2 * r)
	licht = kleur.ChangeLightness(135)
	if letters:
		gc.SetFont(lettertype(12, vet=True), licht)
		tw, th = gc.GetTextExtent(letters)
		gc.DrawText(letters, cx - tw / 2, cy - th / 2)
		return
	gc.SetBrush(wx.Brush(licht))
	if soort == "groep":
		for dx, schaal in ((-0.36, 0.8), (0.36, 0.8)):
			hr = r * 0.17 * schaal / 0.8
			gc.DrawEllipse(cx + dx * r - hr, cy - r * 0.38, 2 * hr, 2 * hr)
			p = gc.CreatePath()
			p.AddArc(cx + dx * r, cy + r * 0.32, r * 0.3, math.pi, 0, True)
			p.CloseSubpath()
			gc.FillPath(p)
		return
	hr = r * 0.2
	gc.DrawEllipse(cx - hr, cy - r * 0.42, 2 * hr, 2 * hr)
	p = gc.CreatePath()
	p.AddArc(cx, cy + r * 0.38, r * 0.38, math.pi, 0, True)
	p.CloseSubpath()
	gc.FillPath(p)


class ChatLijstWeergave(_Weergave):
	"""De chats zoals in WhatsApp: rondje met poppetje, naam groot en vet, laatste bericht, tijd en teller."""

	DONKER = 0
	THEMA = "zwart"
	HOOGTE = 78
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
		sleutel = it.get("sleutel", "")
		if gekozen:
			gc.SetPen(wx.Pen(ACCENT, 2) if focus else wx.TRANSPARENT_PEN)
			gc.SetBrush(wx.Brush(wx.Colour(255, 255, 255, 26)))
			gc.DrawRoundedRectangle(6, top + 3, w - 12, h - 6, 14)
		r = 26
		cx, cy = 16 + r, top + h / 2
		soort = "groep" if sleutel.startswith("groep:") else "persoon"
		teken_avatar(gc, cx, cy, r, naam, soort, it.get("letters", ""), it.get("foto"))
		if it.get("online"):
			gc.SetPen(wx.Pen(wx.Colour(20, 0, 4), 2))
			gc.SetBrush(wx.Brush(TELLER))
			gc.DrawEllipse(cx + r * 0.5, cy + r * 0.5, 14, 14)
		x = cx + r + 14
		ongelezen = it.get("ongelezen")
		# Tijd rechtsboven (groen als er iets ongelezen is)
		gc.SetFont(lettertype(10, vet=bool(ongelezen)), wx.Colour(90, 150, 255) if ongelezen else wx.Colour(235, 235, 235))
		tijd = it.get("tijd", "")
		tijd_b = gc.GetTextExtent(tijd)[0]
		gc.DrawText(tijd, w - 18 - tijd_b, top + 15)
		# Naam: groot en vet
		gc.SetFont(lettertype(13, vet=True), wx.WHITE)
		gc.DrawText(_afkappen(gc, naam, w - x - tijd_b - 30), x, top + 11)
		# Laatste bericht (grijs) en groene teller
		rechts = 18
		if ongelezen:
			teller = str(ongelezen)
			gc.SetFont(lettertype(9.5, vet=True), wx.WHITE)
			bt, bh = gc.GetTextExtent(teller)
			bw = max(24, bt + 12)
			gc.SetPen(wx.TRANSPARENT_PEN)
			gc.SetBrush(wx.Brush(TELLER))
			gc.DrawRoundedRectangle(w - 18 - bw, top + 42, bw, 22, 11)
			gc.DrawText(teller, w - 18 - bw + (bw - bt) / 2, top + 42 + (22 - bh) / 2)
			rechts += bw + 8
		if it.get("vast"):
			gc.SetBrush(wx.Brush(GRIJS))
			gc.DrawEllipse(w - rechts - 10, top + 49, 8, 8)
			rechts += 16
		vx = x
		vinkjes = it.get("vinkjes")
		if vinkjes:
			gc.SetPen(wx.Pen(GELEZEN if vinkjes == "gelezen" else wx.Colour(170, 170, 175), 2))
			for dx in ((0, 6) if vinkjes != "verstuurd" else (0,)):
				gc.StrokeLine(vx + dx, top + 52, vx + dx + 4, top + 56)
				gc.StrokeLine(vx + dx + 4, top + 56, vx + dx + 11, top + 47)
			vx += 24 if vinkjes != "verstuurd" else 17
		icoon = it.get("icoon")
		sym = {"oproep": sym_telefoon, "oproep_gemist": sym_telefoon, "spraak": sym_microfoon, "foto": sym_camera,
		       "document": sym_document, "bestand": sym_paperclip, "link": sym_link}.get(icoon)
		if sym:
			s_ = 22.0
			gc.PushState()
			gc.Translate(vx - 3, top + 40)
			sym(gc, s_, wx.Colour(235, 70, 80) if icoon == "oproep_gemist" else wx.Colour(200, 200, 205))
			gc.PopState()
			vx += 20
		gc.SetFont(lettertype(10.5), wx.Colour(235, 235, 235))
		gc.DrawText(_afkappen(gc, it.get("voorbeeld", ""), w - vx - rechts), vx, top + 43)
		# Dunne lijn tussen de chats
		gc.SetPen(wx.Pen(wx.Colour(255, 255, 255, 22), 1))
		gc.StrokeLine(x, top + h - 1, w - 12, top + h - 1)


class BerichtenWeergave(_Weergave):
	"""Berichten als chatballonnen: die van jou rechts in goud, die van de ander links."""

	DONKER = 0
	THEMA = "zwart"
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
		gc.SetPen(wx.Pen(wx.WHITE, 2) if gekozen and focus else (wx.Pen(wx.Colour(200, 200, 205), 1) if gekozen else wx.TRANSPARENT_PEN))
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
		tekstkleur = TEKST
		if naam:
			gc.SetFont(lettertype(9, vet=True), naamkleur(naam))
			gc.DrawText(naam, tx, ty)
			ty += 18
		if antw:
			gc.SetPen(wx.TRANSPARENT_PEN)
			gc.SetBrush(wx.Brush(wx.Colour(0, 0, 0, 45)))
			gc.DrawRoundedRectangle(tx - 4, ty, bb - 20, 32, 6)
			gc.SetBrush(wx.Brush(wx.WHITE))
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
			gc.SetFont(lettertype(8), wx.Colour(215, 225, 250) if eigen else GRIJS)
			if status:
				# Vinkjes zoals WhatsApp: lichtblauw als het gelezen is
				gc.SetFont(lettertype(8.5, vet=True), GELEZEN if b.get("gelezen") else wx.Colour(215, 225, 250))
				sw = gc.GetTextExtent(status)[0]
				gc.DrawText(status, x + bb - 12 - sw, top + bh - 20)
				gc.SetFont(lettertype(8), wx.Colour(215, 225, 250))
				ow = gc.GetTextExtent(onder)[0]
				gc.DrawText(onder, x + bb - 12 - sw - 8 - ow, top + bh - 20)
			else:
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


def zet_naam(knop, label):
	"""Naam voor NVDA van een knop die alleen een plaatje laat zien.

	Met BU_NOTEXT laat wx de Windows-tekst leeg en dan zegt NVDA niets; daarom zetten we die
	tekst er zelf in (hij wordt niet getekend)."""
	knop._naam = label
	try:
		knop.SetLabel(label)
	except Exception:
		pass
	try:
		import ctypes
		ctypes.windll.user32.SetWindowTextW(knop.GetHandle(), label)
	except Exception:
		pass


def naam_van(knop):
	return getattr(knop, "_naam", "") or knop.GetLabel()


def StilleKnop(parent, label, **kw):
	k = wx.Button(parent, label=label, **kw)
	zet_naam(k, label)
	return k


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
	if hasattr(k, "_naam"):
		zet_naam(k, k._naam)


def bitmap_tab(tekst, actief, hoogte=34):
	"""Filterknopje als pilletje (Alle, Ongelezen, Favorieten, Groepen), zoals in WhatsApp."""
	dc0 = wx.MemoryDC(wx.Bitmap(1, 1))
	dc0.SetFont(lettertype(11, vet=True))
	tw, th = dc0.GetTextExtent(tekst)
	w = tw + 30
	bmp = wx.Bitmap(w, hoogte, 32)
	bmp.UseAlpha()
	dc = wx.MemoryDC(bmp)
	dc.SetBackground(wx.Brush(wx.Colour(0, 0, 0, 0)))
	dc.Clear()
	gc = wx.GraphicsContext.Create(dc)
	if gc:
		gc.SetPen(wx.Pen(ACCENT, 1) if actief else wx.Pen(wx.Colour(255, 255, 255, 40), 1))
		gc.SetBrush(wx.Brush(ACCENT if actief else wx.Colour(255, 255, 255, 22)))
		gc.DrawRoundedRectangle(1, 1, w - 2, hoogte - 2, (hoogte - 2) / 2)
		gc.SetFont(lettertype(11, vet=True), wx.Colour(15, 15, 15) if actief else wx.Colour(225, 215, 218))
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
	if hasattr(k, "_naam"):
		# Voor NVDA: zeg ook welk tabje gekozen is
		zet_naam(k, k._tab + (" (" + GEKOZEN + ")" if actief else ""))


def donker_veld(ctrl):
	"""Invoervelden en keuzelijsten in de donkere stijl."""
	try:
		ctrl.SetBackgroundColour(VAK)
		ctrl.SetForegroundColour(TEKST)
	except Exception:
		pass


# ---------- extra symbolen ----------
def sym_chats(gc, s, kleur):
	gc.SetPen(wx.Pen(kleur, max(2, int(s * 0.07))))
	gc.SetBrush(wx.TRANSPARENT_BRUSH)
	gc.DrawRoundedRectangle(s * 0.22, s * 0.24, s * 0.56, s * 0.40, s * 0.16)
	p = gc.CreatePath()
	p.MoveToPoint(s * 0.34, s * 0.62)
	p.AddLineToPoint(s * 0.28, s * 0.78)
	p.AddLineToPoint(s * 0.48, s * 0.64)
	gc.StrokePath(p)


def sym_telefoon(gc, s, kleur):
	gc.SetPen(wx.Pen(kleur, max(2, int(s * 0.08))))
	gc.SetBrush(wx.TRANSPARENT_BRUSH)
	p = gc.CreatePath()
	p.MoveToPoint(s * 0.32, s * 0.24)
	p.AddCurveToPoint(s * 0.18, s * 0.46, s * 0.52, s * 0.82, s * 0.74, s * 0.68)
	gc.StrokePath(p)
	gc.StrokeLine(s * 0.28, s * 0.24, s * 0.38, s * 0.36)
	gc.StrokeLine(s * 0.74, s * 0.68, s * 0.62, s * 0.60)


def sym_tandwiel(gc, s, kleur):
	gc.SetPen(wx.Pen(kleur, max(2, int(s * 0.07))))
	gc.SetBrush(wx.TRANSPARENT_BRUSH)
	gc.DrawEllipse(s * 0.36, s * 0.36, s * 0.28, s * 0.28)
	for n in range(8):
		a = n * math.pi / 4
		gc.StrokeLine(s * 0.5 + math.cos(a) * s * 0.18, s * 0.5 + math.sin(a) * s * 0.18,
		              s * 0.5 + math.cos(a) * s * 0.28, s * 0.5 + math.sin(a) * s * 0.28)


def sym_persoon(gc, s, kleur):
	gc.SetBrush(wx.Brush(kleur))
	gc.SetPen(wx.TRANSPARENT_PEN)
	gc.DrawEllipse(s * 0.40, s * 0.24, s * 0.20, s * 0.20)
	p = gc.CreatePath()
	p.AddArc(s * 0.5, s * 0.70, s * 0.20, math.pi, 0, True)
	p.CloseSubpath()
	gc.FillPath(p)


def sym_verbod(gc, s, kleur):
	gc.SetPen(wx.Pen(kleur, max(2, int(s * 0.07))))
	gc.SetBrush(wx.TRANSPARENT_BRUSH)
	gc.DrawEllipse(s * 0.28, s * 0.28, s * 0.44, s * 0.44)
	gc.StrokeLine(s * 0.36, s * 0.36, s * 0.64, s * 0.64)


# ---------- balk onderaan (Chats, Oproepen, Instellingen) ----------
BALK = wx.Colour(30, 30, 34)


def bitmap_nav(tekst, symbool, actief, teller=0, breedte=96, hoogte=58):
	bmp = wx.Bitmap(breedte, hoogte, 32)
	bmp.UseAlpha()
	dc = wx.MemoryDC(bmp)
	dc.SetBackground(wx.Brush(BALK))
	dc.Clear()
	gc = wx.GraphicsContext.Create(dc)
	if gc:
		if actief:
			gc.SetPen(wx.TRANSPARENT_PEN)
			gc.SetBrush(wx.Brush(wx.Colour(62, 62, 70)))
			gc.DrawRoundedRectangle(4, 3, breedte - 8, hoogte - 6, (hoogte - 6) / 2)
		s = 30.0
		gc.PushState()
		gc.Translate((breedte - s) / 2, 4)
		symbool(gc, s, wx.WHITE if actief else wx.Colour(215, 215, 220))
		gc.PopState()
		gc.SetFont(lettertype(9, vet=actief), wx.WHITE if actief else wx.Colour(215, 215, 220))
		tw, th = gc.GetTextExtent(tekst)
		gc.DrawText(tekst, (breedte - tw) / 2, hoogte - th - 5)
		if teller:
			t = str(teller) if teller < 1000 else "999+"
			gc.SetFont(lettertype(8, vet=True), wx.WHITE)
			bt, bh = gc.GetTextExtent(t)
			bw = max(18, bt + 10)
			gc.SetPen(wx.Pen(BALK, 2))
			gc.SetBrush(wx.Brush(TELLER))
			bx = breedte / 2 + 4
			gc.DrawRoundedRectangle(bx, 2, bw, 18, 9)
			gc.DrawText(t, bx + (bw - bt) / 2, 2 + (18 - bh) / 2)
	dc.SelectObject(wx.NullBitmap)
	return bmp


def maak_balk(parent):
	"""Afgeronde donkere balk; de knoppen komen erop."""
	balk = wx.Panel(parent, style=wx.TAB_TRAVERSAL)
	balk.SetBackgroundColour(BALK)
	balk.SetBackgroundStyle(wx.BG_STYLE_PAINT)

	def teken(event):
		dc = wx.AutoBufferedPaintDC(balk)
		try:
			dc.SetBackground(wx.Brush(parent.GetBackgroundColour()))
			dc.Clear()
			gc = wx.GraphicsContext.Create(dc)
			w, h = balk.GetClientSize()
			if gc and w > 0 and h > 0:
				gc.SetPen(wx.Pen(wx.Colour(255, 255, 255, 30), 1))
				gc.SetBrush(wx.Brush(BALK))
				gc.DrawRoundedRectangle(0.5, 0.5, w - 1, h - 1, min(h / 2, 30))
		except Exception:
			pass
	balk.Bind(wx.EVT_PAINT, teken)
	return balk


def nav_knop(parent, tekst, symbool, functie):
	k = StilleKnop(parent, tekst, style=wx.BU_NOTEXT | wx.BORDER_NONE | wx.BU_EXACTFIT)
	k.SetBackgroundColour(BALK)
	k._nav = (tekst, symbool)
	zet_nav(k, False)
	k.Bind(wx.EVT_BUTTON, functie)
	return k


def zet_nav(k, actief, teller=0):
	tekst, symbool = k._nav
	staat = (actief, teller)
	if getattr(k, "_nav_staat", None) == staat:
		return
	k._nav_staat = staat
	schoon = tekst.replace("&", "")
	try:
		k.SetBitmap(bitmap_nav(schoon, symbool, actief, teller))
		k.SetBitmapCurrent(bitmap_nav(schoon, symbool, True, teller))
	except Exception:
		pass
	naam = tekst
	if teller:
		naam += ", %d" % teller
	if actief:
		naam += " (" + GEKOZEN + ")"
	zet_naam(k, naam)


# ---------- brede knoppen voor de instellingen ----------
def bitmap_rij(tekst, symbool, kleur, breedte=420, hoogte=56):
	bmp = wx.Bitmap(breedte, hoogte, 32)
	bmp.UseAlpha()
	dc = wx.MemoryDC(bmp)
	dc.SetBackground(wx.Brush(wx.Colour(0, 0, 0, 0)))
	dc.Clear()
	gc = wx.GraphicsContext.Create(dc)
	if gc:
		gc.SetPen(wx.Pen(wx.Colour(255, 255, 255, 30), 1))
		gc.SetBrush(wx.Brush(wx.Colour(255, 255, 255, 20)))
		gc.DrawRoundedRectangle(1, 1, breedte - 2, hoogte - 2, 14)
		s = 38.0
		gc.SetPen(wx.TRANSPARENT_PEN)
		gc.SetBrush(wx.Brush(kleur))
		gc.DrawEllipse(10, (hoogte - s) / 2, s, s)
		gc.PushState()
		gc.Translate(10, (hoogte - s) / 2)
		symbool(gc, s, wx.WHITE)
		gc.PopState()
		gc.SetFont(lettertype(12, vet=True), wx.WHITE)
		tw, th = gc.GetTextExtent(tekst)
		gc.DrawText(tekst, 10 + s + 14, (hoogte - th) / 2)
	dc.SelectObject(wx.NullBitmap)
	return bmp


def rij_knop(parent, tekst, symbool, kleur, functie):
	k = StilleKnop(parent, tekst, style=wx.BU_NOTEXT | wx.BORDER_NONE | wx.BU_EXACTFIT)
	k.SetBackgroundColour(parent.GetBackgroundColour())
	zet_rij(k, tekst, symbool, kleur)
	k.Bind(wx.EVT_BUTTON, functie)
	return k


def zet_rij(k, tekst, symbool=None, kleur=None):
	oud = getattr(k, "_rij", (tekst, symbool, kleur))
	symbool = symbool or oud[1]
	kleur = kleur or oud[2]
	k._rij = (tekst, symbool, kleur)
	schoon = tekst.replace("&", "")
	try:
		k.SetBitmap(bitmap_rij(schoon, symbool, kleur))
		k.SetBitmapCurrent(bitmap_rij(schoon, symbool, kleur.ChangeLightness(120)))
		k.SetBitmapFocus(bitmap_rij(schoon, symbool, kleur.ChangeLightness(130)))
	except Exception:
		pass
	zet_naam(k, tekst)


def bitmap_avatar(grootte, naam, soort="persoon", letters="", foto=None, achtergrond=None):
	"""Groot rond profielplaatje (voor het profiel en de instellingen)."""
	bmp = wx.Bitmap(grootte, grootte, 32)
	bmp.UseAlpha()
	dc = wx.MemoryDC(bmp)
	dc.SetBackground(wx.Brush(achtergrond or wx.Colour(0, 0, 0, 0)))
	dc.Clear()
	gc = wx.GraphicsContext.Create(dc)
	if gc:
		teken_avatar(gc, grootte / 2.0, grootte / 2.0, grootte / 2.0 - 1, naam, soort, letters, foto)
	dc.SelectObject(wx.NullBitmap)
	return bmp


def bitmap_zilver(tekst, grootte=20, achtergrond=None):
	"""Tekst in glimmend zilver (de naam van de app)."""
	dc0 = wx.MemoryDC(wx.Bitmap(1, 1))
	dc0.SetFont(lettertype(grootte, vet=True))
	tw, th = dc0.GetTextExtent(tekst)
	w, h = tw + 8, th + 6
	bmp = wx.Bitmap(w, h, 32)
	bmp.UseAlpha()
	dc = wx.MemoryDC(bmp)
	dc.SetBackground(wx.Brush(achtergrond or wx.Colour(0, 0, 0, 0)))
	dc.Clear()
	gc = wx.GraphicsContext.Create(dc)
	if gc:
		# Zachte schaduw, daarna zilver: van boven licht naar onder donker, met een glansstreep in het midden
		gc.SetFont(lettertype(grootte, vet=True), wx.Colour(0, 0, 0, 120))
		gc.DrawText(tekst, 5, 4)
		lagen = 8
		for i in range(lagen):
			f_i = i / float(lagen - 1)
			g = int(250 - 95 * f_i + (45 if 0.35 < f_i < 0.6 else 0))
			gc.Clip(0, 3 + th * i / lagen, w, th / lagen + 1)
			gc.SetFont(lettertype(grootte, vet=True), wx.Colour(min(255, g), min(255, g + 3), min(255, g + 8)))
			gc.DrawText(tekst, 4, 3)
			gc.ResetClip()
	dc.SelectObject(wx.NullBitmap)
	return bmp


# ---------- nog meer symbolen ----------
def sym_ster(gc, s, kleur):
	gc.SetBrush(wx.Brush(kleur))
	gc.SetPen(wx.TRANSPARENT_PEN)
	p = gc.CreatePath()
	for i in range(10):
		a = -math.pi / 2 + i * math.pi / 5
		rr = s * (0.26 if i % 2 == 0 else 0.11)
		x, y = s * 0.5 + math.cos(a) * rr, s * 0.52 + math.sin(a) * rr
		if i == 0:
			p.MoveToPoint(x, y)
		else:
			p.AddLineToPoint(x, y)
	p.CloseSubpath()
	gc.FillPath(p)


def sym_potlood(gc, s, kleur):
	gc.SetPen(wx.Pen(kleur, max(3, int(s * 0.09))))
	gc.StrokeLine(s * 0.32, s * 0.68, s * 0.66, s * 0.34)
	gc.SetPen(wx.Pen(kleur, max(1, int(s * 0.04))))
	gc.StrokeLine(s * 0.28, s * 0.72, s * 0.34, s * 0.70)


def sym_prullenbak(gc, s, kleur):
	gc.SetPen(wx.Pen(kleur, max(2, int(s * 0.06))))
	gc.SetBrush(wx.TRANSPARENT_BRUSH)
	gc.StrokeLine(s * 0.30, s * 0.32, s * 0.70, s * 0.32)
	gc.StrokeLine(s * 0.44, s * 0.26, s * 0.56, s * 0.26)
	gc.DrawRoundedRectangle(s * 0.35, s * 0.36, s * 0.30, s * 0.36, s * 0.05)


def sym_punaise(gc, s, kleur):
	gc.SetBrush(wx.Brush(kleur))
	gc.SetPen(wx.Pen(kleur, max(2, int(s * 0.06))))
	gc.DrawEllipse(s * 0.38, s * 0.24, s * 0.24, s * 0.24)
	gc.StrokeLine(s * 0.5, s * 0.48, s * 0.5, s * 0.76)


def sym_deur(gc, s, kleur):
	gc.SetPen(wx.Pen(kleur, max(2, int(s * 0.06))))
	gc.SetBrush(wx.TRANSPARENT_BRUSH)
	gc.DrawRectangle(s * 0.30, s * 0.26, s * 0.26, s * 0.48)
	gc.StrokeLine(s * 0.50, s * 0.5, s * 0.74, s * 0.5)
	gc.StrokeLine(s * 0.74, s * 0.5, s * 0.66, s * 0.42)
	gc.StrokeLine(s * 0.74, s * 0.5, s * 0.66, s * 0.58)


def sym_media(gc, s, kleur):
	gc.SetPen(wx.Pen(kleur, max(2, int(s * 0.06))))
	gc.SetBrush(wx.TRANSPARENT_BRUSH)
	gc.DrawRoundedRectangle(s * 0.24, s * 0.28, s * 0.52, s * 0.44, s * 0.06)
	gc.SetBrush(wx.Brush(kleur))
	gc.SetPen(wx.TRANSPARENT_PEN)
	p = gc.CreatePath()
	p.MoveToPoint(s * 0.28, s * 0.68)
	p.AddLineToPoint(s * 0.44, s * 0.48)
	p.AddLineToPoint(s * 0.56, s * 0.60)
	p.AddLineToPoint(s * 0.62, s * 0.54)
	p.AddLineToPoint(s * 0.72, s * 0.68)
	p.CloseSubpath()
	gc.FillPath(p)
	gc.DrawEllipse(s * 0.58, s * 0.34, s * 0.08, s * 0.08)


def sym_camera(gc, s, kleur):
	gc.SetPen(wx.Pen(kleur, max(2, int(s * 0.06))))
	gc.SetBrush(wx.TRANSPARENT_BRUSH)
	gc.DrawRoundedRectangle(s * 0.24, s * 0.34, s * 0.52, s * 0.36, s * 0.08)
	gc.DrawEllipse(s * 0.40, s * 0.40, s * 0.20, s * 0.20)
	gc.StrokeLine(s * 0.40, s * 0.34, s * 0.44, s * 0.27)
	gc.StrokeLine(s * 0.44, s * 0.27, s * 0.56, s * 0.27)
	gc.StrokeLine(s * 0.56, s * 0.27, s * 0.60, s * 0.34)


def sym_info(gc, s, kleur):
	gc.SetBrush(wx.Brush(kleur))
	gc.SetPen(wx.TRANSPARENT_PEN)
	gc.DrawEllipse(s * 0.455, s * 0.26, s * 0.09, s * 0.09)
	gc.DrawRoundedRectangle(s * 0.46, s * 0.40, s * 0.08, s * 0.34, s * 0.03)


def sym_oog(gc, s, kleur):
	gc.SetPen(wx.Pen(kleur, max(2, int(s * 0.06))))
	gc.SetBrush(wx.TRANSPARENT_BRUSH)
	p = gc.CreatePath()
	p.MoveToPoint(s * 0.22, s * 0.5)
	p.AddQuadCurveToPoint(s * 0.5, s * 0.22, s * 0.78, s * 0.5)
	p.AddQuadCurveToPoint(s * 0.5, s * 0.78, s * 0.22, s * 0.5)
	gc.StrokePath(p)
	gc.SetBrush(wx.Brush(kleur))
	gc.DrawEllipse(s * 0.43, s * 0.43, s * 0.14, s * 0.14)


def sym_persoon_plus(gc, s, kleur):
	sym_persoon(gc, s * 0.9, kleur)
	gc.SetPen(wx.Pen(kleur, max(2, int(s * 0.06))))
	gc.StrokeLine(s * 0.70, s * 0.58, s * 0.70, s * 0.78)
	gc.StrokeLine(s * 0.60, s * 0.68, s * 0.80, s * 0.68)


def sym_persoon_min(gc, s, kleur):
	sym_persoon(gc, s * 0.9, kleur)
	gc.SetPen(wx.Pen(kleur, max(2, int(s * 0.06))))
	gc.StrokeLine(s * 0.60, s * 0.68, s * 0.80, s * 0.68)


def sym_video(gc, s, kleur):
	gc.SetPen(wx.Pen(kleur, max(2, int(s * 0.07))))
	gc.SetBrush(wx.TRANSPARENT_BRUSH)
	gc.DrawRoundedRectangle(s * 0.20, s * 0.32, s * 0.40, s * 0.36, s * 0.06)
	gc.SetBrush(wx.Brush(kleur))
	gc.SetPen(wx.TRANSPARENT_PEN)
	p = gc.CreatePath()
	p.MoveToPoint(s * 0.62, s * 0.46)
	p.AddLineToPoint(s * 0.80, s * 0.34)
	p.AddLineToPoint(s * 0.80, s * 0.66)
	p.AddLineToPoint(s * 0.62, s * 0.54)
	p.CloseSubpath()
	gc.FillPath(p)


def sym_document(gc, s, kleur):
	gc.SetPen(wx.Pen(kleur, max(2, int(s * 0.07))))
	gc.SetBrush(wx.TRANSPARENT_BRUSH)
	gc.DrawRoundedRectangle(s * 0.30, s * 0.22, s * 0.40, s * 0.56, s * 0.05)
	for y in (0.40, 0.52, 0.64):
		gc.StrokeLine(s * 0.38, s * y, s * 0.62, s * y)


def sym_link(gc, s, kleur):
	gc.SetPen(wx.Pen(kleur, max(2, int(s * 0.07))))
	gc.SetBrush(wx.TRANSPARENT_BRUSH)
	gc.DrawRoundedRectangle(s * 0.20, s * 0.40, s * 0.34, s * 0.20, s * 0.10)
	gc.DrawRoundedRectangle(s * 0.46, s * 0.40, s * 0.34, s * 0.20, s * 0.10)


def sym_ophangen(gc, s, kleur):
	"""Telefoonhoorn liggend (ophangen of weigeren)."""
	gc.SetPen(wx.Pen(kleur, max(3, int(s * 0.11))))
	gc.SetBrush(wx.TRANSPARENT_BRUSH)
	p = gc.CreatePath()
	p.MoveToPoint(s * 0.24, s * 0.58)
	p.AddCurveToPoint(s * 0.30, s * 0.40, s * 0.70, s * 0.40, s * 0.76, s * 0.58)
	gc.StrokePath(p)
	gc.SetBrush(wx.Brush(kleur))
	gc.SetPen(wx.TRANSPARENT_PEN)
	gc.DrawRoundedRectangle(s * 0.20, s * 0.54, s * 0.14, s * 0.10, s * 0.03)
	gc.DrawRoundedRectangle(s * 0.66, s * 0.54, s * 0.14, s * 0.10, s * 0.03)


def sym_scherm(gc, s, kleur):
	"""Beeldscherm met een pijltje omhoog (scherm delen)."""
	gc.SetPen(wx.Pen(kleur, max(2, int(s * 0.06))))
	gc.SetBrush(wx.TRANSPARENT_BRUSH)
	gc.DrawRoundedRectangle(s * 0.22, s * 0.26, s * 0.56, s * 0.38, s * 0.05)
	gc.StrokeLine(s * 0.40, s * 0.74, s * 0.60, s * 0.74)
	gc.StrokeLine(s * 0.50, s * 0.64, s * 0.50, s * 0.74)
	gc.StrokeLine(s * 0.50, s * 0.36, s * 0.50, s * 0.54)
	gc.StrokeLine(s * 0.50, s * 0.36, s * 0.43, s * 0.43)
	gc.StrokeLine(s * 0.50, s * 0.36, s * 0.57, s * 0.43)


def sym_luidspreker(gc, s, kleur):
	gc.SetBrush(wx.Brush(kleur))
	gc.SetPen(wx.TRANSPARENT_PEN)
	p = gc.CreatePath()
	p.MoveToPoint(s * 0.24, s * 0.42)
	p.AddLineToPoint(s * 0.34, s * 0.42)
	p.AddLineToPoint(s * 0.48, s * 0.30)
	p.AddLineToPoint(s * 0.48, s * 0.70)
	p.AddLineToPoint(s * 0.34, s * 0.58)
	p.AddLineToPoint(s * 0.24, s * 0.58)
	p.CloseSubpath()
	gc.FillPath(p)
	gc.SetPen(wx.Pen(kleur, max(2, int(s * 0.05))))
	gc.SetBrush(wx.TRANSPARENT_BRUSH)
	for r in (0.12, 0.22):
		q = gc.CreatePath()
		q.AddArc(s * 0.50, s * 0.50, s * r, -0.8, 0.8, True)
		gc.StrokePath(q)


def sym_mic_uit(gc, s, kleur):
	sym_microfoon(gc, s, kleur)
	gc.SetPen(wx.Pen(kleur, max(2, int(s * 0.07))))
	gc.StrokeLine(s * 0.28, s * 0.24, s * 0.72, s * 0.76)
