"""Patron Chat - welke microfoon en luidspreker gebruiken we in gesprekken?

Standaard ('automatisch') kiezen we een headset als die er is: bluetooth, USB of een
koptelefoon met microfoon aan de aansluiting. Pas als er geen headset is, nemen we de
ingebouwde microfoon en luidsprekers. Je kunt in de instellingen en in het belscherm ook zelf kiezen.
"""

import ctypes
from ctypes import POINTER, byref, c_uint, c_void_p, c_wchar_p

from logHandler import log

try:
	import comtypes
	from comtypes import GUID, HRESULT, IUnknown, STDMETHOD
except ImportError:  # buiten Windows
	comtypes = None

E_RENDER, E_CAPTURE = 0, 1
E_CONSOLE, E_COMMUNICATIONS = 0, 2
DEVICE_STATE_ACTIVE = 1
WAVE_MAPPER = 0xFFFFFFFF
DRV_QUERYFUNCTIONINSTANCEIDSIZE = 0x0811
DRV_QUERYFUNCTIONINSTANCEID = 0x0812

if comtypes:
	class PROPERTYKEY(ctypes.Structure):
		_fields_ = [("fmtid", GUID), ("pid", ctypes.c_ulong)]

	class _PVW(ctypes.Union):
		_fields_ = [("pwszVal", c_wchar_p), ("ulVal", ctypes.c_ulong), ("p", c_void_p)]

	class PROPVARIANT(ctypes.Structure):
		_anonymous_ = ("w",)
		_fields_ = [("vt", ctypes.c_ushort), ("r1", ctypes.c_ushort), ("r2", ctypes.c_ushort),
		            ("r3", ctypes.c_ushort), ("w", _PVW), ("extra", c_void_p)]

	class IPropertyStore(IUnknown):
		_iid_ = GUID("{886d8eeb-8cf2-4446-8d02-cdba1dbdcf99}")
		_methods_ = [
			STDMETHOD(HRESULT, "GetCount", [POINTER(ctypes.c_ulong)]),
			STDMETHOD(HRESULT, "GetAt", [ctypes.c_ulong, POINTER(PROPERTYKEY)]),
			STDMETHOD(HRESULT, "GetValue", [POINTER(PROPERTYKEY), POINTER(PROPVARIANT)]),
		]

	class IMMDevice(IUnknown):
		_iid_ = GUID("{D666063F-1587-4E43-81F1-B948E807363F}")
		_methods_ = [
			STDMETHOD(HRESULT, "Activate", [POINTER(GUID), ctypes.c_ulong, c_void_p, POINTER(c_void_p)]),
			STDMETHOD(HRESULT, "OpenPropertyStore", [ctypes.c_ulong, POINTER(POINTER(IPropertyStore))]),
			STDMETHOD(HRESULT, "GetId", [POINTER(c_wchar_p)]),
			STDMETHOD(HRESULT, "GetState", [POINTER(ctypes.c_ulong)]),
		]

	class IMMDeviceCollection(IUnknown):
		_iid_ = GUID("{0BD7A1BE-7A1A-44DB-8397-CC5392387B5E}")
		_methods_ = [
			STDMETHOD(HRESULT, "GetCount", [POINTER(c_uint)]),
			STDMETHOD(HRESULT, "Item", [c_uint, POINTER(POINTER(IMMDevice))]),
		]

	class IMMDeviceEnumerator(IUnknown):
		_iid_ = GUID("{A95664D2-9614-4F35-A746-DE8DB63617E6}")
		_methods_ = [
			STDMETHOD(HRESULT, "EnumAudioEndpoints", [ctypes.c_int, ctypes.c_ulong, POINTER(POINTER(IMMDeviceCollection))]),
			STDMETHOD(HRESULT, "GetDefaultAudioEndpoint", [ctypes.c_int, ctypes.c_int, POINTER(POINTER(IMMDevice))]),
			STDMETHOD(HRESULT, "GetDevice", [c_wchar_p, POINTER(POINTER(IMMDevice))]),
		]

	CLSID_MMDeviceEnumerator = GUID("{BCDE0395-E52F-467C-8E3D-C4579291692E}")
	PKEY_FriendlyName = PROPERTYKEY(GUID("{a45c254e-df1c-4efd-8020-67d146a850e0}"), 14)
	PKEY_EnumeratorName = PROPERTYKEY(GUID("{a45c254e-df1c-4efd-8020-67d146a850e0}"), 24)
	PKEY_DeviceDesc = PROPERTYKEY(GUID("{a45c254e-df1c-4efd-8020-67d146a850e0}"), 2)
	PKEY_InterfaceName = PROPERTYKEY(GUID("{026e516e-b814-414b-83cd-856d6fef4822}"), 2)
	PKEY_FormFactor = PROPERTYKEY(GUID("{1da5d803-d492-4edd-8c23-e0c0ffee7f0e}"), 0)


