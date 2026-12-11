# Patron Chat - kleine pictogrammen voor de knoppen (zelf getekend, dus geen extra bestanden nodig).
# NVDA leest pictogrammen niet voor; ze zijn alleen voor wie meekijkt.

import wx

GOUD = wx.Colour(196, 148, 40)
DONKER = wx.Colour(60, 60, 60)
GROEN = wx.Colour(46, 160, 67)
ROOD = wx.Colour(210, 60, 60)


def _teken(grootte, functie):
	bmp = wx.Bitmap(grootte, grootte, 32)
	bmp.UseAlpha()
	dc = wx.MemoryDC(bmp)
	dc.SetBackground(wx.Brush(wx.Colour(0, 0, 0, 0)))
	dc.Clear()
	gc = wx.GraphicsContext.Create(dc)
	if gc:
		gc.SetAntialiasMode(wx.ANTIALIAS_DEFAULT)
		functie(gc, float(grootte))
	dc.SelectObject(wx.NullBitmap)
	return bmp


def _versturen(gc, s):
	# Papieren vliegtuigje
	gc.SetBrush(wx.Brush(GOUD))
	gc.SetPen(wx.TRANSPARENT_PEN)
	p = gc.CreatePath()
	p.MoveToPoint(s * 0.08, s * 0.45)
	p.AddLineToPoint(s * 0.92, s * 0.10)
	p.AddLineToPoint(s * 0.62, s * 0.90)
	p.AddLineToPoint(s * 0.48, s * 0.58)
	p.CloseSubpath()
	gc.FillPath(p)


def _bellen(gc, s):
	# Telefoonhoorn
	gc.SetPen(wx.Pen(GROEN, max(2, int(s * 0.16)), wx.PENSTYLE_SOLID))
	gc.SetBrush(wx.TRANSPARENT_BRUSH)
	p = gc.CreatePath()
	p.MoveToPoint(s * 0.22, s * 0.18)
	p.AddCurveToPoint(s * 0.05, s * 0.45, s * 0.50, s * 0.95, s * 0.80, s * 0.78)
	gc.StrokePath(p)
	gc.SetBrush(wx.Brush(GROEN))
	gc.SetPen(wx.TRANSPARENT_PEN)
	gc.DrawEllipse(s * 0.10, s * 0.08, s * 0.24, s * 0.24)
	gc.DrawEllipse(s * 0.70, s * 0.66, s * 0.24, s * 0.24)


def _microfoon(gc, s):
	gc.SetBrush(wx.Brush(ROOD))
	gc.SetPen(wx.TRANSPARENT_PEN)
	gc.DrawRoundedRectangle(s * 0.36, s * 0.06, s * 0.28, s * 0.50, s * 0.14)
	gc.SetPen(wx.Pen(DONKER, max(1, int(s * 0.08))))
	gc.SetBrush(wx.TRANSPARENT_BRUSH)
	p = gc.CreatePath()
	p.AddArc(s * 0.5, s * 0.40, s * 0.26, 0, 3.14159, True)
	gc.StrokePath(p)
	gc.StrokeLine(s * 0.5, s * 0.66, s * 0.5, s * 0.86)
	gc.StrokeLine(s * 0.32, s * 0.88, s * 0.68, s * 0.88)


def _bestand(gc, s):
	# Paperclip
	gc.SetPen(wx.Pen(DONKER, max(1, int(s * 0.09))))
	gc.SetBrush(wx.TRANSPARENT_BRUSH)
	gc.DrawRoundedRectangle(s * 0.30, s * 0.08, s * 0.36, s * 0.80, s * 0.18)
	gc.DrawRoundedRectangle(s * 0.40, s * 0.22, s * 0.16, s * 0.50, s * 0.08)


def _zoeken(gc, s):
	gc.SetPen(wx.Pen(DONKER, max(2, int(s * 0.11))))
	gc.SetBrush(wx.TRANSPARENT_BRUSH)
	gc.DrawEllipse(s * 0.12, s * 0.12, s * 0.48, s * 0.48)
	gc.StrokeLine(s * 0.54, s * 0.54, s * 0.88, s * 0.88)


def _opties(gc, s):
	gc.SetBrush(wx.Brush(DONKER))
	gc.SetPen(wx.TRANSPARENT_PEN)
	for y in (0.2, 0.5, 0.8):
		gc.DrawEllipse(s * 0.40, s * (y - 0.10), s * 0.20, s * 0.20)


