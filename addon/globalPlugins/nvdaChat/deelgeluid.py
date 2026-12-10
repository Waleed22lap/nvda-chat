# Patron Chat - geluid delen tijdens een gesprek.
# Neemt het geluid van de computer op (muziek, video, een programma), behalve het geluid van NVDA zelf.
# NVDA's eigen geluid (spraak en de stem van de ander in het gesprek) wordt uitgesloten, zodat de ander
# zichzelf niet terug hoort en jouw NVDA-spraak niet meekrijgt.
# Werkt met WASAPI "process loopback" (Windows 11 en nieuwer).

import collections
import ctypes
import os
import threading
from array import array
from ctypes import HRESULT, POINTER, Structure, byref, c_uint32, c_uint64, c_ulong, c_ushort, c_void_p, c_wchar_p
from ctypes.wintypes import DWORD

import comtypes
from comtypes import GUID, COMObject, IUnknown, STDMETHOD

from .audio import RATE, WAVEFORMATEX

VT_BLOB = 65
AUDIOCLIENT_ACTIVATION_TYPE_PROCESS_LOOPBACK = 1
PROCESS_LOOPBACK_MODE_EXCLUDE_TARGET_PROCESS_TREE = 1
AUDCLNT_SHAREMODE_SHARED = 0
AUDCLNT_STREAMFLAGS_LOOPBACK = 0x00020000
AUDCLNT_STREAMFLAGS_EVENTCALLBACK = 0x00040000
AUDCLNT_STREAMFLAGS_AUTOCONVERTPCM = 0x80000000
AUDCLNT_STREAMFLAGS_SRC_DEFAULT_QUALITY = 0x08000000
AUDCLNT_BUFFERFLAGS_SILENT = 0x2
VIRTUAL_AUDIO_DEVICE_PROCESS_LOOPBACK = "VAD\\Process_Loopback"
MAX_BUFFER = RATE  # hoogstens 1 seconde bewaren
VOLUME = 0.8


class DeelFout(Exception):
	pass


class AUDIOCLIENT_PROCESS_LOOPBACK_PARAMS(Structure):
	_fields_ = [("TargetProcessId", DWORD), ("ProcessLoopbackMode", ctypes.c_int)]


class AUDIOCLIENT_ACTIVATION_PARAMS(Structure):
	_fields_ = [("ActivationType", ctypes.c_int), ("ProcessLoopbackParams", AUDIOCLIENT_PROCESS_LOOPBACK_PARAMS)]


class BLOB(Structure):
	_fields_ = [("cbSize", c_ulong), ("pBlobData", c_void_p)]


class _PV(ctypes.Union):
	_fields_ = [("blob", BLOB), ("pad", c_void_p * 2)]


class PROPVARIANT(Structure):
	_fields_ = [("vt", c_ushort), ("r1", c_ushort), ("r2", c_ushort), ("r3", c_ushort), ("waarde", _PV)]


class IAudioCaptureClient(IUnknown):
	_iid_ = GUID("{C8ADBD64-E71E-48a0-A4DE-185C395CD317}")
	_methods_ = [
		STDMETHOD(HRESULT, "GetBuffer", [POINTER(c_void_p), POINTER(c_uint32), POINTER(DWORD), POINTER(c_uint64), POINTER(c_uint64)]),
		STDMETHOD(HRESULT, "ReleaseBuffer", [c_uint32]),
		STDMETHOD(HRESULT, "GetNextPacketSize", [POINTER(c_uint32)]),
	]


class IAudioClient(IUnknown):
	_iid_ = GUID("{1CB9AD4C-DBFA-4c32-B178-C2F568A703B2}")
	_methods_ = [
		STDMETHOD(HRESULT, "Initialize", [ctypes.c_int, DWORD, ctypes.c_longlong, ctypes.c_longlong, POINTER(WAVEFORMATEX), POINTER(GUID)]),
		STDMETHOD(HRESULT, "GetBufferSize", [POINTER(c_uint32)]),
		STDMETHOD(HRESULT, "GetStreamLatency", [POINTER(ctypes.c_longlong)]),
		STDMETHOD(HRESULT, "GetCurrentPadding", [POINTER(c_uint32)]),
		STDMETHOD(HRESULT, "IsFormatSupported", [ctypes.c_int, POINTER(WAVEFORMATEX), c_void_p]),
		STDMETHOD(HRESULT, "GetMixFormat", [c_void_p]),
		STDMETHOD(HRESULT, "GetDevicePeriod", [POINTER(ctypes.c_longlong), POINTER(ctypes.c_longlong)]),
		STDMETHOD(HRESULT, "Start", []),
		STDMETHOD(HRESULT, "Stop", []),
		STDMETHOD(HRESULT, "Reset", []),
		STDMETHOD(HRESULT, "SetEventHandle", [c_void_p]),
		STDMETHOD(HRESULT, "GetService", [POINTER(GUID), POINTER(c_void_p)]),
	]


