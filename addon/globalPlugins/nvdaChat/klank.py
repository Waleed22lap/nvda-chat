"""Patron Chat - geluid verbeteren, zoals in een studio.

Voor spraakberichten (na het opnemen) en voor bellen (live):
- achtergrondruis zachter maken (noise gate)
- zachte en harde stukken gelijk trekken (compressor)
- alles zo luid mogelijk maken zonder te kraken (limiter / normaliseren)
Alleen standaardbibliotheek, snel genoeg om in NVDA te draaien.
"""

import math
import wave
from array import array

MAX_PIEK = 31000  # ongeveer -0,5 dB: zo luid als kan zonder kraken


def _rms(blok):
	stap = 4 if len(blok) > 64 else 1
	deel = blok[::stap]
	if not deel:
		return 0.0
	return math.sqrt(sum(v * v for v in deel) / len(deel))


def _toepassen(blok, g0, g1):
	"""Versterking die geleidelijk van g0 naar g1 gaat (geen klikjes)."""
	n = len(blok)
	if not n:
		return blok
	stap = (g1 - g0) / n
	return array("h", [int(v * (g0 + i * stap)) for i, v in enumerate(blok)])


def herbemonster(pcm, van, naar):
	"""Zet 16-bit mono geluid om naar een andere samplefrequentie (lineair)."""
	if van == naar or not pcm:
		return pcm
	a = array("h")
	a.frombytes(pcm[: len(pcm) // 2 * 2])
	n = len(a)
	m = max(1, int(n * naar / van))
	r = van / naar
	laatste = n - 1
	uit = array("h")
	for i in range(m):
		x = i * r
		j = int(x)
		if j >= laatste:
			uit.append(a[laatste])
		else:
			v0 = a[j]
			uit.append(int(v0 + (a[j + 1] - v0) * (x - j)))
	return uit.tobytes()


class LiveVersterker:
	"""Voor bellen: maakt je stem gelijkmatig luid, per stukje van 40 ms.

	Rustig afgesteld zodat de kamer niet mee versterkt wordt (dat klinkt als galm):
	- maximaal 3x versterken, en alleen terwijl je praat;
	- na elk woord gaat een zachte 'poort' snel dicht, zodat de nagalm van de kamer
	  en rest-echo wegvallen (een expander die de stem van het moment volgt).
	"""

	DOEL_RMS = 4500.0    # ongeveer -17 dB: duidelijk, niet opgeblazen
	MAX_VERSTERKING = 3.0
	POORT = 300.0        # zachter dan dit is altijd achtergrond
	OPEN = 0.18          # poort open boven 18 % van je spreekniveau: ook zachte stem komt door
	DICHT = 0.10         # poort dicht onder 10 % (ongeveer -20 dB): alleen echte stilte/nagalm
	DEMPING = 0.35       # achtergrond iets zachter, maar niet weggedrukt (klinkt natuurlijker)

	def __init__(self):
		self.gain = 1.0
		self.agc = 1.0
		self.ruis = 150.0
		self.spraak = 2000.0
		self.open = False
		self.poort_gain = self.DEMPING

	def verwerk(self, pcm):
		a = array("h")
		a.frombytes(pcm[: len(pcm) // 2 * 2])
		if not a:
			return pcm
		piek = max(max(a), -min(a)) or 1
		niveau = _rms(a)
		# Ruisniveau langzaam bijhouden (alleen in stille stukjes)
		if niveau < self.ruis * 2:
			self.ruis = 0.95 * self.ruis + 0.05 * max(niveau, 30.0)
		basis = max(self.POORT, self.ruis * 3.0)
		# Poort met twee drempels, gekoppeld aan je eigen spreekniveau
		drempel = max(basis, self.spraak * (self.DICHT if self.open else self.OPEN))
		self.open = niveau >= drempel
		if self.open:
			# Spreekniveau volgen: snel omhoog, langzaam omlaag
			if niveau > self.spraak:
				self.spraak = 0.5 * self.spraak + 0.5 * niveau
			else:
				self.spraak = 0.97 * self.spraak + 0.03 * niveau
			doel_agc = min(self.MAX_VERSTERKING, max(0.5, self.DOEL_RMS / max(self.spraak, 1.0)))
			self.agc = 0.9 * self.agc + 0.1 * doel_agc
			poort = 1.0  # direct open, zodat het begin van een woord niet wegvalt
		else:
			# Snel (maar zonder klik) dicht: de galm na het woord valt weg
			poort = self.poort_gain * 0.35 + self.DEMPING * 0.65
		self.poort_gain = poort
		g = self.agc * poort
		grens = MAX_PIEK / piek
		g1 = min(g, grens)
		g0 = min(self.gain, grens)
		self.gain = g1
		return _toepassen(a, g0, g1).tobytes()


def verbeter_wav(pad):
	"""Verbetert een opgenomen spraakbericht (wav, 16-bit mono). Geeft True als het gelukt is."""
	with wave.open(pad, "rb") as w:
		kanalen, breedte, rate, n = w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes()
		if kanalen != 1 or breedte != 2 or n == 0:
			return False
		ruw = w.readframes(n)
	a = array("h")
	a.frombytes(ruw[: len(ruw) // 2 * 2])

	# 1. Gelijkstroom (brom) eruit
	gemiddelde = int(sum(a) / len(a))
	if gemiddelde:
		a = array("h", [max(-32767, min(32767, v - gemiddelde)) for v in a])
	blok = max(1, rate // 100)  # blokjes van 10 ms
	blokken = [a[i:i + blok] for i in range(0, len(a), blok)]

	# 2. Per blok: hoe hard, en welke versterking
	niveaus = [_rms(b) for b in blokken]
	gesorteerd = sorted(niveaus)
	ruis = gesorteerd[len(gesorteerd) // 10] if gesorteerd else 0
	poort = max(250.0, ruis * 2.5)
	drempel_db = -42.0
	gains = []
	g = 1.0
	for niveau in niveaus:
		if niveau < poort:
			doel = 0.12  # ruis tussen woorden wegdrukken
		else:
			db = 20 * math.log10(max(niveau, 1.0) / 32768.0)
			if db > drempel_db:
				uit_db = drempel_db + (db - drempel_db) / 3.0  # compressor 3:1
			else:
				uit_db = db
			doel = 10 ** ((uit_db - db) / 20.0)
		g = g * 0.4 + doel * 0.6 if doel < g else g * 0.9 + doel * 0.1
		gains.append(g)

	# 3. Zo luid mogelijk zonder kraken (normaliseren)
	pieken = [max(max(b), -min(b)) if len(b) else 0 for b in blokken]
	hoogste = max((p * gn for p, gn in zip(pieken, gains)), default=0)
	opmaak = MAX_PIEK / hoogste if hoogste > 0 else 1.0
	opmaak = min(opmaak, 40.0)

	uit = array("h")
	vorige = gains[0] * opmaak if gains else 1.0
	for b, gn, p in zip(blokken, gains, pieken):
		grens = MAX_PIEK / max(p, 1)
		g1 = min(gn * opmaak, grens)
		g0 = min(vorige, grens)
		uit.extend(_toepassen(b, g0, g1))
		vorige = g1

	with wave.open(pad, "wb") as w:
		w.setnchannels(1)
		w.setsampwidth(2)
		w.setframerate(rate)
		w.writeframes(uit.tobytes())
	return True
