# Patron Chat - scherm delen tijdens een gesprek.
#
# De deler maakt ongeveer elke seconde een foto van zijn scherm (verkleind, jpg) en stuurt die naar de server.
# De ander haalt steeds het nieuwste beeld op en ziet het in een eigen venster.

import ctypes
import io
import threading
import time
import zlib

import wx
from logHandler import log

try:
	from .vertaling import _
except ImportError:  # buiten NVDA (testen)
	def _(tekst):
		return tekst


class _BITMAPINFOHEADER(ctypes.Structure):
	_fields_ = [
		("biSize", ctypes.c_uint32), ("biWidth", ctypes.c_int32), ("biHeight", ctypes.c_int32),
		("biPlanes", ctypes.c_uint16), ("biBitCount", ctypes.c_uint16), ("biCompression", ctypes.c_uint32),
		("biSizeImage", ctypes.c_uint32), ("biXPelsPerMeter", ctypes.c_int32), ("biYPelsPerMeter", ctypes.c_int32),
		("biClrUsed", ctypes.c_uint32), ("biClrImportant", ctypes.c_uint32),
	]


_gdi = None


def _windows():
	"""De Windows-functies, met de goede typen (handles zijn 64 bit)."""
	global _gdi
	if _gdi:
		return _gdi
	user32, gdi32 = ctypes.windll.user32, ctypes.windll.gdi32
	H = ctypes.c_void_p
	user32.GetDC.restype = H
	user32.GetDC.argtypes = [H]
	user32.ReleaseDC.argtypes = [H, H]
	gdi32.CreateCompatibleDC.restype = H
	gdi32.CreateCompatibleDC.argtypes = [H]
	gdi32.CreateCompatibleBitmap.restype = H
	gdi32.CreateCompatibleBitmap.argtypes = [H, ctypes.c_int, ctypes.c_int]
	gdi32.SelectObject.restype = H
	gdi32.SelectObject.argtypes = [H, H]
	gdi32.SetStretchBltMode.argtypes = [H, ctypes.c_int]
	gdi32.SetBrushOrgEx.argtypes = [H, ctypes.c_int, ctypes.c_int, ctypes.c_void_p]
	gdi32.StretchBlt.argtypes = [H, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
	                             H, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_uint32]
	gdi32.GetDIBits.argtypes = [H, H, ctypes.c_uint, ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint]
	gdi32.DeleteObject.argtypes = [H]
	gdi32.DeleteDC.argtypes = [H]
	_gdi = (user32, gdi32)
	return _gdi


def maak_schermbeeld(breedte_max=1280, kwaliteit=60):
	"""Foto van het hele (hoofd)scherm als jpg-bytes, verkleind tot hooguit breedte_max pixels breed."""
	user32, gdi32 = _windows()
	sw, sh = user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)
	if sw <= 0 or sh <= 0:
		return None
	w = min(breedte_max, sw)
	h = max(1, int(sh * w / sw))
	hdc = user32.GetDC(None)
	mdc = gdi32.CreateCompatibleDC(hdc)
	bmp = gdi32.CreateCompatibleBitmap(hdc, w, h)
	oud = gdi32.SelectObject(mdc, bmp)
	try:
		gdi32.SetStretchBltMode(mdc, 4)  # HALFTONE: mooi verkleinen
		gdi32.SetBrushOrgEx(mdc, 0, 0, None)
		gdi32.StretchBlt(mdc, 0, 0, w, h, hdc, 0, 0, sw, sh, 0x00CC0020 | 0x40000000)  # SRCCOPY | CAPTUREBLT
		bmi = _BITMAPINFOHEADER()
		bmi.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
		bmi.biWidth, bmi.biHeight, bmi.biPlanes, bmi.biBitCount = w, -h, 1, 32
		buf = ctypes.create_string_buffer(w * h * 4)
		if not gdi32.GetDIBits(mdc, bmp, 0, h, buf, ctypes.byref(bmi), 0):
			return None
	finally:
		gdi32.SelectObject(mdc, oud)
		gdi32.DeleteObject(bmp)
		gdi32.DeleteDC(mdc)
		user32.ReleaseDC(None, hdc)
	ruw = buf.raw
	rgb = bytearray(w * h * 3)
	rgb[0::3] = ruw[2::4]
	rgb[1::3] = ruw[1::4]
	rgb[2::3] = ruw[0::4]
	img = wx.Image(w, h, bytes(rgb))
	img.SetOption(wx.IMAGE_OPTION_QUALITY, str(kwaliteit))
	uit = io.BytesIO()
	if not img.SaveFile(uit, wx.BITMAP_TYPE_JPEG):
		return None
	return uit.getvalue()