def _nieuw(gc, s):
	gc.SetBrush(wx.Brush(GOUD))
	gc.SetPen(wx.TRANSPARENT_PEN)
	gc.DrawRoundedRectangle(s * 0.06, s * 0.14, s * 0.88, s * 0.62, s * 0.18)
	p = gc.CreatePath()
	p.MoveToPoint(s * 0.22, s * 0.70)
	p.AddLineToPoint(s * 0.18, s * 0.94)
	p.AddLineToPoint(s * 0.44, s * 0.72)
	p.CloseSubpath()
	gc.FillPath(p)
	gc.SetPen(wx.Pen(wx.WHITE, max(2, int(s * 0.10))))
	gc.StrokeLine(s * 0.5, s * 0.28, s * 0.5, s * 0.62)
	gc.StrokeLine(s * 0.33, s * 0.45, s * 0.67, s * 0.45)


def _groep(gc, s):
	gc.SetBrush(wx.Brush(GOUD))
	gc.SetPen(wx.TRANSPARENT_PEN)
	for x in (0.22, 0.60):
		gc.DrawEllipse(s * x, s * 0.12, s * 0.24, s * 0.24)
		gc.DrawRoundedRectangle(s * (x - 0.08), s * 0.42, s * 0.40, s * 0.44, s * 0.16)


def _maan(gc, s):
	# Niet storen
	gc.SetBrush(wx.Brush(wx.Colour(110, 90, 200)))
	gc.SetPen(wx.TRANSPARENT_PEN)
	gc.DrawEllipse(s * 0.10, s * 0.10, s * 0.80, s * 0.80)
	gc.SetBrush(wx.Brush(wx.Colour(240, 240, 240)))
	gc.DrawEllipse(s * 0.34, s * 0.02, s * 0.66, s * 0.66)


def _gesprek(gc, s):
	gc.SetBrush(wx.Brush(GROEN))
	gc.SetPen(wx.TRANSPARENT_PEN)
	gc.DrawEllipse(s * 0.10, s * 0.10, s * 0.80, s * 0.80)
	gc.SetBrush(wx.Brush(wx.WHITE))
	gc.DrawEllipse(s * 0.38, s * 0.38, s * 0.24, s * 0.24)


def _opname(gc, s):
	# Rode stip (knippert tijdens het opnemen)
	gc.SetBrush(wx.Brush(ROOD))
	gc.SetPen(wx.Pen(wx.Colour(255, 200, 200), max(1, int(s * 0.08))))
	gc.DrawEllipse(s * 0.18, s * 0.18, s * 0.64, s * 0.64)


def _terug(gc, s):
	gc.SetPen(wx.Pen(DONKER, max(2, int(s * 0.12))))
	gc.StrokeLine(s * 0.20, s * 0.5, s * 0.85, s * 0.5)
	gc.StrokeLine(s * 0.20, s * 0.5, s * 0.48, s * 0.22)
	gc.StrokeLine(s * 0.20, s * 0.5, s * 0.48, s * 0.78)


TEKENINGEN = {
	"terug": _terug,
	"opname": _opname,
	"versturen": _versturen, "bellen": _bellen, "microfoon": _microfoon, "bestand": _bestand,
	"zoeken": _zoeken, "opties": _opties, "nieuw": _nieuw, "groep": _groep, "maan": _maan, "gesprek": _gesprek,
}


def zet(knop, naam, grootte=16):
	"""Zet een pictogram op een knop. Gaat het mis, dan blijft de knop gewoon zonder pictogram."""
	try:
		g = knop.FromDIP(grootte) if hasattr(knop, "FromDIP") else grootte
		knop.SetBitmap(_teken(g, TEKENINGEN[naam]), wx.LEFT)
		knop.SetBitmapMargins(4, 0)
	except Exception:
		pass


class Vervagen:
	"""Laat een venster zacht verschijnen (van doorzichtig naar zichtbaar, ongeveer 0,2 seconde)."""

	def __init__(self, venster, stappen=8, ms=25, vanaf=0):
		self.venster = venster
		self.stap = 0
		self.stappen = stappen
		self.vanaf = vanaf
		try:
			if not venster.CanSetTransparent():
				return
			venster.SetTransparent(vanaf)
		except Exception:
			return
		self.timer = wx.Timer(venster)
		venster.Bind(wx.EVT_TIMER, self._tik, self.timer)
		self.timer.Start(ms)

	def stop(self):
		self.stap = self.stappen
		try:
			self.timer.Stop()
		except Exception:
			pass

	def _tik(self, event):
		self.stap += 1
		try:
			self.venster.SetTransparent(min(255, int(self.vanaf + (255 - self.vanaf) * self.stap / self.stappen)))
		except Exception:
			self.stap = self.stappen
		if self.stap >= self.stappen:
			self.timer.Stop()


