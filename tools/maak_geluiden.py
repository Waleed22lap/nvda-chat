"""Maakt de natuurlijke geluiden van NVDA Chat (wav, 44,1 kHz mono 16 bit)."""
import math, random, struct, sys, wave, os

R = 22050
random.seed(7)


def leeg(sec):
    return [0.0] * int(R * sec)


def mix(buf, klank, start):
    i0 = int(start * R)
    if len(buf) < i0 + len(klank):
        buf.extend([0.0] * (i0 + len(klank) - len(buf)))
    for i, v in enumerate(klank):
        buf[i0 + i] += v


def noot(f, dur, partials, aanslag=0.003, vol=1.0):
    """Toon met boventonen: partials = [(verhouding, sterkte, uitklinktijd)]."""
    n = int(R * dur)
    uit = []
    for i in range(n):
        t = i / R
        a = min(1.0, t / aanslag)
        v = 0.0
        for verh, sterk, decay in partials:
            v += sterk * math.exp(-t / decay) * math.sin(2 * math.pi * f * verh * t)
        # zachte uitloop aan het eind (geen klik)
        staart = min(1.0, (n - i) / (R * 0.01))
        uit.append(v * a * staart * vol)
    return uit


def marimba(f, dur=0.6, vol=1.0):
    return noot(f, dur, [(1, 1.0, 0.18), (3.93, 0.25, 0.04), (9.2, 0.06, 0.012)], 0.002, vol)


def klokje(f, dur=1.2, vol=1.0):
    return noot(f, dur, [(1, 1.0, 0.45), (2.0, 0.35, 0.25), (2.76, 0.25, 0.18), (5.4, 0.08, 0.06)], 0.002, vol)


def glas(f, dur=0.5, vol=1.0):
    return noot(f, dur, [(1, 1.0, 0.25), (2.32, 0.15, 0.08)], 0.004, vol)


def hout(f, dur=0.12, vol=1.0):
    return noot(f, dur, [(1, 1.0, 0.025), (2.7, 0.5, 0.012), (5.1, 0.2, 0.006)], 0.0008, vol)


def druppel(f0=700, f1=1500, dur=0.18, vol=1.0):
    n = int(R * dur)
    uit, fase = [], 0.0
    for i in range(n):
        t = i / R
        f = f1 - (f1 - f0) * math.exp(-t / 0.02) if f1 > f0 else f0
        f = f0 * (f1 / f0) ** min(1.0, t / 0.05)
        fase += 2 * math.pi * f / R
        a = min(1.0, t / 0.002) * math.exp(-t / 0.045)
        uit.append(math.sin(fase) * a * vol)
    return uit


def zucht(dur=0.25, omhoog=True, vol=1.0):
    """Zacht 'woosh' (gefilterde ruis die omhoog of omlaag schuift)."""
    n = int(R * dur)
    uit, y1, y2 = [], 0.0, 0.0
    for i in range(n):
        t = i / n
        fc = (500 + 2500 * t) if omhoog else (3000 - 2500 * t)
        # tweede-orde bandfilter (eenvoudig)
        w = 2 * math.pi * fc / R
        r = 0.97
        x = random.uniform(-1, 1)
        y = x * (1 - r) + 2 * r * math.cos(w) * y1 - r * r * y2
        y2, y1 = y1, y
        env = math.sin(math.pi * t) ** 2
        uit.append(y * env * vol * 6)
    return uit