def _enumerator():
	comtypes.CoInitialize()
	return comtypes.CoCreateInstance(CLSID_MMDeviceEnumerator, interface=IMMDeviceEnumerator)


def _id(dev):
	p = c_wchar_p()
	dev.GetId(byref(p))
	waarde = p.value
	ctypes.windll.ole32.CoTaskMemFree(p)
	return waarde


def _eigenschappen(dev):
	"""(naam, enumerator, vormfactor) van een apparaat."""
	naam, enum, vorm = "", "", -1
	try:
		store = POINTER(IPropertyStore)()
		dev.OpenPropertyStore(0, byref(store))
		for sleutel in (PKEY_FriendlyName, PKEY_EnumeratorName, PKEY_DeviceDesc, PKEY_InterfaceName, PKEY_FormFactor):
			pv = PROPVARIANT()
			try:
				store.GetValue(byref(sleutel), byref(pv))
			except Exception:
				continue
			if pv.vt == 31:  # VT_LPWSTR
				if sleutel is PKEY_FriendlyName:
					naam = pv.pwszVal or ""
				else:
					# enumerator + omschrijving + naam van de geluidskaart samen (bijv. "Hands-Free AG Audio", "USB Audio")
					enum += " " + (pv.pwszVal or "")
			elif pv.vt in (19, 3):  # VT_UI4 / VT_I4
				vorm = pv.ulVal
			ctypes.windll.ole32.PropVariantClear(byref(pv))
	except Exception:
		pass
	return naam, enum, vorm


HEADSET_WOORDEN = ("headset", "headphone", "koptelefoon", "hoofdtelefoon", "oortje", "earbud", "airpods",
                   "buds", "hands-free", "handsfree", "jabra", "plantronics", "poly ", "logitech", "hyperx",
                   "steelseries", "razer", "sennheiser", "epos", "corsair", "bose", "sony wh", "sony wf")
INGEBOUWD_WOORDEN = ("array", "matrix", "ingebouwd", "geïntegreerd", "internal", "built-in", "integrated",
                     "intel smart sound", "laptop")


EXTERN_WOORDEN = ("bluetooth", "hands-free", "handsfree", "ag audio", "usb", "bth", "wireless", "draadloos")
INTERN_KAART = ("realtek", "intel", "smart sound", "conexant", "high definition audio", "cirrus", "synaptics",
                "amd audio", "dolby", "senary", "sst ")


def _score(naam, enum, vorm):
	"""Hoe graag we dit apparaat willen: headsets (bluetooth, USB, aansluiting) hoog, ingebouwd laag."""
	n = naam.lower()
	alles = (naam + " " + enum).lower()
	score = 0
	if any(w in alles for w in EXTERN_WOORDEN):
		score += 3
	if vorm in (3, 5, 6):  # koptelefoon, headset, handset
		score += 2
	if any(w in alles for w in HEADSET_WOORDEN):
		score += 2
	if any(w in alles for w in INGEBOUWD_WOORDEN):
		score -= 2
	if any(w in alles for w in INTERN_KAART) and score <= 0:
		score -= 1
	if vorm in (8, 9):  # S/PDIF of beeldscherm (HDMI): liever niet
		score -= 2
	return score


def lijst(opnemen):
	"""Actieve apparaten [(id, naam, score)], in dezelfde volgorde als Windows ze opsomt."""
	if not comtypes:
		return []
	try:
		en = _enumerator()
		col = POINTER(IMMDeviceCollection)()
		en.EnumAudioEndpoints(E_CAPTURE if opnemen else E_RENDER, DEVICE_STATE_ACTIVE, byref(col))
		n = c_uint()
		col.GetCount(byref(n))
		uit = []
		for i in range(n.value):
			dev = POINTER(IMMDevice)()
			col.Item(i, byref(dev))
			naam, enum, vorm = _eigenschappen(dev)
			uit.append((_id(dev), naam, _score(naam, enum, vorm)))
			log.info("Patron Chat: apparaat %r (%s) vorm %s score %d" % (naam, enum.strip(), vorm, uit[-1][2]))
		return uit
	except Exception:
		log.warning("Patron Chat: apparaten opsommen mislukt", exc_info=True)
		return []