class IActivateAudioInterfaceAsyncOperation(IUnknown):
	_iid_ = GUID("{72A22D78-CDE4-431D-B8CC-843A71199B6D}")
	_methods_ = [
		STDMETHOD(HRESULT, "GetActivateResult", [POINTER(HRESULT), POINTER(POINTER(IUnknown))]),
	]


class IActivateAudioInterfaceCompletionHandler(IUnknown):
	_iid_ = GUID("{41D949AB-9862-444A-80F6-C261334DA5EB}")
	_methods_ = [
		STDMETHOD(HRESULT, "ActivateCompleted", [POINTER(IActivateAudioInterfaceAsyncOperation)]),
	]


class IAgileObject(IUnknown):
	_iid_ = GUID("{94EA2B94-E9CC-49E0-C0FF-EE64CA8F5B90}")
	_methods_ = []


class _Klaar(COMObject):
	"""Wordt door Windows aangeroepen als het opnameapparaat klaar is."""

	_com_interfaces_ = [IActivateAudioInterfaceCompletionHandler, IAgileObject]

	def __init__(self):
		super().__init__()
		self.event = threading.Event()
		self.client = None
		self.fout = None

	def IActivateAudioInterfaceCompletionHandler_ActivateCompleted(self, this, operatie):
		try:
			hr = HRESULT()
			unk = POINTER(IUnknown)()
			operatie.GetActivateResult(byref(hr), byref(unk))
			if hr.value < 0:
				self.fout = hr.value
			else:
				self.client = unk.QueryInterface(IAudioClient)
		except Exception as e:
			self.fout = e
		finally:
			self.event.set()
		return 0


