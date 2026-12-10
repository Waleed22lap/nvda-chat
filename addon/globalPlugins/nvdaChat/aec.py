"""Patron Chat - echte echo-annulering met de ingebouwde Windows "Voice Capture DSP".

Dit is dezelfde soort techniek die belprogramma's gebruiken: Windows luistert mee naar
wat er uit je luidsprekers komt (de ander, maar ook NVDA) en haalt dat uit het geluid
van je microfoon. Zo kun je tegelijk praten, ook met luidsprekers.

Werkt dit op een computer niet, dan geeft start() een AudioFout en gebruikt de add-on
de eenvoudige echo-onderdrukking.
"""

import ctypes
import threading
import time
from ctypes import HRESULT, POINTER, byref, c_longlong, c_ubyte, c_ulong, c_ushort, c_void_p

import comtypes
from comtypes import GUID, IUnknown, STDMETHOD, COMObject

from .audio import CHUNK_MS, RATE, AudioFout, WAVEFORMATEX

DWORD = c_ulong

CLSID_CWMAudioAEC = GUID("{745057C7-F353-4F2D-A7EE-58434477730E}")
MEDIATYPE_Audio = GUID("{73647561-0000-0010-8000-00AA00389B71}")
MEDIASUBTYPE_PCM = GUID("{00000001-0000-0010-8000-00AA00389B71}")
FORMAT_WaveFormatEx = GUID("{05589F81-C356-11CE-BF01-00AA0055595A}")
AEC_PROPS = GUID("{6F52C567-0360-4BD2-9617-CCBF1421C939}")
PID_SYSTEM_MODE = 2
PID_DMO_SOURCE_MODE = 3
PID_DEVICE_INDEXES = 4
PID_FEATURE_MODE = 5
PID_ECHO_LENGTH = 7
PID_NS = 8
PID_AGC = 9
PID_AES = 10
PID_CENTER_CLIP = 12
SINGLE_CHANNEL_AEC = 0
VT_I4 = 3
VT_BOOL = 11
DMO_INCOMPLETE = 0x01000000


class DMO_MEDIA_TYPE(ctypes.Structure):
	_fields_ = [
		("majortype", GUID), ("subtype", GUID), ("bFixedSizeSamples", ctypes.c_int),
		("bTemporalCompression", ctypes.c_int), ("lSampleSize", c_ulong), ("formattype", GUID),
		("pUnk", c_void_p), ("cbFormat", c_ulong), ("pbFormat", c_void_p),
	]


class PROPERTYKEY(ctypes.Structure):
	_fields_ = [("fmtid", GUID), ("pid", DWORD)]


class _PV_WAARDE(ctypes.Union):
	_fields_ = [("ll", c_longlong), ("p", c_void_p * 2)]


class PROPVARIANT(ctypes.Structure):
	_fields_ = [
		("vt", c_ushort), ("r1", c_ushort), ("r2", c_ushort), ("r3", c_ushort), ("waarde", _PV_WAARDE),
	]


class IMediaBuffer(IUnknown):
	_iid_ = GUID("{59EFF8B9-938C-4A26-82F2-95CB84CDC837}")
	_methods_ = [
		STDMETHOD(HRESULT, "SetLength", [DWORD]),
		STDMETHOD(HRESULT, "GetMaxLength", [POINTER(DWORD)]),
		STDMETHOD(HRESULT, "GetBufferAndLength", [POINTER(POINTER(c_ubyte)), POINTER(DWORD)]),
	]


class DMO_OUTPUT_DATA_BUFFER(ctypes.Structure):
	_fields_ = [
		("pBuffer", POINTER(IMediaBuffer)), ("dwStatus", DWORD),
		("rtTimestamp", c_longlong), ("rtTimelength", c_longlong),
	]