def standaard(opnemen, rol=E_COMMUNICATIONS):
	if not comtypes:
		return None
	try:
		en = _enumerator()
		dev = POINTER(IMMDevice)()
		en.GetDefaultAudioEndpoint(E_CAPTURE if opnemen else E_RENDER, rol, byref(dev))
		return _id(dev)
	except Exception:
		return None


def gekozen(opnemen):
	"""Het id van het apparaat dat we moeten gebruiken (keuze uit de instellingen, anders automatisch)."""
	try:
		import config
		keuze = config.conf["nvdaChat"]["microfoon" if opnemen else "luidspreker"]
	except Exception:
		keuze = ""
	alles = lijst(opnemen)
	if keuze and keuze in [a[0] for a in alles]:
		return keuze
	return automatisch(opnemen, alles)


def automatisch(opnemen, alles=None):
	"""Een headset als die er is (bluetooth of bekabeld), anders de standaard van Windows."""
	alles = lijst(opnemen) if alles is None else alles
	comm = standaard(opnemen, E_COMMUNICATIONS) or standaard(opnemen, E_CONSOLE)
	if not alles:
		return comm
	beste = max(a[2] for a in alles)
	if beste <= 0:
		return comm
	kandidaten = [a[0] for a in alles if a[2] == beste]
	return comm if comm in kandidaten else kandidaten[0]


def is_headset(opnemen=True):
	"""Is het gekozen apparaat een headset/koptelefoon? Dan is echo-annulering niet nodig."""
	dev = gekozen(opnemen)
	for i, _n, score in lijst(opnemen):
		if i == dev:
			return score > 0
	return False


def naam_van(dev_id, opnemen):
	for i, n, _s in lijst(opnemen):
		if i == dev_id:
			return n
	return ""


def dmo_index(opnemen):
	"""Plaats van het gekozen apparaat in de lijst (voor de echo-annulering van Windows), of -1."""
	dev = gekozen(opnemen)
	ids = [a[0] for a in lijst(opnemen)]
	return ids.index(dev) if dev in ids else -1


def wave_id(opnemen):
	"""Het nummer van het gekozen apparaat voor waveIn/waveOut (of WAVE_MAPPER = standaard)."""
	dev = gekozen(opnemen)
	if not dev:
		return WAVE_MAPPER
	try:
		winmm = ctypes.windll.winmm
		aantal = winmm.waveInGetNumDevs() if opnemen else winmm.waveOutGetNumDevs()
		bericht = winmm.waveInMessage if opnemen else winmm.waveOutMessage
		bericht.argtypes = [c_void_p, c_uint, c_void_p, c_void_p]
		for nr in range(aantal):
			grootte = ctypes.c_ulong()
			if bericht(c_void_p(nr), DRV_QUERYFUNCTIONINSTANCEIDSIZE, byref(grootte), None):
				continue
			buf = ctypes.create_unicode_buffer(grootte.value // 2 + 2)
			if bericht(c_void_p(nr), DRV_QUERYFUNCTIONINSTANCEID, buf, c_void_p(grootte.value)):
				continue
			if buf.value.lower() == dev.lower():
				log.info("Patron Chat: %s via apparaatnummer %d" % ("microfoon" if opnemen else "luidspreker", nr))
				return nr
		# Tweede manier: op naam zoeken (Windows kort de naam af tot 31 tekens)
		naam = naam_van(dev, opnemen)
		if naam:
			class CAPS(ctypes.Structure):
				_fields_ = [("wMid", ctypes.c_ushort), ("wPid", ctypes.c_ushort), ("vDriverVersion", c_uint),
				            ("szPname", ctypes.c_wchar * 32), ("rest", ctypes.c_byte * 64)]
			caps_f = winmm.waveInGetDevCapsW if opnemen else winmm.waveOutGetDevCapsW
			for nr in range(aantal):
				caps = CAPS()
				if caps_f(c_void_p(nr), byref(caps), ctypes.sizeof(caps)):
					continue
				kort = caps.szPname.strip()
				if kort and (naam.startswith(kort) or kort.startswith(naam[:31])):
					log.info("Patron Chat: %s %r via naam, nummer %d" % ("microfoon" if opnemen else "luidspreker", naam, nr))
					return nr
		log.warning("Patron Chat: apparaat %r niet gevonden voor waveIn/waveOut" % naam)
	except Exception:
		log.warning("Patron Chat: wave-apparaat zoeken mislukt", exc_info=True)
	return WAVE_MAPPER