def schrijf(naam, buf, piek=0.35):
    m = max(abs(v) for v in buf) or 1
    k = piek / m
    data = b"".join(struct.pack("<h", int(max(-1, min(1, v * k)) * 32767)) for v in buf)
    with wave.open(os.path.join(DOEL, naam + ".wav"), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(R); w.writeframes(data)


DOEL = sys.argv[1]
os.makedirs(DOEL, exist_ok=True)

# Bericht binnen terwijl je in die chat zit: druppeltje
schrijf("bericht_hier", druppel(650, 1300, 0.2), 0.30)
# Bericht binnen (andere chat / venster dicht): twee marimbanoten
b = leeg(0.1); mix(b, marimba(784, 0.5), 0); mix(b, marimba(1175, 0.6), 0.11); schrijf("bericht", b, 0.35)
# NVDA Community-bericht: één zacht glastoontje
schrijf("community", glas(1046, 0.45), 0.25)
# Zelf verstuurd: zachte woosh omhoog
schrijf("verstuurd", zucht(0.22, True), 0.22)
# Bestand binnen: twee houtklopjes
b = leeg(0.1); mix(b, hout(520), 0); mix(b, hout(690), 0.12); schrijf("bestand", b, 0.4)
# Spraakbericht binnen: klokje
schrijf("spraak", klokje(880, 1.0), 0.3)
# Iemand komt online: twee oplopende glastoontjes
b = leeg(0.1); mix(b, glas(660, 0.35), 0); mix(b, glas(990, 0.45), 0.09); schrijf("online", b, 0.22)
# Beltoon (inkomend gesprek): marimba-melodie
b = leeg(0.1)
for i, (f, t) in enumerate(((659, 0), (784, 0.16), (988, 0.32), (784, 0.48), (1175, 0.64), (988, 0.9))):
    mix(b, marimba(f, 0.7), t)
schrijf("beltoon", b, 0.45)
# Gaat over bij de ander (uitgaand): zachte dubbele toon
b = leeg(0.1)
for t in (0, 0.45):
    mix(b, noot(440, 0.38, [(1, 1.0, 0.6), (1.5, 0.3, 0.4)], 0.03), t)
schrijf("gaat_over", b, 0.2)
# Bellen, nog niet aangekomen: zacht tikje
schrijf("bellen", hout(880, 0.08), 0.18)
# Verbonden: twee oplopende klokjes
b = leeg(0.1); mix(b, klokje(784, 0.5), 0); mix(b, klokje(1175, 0.7), 0.12); schrijf("verbonden", b, 0.3)
# Opgehangen: twee aflopende tonen
b = leeg(0.1); mix(b, glas(784, 0.4), 0); mix(b, glas(523, 0.55), 0.14); schrijf("opgehangen", b, 0.28)
# Opname start / stop: korte zachte klik omhoog / omlaag
schrijf("opname_start", druppel(900, 1600, 0.09), 0.3)
schrijf("opname_stop", druppel(1300, 700, 0.1), 0.3)
# Microfoon gedempt / aan
schrijf("gedempt", hout(400, 0.1), 0.3)
schrijf("microfoon_aan", hout(800, 0.1), 0.3)
# Fout / lukt niet: lage zachte dubbele klop
b = leeg(0.1); mix(b, hout(300, 0.15), 0); mix(b, hout(250, 0.18), 0.13); schrijf("fout", b, 0.35)

# ---------------- keuzes voor beltonen en gesprekstonen (instellingen) ----------------
def harp(f, dur=1.0, vol=1.0):
    return noot(f, dur, [(1, 1.0, 0.5), (2, 0.5, 0.3), (3, 0.3, 0.2), (4, 0.15, 0.12)], 0.002, vol)


def kalimba(f, dur=0.8, vol=1.0):
    return noot(f, dur, [(1, 1.0, 0.35), (5.9, 0.2, 0.03)], 0.002, vol)


def epiano(f, dur=1.2, vol=1.0):
    return noot(f, dur, [(1, 1.0, 0.6), (2, 0.25, 0.3), (14, 0.08, 0.02)], 0.003, vol)


def melodie(instrument, noten, dur):
    b = leeg(0.1)
    for f, t in noten:
        mix(b, instrument(f, dur), t)
    return b


# Beltonen (ongeveer 2 seconden, elke 3 seconden herhaald)
schrijf("beltoon_marimba", melodie(marimba, ((659, 0), (784, 0.16), (988, 0.32), (784, 0.48), (1175, 0.64), (988, 0.9)), 0.7), 0.45)
schrijf("beltoon_klokjes", melodie(klokje, ((784, 0), (988, 0.2), (1175, 0.4), (1568, 0.6), (1175, 1.0), (1568, 1.2)), 0.9), 0.4)
schrijf("beltoon_harp", melodie(harp, ((523, 0), (659, 0.12), (784, 0.24), (1046, 0.36), (1318, 0.48), (1046, 0.9), (784, 1.02)), 1.0), 0.42)
schrijf("beltoon_kalimba", melodie(kalimba, ((587, 0), (740, 0.18), (880, 0.36), (740, 0.54), (988, 0.72), (880, 1.08)), 0.8), 0.45)
schrijf("beltoon_piano", melodie(epiano, ((523, 0), (659, 0), (784, 0), (587, 0.6), (740, 0.6), (880, 0.6), (659, 1.2), (784, 1.2), (988, 1.2)), 1.0), 0.4)
schrijf("beltoon_zacht", melodie(glas, ((660, 0), (880, 0.3), (660, 0.9), (880, 1.2)), 0.6), 0.3)

# Gesprekstonen: gaat over (bij de ander), verbonden, opgehangen
# Zacht (standaard)
b = leeg(0.1)
for t in (0, 0.45):
    mix(b, noot(440, 0.38, [(1, 1.0, 0.6), (1.5, 0.3, 0.4)], 0.03), t)
schrijf("gaat_over_zacht", b, 0.2)
b = leeg(0.1); mix(b, klokje(784, 0.5), 0); mix(b, klokje(1175, 0.7), 0.12); schrijf("verbonden_zacht", b, 0.3)
b = leeg(0.1); mix(b, glas(784, 0.4), 0); mix(b, glas(523, 0.55), 0.14); schrijf("opgehangen_zacht", b, 0.28)
# Klokjes
schrijf("gaat_over_klokjes", melodie(klokje, ((660, 0), (660, 0.4)), 0.6), 0.2)
schrijf("verbonden_klokjes", melodie(klokje, ((880, 0), (1320, 0.1), (1760, 0.2)), 0.6), 0.28)
schrijf("opgehangen_klokjes", melodie(klokje, ((1320, 0), (990, 0.12), (660, 0.24)), 0.7), 0.26)
# Marimba
schrijf("gaat_over_marimba", melodie(marimba, ((392, 0), (494, 0.15)), 0.5), 0.25)
schrijf("verbonden_marimba", melodie(marimba, ((523, 0), (659, 0.09), (784, 0.18), (1046, 0.27)), 0.5), 0.35)
schrijf("opgehangen_marimba", melodie(marimba, ((784, 0), (659, 0.12), (523, 0.24)), 0.6), 0.33)
# Klassiek (zoals een gewone telefoon, maar zacht)
b = leeg(0.1)
mix(b, noot(425, 1.0, [(1, 1.0, 5.0)], 0.03), 0)
schrijf("gaat_over_klassiek", b, 0.16)
b = leeg(0.1); mix(b, noot(880, 0.12, [(1, 1.0, 1.0)], 0.005), 0); mix(b, noot(1320, 0.12, [(1, 1.0, 1.0)], 0.005), 0.14)
schrijf("verbonden_klassiek", b, 0.2)
b = leeg(0.1)
for i, f in enumerate((660, 550, 440)):
    mix(b, noot(f, 0.15, [(1, 1.0, 1.0)], 0.005), i * 0.2)
schrijf("opgehangen_klassiek", b, 0.2)
print("klaar")