class IMediaObject(IUnknown):
	_iid_ = GUID("{D8AD0F58-5494-4102-97C5-EC798E59BCF4}")
	_methods_ = [
		STDMETHOD(HRESULT, "GetStreamCount", [POINTER(DWORD), POINTER(DWORD)]),
		STDMETHOD(HRESULT, "GetInputStreamInfo", [DWORD, POINTER(DWORD)]),
		STDMETHOD(HRESULT, "GetOutputStreamInfo", [DWORD, POINTER(DWORD)]),
		STDMETHOD(HRESULT, "GetInputType", [DWORD, DWORD, POINTER(DMO_MEDIA_TYPE)]),
		STDMETHOD(HRESULT, "GetOutputType", [DWORD, DWORD, POINTER(DMO_MEDIA_TYPE)]),
		STDMETHOD(HRESULT, "SetInputType", [DWORD, POINTER(DMO_MEDIA_TYPE), DWORD]),
		STDMETHOD(HRESULT, "SetOutputType", [DWORD, POINTER(DMO_MEDIA_TYPE), DWORD]),
		STDMETHOD(HRESULT, "GetInputCurrentType", [DWORD, POINTER(DMO_MEDIA_TYPE)]),
		STDMETHOD(HRESULT, "GetOutputCurrentType", [DWORD, POINTER(DMO_MEDIA_TYPE)]),
		STDMETHOD(HRESULT, "GetInputSizeInfo", [DWORD, POINTER(DWORD), POINTER(DWORD), POINTER(DWORD)]),
		STDMETHOD(HRESULT, "GetOutputSizeInfo", [DWORD, POINTER(DWORD), POINTER(DWORD)]),
		STDMETHOD(HRESULT, "GetInputMaxLatency", [DWORD, POINTER(c_longlong)]),
		STDMETHOD(HRESULT, "SetInputMaxLatency", [DWORD, c_longlong]),
		STDMETHOD(HRESULT, "Flush", []),
		STDMETHOD(HRESULT, "Discontinuity", [DWORD]),
		STDMETHOD(HRESULT, "AllocateStreamingResources", []),
		STDMETHOD(HRESULT, "FreeStreamingResources", []),
		STDMETHOD(HRESULT, "GetInputStatus", [DWORD, POINTER(DWORD)]),
		STDMETHOD(HRESULT, "ProcessInput", [DWORD, POINTER(IMediaBuffer), DWORD, c_longlong, c_longlong]),
		STDMETHOD(HRESULT, "ProcessOutput", [DWORD, DWORD, POINTER(DMO_OUTPUT_DATA_BUFFER), POINTER(DWORD)]),
		STDMETHOD(HRESULT, "Lock", [ctypes.c_long]),
	]


class IPropertyStore(IUnknown):
	_iid_ = GUID("{886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99}")
	_methods_ = [
		STDMETHOD(HRESULT, "GetCount", [POINTER(DWORD)]),
		STDMETHOD(HRESULT, "GetAt", [DWORD, POINTER(PROPERTYKEY)]),
		STDMETHOD(HRESULT, "GetValue", [POINTER(PROPERTYKEY), POINTER(PROPVARIANT)]),
		STDMETHOD(HRESULT, "SetValue", [POINTER(PROPERTYKEY), POINTER(PROPVARIANT)]),
		STDMETHOD(HRESULT, "Commit", []),
	]


class MediaBuffer(COMObject):
	"""Een eenvoudige buffer waar Windows het opgeschoonde microfoongeluid in zet."""

	_com_interfaces_ = [IMediaBuffer]

	def __init__(self, grootte):
		super().__init__()
		self.grootte = grootte
		self.buf = ctypes.create_string_buffer(grootte)
		self.lengte = 0

	def IMediaBuffer_SetLength(self, this, lengte):
		if lengte > self.grootte:
			return -2147024809  # E_INVALIDARG
		self.lengte = lengte
		return 0

	def IMediaBuffer_GetMaxLength(self, this, p_max):
		p_max[0] = self.grootte
		return 0

	def IMediaBuffer_GetBufferAndLength(self, this, pp_buf, p_lengte):
		if pp_buf:
			pp_buf[0] = ctypes.cast(self.buf, POINTER(c_ubyte))
		if p_lengte:
			p_lengte[0] = self.lengte
		return 0


def _zet_eigenschap(store, pid, vt, waarde):
	sleutel = PROPERTYKEY(AEC_PROPS, pid)
	pv = PROPVARIANT()
	pv.vt = vt
	pv.waarde.ll = waarde
	store.SetValue(byref(sleutel), byref(pv))