class SchermDeler:
	"""Stuurt steeds een nieuw beeld van je scherm naar de server (zolang het gesprek duurt)."""

	INTERVAL = 0.9

	def __init__(self, verbinding, gesprek_id, bij_fout=None):
		self.verbinding = verbinding
		self.gesprek_id = gesprek_id
		self.bij_fout = bij_fout
		self._stop = threading.Event()
		self._thread = threading.Thread(target=self._lus, daemon=True)

	def start(self):
		# Eén proefbeeld: lukt dat niet, dan meteen een fout (in plaats van stil niets doen)
		beeld = maak_schermbeeld()
		if not beeld:
			raise RuntimeError("schermbeeld lukt niet")
		self.verbinding.scherm_sturen(self.gesprek_id, beeld)
		self._thread.start()

	def stop(self):
		self._stop.set()
		try:
			self.verbinding.scherm_sturen(self.gesprek_id, b"")
		except Exception:
			pass

	def _lus(self):
		vorige, laatst_gestuurd, fouten = None, time.time(), 0
		while not self._stop.wait(self.INTERVAL):
			try:
				beeld = maak_schermbeeld()
				if not beeld:
					continue
				code = zlib.crc32(beeld)
				# Niets veranderd? Dan alleen af en toe opnieuw sturen
				if code == vorige and time.time() - laatst_gestuurd < 5:
					continue
				if self._stop.is_set():
					break
				self.verbinding.scherm_sturen(self.gesprek_id, beeld)
				vorige, laatst_gestuurd, fouten = code, time.time(), 0
			except Exception:
				fouten += 1
				log.debugWarning("Patron Chat: scherm sturen mislukt", exc_info=True)
				if fouten >= 8:
					if self.bij_fout:
						wx.CallAfter(self.bij_fout)
					break
				time.sleep(1)


class SchermKijker(wx.Frame):
	"""Venster waarin je het scherm van de ander ziet."""

	def __init__(self, verbinding, gesprek_id, ander):
		super().__init__(None, title=_("Scherm van %s") % ander, size=(1000, 640),
		                 style=wx.DEFAULT_FRAME_STYLE)
		self.verbinding = verbinding
		self.gesprek_id = gesprek_id
		self.ander = ander
		self.bitmap = None
		self.nr = 0
		self._stop = threading.Event()
		self.SetBackgroundColour(wx.BLACK)
		self.vlak = wx.Panel(self)
		self.vlak.SetBackgroundStyle(wx.BG_STYLE_PAINT)
		self.vlak.Bind(wx.EVT_PAINT, self._teken)
		self.vlak.Bind(wx.EVT_SIZE, lambda e: (self.vlak.Refresh(False), e.Skip()))
		self.Bind(wx.EVT_CLOSE, self._sluit)
		self.CentreOnScreen()
		threading.Thread(target=self._lus, daemon=True).start()

	def _sluit(self, event):
		self.stop()
		self.Destroy()

	def stop(self):
		self._stop.set()

	def _lus(self):
		fouten = 0
		while not self._stop.wait(0.35):
			try:
				deelt, nr, data = self.verbinding.scherm_halen(self.gesprek_id, self.nr)
				fouten = 0
			except Exception:
				fouten += 1
				if fouten >= 10:
					break
				continue
			if data:
				self.nr = nr
				try:
					img = wx.Image(io.BytesIO(data), wx.BITMAP_TYPE_JPEG)
					if img.IsOk():
						wx.CallAfter(self._nieuw_beeld, img)
				except Exception:
					pass

	def _nieuw_beeld(self, img):
		if self._stop.is_set():
			return
		try:
			self.bitmap = wx.Bitmap(img)
			self.vlak.Refresh(False)
		except Exception:
			pass

	def _teken(self, event):
		dc = wx.AutoBufferedPaintDC(self.vlak)
		dc.SetBackground(wx.Brush(wx.BLACK))
		dc.Clear()
		w, h = self.vlak.GetClientSize()
		if not self.bitmap or w <= 0 or h <= 0:
			dc.SetTextForeground(wx.Colour(200, 200, 200))
			tekst = _("Wachten op het scherm van %s...") % self.ander
			tw, th = dc.GetTextExtent(tekst)
			dc.DrawText(tekst, (w - tw) // 2, (h - th) // 2)
			return
		bw, bh = self.bitmap.GetWidth(), self.bitmap.GetHeight()
		schaal = min(w / float(bw), h / float(bh))
		gc = wx.GraphicsContext.Create(dc)
		if gc:
			gc.SetInterpolationQuality(wx.INTERPOLATION_GOOD)
			gc.DrawBitmap(self.bitmap, (w - bw * schaal) / 2, (h - bh * schaal) / 2, bw * schaal, bh * schaal)
