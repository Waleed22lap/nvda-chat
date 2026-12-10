"""Patron Chat - chats en berichten bewaren op je eigen computer.

Per account één bestand met alle chats. Chat-sleutels:
  "*"            de openbare chat (Iedereen)
  "groep:<id>"   een groep
  "<naam_klein>" een gesprek met één persoon
"""

import json
import os
import threading
import time

MAX_PER_CHAT = 1000


def chat_van_bericht(b, eigen_naam_klein):
	aan = b.get("aan", "*")
	if aan == "*" or aan.startswith("groep:"):
		return aan
	if aan == "apparaten" or aan.startswith("apparaten:"):
		return "apparaten"  # tussen je eigen telefoon en laptop
	van = (b.get("van") or "").lower()
	return aan if van == eigen_naam_klein else van


class Opslag:
	def __init__(self, map_, account):
		veilig = "".join(c if c.isalnum() or c in "-_." else "_" for c in account.lower())
		self.pad = os.path.join(map_, "nvdaChat", veilig + ".json")
		self.lock = threading.Lock()
		self.chats = {}  # sleutel -> {"naam", "berichten": [], "ongelezen": int, "laatst": tijd, "gelezen_tot": id}
		self.laatste_id = 0
		self._gewijzigd = False
		self._laad()

	def _laad(self):
		try:
			with open(self.pad, "r", encoding="utf-8") as f:
				data = json.load(f)
			self.chats = data.get("chats", {})
			self.laatste_id = data.get("laatste_id", 0)
		except (OSError, ValueError):
			self.chats = {}

	def bewaar(self, altijd=False):
		with self.lock:
			if not (self._gewijzigd or altijd):
				return
			data = {"chats": self.chats, "laatste_id": self.laatste_id}
			self._gewijzigd = False
		try:
			os.makedirs(os.path.dirname(self.pad), exist_ok=True)
			tijdelijk = self.pad + ".tmp"
			with open(tijdelijk, "w", encoding="utf-8") as f:
				json.dump(data, f, ensure_ascii=False)
			os.replace(tijdelijk, self.pad)
		except OSError:
			pass

	def zet_cursor(self, laatste_id):
		with self.lock:
			self.laatste_id = laatste_id
			self._gewijzigd = True

	def chat(self, sleutel, naam=None):
		with self.lock:
			c = self.chats.get(sleutel)
			if c is None:
				c = {"naam": naam or sleutel, "berichten": [], "ongelezen": 0, "laatst": 0, "gelezen_tot": 0}
				self.chats[sleutel] = c
				self._gewijzigd = True
			elif naam and c.get("naam") != naam:
				c["naam"] = naam
				self._gewijzigd = True
			return c

	def voeg_toe(self, sleutel, bericht, naam=None, ongelezen=False):
		c = self.chat(sleutel, naam)
		with self.lock:
			# Dubbele berichten (zelfde id) overslaan
			bid = bericht.get("id")
			if bid and any(b.get("id") == bid for b in c["berichten"][-50:]):
				return False
			if bericht.get("eigen") and bid and bid <= c.get("ontvangen_tot", 0):
				bericht["ontvangen"] = True
			c["berichten"].append(bericht)
			del c["berichten"][:-MAX_PER_CHAT]
			c["laatst"] = bericht.get("tijd") or int(time.time())
			if ongelezen:
				c["ongelezen"] = c.get("ongelezen", 0) + 1
			self._gewijzigd = True
			return True

	def zoek_bericht(self, bid):
		"""Geeft (sleutel, bericht) voor een bericht-id, of (None, None)."""
		with self.lock:
			for sleutel, c in self.chats.items():
				for b in c["berichten"]:
					if b.get("id") == bid:
						return sleutel, b
		return None, None

	def wijzig_bericht(self, bid, tekst=None, verwijderd=False, bewerkt=False):
		sleutel, b = self.zoek_bericht(bid)
		if not b:
			return None
		with self.lock:
			if verwijderd:
				eigen = b.get("eigen")
				for k in list(b):
					if k not in ("id", "van", "aan", "tijd", "eigen"):
						del b[k]
				b["soort"] = "verwijderd"
				b["eigen"] = eigen
			else:
				if tekst is not None:
					b["tekst"] = tekst
				if bewerkt:
					b["bewerkt"] = True
			self._gewijzigd = True
		return sleutel

	def verwijder_lokaal(self, sleutel, b):
		with self.lock:
			c = self.chats.get(sleutel)
			if c:
				for i, x in enumerate(c["berichten"]):
					if x is b:
						del c["berichten"][i]
						self._gewijzigd = True
						break

	def markeer_gelezen(self, sleutel):
		with self.lock:
			c = self.chats.get(sleutel)
			if c and c.get("ongelezen"):
				c["ongelezen"] = 0
				self._gewijzigd = True

	def eigen_ontvangen_tot(self, sleutel, tot_id):
		"""De ander heeft jouw berichten ontvangen tot tot_id. Geeft True als er iets veranderde."""
		veranderd = False
		with self.lock:
			c = self.chats.get(sleutel)
			if not c:
				return False
			if tot_id > c.get("ontvangen_tot", 0):
				c["ontvangen_tot"] = tot_id
			for b in c["berichten"]:
				if b.get("eigen") and b.get("id") and b["id"] <= tot_id and not b.get("ontvangen"):
					b["ontvangen"] = True
					veranderd = True
			if veranderd:
				self._gewijzigd = True
		return veranderd

	def eigen_gelezen_tot(self, sleutel, tot_id):
		"""De ander heeft jouw berichten gelezen tot tot_id. Geeft True als er iets veranderde."""
		veranderd = False
		with self.lock:
			c = self.chats.get(sleutel)
			if not c:
				return False
			for b in c["berichten"]:
				if b.get("eigen") and b.get("id") and b["id"] <= tot_id and not b.get("gelezen"):
					b["gelezen"] = True
					veranderd = True
			if veranderd:
				self._gewijzigd = True
		return veranderd

	def wis_chat(self, sleutel):
		with self.lock:
			if sleutel in self.chats:
				# Helemaal weg, zodat de chat ook uit de lijst verdwijnt
				del self.chats[sleutel]
				self._gewijzigd = True

	def totaal_ongelezen(self):
		with self.lock:
			return sum(c.get("ongelezen", 0) for c in self.chats.values())
