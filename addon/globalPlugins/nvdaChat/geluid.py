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


class Speler:
	def __init__(self):
		self.pad = None

	def speelt(self):
		if not self.pad:
			return False
		try:
			return _mci("status %s mode" % _SPELER) == "playing"
		except GeluidFout:
			return False

	snelheid = 1.0  # 1.0 = normaal, 1.5 = anderhalf keer zo snel

	def speel(self, pad):
		self.stop()
		# 'mpegvideo' (DirectShow) kan sneller afspelen zonder hogere stem; lukt dat niet, dan gewoon 'waveaudio'.
		try:
			_mci('open "%s" type mpegvideo alias %s' % (pad, _SPELER))
			self._snel = True
		except GeluidFout:
			_mci('open "%s" type waveaudio alias %s' % (pad, _SPELER))
			self._snel = False
		self.pad = pad
		self._zet_snelheid()
		_mci("play " + _SPELER)

	def _zet_snelheid(self):
		if getattr(self, "_snel", False):
			try:
				_mci("set %s speed %d" % (_SPELER, int(self.snelheid * 1000)))
			except GeluidFout:
				pass

	def zet_snelheid(self, snelheid):
		"""Verandert de snelheid, ook tijdens het afspelen."""
		self.snelheid = snelheid
		if self.pad:
			self._zet_snelheid()

	def stand(self):
		"""'playing', 'paused', 'stopped' of '' (niets geladen)."""
		if not self.pad:
			return ""
		try:
			return _mci("status %s mode" % _SPELER)
		except GeluidFout:
			return ""

	def pauze(self):
		_mci("pause " + _SPELER)

	def verder(self):
		_mci("resume " + _SPELER)

	def opnieuw(self):
		_mci("play %s from 0" % _SPELER)

	def stop(self):
		try:
			_mci("close " + _SPELER)
		except GeluidFout:
			pass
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
