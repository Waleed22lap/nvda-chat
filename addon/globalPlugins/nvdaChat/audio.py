"""Patron Chat - live geluid voor spraakgesprekken.

Microfoon en luidspreker via Windows winmm (waveIn / waveOut), zonder extra pakketten.
Geluid: 22,05 kHz mono 16 bit (hoge kwaliteit, 44 kB per seconde per richting).
In de zuinige stand: 16 kHz met mu-law (16 kB per seconde per richting).
"""

import collections
import ctypes
import math
import threading
import time
from array import array


try:
	from .vertaling import _
except ImportError:  # buiten NVDA (testen)
	def _(tekst):
		return tekst

RATE = 22050
CHUNK_MS = 40
CHUNK_SAMPLES = RATE * CHUNK_MS // 1000        # 882 samples
CHUNK_BYTES = CHUNK_SAMPLES * 2                # 1764 bytes 16-bit PCM
ZUINIG_RATE = 16000
STILTE = bytes(CHUNK_BYTES)


class AudioFout(Exception):
	pass


# ---------------- mu-law ----------------
_BIAS = 0x84
_CLIP = 32635


def _lin2ulaw(s):
	teken = 0
	if s < 0:
		s = -s
		teken = 0x80
	s = min(s, _CLIP) + _BIAS
	exp = 7
	masker = 0x4000
	while exp > 0 and not (s & masker):
		exp -= 1
		masker >>= 1
	mant = (s >> (exp + 3)) & 0x0F
	return ~(teken | (exp << 4) | mant) & 0xFF


def _ulaw2lin(u):
	u = ~u & 0xFF
	teken = u & 0x80
	exp = (u >> 4) & 0x07
	mant = u & 0x0F
	s = (((mant << 3) + _BIAS) << exp) - _BIAS
	return -s if teken else s


_ENC = bytes(_lin2ulaw(v - 65536 if v >= 32768 else v) for v in range(65536))
_DEC = array("h", (_ulaw2lin(u) for u in range(256)))