class AecMicrofoon:
	"""Zelfde gebruik als audio.Microfoon, maar met Windows echo-annulering."""

	def __init__(self, bij_stuk, rate=RATE):
		self.bij_stuk = bij_stuk
		self.rate = rate
		self.chunk_bytes = rate * CHUNK_MS // 1000 * 2
		self.actief = False
		self.thread = None
		self._klaar = threading.Event()
		self._fout = None

	def start(self):
		self.actief = True
		self.thread = threading.Thread(target=self._lus, name="NVDAChatAEC", daemon=True)
		self.thread.start()
		if not self._klaar.wait(5):
			self.actief = False
			raise AudioFout("Windows echo-annulering start niet")
		if self._fout:
			self.actief = False
			raise AudioFout(self._fout)

	def _maak_dmo(self):
		dmo = comtypes.CoCreateInstance(CLSID_CWMAudioAEC, interface=IMediaObject)
		store = dmo.QueryInterface(IPropertyStore)
		_zet_eigenschap(store, PID_SYSTEM_MODE, VT_I4, SINGLE_CHANNEL_AEC)
		_zet_eigenschap(store, PID_DMO_SOURCE_MODE, VT_BOOL, 0xFFFF)  # VARIANT_TRUE
		# Welke microfoon en luidspreker: zonder deze regel pakt Windows soms de ingebouwde laptopmicrofoon
		# in plaats van de headset. Onderste 16 bits = microfoon, bovenste 16 bits = luidspreker
		# (zoals in de voorbeeldcode van Microsoft: (luidspreker << 16) + microfoon).
		try:
			from logHandler import log
			from . import apparaten
			mic, spk = apparaten.dmo_index(True), apparaten.dmo_index(False)
			if mic >= 0 and spk >= 0:
				_zet_eigenschap(store, PID_DEVICE_INDEXES, VT_I4, (spk << 16) | (mic & 0xFFFF))
				log.info("Patron Chat: echo-annulering met microfoon %d en luidspreker %d" % (mic, spk))
		except Exception:
			pass
		# Extra instellingen tegen galm en na-echo (laptopluidsprekers in een kamer):
		# langere echo (512 ms), sterke rest-echo-onderdrukking, ruisonderdrukking aan, geen dubbele AGC.
		for pid, vt, waarde in (
			(PID_FEATURE_MODE, VT_BOOL, 0xFFFF),
			(PID_ECHO_LENGTH, VT_I4, 512),
			(PID_AES, VT_I4, 1),  # gemiddelde rest-echo-onderdrukking: echo weg, maar je stem niet hard weggedrukt (0 gaf echo, 2 drukte de stem weg)
			(PID_NS, VT_I4, 1),
			(PID_AGC, VT_BOOL, 0),
			(PID_CENTER_CLIP, VT_BOOL, 0),  # aan = zachte stukjes stem worden weggeknipt
		):
			try:
				_zet_eigenschap(store, pid, vt, waarde)
			except Exception:
				pass

		wfx = WAVEFORMATEX()
		wfx.wFormatTag = 1
		wfx.nChannels = 1
		wfx.nSamplesPerSec = self.rate
		wfx.wBitsPerSample = 16
		wfx.nBlockAlign = 2
		wfx.nAvgBytesPerSec = self.rate * 2
		wfx.cbSize = 0
		mt = DMO_MEDIA_TYPE()
		msdmo = ctypes.windll.msdmo
		hr = msdmo.MoInitMediaType(byref(mt), ctypes.sizeof(WAVEFORMATEX))
		if hr:
			raise AudioFout("MoInitMediaType fout %d" % hr)
		try:
			mt.majortype = MEDIATYPE_Audio
			mt.subtype = MEDIASUBTYPE_PCM
			mt.lSampleSize = 0
			mt.bFixedSizeSamples = 0
			mt.bTemporalCompression = 0
			mt.formattype = FORMAT_WaveFormatEx
			ctypes.memmove(mt.pbFormat, byref(wfx), ctypes.sizeof(WAVEFORMATEX))
			dmo.SetOutputType(0, byref(mt), 0)
		finally:
			msdmo.MoFreeMediaType(byref(mt))
		dmo.AllocateStreamingResources()
		return dmo, store

	def _lus(self):
		try:
			comtypes.CoInitialize()
		except Exception:
			pass
		dmo = store = None
		try:
			try:
				dmo, store = self._maak_dmo()
			except Exception as e:
				self._fout = "Windows echo-annulering niet beschikbaar: %s" % e
				return
			buffer_obj = MediaBuffer(self.rate * 2)  # ruimte voor 1 seconde
			p_buffer = buffer_obj.QueryInterface(IMediaBuffer)
			uit = DMO_OUTPUT_DATA_BUFFER()
			uit.pBuffer = p_buffer
			status = DWORD()
			self._klaar.set()
			rest = b""
			while self.actief:
				buffer_obj.lengte = 0
				uit.dwStatus = 0
				try:
					dmo.ProcessOutput(0, 1, byref(uit), byref(status))
				except Exception:
					time.sleep(0.01)
					continue
				if buffer_obj.lengte:
					rest += ctypes.string_at(buffer_obj.buf, buffer_obj.lengte)
					while len(rest) >= self.chunk_bytes:
						stuk, rest = rest[:self.chunk_bytes], rest[self.chunk_bytes:]
						try:
							self.bij_stuk(stuk)
						except Exception:
							pass
				if not (uit.dwStatus & DMO_INCOMPLETE):
					time.sleep(0.01)
		finally:
			self._klaar.set()
			try:
				if dmo is not None:
					dmo.FreeStreamingResources()
			except Exception:
				pass
			dmo = store = None
			try:
				comtypes.CoUninitialize()
			except Exception:
				pass

	def stop(self):
		self.actief = False
		if self.thread:
			self.thread.join(2)
			self.thread = None
