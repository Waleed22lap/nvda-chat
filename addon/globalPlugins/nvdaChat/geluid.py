# Patron Chat - opnemen en afspelen van spraakberichten.
# Gebruikt Windows MCI (winmm.dll), dus er zijn geen extra pakketten nodig.
# Let op: roep deze functies alleen aan vanuit de hoofdthread van NVDA (de wx-thread).

import ctypes
import time
import wave


try:
	from .vertaling import _
except ImportError:  # buiten NVDA (testen)
	def _(tekst):
		return tekst

_winmm = ctypes.windll.winmm
_OPNAME = "nvdachat_opname"
_SPELER = "nvdachat_speler"


class GeluidFout(Exception):
	pass


def _mci(opdracht):
	buf = ctypes.create_unicode_buffer(512)
	fout = _winmm.mciSendStringW(opdracht, buf, 511, None)
	if fout:
		melding = ctypes.create_unicode_buffer(512)
		_winmm.mciGetErrorStringW(fout, melding, 511)
		raise GeluidFout(melding.value or "Geluidsfout %d" % fout)
	return buf.value


def duur_van_wav(pad):
	"""Geeft de lengte van een wav-bestand in hele seconden."""
	try:
		with wave.open(pad, "rb") as w:
			return max(1, round(w.getnframes() / float(w.getframerate())))
	except Exception:
		return 0


class Recorder:
	def __init__(self):
		self.bezig = False
		self.begin = 0.0

	def start(self):
		self.annuleer()
		try:
			_mci("open new type waveaudio alias " + _OPNAME)
		except GeluidFout as e:
			raise GeluidFout(
				_("Kan de microfoon niet openen. Controleer in Windows-instellingen, Privacy, Microfoon "
				"of bureaubladapps de microfoon mogen gebruiken.") + " (" + str(e) + ")"
			)
		# Studiokwaliteit: 48 kHz mono 16 bit. Lukt dat niet, dan 44,1 kHz, dan 16 kHz.
		for rate in (48000, 44100, 16000):
			try:
				_mci(
					"set %s time format ms bitspersample 16 channels 1 alignment 2 "
					"samplespersec %d bytespersec %d" % (_OPNAME, rate, rate * 2)
				)
				break
			except GeluidFout:
				continue
		# Opnemen met de gekozen microfoon (de headset als die er is)
		try:
			from . import apparaten
			nr = apparaten.wave_id(True)
			if nr != apparaten.WAVE_MAPPER:
				_mci("set %s input %d" % (_OPNAME, nr))
		except Exception:
			pass
		try:
			_mci("record " + _OPNAME)
		except GeluidFout:
			self.annuleer()
			raise
		self.bezig = True
		self.begin = time.time()

	def seconden(self):
		return int(time.time() - self.begin) if self.bezig else 0

	def stop_en_bewaar(self, pad):
		if not self.bezig:
			raise GeluidFout(_("Er loopt geen opname"))
		try:
			_mci("stop " + _OPNAME)
			_mci('save %s "%s"' % (_OPNAME, pad))
		finally:
			self.annuleer()

	def annuleer(self):
		try:
			_mci("close " + _OPNAME)
		except GeluidFout:
			pass
		self.bezig = False


import math as _math
import operator as _operator
import threading as _threading
from array import array as _array