class Systeemgeluid:
	"""Neemt het computergeluid op (zonder NVDA zelf) als mono 16-bit op RATE Hz."""

	def __init__(self):
		self.buffer = collections.deque()
		self.aantal = 0
		self.lock = threading.Lock()
		self.actief = False
		self.thread = None
		self.klaar_event = threading.Event()
		self.fout = None

	def start(self):
		"""Start de opname. Gooit DeelFout als het op deze computer niet kan."""
		self.actief = True
		self.thread = threading.Thread(target=self._lus, daemon=True)
		self.thread.start()
		self.klaar_event.wait(10)
		if self.fout is not None or not self.klaar_event.is_set():
			self.actief = False
			raise DeelFout(str(self.fout or "timeout"))

	def _maak_client(self):
		params = AUDIOCLIENT_ACTIVATION_PARAMS()
		params.ActivationType = AUDIOCLIENT_ACTIVATION_TYPE_PROCESS_LOOPBACK
		params.ProcessLoopbackParams.TargetProcessId = os.getpid()
		params.ProcessLoopbackParams.ProcessLoopbackMode = PROCESS_LOOPBACK_MODE_EXCLUDE_TARGET_PROCESS_TREE
		pv = PROPVARIANT()
		pv.vt = VT_BLOB
		pv.waarde.blob.cbSize = ctypes.sizeof(params)
		pv.waarde.blob.pBlobData = ctypes.cast(byref(params), c_void_p)
		klaar = _Klaar()
		handler = klaar.QueryInterface(IActivateAudioInterfaceCompletionHandler)
		operatie = POINTER(IActivateAudioInterfaceAsyncOperation)()
		activeer = ctypes.windll.mmdevapi.ActivateAudioInterfaceAsync
		activeer.restype = HRESULT
		activeer.argtypes = [
			c_wchar_p, POINTER(GUID), POINTER(PROPVARIANT),
			POINTER(IActivateAudioInterfaceCompletionHandler), POINTER(POINTER(IActivateAudioInterfaceAsyncOperation)),
		]
		iid = IAudioClient._iid_
		activeer(VIRTUAL_AUDIO_DEVICE_PROCESS_LOOPBACK, byref(iid), byref(pv), handler, byref(operatie))
		if not klaar.event.wait(5):
			raise DeelFout("activeren duurt te lang")
		if klaar.fout is not None or klaar.client is None:
			raise DeelFout("activeren mislukt: %s" % klaar.fout)
		self._houd_vast = (params, pv, klaar, handler, operatie)
		return klaar.client

	def _lus(self):
		comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
		kernel32 = ctypes.windll.kernel32
		event = None
		client = None
		try:
			client = self._maak_client()
			fmt = WAVEFORMATEX()
			fmt.wFormatTag = 1
			fmt.nChannels = 1
			fmt.nSamplesPerSec = RATE
			fmt.wBitsPerSample = 16
			fmt.nBlockAlign = 2
			fmt.nAvgBytesPerSec = RATE * 2
			fmt.cbSize = 0
			client.Initialize(
				AUDCLNT_SHAREMODE_SHARED,
				AUDCLNT_STREAMFLAGS_LOOPBACK | AUDCLNT_STREAMFLAGS_EVENTCALLBACK
				| AUDCLNT_STREAMFLAGS_AUTOCONVERTPCM | AUDCLNT_STREAMFLAGS_SRC_DEFAULT_QUALITY,
				2000000, 0, byref(fmt), None,
			)
			event = kernel32.CreateEventW(None, False, False, None)
			client.SetEventHandle(event)
			p = c_void_p()
			client.GetService(byref(IAudioCaptureClient._iid_), byref(p))
			capture = ctypes.cast(p, POINTER(IAudioCaptureClient))
			client.Start()
		except Exception as e:
			self.fout = e
			self.klaar_event.set()
			comtypes.CoUninitialize()
			return
		self.klaar_event.set()
		try:
			pakket = c_uint32()
			data = c_void_p()
			frames = c_uint32()
			vlaggen = DWORD()
			while self.actief:
				kernel32.WaitForSingleObject(event, 100)
				while self.actief:
					capture.GetNextPacketSize(byref(pakket))
					if not pakket.value:
						break
					capture.GetBuffer(byref(data), byref(frames), byref(vlaggen), None, None)
					n = frames.value
					if n:
						if vlaggen.value & AUDCLNT_BUFFERFLAGS_SILENT or not data.value:
							stuk = bytes(n * 2)
						else:
							stuk = ctypes.string_at(data.value, n * 2)
						self._bewaar(stuk)
					capture.ReleaseBuffer(n)
		except Exception:
			pass
		finally:
			try:
				client.Stop()
			except Exception:
				pass
			if event:
				kernel32.CloseHandle(event)
			self._houd_vast = None
			comtypes.CoUninitialize()

	def _bewaar(self, stuk):
		with self.lock:
			self.buffer.append(stuk)
			self.aantal += len(stuk) // 2
			while self.aantal > MAX_BUFFER and self.buffer:
				oud = self.buffer.popleft()
				self.aantal -= len(oud) // 2

	VOORRAAD = RATE * 120 // 1000   # 120 ms voorraad: kleine haperingen van Windows vangen we zo op
	MAX_ACHTER = RATE * 400 // 1000  # meer dan 400 ms achter: bijspringen (klokken lopen nooit precies gelijk)

	def lees(self, samples):
		"""Geeft precies `samples` samples. Houdt een kleine voorraad aan, zodat het gedeelde
		geluid niet hapert (vroeger werd elk klein tekort met stilte gevuld: dat gaf tikjes)."""
		nodig = samples * 2
		delen = []
		with self.lock:
			if not getattr(self, "_loopt", False):
				if self.aantal < samples + self.VOORRAAD:
					return bytes(nodig)  # eerst een voorraad opbouwen
				self._loopt = True
			if self.aantal < samples:
				# Tekort: niet stukje voor stukje aanvullen, maar opnieuw een voorraad opbouwen
				self._loopt = False
				return bytes(nodig)
			while self.aantal > samples + self.MAX_ACHTER and self.buffer:
				oud = self.buffer.popleft()
				self.aantal -= len(oud) // 2
			while nodig > 0 and self.buffer:
				stuk = self.buffer.popleft()
				if len(stuk) > nodig:
					self.buffer.appendleft(stuk[nodig:])
					stuk = stuk[:nodig]
				delen.append(stuk)
				nodig -= len(stuk)
				self.aantal -= len(stuk) // 2
		uit = b"".join(delen)
		if nodig > 0:
			uit += bytes(nodig)
		return uit

	def stop(self):
		self.actief = False
		if self.thread:
			self.thread.join(1)


def meng(stem, deel, volume=VOLUME):
	"""Mengt het gedeelde geluid door je stem (beide 16-bit mono, even lang)."""
	a = array("h")
	a.frombytes(stem[: len(stem) // 2 * 2])
	b = array("h")
	b.frombytes(deel[: len(a) * 2])
	for i in range(min(len(a), len(b))):
		v = a[i] + int(b[i] * volume)
		a[i] = 32767 if v > 32767 else (-32768 if v < -32768 else v)
	return a.tobytes()