class GolvendeAchtergrond:
	"""Bewegende achtergrond in rood, blauw en geel (golven en een glans).

	Veilig gemaakt: gaat er bij het tekenen iets mis, dan stopt de animatie meteen (geen foutmeldingen
	achter elkaar). Alleen de rand van het venster beweegt vaak; de getekende lijsten worden alleen
	opnieuw getekend als er iets verandert (of rustig eens per seconde), zodat NVDA snel blijft.
	"""

	def __init__(self, venster, ms=50, mee=(), rand=16, thema="rood", led=None):
		self.venster = venster
		self.rand = rand
		self.thema = thema  # "rood", "blauw" of None (zwart)
		self.led = led
		self.mee = list(mee)
		self.aan = True
		self.tik = 0
		self._handtekening = {}
		try:
			venster.SetBackgroundStyle(wx.BG_STYLE_PAINT)
		except Exception:
			self.aan = False
			return
		venster.Bind(wx.EVT_PAINT, self._teken)
		venster.Bind(wx.EVT_SIZE, self._grootte)
		self.timer = wx.Timer(venster)
		venster.Bind(wx.EVT_TIMER, self._tik_veilig, self.timer)
		self.timer.Start(ms)
		venster.Bind(wx.EVT_WINDOW_DESTROY, self._weg)

	def stop(self):
		self.aan = False
		try:
			self.timer.Stop()
		except Exception:
			pass

	def _grootte(self, event):
		event.Skip()
		try:
			self.venster.Refresh(False)
		except Exception:
			pass

	def _tik_veilig(self, event):
		if not self.aan:
			return
		try:
			self._tik()
		except Exception:
			self.stop()

	def _tik(self):
		v = self.venster
		if not v or not v.IsShownOnScreen() or v.IsIconized() or not v.IsActive():
			return  # niet tekenen als je het venster niet gebruikt: scheelt NVDA werk
		self.tik += 1
		# Alleen de rand (rode golven en het blauwe ledlicht) vaak opnieuw tekenen
		w_, h_ = v.GetClientSize()
		r = self.rand
		for rect in ((0, 0, w_, r), (0, h_ - r, w_, r), (0, 0, r, h_), (w_ - r, 0, r, h_)):
			v.RefreshRect(wx.Rect(*rect), False)
		for w in self.mee:
			if not w.IsShownOnScreen():
				continue
			bron = getattr(w, "bron", None)
			hand = (bron.GetCount(), bron.GetSelection(), wx.Window.FindFocus() is bron) if bron else None
			if hand != self._handtekening.get(id(w)) or (self.tik % 4 == 0 and self.thema != "zwart"):
				self._handtekening[id(w)] = hand
				w.Refresh(False)

	def _weg(self, event):
		if event.GetEventObject() is self.venster:
			self.stop()
		event.Skip()

	def _teken(self, event):
		dc = wx.AutoBufferedPaintDC(self.venster)
		if not self.aan:
			dc.SetBackground(wx.Brush(wx.Colour(38, 6, 12)))
			dc.Clear()
			return
		try:
			from .weergave import teken_golf, teken_led, teken_led_roodblauw
			w, h = self.venster.GetClientSize()
			gc = wx.GraphicsContext.Create(dc)
			if gc and w > 0 and h > 0:
				if self.thema:
					teken_golf(gc, w, h, donker=0 if self.thema == "zwart" else 40, thema=self.thema)  # kleur die golft
				else:
					gc.SetPen(wx.TRANSPARENT_PEN)
					gc.SetBrush(wx.Brush(wx.BLACK))
					gc.DrawRectangle(0, 0, w, h)
				try:
					if self.led == "roodblauw":
						teken_led_roodblauw(gc, w, h, rand=self.rand / 2)  # rood en blauw rondom, heen en terug
					else:
						teken_led(gc, w, h, rand=self.rand / 2, kleur=self.led)  # licht dat rond het scherm draait
				except Exception:
					pass
		except Exception:
			try:
				from logHandler import log
				log.warning("Patron Chat: achtergrond tekenen lukt niet, animatie uit", exc_info=True)
			except Exception:
				pass
			self.stop()


def maak_label_mooi(label, kop=False):
	"""Labels als donkere 'plaatjes' op de bewegende achtergrond: altijd goed leesbaar."""
	try:
		label.SetBackgroundColour(wx.Colour(25, 25, 35))
		label.SetForegroundColour(GOUD if kop else wx.Colour(245, 245, 245))
	except Exception:
		pass
