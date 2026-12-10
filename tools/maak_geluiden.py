"""Maakt de natuurlijke geluiden van NVDA Chat (wav, 44,1 kHz mono 16 bit)."""
import math, random, struct, sys, wave, os

R = 32000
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
            if f * verh > R * 0.45:
                continue  # boven de hoogste toon die past: weglaten (anders klinkt het vals)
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
# Iemand noemt je met @naam: drie heldere tonen omhoog
b = leeg(0.1); mix(b, glas(1046, 0.4), 0); mix(b, glas(1318, 0.4), 0.09); mix(b, glas(1568, 0.6), 0.18); schrijf("vermelding", b, 0.4)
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


def galm(buf, nat=0.28, lengte=1.4):
    """Zachte, warme galm (Schroeder): maakt de klank voller en 'duurder'."""
    x = list(buf) + [0.0] * int(R * lengte)
    n = len(x)
    som = [0.0] * n
    for vert, fb in ((0.0297, 0.80), (0.0371, 0.78), (0.0411, 0.76), (0.0437, 0.74)):
        d = int(vert * R)
        y = [0.0] * n
        lp = 0.0
        for i in range(n):
            terug = y[i - d] if i >= d else 0.0
            lp = lp * 0.4 + terug * 0.6  # hoge tonen in de galm dempen (warm)
            y[i] = x[i] + fb * lp
            som[i] += y[i]
    for vert, g in ((0.005, 0.7), (0.0017, 0.7)):
        d = int(vert * R)
        y = [0.0] * n
        for i in range(n):
            xd = som[i - d] if i >= d else 0.0
            yd = y[i - d] if i >= d else 0.0
            y[i] = -g * som[i] + xd + g * yd
        som = y
    return [x[i] + som[i] * nat * 0.25 for i in range(n)]


def koor(instrument, f, dur, vol=1.0, cent=6):
    """Twee iets ontstemde lagen: breder en rijker geluid."""
    a = instrument(f * 2 ** (cent / 1200), dur, vol * 0.55)
    b = instrument(f * 2 ** (-cent / 1200), dur, vol * 0.55)
    return [x + y for x, y in zip(a, b)]


def kristal(f, dur=1.6, vol=1.0):
    return noot(f, dur, [(1, 1.0, 0.9), (2.01, 0.4, 0.5), (3.0, 0.18, 0.3), (4.2, 0.1, 0.15), (5.43, 0.05, 0.08)], 0.002, vol)


def lounge(f, dur=1.8, vol=1.0):
    # Warme elektrische piano (Rhodes-achtig) met korte 'tine'-klank
    return noot(f, dur, [(1, 1.0, 0.9), (2, 0.3, 0.45), (3, 0.08, 0.25), (14.1, 0.05, 0.015)], 0.004, vol)


def gouden_harp(f, dur=1.6, vol=1.0):
    return noot(f, dur, [(1, 1.0, 0.8), (2, 0.45, 0.45), (3, 0.22, 0.3), (4, 0.1, 0.2), (5, 0.05, 0.12)], 0.0015, vol)


def bas(f, dur=1.2, vol=1.0):
    return noot(f, dur, [(1, 1.0, 0.5), (2, 0.25, 0.3)], 0.01, vol)


def compositie(lagen, lengte):
    b = [0.0] * int(R * lengte)
    for instrument, f, t, dur, vol in lagen:
        mix(b, instrument(f, dur, vol), t)
    return b


# Beltonen (ongeveer 2 seconden, elke 3 seconden herhaald)
# El Patron (standaard): de marimba-melodie, nu met galm
schrijf("beltoon_marimba", galm(melodie(marimba, ((659, 0), (784, 0.16), (988, 0.32), (784, 0.48), (1175, 0.64), (988, 0.9)), 0.7), 0.22, 0.8), 0.45)
# Kristal: glinsterende kristallen klokjes, breed en helder
schrijf("beltoon_kristal", galm(compositie([
    (lambda f, d, v: koor(kristal, f, d, v), f, t, 1.4, v) for f, t, v in
    ((1568, 0, 0.8), (1976, 0.14, 0.7), (2349, 0.28, 0.7), (3136, 0.42, 0.5), (2349, 0.8, 0.6), (1976, 0.94, 0.6), (2637, 1.08, 0.5))
], 2.0), 0.35, 1.2), 0.38)
# Gouden harp: arpeggio over een akkoord met zachte basnoot
schrijf("beltoon_harp", galm(compositie(
    [(bas, 131, 0, 1.6, 0.5)] +
    [(lambda f, d, v: koor(gouden_harp, f, d, v, 4), f, t, 1.4, 0.7) for f, t in
     ((523, 0), (659, 0.1), (784, 0.2), (988, 0.3), (1046, 0.4), (1318, 0.5), (1568, 0.6), (1318, 0.95), (1046, 1.05))],
    2.0), 0.3, 1.2), 0.42)
# Lounge piano: drie warme akkoorden (Cmaj9 - Am9 - Fmaj7) met bas
schrijf("beltoon_piano", galm(compositie(
    [(bas, 131, 0, 0.8, 0.6), (bas, 110, 0.6, 0.8, 0.6), (bas, 87, 1.2, 1.0, 0.6)] +
    [(lounge, f, t, 1.3, 0.45) for t, akkoord in ((0, (330, 392, 494, 587)), (0.6, (262, 330, 392, 494)), (1.2, (220, 330, 440, 523)))
     for f in akkoord],
    2.2), 0.3, 1.2), 0.42)
# Kalimba: houten tokkelklanken met galm
schrijf("beltoon_kalimba", galm(compositie(
    [(lambda f, d, v: koor(kalimba, f, d, v, 3), f, t, 0.9, 0.8) for f, t in
     ((587, 0), (740, 0.16), (880, 0.32), (1175, 0.48), (880, 0.64), (988, 0.8), (740, 1.04))], 1.8), 0.3, 1.0), 0.45)

# Gesprekstonen: gaat over (bij de ander), verbonden, opgehangen
# Zacht (standaard)
b = leeg(0.1)
for t in (0, 0.45):
    mix(b, noot(440, 0.38, [(1, 1.0, 0.6), (1.5, 0.3, 0.4)], 0.03), t)
schrijf("gaat_over_zacht", b, 0.2)
b = leeg(0.1); mix(b, klokje(784, 0.5), 0); mix(b, klokje(1175, 0.7), 0.12); schrijf("verbonden_zacht", b, 0.3)
b = leeg(0.1); mix(b, glas(784, 0.4), 0); mix(b, glas(523, 0.55), 0.14); schrijf("opgehangen_zacht", b, 0.28)
# Kristal
schrijf("gaat_over_kristal", galm(melodie(kristal, ((1318, 0), (1568, 0.3)), 0.9), 0.3, 0.6), 0.18)
schrijf("verbonden_kristal", galm(melodie(kristal, ((1046, 0), (1318, 0.08), (1568, 0.16), (2093, 0.24)), 0.9), 0.3, 0.6), 0.26)
schrijf("opgehangen_kristal", galm(melodie(kristal, ((1568, 0), (1318, 0.12), (1046, 0.24)), 0.9), 0.3, 0.6), 0.24)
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
