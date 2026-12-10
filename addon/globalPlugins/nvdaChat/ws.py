"""Patron Chat - eenvoudige WebSocket-client (alleen standaardbibliotheek).

Wordt gebruikt om tijdens een gesprek live geluid te versturen en te ontvangen.
"""

import base64
import os
import socket
import ssl
import struct
import threading
from urllib.parse import urlparse


class WsFout(Exception):
	pass


def _xor(data, masker):
	if not data:
		return data
	m = (masker * (len(data) // 4 + 1))[: len(data)]
	return (int.from_bytes(data, "big") ^ int.from_bytes(m, "big")).to_bytes(len(data), "big")


class WebSocket:
	def __init__(self, url, bij_data, bij_gesloten, bij_tekst=None):
		"""url: http(s)://... of ws(s)://...  bij_data(bytes) en bij_gesloten() komen uit een achtergrondthread."""
		self.url = url
		self.bij_data = bij_data
		self.bij_gesloten = bij_gesloten
		self.bij_tekst = bij_tekst
		self.sock = None
		self.lock = threading.Lock()
		self.open = False

	def verbind(self, wachttijd=15):
		u = urlparse(self.url)
		veilig = u.scheme in ("https", "wss")
		poort = u.port or (443 if veilig else 80)
		pad = (u.path or "/") + ("?" + u.query if u.query else "")
		sock = socket.create_connection((u.hostname, poort), timeout=wachttijd)
		if veilig:
			sock = ssl.create_default_context().wrap_socket(sock, server_hostname=u.hostname)
		sleutel = base64.b64encode(os.urandom(16)).decode()
		verzoek = (
			"GET %s HTTP/1.1\r\nHost: %s\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
			"Sec-WebSocket-Key: %s\r\nSec-WebSocket-Version: 13\r\nUser-Agent: NVDAChat\r\n\r\n"
		) % (pad, u.hostname, sleutel)
		sock.sendall(verzoek.encode())
		antwoord = b""
		while b"\r\n\r\n" not in antwoord:
			stuk = sock.recv(4096)
			if not stuk:
				raise WsFout("Server sloot de verbinding")
			antwoord += stuk
			if len(antwoord) > 65536:
				raise WsFout("Ongeldig antwoord van de server")
		kop, rest = antwoord.split(b"\r\n\r\n", 1)
		if b" 101 " not in kop.split(b"\r\n", 1)[0]:
			raise WsFout("Server weigerde het gesprek")
		sock.settimeout(None)
		sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
		self.sock = sock
		self._buffer = rest
		self.open = True
		threading.Thread(target=self._lees_lus, name="NVDAChatWS", daemon=True).start()

	# ---- versturen ----
	def _stuur(self, opcode, data=b""):
		n = len(data)
		masker = os.urandom(4)
		if n < 126:
			kop = bytes([0x80 | opcode, 0x80 | n])
		elif n < 65536:
			kop = bytes([0x80 | opcode, 0x80 | 126]) + struct.pack(">H", n)
		else:
			kop = bytes([0x80 | opcode, 0x80 | 127]) + struct.pack(">Q", n)
		with self.lock:
			if not self.open:
				return
			try:
				self.sock.sendall(kop + masker + _xor(data, masker))
			except OSError:
				self.open = False

	def stuur_data(self, data):
		self._stuur(2, data)

	def stuur_tekst(self, tekst):
		self._stuur(1, tekst.encode("utf-8"))

	def ping(self):
		self._stuur(9, b"p")

	def sluit(self):
		if self.open:
			self._stuur(8)
		self.open = False
		try:
			self.sock.shutdown(socket.SHUT_RDWR)
		except (OSError, AttributeError):
			pass
		try:
			self.sock.close()
		except (OSError, AttributeError):
			pass

	# ---- ontvangen ----
	def _lees(self, n):
		while len(self._buffer) < n:
			stuk = self.sock.recv(65536)
			if not stuk:
				raise WsFout("verbinding gesloten")
			self._buffer += stuk
		data, self._buffer = self._buffer[:n], self._buffer[n:]
		return data

	def _lees_lus(self):
		try:
			while self.open:
				kop = self._lees(2)
				opcode = kop[0] & 0x0F
				n = kop[1] & 0x7F
				if n == 126:
					n = struct.unpack(">H", self._lees(2))[0]
				elif n == 127:
					n = struct.unpack(">Q", self._lees(8))[0]
				masker = self._lees(4) if kop[1] & 0x80 else None
				data = self._lees(n)
				if masker:
					data = _xor(data, masker)
				if opcode == 8:
					break
				if opcode == 9:
					self._stuur(10, data)
				elif opcode in (0, 2):
					self.bij_data(data)
				elif opcode == 1 and self.bij_tekst:
					try:
						self.bij_tekst(data.decode("utf-8", "replace"))
					except Exception:
						pass
		except (OSError, WsFout, struct.error):
			pass
		finally:
			self.open = False
			try:
				self.sock.close()
			except OSError:
				pass
			self.bij_gesloten()