def versnel_pcm(x, rate, snelheid):
	"""Sneller afspelen zonder dat de stem hoger wordt (WSOLA: stukjes die netjes op elkaar aansluiten)."""
	N = max(256, int(rate * 0.04)) // 2 * 2       # 40 ms per stukje
	Hs = N // 2
	Ha = Hs * snelheid
	s = max(1, rate // 4000)                      # zoeken op een grovere versie: veel sneller
	dec = x[::s]
	L = max(8, Hs // s)                           # vergelijk 20 ms
	D = max(2, int(rate * 0.006) // s)           # zoek 6 ms naar voren en naar achteren
	w = [0.5 - 0.5 * _math.cos(2 * _math.pi * n / N) for n in range(N)]
	frames = int((len(x) - N - D * s - 1) / Ha) if len(x) > N + D * s + 1 else 0
	uit = [0.0] * (frames * Hs + N)
	vorige = 0
	mul = _operator.mul
	for k in range(frames):
		doel = int(k * Ha)
		if k:
			ref_i = (vorige + Hs) // s
			ref = dec[ref_i:ref_i + L]
			beste, beste_c = None, doel
			basis = doel // s
			for j in range(-D, D + 1):
				i = basis + j
				if i < 0 or i + L > len(dec):
					continue
				c = sum(map(mul, dec[i:i + L], ref))
				if beste is None or c > beste:
					beste, beste_c = c, i * s
			pos = beste_c
		else:
			pos = 0
		pos = max(0, min(pos, len(x) - N))
		vorige = pos
		o = k * Hs
		stuk = list(map(mul, x[pos:pos + N], w))
		uit[o:o + len(stuk)] = map(_operator.add, uit[o:o + len(stuk)], stuk)
	return _array("h", (max(-32768, min(32767, int(v))) for v in uit))


def _versneld_bestand(pad, snelheid):
	"""Maakt (één keer) een versnelde kopie van een spraakbericht, met dezelfde toonhoogte."""
	import hashlib
	import tempfile
	import wave
	try:
		mt = _os.path.getmtime(pad)
	except OSError:
		return None
	naam = hashlib.md5(("%s|%s|%s" % (pad, mt, snelheid)).encode("utf-8")).hexdigest()[:16]
	doel = _os.path.join(tempfile.gettempdir(), "patronchat_%s.wav" % naam)
	if _os.path.exists(doel):
		return doel
	with wave.open(pad, "rb") as w:
		kanalen, breedte, rate, n = w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes()
		data = w.readframes(n)
	if breedte != 2:
		return None
	x = _array("h")
	x.frombytes(data[: len(data) // 2 * 2])
	if kanalen == 2:
		x = _array("h", ((a + b) // 2 for a, b in zip(x[0::2], x[1::2])))
	elif kanalen != 1:
		return None
	y = versnel_pcm(x, rate, snelheid)
	tijdelijk = doel + ".tmp"
	with wave.open(tijdelijk, "wb") as w:
		w.setnchannels(1)
		w.setsampwidth(2)
		w.setframerate(rate)
		w.writeframes(y.tobytes())
	_os.replace(tijdelijk, doel)
	return doel


class Speler:
	"""Speelt spraakberichten af. Sneller afspelen (1,5x, 2x) zonder dat de stem hoger wordt."""

	snelheid = 1.0  # 1.0 = normaal, 1.5 = anderhalf keer zo snel

	def __init__(self):
		self.pad = None          # het originele bericht
		self._open = False       # is er iets geopend in MCI?
		self._laden = False      # bezig met de versnelde versie maken
		self._pauze_na_laden = False
		self._afspeel_snelheid = 1.0

	def speelt(self):
		return self.stand() == "playing"

	def speel(self, pad, vanaf_ms=0):
		"""vanaf_ms: plek in het ORIGINELE bericht (milliseconden)."""
		self.stop()
		self.pad = pad
		snelheid = self.snelheid
		if abs(snelheid - 1.0) < 0.01:
			self._start(pad, pad, 1.0, vanaf_ms)
			return
		self._laden = True
		self._pauze_na_laden = False

		def werk():
			try:
				versneld = _versneld_bestand(pad, snelheid)
			except Exception:
				versneld = None
			import wx
			wx.CallAfter(self._na_laden, pad, versneld, snelheid, vanaf_ms)

		_threading.Thread(target=werk, daemon=True).start()

	def _na_laden(self, pad, versneld, snelheid, vanaf_ms):
		if self.pad != pad or not self._laden:
			return  # intussen iets anders gekozen of gestopt
		self._laden = False
		try:
			if versneld:
				self._start(pad, versneld, snelheid, vanaf_ms)
			else:
				self._start(pad, pad, 1.0, vanaf_ms)  # lukt versnellen niet: gewoon normaal
			if self._pauze_na_laden:
				self.pauze()
		except GeluidFout:
			pass

	def _start(self, pad, bestand, snelheid, vanaf_ms):
		_mci('open "%s" type waveaudio alias %s' % (bestand, _SPELER))
		self._open = True
		self._afspeel_snelheid = snelheid
		_mci("set %s time format ms" % _SPELER)
		start = int(vanaf_ms / snelheid) if vanaf_ms else 0
		_mci(("play %s from %d" % (_SPELER, start)) if start else ("play " + _SPELER))

	def positie_origineel(self):
		"""Waar we zijn in het originele bericht (ms)."""
		if not self._open:
			return 0
		try:
			return int(int(_mci("status %s position" % _SPELER)) * self._afspeel_snelheid)
		except (GeluidFout, ValueError):
			return 0

	def zet_snelheid(self, snelheid):
		"""Verandert de snelheid; speelt er iets, dan gaat het verder op dezelfde plek."""
		oud = self.snelheid
		self.snelheid = snelheid
		if self.pad and abs(oud - snelheid) > 0.01:
			stand = self.stand()
			if stand in ("playing", "paused"):
				plek = self.positie_origineel()
				pad = self.pad
				self.speel(pad, plek)
				if stand == "paused":
					if self._laden:
						self._pauze_na_laden = True
					else:
						self.pauze()

	def stand(self):
		"""'playing', 'paused', 'stopped' of '' (niets geladen)."""
		if self._laden:
			return "paused" if self._pauze_na_laden else "playing"
		if not self.pad or not self._open:
			return ""
		try:
			return _mci("status %s mode" % _SPELER)
		except GeluidFout:
			return ""

	def pauze(self):
		if self._laden:
			self._pauze_na_laden = True
			return
		_mci("pause " + _SPELER)

	def verder(self):
		if self._laden:
			self._pauze_na_laden = False
			return
		_mci("resume " + _SPELER)

	def opnieuw(self):
		if self._open:
			_mci("play %s from 0" % _SPELER)

	def stop(self):
		self._laden = False
		try:
			_mci("close " + _SPELER)
		except GeluidFout:
			pass
		self._open = False
		self.pad = None


# ---------------- korte geluidjes (natuurlijke klanken, zie map geluiden) ----------------
import os as _os

_EFFECTEN = _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "geluiden")
_RESERVE = {  # als een wav niet afspeelt: een piepje
	"bericht": (1046, 70), "bericht_hier": (880, 60), "community": (988, 50), "verstuurd": (1200, 30),
	"bestand": (523, 80), "spraak": (988, 90), "online": (880, 50), "beltoon": (988, 200),
	"gaat_over": (425, 300), "bellen": (600, 30), "verbonden": (990, 80), "opgehangen": (440, 150),
	"opname_start": (1000, 80), "opname_stop": (700, 80), "gedempt": (400, 60), "microfoon_aan": (800, 60),
	"fout": (250, 120),
}


def _gekozen(naam):
	"""Beltoon en gesprekstonen volgens de instellingen."""
	try:
		import config
		c = config.conf["nvdaChat"]
		if naam == "beltoon":
			return "beltoon_" + c["beltoon"]
		if naam in ("gaat_over", "verbonden", "opgehangen"):
			return naam + "_" + c["gesprekstonen"]
	except Exception:
		pass
	return naam


def effect(naam, letterlijk=False):
	"""Speelt een kort geluid af (zonder te wachten)."""
	gekozen = naam if letterlijk else _gekozen(naam)
	pad = _os.path.join(_EFFECTEN, gekozen + ".wav")
	if not _os.path.exists(pad):
		pad = _os.path.join(_EFFECTEN, naam + ".wav")
	try:
		import nvwave
		nvwave.playWaveFile(pad, asynchronous=True)
		return
	except Exception:
		pass
	try:
		import tones
		hz, ms = _RESERVE.get(naam.split("_")[0] if naam not in _RESERVE else naam, (800, 50))
		tones.beep(hz, ms)
	except Exception:
		pass