def niveau(pcm):
	"""Hoe hard een stukje geluid is (RMS, 0 tot 32767)."""
	samples = array("h")
	samples.frombytes(pcm[: len(pcm) // 2 * 2])
	if not samples:
		return 0.0
	return math.sqrt(sum(s * s for s in samples[::2]) / (len(samples) / 2))


class EchoOnderdrukker:
	"""Voorkomt echo bij bellen met luidsprekers.

	Zolang er geluid van de ander uit je luidspreker komt (en nog heel even daarna),
	of zolang NVDA praat, wordt je microfoon niet doorgestuurd. Praat je duidelijk
	harder dan de echo die de microfoon oppikt, dan kom je er wel doorheen.
	"""

	NAGALM = 0.35          # seconden na het laatste geluid van de ander
	MIN_DOORBREKEN = 1500  # zo hard moet je minstens praten om erdoorheen te komen
	FACTOR = 3.0           # en zoveel keer harder dan de geschatte echo

	def __init__(self, luidspreker):
		self.luidspreker = luidspreker
		self.echo = 400.0
		self.nvda_spreekt = False
		self.nvda_sinds = 0.0
		self.nvda_tot = 0.0

	def nvda_begint(self):
		self.nvda_spreekt = True
		self.nvda_sinds = time.time()

	def nvda_klaar(self):
		self.nvda_spreekt = False
		self.nvda_tot = time.time() + 0.3

	def mag_versturen(self, pcm):
		nu = time.time()
		# NVDA praat (met een veiligheidsgrens van 15 seconden voor als het einde niet gemeld wordt).
		if (self.nvda_spreekt and nu - self.nvda_sinds < 15) or nu < self.nvda_tot:
			return False
		sp = self.luidspreker
		if sp is not None and nu - sp.laatste_geluid < self.NAGALM:
			mic = niveau(pcm)
			if mic < self.MIN_DOORBREKEN or mic < self.echo * self.FACTOR:
				# Dit is (waarschijnlijk) echo: niet versturen, en de echo-schatting bijwerken.
				self.echo = 0.9 * self.echo + 0.1 * max(mic, 100.0)
				return False
		return True


def inpakken(pcm):
	"""16-bit PCM (little endian) naar mu-law."""
	samples = array("h")
	samples.frombytes(pcm[: len(pcm) // 2 * 2])
	enc = _ENC
	return bytes([enc[s & 0xFFFF] for s in samples])


def uitpakken(ulaw):
	dec = _DEC
	return array("h", [dec[b] for b in ulaw]).tobytes()


# ---------------- Windows waveIn / waveOut ----------------
try:
	_winmm = ctypes.windll.winmm
except AttributeError:  # niet op Windows (alleen voor testen)
	_winmm = None

WORD = ctypes.c_ushort
DWORD = ctypes.c_ulong
UINT = ctypes.c_uint
WAVE_MAPPER = 0xFFFFFFFF
WHDR_DONE = 0x01
WAVE_FORMAT_PCM = 1


class WAVEFORMATEX(ctypes.Structure):
	_fields_ = [
		("wFormatTag", WORD), ("nChannels", WORD), ("nSamplesPerSec", DWORD),
		("nAvgBytesPerSec", DWORD), ("nBlockAlign", WORD), ("wBitsPerSample", WORD), ("cbSize", WORD),
	]


class WAVEHDR(ctypes.Structure):
	_fields_ = [
		("lpData", ctypes.c_void_p), ("dwBufferLength", DWORD), ("dwBytesRecorded", DWORD),
		("dwUser", ctypes.c_size_t), ("dwFlags", DWORD), ("dwLoops", DWORD),
		("lpNext", ctypes.c_void_p), ("reserved", ctypes.c_size_t),
	]


def _apparaat(opnemen):
	"""Gekozen microfoon/luidspreker (headset als die er is), anders de standaard van Windows."""
	try:
		from . import apparaten
		return apparaten.wave_id(opnemen)
	except Exception:
		return WAVE_MAPPER


def _formaat(rate=RATE):
	f = WAVEFORMATEX()
	f.wFormatTag = WAVE_FORMAT_PCM
	f.nChannels = 1
	f.nSamplesPerSec = rate
	f.wBitsPerSample = 16
	f.nBlockAlign = 2
	f.nAvgBytesPerSec = rate * 2
	f.cbSize = 0
	return f


if _winmm:
	_HDR = ctypes.POINTER(WAVEHDR)
	_H = ctypes.c_void_p
	for _naam in ("waveInOpen", "waveOutOpen"):
		getattr(_winmm, _naam).argtypes = [
			ctypes.POINTER(_H), UINT, ctypes.POINTER(WAVEFORMATEX), ctypes.c_size_t, ctypes.c_size_t, DWORD
		]
	for _naam in (
		"waveInPrepareHeader", "waveInUnprepareHeader", "waveInAddBuffer",
		"waveOutPrepareHeader", "waveOutUnprepareHeader", "waveOutWrite",
	):
		getattr(_winmm, _naam).argtypes = [_H, _HDR, UINT]
	for _naam in ("waveInStart", "waveInStop", "waveInReset", "waveInClose", "waveOutReset", "waveOutClose"):
		getattr(_winmm, _naam).argtypes = [_H]


class Microfoon:
	"""Neemt continu op en roept bij_stuk(pcm) aan voor elk stukje van 40 ms (vanuit een eigen thread)."""

	AANTAL = 8

	def __init__(self, bij_stuk):
		self.bij_stuk = bij_stuk
		self.h = None
		self.actief = False
		self.thread = None

	def start(self):
		if not _winmm:
			raise AudioFout("Alleen op Windows")
		self.h = ctypes.c_void_p()
		fmt = _formaat()
		r = _winmm.waveInOpen(ctypes.byref(self.h), _apparaat(True), ctypes.byref(fmt), 0, 0, 0)
		if r:
			r = _winmm.waveInOpen(ctypes.byref(self.h), WAVE_MAPPER, ctypes.byref(fmt), 0, 0, 0)
		if r:
			self.h = None
			raise AudioFout(
				_("Kan de microfoon niet openen. Controleer in Windows-instellingen, Privacy, Microfoon "
				"of bureaubladapps de microfoon mogen gebruiken.") + " (%d)" % r
			)
		self.buffers = [ctypes.create_string_buffer(CHUNK_BYTES) for _ in range(self.AANTAL)]
		self.koppen = [WAVEHDR() for _ in range(self.AANTAL)]
		for buf, kop in zip(self.buffers, self.koppen):
			kop.lpData = ctypes.cast(buf, ctypes.c_void_p)
			kop.dwBufferLength = CHUNK_BYTES
			_winmm.waveInPrepareHeader(self.h, ctypes.byref(kop), ctypes.sizeof(WAVEHDR))
			_winmm.waveInAddBuffer(self.h, ctypes.byref(kop), ctypes.sizeof(WAVEHDR))
		self.actief = True
		_winmm.waveInStart(self.h)
		self.thread = threading.Thread(target=self._lus, name="NVDAChatMic", daemon=True)
		self.thread.start()

	def _lus(self):
		i = 0
		while self.actief:
			kop = self.koppen[i]
			if kop.dwFlags & WHDR_DONE:
				data = ctypes.string_at(kop.lpData, kop.dwBytesRecorded)
				kop.dwFlags &= ~WHDR_DONE
				kop.dwBytesRecorded = 0
				if self.actief:
					_winmm.waveInAddBuffer(self.h, ctypes.byref(kop), ctypes.sizeof(WAVEHDR))
				if data:
					try:
						self.bij_stuk(data)
					except Exception:
						pass
				i = (i + 1) % self.AANTAL
			else:
				time.sleep(0.005)

	def stop(self):
		self.actief = False
		if self.thread:
			self.thread.join(1)
			self.thread = None
		if self.h:
			_winmm.waveInReset(self.h)
			for kop in self.koppen:
				_winmm.waveInUnprepareHeader(self.h, ctypes.byref(kop), ctypes.sizeof(WAVEHDR))
			_winmm.waveInClose(self.h)
			self.h = None


class Luidspreker:
	"""Speelt binnenkomend geluid af met een kleine buffer tegen haperingen."""

	AANTAL = 12
	DOEL_IN_SPEL = 3      # ongeveer 120 ms vooruit in de geluidskaart
	START = 3             # pas beginnen (en na een hapering verder) als er 120 ms binnen is
	MAX_WACHTRIJ = 8      # meer dan 320 ms achterstand: oudste stukjes weggooien

	def __init__(self):
		self.h = None
		self.actief = False
		self.wachtrij = collections.deque()
		self.lock = threading.Lock()
		self.thread = None
		self.laatste_geluid = 0.0  # wanneer er voor het laatst echt geluid (geen stilte) werd afgespeeld

	def start(self):
		if not _winmm:
			raise AudioFout("Alleen op Windows")
		self.h = ctypes.c_void_p()
		fmt = _formaat()
		r = _winmm.waveOutOpen(ctypes.byref(self.h), _apparaat(False), ctypes.byref(fmt), 0, 0, 0)
		if r:
			r = _winmm.waveOutOpen(ctypes.byref(self.h), WAVE_MAPPER, ctypes.byref(fmt), 0, 0, 0)
		if r:
			self.h = None
			raise AudioFout(_("Kan de luidspreker niet openen") + " (%d)" % r)
		self.buffers = [ctypes.create_string_buffer(CHUNK_BYTES) for _ in range(self.AANTAL)]
		self.koppen = [WAVEHDR() for _ in range(self.AANTAL)]
		self.bezig = [False] * self.AANTAL
		for buf, kop in zip(self.buffers, self.koppen):
			kop.lpData = ctypes.cast(buf, ctypes.c_void_p)
			kop.dwBufferLength = CHUNK_BYTES
			_winmm.waveOutPrepareHeader(self.h, ctypes.byref(kop), ctypes.sizeof(WAVEHDR))
		self.actief = True
		self.gestart = False
		self.thread = threading.Thread(target=self._lus, name="NVDAChatSpeaker", daemon=True)
		self.thread.start()

	def speel(self, pcm):
		if len(pcm) < CHUNK_BYTES:
			pcm = pcm + bytes(CHUNK_BYTES - len(pcm))
		with self.lock:
			self.wachtrij.append(pcm[:CHUNK_BYTES])
			while len(self.wachtrij) > self.MAX_WACHTRIJ:
				self.wachtrij.popleft()

	def _pak(self, in_spel):
		"""Het volgende stukje om af te spelen (of None om even te wachten)."""
		data = None
		with self.lock:
			if not self.gestart and len(self.wachtrij) >= self.START:
				self.gestart = True
			if self.wachtrij and self.gestart:
				data = self.wachtrij.popleft()
			elif self.gestart and in_spel < 1:
				# Niets binnen (het internet hapert even): stilte spelen en weer een kleine
				# voorraad opbouwen, zodat het daarna weer vloeiend loopt in plaats van te stotteren.
				self.gestart = False
		if data is None and in_spel < 1:
			data = STILTE  # de geluidskaart blijft lopen, zonder kraken
		return data

	def _lus(self):
		while self.actief:
			in_spel = 0
			vrij = None
			for i, kop in enumerate(self.koppen):
				if self.bezig[i] and kop.dwFlags & WHDR_DONE:
					self.bezig[i] = False
				if self.bezig[i]:
					in_spel += 1
				elif vrij is None:
					vrij = i
			data = None
			if vrij is not None and in_spel < self.DOEL_IN_SPEL:
				data = self._pak(in_spel)
			if data is None:
				time.sleep(0.005)
				continue
			if data is not STILTE and niveau(data) > 300:
				self.laatste_geluid = time.time()
			kop = self.koppen[vrij]
			ctypes.memmove(self.buffers[vrij], data, CHUNK_BYTES)
			kop.dwFlags &= ~WHDR_DONE
			self.bezig[vrij] = True
			_winmm.waveOutWrite(self.h, ctypes.byref(kop), ctypes.sizeof(WAVEHDR))

	def stop(self):
		self.actief = False
		if self.thread:
			self.thread.join(1)
			self.thread = None
		if self.h:
			_winmm.waveOutReset(self.h)
			for kop in self.koppen:
				_winmm.waveOutUnprepareHeader(self.h, ctypes.byref(kop), ctypes.sizeof(WAVEHDR))
			_winmm.waveOutClose(self.h)
			self.h = None


class GroepsLuidspreker(Luidspreker):
	"""Luidspreker voor een groepsgesprek: elke spreker heeft een eigen buffer; de stemmen worden gemengd."""

	def __init__(self):
		super().__init__()
		self.gestart = False
		self.bronnen = {}  # nummer -> {"rij": deque, "gestart": bool}

	def speel(self, pcm, bron=0):
		if len(pcm) < CHUNK_BYTES:
			pcm = pcm + bytes(CHUNK_BYTES - len(pcm))
		with self.lock:
			b = self.bronnen.setdefault(bron, {"rij": collections.deque(), "gestart": False})
			b["rij"].append(pcm[:CHUNK_BYTES])
			while len(b["rij"]) > self.MAX_WACHTRIJ:
				b["rij"].popleft()

	def vergeet(self, bron):
		with self.lock:
			self.bronnen.pop(bron, None)

	def _pak(self, in_spel):
		stukken = []
		with self.lock:
			for b in self.bronnen.values():
				if not b["gestart"] and len(b["rij"]) >= self.START:
					b["gestart"] = True
				if b["gestart"]:
					if b["rij"]:
						stukken.append(b["rij"].popleft())
					else:
						b["gestart"] = False  # leeg: opnieuw een klein beetje laten vollopen
			bezig = any(b["gestart"] for b in self.bronnen.values())
		if bezig or stukken:
			self.gestart = True
		if not stukken:
			return STILTE if (self.gestart and in_spel < 1) else None
		return meng_stukken(stukken)


def meng_stukken(stukken):
	"""Telt een paar stukjes 16-bit geluid bij elkaar op (zonder over te sturen)."""
	if len(stukken) == 1:
		return stukken[0]
	uit = array("h", stukken[0])
	for s in stukken[1:]:
		b = array("h", s)
		uit = array("h", [max(-32768, min(32767, x + y)) for x, y in zip(uit, b)])
	return uit.tobytes()
